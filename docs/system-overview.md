# System overview

A drone that finds and repairs divots on a golf course by itself, and
recharges on a dock between flights. A person plans the work on a laptop and
approves every flight. This page explains the system without technical
detail. For ports, protocols and power ratings, see the
[technical system block diagram](system-block-diagram.md).

## The big picture

```mermaid
flowchart LR
  OP(["Course staff<br/>(operator)"])
  PILOT(["Safety pilot"])

  subgraph GROUND["On the ground"]
    APP["Mission planner app<br/>map of the course + AI assistant"]
    RADIO["Long-range radio receiver"]
  end

  subgraph DRONE["The drone"]
    BRAIN["Autopilot<br/>flies the route, keeps it stable"]
    EYES["Navigation sensors<br/>GPS, compass, height sensor"]
    CAM["Divot-finding camera<br/>and repair tool"]
    LINK["Live video and<br/>data radio"]
    BATT["Battery"]
  end

  DOCK["Charging dock<br/>at the first tee"]
  COURSE[("Golf course")]

  OP -- "chooses areas,<br/>presses Fly" --> APP
  APP <-- "flight plan out,<br/>live status back" --> RADIO
  RADIO <-- "wireless link" --> LINK
  LINK <--> BRAIN
  EYES --> BRAIN
  CAM <--> BRAIN
  PILOT -. "manual takeover<br/>at any time" .-> BRAIN
  BRAIN -- "scans and repairs" --> COURSE
  DOCK -- "recharges between flights" --> BATT
  BATT --> BRAIN
```

## What each part does

| Part | In plain words |
| --- | --- |
| **Mission planner app** | A web app on a laptop. It shows the course on a satellite map, lets staff pick which fairways to check, and works out the shortest flight path that covers them. |
| **AI assistant** | Built into the app. Staff can type "scan hole 1 for divots" or "plan the repair run" and it sets up the plan. It never starts a flight on its own. |
| **Autopilot** | The drone's onboard computer. It holds the drone steady, follows the planned route and brings it home when the battery runs low or the link drops. |
| **Navigation sensors** | GPS for position, a compass for direction, and a laser that measures height above the grass. |
| **Divot-finding camera and repair tool** | A swappable sensor module that spots divots from the air and, at each one, does the repair. The repair tool is still being chosen. |
| **Radio link** | Sends live video and flight data down to the laptop, and plans and commands up to the drone. |
| **Safety pilot** | A person with a handheld controller on a separate radio, who can take manual control at any moment. |
| **Charging dock** | Where every flight starts and ends. The drone lands on it and charges automatically. |

## How a job runs

```mermaid
flowchart LR
  A["Step 1: Plan<br/>pick fairways on the map<br/>or ask the assistant"] --> B["Step 2: Scan<br/>drone flies over the area,<br/>camera finds divots"]
  B --> C["Step 3: Review<br/>found divots appear<br/>on the map"]
  C --> D["Step 4: Repair<br/>drone visits each divot<br/>and repairs it"]
  D --> E["Step 5: Recharge<br/>lands on the dock<br/>between flights"]
  E -- "more divots left" --> D
```

If a job is too big for one battery, the app splits it into several flights
and the drone recharges on the dock in between, with no one swapping
batteries.

## Where the project is today

- **Working in simulation:** planning, the AI assistant, scanning, the repair
  queue and charge stops all run end to end, including on ArduPilot SITL, the
  real autopilot software flying a simulated drone.
- **Being built:** the physical drone (a 10-inch quadcopter that can carry
  about 1.8 kg), its radio link and the charging dock.
- **Still open:** how the drone lands precisely enough on the dock to charge,
  and which repair tool it carries.
