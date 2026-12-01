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
            "plans the coverage path, focuses the map, and estimates the energy against one battery. Returns the "
            "route, whether it fits on one battery, and the estimate per area so you can split a scan that doesn't "
            "fit. When it fits, a Fly button appears under your reply; only the user can press it."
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
            "Re-plan the confirm run (a low revisit of each suspect) for every pending task: legs that each fit on one battery, with charge stops "
            "between them. Returns the legs (tasks, distance, time, predicted mAh, battery on landing, charge after) "
            "and the total. A Fly button for the confirm run appears under your reply; only the user can press it."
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
- Flights are started by the user: you cannot fly the drone. After plan_scan (when it fits one battery), preview_path or plan_confirm, the app shows a Fly button under your reply. Mention it in one short phrase ("press Fly when ready"); never say a flight has started.

Sweep and confirm (the Tasks panel). The use case is surface-laid mine survey: the drone only detects and maps, it never touches anything.
- The user places hidden targets on the map (simulated surface-laid objects). Their positions are hidden from you and from the planner until a sweep finds them.
- A sweep (the only kind of coverage flight) flies a coverage path with the camera on. For "sweep the east field", "survey the east field" or "scan the east field" call plan_scan. If it doesn't fit on one battery, say so and offer separate scans (use per_area to group areas that fit). The user presses Fly.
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
            if self.tasks is None:
                return {"error": "The task queue isn't available."}
            if self.tasks.running:
                return {"error": "The queue is already running."}
            self.tasks.replan()
            brief = self._tasks_brief()
            if brief.get("legs"):
                actions.append({"type": "offer_fly", "what": "confirm"})
            return brief
        if name == "preview_path":
            ids = args.get("group_ids") or None
            done = self.state.preview(ids)
            if not done:
                return {"error": "No matching groups to preview. Select cells first."}
            actions.append({"type": "preview", "group_ids": done})
            out = {"previewed": done, **self._groups_brief()}
            fits = self._sweep_fits()
            if fits is False:
                out["fits_one_battery"] = False
            else:
                actions.append({"type": "offer_fly", "what": "sweep"})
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
                est_mah=round(e.mah),
                usable_mah_per_battery=round(model.usable_mah),
                fits_one_battery=e.mah <= model.usable_mah,
                per_area=per_area,
                note="Scans fly as one flight with no charge stops. Energy is an uncalibrated estimate.",
            )
        if out.get("fits_one_battery", True):
            actions.append({"type": "offer_fly", "what": "sweep"})
        if self.field is not None:
            out["camera_footprint_m"] = self.field.snapshot()["camera"]["footprint_m"]
        return out

    def _sweep_fits(self) -> bool | None:
        """Whether the previewed route fits on one battery (None without an energy model)."""
        model = self.tasks.model if self.tasks is not None else None
        route = self.state.route()
        if model is None or not route:
            return None
        return estimate_leg(model, route["waypoints"][1:-1], 0.0, model.cruise_alt_m).mah <= model.usable_mah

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
        if self.field is not None:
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
        if kind == "sweep_done":
            what = f"Sweep {facts['index']} {'was aborted' if facts.get('aborted') else 'just finished'}: {facts['found']} new suspect(s) found."
            nxt = (
                "Call get_tasks. If suspects are pending, call plan_confirm so the user gets a Fly confirm run button, "
                "and say how many legs and charge stops it takes. If nothing is pending, say the swept area showed "
                "nothing (never call it cleared) and offer to sweep another area."
            )
        else:
            what = f"The confirm run just ended ({facts['phase']}): {facts['message']}"
            nxt = (
                "Call get_tasks. Report what was confirmed and what failed or is still pending. If anything is pending, "
                "call plan_confirm so the user can fly the rest; otherwise offer to sweep another area."
            )
        return (
            "[Automatic update from the app, not typed by the user] "
            f"{what} {nxt} Reply in 1 to 3 short sentences. You cannot start a flight; the user presses Fly."
        )

    # -- loop ----------------------------------------------------------------
    def chat(self, text: str) -> dict:
        with self.lock:
            start_len = len(self.messages)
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
