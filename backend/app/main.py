"""HTTP and WebSocket API for the demo.

Run:  uv run uvicorn app.main:app --reload --port 8000
If frontend/dist exists (npm run build), it is served at / too.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import anthropic
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from typing import Literal

from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import config
from .agent import Agent
from .buildings import Buildings
from .survey_site import DOCK_ALT_M, DOCK_GEOID_M, DOCK_LABEL, DOCK_LAT, DOCK_LON, Site
from .geo import CELL_M
from .sim import DroneSim
from .sitl_drone import SitlDrone
from .state import MissionState
from .scan import DivotField
from .sweep_split import split_sweep
from .stages import SKIPPABLE, geojson, hand_off, report, resweep_done, stages
from .task_queue import TaskQueue
from .w3w import W3WCache

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

site = Site()
state = MissionState(site)
w3w = W3WCache(site)
buildings = Buildings(site)
if config.FLIGHT_BACKEND == "sitl":
    sim: DroneSim | SitlDrone = SitlDrone(site.frame, config.SITL_CONNECTION)
else:
    sim = DroneSim(site.frame)
# The task queue plans legs and drives the same vehicle link the Fly button uses.
tasks = TaskQueue(site, sim)
# Divots you place (hidden from the planner) and the simulated camera that finds them.
field = DivotField(site, tasks, sim)
agent = Agent(site, state, tasks, field)
state.model = tasks.model  # the route preview says how many one-battery sweep legs it needs


@asynccontextmanager
async def lifespan(_app: FastAPI):
    flights.loop = asyncio.get_running_loop()
    await sim.on_startup()
    tasks.charger.ensure_running()  # passive charging whenever the drone sits on the dock
    yield
    await tasks.charger.stop()


class Flights:
    """Starting flights, shared by the buttons and the agent (which runs in a
    worker thread and schedules these on the app's loop)."""

    loop: asyncio.AbstractEventLoop | None = None

    async def start_sweep(self) -> dict:
        if tasks.running:
            raise RuntimeError("The task queue is running. Abort it first.")
        route = state.route()
        if not route:
            raise ValueError("Preview a path first.")
        areas = sorted({a for g in state.snapshot(include_cells=False)["groups"] for a in g["areas"]})
        legs = split_sweep(route["waypoints"], tasks.model)  # ValueError if part of it is out of reach
        field.start_scan(route["waypoints"], areas, legs=[leg.waypoints for leg in legs])
        return {"route_m": round(route["total_m"]), "legs": len(legs), "charge_stops": len(legs) - 1}

    async def start_confirm(self, sensor: str | None) -> dict:
        if field.scanning:
            raise RuntimeError("A sweep is flying. Run the queue after it lands.")
        tasks.start(sensor)
        return {"sensor": tasks.sensor, "suspects": sum(t.status == "pending" for t in tasks.tasks.values())}


flights = Flights()
agent.flights = flights

app = FastAPI(title="Drone Mission Planner (M1 demo)", lifespan=lifespan)


class SelectionEdit(BaseModel):
    op: str = Field(pattern="^(add|remove|toggle|set|clear)$")
    cells: list[tuple[int, int]] = []
    box: tuple[int, int, int, int] | None = None  # i0, j0, i1, j1 inclusive


class PreviewReq(BaseModel):
    group_ids: list[int] | None = None


class ChatReq(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@app.get("/api/site")
def get_site() -> dict:
    return {
        "name": site.name,
        "dock": {"lat": DOCK_LAT, "lon": DOCK_LON, "alt_m": DOCK_ALT_M, "ellipsoid_m": DOCK_ALT_M + DOCK_GEOID_M, "label": DOCK_LABEL},
        "frame": {"lat0": site.frame.lat0, "lon0": site.frame.lon0, "cell_m": CELL_M},
        "cell_bounds": site.cell_bounds,
        "areas": site.area_summary(),
        "features": site.geojson(),
        "agent": {"model": config.AGENT_MODEL, "configured": bool(config.ANTHROPIC_API_KEY)},
        "w3w_configured": bool(config.W3W_API_KEY),
        # Sent to the browser on purpose: the 3D tiles are fetched from there.
        "google_3d_key": config.GOOGLE_MAPS_API_KEY or None,
        "flight_backend": config.FLIGHT_BACKEND,
    }


@app.get("/api/buildings")
def get_buildings() -> dict:
    return buildings.get()


@app.get("/api/state")
def get_state() -> dict:
    return state.snapshot()


@app.post("/api/selection")
def edit_selection(req: SelectionEdit) -> dict:
    if req.op == "clear":
        state.clear()
        return state.snapshot()
    cells = {tuple(c) for c in req.cells}
    if req.box:
        i0, j0, i1, j1 = req.box
        if (abs(i1 - i0) + 1) * (abs(j1 - j0) + 1) > 60000:
            raise HTTPException(400, "Box too large")
        cells |= {(i, j) for i in range(min(i0, i1), max(i0, i1) + 1) for j in range(min(j0, j1), max(j0, j1) + 1)}
    state.edit(req.op, cells)
    return state.snapshot()


@app.post("/api/preview")
def preview(req: PreviewReq) -> dict:
    state.preview(req.group_ids)
    return state.snapshot()


@app.post("/api/preview/clear")
def preview_clear() -> dict:
    state.clear_previews()
    return state.snapshot()


@app.post("/api/agent")
async def chat(req: ChatReq) -> dict:
    return await _agent_turn(req.message)


class FlightEventReq(BaseModel):
    kind: Literal["sweep_done", "confirm_done", "thermal_window"]


_reported: set[str] = set()


def _resweep_window() -> dict | None:
    """The re-sweep to offer now: a good thermal window is open, a sweep is done,
    the re-sweep isn't done or skipped, and nothing is flying."""
    clock = field.clock.snapshot()
    done = [s for s in field.sweeps if not s["aborted"]]
    if clock["thermal"] != "good" or not done or field.scanning or tasks.running:
        return None
    if "resweep" in tasks.skipped or resweep_done(field):
        return None
    first = done[0]
    return {
        "key": f"window:{clock['windows_opened']}",
        "time": clock["time"], "window_ends": clock["window_ends"], "why": clock["why"],
        "first_sweep": {"time": first["time"], "thermal": first["thermal"], "found": first["found"], "areas": first["areas"]},
    }  # fmt: skip


@app.post("/api/agent/event")
async def flight_event(req: FlightEventReq) -> dict:
    """A sweep or confirm run ended, or a good thermal window opened: the agent
    reports it and offers the next step.

    The browser calls this when it sees a flight end. The facts come from the
    planner's own state, and each flight is reported once, however many tabs
    are open (later calls get 409).
    """
    window = _resweep_window()
    if req.kind == "thermal_window":
        if window is None:
            raise HTTPException(409, "No re-sweep to offer now")
        key, facts = window["key"], window
    elif req.kind == "sweep_done":
        ls = field.last_scan
        if field.scanning or not ls:
            raise HTTPException(409, "No finished sweep to report")
        key, facts = f"sweep:{ls['index']}", {**ls}
    else:
        if tasks.running or not tasks.runs:
            raise HTTPException(409, "No finished confirm run to report")
        key, facts = f"confirm:{tasks.runs}", {"phase": tasks.phase, "message": tasks.message}
    if req.kind != "thermal_window":
        # One prompt per window: a flight report made while the window is open offers the re-sweep too.
        facts["clock"] = field.clock.snapshot()
        if window is not None and window["key"] not in _reported:
            facts["resweep"] = window
            _reported.add(window["key"])
    if key in _reported:
        raise HTTPException(409, "Already reported")
    _reported.add(key)
    return await _agent_turn(agent.flight_report(req.kind, facts), from_user=False)


async def _agent_turn(text: str, from_user: bool = True) -> dict:
    if not config.ANTHROPIC_API_KEY:
        raise HTTPException(503, "The agent needs ANTHROPIC_API_KEY in backend/.env. Restart the backend after adding it.")
    try:
        out = await run_in_threadpool(agent.chat, text, from_user)
    except anthropic.AuthenticationError:
        raise HTTPException(502, "Claude rejected the API key. Check ANTHROPIC_API_KEY in backend/.env.")
    except anthropic.NotFoundError:
        raise HTTPException(502, f"Model {config.AGENT_MODEL!r} was not found. Check AGENT_MODEL in backend/.env.")
    except anthropic.RateLimitError:
        raise HTTPException(429, "Claude rate limit or spend limit hit. Wait a moment and try again.")
    except anthropic.APIStatusError as e:
        raise HTTPException(502, f"Claude API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise HTTPException(502, "Could not reach the Claude API. Check the network.")
    out["state"] = state.snapshot()
    return out


class ClockReq(BaseModel):
    hour: float | None = Field(default=None, ge=0, lt=24)
    speedup: float | None = Field(default=None, ge=0, le=3600)


@app.post("/api/clock")
def set_clock(req: ClockReq) -> dict:
    """Set the simulated time of day (and how fast it runs), e.g. jump to dusk."""
    field.clock.set(req.hour, req.speedup)
    return queue_snapshot()


class SkipReq(BaseModel):
    stage: Literal[SKIPPABLE]  # type: ignore[valid-type]
    skip: bool = True


@app.post("/api/stages/skip")
def skip_stage(req: SkipReq) -> dict:
    """Skip a stage of the plan (or bring it back), e.g. to keep a demo short."""
    if tasks.running and tasks.sensor == req.stage:
        raise HTTPException(409, "That stage is flying. Abort it first.")
    (tasks.skipped.add if req.skip else tasks.skipped.discard)(req.stage)
    agent.stage_skipped(req.stage, req.skip)  # its offer for that stage lapses, and it hears about it next turn
    return queue_snapshot()


@app.get("/api/report")
def get_report(format: Literal["json", "geojson"] = "json") -> dict:
    """The probability map as a results report (or GeoJSON points for a unit's map)."""
    rep = report(field, tasks, state, site)
    return geojson(rep) if format == "geojson" else rep


@app.post("/api/handoff")
def handoff() -> dict:
    """Hand off the probability map: the plan's last stage is done, and the report comes back."""
    try:
        rep = hand_off(field, tasks, state, site)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"report": rep, "queue": queue_snapshot()}


@app.post("/api/agent/reset")
def chat_reset() -> dict:
    agent.reset()
    return {"ok": True}


@app.get("/api/w3w")
async def w3w_lookup(i: int, j: int) -> dict:
    if not site.in_bounds((i, j)):
        raise HTTPException(400, "Cell is outside the site grid")
    return await run_in_threadpool(w3w.lookup, (i, j))


class DivotReq(BaseModel):
    count: int = Field(default=20, ge=1, le=200)
    areas: list[int] | None = None
    seed: int | None = None
    replace: bool = True
    service_s: float = Field(default=15.0, ge=0, le=600)


def queue_snapshot() -> dict:
    return {**tasks.snapshot(), "field": field.snapshot(), "stages": stages(field, tasks, state, site)}


@app.get("/api/queue")
def queue_state() -> dict:
    return queue_snapshot()


class PlacedReq(BaseModel):
    op: str = Field(pattern="^(add|remove|clear|scatter)$")
    points: list[tuple[float, float]] = []  # lon, lat
    ids: list[str] = []
    count: int = Field(default=10, ge=1, le=200)
    areas: list[int] | None = None
    seed: int | None = None
    clutter: float = Field(default=0.4, ge=0, le=3)  # scatter: clutter pieces per mine


@app.post("/api/field/divots")
def field_divots(req: PlacedReq) -> dict:
    if field.scanning:
        raise HTTPException(409, "A sweep is flying. Wait for it to land.")
    if req.op == "add":
        field.add([site.frame.to_xy(lon, lat) for lon, lat in req.points])
    elif req.op == "remove":
        field.remove(req.ids)
    elif req.op == "clear":
        field.clear()
    else:
        try:
            field.scatter(req.count, req.areas, req.seed, req.clutter)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return queue_snapshot()


@app.post("/api/queue/divots")
def queue_divots(req: DivotReq) -> dict:
    try:
        tasks.generate(req.count, req.areas, req.seed, req.replace, req.service_s)
    except (RuntimeError, ValueError) as e:
        raise HTTPException(409, str(e))
    return queue_snapshot()


@app.post("/api/queue/clear")
def queue_clear() -> dict:
    try:
        tasks.clear()
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return queue_snapshot()


class RunReq(BaseModel):
    sensor: Literal["magnetometer", "gpr"] | None = None  # the confirm sensor; None keeps the current one


@app.post("/api/queue/run")
async def queue_run(req: RunReq | None = None) -> dict:
    """Fly the confirm run: swap to the sensor on the dock if needed, then visit
    every suspect without a reading from it, in legs with charge stops."""
    try:
        await flights.start_confirm(req.sensor if req else None)
    except (RuntimeError, ValueError) as e:
        raise HTTPException(409, str(e))
    return queue_snapshot()


@app.post("/api/queue/abort")
async def queue_abort() -> dict:
    try:
        tasks.abort()
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return queue_snapshot()


@app.post("/api/fly")
async def fly() -> dict:
    """Fly the previewed path as a sweep: the camera is always on and finds
    any placed divots under it (scan.py). It waits on the dock only if the
    pack is short of this flight plus the reserve."""
    try:
        r = await flights.start_sweep()
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True, **r}


@app.post("/api/abort")
async def abort() -> dict:
    if field.scanning:
        field.abort()
        return {"ok": True}
    if not sim.flying:
        raise HTTPException(409, "Not flying")
    sim.abort()
    return {"ok": True}


@app.get("/api/telemetry")
def telemetry() -> dict:
    return sim.telemetry()


@app.get("/api/messages")
def messages() -> dict:
    """The full message log (STATUSTEXT and planner events). The WebSocket only carries the last few."""
    return {"messages": sim.msglog.all()}


@app.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket) -> None:
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue(maxsize=10)
    sim.subscribers.add(q)
    try:
        await ws.send_json(sim.telemetry())
        while True:
            await ws.send_json(await q.get())
    except WebSocketDisconnect:
        pass
    finally:
        sim.subscribers.discard(q)


# Serve the built frontend for a one-command demo.
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = (DIST / path).resolve()
        ok = path and f.is_file() and f.is_relative_to(DIST)
        return FileResponse(f if ok else DIST / "index.html")
