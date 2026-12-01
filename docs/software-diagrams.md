# Software block diagram and mission flow

Two presentation diagrams for the planner software: what the software is made
of and how it reaches the real drone, and how a survey mission runs from
picking an area to handing off the probability map. They follow the app as
it is in the multi-sensor plan work (PR #23): the staged survey plan, the
simulated time of day with the thermal re-sweep, stage skips, and the agent
flying an offered plan when the user types "go".

For ports, bandwidth and power, see the
[technical system block diagram](system-block-diagram.md). For the plain
version, see the [system overview](system-overview.md).

## Files

| File | What it is |
| --- | --- |
| [img/software-block-diagram.png](img/software-block-diagram.png) and [.svg](img/software-block-diagram.svg) | Block diagram, 16:9 for a slide (PNG at 3840x2160) |
| [img/mission-flowchart.png](img/mission-flowchart.png) and [.svg](img/mission-flowchart.svg) | Mission flowchart, 16:9 for a slide |
| [diagrams/block.py](diagrams/block.py), [diagrams/flow.py](diagrams/flow.py) | The scripts that draw the slide images (hand-placed layout) |
| [diagrams/software-block-diagram.mmd](diagrams/software-block-diagram.mmd), [diagrams/mission-flowchart.mmd](diagrams/mission-flowchart.mmd) | Mermaid sources, the same content as the diagrams below |

The slide images are laid out by hand because Mermaid's automatic layout
crosses too many lines at this size. The Mermaid versions below carry the
same blocks and links and render on GitHub; keep both in step when either
changes. To redraw the slide images:

```sh
cd docs/diagrams
python3 block.py ../img/software-block-diagram.svg
python3 flow.py ../img/mission-flowchart.svg
# then screenshot each SVG at 1920x1080 with deviceScaleFactor 2 for the PNG
```

## Software block diagram

![Software block diagram: web app, planner backend with the Claude agent, simulation stand-ins, and the real drone path](img/software-block-diagram.png)

How to read it:

- **Blue** is the planner software, working today against ArduPilot SITL.
  **Purple** is the Claude agent and the Anthropic API it calls.
- **Amber, dashed** are simulation stand-ins: ArduPilot SITL in place of the
  drone, and simulated detections, sensor readings, time of day and dock
  (charger and the 90 s tool swap) in place of the real detector, sensors,
  sun and dock hardware.
- **Green** is the real drone path, being built and not yet flown by the app.
  The same MAVLink driver that flies SITL over TCP 5760 is meant to fly the
  drone over UDP through the wfb-ng ground station: ground PC, wfb-ng VRX,
  5.8 GHz to the Wyvern Link VTX, UART7 to the H743 V2 flight controller on
  ArduPilot, and UART4 to the Wio Lite AI interface MCU on the latched
  sensor module. The RGB detector runs on the ground PC on the video
  downlink and will feed suspects to the task queue in place of the
  simulated detections. The ELRS link is the safety pilot's override and
  never depends on the app.
- `VehicleLink` is the seam: the planner above it does not know whether it
  flies the built-in sim, SITL or the drone.

```mermaid
flowchart TB
  OP(["Operator"])

  subgraph FE["Web app · browser (Vite + TypeScript)"]
    direction LR
    MAP["Map + 3D view<br/>pick area, suspects by probability"]
    PLANP["Plan panel<br/>stages, tool rack, sim clock,<br/>Fly / Skip"]
    CHAT["Agent chat<br/>type 'go' to fly an offered plan"]
    DASH["Flight dashboard<br/>telemetry, HUD, vitals"]
  end

  subgraph BE["Planner backend · ground PC (Python, FastAPI)"]
    API["REST /api/* + WebSocket /ws/telemetry"]
    AGENT["Claude agent · tool-use loop<br/>select_area · plan_scan · preview_path ·<br/>plan_confirm · start_flight · skip_stage · get_tasks"]
      PLAN["Coverage planner<br/>grid selection, sweep path"]
      STAGES["Survey stages<br/>sweep · re-sweep · mag · GPR · map"]
      QUEUE["Task queue<br/>suspects, probability"]
      FUSE["Sensor rack + fusion<br/>tool swap, Bayes update"]
      ENERGY["Energy + charge planner<br/>one-battery legs, charge stops"]
    VL{{"VehicleLink<br/>one interface: sim or drone"}}
    MAVD["MAVLink driver (pymavlink)<br/>upload, arm, AUTO, telemetry"]
  end

  ANTH["Anthropic API (Claude)"]

  subgraph SIMS["Simulation stand-ins · working today"]
    direction LR
    SIM["Built-in sim"]
    SITL["ArduPilot SITL<br/>(Docker)"]
    STAND["Simulated detections, readings,<br/>clock and dock (swap timer)"]
  end

  subgraph REAL["Real drone path · hardware being built"]
    direction LR
    subgraph GPC["Ground PC"]
      direction TB
      VRX["wfb-ng VRX<br/>USB Wi-Fi adapter"]
      DET["RGB object detector<br/>on the video downlink"]
      ETX["ELRS transmitter<br/>safety pilot"]
    end
    subgraph DRONE["Drone"]
      direction TB
      VTX["Wyvern Link VTX<br/>+ downward RGB camera"]
      FC["H743 V2 FC<br/>ArduPilot Copter"]
      WIO["Wio Lite AI<br/>module interface MCU"]
      SNS["Swappable sensor<br/>thermal · mag · GPR"]
      ERX["ELRS receiver"]
    end
  end

  OP --> FE
  FE <-- "HTTP JSON + live telemetry" --> API
  API --> AGENT
  AGENT <-- "HTTPS" --> ANTH
  API -- "button presses" --> STAGES
  AGENT -- "tool calls" --> PLAN & STAGES
  STAGES --> QUEUE --> FUSE
  QUEUE --> ENERGY
  PLAN -- "sweep" --> VL
  ENERGY -- "confirm legs" --> VL
  VL --> MAVD
  VL --> SIM
  MAVD <-- "MAVLink TCP 5760" --> SITL
  STAND -. "stand-in data" .-> QUEUE
  MAVD <-. "MAVLink UDP (planned)" .-> VRX
  VRX <-. "5.8 GHz wfb-ng:<br/>MAVLink + video" .-> VTX
  VRX -. "RTP video" .-> DET
  DET -. "suspects" .-> QUEUE
  VTX <-. "UART7 MAVLink2" .-> FC
  FC <-. "UART4 MAVLink2" .-> WIO
  WIO <-. "SPI / I2C" .-> SNS
  ETX -. "2.4 GHz CRSF" .-> ERX
  ERX -. "UART1" .-> FC

  classDef built fill:#EAF1FD,stroke:#2F6FDB,color:#111827
  classDef agent fill:#F3ECFF,stroke:#7C3AED,color:#111827
  classDef sim fill:#FFF5E3,stroke:#D98A00,stroke-dasharray:5 3,color:#111827
  classDef hw fill:#EAF6EE,stroke:#2E8B57,color:#111827
  class MAP,PLANP,CHAT,DASH,API,PLAN,STAGES,QUEUE,FUSE,ENERGY,VL,MAVD built
  class AGENT,ANTH agent
  class SIM,SITL,STAND sim
  class VRX,DET,ETX,VTX,FC,WIO,SNS,ERX hw
```

## Mission flowchart

![Mission flowchart: pick area, agent plans, approve, sweep, auto-summary, confirm stages with tool swap and charge stops, thermal re-sweep event, probability map hand-off](img/mission-flowchart.png)

How a mission runs:

1. **Pick the area** on the map, or ask the agent.
2. **The agent plans the sweep** (`plan_scan`, `preview_path`): coverage path,
   flight time and a battery check.
3. **You approve**: press Fly, or type "go" to the agent (`start_flight`). The
   agent can only fly a plan it offered, on the user's own message, and
   `AGENT_CAN_FLY=0` turns that off.
4. **Sweep with RGB + thermal** in one flight. Thermal is mounted on the dock
   first if another sensor is on. Every object under the camera becomes a
   suspect at p = 0.5.
5. **Auto-summary**: after every flight the app asks the agent to report what
   changed and offer the next stage.
6. **Next stage**: magnetometer, then GPR, passing over any stage the user
   skipped (Skip button, or `skip_stage` from the agent). Each one is
   suspects only (the default) or the full path. The full path only shows
   its estimate (km and batteries) until a drawn area can be split into
   one-battery pieces.
7. **Confirm run** after approval: a staged tool swap on the dock (simulated,
   90 s), then one-battery legs with a low pass over each suspect. Each
   reading moves the suspect's probability by Bayes in odds form. Between
   legs the drone lands on the dock and charges, and the leftover suspects
   are planned again.
8. **Thermal re-sweep** (an event, not a fixed step): the simulated clock runs
   60x from 12:30. When a good thermal window opens (05:30 to 09:30 or 17:00
   to 21:00), a sweep is done, the re-sweep isn't done or skipped and nothing
   is flying, the agent prompts the re-sweep once per window. Flown after
   approval, it gives every suspect a thermal reading. A sweep flown inside a
   good window already counts as the re-sweep.
9. **Hand off the probability map** when every stage is done or skipped:
   likely (p at least 0.7), unclear, unlikely (p at most 0.3). Areas with
   nothing found are "surveyed, nothing found", never "cleared".

```mermaid
flowchart TD
  A(["Pick the area<br/>on the map, or ask the agent"]) --> B["Agent plans the sweep<br/>coverage path, time, battery check"]
  B --> C[/"You approve:<br/>press Fly, or type 'go'"/]
  C --> D["Sweep: RGB + thermal<br/>thermal mounted on the dock if needed;<br/>each object seen becomes a suspect, p = 0.5"]
  D --> E["Auto-summary<br/>agent reports and offers the next stage"]
  E --> F{"Next stage?<br/>skipped stages passed over"}
  F -- "magnetometer, then GPR" --> G{"Suspects only<br/>or full path?"}
  G -- "full path" --> GX["Estimate only: km + batteries<br/>needs area splitting, not built yet"]
  G -- "suspects only" --> H[/"You approve:<br/>Fly, or 'go'"/]
  H --> I["Staged tool swap on the dock<br/>set down the mounted sensor, pick up the next<br/>(90 s, simulated)"]
  I --> J["Fly a one-battery leg<br/>low pass over each suspect;<br/>reading updates p (Bayes)"]
  J --> K{"Suspects left<br/>to read?"}
  K -- "yes" --> L["Land on the dock, charge;<br/>leftovers re-planned"]
  L --> J
  K -- "no" --> E
  F -- "all stages done or skipped" --> M(["Hand off the probability map<br/>likely ≥ 0.7 · unclear · unlikely ≤ 0.3<br/>nothing found is never 'cleared'"])

  subgraph EV["Event: simulated time of day (60x, Dawn / Noon / Dusk jumps)"]
    T1["Simulated clock"] --> T2{"Good thermal window opens?<br/>05:30–09:30 or 17:00–21:00"}
    T2 -- "yes" --> T3{"Re-sweep due?<br/>sweep done, not skipped, nothing flying"}
    T3 -- "yes" --> T4["Agent prompts the re-sweep<br/>once per window"]
    T4 --> T5["Thermal re-sweep after your Fly or 'go'<br/>thermal reading per suspect (Bayes)"]
  end
  T5 --> E

  classDef you fill:#FFFFFF,stroke:#111827,stroke-width:2px,color:#111827
  classDef agent fill:#F3ECFF,stroke:#7C3AED,color:#111827
  classDef fly fill:#EAF1FD,stroke:#2F6FDB,color:#111827
  classDef dock fill:#EAF6EE,stroke:#2E8B57,color:#111827
  classDef sim fill:#FFF5E3,stroke:#D98A00,stroke-dasharray:5 3,color:#111827
  classDef note fill:#F8FAFC,stroke:#94A3B8,stroke-dasharray:4 4,color:#111827
  classDef endn fill:#1F2937,stroke:#1F2937,color:#FFFFFF
  class A,C,H you
  class B,E,T4 agent
  class D,J,T5 fly
  class I,L dock
  class T1 sim
  class GX note
  class M endn
```

## What is simulated

Said plainly for the presentation: the tool swap, the thermal, magnetometer
and GPR readings and their hit rates, the time of day, and the sweep's
detections are simulated. The planner, agent, task queue, charge planning
and MAVLink flight are the real code, flown on ArduPilot SITL. The real drone
path is drawn as the plan; no part of it has been flown by the app yet.
