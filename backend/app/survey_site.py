"""The test site: an open field at UC Riverside, from an OpenStreetMap snapshot.

The snapshot (app/data/osm_field.json) was read from the OSM API on
2026-12-01 around 33.978814, -117.319722 and trimmed to the two pitches that
make up the field, the parking lots next to it and the nearby buildings.
Each entry is [kind, name, osm_id, ring]; the ring is "x0,y0;dx,dy;..." in
micro-degrees, delta encoded.

The survey areas are the two pitches: area 1 (west field, OSM "multi") and
area 2 (east field, OSM "soccer"). Buildings and parking lots are context on
the map only. A person can still select any cell inside the grid by hand.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, mapping
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from .geo import CELL_M, Cell, LocalFrame

DATA_FILE = Path(__file__).parent / "data" / "osm_field.json"
SLUG = "ucr-field"  # keys the local caches (what3words, buildings) to this site

# Dock: on the south edge of the field, where the two pitches meet, about 2 m
# outside the field. Ground elevation about 345 m (USGS 3DEP, 1 m DEM),
# which is also SITL's home altitude (sitl/compose.yaml).
DOCK_LAT = 33.978270
DOCK_LON = -117.319120
DOCK_ALT_M = 345.0
# Geoid height (EGM96) near Riverside, about -35 m: the ellipsoid sits 35 m
# above sea level here. Google's 3D tiles are in ellipsoid heights, so the 3D
# view starts from DOCK_ALT_M + DOCK_GEOID_M and then measures the mesh.
DOCK_GEOID_M = -35.0
DOCK_LABEL = "Dock (south edge of the field)"

# Survey areas, by OSM way: (id, name).
AREAS = {"w192774533": (1, "West field"), "w769213708": (2, "East field")}

GRID_MARGIN_M = 60.0  # the grid covers the areas plus this much around them


def _decode_ring(enc: str) -> list[tuple[float, float]]:
    x = y = 0
    pts: list[tuple[float, float]] = []
    for pair in enc.split(";"):
        dx, dy = pair.split(",")
        x += int(dx)
        y += int(dy)
        pts.append((x / 1e6, y / 1e6))
    return pts


@dataclass
class Area:
    id: int
    name: str
    osm_id: str
    geom: BaseGeometry  # local meters


@dataclass
class OtherFeature:
    kind: str  # building, parking
    name: str
    osm_id: str
    geom: BaseGeometry  # local meters


class Site:
    def __init__(self, data_file: Path = DATA_FILE) -> None:
        self.name = "UC Riverside field (test site)"
        self.slug = SLUG
        self.frame = LocalFrame(DOCK_LAT, DOCK_LON)
        self.areas: dict[int, Area] = {}
        self.others: list[OtherFeature] = []
        for kind, name, osm_id, ring in json.loads(data_file.read_text()):
            geom = Polygon([self.frame.to_xy(lon, lat) for lon, lat in _decode_ring(ring)]).buffer(0)
            if osm_id in AREAS:
                aid, aname = AREAS[osm_id]
                self.areas[aid] = Area(aid, aname, osm_id, geom)
            else:
                self.others.append(OtherFeature(kind, name, osm_id, geom))
        if len(self.areas) != len(AREAS):
            raise ValueError(f"{data_file} is missing a survey area")
        everything = unary_union([a.geom for a in self.areas.values()] + [Point(0, 0)])
        minx, miny, maxx, maxy = everything.buffer(GRID_MARGIN_M).bounds
        self.cell_bounds = (
            int(np.floor(minx / CELL_M)),
            int(np.floor(miny / CELL_M)),
            int(np.ceil(maxx / CELL_M)),
            int(np.ceil(maxy / CELL_M)),
        )

    # -- queries -------------------------------------------------------------
    def cells_in(self, geom: BaseGeometry) -> set[Cell]:
        """Cells whose center falls inside geom (and inside the grid extent)."""
        if geom is None or geom.is_empty:
            return set()
        minx, miny, maxx, maxy = geom.bounds
        i0, j0 = int(np.floor(minx / CELL_M)), int(np.floor(miny / CELL_M))
        i1, j1 = int(np.ceil(maxx / CELL_M)), int(np.ceil(maxy / CELL_M))
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
        cx, cy = (ii + 0.5) * CELL_M, (jj + 0.5) * CELL_M
        shapely.prepare(geom)
        mask = shapely.contains_xy(geom, cx, cy)
        bi0, bj0, bi1, bj1 = self.cell_bounds
        mask &= (ii >= bi0) & (ii <= bi1) & (jj >= bj0) & (jj <= bj1)
        return set(zip(ii[mask].tolist(), jj[mask].tolist()))

    def in_bounds(self, c: Cell) -> bool:
        bi0, bj0, bi1, bj1 = self.cell_bounds
        return bi0 <= c[0] <= bi1 and bj0 <= c[1] <= bj1

    def area_cells(self, area: int) -> set[Cell]:
        return self.cells_in(self.areas[area].geom)

    def area_at(self, x: float, y: float) -> int | None:
        p = Point(x, y)
        return next((a.id for a in self.areas.values() if a.geom.contains(p)), None)

    def areas_touching(self, geom: BaseGeometry) -> list[int]:
        return [aid for aid, a in sorted(self.areas.items()) if a.geom.intersection(geom).area > 20]

    def to_lonlat_geom(self, geom: BaseGeometry) -> BaseGeometry:
        def inv(xy: np.ndarray) -> np.ndarray:
            lon, lat = self.frame.to_lonlat(xy[:, 0], xy[:, 1])
            return np.column_stack([np.round(lon, 7), np.round(lat, 7)])

        return shapely.transform(geom, inv)

    def geojson(self) -> dict:
        feats = []
        for o in self.others:
            feats.append({
                "type": "Feature",
                "properties": {"kind": o.kind, "osm": o.osm_id, "name": o.name},
                "geometry": mapping(self.to_lonlat_geom(o.geom)),
            })  # fmt: skip
        for aid, a in sorted(self.areas.items()):
            feats.append({
                "type": "Feature",
                "properties": {"kind": "area", "area": aid, "name": a.name, "osm": a.osm_id},
                "geometry": mapping(self.to_lonlat_geom(a.geom)),
            })  # fmt: skip
            feats.append({
                "type": "Feature",
                "properties": {"kind": "area_label", "area": aid, "label": str(aid), "name": a.name},
                "geometry": mapping(self.to_lonlat_geom(a.geom.representative_point())),
            })  # fmt: skip
        return {"type": "FeatureCollection", "features": feats}

    def area_summary(self) -> list[dict]:
        out = []
        for aid, a in sorted(self.areas.items()):
            minx, miny, maxx, maxy = a.geom.bounds
            out.append({
                "area": aid,
                "name": a.name,
                "area_m2": round(a.geom.area),
                "size_m": [round(maxx - minx), round(maxy - miny)],
                "cells": len(self.area_cells(aid)),
                "distance_from_dock_m": round(a.geom.distance(Point(0, 0))),
            })  # fmt: skip
        return out

    def lonlat_bounds(self, geom: BaseGeometry) -> list[float]:
        minx, miny, maxx, maxy = geom.bounds
        lon0, lat0 = self.frame.to_lonlat(minx, miny)
        lon1, lat1 = self.frame.to_lonlat(maxx, maxy)
        return [lon0, lat0, lon1, lat1]
