"""The survey plan as stages.

    1. Sweep          RGB + thermal over the whole selection -> suspects
    2. Re-sweep       RGB + thermal again in a good thermal window (dawn or
                      dusk): a thermal reading for every suspect
    3. Magnetometer   on the suspects (swap on the dock first)
    4. GPR            on the suspects (swap again)
    5. Map            every suspect with its probability, handed to the unit
                      (hand_off: marks it done and builds the results report)

This is what the Plan panel shows and what the agent offers next. Stages 2 to
4 can be skipped (for a short demo). Each confirm stage also carries the "full
path" alternative (cover the whole selection with that sensor) with its
estimate, which is why suspects-only is the default: a 1 m strip at 1 m/s
over a sports field is hours of flying. Full-path runs need a
low, 0.5 to 1 m strip coverage path and readings along it, which aren't built
yet (sweeps already split into one-battery legs, sweep_split.py), so they are
estimate-only.
"""

from __future__ import annotations

from .geo import CELL_M
from .sensors import CONFIRM_ORDER, SENSORS, SWEEP_SENSORS, full_path_estimate

LIKELY, UNLIKELY = 0.7, 0.3  # probability bands for the map summary
SKIPPABLE = ("resweep", *CONFIRM_ORDER)


def bands(tasks) -> dict:
    live = [t for t in tasks if t.status != "failed" or t.readings]
    return {
        "likely": sum(t.p_mine >= LIKELY for t in live),
        "unclear": sum(UNLIKELY < t.p_mine < LIKELY for t in live),
        "unlikely": sum(t.p_mine <= UNLIKELY for t in live),
    }


def resweep_done(field) -> bool:
    """A finished sweep flew in a good thermal window and read the suspects."""
    return any(s["thermal"] == "good" and not s["aborted"] and s.get("thermal_readings") for s in field.sweeps)


def stages(field, queue, state, site) -> list[dict]:
    rack = queue.rack
    tasks = list(queue.tasks.values())
    skipped = queue.skipped
    done_sweeps = [s for s in field.sweeps if not s["aborted"]]
    swept = bool(done_sweeps)
    clock = field.clock.snapshot()
    sel_cells = len(state.cells)
    area_m2 = sel_cells * CELL_M * CELL_M if sel_cells else sum(a.geom.area for a in site.areas.values())
    where = "the selection" if sel_cells else "the whole site"
    have_suspects = bool(tasks)
    swap_to_thermal = rack.mounted if rack.mounted != "thermal" else None

    out: list[dict] = [{
        "id": "sweep",
        "title": "Sweep with RGB + thermal",
        "sensors": list(SWEEP_SENSORS),
        "status": "running" if field.scanning and not swept else "done" if swept else "next",
        "swap_from": swap_to_thermal,
        "detail": (f"Sweep {done_sweeps[0]['index']} at {done_sweeps[0]['time']}: {done_sweeps[0]['found']} suspect(s) found" if swept else
                   f"Covers {where} ({round(area_m2):,} m2); every object it passes over becomes a suspect"),
    }]  # fmt: skip

    # 2. The thermal re-sweep: waits for a good window.
    rs_done = resweep_done(field)
    if "resweep" in skipped:
        rs_status = "skipped"
    elif field.scanning and swept and clock["thermal"] == "good":
        rs_status = "running"
    elif rs_done:
        rs_status = "done"
    elif not swept:
        rs_status = "later"
    elif clock["thermal"] == "good":
        rs_status = "next"
    else:
        rs_status = "waiting"
    if rs_done:
        s = next(s for s in field.sweeps if s["thermal"] == "good" and s.get("thermal_readings"))
        rs_detail = f"Sweep {s['index']} at {s['time']} read {s['thermal_readings']} suspect(s) with good thermal contrast"
    elif clock["thermal"] == "good":
        rs_detail = f"Thermal window open now ({clock['time']}, until {clock['window_ends']}): sweep the same area again to read each suspect"
    else:
        rs_detail = f"Thermal is {clock['thermal']} now ({clock['time']}, {clock['why']}). Next good window at {clock['next_good']}"
    out.append({
        "id": "resweep",
        "title": "Thermal re-sweep at dawn or dusk",
        "sensors": list(SWEEP_SENSORS),
        "status": rs_status,
        "swap_from": swap_to_thermal,
        "simulated": True,
        "detail": rs_detail,
        "window": {"open": clock["thermal"] == "good", "ends": clock["window_ends"], "next": clock["next_good"]},
    })  # fmt: skip

    nxt = queue.next_sensor()
    for sid in CONFIRM_ORDER:
        s = SENSORS[sid]
        todo = len(queue.todo(sid))
        if sid in skipped:
            status = "skipped"
        elif queue.running and queue.sensor == sid:
            status = "running"
        elif have_suspects and todo == 0:
            status = "done"
        elif have_suspects and sid == nxt:
            status = "next"
        else:
            status = "later"
        out.append({
            "id": sid,
            "title": f"{s.name} on the suspects",
            "sensors": ["rgb", sid],
            "status": status,
            "swap_from": rack.mounted if rack.mounted != sid else None,
            "suspects": sum(t.status != "failed" for t in tasks),
            "todo": todo,
            "simulated": s.simulated,
            "detail": (f"{todo} of {len(tasks)} suspects still need a reading" if have_suspects else "Waits for the sweep's suspects"),
            "full_path": {**full_path_estimate(area_m2, s, queue.model), "where": where, "supported": False},
        })  # fmt: skip

    b = bands(tasks)
    ready = have_suspects and all(st["status"] in ("done", "skipped") for st in out)
    handed = handed_off(queue)
    left = [st["title"] for st in out if st["status"] not in ("done", "skipped")]
    out.append({
        "id": "map",
        "title": "Hand off the probability map",
        "sensors": [],
        "status": "done" if handed else "next" if ready else "later",
        "bands": b,
        "can_hand_off": have_suspects and not queue.running and not field.scanning,
        "not_done": left,
        "detail": (f"Handed off at {queue.handoff['time']}. " if handed else "") +
                  (f"{b['likely']} likely, {b['unclear']} unclear, {b['unlikely']} unlikely. "
                   "Areas with nothing found are 'surveyed, nothing found', never 'cleared'."),
    })  # fmt: skip
    return out


def _signature(queue) -> list:
    """What the map shows: a hand-off goes stale when a suspect or a reading is added."""
    return [len(queue.tasks), sum(len(t.readings) for t in queue.tasks.values())]


def handed_off(queue) -> bool:
    return bool(queue.handoff) and queue.handoff["sig"] == _signature(queue)


def report(field, queue, state, site) -> dict:
    """The probability map as a results report: every suspect with its probability,
    what each sensor said, which stages ran, and which areas showed nothing."""
    frame = site.frame
    tasks = sorted(queue.tasks.values(), key=lambda t: -t.p_mine)
    done_sweeps = [s for s in field.sweeps if not s["aborted"]]
    swept = sorted({a for s in done_sweeps for a in s.get("areas") or []})
    with_suspects = {t.area for t in tasks}
    st = stages(field, queue, state, site)
    rows = []
    for t in tasks:
        lon, lat = frame.to_lonlat(t.x, t.y)
        band = "likely" if t.p_mine >= LIKELY else "unlikely" if t.p_mine <= UNLIKELY else "unclear"
        rows.append({
            "id": t.id, "area": t.area, "lon": round(lon, 7), "lat": round(lat, 7),
            "p_mine": round(t.p_mine, 3), "band": band, "status": t.status, "note": t.note,
            "readings": [{"sensor": r["sensor"], "positive": r["positive"]} for r in t.readings],
        })  # fmt: skip
    return {
        "time": field.clock.snapshot()["time"],
        "site": site.name,
        "bands": bands(tasks),
        "suspects": rows,
        "sweeps": len(done_sweeps),
        "areas_swept": swept,
        "areas_nothing_found": [a for a in swept if a not in with_suspects],
        "stages": [{"id": s["id"], "title": s["title"], "status": s["status"]} for s in st if s["id"] != "map"],
        "simulated": True,
        "caveat": "Simulated survey with placeholder sensor rates. Nothing found means 'surveyed, nothing found', never 'cleared'.",
        "handoff": queue.handoff if handed_off(queue) else None,
    }


def hand_off(field, queue, state, site) -> dict:
    """Mark the probability map as handed off (the map stage is done) and return the report."""
    if not queue.tasks:
        raise ValueError("Nothing to hand off yet: no suspects. Sweep an area first.")
    if queue.running or field.scanning:
        raise RuntimeError("A flight is running. Hand off after it lands.")
    queue.handoff = {"time": field.clock.snapshot()["time"], "sig": _signature(queue)}
    queue._changed()
    return report(field, queue, state, site)


def geojson(rep: dict) -> dict:
    """The report's suspects as GeoJSON points, for a unit's map or C2 system."""
    return {
        "type": "FeatureCollection",
        "properties": {k: rep[k] for k in ("site", "time", "bands", "areas_swept", "areas_nothing_found", "caveat")},
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
             "properties": {k: v for k, v in r.items() if k not in ("lon", "lat")}}  # fmt: skip
            for r in rep["suspects"]
        ],
    }
