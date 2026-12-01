# Agent

## In this project

The chat panel is backed by Claude, which uses **tool calls** to drive the
same planner that the UI buttons use. "Survey the west field" becomes a
short series of tool calls: select the area, pan the map, preview the
path. Then Claude replies with numbers that came back from the tools.

The main rule: **the agent never makes up geometry.** It doesn't compute
coordinates, areas, distances or times. Every number in its reply comes from
a tool result, and every change it makes shows up on the map as a normal
selection that the user can edit by hand.

| What | Where |
| --- | --- |
| Tool definitions, system prompt, loop | [`backend/app/agent.py`](../../backend/app/agent.py) (`TOOLS`, `system_prompt`, `Agent._loop`, `Agent.run_tool`) |
| Model and settings | [`backend/app/config.py`](../../backend/app/config.py) (`AGENT_MODEL`, `AGENT_EFFORT`, `AGENT_MAX_STEPS`) |
| HTTP endpoint | `POST /api/agent` in [`backend/app/main.py`](../../backend/app/main.py) |
| Tests (scripted client, no API calls) | [`backend/tests/test_agent.py`](../../backend/tests/test_agent.py) |

```mermaid
sequenceDiagram
  participant U as User
  participant B as Backend (Agent)
  participant C as Claude
  participant P as Planner / MissionState
  U->>B: "Survey the west field"
  B->>C: messages + tools + system prompt
  C-->>B: tool_use select_area(areas=[1])
  B->>P: area_cells + edit("add")
  P-->>B: groups, stats
  B->>C: tool_result
  C-->>B: tool_use focus_map, preview_path
  B->>P: preview
  B->>C: tool_results
  C-->>B: final text
  B-->>U: reply + map actions (focus, preview)
```

## Background

### Tool use

With **tool use** (function calling), the model is given a list of tools, each
with a name, a description and a JSON Schema for its inputs. Instead of
answering in text, the model can return a `tool_use` block. The application
runs the tool, sends back a `tool_result`, and calls the model again. This
repeats until the model replies with plain text. The model chooses which
tools to call and with what inputs, but the application runs them, and the
application decides what they are allowed to do.

### Why put an LLM on top of a deterministic planner

The planner is good at geometry and bad at understanding requests. The model
is the other way around. Splitting the work this way means:

- the parts that need to be correct (cell sets, paths, numbers) are ordinary
  tested Python, and give the same answer for the same input;
- the model only turns requests like "add the east field" or "start over
  with just area 2" into tool calls;
- a wrong tool call is easy to see (the wrong cells light up) and easy to
  undo by hand.

## Our choices and limits

- **The tools** (`TOOLS`): `list_areas`, `select_area` (survey areas by
  number, add or remove), `clear_selection`, `get_groups`, `focus_map`,
  `preview_path`, and for sweeps and suspects `plan_scan`, `get_tasks` and
  `plan_confirm` (see [Task queue](task-queue.md#scan-then-repair)). There is
  no tool to scan or abort, and the buttons remain the main way to fly. Until D15, starting a flight was always a
  human pressing **Fly** or **Run queue** (decided again on
  2026-11-23 when the scan tools were added, see D11).
- **It can start a flight you ask for (D15).** `start_flight` works only:
  - on a turn you typed,
  - for a plan it offered in this conversation,
  - once per offer.

  Automatic flight reports never start one, and `AGENT_CAN_FLY=0` turns it
  off. `plan_confirm` takes a `sensor` (magnetometer or gpr) and returns the
  dock swap and the full-path estimate. See [Sensors](sensors.md).
- **The agent can offer a Fly button.** After `plan_scan` (only
  when the sweep fits one battery), `preview_path` (unless the energy model
  says it doesn't fit) or `plan_confirm` (when there are legs), the tool adds
  an `offer_fly` action, and the chat shows **Fly sweep** or **Fly confirm
  run** under the reply. Pressing it does exactly what Fly or Run queue does,
  with the same checks. Only the newest offer stays live, so an old button
  can't fly a plan that has since changed; it also greys out whenever the
  panel button it stands for is disabled.
- **It reports each flight when it ends.** When the browser sees a sweep or a
  confirm run end, it calls `POST /api/agent/event`. The backend builds the
  turn from its own state (sweep number, suspects found, aborted or not, or
  the queue's result), marks it as an automatic update rather than the user,
  and asks the agent to summarize and offer the next step, usually by calling
  `plan_confirm` so a **Fly confirm run** button appears. Each flight is
  reported once, however many tabs are open.
- **It offers the thermal re-sweep when a window opens.** The simulated clock
  (Plan panel: Dawn, Noon, Dusk) opens a good thermal window at 05:30 and
  17:00. If a sweep is done, the re-sweep isn't done or skipped, and nothing
  is flying, the browser sends `thermal_window` to the same endpoint and the
  agent offers a second sweep with `preview_path`. It prompts once per window.
  A flight report made while the window is open mentions the re-sweep
  instead, so the agent isn't prompted twice.
- **Skips in the Plan panel reach the agent.** Its Fly offer for that stage
  lapses (typing "go" can't fly it), the chat marks that offer as no longer
  relevant, and the next turn starts with "[Since your last reply: ...]" so
  the model doesn't offer the stage again.
- **`hand_off_map`** hands off the probability map when you ask, and opens
  the results view (not on an automatic update).
- **`skip_stage`** skips the re-sweep, the magnetometer or GPR (or brings one
  back) when you ask, for example for a short demo.
- **The agent only knows what the drone would know.** `get_tasks` gives how
  many suspects sweeps found, never where the hidden targets are or how many
  a sweep missed. That is the simulation's ground truth, shown to the user on the
  map and not to the model.
- **`plan_scan` checks one battery.** Scans fly as one flight with no charge
  stops, so the tool estimates the scan's energy and returns
  `fits_one_battery` and an estimate per area, and the prompt tells the model
  to offer separate scans when it doesn't fit.
- **Map actions go to the UI.** `focus_map` and `preview_path` add actions
  (`focus`, `preview`) to the reply, and the frontend acts on them. The reply
  also carries a full state snapshot, so the map always shows what the agent
  selected.
- **The system prompt holds the site facts** (each area's number, name,
  size and distance from the dock), so most requests don't need a
  `list_areas` call. It also
  sets the rules: quote tool numbers, a new survey request without "add"
  replaces the selection, say so when something is ambiguous instead of
  guessing.
- **Errors go back to the model.** A tool that raises an error, or rejects bad
  input (an area that doesn't exist), returns `{"error": ...}` with
  `is_error`, so the model can fix the call or tell the user. If the API call
  itself fails, the turn's messages are rolled back so the history stays
  valid.
- **There are limits.** At most `AGENT_MAX_STEPS` (8) model calls per user
  message. The default model is Haiku, at medium effort, to keep demos cheap
  and fast (`AGENT_MODEL`, `AGENT_EFFORT`). Token use is logged and shown
  under each reply.
- **One conversation, one user.** The history is kept in memory and shared by
  the whole process, like the mission state. Restarting the backend or calling
  `POST /api/agent/reset` clears it.
- **Not yet supported:** selecting a box or brush area by description (the
  `select_box` tool), sortie and battery reasoning, and saved missions. These
  are planned for M2 and M3.
