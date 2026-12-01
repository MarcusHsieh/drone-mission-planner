# Drone Mission Planner

An autonomous data collection platform: a drone that surveys an area again
and again by itself, swaps the sensor it carries for the job, and recharges
on a dock between flights, plus the mission planner that plans and
supervises its work. The motivation is long-term or repetitive survey, where
sending people out every time is slow, costly or dangerous.

The demonstration use is **surface-laid mine and IED survey** for a military
unit: an RGB camera sweep with an object detector flags suspects, the drone
swaps on the dock to a confirm sensor (a thermal camera, or a mocked
ground-penetrating radar or magnetometer with simulated readings), revisits
each suspect, and the planner fuses the readings into a probability per
location. More sensors on the same spot means more confidence. The drone
only detects, labels and maps; it never disarms or touches anything. A
person draws the area and approves every flight.

## System at a glance

```mermaid
flowchart LR
  OP(["Operator"]) --> APP["Mission planner<br/>web app + Claude agent<br/>probability map"]
  APP <-- "MAVLink over 5.8 GHz<br/>(readings, commands)" --> DRONE["10-inch quad<br/>ArduPilot on Sequre H743 V2<br/>downward RGB camera<br/>+ one swappable confirm sensor"]
  DRONE -- "video down" --> DET["Object detector<br/>on the ground PC"]
  DET -- "suspects" --> APP
  PILOT(["Safety pilot"]) -. "ELRS 2.4 GHz override" .-> DRONE
  DOCK["Dock: charging bays<br/>+ sensor modules"] == "charges, swaps sensors" ==> DRONE
  APP <-. "today: MAVLink TCP" .-> SITL["ArduPilot SITL<br/>or built-in sim"]
```

- [System overview](docs/system-overview.md): the simplified block diagram,
  for readers who don't need port names (stakeholders, judges, new teammates).
- [System block diagram](docs/system-block-diagram.md): the technical one,
  with every flight-controller port, protocol, data rate and power rail, the
  sensor module swap design, what each sensor can really detect, and the
  open decisions.
- [D13](docs/decisions.md#d13-pivot-to-an-autonomous-survey-platform-with-mine-survey-as-the-demo):
  why the project pivoted, and the follow-up code work.

The test site is an open field at UC Riverside (two pitches, about
17,000 m², near 33.978814, -117.319722), with the dock on its south edge.
See [Site data](docs/concepts/site-data.md).

**Status (2026-12-01):** the planner, agent, simulated sweep (a camera model
that finds hidden targets), the queue of confirm revisits with charge stops
all run end to end on the built-in sim and on ArduPilot SITL, at the field.
They were first built for the project's earlier golf course use case, so
some code names still say "divot", "scan" and "repair". Area partitioning,
the probability map, simulated sensor readings and module swaps are not
built yet. The
airframe (Sequre BKLI10 kit, Sequre H743 V2 flight controller, Wyvern Link
OpenIPC video and telemetry link, 6S pack) is being built and has not flown
the planner yet. The automatic sensor swap and precision landing on the
dock are the highest risks.

## The planner

What it does today:

- Satellite map of the field with its numbered survey areas and the
  buildings and parking lots around it (OSM snapshot).
- A **3 m grid anchored at the dock** (cell `(i, j)` = `3i..3i+3` m east and
  `3j..3j+3` m north of the dock).
- Select cells by hand: click to toggle, **Shift+drag** to add a box,
  **Alt+drag** to remove a box. Right-click a cell for its coordinates and
  its what3words address (one cached API call per cell).
- Selected cells are grouped by **4-connectivity** (cells that share an edge).
  Group numbers stay stable when you edit other groups. Each group shows
  cells, area, size, survey areas touched and distance from the dock.
- **Path preview**: coverage path per group. Irregular shapes are split
  into pieces (boustrophedon decomposition) so passes don't fly across gaps
  or concave corners, the sweep angle is searched, and pieces and groups are ordered
  (nearest neighbor plus 2-opt) for a short route from the dock and back,
  with length and time estimates.
- **3D view**: 2D / 3D / Chase buttons tilt the map and show the drone at its
  real altitude and attitude, the planned passes at survey altitude and the
  flown track in 3D, with suspects as pins. Satellite shows Google's
  photorealistic 3D buildings and trees (with a key), Map shows OSM with
  building boxes. A compass shows and resets the bearing.
- **Dashboard**: every part of the app is a panel you can drag by its tab,
  stack as tabs, resize, float, close and reopen (**Panels** in the top
  bar). In-flight instruments like a ground station's: attitude indicator,
  battery (V, A, mAh used, time left), GPS (fix, satellites, HDOP), health
  (arming checks, EKF, vibration, sensors), autopilot messages, link and the
  downward rangefinder. The layout is saved in your browser; **Reset layout**
  puts it back. QGroundControl stays the tool for setup and calibration. See
  [Flight dashboard](docs/concepts/dashboard.md).
- **Agent**: Claude (Haiku by default) with tool calls on top of the planner.
  "Survey the west field" pans the map, selects the area, fills in the stats
  and draws the path preview.
- **Confirm queue with charge stops**: suspects are tasks (pending, active,
  done, failed) that the drone revisits low. The planner splits the queue into legs
  that each fit on one battery by a conservative, configurable energy model
  (placeholders for a 4S 5000 mAh X500-class quad, not calibrated), and the
  drone flies each leg and lands on the dock, which charges it passively
  (simulated) whenever it sits there. The Tasks panel shows every leg's prediction next to what the vehicle
  measured. See [Task queue, legs and charge stops](docs/concepts/task-queue.md).
- **Sweep, then confirm**: place hidden targets on the map (simulated
  surface-laid objects), fly a sweep whose simulated camera finds the ones
  under its footprint, then revisit each suspect with the queue. The agent
  plans both ("plan a sweep of the east field", "plan the confirm run"); you
  start each flight.
- **Simulated drone**: Fly takes off from the dock, flies the preview
  with the camera on, returns and lands, with live telemetry (mode, battery, altitude, speed, heading, GPS)
  over a WebSocket. Abort returns to the dock.
- **ArduPilot SITL** (optional): with `FLIGHT_BACKEND=sitl`, Fly uploads the
  route as a MAVLink mission to ArduPilot SITL (a generic ArduCopter quad)
  and the map shows the autopilot's real track. See
  [Fly on ArduPilot SITL](#fly-on-ardupilot-sitl).

## Run it

You need [uv](https://docs.astral.sh/uv/) and Node 20+.

```bash
# 1. Backend config (once)
cp backend/.env.example backend/.env     # PowerShell: Copy-Item backend\.env.example backend\.env
# then put your key in backend/.env:  ANTHROPIC_API_KEY=sk-ant-...

# 2. Build the frontend (once, and after frontend changes)
cd frontend && npm install && npm run build && cd ..

# 3. Start everything on one port
cd backend && uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000.

**Or do steps 2 and 3 with one command** from the repo root (step 1 is still
needed once for the agent):

```bash
.\run            # Windows (PowerShell or cmd)
./run.sh         # macOS / Linux / Git Bash
```

It installs frontend packages on the first run and again whenever
`frontend/package-lock.json` changes (after a pull that adds a package),
rebuilds the frontend only when its files changed, and serves everything at http://localhost:8000. Add
`--dev` (`.\run --dev`) to run the backend and the Vite dev server together
with hot reload at http://localhost:5173. Ctrl+C stops everything.

For frontend development with hot reload, run the backend as above and
`npm run dev` in `frontend/`, then open http://localhost:5173.

### Settings (`backend/.env`)

| Variable | Default | Notes |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | (none) | Needed for the agent only. Manual selection works without it. |
| `AGENT_MODEL` | `claude-haiku-5-5` | The one place the model is set. Try `claude-sonnet-5-5` if Haiku picks the wrong tool. |
| `AGENT_EFFORT` | `medium` | `low` is faster and cheaper, `high` is more careful. |
| `W3W_API_KEY` | (none) | Optional. Without it the cell popup says what3words is not configured. |
| `GOOGLE_MAPS_API_KEY` | (none) | Optional. Google photorealistic 3D buildings and trees in the 3D view. Without it the 3D view shows OSM building boxes. See [3D buildings and trees](docs/concepts/sitl.md#3d-buildings-and-trees). |
| `SIM_SPEEDUP` | `5` | Simulated flight speed relative to real time. The built-in sim always uses it. With `FLIGHT_BACKEND=sitl`, setting it (here or in the environment) also sets SITL's `SIM_SPEEDUP` parameter on connect, overriding the `SPEEDUP` SITL was started with. Charging has its own `CHARGE_SPEEDUP`. |
| `FLIGHT_BACKEND` | `sim` | `sim` for the built-in sim, `sitl` to fly on ArduPilot SITL. |
| `SITL_CONNECTION` | `tcp:127.0.0.1:5760` | Where SITL's MAVLink port is (only with `FLIGHT_BACKEND=sitl`). |
| `ENERGY_PACK_MAH`, `ENERGY_RESERVE_PCT`, `ENERGY_MARGIN`, `ENERGY_HOVER_A`, ... | `5000`, `30`, `1.15`, `20`, ... | The task queue's energy model. All placeholders; see [Task queue settings](docs/concepts/task-queue.md#settings-backendenv). |
| `CHARGE_C`, `CHARGE_SPEEDUP` | `1.0`, `60` | Charge rate, and how much faster than real time simulated charging runs. |

The agent's token use for each reply is shown under the reply and logged by
the backend.

## Demo script

1. Open the app. The field, its two numbered survey areas and the dock are
   on the map.
2. Click **Survey the west field** (or type it). The map pans to area 1, its
   cells light up as a group, the stats fill in and the passes are drawn.
3. Ask **"Add the east field. What's the total area?"** to show it keeping
   track of groups (two groups: the pitches are about 4 m apart). Ask the
   agent to plan a sweep of both: it reports that the whole field doesn't
   fit on one battery by the energy model, but each area does.
4. Click a few cells or shift-drag a box to show manual editing. Groups
   update and keep their numbers.
5. Click **Preview path**, then **Fly** (in the Flight panel at the bottom right). Watch the simulated drone fly the
   route and land on the dock.
6. Sweep then confirm: in **Tasks**, **Scatter 10 in area 1** (or **Place on
   map**) to hide simulated targets, ask the agent to **plan a sweep of the
   west field**, press the **Fly sweep** button the agent puts under its reply
   (or **Fly** in the Flight panel), then ask it to **plan the confirm run** and
   press **Fly confirm run** (or **Run queue** in Tasks). The suspects and the planned legs show on the
   map; the drone flies a leg, lands, charges and flies the next, and the
   suspects turn green as they are visited.
7. Or skip the sweep: **Generate tasks** (20 suspects), then **Run queue**.

## Fly on ArduPilot SITL

The planner can fly its route on ArduPilot SITL, the real ArduPilot flight
code running against a simulated quad. SITL runs headless in Docker, and you
watch the flight on the planner's map (and, if you like, in a ground control
station at the same time). How it works and its limits are in
[docs/concepts/sitl.md](docs/concepts/sitl.md).

### On Windows (the demo)

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/)
running, plus uv and Node as above. Docker Desktop uses WSL2 underneath, but
you don't need to open or set up a Linux distro.

1. Start SITL from the repo root and leave it running:

   ```powershell
   docker compose -f sitl/compose.yaml up --build
   ```

   The first run downloads and compiles ArduPilot (about 10-20 minutes).
   Later runs start in a few seconds without `--build`. It is ready when the
   log shows `SERIAL0 on TCP port 5760`. Each start is a fresh quad sitting on
   the dock.

2. In `backend/.env`, add:

   ```
   FLIGHT_BACKEND=sitl
   ```

3. In a second terminal, start the planner as usual: `.\run`. Open
   http://localhost:8000. The Drone panel shows an **ArduPilot SITL** chip and
   "On dock, ready" once it is connected.

4. Select an area (or ask the agent), click **Preview path**, then **Fly**.
   The mission uploads, the autopilot arms (this can take up to a minute
   right after SITL starts, while its GPS and EKF settle), takes off, flies
   the passes and lands on the dock. The panel counts the waypoints the
   autopilot reports reached. **Abort** switches it to RTL.

   Click **3D** (top right of the map) to tilt the view and watch the quad
   fly at its real altitude over the field, or **Chase** to have the camera
   follow it. Right-drag or Ctrl+drag turns and tilts the camera; **2D**
   goes back to the planning view. See
   [3D view](docs/concepts/sitl.md#3d-view).

5. Optional, for a standard autopilot view next to the planner: install
   [QGroundControl](https://docs.qgroundcontrol.com/master/en/qgc-user-guide/getting_started/download_and_install.html)
   or [Mission Planner](https://ardupilot.org/planner/docs/mission-planner-installation.html)
   and connect it over **TCP to 127.0.0.1, port 5762**.
   - QGroundControl: Application Settings > Comm Links > Add, type TCP, host
     `127.0.0.1`, port `5762`, then Connect.
   - Mission Planner: top right, choose TCP, click Connect, enter `127.0.0.1`
     and `5762`.

   It shows the same vehicle, its mode and its mission (read the mission in
   the GCS after Fly uploads it). The planner's own panels cover in-flight
   monitoring; use the GCS for parameters, calibration and setup.

To run the simulation five times faster than real time, set `SIM_SPEEDUP=5`
in `backend/.env` (the planner sends it to SITL when it connects), or set
`SPEEDUP` when you start SITL: `$env:SPEEDUP=5; docker compose -f sitl/compose.yaml up` in
PowerShell (`SPEEDUP=5 docker compose ...` in bash). Ctrl+C stops SITL.

If Fly says it is not connected: check that the SITL container is running
and that nothing else is using port 5760.

### Headless (cloud, Linux, CI)

```bash
docker compose -f sitl/compose.yaml up --build -d     # or SPEEDUP=10 for quick runs
cd backend
uv run python -m tools.fly_sitl --area 2              # flies the east field, prints a JSON report
uv run python -m tools.fly_queue --divots 20 --charge-speedup 600   # 20 suspects in legs with charge stops
SITL_TEST=1 uv run pytest tests/test_sitl_flight.py -s
```

CI (`.github/workflows/ci.yml`) does the same on every PR and push to
`main`: the backend tests, then the east field flown on SITL at 10x speed
and a 24-suspect queue flown in legs with charge stops. The SITL
image is kept in the GitHub Actions cache, so it only recompiles when
`sitl/` changes.

## Numbers are estimates

Pass spacing assumes 15 m altitude, an 80 degree camera field of view and 70%
sidelap (about 7.6 m between passes), flown at 5 m/s with 3 s per turn. The
simulated battery follows the task queue's energy model: a 4S 5000 mAh
pack drawing a fixed, uncalibrated current per flight phase. The real
airframe uses a 6S pack, so the energy model has to be recalibrated from a
logged hover. All of these are placeholders until the camera is chosen and
the airframe's battery use is measured.

## Site data

`backend/app/data/osm_field.json` is a snapshot of the OSM features around
the field (its two pitches, nearby buildings and parking lots), read from
the OSM API on 2026-12-01. The pitches are the survey areas. See
[Site data](docs/concepts/site-data.md).

## Layout

```
backend/   FastAPI app: site model, grid, grouping, planner, agent, sim, w3w cache
  app/survey_site.py  OSM snapshot -> survey areas, dock, context features (local meters)
  app/geo.py       dock-centered local frame and 3 m cells (mirrored in frontend/src/geo.ts)
  app/planner.py   4-connected groups with stable ids, coverage path planning
  app/state.py     the mission draft: selection, groups, previews, route
  app/agent.py     Claude tool-use loop and tools
  app/sim.py       simulated drone and telemetry
  app/tasks.py     tasks and fake suspects;  app/energy.py  the battery energy model
  app/charge_plan.py  split a task queue into one-battery legs with charge stops
  app/vehicle.py   the planner/vehicle boundary (LegMission, VehicleLink)
  app/task_queue.py   fly the legs, update task status, charge between legs
  app/scan.py      hidden targets you place, and the simulated camera that finds them
  app/vitals.py    message log and health checks shared by the sim and SITL
  app/mavlink_mission.py  route -> ArduPilot mission items, MAVLink mission upload
  app/sitl_drone.py       flies the route on ArduPilot SITL (FLIGHT_BACKEND=sitl)
  tools/fly_sitl.py       headless SITL flight with a pass/fail report
  tools/fly_queue.py      headless SITL suspect queue with charge stops
  tests/           pytest (the agent test uses a scripted client, no API calls)
frontend/  Vite + TypeScript + MapLibre GL (+ three.js for the 3D view, src/view3d.ts)
  src/layout.ts    dashboard panels (dockview): default layout, save/restore, Panels menu
  src/panels.ts    instrument panels and message log; src/hud.ts the attitude indicator
  src/tasks.ts     the Tasks panel and the suspect and leg map layers
sitl/      ArduPilot SITL in Docker (Dockerfile, compose.yaml, start script, parameters)
```

Run the tests with `cd backend && uv run pytest`.

## Docs

The system block diagrams ([overview](docs/system-overview.md),
[technical](docs/system-block-diagram.md)), concept explanations (the grid,
coverage path planning and boustrophedon decomposition, site data, the
agent, SITL, the task queue) and a design decision log are in
[`docs/`](docs/README.md).

## Not done yet

The survey redesign's planner work: area partitioning into one-battery
sub-areas, simulated confirm-sensor readings, fusion and the probability
map, sensor choice and module swap missions, the detector bridge, and
renaming the remaining "divot" code names. The full list is under
[D13](docs/decisions.md#d13-pivot-to-an-autonomous-survey-platform-with-mine-survey-as-the-demo).

Also: brush selection, the agent's `select_box` tool, charge stops for
survey routes (the task queue has them; the Fly button doesn't), saved
missions, and Docker for the planner itself. On the hardware side: flying
the planner on the real drone over the Wyvern Link, precision landing and
real charging on the dock, the module latch and bays, and the thermal
module. See [Open items](docs/system-block-diagram.md#open-items).
