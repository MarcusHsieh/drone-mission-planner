# System overview

An autonomous data collection platform: a drone that surveys an area again
and again by itself, swaps the sensor it carries for the job at hand, and
recharges on a dock between flights. Our demonstration use is **surface-laid
mine and IED survey for a military unit**: a first pass with a camera flags
suspect objects, follow-up passes with other sensors raise or lower the
confidence at each suspect, and the result is a map of probabilities that a
person acts on. The drone only detects, labels and maps. It never touches,
disarms or marks anything on the ground.

The same loop (detect, confirm, map, recharge, repeat) fits other long-term
or repetitive survey work, such as crop stress, pipeline leaks or erosion
monitoring, with different sensors. This page explains the system without
technical detail. For ports, protocols, data rates and power, see the
[technical system block diagram](system-block-diagram.md).

## The big picture

```mermaid
flowchart LR
  OP(["Operator"])
  PILOT(["Safety pilot"])

  subgraph GROUND["On the ground"]
    APP["Mission planner app<br/>area map, AI assistant,<br/>suspect probability map"]
    DET["Object detector<br/>runs on the laptop<br/>on the live video"]
    RADIO["Long-range radio receiver"]
  end

  subgraph DRONE["The drone"]
    BRAIN["Autopilot<br/>flies the route, keeps it stable"]
    EYES["Navigation sensors<br/>GPS, compass, height sensor"]
    CAM["Downward camera<br/>always on board"]
    MOD["One swappable<br/>confirm sensor"]
    LINK["Video and<br/>data radio"]
    BATT["Battery"]
  end

  DOCK["Dock<br/>charging + sensor rack"]
  AREA[("Survey area")]

  OP -- "draws an area,<br/>approves each flight" --> APP
  APP <-- "flight plan out,<br/>status and readings back" --> RADIO
  RADIO <-- "wireless link" --> LINK
  RADIO -- "live video" --> DET
  DET -- "suspects" --> APP
  CAM -- "video" --> LINK
  MOD -- "readings" --> BRAIN
  LINK <--> BRAIN
  EYES --> BRAIN
  PILOT -. "manual takeover<br/>at any time" .-> BRAIN
  BRAIN -- "surveys" --> AREA
  DOCK -- "recharges, swaps<br/>the sensor" --> DRONE
```

## What each part does

| Part | In plain words |
| --- | --- |
| **Mission planner app** | A web app on a laptop. The operator draws the area to survey on a satellite map. The app cuts it into pieces that each fit on one battery, plans each flight, and shows every suspect with its current probability. |
| **AI assistant** | Built into the app. The operator can type "survey this field" or "confirm the three strongest suspects with the magnetometer" and it sets up the plan. It never starts a flight on its own. |
| **Object detector** | A trained image model that runs on the laptop, not on the drone. It watches the live video from the first pass and flags objects that look like surface-laid mines. |
| **Downward camera** | The video camera that is always on the drone. It gives the operator a live view and feeds the detector. |
| **Confirm sensors** | The drone carries one at a time, because each is heavy. For the demo: a thermal camera, and a mock-up of a ground-penetrating radar and magnetometer that produces simulated readings. Each one hovers low over a suspect and reports a reading. |
| **Dock** | Where every flight starts and ends. It charges the drone and holds the sensors the drone isn't carrying. The drone puts one sensor down and picks up another by itself. |
| **Probability map** | Each suspect starts with the detector's confidence. Every confirm reading raises or lowers it. Areas flown with nothing found are shown as "surveyed, nothing found", never as "cleared". |
| **Autopilot** | The drone's onboard flight computer. It holds the drone steady, follows the planned route and brings it home when the battery runs low or the link drops. |
| **Navigation sensors** | GPS for position, a compass for direction, and a laser that measures height above the ground. |
| **Radio link** | Sends live video and flight data down to the laptop, and plans and commands up to the drone. |
| **Safety pilot** | A person with a handheld controller on a separate radio, who can take manual control at any moment. |

## How a job runs

```mermaid
flowchart LR
  A["1. Plan<br/>draw the area;<br/>the app splits it<br/>into one-battery pieces"] --> B["2. Detect<br/>camera sweep,<br/>detector flags suspects"]
  B --> C["3. Choose sensor<br/>the app picks the confirm<br/>sensor that fits best"]
  C --> D["4. Swap<br/>drone sets down its sensor<br/>and picks up the next"]
  D --> E["5. Confirm<br/>low hover over each suspect,<br/>reading updates its probability"]
  E --> F["6. Recharge<br/>on the dock"]
  F -- "more suspects<br/>or more area" --> C
  E --> G["Map<br/>probabilities handed<br/>to the unit"]
```

Every step that flies needs the operator's approval. If a job is too big for
one battery, the app splits it into several flights and the drone recharges
on the dock in between, with no one swapping batteries or sensors.

## Why one small drone with swappable sensors

Ground-penetrating radar, magnetometers and thermal cameras are each heavy,
and no single sensor is reliable on its own. A larger drone carrying all of
them costs more and flies less. One smaller drone that carries the sensor a
suspect needs, and swaps on the dock, trades flight time for cost. Repeated
readings from different sensors on the same spot are what raise confidence:
that is how the unit in our reference video describes the job.

## Where the project is today

- **Working in simulation, at our test field** (two sports pitches at UC
  Riverside, about 17,000 m², dock on the south edge): area coverage
  planning, the AI assistant, a simulated sweep that finds hidden targets, a
  queue of confirm revisits split into one-battery flights with charge
  stops, all on ArduPilot SITL (the real autopilot software flying a
  simulated drone). By our placeholder battery model, the whole field
  doesn't fit on one battery, but each pitch does: the case automatic area
  splitting is for.
- **Being built:** the physical drone (a 10-inch quadcopter that can carry
  about 1.8 kg), its radio link and the charging dock.
- **Next:** splitting a drawn area into one-battery pieces, the probability
  map, simulated confirm-sensor readings, and sensor-swap missions.
- **Highest risk:** the automatic sensor swap on the dock, and landing
  precisely enough to charge and swap.
