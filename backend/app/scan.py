"""Find divots from the air: hidden divots you place, and a simulated camera scan.

The flow this supports:

1. You place divots on the map (or scatter random ones). They are the ground
   truth of the simulation and the planner does not see them.
2. A **sweep** (the Fly button) flies the previewed coverage route with the
   camera on; there is no separate camera-off flight. While it flies, any placed divot that passes under the camera
   footprint at survey altitude is found. It becomes a pending task at the
   detected position (the true one plus a small error).
3. A **repair run** is the task queue: it flies the found tasks in legs with
   charge stops (task_queue.py).

The sweep flies the RGB camera (always on board) with the thermal camera
mounted (sensors.py); if another sensor is on the drone, it swaps to thermal
on the dock first. Placed objects are mines (metal or plastic) or clutter
(scrap metal, other debris): a sweep can't tell them apart, so every one it
passes over becomes a suspect, and confirm runs with the magnetometer and GPR
raise or lower each suspect's probability.

A sweep flown in a good thermal window (simclock.py: near dawn and dusk)
also gives every suspect it passes over a thermal reading, which moves its
probability like a confirm reading does (the `thermal_read` sensor). That is the
"thermal re-sweep" stage: sweep at midday to find suspects, sweep again at
dusk to read them with good thermal contrast.

Detection misses are off by default (SWEEP_MISSES=0): for the demo everything
under the footprint is found. With SWEEP_MISSES=1 an object is detected if the
RGB camera (P_RGB, by what it is) or the thermal camera (by time of day) picks
it out.

The "camera" is geometry only: a strip as wide as the camera's ground
footprint (planner.CAMERA_HFOV_DEG at the current altitude) under the drone,
and a position error. There is no image, resolution or lighting model. The numbers are
placeholders like the rest of the sim.
"""

from __future__ import annotations

import asyncio
import math
import os
import random
from dataclasses import asdict, dataclass

from shapely.geometry import LineString, Point

from . import planner, vitals
from .survey_site import Site
from .energy import estimate_leg
from .sensors import MINES

POS_ERR_M = float(os.getenv("SCAN_POS_ERR_M", "0.5"))  # 1-sigma error of the detected position, per axis
MIN_ALT_FRAC = 0.8  # only detect at 80% or more of survey altitude (not on takeoff or landing)
POLL_S = 0.2
SWEEP_MISSES = os.getenv("SWEEP_MISSES", "0").strip().lower() not in ("0", "false", "no", "off")
# P(the RGB camera picks an object out when it passes under the footprint). Plastic mines blend in more.
P_RGB = {"mine_metal": 0.7, "mine_plastic": 0.45, "clutter_metal": 0.75, "clutter_other": 0.65}
CLUTTER_FRAC = float(os.getenv("SCATTER_CLUTTER_FRAC", "0.4"))  # clutter pieces per mine when scattering


def footprint_m(alt_m: float) -> float:
    """Width of ground the camera sees across track at this altitude."""
    return 2 * max(alt_m, 0.0) * math.tan(math.radians(planner.CAMERA_HFOV_DEG / 2))


@dataclass
class Placed:
    """A divot that really exists in the simulation. Hidden from the planner."""

    id: str
    x: float
    y: float
    area: int | None
    found_task: str | None = None  # the task a scan created for it
    found_error_m: float | None = None  # detected position vs. the real one
    seen: bool = False  # was under the camera during a scan
    missed: int = 0  # times it was under the camera and not detected
    truth: str = "mine_metal"  # sensors.Truth: mine_metal, mine_plastic, clutter_metal, clutter_other

    def to_json(self, site: Site) -> dict:
        lon, lat = site.frame.to_lonlat(self.x, self.y)
        d = asdict(self)
        d.update(x=round(self.x, 2), y=round(self.y, 2), lon=lon, lat=lat)
        if d["found_error_m"] is not None:
            d["found_error_m"] = round(d["found_error_m"], 2)
        return d


class DivotField:
    """The placed divots and the scanner that looks for them."""

    def __init__(self, site: Site, queue, link, seed: int | None = None, clock=None) -> None:
        from .simclock import SimClock

        self.clock = clock or SimClock()
        self.misses = SWEEP_MISSES
        self.sweeps: list[dict] = []  # one entry per finished sweep: index, sim time, thermal quality, found, areas
        self.site = site
        self.queue = queue  # task_queue.TaskQueue
        self.link = link
        self.rng = random.Random(seed)
        self.placed: dict[str, Placed] = {}
        self._next = 1
        self.scanning = False
        self.waiting = False  # scanning, but still on the dock waiting for charge
        self.abort_requested = False
        self.scan_count = 0
        self.last_scan: dict | None = None
        self._task: asyncio.Task | None = None

    # -- placing ---------------------------------------------------------------------
    def add(self, points_xy: list[tuple[float, float]], truths: list[str] | None = None) -> list[Placed]:
        """Place objects. Without `truths`, each is a mine, metal or plastic at random."""
        out = []
        for k, (x, y) in enumerate(points_xy):
            truth = truths[k] if truths else self.rng.choice(MINES)
            d = Placed(f"P{self._next:02d}", x, y, self.site.area_at(x, y), truth=truth)
            self._next += 1
            self.placed[d.id] = d
            out.append(d)
        self.queue._changed()
        return out

    def scatter(self, count: int, areas: list[int] | None = None, seed: int | None = None, clutter: float = CLUTTER_FRAC) -> list[Placed]:
        """`count` mines (metal or plastic) plus about `clutter` x count pieces of
        clutter (scrap metal or other debris) that a sweep can't tell from mines."""
        from .tasks import generate_divots

        n_clutter = round(count * clutter)
        pts = generate_divots(self.site, count + n_clutter, areas, seed)
        rng = random.Random(seed)
        truths = [rng.choice(MINES) for _ in range(count)] + [rng.choice(("clutter_metal", "clutter_metal", "clutter_other")) for _ in range(n_clutter)]
        rng.shuffle(truths)
        return self.add([(t.x, t.y) for t in pts], truths[: len(pts)])

    def remove(self, ids: list[str]) -> None:
        for i in ids:
            self.placed.pop(i, None)
        self.queue._changed()

    def clear(self) -> None:
        self.placed = {}
        self._next = 1
        self.last_scan = None
        self.sweeps = []
        self.queue._changed()

    # -- scanning ----------------------------------------------------------------------
    def start_scan(self, waypoints: list[tuple[float, float]], areas: list[int] | None = None, legs: list[list[tuple[float, float]]] | None = None) -> None:
        """Fly the sweep route with the camera on. A route too big for one battery
        comes as `legs` (sweep_split.py): each one takes off from the dock, flies
        its stretch of the path and lands to charge before the next."""
        if self.scanning:
            raise RuntimeError("A sweep is already flying")
        if self.queue.running:
            raise RuntimeError("The task queue is running. Abort it first.")
        if self.link.flying:
            raise RuntimeError("The drone is already flying")
        self.scanning = True
        self.abort_requested = False
        self.scan_count += 1
        self._areas = areas or []
        self._task = asyncio.create_task(self._watch(legs or [waypoints]))

    async def _watch(self, legs: list[list[tuple[float, float]]]) -> None:
        seen_now: set[str] = set()
        found: list[str] = []
        missed: list[str] = []
        read_again: list[str] = []  # suspects from earlier sweeps that this one passed over
        thermal = self.clock.snapshot()
        alt_min = MIN_ALT_FRAC * planner.ALTITUDE_M
        started = False
        legs_flown = 0
        frame = self.site.frame
        try:
            # The sweep flies RGB + thermal: swap to thermal on the dock first if something else is on.
            self.waiting = True
            if not await self.queue.rack.mount("thermal", lambda: self.abort_requested):
                self.queue.phase, self.queue.message = "idle", "Sweep aborted during the sensor swap."
                return
            for k, waypoints in enumerate(legs):
                of = f" (leg {k + 1} of {len(legs)})" if len(legs) > 1 else ""
                # The dock charges passively; wait only if the pack is short of this leg plus the reserve.
                model = self.queue.model
                est = estimate_leg(model, waypoints[1:-1], 0.0, model.cruise_alt_m)
                self.waiting = True
                if not await self.queue.wait_for_charge(est.mah, f"the sweep{of}", lambda: self.abort_requested):
                    self.queue.phase, self.queue.message = "idle", f"Sweep aborted before takeoff{of}."
                    return
                self.queue.phase, self.queue.message = "idle", f"Sweeping with the camera on{of}."
                self.queue._changed()
                try:
                    async with self.queue.charger.launching():
                        self.link.start(waypoints)
                except RuntimeError as e:
                    self._log(f"Sweep could not start: {e}", vitals.ERROR)
                    return
                finally:
                    self.waiting = False
                if len(legs) > 1:
                    self._log(f"Sweep {self.scan_count}: leg {k + 1} of {len(legs)} took off")
                leg_started = False
                last: tuple[float, float] | None = None
                while True:
                    flying = self.link.flying
                    leg_started = leg_started or flying
                    started = started or flying
                    if leg_started and not flying:
                        break
                    tel = self.link.telemetry()
                    here = frame.to_xy(tel["lon"], tel["lat"])
                    if tel.get("armed") and tel["alt_m"] >= alt_min:
                        half = footprint_m(tel["alt_m"]) / 2
                        seg = LineString([last, here]) if last and last != here else Point(here)
                        for d in self.placed.values():
                            if d.id in seen_now:
                                continue
                            if self._found(d):
                                if seg.distance(Point(d.x, d.y)) <= half:
                                    seen_now.add(d.id)
                                    read_again.append(d.found_task)
                                continue
                            if seg.distance(Point(d.x, d.y)) <= half:
                                seen_now.add(d.id)
                                d.seen = True
                                if self.misses and not self._detects(d):
                                    d.missed += 1
                                    missed.append(d.id)
                                    continue
                                tx = d.x + self.rng.gauss(0, POS_ERR_M)
                                ty = d.y + self.rng.gauss(0, POS_ERR_M)
                                task = self.queue.add_found(tx, ty, d.area, note=f"Found by sweep {self.scan_count}", truth=d.truth)
                                d.found_task = task.id
                                d.found_error_m = math.dist((tx, ty), (d.x, d.y))
                                found.append(d.id)
                                read_again.append(task.id)
                                self._log(f"Sweep: suspect found in area {d.area or '?'} ({task.id})")
                        last = here
                    else:
                        last = None
                    await asyncio.sleep(POLL_S)
                legs_flown += 1
                if self.abort_requested:
                    return
        finally:
            self.scanning = self.waiting = False
            never = [d.id for d in self.placed.values() if d.id not in seen_now and not self._found(d)]
            self.last_scan = {
                "index": self.scan_count, "found": len(found), "missed": len(missed), "not_covered": len(never),
                "aborted": self.abort_requested, "time": thermal["time"], "thermal": thermal["thermal"], "areas": self._areas,
                "legs": len(legs), "legs_flown": legs_flown,
            }  # fmt: skip
            read = 0
            if thermal["thermal"] == "good" and not self.abort_requested:
                read = self.queue.thermal_readings([t for t in read_again if t in self.queue.tasks])
            self.last_scan["thermal_readings"] = read
            if started:
                self.sweeps.append(dict(self.last_scan))
            self._log(
                f"Sweep {self.scan_count} done at {thermal['time']} (thermal {thermal['thermal']}): {len(found)} found, "
                f"{len(missed)} under the camera but missed, {len(never)} never under the camera",
                vitals.NOTICE,
            )
            self.queue.replan()

    def _detects(self, d: Placed) -> bool:
        """RGB or thermal picks this object out on this pass."""
        p_th = self.clock.snapshot()["thermal_p"]
        p = 1 - (1 - P_RGB.get(d.truth, 0.6)) * (1 - p_th)
        return self.rng.random() < p

    def abort(self) -> None:
        """Stop a sweep: before takeoff it is dropped, in the air the drone returns to the dock."""
        self.abort_requested = True
        if self.link.flying:
            self.link.abort()

    def _found(self, d: Placed) -> bool:
        """Found by a scan, and the task still exists (clearing the queue forgets finds)."""
        if d.found_task and d.found_task not in self.queue.tasks:
            d.found_task, d.found_error_m = None, None
        return d.found_task is not None

    def _log(self, text: str, severity: int = vitals.INFO) -> None:
        msglog = getattr(self.link, "msglog", None)
        if msglog is not None:
            msglog.add(text, severity, "planner")

    def snapshot(self) -> dict:
        ps = list(self.placed.values())
        for d in ps:
            self._found(d)
        errs = [d.found_error_m for d in ps if d.found_error_m is not None]
        return {
            "placed": [d.to_json(self.site) for d in ps],
            "scanning": self.scanning,
            "waiting_for_charge": self.waiting,
            "scans": self.scan_count,
            "last_scan": self.last_scan,
            "sweeps": self.sweeps,
            "clock": self.clock.snapshot(),
            "misses": self.misses,
            "found": sum(1 for d in ps if d.found_task),
            "not_found": sum(1 for d in ps if not d.found_task),
            "mean_error_m": round(sum(errs) / len(errs), 2) if errs else None,
            "camera": {
                "footprint_m": round(footprint_m(planner.ALTITUDE_M), 1),
                "pos_err_m": POS_ERR_M,
            },
        }
