# Design decisions

A short log of decisions that shaped the project. Each entry says what was
decided, why, what else was considered, and what would make us revisit it.
Add an entry when a PR makes a choice that someone would otherwise have to
ask about later. Don't rewrite old entries. If a decision changes, add a new
entry that replaces the old one.

---

## D1. Plan on a 3 m grid anchored at the dock

**Status:** accepted (M1)

**Decision.** Users and the agent select survey areas as 3 m cells in a
dock-centered local frame. Connected cells form groups, and the planner works
from the cells.

**Why.** Cells are easy to edit (click, add a box, remove a box), easy to
compare and send between backend and frontend, and the same idea works for
a user's hand selection and a selection made from an OSM feature. The dock as
origin makes every index readable as a distance from home.

**Alternatives.** Free-hand polygons, which are more precise but harder to
edit, merge and subtract reliably. Selecting OSM features directly as
polygons, which can't express "this part of the fairway".

**Revisit if** the camera footprint or the precision we need makes 3 m the
wrong size, or if we cover areas so large that the cell count gets slow.
See [coordinate frame and grid](concepts/coordinate-frame-and-grid.md).

---

## D2. Use an OpenStreetMap snapshot for course data

**Status:** accepted (M1)

**Decision.** Course geometry comes from an OSM snapshot stored in the repo,
not from live queries or hand-traced shapes.

**Why.** It is free and already mapped. A snapshot keeps tests and demos
repeatable and works offline.

**Alternatives.** Live Overpass queries (fresher, but a network dependency
and results that can change). Tracing from our own imagery (accurate, but slow
and a separate job).

**Revisit if** the OSM outlines are wrong in ways that affect a survey, or
once we have our own orthomosaics to trace from.
See [site data](concepts/site-data.md) (the course data page until 2026-12-01).

---

## D3. The LLM calls the planner and never does geometry itself

**Status:** accepted (M1)

**Decision.** The agent works only through tools that run the same code as
the UI. It never produces coordinates, areas or waypoints itself, and it
cannot start a flight.

**Why.** Geometry has to be correct and testable. Model output is neither.
With this split, the agent's mistakes show up on the map and can be undone,
and a human stays the only one who can start a flight.

**Alternatives.** Letting the model write waypoints directly (fragile and
can't be checked). No agent at all (works, but loses the natural-language
planning the project is about).

**Revisit if** we add tools that act on the real aircraft. Those need their
own confirmation steps.
See [agent](concepts/agent.md).

---

## D4. Boustrophedon decomposition on scanlines, with a sweep angle search

**Status:** accepted (M1, PR #2)

**Decision.** Each group is split into pieces with a scanline version of
boustrophedon cell decomposition, at 36 sweep angles plus the long axis. The best few
angles are planned fully, and pieces are ordered with nearest neighbor plus
2-opt.

**Why.** One set of passes along the long axis flew over the rough on curved
and dogleg fairways (55% of hole 6's path). The scanline version uses the
same split and merge rule as exact BCD, in about 30 lines, on the rows we fly
anyway.

**Alternatives.** Exact BCD on polygon vertices (fewer pieces, much more
code). Grid-based coverage that visits each cell (lots of turns, a poor fit
for a camera that covers about 25 m). Splitting each fairway by hand (doesn't
scale, and the agent couldn't do it).

**Revisit if** piece counts or turn counts become the main cost (for example
once there are battery limits per sortie), or if coverage at the edges turns
out to be too thin.
See [coverage path planning](concepts/coverage-planning.md).

---

## D5. Keep docs in `/docs`, not the GitHub Wiki

**Status:** accepted (2026-11-10)

**Decision.** The concept docs live in `/docs` in this repo and are reviewed
in PRs, with a docs checkbox in the PR template.

**Why.** The GitHub Wiki is a separate git repo. Its edits don't go through
review or CI, and a page can't be tied to the version of the code it
describes. While the planner is changing quickly (M2 and M3), docs that live
next to the code are the only ones that will realistically stay accurate.

**Alternatives.** The GitHub Wiki (easier to edit in the browser).
Publishing `/docs` to the Wiki with an Action (more CI work for little gain
right now).

**Revisit if** the project needs a public-facing site, at which point
`/docs` can be published with GitHub Pages without moving anything.

---

## D6. Run SITL headless in Docker and show it on the planner's map

**Status:** accepted (2026-11-16)

**Decision.** ArduPilot SITL (generic ArduCopter quad) runs headless in a
Docker container on every platform, with MAVLink on TCP ports 5760 (the
planner) and 5762 (an optional ground control station). The planner stays a
native app. The visual demo is the planner's own map plus, optionally,
QGroundControl or Mission Planner on Windows. No 3D simulator.

**Why.** On Windows, Docker Desktop hides WSL2 behind one installer and one
command, and the container only needs TCP ports, which Docker Desktop
forwards to `localhost` reliably. Nothing in the demo needs a Linux GUI, so
WSLg, GPU drivers and X servers are out of the picture. The same image is
used for the headless cloud test, so what is tested is what is demoed. The
planner's map already shows what matters for a survey: the planned passes
and the autopilot's real track.

**Alternatives.** SITL directly in a WSL2 distro (works, but means managing
a distro, its networking and an ArduPilot build by hand). Gazebo with WSLg
(a 3D view of a generic quad, at the cost of a GUI stack, GPU setup and a much
larger install; worth it once there is a real airframe model and a camera to
simulate). Mission Planner's built-in simulator (easy, but downloads its own
SITL build and home location, so it isn't the same setup as the test).

**Revisit if** we need a camera or sensor simulation (then Gazebo), or once
the real airframe has its own SITL model.
See [ArduPilot SITL and MAVLink missions](concepts/sitl.md).

**Update (2026-11-17).** The 3D view came from the planner's map instead of
a simulator: see [D7](#d7-show-flights-in-3d-on-the-planners-map-not-in-gazebo).

## D7. Show flights in 3D on the planner's map, not in Gazebo

**Status:** accepted (2026-11-17)

**Decision.** The 3D view of a flight is drawn in the browser, inside the
planner's existing MapLibre map, with three.js: a quad model at its real
altitude and attitude, the planned passes at survey altitude, the flown
track in 3D, and the dock pad. It is driven only by the telemetry WebSocket,
so it works the same for the built-in sim and for ArduPilot SITL. A 2D / 3D /
Chase toggle switches views. SITL stays headless.

**Why.** It needs nothing new on Windows: no X server, WSLg, GPU passthrough
or second container, just the browser the demo already uses. It sits on the
satellite imagery of the actual course, next to the selection and the plan,
which is what a viewer wants to see. Gazebo would fly the same generic quad
over an empty world unless we built a course model, and its physics wouldn't
be used (SITL flies its own). The model is only a picture: everything it shows
comes from the autopilot's telemetry (position, altitude, heading, roll and
pitch from `ATTITUDE`).

**Alternatives.** Gazebo Harmonic with `ardupilot_gazebo` in Docker, shown
through noVNC or Gazebo's web viewer (software rendering in a container is
slow, the image is several GB, and the plugin build is one more thing to keep
working; the world would still need the course). QGroundControl's or
Mission Planner's map (2D, fine as a second screen). Cesium with 3D terrain
(heavier, and terrain under a flat golf course adds little).

**Limits.** Ground is flat at the dock's height (no terrain), so altitudes
are relative to the dock, as the mission's are. The drone and dock are drawn
enlarged when zoomed out (the legend says how much). Telemetry is 5 Hz, so the
model is smoothed between updates.

**Revisit if** we add camera simulation or obstacle avoidance (then Gazebo
earns its setup), or the site has real elevation changes (then add a terrain
source).

## D8. Google photorealistic 3D tiles, with OSM boxes as the fallback

**Status:** accepted (2026-11-17)

**Decision.** With `GOOGLE_MAPS_API_KEY` set, the 3D view loads Google
Photorealistic 3D Tiles (with 3d-tiles-renderer, in the same three.js scene
as the drone). OSM building footprints, extruded, show first and stay when
there is no key or Google fails. One Google session per page load, opened
only when a 3D view is first shown. No tile caching beyond the browser's.

**Why.** On a golf course the obstacles at survey altitude are trees, and
only the photorealistic mesh has them. OSM boxes cost nothing and need no
key, so the 3D view always has something. Billing is per session, not per
tile, so loading tiles only near the route would not save money and would
leave the scene patchy.

**Limits.** Google's terms forbid storing tiles and extracting data from
them, so the demo needs a network connection for the mesh, and clearances
must not be computed from it. The OSM heights are mostly estimates.

**Alternatives.** OSM boxes only (free, but no trees). Cesium ion or
CesiumJS (another renderer next to MapLibre). A course model built from
USGS 3DEP LiDAR (allowed to measure, would support automatic tree-clearance
checks; more work, a good next step if clearance matters).

## D9. An in-flight dashboard in the web app, QGC for setup

**Status:** accepted (2026-11-17)

**Decision.** The planner shows what a ground station shows during a flight
(attitude, battery, GPS, EKF and sensor health, vibration, arming checks,
autopilot messages, link, rangefinder, mission progress) as panels in the web
app, next to the map and the plan. Setup stays in QGroundControl (or Mission
Planner): parameters, calibration, firmware, radio and mode setup, tuning,
logs. The whole app is a dockview layout: every panel can be dragged by its
tab, stacked as tabs, resized, floated, closed and reopened, and the layout is
saved per browser with a reset.

**Why.** During a survey flight you want the plan, the track and the
vehicle's health on one screen, from the same telemetry the planner already
reads. Rebuilding QGC's setup screens would be a lot of work for something
QGC already does well, and mistakes there make the drone unsafe.

dockview (`dockview-core`, no framework) because the ask was tabs you can
move around: it is an IDE-style docking layout with tab stacking, split
resizing, floating groups and JSON save/restore built in, with no
dependencies, TypeScript types, an MIT license and frequent releases (8.9.0
on 2026-11-08). It needs no React, so it fits the existing vanilla
TypeScript frontend. One wrinkle: 8.x ships its CSS only inside its UMD
build, so `vite.config.ts` resolves `dockview-core` to that file.

**Alternatives.** GridStack.js (a dashboard grid of tiles that you drag and
resize, also vanilla and well maintained; no tab stacking, and the map and
the long panels fit a docking layout better than a tile grid). Golden Layout
(the classic docking library, but slow releases and a heavier API).
FlexLayout and rc-dock (React only). A fixed layout with collapsible
sections (simplest, but not what was asked). Embedding QGC (not possible in a
browser; QGC is a Qt desktop app).

**Revisit if** the dashboard grows commands beyond Fly and Abort (then decide
who is in control and add confirmations), or we need layouts shared between
people (then store them on the backend).
See [Flight dashboard](concepts/dashboard.md).

## D10. Route first, split second for charge stops, with a conservative energy model

**Status:** accepted (2026-11-23)

**Decision.** A task queue is split into battery-sized legs by building one
tour through every task (`planner.plan_tour`), cutting it into legs with an
exact dynamic program (fewest legs, then least energy), and re-ordering the
stops inside each leg. Each leg must land with a 30% reserve by an energy
model that uses a fixed current per flight phase times a 1.15 margin. The
currents are placeholders for an X500 V2 class quad on 4S 5000 mAh, set on
the high side, and labelled uncalibrated everywhere they show. The planner
outputs plain legs (`charge_plan.LegPlan`); a vehicle link (`vehicle.py`)
flies them, so the built-in sim, SITL and later a real Pixhawk are swapped by
configuration, not by changing the planner.

**Why.** It reuses the tour planner we already trust, needs no new
dependency, runs in well under a second for 60 tasks, and the split is exact
for a given tour. A fixed-current model is the simplest thing that can be
calibrated from two logged flights (a hover and a survey leg), and being
conservative before calibration means extra charge stops, not a drone that
runs flat over a fairway. Re-planning only when a leg ends early keeps the
plan on screen the plan that flies.

**Alternatives.** A full capacitated vehicle routing solver such as Google
OR-Tools (better balanced legs, a large dependency, slower to explain).
Greedy splitting (fill each leg until the next task doesn't fit; simple but
can need more legs than the exact split). An energy model from rotor physics
(more accurate in principle, but it needs airframe data we don't have yet).
Re-planning after every leg (adapts to measured use, but the plan shown keeps
changing and can come out with more legs).

**Revisit if** the measured mAh per leg (shown next to the prediction)
differs a lot from the model after calibration, legs come out badly
unbalanced in practice, or tasks need time windows or priorities (then a real
VRP solver earns its place).
See [Task queue, legs and charge stops](concepts/task-queue.md).

## D11. Divot scans: detection by geometry, and a person starts every flight

**Status:** accepted (2026-11-23)

**Decision.** In simulation the user places hidden divots, a scan run finds
every one that passes under the camera footprint (with a position error,
and no simulated misses), and the found ones become tasks for the repair queue.
The agent can plan scans (`plan_scan`) and repairs (`plan_repair`) and read
the results, but it cannot start a scan, a queue run or any flight: a person
presses Fly survey or Run queue (Fly and Scan route were merged into one
survey flight on 2026-11-24). The agent sees only what the drone would
know (how many it found), not the hidden positions or how many there are.

**Why.** mj chose "agent plans, you press Fly/Run" when the scan tools were
added. The same code will drive a real Pixhawk, so keeping a person on every
launch avoids a rule that would have to be taken back for hardware. Geometric
detection is enough to exercise scan-then-repair end to end without picking a
camera or writing a vision model; hiding the ground truth from the agent
keeps its answers honest about what a real scan would report.

**Alternatives.** Let the agent start flights in simulation only, behind a
setting (offered, not chosen). Detect from rendered imagery or a camera
model (more realistic, but needs the camera and a vision pipeline first).

**Revisit if** a real camera and detector are chosen (replace the geometry
with measured detection rates), or flights need to start unattended (then
decide who is in control and how a person can stop it).
See [Task queue, legs and charge stops](concepts/task-queue.md#scan-then-repair).

**Update (2026-12-01).** The agent can now *offer* a flight: after it plans a
sweep that fits one battery or a confirm run, the chat shows a **Fly sweep**
or **Fly confirm run** button under its reply (mj's ask, to plan and launch
in one place). The person still presses it; it does exactly what Fly or Run
queue does, and only the newest offer is live. When a sweep or confirm run
ends, the agent reports it on its own and offers the next step, so the loop
is: ask, press Fly, read the summary, press Fly again. See
[Agent](concepts/agent.md#our-choices-and-limits).

## D12. One survey flight, and passive charging on the dock

**Status:** accepted (2026-11-24)

**Decision.** Fly and Scan route are one button, **Fly survey**: every
coverage flight has the camera on and finds any placed divots under it. The
dock charges the pack passively whenever the drone sits on it landed and
disarmed (`charger.DockCharger`); pressing Fly survey or Run queue no longer
starts a charge. A flight waits on the dock only when the pack holds less
than its estimate plus the landing reserve.

**Why.** mj, 2026-11-24. The two buttons flew the same route and differed
only in whether detection ran, which read as two features. A real dock
charges whenever the drone is on it, and making every flight sit through a
full top-up delayed short flights for nothing.

**Alternatives.** Keep both buttons with clearer labels (offered, not
chosen). Charge to full before every leg (the old behavior: simpler, but it
waited even when the pack had plenty).

**Revisit if** a real dock reports its own charge (then the charger only
reads it), or surveys need a camera-off mode (for example to test flight
without detection).

**Update (2026-12-01).** The button is now just **Fly**, and the one kind of
coverage flight is called a **sweep** everywhere in the UI (mj: there is no
reason to fly a coverage path without looking for suspects). The Flight
panel moved to the bottom strip, right of Messages, so the agent chat gets
the full height on the right.

---

## D13. Pivot to an autonomous survey platform, with mine survey as the demo

**Status:** accepted (2026-12-01)

**Decision.** The project stops being a golf divot finder and repairer. It
becomes an autonomous data collection platform for long-term or repetitive
survey: plan an area, sweep it, swap to the sensor a suspect needs, confirm,
map, recharge, repeat. The demonstration use is surface-laid mine and IED
survey for a military unit, labeling and mapping only. Specifically:

- The RGB sweep uses the VTX's camera, always on board, and the object
  detector runs on the ground PC from the video downlink. Nothing on the
  drone runs a model; the Wio Lite AI is a translation layer to MAVLink.
- Confirm sensors are swappable modules, one at a time: a real thermal
  camera, and a mock ground-penetrating radar and magnetometer with
  simulated readings. 3D lidar is a nice-to-have, not funded.
- Modules send readings, not images, over MAVLink; raw frames stay on the
  module.
- The drone swaps modules itself by landing on dock bays and using a
  latch. Planner-prompted manual swap is the fallback.
- The planner fuses readings into a per-suspect probability (log-odds with
  measured likelihoods). Swept areas with nothing found are never shown as
  cleared.
- The user draws an area and the planner splits it into one-battery
  sub-areas.
- Precision landing uses QR-style fiducial tags on the dock bays, seen by
  the downward camera. No RTK (keeps the cost per drone down), so suspects
  are re-acquired visually on confirm runs and reported with about 2 m
  uncertainty.
- The module connector and latch interface are an open standard, so users
  can build their own tools.
- The test site is an open field at 33.978814, -117.319722 (Riverside,
  California), replacing the golf course.

**Why.** mj, 2026-12-01. Reviewers kept asking what the project is for.
Surface-laid mines are a real problem that drones with cameras handle well
today, and below-surface detection with any one sensor gives many false
positives, which is why fusing several sensors on the same spot is the
point. A smaller drone carrying one heavy sensor at a time is cheaper than
one carrying all of them. Keeping the platform general, with mines as the
example, answers "what for" without tying the work to one industry. The
existing scan, task queue and charge stop code maps onto sweep, confirm and
recharge almost one to one.

**Alternatives.** Keep golf divots (dropped: weak purpose). Physical mine
clearance or marking from the drone (rejected: unsafe, out of scope).
Carry every sensor at once on a larger drone (more expensive, shorter
flights). Manual module swaps only (simpler, but not autonomous; kept as
the fallback). Run detection on board (the Wio Lite AI is too small, and it
would need images over a link that can't carry them).

**Revisit if** the automatic swap isn't reliable in time for the demo (fall
back to planner-prompted manual swap), or the video downlink can't support
detection (record on board and detect after landing).

**Follow-up code work (proposed, not started):**

1. Area partitioning: draw a polygon, split the coverage route into
   one-battery sub-areas with route-first, split-second (as in D10), with
   the transit to and from the dock counted and the chosen module's weight
   in the energy model. Show each sub-area on the map.
2. Rename the domain: divots to suspects, scan to sweep, repair to confirm.
   Done for the test site (D14) and for user-facing text; code names still
   say divot, scan and repair.
3. Simulated sensor readings: hidden props with a type, depth and metal
   content; a noise model per sensor that gives readings by distance and
   height; false-positive clutter. Feed them through the same path as real
   MAVLink readings.
4. Fusion and the probability map: per-suspect log-odds, likelihood tables
   per sensor, a map layer with probability, sensor count and swept area,
   and GeoJSON and Cursor on Target export.
5. Sensor choice: pick the next module for each suspect (by expected
   information, weight, time of day for thermal) and group suspects by
   module into confirm legs.
6. Module swap missions: bays in the dock model, the gripper commands, the
   latched-module check before takeoff, per-module energy, and the manual
   swap prompt fallback.
7. Confirm leg mission items: descend to a sensor's height with the lidar,
   fly a small search pattern around the suspect, hold, climb back.
8. Detector bridge: read the ground station's RTP video, run the detector,
   timestamp detections, project them to the ground with the pose at frame
   time, and create suspects. Lower the sweep altitude setting.
9. Agent tools: `plan_sweep`, `plan_confirm`, and reading the probability
   map. It still never starts a flight.

---

## D14. Test site: an open field at UC Riverside, as numbered survey areas

**Status:** accepted (2026-12-01)

**Decision.** The planner's test site moves from the golf course to an open
field at UC Riverside (mj's pick, near 33.978814, -117.319722). The field's
two OSM pitches become survey areas 1 (west field) and 2 (east field), and
holes, fairways, greens and tees are gone from the code, the agent's tools
and the map. The dock sits on the field's south edge where the pitches meet
(33.978270, -117.319120, ground at about 345 m), and SITL starts there.
User-facing text says sweep, suspects and confirm; code names keep divot,
scan and repair for now.

**Why.** The golf course no longer fits the purpose (D13), and the field is
where the team can actually fly. Numbered areas are the simplest thing the
agent and the tools can name, and they are what area partitioning will
produce later.

**Alternatives.** Keep the course as a second site behind a setting (more
code paths for no demo value). Hand-trace the field instead of using OSM
(more exact edges, slower, and the pitches are already mapped). Put the
dock at mj's point, which is the middle of the west pitch (it would sit
inside the area being surveyed).

**Revisit if** the team flies somewhere else (change the snapshot, the dock
constants and `HOME_LOC` together), or area partitioning lands (then areas
come from the user's drawing, not only from OSM).
See [site data](concepts/site-data.md).

---

## D15. The survey plan in stages, and the agent may start a flight you ask for

**Status:** accepted (2026-12-01)

**Decision.**
- The plan is five stages, shown in the Plan panel with the tools on the
  drone and the dock:
  1. Sweep with RGB + thermal.
  2. Thermal re-sweep in a good thermal window (dawn or dusk on a simulated
     clock). It reads every suspect with thermal.
  3. Magnetometer on the suspects.
  4. GPR on the suspects.
  5. Hand off the probability map.
- Stages 2 to 4 can be skipped, from the Plan panel or by asking the agent,
  to keep a demo short.
- When a good thermal window opens with the re-sweep still to do, the app
  prompts the agent once to offer it.
- The sweep never misses an object under the camera (mj, 2026-12-01: a miss
  model is more realistic but makes the demo confusing). `SWEEP_MISSES=1`
  turns on a placeholder miss model.
- Each confirm stage swaps the sensor on the dock first (simulated) and
  reads every suspect once.
- A stage's full-path alternative is shown with its estimate. It can't fly
  until area splitting exists.
- After each stage the agent reports and offers the next one on buttons.
- The agent can also start a flight itself (`start_flight`), but only:
  - when the user's own message asks for it,
  - for a plan the agent already offered in this conversation,
  - once per offer.
- Automatic updates never start flights. `AGENT_CAN_FLY=0` turns it off.

**Why.** mj wants planning and launching in one place: ask, read the plan,
then press Fly or just type "go". Typing "go" after reading the plan is as
deliberate as pressing the button, and the guards keep the agent from
deciding on its own to fly. Suspects-only is the default because the
magnetometer and GPR read a 0.5 to 1 m strip, low and slow (Yoo et al.
2021). Full-path coverage of the east field is 11 to 42 batteries by the
placeholder model. See [Sensors](concepts/sensors.md).

**Alternatives.**
- Keep buttons as the only way to start a flight (D11 as it was).
- Fly every sensor over the full path. That is impractical without area
  splitting and many hours of flight.
- Let the agent chain stages unattended. Rejected: a person approves every
  flight.

**Revisit if** the planner drives a real vehicle. Then decide whether
"type go" stays on (the safety pilot is still the backstop) and add a
confirmation that names the vehicle. Also revisit when area splitting lands,
so full-path runs can fly, and when real sensor rates replace the
placeholders.

## D16. A sweep too big for one battery flies as legs

**Status:** accepted (2026-12-01)

**Decision.**
- When the previewed sweep is more than one pack's usable charge, Fly splits
  it into legs along the planned path (`sweep_split.py`). Each leg fits one
  battery, takes off from the dock, and lands to charge before the next.
- The cut is greedy: a leg goes as far along the path as one battery allows,
  ending partway along a segment if needed, and the next leg starts from the
  same point. Nothing is skipped or flown twice.
- One Fly press flies every leg. The preview, the map (ringed dots at the
  cuts) and the agent all show the legs and charge stops.

**Why.** mj asked how a large area that doesn't fit the battery gets flown.
Before this, a sweep was all or nothing and the user had to split it by
hand, area by area. Cutting the already-planned path keeps the coverage
planner unchanged and is easy to check: the legs together are exactly the
original path.

**Alternatives.**
- Re-plan coverage per piece (split the area first, plan each piece). Gives
  tidier legs that don't cut mid-pass, but needs `plan_tour` with a length
  limit per sortie and more code.
- Balance the legs (equal length) instead of greedy. Same number of legs; a
  later tweak if a short last leg matters.

**Revisit if** the energy model is calibrated (legs are filled to the
estimate's limit, so its error decides how much reserve is really left), or
when full-path confirm runs get a strip coverage path: they can reuse this
split.
