"""The survey plan as stages: sweep, then each confirm sensor, then the map.

    1. Sweep    RGB + thermal over the whole selection -> suspects
    2. Confirm  magnetometer on the suspects (swap on the dock first)
    3. Confirm  GPR on the suspects (swap again)
    4. Map      every suspect with its probability, handed to the unit

This is what the Plan panel shows and what the agent offers next. Each
confirm stage also carries the "full path" alternative (cover the whole
selection with that sensor) with its estimate, which is why suspects-only is
the default: a 1 m strip at 1 m/s over a sports field is hours of flying.
Full-path runs need area splitting into one-battery pieces, which isn't built
yet, so they are estimate-only.
"""

from __future__ import annotations

from .geo import CELL_M
from .sensors import CONFIRM_ORDER, SENSORS, SWEEP_SENSORS, full_path_estimate

LIKELY, UNLIKELY = 0.7, 0.3  # probability bands for the map summary


def bands(tasks) -> dict:
    live = [t for t in tasks if t.status != "failed" or t.readings]
    return {
        "likely": sum(t.p_mine >= LIKELY for t in live),
        "unclear": sum(UNLIKELY < t.p_mine < LIKELY for t in live),
        "unlikely": sum(t.p_mine <= UNLIKELY for t in live),
    }


def stages(field, queue, state, site) -> list[dict]:
    rack = queue.rack
    tasks = list(queue.tasks.values())
    ls = field.last_scan
    swept = field.scan_count > 0 and bool(ls) and not ls.get("aborted")
    sel_cells = len(state.cells)
    area_m2 = sel_cells * CELL_M * CELL_M if sel_cells else sum(a.geom.area for a in site.areas.values())
    where = "the selection" if sel_cells else "the whole site"

    out: list[dict] = [{
        "id": "sweep",
        "title": "Sweep with RGB + thermal",
        "sensors": list(SWEEP_SENSORS),
        "status": "running" if field.scanning else "done" if swept else "next",
        "swap_from": rack.mounted if rack.mounted != "thermal" else None,
        "detail": (f"Sweep {ls['index']}: {ls['found']} suspect(s) found" if swept else
                   f"Covers {where} ({round(area_m2):,} m2); every object it passes over becomes a suspect"),
    }]  # fmt: skip

    nxt = queue.next_sensor()
    have_suspects = bool(tasks)
    for sid in CONFIRM_ORDER:
        s = SENSORS[sid]
        todo = len(queue.todo(sid))
        running = queue.running and queue.sensor == sid
        if running:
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
    all_read = have_suspects and all(len(queue.todo(sid)) == 0 for sid in CONFIRM_ORDER)
    out.append({
        "id": "map",
        "title": "Hand off the probability map",
        "sensors": [],
        "status": "done" if all_read else "next" if have_suspects and nxt is None else "later",
        "bands": b,
        "detail": (f"{b['likely']} likely, {b['unclear']} unclear, {b['unlikely']} unlikely. "
                   "Areas with nothing found are 'surveyed, nothing found', never 'cleared'."),
    })  # fmt: skip
    return out
