"""The task queue and the loop that works through it, leg by leg.

    tasks (pending) -> charge_plan.plan_queue -> first leg -> vehicle link
          ^                                                       |
          |  leftovers back to pending        land, charge <------+

Only the first leg of each plan is flown. After it lands, whatever is still
pending is planned again from scratch, so a leg that was cut short (abort,
low battery) or flew differently from the prediction never leaves the plan
stale. Measured flight time and mAh are kept next to the prediction for each
leg, which is the data needed to calibrate the energy model later.

The battery guard: if the vehicle's own battery reading drops below
GUARD_PCT during a leg, the leg is cut short and the drone returns to the
dock. The plan lands with ENERGY_RESERVE_PCT left, so the guard only fires
when the model was too optimistic. The autopilot's own battery failsafe stays
the last line of defense on a real vehicle.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
from typing import Any

from . import vitals
from .charge_plan import LegPlan, QueuePlan, plan_queue
from .charger import DockCharger, need_pct
from .survey_site import Site
from .energy import EnergyModel
from .sensors import CONFIRM_ORDER, SENSORS, SensorRack, simulate_reading, update
from .tasks import MAX_ATTEMPTS, Task, generate_divots
from .vehicle import LegProgress, VehicleLink, leg_mission

log = logging.getLogger(__name__)

SERVICE_ALT_M = float(os.getenv("DIVOT_SERVICE_ALT_M", "4"))
SERVICE_S = float(os.getenv("DIVOT_SERVICE_S", "15"))
GUARD_PCT = float(os.getenv("QUEUE_GUARD_PCT", "20"))
POLL_S = 0.2


class TaskQueue:
    def __init__(self, site: Site, link: VehicleLink, model: EnergyModel | None = None, charger: DockCharger | None = None) -> None:
        self.site = site
        self.link = link
        self.model = model or EnergyModel.from_env()
        self.charger = charger or DockCharger(link, self.model)
        self.service_alt_m = SERVICE_ALT_M
        self.tasks: dict[str, Task] = {}
        self.plan: QueuePlan | None = None
        self.flown: list[LegPlan] = []
        self.phase = "idle"  # idle, flying, charging, done, aborted, failed
        self.message = "No tasks. Sweep an area or generate suspects to fill the queue."
        self.abort_requested = False
        self.version = 0
        self._runner: asyncio.Task | None = None
        self._next_id = 1
        self.runs = 0  # queue runs started, so the app can tell when a new one has finished
        self.rack = SensorRack(log=self._log)
        self.skipped: set[str] = set()  # plan stages the user chose to skip (stages.SKIPPABLE)
        self.handoff: dict | None = None  # the last hand-off of the probability map (stages.hand_off)
        self.sensor = CONFIRM_ORDER[0]  # the confirm sensor of the current or last run
        # Simulation only: what each task really is (from the placed object a sweep
        # found, or drawn when tasks are generated). Used to draw mock readings;
        # nothing the planner decides reads it.
        self.truth: dict[str, str] = {}
        self._rng = random.Random()

    @property
    def running(self) -> bool:
        return self._runner is not None and not self._runner.done()

    def _changed(self) -> None:
        self.version += 1

    def _log(self, text: str, severity: int = vitals.INFO) -> None:
        msglog = getattr(self.link, "msglog", None)
        if msglog is not None:
            msglog.add(text, severity, "planner")
        log.info(text)

    # -- editing the queue ---------------------------------------------------------
    def generate(self, count: int, areas: list[int] | None = None, seed: int | None = None, replace: bool = True, service_s: float = SERVICE_S) -> None:
        if self.running:
            raise RuntimeError("The queue is running. Abort it first.")
        if replace:
            self.tasks, self.flown, self._next_id = {}, [], 1
        new = generate_divots(self.site, count, areas, seed, service_s, self._next_id)
        self._next_id += len(new)
        rng = random.Random(seed)
        for t in new:
            self.truth[t.id] = rng.choice(("mine_metal", "mine_plastic", "mine_metal", "clutter_metal", "clutter_other"))
        self.tasks.update({t.id: t for t in new})
        self.phase = "idle"
        self.replan()
        self.message = f"{len(new)} suspects added. {self._plan_summary()}"

    def add_found(self, x: float, y: float, area: int | None, note: str = "", service_s: float = SERVICE_S, truth: str | None = None) -> Task:
        """Add one task found by a scan (or any other source) and plan it in."""
        t = Task(id=f"D{self._next_id:02d}", kind="suspect", x=x, y=y, area=area, service_s=service_s, note=note)
        if truth:
            self.truth[t.id] = truth
        self._next_id += 1
        self.tasks[t.id] = t
        if not self.running:
            self.phase = "idle"
            self.replan()
            self.message = f"{sum(x.status == 'pending' for x in self.tasks.values())} tasks pending. {self._plan_summary()}"
        self._changed()
        return t

    def clear(self) -> None:
        if self.running:
            raise RuntimeError("The queue is running. Abort it first.")
        self.tasks, self.flown, self.plan, self._next_id = {}, [], None, 1
        self.truth = {}
        self.handoff = None
        self.phase = "idle"
        self.message = "No tasks. Sweep an area or generate suspects to fill the queue."
        self._changed()

    def replan(self) -> QueuePlan:
        pending = [t for t in self.tasks.values() if t.status == "pending"]
        self.plan = plan_queue(pending, self.model, self.service_alt_m)
        for tid in self.plan.unreachable:
            t = self.tasks[tid]
            t.status, t.note = "failed", "Out of range: can't reach it and return with the reserve on one battery"
        base = len(self.flown)
        for leg in self.plan.legs:
            leg.index += base
            for tid in leg.task_ids:
                self.tasks[tid].leg = leg.index
        self._changed()
        return self.plan

    def _plan_summary(self) -> str:
        p = self.plan
        if not p or not p.legs:
            return "Nothing left to fly."
        stops = len(p.legs) - 1
        return f"{len(p.legs)} leg{'s' if len(p.legs) != 1 else ''}, {stops} charge stop{'s' if stops != 1 else ''}."

    # -- running ---------------------------------------------------------------------
    def todo(self, sensor: str) -> list[Task]:
        """Suspects that still need a reading from this sensor."""
        return [t for t in self.tasks.values() if t.status != "failed" and not any(r["sensor"] == sensor for r in t.readings)]

    def set_sensor(self, sensor: str) -> None:
        """Point the queue at a confirm sensor: every suspect without a reading
        from it is pending again, the rest count as done for this run."""
        if sensor not in SENSORS or SENSORS[sensor].role != "confirm":
            raise ValueError(f"{sensor!r} is not a confirm sensor. Use one of {list(CONFIRM_ORDER)}.")
        if self.running:
            raise RuntimeError("The queue is running. Abort it first.")
        if sensor != self.sensor:
            self.sensor = sensor
            self.flown = []
        for t in self.tasks.values():
            if t.status == "failed":
                continue
            has = any(r["sensor"] == sensor for r in t.readings)
            t.status, t.sensor = ("done" if has else "pending"), sensor
            if not has:
                t.attempts = 0
        self.replan()

    def next_sensor(self) -> str | None:
        """The first confirm sensor in the plan's order that still has suspects to read."""
        if not self.tasks:
            return None
        return next((s for s in CONFIRM_ORDER if s not in self.skipped and self.todo(s)), None)

    def start(self, sensor: str | None = None) -> None:
        if self.running:
            raise RuntimeError("Already running")
        sensor = sensor or self.sensor
        if sensor != self.sensor or not any(t.status == "pending" for t in self.tasks.values()):
            self.set_sensor(sensor)
        if not any(t.status == "pending" for t in self.tasks.values()):
            raise RuntimeError(f"No suspects need a {SENSORS[sensor].name.lower()} reading. Sweep an area or generate suspects first.")
        if self.link.flying:
            raise RuntimeError("The drone is already flying")
        if not getattr(self.link, "connected", True):
            raise RuntimeError("The vehicle is not connected")
        self.abort_requested = False
        self.phase = "flying"
        self.runs += 1
        self._runner = asyncio.create_task(self._run())

    def abort(self) -> None:
        if not self.running:
            raise RuntimeError("Not running")
        self.abort_requested = True
        if self.link.flying:
            self.link.return_to_dock()
        self.message = "Abort: returning to the dock, the queue stops after landing"
        self._changed()

    async def _run(self) -> None:
        try:
            if not await self.rack.mount(self.sensor, lambda: self.abort_requested):
                self.phase, self.message = "aborted", "Aborted during the sensor swap. Remaining tasks are pending."
                return
            if self.plan is None:
                self.replan()
            while True:
                leg = next((x for x in self.plan.legs if x.status == "planned"), None)
                if leg is None:
                    break
                # The dock charges passively; wait only if the pack is short of this leg plus the reserve.
                await self.wait_for_charge(leg.est.mah, f"leg {leg.index}")
                if self.abort_requested:
                    self.phase = "aborted"
                    self.message = "Aborted while charging. Remaining tasks are pending."
                    return
                ok = await self._fly_leg(leg)
                if not ok:
                    self.phase = "failed"
                    return
                if self.abort_requested:
                    self.phase = "aborted"
                    self.message = "Aborted. The drone is on the dock; remaining tasks are pending."
                    self._log(self.message, vitals.WARNING)
                    return
                if leg.status != "done":
                    # Tasks came back to the queue: plan what's left again.
                    self.replan()
            self.replan()
            done = sum(t.status == "done" for t in self.tasks.values())
            failed = sum(t.status == "failed" for t in self.tasks.values())
            self.phase = "done"
            self.message = f"Queue finished: {done} done, {failed} failed, in {len(self.flown)} leg{'s' if len(self.flown) != 1 else ''}."
            self._log(self.message, vitals.NOTICE)
        except Exception as e:  # noqa: BLE001
            log.exception("Task queue failed")
            self.phase = "failed"
            self.message = f"Queue stopped: {e}"
            self._log(self.message, vitals.ERROR)
        finally:
            for t in self.tasks.values():
                if t.status == "active":
                    t.status = "pending"
            self.replan()  # whatever is still pending gets a fresh plan for the next run

    async def _fly_leg(self, leg: LegPlan) -> bool:
        stops = [(tid, self.tasks[tid].x, self.tasks[tid].y, self.tasks[tid].service_s) for tid in leg.task_ids]
        mission = leg_mission(leg.index, stops, self.model.cruise_alt_m, self.service_alt_m, self.model.cruise_ms)
        for tid in leg.task_ids:
            self.tasks[tid].attempts += 1
        leg.status = "flying"
        self.phase = "flying"
        self.message = f"Leg {leg.index}: {len(leg.task_ids)} tasks, predicted {round(leg.est.mah)} mAh ({round(leg.est.time_s / 60, 1)} min)"
        self._log(self.message)
        async with self.charger.launching():
            self.link.start_leg(mission)
        guard_fired = False
        p = LegProgress()
        while True:
            p = self.link.leg_progress()
            self._apply(leg, p)
            n_done = sum(self.tasks[tid].status == "done" for tid in leg.task_ids)
            doing = f"{p.active_task} in progress" if p.active_task else "returning to the dock" if p.returning else "in transit"
            msg = f"Leg {leg.index}: {n_done} of {len(leg.task_ids)} tasks done, {doing}"
            if msg != self.message and not self.abort_requested:
                self.message = msg
                self._changed()
            tel = self.link.telemetry()
            if not guard_fired and not p.returning and tel.get("armed") and tel.get("battery_pct", 100) < GUARD_PCT:
                guard_fired = True
                self._log(f"Leg {leg.index}: battery {tel['battery_pct']:.0f}% is under the {GUARD_PCT:.0f}% guard, returning to the dock early", vitals.WARNING)
                self.link.return_to_dock()
            if p.finished and not self.link.flying:
                break
            await asyncio.sleep(POLL_S)
        p = self.link.leg_progress()
        self._apply(leg, p)
        done = [tid for tid in leg.task_ids if self.tasks[tid].status == "done"]
        leg.actual = {
            "tasks_done": len(done),
            "flight_s": None if p.flight_s is None else round(p.flight_s),
            "mah": None if p.consumed_mah is None else round(p.consumed_mah),
            "landed_from_dock_m": self.link.telemetry().get("dock_distance_m"),
        }
        if p.consumed_mah and leg.est.mah:
            leg.actual["mah_vs_plan"] = round(p.consumed_mah / leg.est.mah, 2)
        for tid in leg.task_ids:
            t = self.tasks[tid]
            if t.status != "done":
                if t.attempts >= MAX_ATTEMPTS:
                    t.status, t.note = "failed", f"Not completed after {t.attempts} tries"
                else:
                    t.status, t.note = "pending", "Leg ended before this task; it will be planned again"
        if not p.ok:
            leg.status = "failed"
            self.message = f"Leg {leg.index} failed: {p.message}"
        elif self.abort_requested:
            leg.status = "aborted"
        elif guard_fired or len(done) < len(leg.task_ids):
            leg.status = "cut_short"
        else:
            leg.status = "done"
        self.flown.append(leg)
        self._log(f"Leg {leg.index} {leg.status.replace('_', ' ')}: {len(done)} of {len(leg.task_ids)} tasks done, "
                  f"{leg.actual['mah'] if leg.actual['mah'] is not None else '?'} mAh used (plan {round(leg.est.mah)})")  # fmt: skip
        self._changed()
        return p.ok

    def _apply(self, leg: LegPlan, p: LegProgress) -> None:
        changed = False
        for tid in leg.task_ids:
            t = self.tasks[tid]
            want = "done" if tid in p.done_tasks else "active" if tid == p.active_task else t.status if t.status != "active" else "pending"
            if want != t.status:
                t.status, t.leg = want, leg.index
                changed = True
                if want == "done":
                    t.note = ""
                    self._read(t)
        if changed:
            self._changed()

    def thermal_readings(self, task_ids: list[str]) -> int:
        """A sweep in a good thermal window read these suspects (once each)."""
        s = SENSORS["thermal_read"]
        n = 0
        for tid in task_ids:
            t = self.tasks[tid]
            if any(r["sensor"] == s.id for r in t.readings):
                continue
            positive = simulate_reading(s, self.truth.get(t.id), self._rng)
            t.p_mine = update(t.p_mine, s, positive)
            t.readings.append({"sensor": s.id, "positive": positive, "p_after": round(t.p_mine, 3)})
            n += 1
        if n:
            self._log(f"Thermal re-sweep: {n} suspect(s) read with good thermal contrast")
            self._changed()
        return n

    def _read(self, t: Task) -> None:
        """The mounted confirm sensor's reading at this suspect (a mock-up in this build)."""
        s = SENSORS[self.sensor]
        if any(r["sensor"] == s.id for r in t.readings):
            return
        positive = simulate_reading(s, self.truth.get(t.id), self._rng)
        t.p_mine = update(t.p_mine, s, positive)
        t.readings.append({"sensor": s.id, "positive": positive, "p_after": round(t.p_mine, 3)})

    async def wait_for_charge(self, flight_mah: float, what: str, should_stop=None) -> bool:
        """Wait on the dock until the pack holds enough for a flight of flight_mah
        plus the landing reserve. The dock charges passively (charger.py); this
        only waits. Returns False if aborted while waiting."""
        need = need_pct(self.model, flight_mah)

        def waiting(msg: str) -> None:
            if self.phase != "charging" or msg != self.message:
                self.phase, self.message = "charging", msg
                self._changed()

        ok = await self.charger.wait_for(need, what, waiting, should_stop or (lambda: self.abort_requested))
        if self.phase == "charging":
            self.phase = "flying"
            self._changed()
        return ok

    # -- reading ---------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        tasks = list(self.tasks.values())
        counts = {s: sum(t.status == s for t in tasks) for s in ("pending", "active", "done", "failed")}
        flown = {id(leg) for leg in self.flown}
        current = [leg for leg in (self.plan.legs if self.plan else []) if id(leg) not in flown]
        remaining = [leg for leg in current if leg.status == "planned"]
        legs = [leg.to_json(self.model, self.tasks, self.site) for leg in self.flown + current]
        return {
            "version": self.version,
            "phase": self.phase,
            "running": self.running,
            "message": self.message,
            "counts": counts,
            "tasks": [t.to_json(self.site) for t in tasks],
            "legs": legs,
            "runs": self.runs,
            "sensor": self.sensor,
            "skipped": sorted(self.skipped),
            "handoff": self.handoff,
            "rack": self.rack.snapshot(),
            "remaining": {
                "legs": len(remaining),
                # Every remaining leg needs a charge first, except the very first leg of the queue.
                "charge_stops": max(len(remaining) - (0 if self.flown else 1), 0),
                "time_s": round(sum(leg.est.time_s + leg.charge_after_s for leg in remaining)),
                "mah": round(sum(leg.est.mah for leg in remaining)),
            },
            "charge": self.charger.snapshot(),
            "energy": self.model.describe(),
            "service": {"alt_m": self.service_alt_m, "guard_pct": GUARD_PCT},
        }
