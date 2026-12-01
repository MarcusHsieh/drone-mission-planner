# System block diagram (technical)

This page is the engineering view of the whole system: every block, the port
it uses, what each wire or link carries, how much data each link can move,
and where power comes from. It is written for whoever wires, configures or
debugs the drone, the dock, the sensor modules or the planner. For a
one-page version without port names, see the
[system overview](system-overview.md).

The system is an autonomous data collection platform. The demonstration use
is surface-laid mine and IED survey: an RGB sweep with an object detector
flags suspects, the drone swaps on the dock to a confirm sensor (thermal, or
a mocked ground-penetrating radar or magnetometer with simulated readings),
revisits each suspect, and the planner fuses the readings into a
per-suspect probability. Labeling and mapping only. See
[D13](decisions.md#d13-pivot-to-an-autonomous-survey-platform-with-mine-survey-as-the-demo).

Status as of 2026-12-01: the planner software flies coverage routes, a
simulated sweep and a queue of confirm revisits with charge stops on the
built-in sim and on ArduPilot SITL, at the test field at UC Riverside (see
[site data](concepts/site-data.md)). The detector, fusion, area partitioning
and module swap blocks below are **proposed** and drawn dotted. The airframe
is the chosen build and is not flown yet. Anything marked **TBD** or
**unproven** is still open (see [Open items](#open-items)).

Legend used in every diagram:

- Solid arrow: data or signal. Arrow heads show direction; `<-->` is two-way.
- Thick arrow (`==>`): power.
- Dotted arrow or block: proposed, optional, or not yet proven on hardware.

## 1. Whole system

Three segments: the **air vehicle** with one sensor module latched under it,
the **dock** with charging bays that also hold the modules not in use, and
the **ground station** where the planner and the object detector run. The
operator approves every flight in the planner; a safety pilot can take over
at any time with the handheld ELRS transmitter, which does not depend on the
ground station.

```mermaid
flowchart LR
  subgraph GROUND["Ground station"]
    direction TB
    PC["PC: planner backend + web UI<br/>area partitioning, fusion,<br/>probability map"]
    DETB["Object detector (RGB)<br/>on the PC GPU or CPU"]
    GS["wfb-ng ground station<br/>Wi-Fi adapter that can transmit"]
    TX["Handheld ELRS 2.4 GHz transmitter<br/>(safety pilot)"]
    GS <-- "USB / Ethernet:<br/>MAVLink (UDP)" --> PC
    GS -- "H.265 video (RTP/UDP)" --> DETB
    DETB -. "suspects:<br/>pixel box + frame time" .-> PC
  end

  subgraph AIR["Air vehicle: Sequre BKLI10 10-inch quad"]
    direction TB
    FC["Flight controller<br/>Sequre H743 V2, ArduPilot Copter"]
    VTX["Wyvern Link OpenIPC VTX<br/>+ downward RGB camera"]
    RX["ELRS 2.4 GHz receiver"]
    BAY["Module bay: latch +<br/>pogo connector"]
    MODA["Latched sensor module<br/>(one at a time)"]
    PWR["6S pack + 70 A 4-in-1 ESC<br/>+ 4x 3115 900 KV motors"]
    MODA -. "5 V, UART, ID" .- BAY
  end

  subgraph DOCK["Dock"]
    direction TB
    BAY1["Bay 1: thermal module<br/>+ charge contacts"]
    BAY2["Bay 2: GPR / magnetometer mock<br/>+ charge contacts"]
    BAY3["Bay 3: empty<br/>+ charge contacts"]
    CHG["6S charger(s)"]
    CHG ==> BAY1
    CHG ==> BAY2
    CHG ==> BAY3
  end

  GS <-- "5.8 GHz wfb-ng:<br/>MAVLink both ways" --> VTX
  VTX -- "5.8 GHz wfb-ng:<br/>video down" --> GS
  TX -- "2.4 GHz CRSF:<br/>RC + link stats" --> RX
  RX -. "telemetry back (link quality)" .-> TX
  VTX <-- "UART7 MAVLink" --> FC
  RX -- "UART1 CRSF" --> FC
  BAY <-- "UART4 MAVLink" --> FC
  FC -- "DShot" --> PWR
  FC -. "servo output: latch" .-> BAY
  AIR -. "lands on a bay:<br/>charge, drop or grab a module" .-> DOCK
```

The RGB camera is the VTX's own camera, mounted looking straight down, and
is always on board. That makes the RGB sweep possible with any module
latched, or with none (the lightest and longest sweep). The swappable
modules are only the confirm sensors. This differs from the earlier idea of
"module 1 = detection camera" on purpose: RGB frames have to ride the video
link anyway (see [section 3](#3-data-paths-and-bandwidth)), so a separate
detection-camera module would need its own video path.

## Signals and controls SBD (hand-drawn)

The team's signals and controls block diagram, as drawn for the design
review. Black blocks are parts still to get; blue blocks are parts we have.
It predates the survey pivot: its "modular sensor stack" is now the module
bay and the latched module.

![Signals and controls SBD: flight controller with GPS, lidar, ELRS, Wyvern Link VTX, sensor stack, ESC, motors, pack and dock contacts](img/sbd-signals-and-controls.png)

How it maps to the diagrams below:

| On the drawing | Here | Section |
| --- | --- | --- |
| GPS + compass on UART6 + I2C | Sequre M10-25Q on UART6, QMC5883L on I2C1 | [2](#2-air-vehicle-signals-and-data) |
| Downward lidar on I2C | TFmini-S class lidar on I2C1 | [2](#2-air-vehicle-signals-and-data) |
| ELRS receiver on UART1, CRSF; 2.4 GHz to the RC transmitter | Same | [1](#1-whole-system), [2](#2-air-vehicle-signals-and-data) |
| VTX on UART7 + 10 V; 5.8 GHz video one way, MAVLink both ways to the VRX; VRX to PC | UART7 MAVLink, 10 V BEC power, wfb-ng ground station to the planner PC; the video also feeds the detector | [1](#1-whole-system), [2](#2-air-vehicle-signals-and-data), [3](#3-data-paths-and-bandwidth), [4](#4-power-distribution), [5](#5-ground-station-and-software) |
| Modular sensor stack on UART4 + 5 V | Module bay: UART4 and the FC 5 V rail through a pogo connector to the latched module | [2](#2-air-vehicle-signals-and-data), [4](#4-power-distribution), [7](#7-sensor-module-swap) |
| Bidirectional DShot to the 70 A ESC; 3-phase to the motors | Same | [2](#2-air-vehicle-signals-and-data) |
| 6S pack to the ESC; dock contacts to the pack | Same, with the ideal diode and BMS between the contacts and the pack; every dock bay has contacts | [4](#4-power-distribution) |

What the drawing leaves out on purpose, and the technical diagrams add: the
ESC's return lines to the FC (VBAT that powers the FC, the CRNT current sense
and ESC telemetry on RX8), the panel-mount USB-C, the dock-side protection
(ideal diode, BMS, charger), and now the module latch and connector.

## 2. Air vehicle: signals and data

Every connection to the flight controller, with its pad, ArduPilot serial port
and protocol. Port choices come from the wiring plan for the Sequre H743 V2:
the board breaks out only four full-duplex UARTs (1, 4, 6, 7), so the compass
and lidar go on I2C and the module bay takes the last UART.

```mermaid
flowchart LR
  subgraph SENS["Navigation sensors"]
    direction TB
    GPS["Sequre M10-25Q GPS<br/>(no RTK: budget)"]
    COMP["QMC5883L compass<br/>(in GPS module)"]
    LID["TFmini-S class lidar, facing down<br/>12 m range, I2C 0x10"]
  end

  subgraph RCL["Pilot link"]
    RX["ELRS 2.4 GHz RX"]
  end

  FC["<b>Sequre H743 V2</b><br/>ArduPilot Copter<br/>STM32H743, ICM-42688-P IMU,<br/>barometer on I2C (0x76)"]

  subgraph COMMS["Ground link + RGB"]
    direction TB
    CAM["Downward RGB camera<br/>(VTX camera, nadir mount)"] -- "MIPI" --> VTX["Wyvern Link<br/>OpenIPC VTX"]
  end

  subgraph BAYS["Module bay"]
    direction TB
    LATCH["Latch actuator<br/>(servo or electropermanent magnet)"]
    POGO["Pogo connector<br/>5 V, GND, TX, RX, ID"]
  end

  subgraph MOD["Latched module (example: thermal)"]
    direction TB
    MCU["Interface MCU<br/>(Wio Lite AI or similar)<br/>MAVLink, no ML models"]
    SNS["Sensor<br/>(thermal core, or mock GPR /<br/>magnetometer)"]
    SD["SD card: raw frames"]
    SNS -- "SPI / I2C / UART<br/>(module-internal)" --> MCU
    MCU --> SD
  end

  subgraph PROP["Propulsion"]
    direction TB
    ESC["70 A 4-in-1 ESC"] == "3-phase motor power" ==> MOT["4x 3115 900 KV motors<br/>10-inch props"]
  end

  subgraph SVC["Service"]
    direction TB
    PANEL["Panel-mount USB-C<br/>on the frame"]
    VSW["VTX power switch<br/>(optional)"]
  end

  GPS -- "UART6 / SERIAL6<br/>GPS protocol (5)" --> FC
  COMP <-- "I2C1" --> FC
  LID <-- "I2C1" --> FC
  RX -- "UART1 / SERIAL1<br/>CRSF (23), link telemetry back" --> FC
  FC <-- "UART7 / SERIAL7<br/>MAVLink2, 115200" --> VTX
  FC <-- "UART4 / SERIAL4<br/>MAVLink2, 460800" --> POGO
  POGO <--> MCU
  FC -. "spare servo output<br/>(pad TBD)" .-> LATCH
  FC <-- "M1-M4: bidirectional DShot<br/>(commands out, RPM back)" --> ESC
  ESC -- "RX8 / SERIAL8: ESC telemetry (16)<br/>CRNT + VBAT: analog to ADC" --> FC
  FC <-- "USB-C / SERIAL0<br/>MAVLink, flashing, logs" --> PANEL
  FC -. "GPIO 81 / RELAY2" .-> VSW
```

### Interface table

| Block | FC pads | ArduPilot port | Protocol and key settings | Direction | Notes |
| --- | --- | --- | --- | --- | --- |
| ELRS 2.4 GHz receiver | T1, R1, 5V, G | SERIAL1 | CRSF: `SERIAL1_PROTOCOL 23`, `RSSI_TYPE 3` | RC in, link stats out | Independent manual override. 2.4 GHz so it never shares a band with anything else on board. |
| Sequre M10-25Q GPS | T6, R6, 5V, G | SERIAL6 | GPS: `SERIAL6_PROTOCOL 5` | in | Mast at least 10 cm above the stack. About 2 m horizontal error: not enough to land on the contacts or to come back to a suspect (see open items). |
| QMC5883L compass (in GPS module) | SDA, SCL | I2C1 | auto-probed | two-way | Shares the bus with baro and lidar. |
| TFmini-S class lidar (down, 12 m) | SDA, SCL, 5V, G | I2C1 | `RNGFND1_TYPE 25`, `RNGFND1_ADDR 16`, `RNGFND1_ORIENT 25` | two-way | Height above ground for low confirm passes (terrain following), for projecting a detection's pixel onto the ground, and for landing. Keep the lead short. |
| Wyvern Link OpenIPC VTX + RGB camera | 10V, G, T7, R7 (HD VTX plug) | SERIAL7 | MAVLink2: `SERIAL7_PROTOCOL 2`, `SERIAL7_BAUD 115` | two-way | Carries MAVLink and the RGB video over 5.8 GHz to the ground. Camera mounted nadir, not FPV-tilted. Bridge the 10V pad. Leave HD plug pin 6 (SBUS, wired to R4) empty. |
| Module bay (pogo connector to the latched module) | T4, R4, 5V, G, + one ADC or GPIO for ID (TBD) | SERIAL4 | MAVLink2: `SERIAL4_PROTOCOL 2`, `SERIAL4_BAUD 460` | two-way | No DMA, so 460800, not 921600. The module's interface MCU speaks MAVLink and announces itself with its own component ID and a module-info message, so the planner knows what is latched. Only scalar readings, detections and commands cross this UART; raw frames stay on the module's SD card. |
| Module latch | spare servo or GPIO pad (TBD) | `SERVOn_FUNCTION` (RC passthrough or gripper, 28) | PWM or GPIO | out | ArduPilot's gripper function (`GRIP_*`) gives a MAVLink command (`MAV_CMD_DO_GRIPPER`) for grab and release. Check the H743 V2 has a free output beyond M1-M4. |
| 70 A 4-in-1 ESC | ESC 8-pin: VBAT, G, CRNT, RX8, M1-M4 | SERIAL8 (RX only) + ADC + motor outputs | `MOT_PWM_TYPE 5` (DShot300), `SERVO_BLH_AUTO 1`, `SERIAL8_PROTOCOL 16`, bidirectional DShot | two-way | Per-motor RPM feeds the harmonic notch filter. Summed ESC current is a second battery monitor (`BATT2_MONITOR 9`). |
| USB-C | USB-C on FC to a panel-mount port | SERIAL0 | MAVLink, firmware flashing | two-way | So setup, logs and flashing never need the frame opened. |
| VTX power switch (optional) | CC pad | RELAY2, `RELAY2_PIN 81` | GPIO | out | Turns the VTX off on the dock (heat, energy, charge termination). |
| Spare | T2 only | SERIAL2 | `SERIAL2_PROTOCOL -1` | out only | TX-only pad. Not usable for MAVLink or sensors. |

The full starting parameter list and the reasoning behind each port are in the
wiring plan.

## 3. Data paths and bandwidth

There are two paths from the drone to the PC, and they differ by a factor of
about a hundred. Which data goes on which path is a design rule, not a
detail.

| Path | Raw capacity | What fits | What does not |
| --- | --- | --- | --- |
| Video: camera, MIPI, VTX encoder, 5.8 GHz wfb-ng, ground station, RTP to the PC | several Mbit/s (H.265) | The RGB stream for the detector | Anything that isn't the VTX's camera: the VTX takes one camera |
| MAVLink: module, UART4 (460800 baud), FC router, UART7 (115200 baud), VTX, ground | UART4: about 46 kB/s. UART7: about 11.5 kB/s, shared with all flight telemetry | Readings (a few floats per second), detections, module status, a 32x24 thermal thumbnail at about 1 Hz | Image frames of any useful size |

UART7 at 115200 baud is the real bottleneck: about 11.5 kB/s for everything,
of which normal telemetry already takes a few kB/s. Some numbers:

- One 160x120 radiometric thermal frame (Lepton class, 2 bytes per pixel) is
  38.4 kB: more than three seconds of the whole UART7 link for one frame,
  against 9 frames per second from the sensor. Not possible.
- One 32x24 thermal frame (MLX90640 class) is 1.5 kB: about 6 MAVLink
  `ENCAPSULATED_DATA` or `TUNNEL` packets. At 1 Hz it fits, barely, as a
  thumbnail.
- RGB video at 1080p is megabits per second. It has to use the video path.

So:

1. **RGB detection runs on the PC, from the video downlink.** The detector
   decodes the RTP stream from the ground station. Nothing on the drone runs
   a model, which matches the Wio Lite AI being a translation layer only.
2. **Confirm modules send results, not images.** The module's interface MCU
   turns raw sensor data into a few numbers per suspect (for thermal: the
   temperature contrast between the center patch and a surrounding ring,
   plus the frame's timestamp). That is arithmetic, not a model. It sends
   them with standard messages (`NAMED_VALUE_FLOAT`, `DEBUG_FLOAT_ARRAY`) so
   the FC's MAVLink router forwards them without a custom dialect, and logs
   the raw frames to its own SD card for post-flight review.
3. **Bench-test the routing.** That ArduPilot forwards a component's messages
   from SERIAL4 to SERIAL7 is expected from its routing rules but not tested
   on this build. If UART7 can run faster than 115200 with the Wyvern Link,
   raise it.

A detection also needs the drone's pose (position, attitude, height) at the
moment the frame was captured. The video and MAVLink paths have different
latencies (encoding alone is tens to a hundred-plus ms). At 5 m/s, 100 ms of
mismatch is 0.5 m on the ground. See open items.

## 4. Power distribution

```mermaid
flowchart TB
  subgraph DOCKP["Dock"]
    MAINS["Mains or field supply"] ==> CHG["6S charger<br/>(energizes a bay only when a drone is detected on it)"]
    CHG ==> PADS["Charge contacts<br/>on every bay"]
  end

  subgraph AIRP["Air vehicle"]
    LEGS["Landing-leg contacts<br/>14-16 AWG"] ==> DIODE["Ideal-diode controller<br/>(legs never live from the pack)"]
    DIODE ==> BMS["6S BMS / balancer"]
    BMS ==> PACK["6S pack<br/>22.2 V nominal, 25.2 V full"]
    PACK ==> |"XT60, VBAT"| ESC["70 A 4-in-1 ESC"]
    ESC ==> |"3-phase"| MOT["4x 3115 900 KV motors"]
    ESC ==> |"VBAT on 8-pin"| FC["Flight controller"]
    FC ==> B5["FC 5 V BEC, 2.5 A"]
    FC ==> B10["FC 10 V BEC, 2 A"]
    B5 ==> L5["FC logic, GPS + compass,<br/>ELRS RX, lidar<br/>about 0.6-1.1 A"]
    B5 ==> SS["Module bay: pogo 5 V to the<br/>latched module, about 0.1-0.5 A<br/>(measure each module)"]
    B5 ==> LAT["Latch servo<br/>(peak current: measure)"]
    B10 ==> VTX["Wyvern Link VTX<br/>about 0.4-0.8 A (measure)"]
    PACK -. "later: VBAT tap" .-> XB["Separate 5 V BEC, 3-5 A<br/>(when a module outgrows the FC rail)"]
    XB -.-> SS
  end

  PADS ==> LEGS
  ESC -. "CRNT analog current" .-> FC
  ESC -. "ESC telemetry current<br/>(BATT2 cross-check)" .-> FC
```

| Rail | Source | Capacity | Loads | Notes |
| --- | --- | --- | --- | --- |
| VBAT (6S) | Pack through XT60 | pack | ESC and motors, FC input | About 17 A hover at about 2.8 kg all-up (estimate, replace with a logged hover). Hover current changes with each module's weight (0.37-1.8 kg mock-ups), so the energy model needs a value per module. |
| 5 V | FC onboard BEC | 2.5 A | FC, GPS + compass, ELRS RX, lidar, latched module, latch servo | About 1.1-1.6 A plus the servo's peaks. Keep it under about 2 A: the regulator is small and has the least cooling on a sunny dock. Measure each module with a USB power meter running its real firmware. A thermal core with a shutter or a heated sensor may push the module past the FC rail. |
| 10 V | FC onboard BEC (bridge the pad) | 2 A | Wyvern Link | Never VBAT: the VTX's 24.6 V max is below a full 6S pack. |
| 5 V payload (later) | Separate BEC off VBAT | 3-5 A | Module bay | Add when a module or the latch can brown out the FC. Tie its ground to the FC ground. |
| Charge | Dock bay contacts | about 10 A at 1C on a 10 Ah pack | Pack, through ideal diode and BMS | Avionics draw 1-2 A on the dock, so a C/20 termination never trips: switch avionics off or terminate on voltage and time. |

Battery monitoring: voltage from the FC's onboard divider
(`BATT_VOLT_PIN 13`, `BATT_VOLT_MULT 11.0`), current from the ESC's CRNT pin
(`BATT_CURR_PIN 12`, `BATT_AMP_PERVLT 17.2`), both defaults to calibrate.
ESC telemetry is the cross-check. Voltage failsafes in the FC
(`BATT_LOW_VOLT` RTL, `BATT_CRT_VOLT` land) are the last line, independent of
the planner. After a charge the planner resets the FC's consumed-mAh counter
(`MAV_CMD_BATTERY_RESET`); on the real dock that number has to come from the
dock's own charge measurement.

## 5. Ground station and software

The planner is one FastAPI process that serves the web UI and talks to the
vehicle through one interface, `VehicleLink` (`backend/app/vehicle.py`). The
same MAVLink code that flies SITL today is meant to fly the real drone over
the wfb-ng link; only the connection string changes. Dotted blocks are
proposed and not in the code yet; the follow-up list is in
[D13](decisions.md#d13-pivot-to-an-autonomous-survey-platform-with-mine-survey-as-the-demo).
For the presentation version of this diagram and the mission flowchart, see
[Software block diagram and mission flow](software-diagrams.md).

```mermaid
flowchart LR
  OP["Operator"] --> UI

  subgraph BROWSER["Browser (frontend/)"]
    UI["Vite + TypeScript UI<br/>MapLibre map, three.js 3D view,<br/>dockview panels, Tasks panel,<br/>probability map layer (proposed)"]
  end

  subgraph BACKEND["Planner backend (backend/app, FastAPI)"]
    API["REST /api/* and<br/>WebSocket /ws/telemetry"]
    STATE["state.py<br/>selection, groups, route"]
    PLAN["planner.py<br/>grid, groups, coverage paths"]
    AREA["area partitioning<br/>(proposed): drawn area to<br/>one-battery sub-areas"]
    AGENT["agent.py<br/>Claude tool-use loop"]
    TASKS["tasks.py, scan.py<br/>suspects, simulated sweep"]
    FUSE["fusion (proposed)<br/>per-suspect log-odds,<br/>sensor likelihood tables"]
    MODM["module manager (proposed)<br/>which module is latched,<br/>which bay holds which"]
    LEGS["energy.py, charge_plan.py,<br/>task_queue.py, charger.py"]
    VITALS["vitals.py<br/>health and messages"]
    VL{{"VehicleLink<br/>vehicle.py"}}
    SIM["sim.py<br/>built-in sim"]
    SITLD["sitl_drone.py +<br/>mavlink_mission.py<br/>(pymavlink)"]
    FAKE["simulated module readings<br/>(proposed): hidden props +<br/>noise model per sensor"]
  end

  DETP["Object detector process<br/>(proposed): RTP video in,<br/>suspects out"]

  UI <-- "HTTP JSON +<br/>WebSocket telemetry" --> API
  API --> STATE --> PLAN
  STATE -.-> AREA -.-> PLAN
  API --> AGENT
  AGENT -- "tool calls" --> STATE
  AGENT -- "plan_scan / plan_confirm" --> TASKS
  API --> TASKS --> LEGS --> VL
  TASKS -.-> FUSE
  LEGS -.-> MODM
  API --> VL
  VL --> SIM
  VL --> SITLD
  FAKE -.-> SIM
  FAKE -.-> SITLD
  SIM --> VITALS
  SITLD --> VITALS
  VITALS --> API
  DETP -. "suspects + frame time" .-> TASKS

  SITLD <-- "MAVLink TCP 5760" --> SITL["ArduPilot SITL<br/>(Docker, sitl/)"]
  SITLD <-. "MAVLink UDP<br/>(not flown yet)" .-> GS["wfb-ng ground station<br/>to the real drone"]
  GS -. "RTP video" .-> DETP
  GCS["QGroundControl /<br/>Mission Planner (optional)"] <-. "MAVLink TCP 5762<br/>or UDP" .-> SITL

  AGENT <-- "HTTPS" --> ANTH["Anthropic API"]
  API <-. "export: GeoJSON,<br/>CoT for TAK (proposed)" .-> EXT["Unit's map / C2 system<br/>(TAK; EagleEye as a talking point)"]
  API <-. "HTTPS" .-> OVP["Overpass API<br/>(building outlines)"]
  UI <-. "HTTPS map tiles" .-> TILES["Esri imagery, OSM tiles,<br/>Google 3D tiles"]
```

Key rule from the [design decisions](decisions.md) (D15): a person approves
every flight, including each module swap. The agent plans sweeps and confirm
runs, and starts one only when the user's own message asks for a plan it
already offered (for example typing "go"), once per offer. Automatic updates
never start a flight, and `AGENT_CAN_FLY=0` turns this off.

### Fusion: from readings to a probability

Proposed approach, kept simple enough to explain on one slide:

- Each suspect keeps its probability as log-odds,
  `L = log(p / (1 - p))`, starting from a prior (the area's base rate,
  raised by the detector's score).
- Each reading `r` from sensor `k` adds `log(P(r | object) / P(r | no object))`,
  a likelihood ratio looked up from a table measured on our test props and
  on clutter (rocks, cans, bare patches).
- The map shows `p` per suspect, how many sensors have looked at it, and,
  separately, area that was swept with nothing found.

Three cautions that reviewers will raise, and that the docs should own:

- **A detector score is not a probability** until it is calibrated on
  held-out data. Report precision and recall on our own props, and say how
  many props that was.
- **Sensors are not independent.** RGB and thermal both respond to disturbed
  soil, so adding both as if independent overstates confidence. Measure the
  likelihoods jointly where we can, or cap the combined update.
- **Nothing found is not cleared.** Sweep coverage only says the detector
  saw nothing at that ground resolution. The map never marks an area safe.

## 6. Mission data flow

What moves where during one detect, swap, confirm and recharge cycle.

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator
  participant P as Planner (backend)
  participant DT as Detector (PC)
  participant FC as Flight controller
  participant M as Latched module
  participant D as Dock bays

  Op->>P: Draw an area (or ask the agent)
  P->>P: Partition into one-battery sub-areas, coverage path each
  Op->>P: Approve sweep
  P->>FC: MAVLink mission upload (low altitude for detection), arm, AUTO
  FC-->>P: Telemetry (position, attitude, AGL, battery)
  FC-->>DT: RGB video over the video link
  DT-->>P: Detections (pixel box, score, frame time)
  P->>P: Project to ground with the pose at frame time, create suspects
  FC->>D: Land on the empty bay, charge
  P->>P: Pick the confirm module per suspect, plan confirm legs
  Op->>P: Approve confirm run
  P->>FC: Hop to the module's bay, land, latch (gripper grab)
  M-->>P: Module heartbeat + module info (via FC)
  P->>P: Check the latched module is the expected one
  loop Each confirm leg
    P->>FC: Leg mission: at each suspect, descend, small search pattern, hold
    M-->>FC: Readings (NAMED_VALUE_FLOAT / DEBUG_FLOAT_ARRAY)
    FC-->>P: Readings forwarded
    P->>P: Fusion update, probability map
    FC->>D: Land on the module's bay, charge
  end
  P->>FC: Release module on its bay (gripper release)
  P-->>Op: Probability map, export
```

In simulation today, the sweep is `scan.py`'s geometric camera model (every
placed object under the footprint is found, with a position error), the
confirm revisits are the task queue's legs without readings, and the dock
charge is `charger.DockCharger`. Swaps and readings are not simulated yet.

## 7. Sensor module swap

Autonomous swapping is the largest mechanical and electrical job in the
project and the **highest risk**. It needs alignment, a latch strong enough
to fly, a connector that carries power and data reliably after hundreds of
cycles in dirt, and a way to know which module is attached. This is the
smallest design that does all of that.

```mermaid
flowchart LR
  subgraph DRONE["Drone belly"]
    REC["Receiver plate<br/>3 locating cones"]
    LAT["Latch<br/>servo hook or EPM"]
    PIN["Spring pogo pins x5<br/>5 V, GND, TX, RX, ID"]
  end
  subgraph MODULE["Module"]
    TOP["Top plate<br/>3 matching sockets + pads"]
    IF["Interface MCU<br/>MAVLink, module ID"]
    SEN["Sensor"]
  end
  subgraph BAY["Dock bay"]
    FUN["Funnel / V-guides<br/>center the drone's legs"]
    CRA["Cradle<br/>holds the module level"]
    CC["Charge contacts"]
  end
  REC --- TOP
  PIN --- TOP
  LAT -. "holds" .- TOP
  CRA --- MODULE
  FUN --- DRONE
```

How a swap works: each module lives in its own dock bay, and every bay has
charge contacts. To change modules, the drone lands on the bay of the
module it carries, releases the latch, takes off empty, hops to the next
module's bay, lands on it (the module's sockets meet the drone's cones), and
grabs it. It charges on whichever bay it ends on. So **a swap is two
precision landings and two latch actions**, and every landing is also a
charge stop.

**An open module standard.** The connector, the latch interface and the
module's MAVLink messages are meant to be published as an open spec, so
users can build their own tools for the platform. That makes the spec a
deliverable in its own right: the mechanical drawing (plate, cones, latch
point, keep-out zone around the camera), the pinout with its voltage and
current limits (5 V at what current, 3.3 V logic UART at 460800), the
weight and center-of-gravity envelope, and the messages a module must send
(heartbeat, module info, readings). A custom connector should keep the
same five functions so the spec doesn't change with the hardware.

**Keep the camera's view clear.** The RGB camera looks straight down and a
module hangs under the belly, so the module would block the camera that the
sweep, the landing tags and the suspect re-acquisition all depend on. Mount
the camera off to the side of the module bay, or make the keep-out zone
part of the module spec.

Choices behind it:

| Choice | Why | Alternative |
| --- | --- | --- |
| The drone does the swap by landing; the dock has no moving parts | One actuator (the latch) instead of a dock robot. The dock is passive guides and contacts. | Dock-side arm or turntable: more reliable alignment, much more to build. |
| Mechanical funnels plus fiducial (QR-style) precision landing | Funnels relax the landing accuracy needed from about 1 cm to about 5-10 cm. A tag on each bay, seen by the downward RGB camera, gets the drone into the funnel without RTK. | Precision landing alone: needs vision or RTK to about 1-2 cm. RTK is out of budget. |
| The interface MCU rides on each module | The connector is only 5 V, GND and UART (plus ID): five pins, the same for every module. The drone doesn't need to know each sensor's bus (a thermal core needs SPI and I2C). | One Wio on the drone with a wide connector carrying SPI, I2C and UART: fewer MCUs, more pins to wear and misalign. This means the Wio Lite AI becomes the thermal module's interface board, and cheaper MCUs (RP2040, ESP32 class) serve the mock modules. |
| Identify by MAVLink, confirm by ID pin | The module's heartbeat and module-info message say what it is. A resistor or 1-wire ID on the fifth pin lets the FC see that something is latched even if the MCU hasn't booted. | ID pin only, or a camera reading a tag on the module. |
| Latch via ArduPilot's gripper function | Grab and release are standard MAVLink commands the planner can send, and logged by the FC. | A latch driven by the module MCU: works only when a module is already attached. |
| Planner refuses to take off with the wrong module or a latch fault | A missing or wrong module turns a confirm flight into a wasted battery, or drops a 1.8 kg module from the air. | |

What to build first, in this order: a bench rig (drone set on the bay by
hand, latch, read the ID, release) before any flying swap; then the swap with
a person standing by to correct alignment; then fully automatic. If the
automatic swap isn't reliable by the demo, the fallback is
**planner-prompted manual swap**: the planner tells the operator which
module to fit and checks the ID before takeoff. The mission logic is the
same, which keeps the demo honest about what is automatic.

Weight and balance: modules range from 0.37 to 1.8 kg in mock-up. Each must
hang on the drone's center of gravity, and the energy model and ArduPilot's
hover throttle (`MOT_HOVER_LEARN`) have to cope with a different all-up
weight after every swap.

## 8. Sensors and what they can really detect

| Sensor | Role | How it actually works | What it needs from the flight | Demo form |
| --- | --- | --- | --- | --- |
| RGB camera (always on) | Sweep, flag surface-laid suspects | Object detector on video frames. Needs enough pixels on target: with an 80 degree, 1920 px wide view, ground resolution is about 1.3 cm/px at 15 m (a 10 cm mine is about 8 px across, too few) and about 0.7 cm/px at 8 m (about 14 px). | Fly the sweep at about 6-8 m, slower than the 5 m/s used today to limit motion blur and compression smear. The planner's 15 m assumption has to change. | Real: VTX camera and a detector trained on a public mine dataset plus our props. |
| Thermal camera | Confirm | Not "metal soaks up heat". Buried or surface objects and the soil disturbed around them heat and cool at a different rate from undisturbed soil, so they show a temperature contrast in the hours around sunrise and sunset, when the ground is warming or cooling fastest. Midday, overcast, wet ground and dense vegetation wash it out. Many mines are plastic, which this still sees, through the disturbance. | Low hover over the suspect, at dawn or dusk. | Real module (a small radiometric core). |
| Magnetometer | Confirm (metal content) | Measures local distortions of the Earth's field from ferrous metal. The drone's motors, ESCs and wiring are far stronger magnetic sources, so a real one hangs on a tether well below the airframe or is towed. Low-metal mines give weak signals; scrap metal gives false hits. | Slow, low passes over a small search pattern around the suspect. | Mock module with simulated readings. The mock should show the hanging boom so reviewers see we know. |
| Ground-penetrating radar | Confirm (buried objects) | Radar reflections from changes in the soil's dielectric properties. Many false positives from roots, stones and moisture. Needs to fly very low and slow. | Terrain-following at under about 1 m, using the lidar. | Mock module with simulated readings. |
| Single-point lidar (fitted) | Height | Gives height above ground, which projects a detection's pixel onto the ground and keeps confirm passes at a fixed height. It does **not** fix horizontal position error from the GPS. | | Real. |
| 3D lidar (nice to have, not funded) | Terrain model | Better ground shape for projecting detections on slopes and for low-level flight. Does not detect mines and does not fix GPS error either. | | Not in the demo. |

Test props: a hand warmer under a plate is a good test that the thermal
module, the MAVLink path and the fusion update work end to end. It is not a
test of detection: it is an active heat source, which a real mine is not.
For a fair thermal test, bury an inert object with different thermal mass
(a sealed plastic container of sand or wax, a steel plate) in disturbed
soil, and image it at dawn or dusk against an undisturbed patch and a
disturbed patch with nothing in it (the second one is the false positive the
sensor has to beat).

## Open items

These are the decisions that still change the diagrams above. Each is a
reason to treat the matching block as provisional.

| Item | Why it matters | Blocks affected |
| --- | --- | --- |
| **Autonomous module swap (highest risk)** | Latch, alignment, connector wear, ID, and two precision landings per swap. See [section 7](#7-sensor-module-swap) for the minimal design and the manual fallback. | Module bay, dock bays, latch output, planner module manager |
| **Precision landing: fiducial tags (chosen, unproven)** | Needed for charging and every swap; an M10 GPS lands within a couple of metres. Chosen: a QR-style fiducial (ArUco or AprilTag) on each bay, seen by the downward RGB camera, plus self-centering bays. The tag is detected on the ground PC from the video, so the correction reaches ArduPilot as `LANDING_TARGET` over MAVLink with the video link's delay (set `PLND_LAG` from a measurement). Use a large tag with a small one nested inside so it stays in view down to touchdown, and test in low sun and glare. If the link delay is too large, an onboard tag tracker (an OpenMV-class camera on I2C or serial) is the fallback. | RGB camera, VTX link, dock, planner |
| **Suspect geolocation and revisit (no RTK)** | With about 2 m GPS error, a confirm flight comes back to the wrong spot, and a GPR or magnetometer footprint is well under 1 m. RTK is out of budget, so: re-acquire each surface-laid suspect with the RGB detector and center over it (the same pipeline as the landing tags), then fly a small search pattern if it isn't seen. Report each suspect's position with its uncertainty (about 2 m), and say so in the presentation. | GPS, detector, planner confirm legs |
| **Video to pose sync** | The detector sees a frame, but the pose that frame was taken at arrives over a different path with a different delay. Calibrate the delay by flying over a known marker, and fly slower on sweeps. | Detector, planner projection |
| **Detection resolution and model** | Sweep altitude has to drop to about 6-8 m for small mines, which roughly halves the swath and doubles sweep time. The model needs a test set of our own props for precision and recall. | Camera mount, planner coverage settings, detector |
| **Thermal timing** | Thermal contrast is a dawn and dusk effect, so thermal confirm legs have a time window, and the planner should schedule them. | Planner scheduling, thermal module |
| **MAVLink over the Wyvern Link (unproven)** | EMAX documents only MSP DisplayPort. OpenIPC's wfb-ng can tunnel MAVLink, but this build is not bench-tested. Module readings ride the same UART7 at 115200, so its spare capacity decides how many readings per second reach the planner. Fallback: a 915 MHz radio, which has no free FC port. | VTX, ground station, UART7 |
| **One link for video and commands** | 5.8 GHz needs line of sight. Losing video loses the planner and the detector together. `FS_GCS_ENABLE` must be set to continue the mission or RTL, and ELRS stays the independent override. | VTX, ground station |
| **Pack chemistry, capacity and per-module energy** | 6S LiPo vs 6S Li-ion with BMS, 5-10 Ah. The planner's `energy.py` still assumes a 4S 5000 mAh X500 with one weight; each module needs its own hover current. | Pack, BMS, dock charger, energy model |
| **Free servo output for the latch** | The latch needs an FC output beyond M1-M4. Confirm on the H743 V2 which pad is free, or drive it from the bay's ID/GPIO line. | FC outputs, module bay |
| **Integration with the unit's systems (TBD)** | Which map or command system the probability map goes to. TAK (via Cursor on Target) is open and easy to target. Anduril's EagleEye (through their Lattice platform) is a talking point, not a goal; a TAK export is the realistic target. | Planner export |
| **Operating environment** | A military user will ask about GPS jamming and radio emissions. The design assumes a permissive area (a training range, or behind the line). Say so in the presentation. | GPS, links |
| **R2 pad on the V2 board** | If present, UART2 becomes a fifth full UART and frees a port for a backup radio. | FC ports |

## Related pages

- [System overview](system-overview.md): the simplified version of this page.
- [ArduPilot SITL and MAVLink missions](concepts/sitl.md)
- [Task queue, legs and charge stops](concepts/task-queue.md)
- [Flight dashboard](concepts/dashboard.md)
- [Design decisions](decisions.md)
