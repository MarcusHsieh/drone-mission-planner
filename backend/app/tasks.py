"""Point tasks for the drone to visit, starting with fake divots.

A task is a spot on the site that the drone flies to, works at for a while
(descend, hold, climb back), and marks done. In simulation the work is a
hover; on the real drone it would be whatever the payload does (inspect,
photograph, fill). Divots are generated at random inside the survey areas so
there is a realistic queue to plan without field data.

Status: pending -> active -> done, or failed. A task goes back to pending if
its leg ends early (abort, low battery), and fails after MAX_ATTEMPTS, or at
once if it can't be reached on one battery.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from typing import Literal

from shapely.geometry import Point
from shapely.ops import unary_union

from .survey_site import Site

Status = Literal["pending", "active", "done", "failed"]
MAX_ATTEMPTS = 2
MIN_SPACING_M = 6.0  # two divots closer than this would be one stop


@dataclass
class Task:
    id: str
    kind: str
    x: float
    y: float
    area: int | None
    service_s: float
    status: Status = "pending"
    attempts: int = 0
    leg: int | None = None  # the leg that flew it (done) or will fly it next (pending)
    note: str = ""
    p_mine: float = 0.5  # probability this suspect is a mine; each sensor reading moves it (sensors.update)
    readings: list[dict] = field(default_factory=list)  # {"sensor", "positive", "p_after"} in order
    sensor: str | None = None  # the confirm sensor of the run that this status is about

    def to_json(self, site: Site) -> dict:
        lon, lat = site.frame.to_lonlat(self.x, self.y)
        d = asdict(self)
        d.update(x=round(self.x, 2), y=round(self.y, 2), lon=lon, lat=lat, p_mine=round(self.p_mine, 3))
        return d


def generate_divots(
    site: Site,
    count: int,
    areas: list[int] | None = None,
    seed: int | None = None,
    service_s: float = 15.0,
    start_index: int = 1,
) -> list[Task]:
    """`count` fake divots at random spots inside the survey `areas`
    (all areas if None), spread by area size."""
    rng = random.Random(seed)
    ids = [a for a in (areas or sorted(site.areas)) if a in site.areas]
    if not ids:
        raise ValueError(f"No such survey area. Areas: {sorted(site.areas)}")
    region = unary_union([site.areas[a].geom for a in ids])
    minx, miny, maxx, maxy = region.bounds
    pts: list[tuple[float, float]] = []
    tries = 0
    while len(pts) < count and tries < count * 500:
        tries += 1
        x, y = rng.uniform(minx, maxx), rng.uniform(miny, maxy)
        if not region.contains(Point(x, y)):
            continue
        if any((x - a) ** 2 + (y - b) ** 2 < MIN_SPACING_M**2 for a, b in pts):
            continue
        pts.append((x, y))
    out = []
    for k, (x, y) in enumerate(pts):
        out.append(Task(id=f"D{start_index + k:02d}", kind="suspect", x=x, y=y, area=site.area_at(x, y), service_s=service_s))
    return out
