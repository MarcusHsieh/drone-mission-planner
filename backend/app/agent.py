"""Chat agent: Claude with tool calls on top of the deterministic planner.

The agent never computes geometry or waypoints itself. It can only call the
tools below, which run the same code the UI buttons use, so everything it
does shows up on the map and can be undone by hand.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

import anthropic

from . import config
from .energy import estimate_leg
from .state import MissionState
from .survey_site import Site

log = logging.getLogger("agent")

AREA_IDS = {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_areas",
        "description": "List the site's survey areas with their number, name, size, cell count and distance from the dock. Use when you need site facts you don't already have.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "select_area",
        "description": "Add or remove survey areas from the selection, as 3 m grid cells. Returns the resulting groups.",
        "input_schema": {
            "type": "object",
            "properties": {
                "areas": AREA_IDS,
                "mode": {"type": "string", "enum": ["add", "remove"], "description": "Default add."},
            },
            "required": ["areas"],
            "additionalProperties": False,
        },
    },
    {
        "name": "clear_selection",
        "description": "Remove every selected cell (and every path preview). Use when the user wants to start over or sweep something else instead of the current selection.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_groups",
        "description": "Get the current groups of connected selected cells with their stats (cells, area, size, survey areas touched, preview path length and time if previewed) and the totals.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "focus_map",
        "description": "Pan and zoom the user's map. Give survey area numbers, or group ids, or nothing to fit the whole selection.",
        "input_schema": {
            "type": "object",
            "properties": {
                "areas": AREA_IDS,
                "group_ids": {"type": "array", "items": {"type": "integer"}},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "plan_scan",
        "description": (
            "Plan a sweep (scan run) that looks for suspect objects: replaces the selection with the given survey areas, "
            "plans the coverage path, focuses the map, and estimates the energy against one battery. A sweep too big for "
            "one battery is split into legs that each fit, with a charge stop on the dock between them (sweep_legs). "
            "A Fly button appears under your reply."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"areas": AREA_IDS},
            "required": ["areas"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_tasks",
        "description": (
            "The suspect task queue and sweep results: how many suspects sweeps have found (never the hidden "
            "placed targets or their positions), task counts by status, and the "
            "planned confirm legs with charge stops."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "plan_confirm",
        "description": (
            "Plan a confirm run with one sensor (magnetometer or gpr; default: the next one in the plan): a low revisit of every "
            "suspect that has no reading from that sensor yet, in legs that each fit on one battery, with charge stops between "
            "them. Returns the legs, the sensor swap needed on the dock first (if any), and the full-path alternative (covering "
            "the whole selection with that sensor) with its length, time and batteries. Full-path runs are estimate-only for now. "
            "A Fly button for this run appears under your reply."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"sensor": {"type": "string", "enum": ["magnetometer", "gpr"]}},
            "additionalProperties": False,
        },
    },
    {
        "name": "start_flight",
        "description": (
            "Start a flight the user asked for in their own message (for example 'go', 'fly it', 'run the magnetometer on the "
            "suspects'). Only for a plan you offered earlier in this conversation (plan_scan / preview_path for a sweep, "
            "plan_confirm for that sensor). Never call it on an automatic update or because it seems like the next step."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "what": {"type": "string", "enum": ["sweep", "confirm"]},
                "sensor": {"type": "string", "enum": ["magnetometer", "gpr"]},
            },
            "required": ["what"],
            "additionalProperties": False,
        },
    },
    {
        "name": "skip_stage",
        "description": (
            "Skip a stage of the survey plan, or bring a skipped one back (skip=false), when the user asks (for example to keep "
            "a demo short). Stages: resweep (the dawn/dusk thermal re-sweep), magnetometer, gpr. The sweep and the map can't be "
            "skipped. Returns the plan's stages."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "stage": {"type": "string", "enum": ["resweep", "magnetometer", "gpr"]},
                "skip": {"type": "boolean"},
            },
            "required": ["stage"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hand_off_map",
        "description": (
            "Hand off the probability map when the user asks (for example 'hand off the map', 'we're done, show the results'). "
            "Marks the plan's last stage done and opens the results view in the app: every suspect with its probability and "
            "readings, the areas surveyed with nothing found, and a GeoJSON download. Stages not done (or skipped) are listed; "
            "say so. Not on an automatic update."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "preview_path",
        "description": "Plan coverage passes over groups (split around concave corners and gaps, best sweep angle) and return length and estimated flight time. Omit group_ids to preview every group.",
        "input_schema": {
            "type": "object",
            "properties": {"group_ids": {"type": "array", "items": {"type": "integer"}}},
            "additionalProperties": False,
        },
    },
]


def system_prompt(site: Site) -> str:
    areas = "\n".join(
        f"- Area {a['area']} ({a['name']}): {a['area_m2']} m2, {a['size_m'][0]} x {a['size_m'][1]} m, {a['distance_from_dock_m']} m from the dock"
        for a in site.area_summary()
    )
    return f"""You are the mission-planning assistant in a drone survey app. The site is {site.name}.
The drone docks and charges on the south edge of the field. The map shows a 3 m grid anchored at the dock.
The user selects grid cells to sweep; connected cells form numbered groups (Group 1, Group 2, ...).

Survey areas:
{areas}
"The field" or "the whole field" means every area.

How to work:
- Act through the tools. Never invent coordinates, areas, distances or times; quote the numbers tools return.
- For a request like "select the west field": select_area for that area, focus_map on it, then preview_path, then reply.
- "Add" means keep the existing selection. A new request that doesn't say "add" or "also" replaces it: call clear_selection first.
- If a request is ambiguous or not possible (an area that doesn't exist), say so instead of guessing.
- After plan_scan (when it fits one battery), preview_path or plan_confirm, the app shows a Fly button under your reply; mention it in one short phrase ("press Fly when ready").
- start_flight: only when the user's own message clearly asks to fly a plan you already offered ("go", "fly it", "start the magnetometer run"). If they ask to fly something you haven't planned, plan it first and let them confirm. Automatic updates never start flights. After start_flight succeeds, say what is flying.

The survey plan (the Plan panel), for surface-laid mine survey; the drone only detects and maps, it never touches anything:
1. Sweep the area with the RGB camera (always on board) and the thermal camera. Every object it passes over becomes a suspect; mines and clutter look alike.
2. Thermal re-sweep: fly the same sweep again in a good thermal window (dawn 05:30-09:30 or dusk 17:00-21:00, simulated clock). It gives each suspect it passes over a thermal reading, which moves its probability. Midday is poor (glare, thermal crossover). If the window isn't open, say when it opens and that the magnetometer can fly meanwhile. When a window opens the app tells you; offer the re-sweep by calling preview_path (the same selection) so a Fly button appears.
3. Magnetometer on the suspects (swap on the dock first): fast, but it only sees ferrous metal, misses plastic mines and lights up on scrap.
4. GPR on the suspects (swap again): sees plastic and metal, slower, false alarms from rocks and roots.
5. Hand off the probability map. Each reading raises or lowers a suspect's probability. Never call an area "cleared": say "surveyed, nothing found".
When the user asks to hand off the map (or to see the results), call hand_off_map; it works at any point once there are suspects, and lists stages not done. Messages starting "[Since your last reply: ...]" tell you what the user did in the app (for example skipping a stage): don't offer a skipped stage again unless asked.
Stages 2 to 4 can be skipped (skip_stage) when the user asks, for example for a short demo; plan_confirm then picks the next stage that isn't skipped. get_tasks shows the clock, the thermal quality now and the skipped stages.
The drone carries one swappable sensor at a time; swaps happen on the dock and take about a minute and a half. When offering a confirm stage, give the choice: suspects only (recommended, quote legs and time) or the full path (quote full_path length, time and batteries; say it isn't flyable yet: it needs a low strip coverage path that isn't built). Every sensor in this build is simulated, the cameras included; say so if asked.
- The user places hidden targets on the map (simulated surface-laid objects). Their positions are hidden from you and from the planner until a sweep finds them.
- A sweep (the only kind of coverage flight) flies a coverage path with the camera on. For "sweep the east field", "survey the east field" or "scan the east field" call plan_scan. If it doesn't fit on one battery, it flies as several legs with a charge stop between each (sweep_legs, charge_stops): say how many legs and roughly how long each is. The user presses Fly once for all of them.
- Found objects become suspects (pending tasks). For "confirm what we found" call plan_confirm and report the legs and charge stops. The user presses Fly (or Run queue in the Tasks panel).
- Use get_tasks for status. Battery numbers come from an uncalibrated placeholder model; call them estimates.

Reply in plain text, 1 to 3 short sentences, using the numbers from the tools (area in m2, path length in m, time in minutes and seconds)."""


class Agent:
    def __init__(self, site: Site, state: MissionState, tasks=None, field=None) -> None:
        self.site = site
        self.state = state
        self.tasks = tasks  # task_queue.TaskQueue, for the divot tools
        self.field = field  # scan.DivotField
        self.messages: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        # Set by main.py: start_sweep() and start_confirm(sensor), run on the app's event loop.
        self.flights = None
        self._offers: set[tuple[str, str | None]] = set()  # plans offered with a Fly button in this conversation
        self._user_turn = True  # False while answering an automatic update
        self._notes: list[str] = []  # things the user did in the app since the last turn (skips), told on the next turn
        self._system = system_prompt(site)
        self._client: anthropic.Anthropic | None = None

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY or None)
        return self._client

    def reset(self) -> None:
        with self.lock:
            self.messages = []
            self._offers = set()
            self._notes = []

    def stage_skipped(self, stage: str, skip: bool) -> None:
        """The user skipped (or brought back) a stage in the Plan panel: an offer for
        it lapses, and the next turn tells the model so it doesn't offer it again."""
        self._drop_offer(stage)
        names = {"resweep": "the thermal re-sweep", "magnetometer": "the magnetometer stage", "gpr": "the GPR stage"}
        self._notes.append(f"The user {'skipped' if skip else 'brought back'} {names.get(stage, stage)} in the Plan panel.")

    def _drop_offer(self, stage: str) -> None:
        # A re-sweep is offered as a sweep (preview_path), so skipping it drops the sweep offer too.
        self._offers.discard(("sweep", None) if stage == "resweep" else ("confirm", stage))

    def _offer(self, actions: list[dict], what: str, **extra) -> None:
        actions.append({"type": "offer_fly", "what": what, **extra})
        self._offers.add((what, extra.get("sensor")))

    # -- tools ---------------------------------------------------------------
    def _groups_brief(self) -> dict:
        snap = self.state.snapshot(include_cells=False)
        return {
            "total_cells": snap["total_cells"],
            "total_area_m2": snap["total_area_m2"],
            "groups": [
                {k: g[k] for k in ("id", "label", "cell_count", "area_m2", "size_m", "areas", "farthest_from_dock_m", "preview")}
                for g in snap["groups"]
            ],
            "route": snap["route"],
        }

    def run_tool(self, name: str, args: dict, actions: list[dict]) -> dict:
        if name == "list_areas":
            return {"areas": self.site.area_summary()}
        if name == "select_area":
            ids, err = self._area_ids(args.get("areas"))
            if err:
                return err
            cells = set().union(*[self.site.area_cells(a) for a in ids])
            mode = args.get("mode", "add")
            changed = self.state.edit("remove" if mode == "remove" else "add", cells)
            return {"cells_in_areas": len(cells), "cells_changed": changed, **self._groups_brief()}
        if name == "clear_selection":
            n = self.state.clear()
            self.state.clear_previews()
            return {"cleared_cells": n}
        if name == "get_groups":
            return self._groups_brief()
        if name == "focus_map":
            bounds = self._focus_bounds(args)
            if bounds is None:
                return {"error": "Nothing to focus on: no such area or group, or the selection is empty."}
            actions.append({"type": "focus", "bounds": bounds})
            return {"ok": True}
        if name == "plan_scan":
            return self._plan_scan(args, actions)
        if name == "get_tasks":
            return self._tasks_brief()
        if name == "plan_confirm":
            return self._plan_confirm(args, actions)
        if name == "start_flight":
            out = self._start_flight(args)
            if "started" in out:
                actions.append({"type": "flight_started", "what": out["started"], "sensor": out.get("sensor")})
            return out
        if name == "skip_stage":
            return self._skip_stage(args)
        if name == "hand_off_map":
            return self._hand_off(actions)
        if name == "preview_path":
            ids = args.get("group_ids") or None
            done = self.state.preview(ids)
            if not done:
                return {"error": "No matching groups to preview. Select cells first."}
            actions.append({"type": "preview", "group_ids": done})
            out = {"previewed": done, **self._groups_brief()}
            split = self._sweep_split()
            if split is not None:
                out.update(split)
            if not (split or {}).get("error"):
                self._offer(actions, "sweep")
            return out
        return {"error": f"Unknown tool {name}"}

    def _plan_scan(self, args: dict, actions: list[dict]) -> dict:
        from shapely.ops import unary_union

        ids, err = self._area_ids(args.get("areas"))
        if err:
            return err
        model = self.tasks.model if self.tasks is not None else None
        per_area = []
        cells_all: set = set()
        for h in ids:
            cells = self.site.area_cells(h)
            cells_all |= cells
            if model is not None:
                probe = MissionState(self.site)
                probe.edit("add", cells)
                probe.preview()
                r = probe.route()
                if r:
                    e = estimate_leg(model, r["waypoints"][1:-1], 0.0, model.cruise_alt_m)
                    per_area.append({"area": h, "route_m": round(r["total_m"]), "mah": round(e.mah), "minutes": round(e.time_s / 60, 1)})
        self.state.clear()
        self.state.clear_previews()
        self.state.edit("add", cells_all)
        done = self.state.preview()
        route = self.state.route()
        if not route:
            return {"error": "Nothing to scan there."}
        actions.append({"type": "preview", "group_ids": done})
        parts = [self.site.areas[h].geom.buffer(15) for h in ids]
        actions.append({"type": "focus", "bounds": self.site.lonlat_bounds(unary_union(parts))})
        out: dict[str, Any] = {"areas": ids, "route_m": round(route["total_m"]), "groups": len(done)}
        if model is not None:
            e = estimate_leg(model, route["waypoints"][1:-1], 0.0, model.cruise_alt_m)
            out.update(
                est_minutes=round(e.time_s / 60, 1),
                per_area=per_area,
                note="Energy is an uncalibrated estimate.",
                **(self._sweep_split() or {}),
            )
        if not out.get("error"):
            self._offer(actions, "sweep")
        if self.field is not None:
            out["camera_footprint_m"] = self.field.snapshot()["camera"]["footprint_m"]
        return out

    def _plan_confirm(self, args: dict, actions: list[dict]) -> dict:
        from .stages import stages

        if self.tasks is None:
            return {"error": "The task queue isn't available."}
        if self.tasks.running:
            return {"error": "The queue is already running."}
        if not self.tasks.tasks:
            return {"error": "No suspects yet. Sweep an area first."}
        sensor = args.get("sensor") or self.tasks.next_sensor()
        if sensor is None:
            return {"all_sensors_done": True, "note": "Every suspect has a reading from every confirm sensor: the probability map is ready.", **self._tasks_brief()}
        self.tasks.set_sensor(sensor)
        brief = self._tasks_brief()
        stage = next(s for s in stages(self.field, self.tasks, self.state, self.site) if s["id"] == sensor)
        brief["confirm"] = {
            "sensor": sensor,
            "swap_from": stage["swap_from"],
            "suspects_to_read": stage["todo"],
            "full_path": stage["full_path"],
            "readings_are_simulated": stage["simulated"],
        }
        if brief.get("legs"):
            self._offer(actions, "confirm", sensor=sensor, swap_from=stage["swap_from"], suspects=stage["todo"], full_path=stage["full_path"])
        return brief

    def _hand_off(self, actions: list[dict]) -> dict:
        from .stages import hand_off

        if not self._user_turn:
            return {"error": "Not on an automatic update. Say the map is ready and let the user hand it off."}
        if self.tasks is None or self.field is None:
            return {"error": "The task queue isn't available."}
        try:
            rep = hand_off(self.field, self.tasks, self.state, self.site)
        except (ValueError, RuntimeError) as e:
            return {"error": str(e)}
        actions.append({"type": "show_results"})
        return {
            "handed_off_at": rep["time"], "bands": rep["bands"], "suspects": len(rep["suspects"]),
            "areas_nothing_found": rep["areas_nothing_found"],
            "stages_not_done": [f"{s['title']} ({s['status']})" for s in rep["stages"] if s["status"] != "done"],
            "note": "The results view is open in the app, with a GeoJSON download.",
        }  # fmt: skip

    def _skip_stage(self, args: dict) -> dict:
        from .stages import SKIPPABLE, stages

        stage, skip = args.get("stage"), args.get("skip", True)
        if self.tasks is None or stage not in SKIPPABLE:
            return {"error": f"Only these stages can be skipped: {', '.join(SKIPPABLE)}."}
        if skip and self.tasks.running and self.tasks.sensor == stage:
            return {"error": "That stage is flying. The user can abort it first."}
        (self.tasks.skipped.add if skip else self.tasks.skipped.discard)(stage)
        if skip:
            self._drop_offer(stage)
        return {"stages": [{"id": s["id"], "status": s["status"]} for s in stages(self.field, self.tasks, self.state, self.site)]}

    def _start_flight(self, args: dict) -> dict:
        import asyncio

        what, sensor = args.get("what"), args.get("sensor")
        if not config.AGENT_CAN_FLY:
            return {"error": "Starting flights from the chat is turned off (AGENT_CAN_FLY). Ask the user to press Fly."}
        if not self._user_turn:
            return {"error": "Not on an automatic update. Offer the flight and let the user decide."}
        if self.flights is None:
            return {"error": "Flights can't be started from here."}
        if what == "confirm":
            sensor = sensor or (self.tasks.sensor if self.tasks else None)
        key = (what, sensor if what == "confirm" else None)
        if key not in self._offers:
            return {"error": f"Plan it first ({'plan_scan or preview_path' if what == 'sweep' else 'plan_confirm'}) so the user sees what will fly."}
        try:
            if what == "sweep":
                r = asyncio.run_coroutine_threadsafe(self.flights.start_sweep(), self.flights.loop).result(10)
            else:
                r = asyncio.run_coroutine_threadsafe(self.flights.start_confirm(sensor), self.flights.loop).result(10)
        except Exception as e:  # noqa: BLE001 - the same refusals the buttons get
            return {"error": str(e)}
        self._offers.discard(key)
        return {"started": what, "sensor": sensor, **(r or {})}

    def _sweep_split(self) -> dict | None:
        """The previewed route against the battery: whether it fits, and the legs it
        flies as if not (sweep_split.py). None without an energy model."""
        from .sweep_split import plan_summary

        model = self.tasks.model if self.tasks is not None else None
        route = self.state.route()
        if model is None or not route:
            return None
        p = plan_summary(route["waypoints"], model)
        out = {"fits_one_battery": p["fits_one_battery"], "est_mah": p["est_mah"], "usable_mah_per_battery": round(model.usable_mah)}
        if p.get("error"):
            out["error"] = p["error"]
        elif not p["fits_one_battery"]:
            out.update(sweep_legs=p["legs"], charge_stops=p["charge_stops"])
        return out

    def _area_ids(self, raw) -> tuple[list[int], dict | None]:
        ids = sorted({int(a) for a in (raw or [])})
        bad = [a for a in ids if a not in self.site.areas]
        if not ids or bad:
            return [], {"error": f"No survey area {bad or ids}. Areas: {sorted(self.site.areas)}."}
        return ids, None

    def _tasks_brief(self) -> dict:
        if self.tasks is None:
            return {"error": "The task queue isn't available."}
        q = self.tasks.snapshot()
        out: dict[str, Any] = {
            "phase": q["phase"],
            "message": q["message"],
            "counts": q["counts"],
            "legs": [
                {k: leg[k] for k in ("index", "status", "task_ids", "distance_m", "time_s", "mah", "end_pct", "charge_after_s")}
                for leg in q["legs"]
            ],
            "remaining": q["remaining"],
        }
        from .stages import bands

        out["sensors"] = {"mounted": self.tasks.rack.mounted, "confirm_sensor": self.tasks.sensor, "next_confirm_sensor": self.tasks.next_sensor()}
        out["probabilities"] = bands(self.tasks.tasks.values())
        out["skipped_stages"] = sorted(self.tasks.skipped)
        if self.field is not None:
            c = self.field.clock.snapshot()
            out["clock"] = {k: c[k] for k in ("day", "time", "thermal", "why", "window_ends", "next_good")}
            f = self.field.snapshot()
            # Only what a real drone would know: how many it found. Misses and true
            # positions are the simulation's ground truth, shown to the user, not to you.
            out["scan"] = {"scans_flown": f["scans"], "scanning": f["scanning"], "suspects_found": f["found"]}
        return out

    def _focus_bounds(self, args: dict) -> list[float] | None:
        from shapely.ops import unary_union

        from .planner import cells_polygon

        if args.get("areas"):
            ids = [int(a) for a in args["areas"] if int(a) in self.site.areas]
            if not ids:
                return None
            return self.site.lonlat_bounds(unary_union([self.site.areas[a].geom.buffer(15) for a in ids]))
        with self.state.lock:
            ids = args.get("group_ids") or list(self.state.groups)
            cells = set().union(*[self.state.groups[g] for g in ids if g in self.state.groups]) if ids else set()
        if not cells:
            return None
        return self.site.lonlat_bounds(cells_polygon(cells).buffer(15))

    # -- flight results ------------------------------------------------------
    def flight_report(self, kind: str, facts: dict) -> str:
        """The turn the app sends when a sweep or confirm run ends, so the agent
        reports it and offers the next step without the user asking."""
        if kind == "thermal_window":
            fs = facts["first_sweep"]
            what = (f"A good thermal window just opened ({facts['time']}, {facts['why']}; it ends at {facts['window_ends']}). "
                    f"The first sweep flew at {fs['time']} with {fs['thermal']} thermal and found {fs['found']} suspect(s).")  # fmt: skip
            nxt = (
                "Offer the thermal re-sweep: call preview_path for the current selection (same areas as the first sweep) and "
                "say a sweep now gives each suspect a thermal reading. Mention it can be skipped."
            )
        elif kind == "sweep_done":
            what = f"Sweep {facts['index']} {'was aborted' if facts.get('aborted') else 'just finished'}: {facts['found']} new suspect(s) found."
            if facts.get("legs", 1) > 1:
                what += f" It flew {facts.get('legs_flown', 0)} of {facts['legs']} legs, charging on the dock between them."
            if facts.get("thermal_readings"):
                what += f" It flew in a good thermal window and read {facts['thermal_readings']} suspect(s) with thermal."
            nxt = (
                "If there are suspects, call plan_confirm (it picks the next sensor) and offer that stage: suspects only "
                "(recommended: the swap, legs and time) or the full path (its estimate; not flyable yet). If nothing was found, "
                "say the swept area showed nothing (never 'cleared') and offer to sweep another area."
            )
        else:
            what = f"The confirm run just ended ({facts['phase']}): {facts['message']}"
            nxt = (
                "Call get_tasks and report how the readings moved the probabilities (likely / unclear / unlikely). If a sensor "
                "in the plan still has suspects to read, call plan_confirm for it and offer it the same way (with the swap). "
                "If every sensor is done (or skipped), say the probability map is ready: the user can press Hand off in the Plan panel or ask you to hand it off."
            )
        if facts.get("resweep"):
            nxt += (
                f" A good thermal window is also open now (until {facts['resweep']['window_ends']}): mention the thermal re-sweep "
                "as an option alongside (the user can press Sweep again in the Plan panel)."
            )
        elif (kind == "sweep_done" and facts.get("clock", {}).get("next_good") and not facts.get("thermal_readings")
              and self.tasks is not None and "resweep" not in self.tasks.skipped):  # fmt: skip
            nxt += f" Also say the thermal re-sweep waits for the next good window at {facts['clock']['next_good']}."
        return (
            "[Automatic update from the app, not typed by the user] "
            f"{what} {nxt} Reply in 1 to 3 short sentences. You cannot start a flight; the user presses Fly."
        )

    # -- loop ----------------------------------------------------------------
    def chat(self, text: str, from_user: bool = True) -> dict:
        with self.lock:
            self._user_turn = from_user
            start_len = len(self.messages)
            if self._notes:
                text = f"[Since your last reply: {' '.join(self._notes)}]\n{text}"
                self._notes = []
            self.messages.append({"role": "user", "content": text})
            actions: list[dict] = []
            trace: list[dict] = []
            usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "calls": 0}
            try:
                reply = self._loop(actions, trace, usage)
            except Exception:
                # Keep the history valid for the next turn.
                del self.messages[start_len:]
                raise
            log.info("agent turn: model=%s calls=%d in=%d out=%d cache_read=%d", config.AGENT_MODEL, usage["calls"], usage["input_tokens"], usage["output_tokens"], usage["cache_read_input_tokens"])
            return {"reply": reply, "actions": actions, "tool_calls": trace, "usage": usage, "model": config.AGENT_MODEL}

    def _loop(self, actions: list[dict], trace: list[dict], usage: dict) -> str:
        for _ in range(config.AGENT_MAX_STEPS):
            resp = self.client.messages.create(
                model=config.AGENT_MODEL,
                max_tokens=4096,
                system=self._system,
                tools=TOOLS,
                messages=self.messages,
                output_config={"effort": config.AGENT_EFFORT},
                cache_control={"type": "ephemeral"},
            )
            usage["calls"] += 1
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                usage[k] += getattr(resp.usage, k, 0) or 0
            # Append the full content (thinking blocks included) unchanged.
            self.messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "refusal":
                return "Sorry, I can't help with that request."
            if resp.stop_reason != "tool_use":
                text = " ".join(b.text for b in resp.content if b.type == "text").strip()
                if resp.stop_reason == "max_tokens":
                    text += " (reply cut short)"
                return text or "Done."
            results = []
            for block in resp.content:
                if block.type != "tool_use":
                    continue
                try:
                    out = self.run_tool(block.name, dict(block.input or {}), actions)
                except Exception as e:  # report tool bugs to the model rather than crash the turn
                    log.exception("tool %s failed", block.name)
                    out = {"error": f"{type(e).__name__}: {e}"}
                trace.append({"name": block.name, "input": block.input, "ok": "error" not in out, "error": out.get("error")})
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(out),
                    **({"is_error": True} if "error" in out else {}),
                })
            self.messages.append({"role": "user", "content": results})
        return "I stopped after too many steps. Try a simpler request."
