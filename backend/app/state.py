"""In-memory mission draft: one selection, its groups and their path previews.

The demo is single-user, so one process-wide state is enough. The selection
(a set of cells) is the source of truth; groups and previews derive from it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from shapely.geometry import LineString, Point

from . import planner
from .survey_site import Site
from .geo import CELL_M, Cell


@dataclass
class MissionState:
    site: Site
    cells: set[Cell] = field(default_factory=set)
    groups: dict[int, frozenset[Cell]] = field(default_factory=dict)
    previews: dict[int, planner.Preview] = field(default_factory=dict)
    version: int = 0
    lock: threading.RLock = field(default_factory=threading.RLock)
    model: object | None = None  # energy.EnergyModel, set by the app: lets the route say how many sweep legs it needs

    # -- edits ---------------------------------------------------------------
    def edit(self, op: str, cells: set[Cell]) -> int:
        """Apply add/remove/toggle/set. Returns how many cells changed."""
        cells = {c for c in cells if self.site.in_bounds(c)}
        with self.lock:
            before = set(self.cells)
            if op == "add":
                self.cells |= cells
            elif op == "remove":
                self.cells -= cells
            elif op == "toggle":
                self.cells ^= cells
            elif op == "set":
                self.cells = set(cells)
            else:
                raise ValueError(f"unknown op {op!r}")
            changed = len(before ^ self.cells)
            if changed:
                self._regroup()
            return changed

    def clear(self) -> int:
        return self.edit("set", set())

    def _regroup(self) -> None:
        self.groups = planner.regroup(self.cells, self.groups)
        # A preview survives only if its group's cells are unchanged.
        self.previews = {
            gid: p for gid, p in self.previews.items() if gid in self.groups and getattr(p, "_cells", None) == self.groups[gid]
        }
        self.version += 1

    def preview(self, group_ids: list[int] | None = None) -> list[int]:
        with self.lock:
            ids = group_ids if group_ids else list(self.groups)
            done = []
            for gid in ids:
                if gid not in self.groups:
                    continue
                p = planner.preview_path(self.groups[gid])
                p._cells = self.groups[gid]  # type: ignore[attr-defined]
                self.previews[gid] = p
                done.append(gid)
            if done:
                self.version += 1
            return done

    def clear_previews(self) -> None:
        with self.lock:
            if self.previews:
                self.previews = {}
                self.version += 1

    # -- derived -------------------------------------------------------------
    def route(self) -> dict | None:
        """Dock -> previewed groups -> dock, ordered and oriented for the shortest trip."""
        with self.lock:
            if not self.previews:
                return None
            gids = list(self.previews)
            paths = [list(self.previews[g].waypoints) for g in gids]
            idx, picks, _ = planner.plan_tour([[p, p[::-1]] for p in paths], home=(0.0, 0.0))
            order = [gids[i] for i in idx]
            pts: list[tuple[float, float]] = [(0.0, 0.0)]
            survey = 0.0
            for i, k in zip(idx, picks):
                pts.extend(paths[i] if k == 0 else paths[i][::-1])
                survey += self.previews[gids[i]].length_m
            pts.append((0.0, 0.0))
            total = LineString(pts).length
            return {
                "order": order,
                "waypoints": pts,
                "survey_m": survey,
                "total_m": total,
                "transit_m": total - survey,
                "est_time_s": total / planner.CRUISE_SPEED_MS
                + sum(max(self.previews[g].passes - 1, 0) for g in order) * planner.TURN_PENALTY_S,
            }

    def group_stats(self, gid: int) -> dict:
        cells = self.groups[gid]
        poly = planner.cells_polygon(cells)
        minx, miny, maxx, maxy = poly.bounds
        c = poly.centroid
        p = self.previews.get(gid)
        far = Point(0, 0).hausdorff_distance(poly)
        return {
            "id": gid,
            "label": f"Group {gid}",
            "cell_count": len(cells),
            "area_m2": round(len(cells) * CELL_M * CELL_M),
            "size_m": [round(maxx - minx), round(maxy - miny)],
            "areas": self.site.areas_touching(poly),
            "center": self.site.frame.to_lonlat(c.x, c.y),
            "bounds": self.site.lonlat_bounds(poly),
            "farthest_from_dock_m": round(far),
            "preview": None
            if p is None
            else {
                "length_m": round(p.length_m),
                "passes": p.passes,
                "pass_heading_deg": round(p.heading_deg),
                "est_time_s": round(p.est_time_s),
            },
        }

    def snapshot(self, include_cells: bool = True) -> dict:
        with self.lock:
            frame = self.site.frame
            groups = []
            for gid in self.groups:
                g = self.group_stats(gid)
                if include_cells:
                    g["cells"] = sorted(self.groups[gid])
                    p = self.previews.get(gid)
                    g["path"] = [frame.to_lonlat(x, y) for x, y in p.waypoints] if p else None
                groups.append(g)
            r = self.route()
            route = None
            if r:
                route = {
                    "order": r["order"],
                    "total_m": round(r["total_m"]),
                    "survey_m": round(r["survey_m"]),
                    "transit_m": round(r["transit_m"]),
                    "est_time_s": round(r["est_time_s"]),
                }
                if self.model is not None:
                    from .sweep_split import plan_summary

                    split = plan_summary(r["waypoints"], self.model)
                    split["cuts"] = [frame.to_lonlat(x, y) for x, y in split.get("cuts", [])]
                    route["sweep"] = split
                if include_cells:
                    route["path"] = [frame.to_lonlat(x, y) for x, y in r["waypoints"]]
            return {
                "version": self.version,
                "total_cells": len(self.cells),
                "total_area_m2": round(len(self.cells) * CELL_M * CELL_M),
                "groups": groups,
                "route": route,
                "assumptions": {
                    "altitude_m": planner.ALTITUDE_M,
                    "sidelap": planner.SIDELAP,
                    "pass_spacing_m": round(planner.pass_spacing_m(), 1),
                    "speed_ms": planner.CRUISE_SPEED_MS,
                },
            }
