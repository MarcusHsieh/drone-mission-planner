import dataclasses
import time

from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point

from app import config, scan
from app import main as appmain


def _wait(c, pred, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = c.get("/api/queue").json()
        if pred(s):
            return s
        time.sleep(0.1)
    raise AssertionError(f"timed out: {s['message']}")


def test_footprint_matches_pass_spacing():
    # Passes are spaced at footprint * (1 - sidelap), so a scan sees every point of the area.
    from app import planner

    assert abs(scan.footprint_m(planner.ALTITUDE_M) * (1 - planner.SIDELAP) - planner.pass_spacing_m()) < 1e-9


def test_place_scan_then_repair(monkeypatch):
    monkeypatch.setattr(config, "SIM_SPEEDUP", 60.0)
    monkeypatch.setattr(appmain.tasks, "model", dataclasses.replace(appmain.tasks.model, charge_speedup=1e6))
    with TestClient(appmain.app) as c:
        c.post("/api/queue/clear")
        c.post("/api/field/divots", json={"op": "clear"})
        c.post("/api/selection", json={"op": "clear"})  # other tests share the app's state
        s = c.post("/api/field/divots", json={"op": "scatter", "count": 5, "areas": [1], "seed": 3, "clutter": 0}).json()
        # One placed by hand off the area we scan: in the east field.
        lon, lat = appmain.site.frame.to_lonlat(*appmain.site.areas[2].geom.representative_point().coords[0])
        s = c.post("/api/field/divots", json={"op": "add", "points": [[lon, lat]]}).json()
        assert len(s["field"]["placed"]) == 6 and s["tasks"] == []  # hidden: no tasks yet
        assert c.post("/api/fly").status_code == 400  # no route yet
        cells = appmain.site.area_cells(1)
        c.post("/api/selection", json={"op": "set", "cells": [list(x) for x in cells]})
        c.post("/api/preview", json={})
        assert c.post("/api/fly").status_code == 200
        assert c.post("/api/queue/run").status_code == 409  # scan flying
        s = _wait(c, lambda s: not s["field"]["scanning"] and s["field"]["last_scan"])
        f = s["field"]
        # Every divot under the camera is found (no simulated misses); the east field's is never under the camera.
        assert f["last_scan"]["not_covered"] >= 1
        assert all(d["found_task"] for d in f["placed"] if d["seen"])
        found = [d for d in f["placed"] if d["found_task"]]
        assert len(found) == len(s["tasks"]) >= 4
        assert all(d["found_error_m"] < 3 for d in found)
        assert all(t["status"] == "pending" for t in s["tasks"]) and s["legs"]
        assert c.post("/api/queue/run").status_code == 200
        s = _wait(c, lambda s: not s["running"], timeout=60)
        assert s["phase"] == "done" and s["counts"]["done"] == len(s["tasks"])
        c.post("/api/field/divots", json={"op": "clear"})
        c.post("/api/queue/clear")
        c.post("/api/selection", json={"op": "clear"})


def test_area_scan_covers_every_area():
    # No part of any survey area is outside the camera footprint along the planned route.
    from app import planner
    from app.state import MissionState

    site = appmain.site
    half = scan.footprint_m(planner.ALTITUDE_M) / 2
    for aid, area in site.areas.items():
        s = MissionState(site)
        s.edit("add", site.area_cells(aid))
        s.preview()
        seen = LineString(s.route()["waypoints"]).buffer(half)
        assert area.geom.difference(seen).area < 1.0, f"area {aid}"


def test_clock_windows_and_jumps():
    from app.simclock import SimClock

    c = SimClock(hour=12.5, speedup=0)
    s = c.snapshot()
    assert (s["time"], s["thermal"], s["next_good"], s["windows_opened"]) == ("12:30", "poor", "17:00", 0)
    c.set(hour=17.5)
    s = c.snapshot()
    assert (s["thermal"], s["window_ends"], s["next_good"], s["windows_opened"], s["day"]) == ("good", "21:00", None, 1, 1)
    c.set(hour=6)  # dawn the next day: a good window again, counted as a new one
    s = c.snapshot()
    assert (s["thermal"], s["windows_opened"], s["day"]) == ("good", 2, 2)


def test_thermal_resweep_skips_and_window_prompt(monkeypatch):
    """Sweep at noon, jump to dusk: the agent is prompted once, a second sweep reads every
    suspect with thermal, and skipping both confirm sensors finishes the plan."""
    monkeypatch.setattr(config, "SIM_SPEEDUP", 60.0)
    fast = dataclasses.replace(appmain.tasks.model, charge_speedup=1e6)  # the second sweep may wait on the dock to charge
    monkeypatch.setattr(appmain.tasks, "model", fast)
    monkeypatch.setattr(appmain.tasks.charger, "model", fast)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "x")
    sent: list[str] = []
    monkeypatch.setattr(appmain.agent, "chat", lambda text, from_user=True: sent.append(text) or {"reply": "ok", "actions": []})
    stage = lambda s, sid: next(st for st in s["stages"] if st["id"] == sid)  # noqa: E731
    with TestClient(appmain.app) as c:
        c.post("/api/queue/clear")
        c.post("/api/field/divots", json={"op": "clear"})
        c.post("/api/selection", json={"op": "clear"})
        for sid in ("resweep", "magnetometer", "gpr"):
            c.post("/api/stages/skip", json={"stage": sid, "skip": False})
        s = c.post("/api/clock", json={"hour": 12.5, "speedup": 0}).json()
        assert s["field"]["clock"]["thermal"] == "poor"
        c.post("/api/field/divots", json={"op": "scatter", "count": 5, "areas": [1], "seed": 3, "clutter": 0})
        c.post("/api/selection", json={"op": "set", "cells": [list(x) for x in appmain.site.area_cells(1)]})
        c.post("/api/preview", json={})
        assert c.post("/api/fly").status_code == 200
        s = _wait(c, lambda s: not s["field"]["scanning"] and s["field"]["sweeps"])
        n = len(s["tasks"])
        assert n >= 4 and not any(t["readings"] for t in s["tasks"])  # midday: no thermal readings
        assert stage(s, "resweep")["status"] == "waiting" and stage(s, "magnetometer")["status"] == "next"
        assert c.post("/api/agent/event", json={"kind": "thermal_window"}).status_code == 409  # not open yet

        s = c.post("/api/clock", json={"hour": 17.5}).json()
        assert stage(s, "resweep")["status"] == "next"
        assert c.post("/api/agent/event", json={"kind": "thermal_window"}).status_code == 200
        assert c.post("/api/agent/event", json={"kind": "thermal_window"}).status_code == 409  # once per window
        assert "thermal window just opened" in sent[-1] and "preview_path" in sent[-1]

        assert c.post("/api/fly").status_code == 200
        s = _wait(c, lambda s: not s["field"]["scanning"] and len(s["field"]["sweeps"]) == 2, timeout=90)
        assert s["field"]["last_scan"]["thermal_readings"] == n
        assert all([r["sensor"] for r in t["readings"]] == ["thermal_read"] for t in s["tasks"])
        assert stage(s, "resweep")["status"] == "done"

        assert c.post("/api/stages/skip", json={"stage": "sweep"}).status_code == 422  # not skippable
        s = c.post("/api/stages/skip", json={"stage": "magnetometer"}).json()
        assert stage(s, "magnetometer")["status"] == "skipped" and stage(s, "gpr")["status"] == "next"
        s = c.post("/api/stages/skip", json={"stage": "gpr"}).json()
        assert stage(s, "map")["status"] == "next" and s["skipped"] == ["gpr", "magnetometer"]  # ready to hand off
        s = c.post("/api/handoff").json()["queue"]
        assert stage(s, "map")["status"] == "done"
        for sid in ("magnetometer", "gpr"):
            c.post("/api/stages/skip", json={"stage": sid, "skip": False})
        c.post("/api/clock", json={"hour": 12.5, "speedup": 60})
        c.post("/api/field/divots", json={"op": "clear"})
        c.post("/api/queue/clear")
        c.post("/api/selection", json={"op": "clear"})


def test_sweep_too_big_for_one_battery_flies_in_legs(monkeypatch):
    """The whole site doesn't fit one battery: Fly sweeps it in legs with a charge stop between."""
    monkeypatch.setattr(config, "SIM_SPEEDUP", 60.0)
    fast = dataclasses.replace(appmain.tasks.model, charge_speedup=1e6)
    monkeypatch.setattr(appmain.tasks, "model", fast)
    monkeypatch.setattr(appmain.tasks.charger, "model", fast)
    with TestClient(appmain.app) as c:
        c.post("/api/queue/clear")
        c.post("/api/field/divots", json={"op": "clear"})
        c.post("/api/selection", json={"op": "clear"})
        c.post("/api/field/divots", json={"op": "scatter", "count": 6, "areas": [1, 2], "seed": 5, "clutter": 0})
        cells = set().union(*[appmain.site.area_cells(a) for a in appmain.site.areas])
        c.post("/api/selection", json={"op": "set", "cells": [list(x) for x in cells]})
        st = c.post("/api/preview", json={}).json()
        sweep = st["route"]["sweep"]
        assert sweep["fits_one_battery"] is False and sweep["charge_stops"] >= 1 and len(sweep["cuts"]) == sweep["charge_stops"]
        r = c.post("/api/fly").json()
        assert r["legs"] == sweep["charge_stops"] + 1
        s = _wait(c, lambda s: not s["field"]["scanning"] and s["field"]["last_scan"], timeout=180)
        ls = s["field"]["last_scan"]
        assert ls["legs_flown"] == ls["legs"] == r["legs"] and not ls["aborted"]
        # Every placed object is in the selection, and the legs together cover all of it.
        assert ls["not_covered"] == 0 and len(s["tasks"]) == len(s["field"]["placed"])
        c.post("/api/field/divots", json={"op": "clear"})
        c.post("/api/queue/clear")
        c.post("/api/selection", json={"op": "clear"})
