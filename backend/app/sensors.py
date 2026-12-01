"""The sensors the drone can carry, the dock's sensor rack, and how readings
move a suspect's probability.

One small drone carries one swappable sensor at a time (they are heavy) plus
the downward RGB camera, which is always on board. The dock holds the others
and the drone swaps on the dock between flights (D13). In this build:

- the swap is simulated: the mounted sensor changes after SWAP_S seconds on
  the dock (scaled by SIM_SPEEDUP), with a log line. No latch or bay model.
- every sensor is a mock-up, the cameras included: the sweep "camera" is
  footprint geometry over the placed objects (scan.py), and the thermal,
  magnetometer and GPR readings are drawn from the simulation's ground truth
  with the hit rates below.

Readings update each suspect's probability with Bayes' rule in odds form,
using each sensor's true positive and false positive rates (`tp`, `fp`). The
planner only knows those two numbers, not what the object really is. The
simulation draws readings from per-class hit rates (`p_hit`), which is where
"the magnetometer misses plastic mines and lights up on scrap" lives.

All rates are placeholders chosen to show the shape of the problem, not
measurements. Sources for the shape (see docs/concepts/sensors.md): metal
clutter dominated the magnetometer hits in Yoo et al. 2021 (DMZ survey, all
9 anomalies were rebar, cans, shells, pipes or nothing); thermal is weak on
small plastic anti-personnel mines and at thermal crossover (Gallagher et al.
2025); RGB only sees what is on the surface.
"""

from __future__ import annotations

import asyncio
import math
import os
import random
from dataclasses import dataclass, field
from typing import Literal

from . import config

# What a placed object really is (simulation ground truth, hidden from the planner).
Truth = Literal["mine_metal", "mine_plastic", "clutter_metal", "clutter_other"]
MINES: tuple[Truth, ...] = ("mine_metal", "mine_plastic")

SWAP_S = float(os.getenv("SENSOR_SWAP_S", "90"))  # time on the dock to set one sensor down and pick up another
PRIOR_P = 0.5  # a sweep detection's starting probability (stands in for the detector's confidence)


@dataclass(frozen=True)
class Sensor:
    id: str
    name: str
    mount: Literal["fixed", "module"]
    role: Literal["sweep", "confirm"]
    simulated: bool  # readings are a mock-up, not a real sensor model
    alt_m: float  # working height above the ground
    swath_m: float  # strip width read in one pass (full-path estimates)
    speed_ms: float  # ground speed while reading
    tp: float  # P(positive | mine), what the planner assumes
    fp: float  # P(positive | not a mine), what the planner assumes
    p_hit: dict[str, float] = field(default_factory=dict)  # simulation: P(positive | true class)
    sees: str = ""

    def to_json(self) -> dict:
        return {
            "id": self.id, "name": self.name, "mount": self.mount, "role": self.role,
            "simulated": self.simulated, "alt_m": self.alt_m, "swath_m": self.swath_m,
            "speed_ms": self.speed_ms, "tp": self.tp, "fp": self.fp, "sees": self.sees,
        }  # fmt: skip


SENSORS: dict[str, Sensor] = {
    s.id: s
    for s in (
        Sensor("rgb", "RGB camera", "fixed", "sweep", True, 15.0, 15.0, 5.0, 0.0, 0.0,
               sees="Anything visible on the surface. Misses what grass, dust or camouflage hides."),
        Sensor("thermal", "Thermal camera", "module", "sweep", True, 15.0, 15.0, 5.0, 0.0, 0.0,
               sees="Objects that heat and cool unlike the soil, plastic too. Best near dawn and dusk; blind at thermal crossover."),
        Sensor("thermal_read", "Thermal (dawn/dusk re-sweep)", "module", "sweep", True, 15.0, 15.0, 5.0, 0.8, 0.4,
               p_hit={"mine_metal": 0.8, "mine_plastic": 0.8, "clutter_metal": 0.5, "clutter_other": 0.3},
               sees="A reading from a sweep in a good thermal window: buried or surface objects that hold heat differently from the soil."),
        Sensor("magnetometer", "Magnetometer", "module", "confirm", True, 1.0, 1.0, 1.0, 0.55, 0.5,
               p_hit={"mine_metal": 0.9, "mine_plastic": 0.1, "clutter_metal": 0.9, "clutter_other": 0.05},
               sees="Ferrous metal within about 1 m. Misses plastic and minimum-metal mines; scrap metal looks the same."),
        Sensor("gpr", "Ground-penetrating radar", "module", "confirm", True, 0.5, 0.5, 0.5, 0.85, 0.3,
               p_hit={"mine_metal": 0.85, "mine_plastic": 0.85, "clutter_metal": 0.4, "clutter_other": 0.2},
               sees="Buried or surface objects that differ from the soil, metal or plastic. Rocks, roots and wet soil give false alarms."),
    )  # fmt: skip
}
SWEEP_SENSORS = ("rgb", "thermal")
CONFIRM_ORDER = ("magnetometer", "gpr")  # the plan's order: cheap and quick first, then the slow one


def update(p: float, sensor: Sensor, positive: bool) -> float:
    """Bayes in odds form: one reading moves the probability that this is a mine."""
    p = min(max(p, 1e-4), 1 - 1e-4)
    lr = sensor.tp / sensor.fp if positive else (1 - sensor.tp) / (1 - sensor.fp)
    odds = p / (1 - p) * lr
    return odds / (1 + odds)


def simulate_reading(sensor: Sensor, truth: str | None, rng: random.Random) -> bool:
    """A mock reading from the simulation's ground truth (a coin flip if unknown)."""
    p = sensor.p_hit.get(truth, 0.5) if truth else 0.5
    return rng.random() < p


class SensorRack:
    """Which swappable sensor is on the drone; the rest wait on the dock."""

    def __init__(self, mounted: str = "thermal", log=None) -> None:
        self.mounted = mounted
        self.swapping_to: str | None = None
        self.swaps = 0
        self._log = log or (lambda *_: None)

    async def mount(self, sensor_id: str, should_stop=lambda: False) -> bool:
        """Swap on the dock if the drone isn't already carrying this sensor.
        Returns False if stopped during the swap (the old sensor stays on)."""
        s = SENSORS[sensor_id]
        if s.mount == "fixed" or sensor_id == self.mounted:
            return True
        old = SENSORS[self.mounted].name
        self.swapping_to = sensor_id
        self._log(f"Sensor swap on the dock: {old} down, {s.name} up (simulated, {SWAP_S:.0f} s)")
        try:
            left = SWAP_S / max(config.SIM_SPEEDUP, 1.0)
            while left > 0:
                if should_stop():
                    self._log("Sensor swap stopped; the old sensor stays on")
                    return False
                await asyncio.sleep(min(0.2, left))
                left -= 0.2
            self.mounted = sensor_id
            self.swaps += 1
            self._log(f"{s.name} latched")
            return True
        finally:
            self.swapping_to = None

    def snapshot(self) -> dict:
        return {
            "mounted": self.mounted,
            "swapping_to": self.swapping_to,
            "swap_s": SWAP_S,
            "sensors": [
                {**s.to_json(), "where": "fixed" if s.mount == "fixed" else "drone" if s.id == self.mounted else "dock"}
                for s in SENSORS.values()
                if s.id != "thermal_read"
            ],
        }


def full_path_estimate(area_m2: float, sensor: Sensor, model) -> dict:
    """Covering a whole area with a strip sensor: length, time and batteries.
    Hover current stands in for slow, low flight (placeholder model)."""
    length_m = area_m2 / sensor.swath_m
    time_s = length_m / sensor.speed_ms
    mah = model.hover_a * 1000 * time_s / 3600 * model.margin
    batteries = max(1, math.ceil(mah / model.usable_mah))
    return {
        "sensor": sensor.id,
        "length_m": round(length_m),
        "time_s": round(time_s),
        "mah": round(mah),
        "batteries": batteries,
        "fits_one_battery": mah <= model.usable_mah,
    }
