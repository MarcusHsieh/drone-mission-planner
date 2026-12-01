"""A simulated time of day, for the thermal camera.

Thermal finds objects because they heat and cool at a different rate from the
soil, so it works best in the hours around sunrise and sunset, when the
ground is changing temperature fastest, and badly around midday (sun glare,
and thermal crossover, when object and soil read the same). The windows below
follow the flights in Butt et al. 2024 (6-10 AM and 5-10 PM worked; midday
was unusable). They are placeholders like the rest of the sim.

The clock runs CLOCK_SPEEDUP times faster than real time (default 60: one
simulated minute per second) and can be set from the Plan panel or the API,
so a demo can jump to dusk. The planner notices when a good thermal window
opens and the app asks the agent to offer a second sweep (main.py).
"""

from __future__ import annotations

import os
import time

CLOCK_SPEEDUP = float(os.getenv("CLOCK_SPEEDUP", "60"))
START_HOUR = float(os.getenv("CLOCK_START_HOUR", "12.5"))  # a demo starts at 12:30, in the midday thermal slump

# (start hour, end hour, quality, what to say)
WINDOWS = [
    (0.0, 5.5, "fair", "night: the ground is cooling slowly, contrast is weak"),
    (5.5, 9.5, "good", "morning: the ground is heating fast, best thermal contrast"),
    (9.5, 11.0, "fair", "late morning: contrast fading toward crossover"),
    (11.0, 16.0, "poor", "midday: sun glare and thermal crossover"),
    (16.0, 17.0, "fair", "afternoon: contrast coming back"),
    (17.0, 21.0, "good", "evening: the ground is cooling fast, best thermal contrast"),
    (21.0, 24.0, "fair", "night: the ground is cooling slowly, contrast is weak"),
]
THERMAL_P = {"good": 0.8, "fair": 0.45, "poor": 0.1}  # P(thermal detects an object under the camera)


class SimClock:
    def __init__(self, hour: float = START_HOUR, speedup: float = CLOCK_SPEEDUP) -> None:
        self.speedup = speedup
        self._set(hour)
        self.windows_opened = 0  # counts good windows entered, so the app can prompt once per window
        self._last_quality = self.window()[2]
        self._last_day = 0

    def _set(self, hour: float) -> None:
        self._base_h = hour
        self._t0 = time.monotonic()

    def set(self, hour: float | None = None, speedup: float | None = None) -> None:
        if speedup is not None:
            self._base_h, self._t0 = self.hours(), time.monotonic()
            self.speedup = speedup
        if hour is not None:
            # Keep the day count moving forward so a jump into a window counts as a new one.
            days = int(self.hours() // 24)
            if hour % 24 < self.hours() % 24:
                days += 1
            self._set(days * 24 + hour % 24)
            self._last_quality = None  # a jump into a good window counts as a new window, even from another good one
        self.tick()

    def hours(self) -> float:
        """Simulated hours since the start of day 0."""
        return self._base_h + (time.monotonic() - self._t0) * self.speedup / 3600

    def window(self) -> tuple[float, float, str, str]:
        h = self.hours() % 24
        return next(w for w in WINDOWS if w[0] <= h < w[1])

    def tick(self) -> None:
        """Call often: counts each time a good thermal window opens."""
        q = self.window()[2]
        if q == "good" and self._last_quality != "good":
            self.windows_opened += 1
        self._last_quality = q

    def snapshot(self) -> dict:
        self.tick()
        h = self.hours()
        start, end, quality, why = self.window()
        nxt = next((w for w in WINDOWS + [(s + 24, e + 24, q, y) for s, e, q, y in WINDOWS]
                    if w[2] == "good" and w[0] > h % 24), None)  # fmt: skip
        return {
            "day": int(h // 24) + 1,
            "time": f"{int(h % 24):02d}:{int((h % 1) * 60):02d}",
            "hour": round(h % 24, 3),
            "speedup": self.speedup,
            "thermal": quality,
            "thermal_p": THERMAL_P[quality],
            "why": why,
            "window_ends": f"{int(end % 24):02d}:{int((end % 1) * 60):02d}",
            "next_good": None if quality == "good" or nxt is None else f"{int(nxt[0] % 24):02d}:{int((nxt[0] % 1) * 60):02d}",
            "windows_opened": self.windows_opened,
        }
