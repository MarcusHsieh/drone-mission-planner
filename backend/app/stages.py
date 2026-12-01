"""The survey plan as stages.

    1. Sweep          RGB + thermal over the whole selection -> suspects
    2. Re-sweep       RGB + thermal again in a good thermal window (dawn or
                      dusk): a thermal reading for every suspect
    3. Magnetometer   on the suspects (swap on the dock first)
    4. GPR            on the suspects (swap again)
    5. Map            every suspect with its probability, handed to the unit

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
    finished = have_suspects and all(st["status"] in ("done", "skipped") for st in out)
    out.append({
        "id": "map",
        "title": "Hand off the probability map",
        "sensors": [],
        "status": "done" if finished else "later",
        "bands": b,
        "detail": (f"{b['likely']} likely, {b['unclear']} unclear, {b['unlikely']} unlikely. "
                   "Areas with nothing found are 'surveyed, nothing found', never 'cleared'."),
    })  # fmt: skip
    return out
