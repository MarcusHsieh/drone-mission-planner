# Sensors, swaps and the survey plan

## In this project

The drone carries the downward RGB camera all the time and **one** swappable
sensor. The dock holds the others. The Plan panel shows all four, which one
is mounted, the simulated time of day, and the plan as five stages:

1. **Sweep with RGB + thermal** over the selected area. Every object the sweep
   passes over becomes a suspect. In the simulation mines and clutter look the
   same from the air, so both become suspects. The sweep never misses an
   object under the camera (`SWEEP_MISSES=0`, kept off for the demo).
2. **Thermal re-sweep at dawn or dusk.** The same sweep again in a good
   thermal window. It gives each suspect a thermal reading (`thermal_read`:
   `tp` 0.8, `fp` 0.4), which moves its probability. The stage shows
   "waiting" with the next window's time until one opens. When it opens, the
   agent offers the re-sweep on its own (see [Agent](agent.md)). A first
   sweep flown in a good window already counts as the re-sweep.
3. **Magnetometer on the suspects.** The drone swaps thermal for the
   magnetometer on the dock, then visits each suspect in legs with charge
   stops (the [task queue](task-queue.md)).
4. **GPR on the suspects.** The drone swaps again and does a second visit.
5. **Hand off the probability map.** Press **Hand off** in the Plan panel
   (or ask the agent, `hand_off_map`). It opens the results view: every
   suspect with its probability, readings and position, the areas surveyed
   with nothing found, the stages not done, and a GeoJSON download
   (`GET /api/report?format=geojson`). It works before every stage is done
   ("Hand off now") and lists what wasn't. A new suspect or reading after
   the hand-off makes it stale until it's handed off again. Each suspect shows its probability:
   likely (70% or more, red), unclear (amber), unlikely (30% or less, grey).
   An area with nothing found is "surveyed, nothing found", never "cleared".

Each confirm stage also shows the **full path** alternative, which covers
the whole selection with that sensor. It shows the length, the time and the
number of batteries. On the east field this is about 5.7 km and 11 batteries
for the magnetometer, and 11.4 km and 42 batteries for GPR, by the
placeholder energy model. Full-path runs only have an estimate for now. They
need a low strip coverage path with readings along it, which isn't built.
Splitting into one-battery legs is built (sweeps use it, see
[Coverage planning](coverage-planning.md#sweeps-too-big-for-one-battery)), so that part is ready for them.

Stages 2 to 4 have a **Skip** button (and the agent has `skip_stage`), for a
short demo. The map is done when every stage is done or skipped.

**The clock.** `simclock.py` runs a simulated time of day, 60 times faster
than real time (`CLOCK_SPEEDUP`), starting at 12:30 (`CLOCK_START_HOUR`), in
the midday thermal slump. Thermal is good from 05:30 to 09:30 and 17:00 to
21:00, poor from 11:00 to 16:00, and fair otherwise, following the flight
times in Butt et al. 2024. The Plan panel's Dawn, Noon and Dusk buttons jump
the clock (`POST /api/clock`).

After each stage the agent reports what happened and offers the next stage.
It puts the choices on buttons under its reply. You can press a button, use
the Plan panel, or type "go" (see [Agent](agent.md)).

| Code | What it does |
| --- | --- |
| `backend/app/sensors.py` | The four sensors, the dock's rack (`SensorRack.mount` does the simulated swap), the Bayes update, mock readings, full-path estimates |
| `backend/app/simclock.py` | The simulated time of day and its thermal windows |
| `backend/app/stages.py` | The five stages with status, swap, suspects left to read and the full-path estimate. `GET /api/queue` returns them as `stages` |
| `backend/app/task_queue.py` | `start(sensor)` and `set_sensor`: a confirm run with one sensor, one reading per suspect per sensor |
| `backend/app/scan.py` | Placed objects carry their ground truth (`mine_metal`, `mine_plastic`, `clutter_metal`, `clutter_other`). Scatter adds 0.4 pieces of clutter per mine |
| `frontend/src/tasks.ts` | The Plan panel's tool rack and stages, and marker colors by probability |
| `frontend/src/results.ts` | The results view opened by Hand off: the table, the not-done stages and the GeoJSON download |

## Background

Which sensor sees what, from the sources we read:

- **RGB camera** sees what is visible on the surface. It misses anything
  under grass, dust or camouflage. Gallagher et al. (2025, arXiv 2512.20487)
  flew 21 inert mines at 5 to 30 m. RGB alone came close to RGB fused with
  thermal, and small anti-personnel mines were hard for every combination.
- **Thermal camera** sees objects that heat and cool differently from the
  soil, plastic included. It works best near dawn and dusk and fails at
  thermal crossover, when object and soil read the same temperature. In the
  same study, thermal accuracy fell from 82% at 5 m to 32% at 20 m. Butt et
  al. (2024, arXiv 2410.23998) detected 88% of buried test targets from 1 to
  2 m, flying only 6 to 10 AM and 5 to 10 PM.
- **Magnetometer** sees ferrous metal within about a metre. Yoo et al.
  (2021, Sensors 21:3175) flew a fluxgate magnetometer over the Korean DMZ:
  - Setup: hung on a 50 cm pendulum about 1.2 m below a 5 kg hexacopter, to
    get away from motor noise. They used RTK GPS and a laser altimeter, and
    flew at 1 m altitude, 1 m line spacing and 1 m/s.
  - Signal: an M16 gave over 5 nT at 1 m, but almost nothing at 2 to 3 m.
  - Results: all 9 anomalies they flagged turned out to be rebar, cans,
    shells, pipes, a motor, construction waste or nothing. None was a mine.
- **GPR** sees objects that differ from the soil, plastic or metal, buried
  or on the surface. It has to be close to the ground and fly slowly, and
  rocks, roots and wet soil give false alarms.

No sensor sees everything. That is why the plan pairs two sensors for the
wide-area sweep and adds two different point sensors on each suspect.

## Our choices and limits

- **Suspects only, by default.** The magnetometer and GPR read a strip 0.5
  to 1 m wide, low and slow. Covering a field with them takes hours and many
  batteries, while visiting 10 to 50 suspects takes one or two legs.
- **Sweep with RGB + thermal.** The camera is always on board, so thermal is
  the swappable sensor on the sweep. A second thermal sweep at another time
  of day is cheaper than re-flying the area with point sensors, so it is
  stage 2.
- **Probabilities use Bayes in odds form.** Each sensor has a true positive
  rate and a false positive rate (`tp`, `fp` in `sensors.py`). The planner
  knows only those two numbers, not what an object is. The simulation draws
  readings from separate per-class hit rates (`p_hit`). A sweep detection
  starts at 50%. All of these numbers are placeholders that show the shape of
  the problem, not measurements:

  | Sensor | `tp` | `fp` |
  | --- | --- | --- |
  | Magnetometer | 0.55 | 0.5 (scrap metal) |
  | GPR | 0.85 | 0.3 |

  So a magnetometer hit barely moves the probability, and GPR does most of
  the work.
- **The sweep finds everything under the camera, mines and clutter alike.**
  A miss model exists (`SWEEP_MISSES=1`: RGB by object type, thermal by time
  of day) but is off, because misses made the demo hard to follow. Every sensor is simulated in this
  build, the cameras included: the sweep is footprint geometry over the
  placed objects, and the other readings are drawn from their ground truth.
  The Plan panel says so once, above the tools.
- **The swap is simulated.** The mounted sensor changes after
  `SENSOR_SWAP_S` (90 s, scaled by `SIM_SPEEDUP`) on the dock. There is no
  bay, latch or gripper model yet (D13 follow-up 6).
- **For the hardware:**
  - The paper hung its magnetometer about 1.2 m below a 5 kg drone, so a
    pendulum mount on our 1.8 kg payload is an open design question.
  - At 1 m line spacing, flying without RTK leaves gaps between lines, which
    is one more reason to use point sensors on suspects only.
