import time

from fastapi.testclient import TestClient

from app import config
from app.main import app


def test_select_preview_fly_roundtrip(monkeypatch):
    monkeypatch.setattr(config, "SIM_SPEEDUP", 200.0)
    with TestClient(app) as c:
        site = c.get("/api/site").json()
        assert site["dock"]["lat"] == 33.978270 and site["dock"]["alt_m"] == 345.0
        assert [a["area"] for a in site["areas"]] == [1, 2]
        s = c.post("/api/selection", json={"op": "set", "box": [-20, 10, 0, 30]}).json()
        assert s["total_cells"] == 21 * 21 and len(s["groups"]) == 1
        s = c.post("/api/selection", json={"op": "toggle", "cells": [[-10, 20]]}).json()
        assert s["total_cells"] == 21 * 21 - 1
        assert c.post("/api/fly").status_code == 400  # no preview yet
        s = c.post("/api/preview", json={}).json()
        assert s["route"]["total_m"] > 0 and s["groups"][0]["path"]
        assert c.post("/api/fly").status_code == 200
        with c.websocket_connect("/ws/telemetry") as ws:
            modes = set()
            deadline = time.time() + 30
            while time.time() < deadline:
                t = ws.receive_json()
                modes.add(t["mode"])
                if t["mode"] == "DOCKED" and "AUTO" in modes:
                    break
        assert {"TAKEOFF", "AUTO", "DOCKED"} <= modes
        assert t["distance_flown_m"] >= s["route"]["total_m"] - 5


def test_agent_without_key_is_clear(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    with TestClient(app) as c:
        r = c.post("/api/agent", json={"message": "survey the west field"})
        assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_w3w_without_key():
    with TestClient(app) as c:
        r = c.get("/api/w3w", params={"i": 0, "j": 0}).json()
        assert r["words"] is None or isinstance(r["words"], str)


DASHBOARD_KEYS = {"battery", "gps", "ekf", "vibration", "rangefinder", "sensors", "prearm", "link", "nav", "messages", "climb_ms", "roll_deg", "pitch_deg"}


def test_telemetry_has_dashboard_fields(monkeypatch):
    monkeypatch.setattr(config, "SIM_SPEEDUP", 200.0)
    with TestClient(app) as c:
        t = c.get("/api/telemetry").json()
        assert DASHBOARD_KEYS <= set(t)
        assert t["battery"]["capacity_mah"] > 0 and t["battery"]["voltage_v"] > 14  # 4S
        assert t["ekf"]["level"] == "ok" and t["prearm"]["ok"] is True
        c.post("/api/selection", json={"op": "set", "box": [-20, 10, -16, 14]})
        c.post("/api/preview", json={})
        assert c.post("/api/fly").status_code == 200
        with c.websocket_connect("/ws/telemetry") as ws:
            deadline = time.time() + 30
            while time.time() < deadline:
                t = ws.receive_json()
                if t["mode"] == "DOCKED" and t["distance_flown_m"] > 0:
                    break
        assert t["battery"]["consumed_mah"] > 0
        log = c.get("/api/messages").json()["messages"]
        texts = [m["text"] for m in log]
        assert "Armed" in texts and "Disarmed" in texts and "Mode AUTO" in texts
        ids = [m["id"] for m in log]
        assert ids == sorted(ids) and len(set(ids)) == len(ids)


def test_building_heights():
    from app.buildings import height_of, to_geojson

    assert height_of({"building": "house"}) == (6.0, 0.0)
    assert height_of({"building": "yes", "building:levels": "2"}) == (7.0, 0.0)
    assert height_of({"building": "yes", "height": "12 m"}) == (12.0, 0.0)
    assert abs(height_of({"height": "30 ft"})[0] - 9.144) < 1e-6
    fc = to_geojson({"elements": [
        {"type": "way", "id": 1, "tags": {"building": "house"}, "geometry": [{"lon": 0, "lat": 0}, {"lon": 1, "lat": 0}, {"lon": 1, "lat": 1}, {"lon": 0, "lat": 0}]},
        {"type": "way", "id": 2, "tags": {"building": "yes"}, "geometry": [{"lon": 0, "lat": 0}, {"lon": 1, "lat": 0}]},
    ]})  # fmt: skip
    assert [f["properties"]["osm_way"] for f in fc["features"]] == [1]
    assert fc["features"][0]["properties"]["height"] == 6.0


def test_flight_report_is_sent_once_per_flight(monkeypatch):
    """When a sweep ends the app asks the agent to report it; each sweep is reported once."""
    from app import main

    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "x")
    sent: list[str] = []
    monkeypatch.setattr(main.agent, "chat", lambda text, from_user=True: sent.append(text) or {"reply": "ok", "actions": []})
    monkeypatch.setattr(main.field, "scanning", False)
    monkeypatch.setattr(main.field, "last_scan", {"index": 99, "found": 3, "not_covered": 0, "aborted": False})
    with TestClient(app) as c:
        assert c.post("/api/agent/event", json={"kind": "sweep_done"}).status_code == 200
        assert c.post("/api/agent/event", json={"kind": "sweep_done"}).status_code == 409  # another tab
        assert c.post("/api/agent/event", json={"kind": "bogus"}).status_code == 422
    assert len(sent) == 1 and "Sweep 99 just finished: 3 new suspect(s)" in sent[0] and "plan_confirm" in sent[0]


def test_hand_off_marks_the_map_done_until_the_map_changes():
    from app import main
    from app.sensors import SENSORS

    with TestClient(app) as c:
        c.post("/api/queue/clear")
        assert c.post("/api/handoff").status_code == 400  # nothing to hand off
        s = c.post("/api/queue/divots", json={"count": 3, "areas": [2], "seed": 1}).json()
        m = next(st for st in s["stages"] if st["id"] == "map")
        assert m["status"] == "later" and m["can_hand_off"] and m["not_done"]
        r = c.post("/api/handoff").json()
        assert len(r["report"]["suspects"]) == 3 and r["report"]["handoff"]
        assert next(st for st in r["queue"]["stages"] if st["id"] == "map")["status"] == "done"
        g = c.get("/api/report?format=geojson").json()
        assert g["type"] == "FeatureCollection" and len(g["features"]) == 3
        assert {"p_mine", "band", "readings"} <= set(g["features"][0]["properties"])
        # A new reading changes the map: the hand-off is stale until it's done again.
        t = next(iter(main.tasks.tasks.values()))
        t.readings.append({"sensor": SENSORS["gpr"].id, "positive": True, "p_after": 0.7})
        s = c.get("/api/queue").json()
        assert next(st for st in s["stages"] if st["id"] == "map")["status"] != "done"
        c.post("/api/queue/clear")
