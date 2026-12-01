"""Split a sweep that doesn't fit on one battery into legs that each do.

A sweep route is dock -> coverage waypoints -> dock. When the whole thing is
more than one pack's usable charge (energy.py), it flies as legs: each leg
takes off from the dock, flies the next stretch of the same coverage path, and
lands to charge before the next one.

The split is greedy along the path: a leg takes waypoints while the leg
(dock -> its waypoints -> dock) still fits one battery. When the next
waypoint doesn't fit, the leg ends partway along that segment, at the farthest
point that still fits (found by bisection), and the next leg starts from that
same point. Legs share their cut point, so every metre of the coverage path is
flown exactly once and nothing is left between legs. Cuts can fall in the
middle of a pass: the camera keeps working, only the drone's trip changes.

The cost is transit: each extra leg adds a flight out from the dock and back.
The numbers come from the same uncalibrated placeholder energy model as
everything else.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .energy import EnergyModel, estimate_leg

Pt = tuple[float, float]
HOME: Pt = (0.0, 0.0)
MIN_STEP_M = 1.0  # don't cut closer than this to the previous point


@dataclass
class SweepLeg:
    waypoints: list[Pt]  # dock -> stretch of the coverage path -> dock
    mah: float
    time_s: float
    distance_m: float

    def to_json(self) -> dict:
        return {"route_m": round(self.distance_m), "mah": round(self.mah), "minutes": round(self.time_s / 60, 1)}


def _estimate(model: EnergyModel, stops: list[Pt]):
    return estimate_leg(model, stops, 0.0, model.cruise_alt_m)


def _leg(model: EnergyModel, stops: list[Pt]) -> SweepLeg:
    e = _estimate(model, stops)
    return SweepLeg([HOME, *stops, HOME], e.mah, e.time_s, e.distance_m)


def split_sweep(waypoints: list[Pt], model: EnergyModel) -> list[SweepLeg]:
    """Legs that each fit one battery and together fly the whole coverage path.

    `waypoints` is a full sweep route (dock first and last, as state.route()
    gives). Raises ValueError if a point is too far from the dock to reach and
    come back from on one battery.
    """
    path = [p for p in waypoints[1:-1]]
    if not path:
        return []
    cap = model.usable_mah

    def fits(stops: list[Pt]) -> bool:
        return _estimate(model, stops).mah <= cap

    if not fits([path[0]]):
        raise ValueError("The start of the sweep is too far from the dock for one battery.")
    legs: list[SweepLeg] = []
    cur: list[Pt] = [path[0]]
    i = 1
    while i < len(path):
        q = path[i]
        if fits([*cur, q]):
            cur.append(q)
            i += 1
            continue
        # Cut partway along cur[-1] -> q at the farthest point that still fits.
        a = cur[-1]
        seg = math.dist(a, q)
        lo, hi = 0.0, 1.0
        for _ in range(24):
            mid = (lo + hi) / 2
            c = (a[0] + (q[0] - a[0]) * mid, a[1] + (q[1] - a[1]) * mid)
            if fits([*cur, c]):
                lo = mid
            else:
                hi = mid
        cut = (a[0] + (q[0] - a[0]) * lo, a[1] + (q[1] - a[1]) * lo)
        if lo * seg >= MIN_STEP_M:
            cur.append(cut)
        elif len(cur) == 1:
            raise ValueError("Part of the sweep is too far from the dock for one battery.")
        legs.append(_leg(model, cur))
        cur = [cur[-1]]  # the next leg starts where this one stopped
    legs.append(_leg(model, cur))
    return legs


def plan_summary(waypoints: list[Pt], model: EnergyModel) -> dict:
    """What the UI and the agent need: how many legs, and each leg's estimate."""
    whole = _estimate(model, waypoints[1:-1])
    try:
        legs = split_sweep(waypoints, model)
    except ValueError as e:
        return {"fits_one_battery": False, "legs": [], "error": str(e), "est_mah": round(whole.mah)}
    return {
        "fits_one_battery": whole.mah <= model.usable_mah,
        "est_mah": round(whole.mah),
        "usable_mah_per_battery": round(model.usable_mah),
        "legs": [leg.to_json() for leg in legs],
        "charge_stops": max(len(legs) - 1, 0),
        "cuts": [leg.waypoints[-2] for leg in legs[:-1]],
    }
