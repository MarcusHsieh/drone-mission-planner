# System block diagram (technical)

This page is the engineering view of the whole system: every block, the port
it uses, what each wire or link carries, and where power comes from. It is
written for whoever wires, configures or debugs the drone, the dock or the
planner. For a one-page version without port names, see the
[system overview](system-overview.md).

Status as of 2026-12-01: the planner software flies on the built-in sim and on
ArduPilot SITL. The airframe below is the chosen build and is not flown yet.
Anything marked **TBD** or **unproven** is still open (see
[Open items](#open-items)).

Legend used in every diagram:

- Solid arrow: data or signal. Arrow heads show direction; `<-->` is two-way.
- Thick arrow (`==>`): power.
- Dotted arrow: optional, planned, or not yet proven on hardware.

## 1. Whole system

Three segments: the **air vehicle**, the **dock** it lands on to charge, and
the **ground station** where the planner runs. The operator plans and starts
every flight from the planner; a safety pilot can take over at any time with
the handheld ELRS transmitter, which does not depend on the ground station.

```mermaid
flowchart LR
  subgraph GROUND["Ground station"]
    direction TB
    PC["PC<br/>planner backend + web UI<br/>(optional QGC / Mission Planner)"]
    GS["wfb-ng ground station<br/>Wi-Fi adapter that can transmit"]
    TX["Handheld ELRS 2.4 GHz transmitter<br/>(safety pilot)"]
    GS <-- "USB / Ethernet:<br/>video + MAVLink (UDP)" --> PC
  end

  subgraph AIR["Air vehicle: Sequre BKLI10 10-inch quad"]
    direction TB
    FC["Flight controller<br/>Sequre H743 V2, ArduPilot Copter"]
    VTX["Wyvern Link OpenIPC VTX<br/>+ camera"]
    RX["ELRS 2.4 GHz receiver"]
    SS["Modular sensor stack<br/>Wio Lite AI + payload mock-ups"]
    PWR["6S pack + 70 A 4-in-1 ESC<br/>+ 4x 3115 900 KV motors"]
  end

  subgraph DOCK["Dock (hole 1 back tee)"]
    direction TB
    CHG["Charger"]
    PADS["Charging contacts"]
    CHG ==> PADS
  end

  GS <-- "5.8 GHz wfb-ng:<br/>MAVLink both ways" --> VTX
  VTX -- "5.8 GHz wfb-ng:<br/>video down" --> GS
  TX -- "2.4 GHz CRSF:<br/>RC + link stats" --> RX
  RX -. "telemetry back (link quality)" .-> TX
  VTX <-- "UART7 MAVLink" --> FC
  RX -- "UART1 CRSF" --> FC
  SS <-- "UART4 MAVLink" --> FC
  FC -- "DShot" --> PWR
  PADS ==> |"landed: charge current"| PWR
```

## Signals and controls SBD (hand-drawn)

The team's signals and controls block diagram, as drawn for the design
review. Black blocks are parts still to get; blue blocks are parts we have.

![Signals and controls SBD: flight controller with GPS, lidar, ELRS, Wyvern Link VTX, sensor stack, ESC, motors, pack and dock contacts](img/sbd-signals-and-controls.png)

How it maps to the diagrams below:

| On the drawing | Here | Section |
| --- | --- | --- |
| GPS + compass on UART6 + I2C | Sequre M10-25Q on UART6, QMC5883L on I2C1 | [2](#2-air-vehicle-signals-and-data) |
| Downward lidar on I2C | TFmini-S class lidar on I2C1 | [2](#2-air-vehicle-signals-and-data) |
| ELRS receiver on UART1, CRSF; 2.4 GHz to the RC transmitter | Same | [1](#1-whole-system), [2](#2-air-vehicle-signals-and-data) |
| VTX on UART7 + 10 V; 5.8 GHz video one way, MAVLink both ways to the VRX; VRX to PC | UART7 MAVLink, 10 V BEC power, wfb-ng ground station to the planner PC | [1](#1-whole-system), [2](#2-air-vehicle-signals-and-data), [3](#3-power-distribution), [4](#4-ground-station-and-software) |
| Modular sensor stack on UART4 + 5 V | Wio Lite AI on UART4, powered from the FC 5 V rail | [2](#2-air-vehicle-signals-and-data), [3](#3-power-distribution) |
| Bidirectional DShot to the 70 A ESC; 3-phase to the motors | Same | [2](#2-air-vehicle-signals-and-data) |
| 6S pack to the ESC; dock contacts to the pack | Same, with the ideal diode and BMS between the contacts and the pack | [3](#3-power-distribution) |

What the drawing leaves out on purpose, and the technical diagrams add: the
ESC's return lines to the FC (VBAT that powers the FC, the CRNT current sense
and ESC telemetry on RX8), the panel-mount USB-C, and the dock-side
protection (ideal diode, BMS, charger).

## 2. Air vehicle: signals and data

Every connection to the flight controller, with its pad, ArduPilot serial port
and protocol. Port choices come from the wiring plan for the Sequre H743 V2:
the board breaks out only four full-duplex UARTs (1, 4, 6, 7), so the compass
and lidar go on I2C and the sensor stack takes the last UART.

```mermaid
flowchart LR
  subgraph SENS["Navigation sensors"]
    direction TB
    GPS["Sequre M10-25Q GPS"]
    COMP["QMC5883L compass<br/>(in GPS module)"]
    LID["TFmini-S class lidar, facing down<br/>12 m range, I2C 0x10"]
  end

  subgraph RCL["Pilot link"]
    RX["ELRS 2.4 GHz RX"]
  end

  FC["<b>Sequre H743 V2</b><br/>ArduPilot Copter<br/>STM32H743, ICM-42688-P IMU,<br/>barometer on I2C (0x76)"]

  subgraph COMMS["Ground link"]
    direction TB
    CAM["VTX camera"] -- "MIPI" --> VTX["Wyvern Link<br/>OpenIPC VTX"]
  end

  subgraph STACK["Modular sensor stack (5 V from the FC for now)"]
    direction TB
    WIO["Wio Lite AI<br/>(STM32H7, MAVLink firmware)"]
    PAY["3D-printed payload mock-ups<br/>0.37-1.8 kg"]
    WIO ~~~ PAY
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
  FC <-- "UART4 / SERIAL4<br/>MAVLink2, 460800" --> WIO
  FC <-- "M1-M4: bidirectional DShot<br/>(commands out, RPM back)" --> ESC
  ESC -- "RX8 / SERIAL8: ESC telemetry (16)<br/>CRNT + VBAT: analog to ADC" --> FC
  FC <-- "USB-C / SERIAL0<br/>MAVLink, flashing, logs" --> PANEL
  FC -. "GPIO 81 / RELAY2" .-> VSW
```

### Interface table

| Block | FC pads | ArduPilot port | Protocol and key settings | Direction | Notes |
| --- | --- | --- | --- | --- | --- |
| ELRS 2.4 GHz receiver | T1, R1, 5V, G | SERIAL1 | CRSF: `SERIAL1_PROTOCOL 23`, `RSSI_TYPE 3` | RC in, link stats out | Independent manual override. 2.4 GHz so it never shares a band with anything else on board. |
| Sequre M10-25Q GPS | T6, R6, 5V, G | SERIAL6 | GPS: `SERIAL6_PROTOCOL 5` | in | Mast at least 10 cm above the stack. Not accurate enough to land on the contacts (see open items). |
| QMC5883L compass (in GPS module) | SDA, SCL | I2C1 | auto-probed | two-way | Shares the bus with baro and lidar. |
| TFmini-S class lidar (down, 12 m) | SDA, SCL, 5V, G | I2C1 | `RNGFND1_TYPE 25`, `RNGFND1_ADDR 16`, `RNGFND1_ORIENT 25` | two-way | Height above turf for descent to a divot and for landing. Keep the lead short. |
| Wyvern Link OpenIPC VTX | 10V, G, T7, R7 (HD VTX plug) | SERIAL7 | MAVLink2: `SERIAL7_PROTOCOL 2`, `SERIAL7_BAUD 115` | two-way | Carries MAVLink and video over 5.8 GHz to the ground. Bridge the 10V pad. Leave HD plug pin 6 (SBUS, wired to R4) empty. |
| Modular sensor stack (Wio Lite AI) | T4, R4 | SERIAL4 | MAVLink2: `SERIAL4_PROTOCOL 2`, `SERIAL4_BAUD 460` | two-way | No DMA, so 460800, not 921600. Powered from the FC 5 V pad for now (see power). Carries 3D-printed payload mock-ups (0.37-1.8 kg) until real payloads exist. Firmware must speak MAVLink (C header library). Raw sensor data stays on the stack; only results and commands cross the UART. |
| 70 A 4-in-1 ESC | ESC 8-pin: VBAT, G, CRNT, RX8, M1-M4 | SERIAL8 (RX only) + ADC + motor outputs | `MOT_PWM_TYPE 5` (DShot300), `SERVO_BLH_AUTO 1`, `SERIAL8_PROTOCOL 16`, bidirectional DShot | two-way | Per-motor RPM feeds the harmonic notch filter. Summed ESC current is a second battery monitor (`BATT2_MONITOR 9`). |
| USB-C | USB-C on FC to a panel-mount port | SERIAL0 | MAVLink, firmware flashing | two-way | So setup, logs and flashing never need the frame opened. |
| VTX power switch (optional) | CC pad | RELAY2, `RELAY2_PIN 81` | GPIO | out | Turns the VTX off on the dock (heat, energy, charge termination). |
| Spare | T2 only | SERIAL2 | `SERIAL2_PROTOCOL -1` | out only | TX-only pad. Not usable for MAVLink or sensors. |

The full starting parameter list and the reasoning behind each port are in the
wiring plan.

## 3. Power distribution

```mermaid
flowchart TB
  subgraph DOCKP["Dock"]
    MAINS["Mains or field supply"] ==> CHG["6S charger<br/>(energizes only when a drone is detected)"]
    CHG ==> PADS["Dock contacts"]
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
    B5 ==> SS["Sensor stack: Wio Lite AI<br/>about 0.1-0.5 A (measure)"]
    B10 ==> VTX["Wyvern Link VTX<br/>about 0.4-0.8 A (measure)"]
    PACK -. "later: VBAT tap" .-> XB["Separate 5 V BEC, 3-5 A<br/>(when the payload outgrows the FC rail)"]
    XB -.-> SS
  end

  PADS ==> LEGS
  ESC -. "CRNT analog current" .-> FC
  ESC -. "ESC telemetry current<br/>(BATT2 cross-check)" .-> FC
```

| Rail | Source | Capacity | Loads | Notes |
| --- | --- | --- | --- | --- |
| VBAT (6S) | Pack through XT60 | pack | ESC and motors, FC input | About 17 A hover at about 2.8 kg all-up (estimate, replace with a logged hover). |
| 5 V | FC onboard BEC | 2.5 A | FC, GPS + compass, ELRS RX, lidar, Wio Lite AI | About 1.1-1.6 A total. Keep it under about 2 A: the regulator is small and has the least cooling on a sunny dock. Measure the Wio with a USB power meter running its real firmware. |
| 10 V | FC onboard BEC (bridge the pad) | 2 A | Wyvern Link | Never VBAT: the VTX's 24.6 V max is below a full 6S pack. |
| 5 V payload (later) | Separate BEC off VBAT | 3-5 A | Sensor stack | Add when the payload gets a motor, servo, pump or heater, or the 5 V total passes about 2 A, so payload spikes can't brown out the FC. Tie its ground to the FC ground. |
| Charge | Dock contacts | about 10 A at 1C on a 10 Ah pack | Pack, through ideal diode and BMS | Avionics draw 1-2 A on the dock, so a C/20 termination never trips: switch avionics off or terminate on voltage and time. |

Battery monitoring: voltage from the FC's onboard divider
(`BATT_VOLT_PIN 13`, `BATT_VOLT_MULT 11.0`), current from the ESC's CRNT pin
(`BATT_CURR_PIN 12`, `BATT_AMP_PERVLT 17.2`), both defaults to calibrate.
ESC telemetry is the cross-check. Voltage failsafes in the FC
(`BATT_LOW_VOLT` RTL, `BATT_CRT_VOLT` land) are the last line, independent of
the planner. After a charge the planner resets the FC's consumed-mAh counter
(`MAV_CMD_BATTERY_RESET`); on the real dock that number has to come from the
dock's own charge measurement.

## 4. Ground station and software

The planner is one FastAPI process that serves the web UI and talks to the
vehicle through one interface, `VehicleLink` (`backend/app/vehicle.py`). The
same MAVLink code that flies SITL today is meant to fly the real drone over
the wfb-ng link; only the connection string changes.

```mermaid
flowchart LR
  OP["Operator"] --> UI

  subgraph BROWSER["Browser (frontend/)"]
    UI["Vite + TypeScript UI<br/>MapLibre map, three.js 3D view,<br/>dockview panels, Tasks panel"]
  end

  subgraph BACKEND["Planner backend (backend/app, FastAPI)"]
    API["REST /api/* and<br/>WebSocket /ws/telemetry"]
    STATE["state.py<br/>selection, groups, route"]
    PLAN["planner.py<br/>grid, groups, coverage paths"]
    COURSE["course.py<br/>OSM snapshot of holes 1-9"]
    AGENT["agent.py<br/>Claude tool-use loop"]
    TASKS["tasks.py, scan.py<br/>divots and scan results"]
    LEGS["energy.py, charge_plan.py,<br/>task_queue.py, charger.py"]
    VITALS["vitals.py<br/>health and messages"]
    VL{{"VehicleLink<br/>vehicle.py"}}
    SIM["sim.py<br/>built-in sim"]
    SITLD["sitl_drone.py +<br/>mavlink_mission.py<br/>(pymavlink)"]
  end

  UI <-- "HTTP JSON +<br/>WebSocket telemetry" --> API
  API --> STATE --> PLAN
  PLAN --> COURSE
  API --> AGENT
  AGENT -- "tool calls" --> STATE
  AGENT -- "plan_scan / plan_repair" --> TASKS
  API --> TASKS --> LEGS --> VL
  API --> VL
  VL --> SIM
  VL --> SITLD
  SIM --> VITALS
  SITLD --> VITALS
  VITALS --> API

  SITLD <-- "MAVLink TCP 5760" --> SITL["ArduPilot SITL<br/>(Docker, sitl/)"]
  SITLD <-. "MAVLink UDP<br/>(not flown yet)" .-> GS["wfb-ng ground station<br/>to the real drone"]
  GCS["QGroundControl /<br/>Mission Planner (optional)"] <-. "MAVLink TCP 5762<br/>or UDP" .-> SITL

  AGENT <-- "HTTPS" --> ANTH["Anthropic API"]
  API <-. "HTTPS, cached" .-> W3W["what3words API"]
  API <-. "HTTPS" .-> OVP["Overpass API<br/>(building outlines)"]
  UI <-. "HTTPS map tiles" .-> TILES["Esri imagery, OSM tiles,<br/>Google 3D tiles"]
```

Key rule from the [design decisions](decisions.md): the agent plans scans and
repairs but never starts a flight. A person presses **Fly survey** or
**Run queue** every time.

## 5. Mission data flow

What moves where during one scan-then-repair cycle.

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator
  participant P as Planner (backend)
  participant FC as Flight controller
  participant SS as Sensor stack
  participant D as Dock

  Op->>P: Select area or ask the agent ("plan a divot scan of hole 1")
  P->>P: Coverage path, energy check
  Op->>P: Fly survey
  P->>FC: MAVLink mission upload, arm, AUTO
  FC-->>P: Telemetry (position, battery, mode, STATUSTEXT)
  SS-->>FC: Divot detections (MAVLink)
  FC-->>P: Detections forwarded
  FC->>D: Land on dock
  D->>FC: Charge (passive while landed and disarmed)
  P->>FC: Battery counter reset after charge
  Op->>P: Run queue (repair)
  P->>P: Split divots into one-battery legs
  loop Each leg
    P->>FC: Leg mission upload and start
    FC->>SS: At each divot, descend, hold and trigger the repair payload (TBD)
    FC->>D: Land, charge
  end
```

In simulation today, steps 6-7 are done by `scan.py`'s geometric camera model
instead of a real sensor stack, and the dock charge is simulated by
`charger.DockCharger`.

## Open items

These are the decisions that still change the diagrams above. Each is a
reason to treat the matching block as provisional.

| Item | Why it matters | Blocks affected |
| --- | --- | --- |
| **Precision landing method (TBD)** | An M10 GPS lands within a couple of metres, which misses passive contacts. Options: RTK (base on the dock, corrections over MAVLink), vision (ArUco on the sensor stack), IR-LOCK on I2C, plus a self-centering dock. RTK changes which GPS goes on UART6. | GPS, I2C bus, sensor stack, dock |
| **MAVLink over the Wyvern Link (unproven)** | EMAX documents only MSP DisplayPort. OpenIPC's wfb-ng can tunnel MAVLink, but this build is not bench-tested. If it fails, the planner has no link to the drone. Fallback: a 915 MHz radio, which has no free FC port, so it would have to hang off the sensor stack. | VTX, ground station, UART7 |
| **One link for video and commands** | 5.8 GHz needs line of sight and trees cut it. Losing video loses the planner too. `FS_GCS_ENABLE` must be set to continue the mission or RTL, and ELRS stays the independent override. | VTX, ground station |
| **Pack chemistry and capacity** | 6S LiPo vs 6S Li-ion with BMS, 5-10 Ah. Sets weight, flight time and the balancing approach on the dock. The planner's `energy.py` still assumes a 4S 5000 mAh X500 and needs recalibrating from a logged hover. | Pack, BMS, dock charger, energy model |
| **Real payloads** | The sensor stack carries 3D-printed mock-ups (0.37-1.8 kg) for now. A real detection camera or repair tool may need the separate 5 V BEC, and must fit the 1.8 kg limit. | Sensor stack, power |
| **R2 pad on the V2 board** | If present, UART2 becomes a fifth full UART and frees a port for a backup radio. | FC ports |

## Related pages

- [System overview](system-overview.md): the simplified version of this page.
- [ArduPilot SITL and MAVLink missions](concepts/sitl.md)
- [Task queue, legs and charge stops](concepts/task-queue.md)
- [Flight dashboard](concepts/dashboard.md)
- [Design decisions](decisions.md)
