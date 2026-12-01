# Task queue, legs and charge stops

## In this project

The **Tasks** panel turns the drone from "fly this survey route" into "work
through this list of jobs". The jobs are **suspects**: spots the drone
flies to, descends over, holds at (standing in for the confirm reading a
sensor module will take) and climbs away from. In the code a suspect task
is still called a divot, from the earlier golf course use case. Each task has a status: **pending**, **active** (the drone is on
its way or working on it), **done**, or **failed**.

When the queue needs more energy than one battery holds, the planner splits it
into **legs**. Each leg is planned on a full pack, visits some tasks, and
lands back on the dock with at least the reserve left. The dock **charges
passively** (simulated): whenever the drone sits on it, landed and disarmed,
the pack charges, whether or not anything is queued. A leg or a survey waits
on the dock only if the pack holds less than its own estimate plus the
reserve. The
panel shows the legs with their predicted distance, time, mAh and battery on
landing, and after each leg what the vehicle actually used.

![The Tasks panel during an ArduPilot SITL run: 20 divots in 3 legs, leg 2 flying with 3 of 7 tasks done; divots are yellow (pending), cyan (active) and green (done), and dashed lines are the legs](../img/task-queue-sitl.png)

*20 fake divots on ArduPilot SITL (10x speed, November 2026). Leg 1 is done
and the drone charged on the dock; leg 2 is flying. The Actual column is the
SITL quad's measured mAh, about 1.3 times the placeholder model's prediction.*

| What | Where |
| --- | --- |
| Tasks and fake divot generation | [`backend/app/tasks.py`](../../backend/app/tasks.py) (`Task`, `generate_divots`) |
| Energy model (per-phase current, reserve, margin, charging) | [`backend/app/energy.py`](../../backend/app/energy.py) (`EnergyModel`, `estimate_leg`) |
| Splitting the queue into legs | [`backend/app/charge_plan.py`](../../backend/app/charge_plan.py) (`plan_queue`) |
| The planner / vehicle boundary | [`backend/app/vehicle.py`](../../backend/app/vehicle.py) (`LegMission`, `LegProgress`, `VehicleLink`) |
| The loop: fly a leg, update tasks, charge, repeat | [`backend/app/task_queue.py`](../../backend/app/task_queue.py) (`TaskQueue`) |
| Vehicle links | [`backend/app/sim.py`](../../backend/app/sim.py) (built-in sim), [`backend/app/sitl_drone.py`](../../backend/app/sitl_drone.py) and [`backend/app/mavlink_mission.py`](../../backend/app/mavlink_mission.py) (`build_leg_mission`) for ArduPilot |
| API | `GET /api/queue`, `POST /api/queue/divots`, `/run`, `/abort`, `/clear` in [`backend/app/main.py`](../../backend/app/main.py) |
| Panel and map layers | [`frontend/src/tasks.ts`](../../frontend/src/tasks.ts) |
| Headless SITL run with a report | [`backend/tools/fly_queue.py`](../../backend/tools/fly_queue.py) |
| Tests | [`backend/tests/test_task_queue.py`](../../backend/tests/test_task_queue.py) |

```mermaid
flowchart LR
  T[Tasks: pending] --> P[plan_queue: tour, split into legs]
  P --> L[next leg]
  L --> V[Vehicle link: sim or MAVLink]
  V -- progress: active, done --> T
  V -- landed --> C{all done?}
  C -- no --> H[charge on dock] --> L
  C -- yes --> D[queue done]
  V -- cut short --> R[leftovers back to pending, plan again] --> L
```

### Sweep, then confirm

The tasks can also come from a scan instead of being generated:

1. **Place hidden targets**: in the Tasks panel, **Place on map** turns map
   clicks into hidden targets, simulated surface-laid objects (click one
   again to remove it), or **Scatter 10 in area 1** drops random ones in the
   west field (its sweep fits on one battery). They are the simulation's ground truth: white
   rings on the map, invisible to the planner and the agent.
2. **Survey**: select an area and preview its path (or ask the agent: "plan
   a sweep of the west field", which calls `plan_scan`), then **Fly** (or the **Fly sweep** button the agent offers in the chat).
   There is one survey flight: the camera is always on (mj, 2026-11-24; there
   used to be a separate camera-off Fly). The drone flies the coverage path. Every hidden target that passes
   under the camera footprint at survey altitude is found and becomes a
   pending task at the detected position. Rings turn green when found; a ring
   still white after a scan was never under the camera.
3. **Confirm run**: "plan the confirm run" (`plan_confirm`) shows the legs and
   charge stops; **Run queue** flies them as above.

![On the earlier golf course test site, after a scan of hole 1 on ArduPilot SITL: the main fairway and the collar around the green are both scanned, and all 10 placed divots are found (yellow task dots)](../img/scan-sitl.png)

The agent plans every step and a person starts every flight
([decision D11](../decisions.md#d11-divot-scans-detection-by-geometry-and-a-person-starts-every-flight)).

| What | Where |
| --- | --- |
| Placed divots, the simulated camera | [`backend/app/scan.py`](../../backend/app/scan.py) (`DivotField`, `footprint_m`) |
| Agent tools | `plan_scan`, `get_tasks`, `plan_confirm` in [`backend/app/agent.py`](../../backend/app/agent.py) |
| API | `POST /api/field/divots` (add, remove, clear, scatter), `POST /api/fly` (the survey); `GET /api/queue` carries `field` and the dock's `charge` |
| Passive dock charging | [`backend/app/charger.py`](../../backend/app/charger.py) (`DockCharger`, `need_pct`), tests in `test_charger.py` |
| Headless | `uv run python -m tools.fly_queue --divots 6 --scan-areas 1` |
| Tests | [`backend/tests/test_scan.py`](../../backend/tests/test_scan.py), `test_plan_scan_and_repair_tools` in `test_agent.py`, `test_scan_then_repair_on_sitl` in `test_sitl_queue.py` |

### Running it

In the app: open **Tasks**, set how many suspects (and optionally which
areas), click **Generate tasks**, then **Run queue**. **Abort** sends the drone home; the
queue stops after it lands and unfinished tasks stay pending. Works with
either flight backend.

Headless on SITL:

```bash
docker compose -f sitl/compose.yaml up -d          # SPEEDUP=10 for a quick run
cd backend
uv run python -m tools.fly_queue --divots 20 --seed 1 --charge-speedup 600
```

It prints the planned legs, progress, and a JSON report, and exits 0 only if
every task is done, every leg finished and landed within 3 m of the dock, and
the queue took the number of legs it planned.

### Settings (`backend/.env`)

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENERGY_PACK_MAH` | `5000` | Pack capacity (4S). |
| `ENERGY_RESERVE_PCT` | `30` | Every leg is planned to land with at least this much left. |
| `ENERGY_MARGIN` | `1.15` | Every predicted mAh and second is multiplied by this. |
| `ENERGY_HOVER_A`, `ENERGY_CRUISE_A`, `ENERGY_CLIMB_A`, `ENERGY_DESCENT_A` | `20`, `20`, `26`, `16` | Current draw per flight phase. Placeholders. |
| `CHARGE_C` | `1.0` | Charge rate (1C is 5 A for a 5000 mAh pack). |
| `CHARGE_SPEEDUP` | `60` | Simulated charging runs this many times faster than real time. |
| `DIVOT_SERVICE_ALT_M` | `4` | Height above the dock to work at a divot. |
| `DIVOT_SERVICE_S` | `15` | Default time on station per divot. |
| `QUEUE_GUARD_PCT` | `20` | Cut a leg short if the vehicle's battery reads below this. |
| `SCAN_POS_ERR_M` | `0.5` | 1-sigma error of a found divot's position, per axis. |

## Background

**Charge stops are a vehicle routing problem.** Visiting points from a depot
with a limited "capacity" per trip (here, energy per battery) is the
capacitated vehicle routing problem. It is NP-hard, so practical planners use
heuristics. A classic one is **route first, cluster second** (Beasley, 1983):
build one tour through every point as if there were no limit, then cut the
tour into trips. For a fixed tour, the best way to cut it can be found
exactly with a short dynamic program over the cut points, because every trip
is a consecutive run of the tour. The result is usually close to what much
more expensive methods find.

**Battery energy for a multirotor.** A multirotor spends most of its energy
just holding itself up, so hover current is the number that matters most.
Forward flight at moderate speed often draws a little less than hovering
(translational lift), climbing draws more, descending less. A simple and
common planning model is a fixed current per phase, times a safety margin,
with a landing reserve: a LiPo's voltage drops off quickly near empty, cold
packs and wind take more, and an old pack holds less than its label. The
reserve is not spare energy; it is what's left when the model was wrong.

**Charging.** A LiPo charges at constant current until it reaches 4.2 V per
cell, then at constant voltage while the current tapers. At 1C the
constant-current part refills about the used fraction of an hour; the taper
adds more. Faster charging is possible but wears the pack.

## Our choices and limits

- **The energy model is uncalibrated.** Every current in `EnergyModel` is a
  placeholder for a Holybro X500 V2 class quad on a 4S ~5000 mAh pack, picked
  on the high-draw side, and the app labels it so. No flight time here is a
  claim about the real drone. To calibrate: fly a logged hover and a logged
  survey leg, read the average current for each phase from the log
  (`BAT.Curr` in ArduPilot dataflash logs), and set the `ENERGY_*` variables.
  The Tasks panel already shows measured mAh next to the prediction for every
  leg (`actual.mah_vs_plan`), which is the number to watch.
- **Route first, split second, then re-order each leg.** We build one tour
  with `planner.plan_tour` (nearest neighbor plus 2-opt), split it with an
  exact dynamic program (fewest legs first, then least energy), and re-run the
  tour planner inside each leg, keeping whichever order is cheaper. A full
  vehicle routing solver (for example OR-Tools) could balance legs better; at
  tens of tasks on one site the difference is small, and this has no
  dependencies. See [decision D10](../decisions.md#d10-route-first-split-second-for-charge-stops-with-a-conservative-energy-model).
- **Plans can be lopsided.** Fewest legs first, then least energy, can leave
  one short leg and several full ones. That costs nothing extra in energy, but
  a balanced split would charge less between legs. Not handled yet.
- **Plan once, plan again only when something changes.** The plan made when
  divots are generated is flown as is. If a leg ends early (abort, battery
  guard) its unfinished tasks go back to pending (failed after
  `tasks.MAX_ATTEMPTS` tries), and what's left is planned again.
- **A task that can't be reached on one full battery fails at once** with
  "Out of range". Nothing tries to stage it from somewhere else.
- **A flight waits only if the pack is short.** Before a leg or a survey,
  the pack must hold the flight's estimate plus the 30% reserve
  (`charger.need_pct`). If it does, the flight goes at once; if not, it waits
  on the dock while the passive charge catches up. Legs are planned on a full
  pack, so a long leg usually waits for nearly full, and a short one doesn't.
- **Battery guard on the vehicle's own reading.** During a leg, if the
  vehicle reports less than `QUEUE_GUARD_PCT`, the leg is cut short and the
  drone returns. Plans land with 30% or more, so the guard only fires when the
  model was wrong. On a real vehicle, ArduPilot's own battery failsafe
  (`BATT_LOW_MAH`, `BATT_FS_LOW_ACT`) stays the last line of defense and
  should be set up with the airframe. The guard is a fixed percentage, not
  "enough to get home from here": in a test where the vehicle draws three
  times the model, it still brings the drone home, but over-draws the pack
  on the way. A distance-aware guard would compare the energy to fly home
  with what's left.
- **Charging is simulated.** `DockCharger` runs all the time. After landing it
  waits the handling time (`charge_handling_s`), then adds charge at the
  `CHARGE_C` rate with the taper, `CHARGE_SPEEDUP` times faster than real
  time, and writes each whole percent to the vehicle with the link's
  `set_charge_pct`: the built-in sim sets its pack, and on SITL that is
  `MAV_CMD_BATTERY_RESET` with the new percentage. On real hardware the dock
  charges the pack and reports it; nothing may reset the battery monitor by
  command.
- **SITL is not the airframe, and its battery is not the model's.** SITL's
  generic quad draws more than the placeholder X500 currents (about 1.3 to
  1.4 times the prediction, margin included, in our runs), on SITL's 12000
  mAh placeholder pack from `sitl/planner.parm`. So on SITL the prediction
  column is the X500 model and the actual column is SITL's quad; the
  difference is expected and is exactly what calibration would close. The
  built-in sim draws the model's currents without the margin, so it always
  lands a little under the prediction.
- **Landing on the dock is not precise yet.** Legs land with ArduPilot's
  normal `NAV_LAND` at the dock's GPS position (within a meter or so in SITL).
  Landing on a real charging pad needs precision landing (ArduPilot's `PLND_`
  parameters with an IR beacon or a camera target) and a dock that reports
  when it is charging.
- **Generated suspects are fake.** They are random points inside the survey
  areas, at least 6 m apart, with the same time on station. Real ones come
  from a sweep with the RGB detector.
- **The vehicle link is the boundary to real hardware.** `SitlDrone` speaks
  plain MAVLink mission protocol to whatever is at `SITL_CONNECTION`. A real
  Pixhawk 6C Mini is the same code with a serial or telemetry-radio
  connection string, once the parameters, failsafes, recharge and a GCS
  safety pilot are in place. That last part is not done or tested here.
- **Detection is geometry, not vision.** A divot is "seen" if it is within
  half the camera footprint of the drone's track at 80% or more of survey
  altitude (25 m wide at 15 m, from `planner.CAMERA_HFOV_DEG`), and every
  divot seen is found, at a position off by `SCAN_POS_ERR_M`. There are no
  simulated misses (mj, 2026-11-23): no camera resolution, motion blur,
  lighting or grass model, and nothing says a 10 cm divot is actually visible
  from 15 m with the camera you pick. A real detector will miss some, so real
  numbers will be worse than the sim's.
- **A sweep covers the selected cells.** An area sweep (`plan_scan`) covers
  all of the area (see [Site data](site-data.md)). A target placed by hand outside the
  selection, or on a selection you drew yourself, can still be "never under
  the camera".
- **Scans have no charge stops.** A scan is one flight. `plan_scan` warns when
  it won't fit on one battery. On the test field, area 1 (about 3000 mAh)
  and area 2 (about 1750 mAh) each fit the usable 3500 mAh by the
  placeholder model, but both together (about 4450 mAh) don't.
  Splitting a coverage route into battery-sized legs is the next step.
- **Confirm revisits go to the detected position**, which is off from the real target
  by the position error. The scan line shows the average error.
