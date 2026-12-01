"""Agent loop test with a scripted fake client (no API key or network needed)."""

from types import SimpleNamespace as NS

from app.agent import Agent
from app.state import MissionState
from app.survey_site import Site


def _usage():
    return NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0)


def _tool(id_, name, inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})
        content, stop = self.script.pop(0)
        return NS(content=content, stop_reason=stop, usage=_usage())


def test_survey_whole_field_flow():
    site = Site()
    state = MissionState(site)
    agent = Agent(site, state)
    fake = FakeMessages([
        ([NS(type="thinking", thinking="", signature="x"),
          _tool("t1", "select_area", {"areas": [1, 2]}),
          _tool("t2", "focus_map", {"areas": [1, 2]})], "tool_use"),
        ([_tool("t3", "preview_path", {})], "tool_use"),
        ([NS(type="text", text="Selected the whole field.")], "end_turn"),
    ])
    agent._client = NS(messages=fake)

    out = agent.chat("survey the whole field")

    assert out["reply"] == "Selected the whole field."
    assert [t["name"] for t in out["tool_calls"]] == ["select_area", "focus_map", "preview_path"]
    assert all(t["ok"] for t in out["tool_calls"])
    kinds = [a["type"] for a in out["actions"]]
    assert kinds == ["focus", "preview", "offer_fly"]  # no energy model here, so Fly is offered
    assert len(state.groups) == 2 and len(state.previews) == 2
    # Both tool results went back in one user message, and history alternates.
    second = fake.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert len(second[2]["content"]) == 2
    from app import config
    assert fake.calls[0]["model"] == config.AGENT_MODEL


def test_bad_area_reports_error_and_history_survives_api_failure():
    site = Site()
    agent = Agent(site, MissionState(site))
    fake = FakeMessages([
        ([_tool("t1", "select_area", {"areas": [7]})], "tool_use"),
        ([NS(type="text", text="Area 7 isn't on this site.")], "end_turn"),
    ])
    agent._client = NS(messages=fake)
    out = agent.chat("survey area 7")
    assert out["tool_calls"][0]["ok"] is False
    n = len(agent.messages)

    class Boom:
        def create(self, **kw):
            raise RuntimeError("network down")

    agent._client = NS(messages=Boom())
    try:
        agent.chat("again")
    except RuntimeError:
        pass
    assert len(agent.messages) == n


def test_plan_scan_and_repair_tools():
    from app.scan import DivotField
    from app.sim import DroneSim
    from app.task_queue import TaskQueue

    site = Site()
    state = MissionState(site)
    sim = DroneSim(site.frame)
    q = TaskQueue(site, sim)
    field = DivotField(site, q, sim)
    field.scatter(4, areas=[2], seed=1, clutter=0)
    agent = Agent(site, state, q, field)
    actions = []
    out = agent.run_tool("plan_scan", {"areas": [1, 2]}, actions)
    assert out["areas"] == [1, 2] and out["route_m"] > 0 and isinstance(out["fits_one_battery"], bool)
    assert [p["area"] for p in out["per_area"]] == [1, 2]
    assert state.route() is not None and {a["type"] for a in actions} == {"preview", "focus", "offer_fly"}
    # The whole field is too much for one battery by the placeholder model: it flies as legs that
    # each fit, with a charge stop between them, behind one Fly button.
    assert out["fits_one_battery"] is False and out["est_mah"] > out["usable_mah_per_battery"]
    assert len(out["sweep_legs"]) == out["charge_stops"] + 1 >= 2
    assert all(leg["mah"] <= out["usable_mah_per_battery"] for leg in out["sweep_legs"])
    assert all(p["mah"] <= out["usable_mah_per_battery"] for p in out["per_area"])
    # The agent sees what was found, never where the hidden divots are or how many were missed.
    brief = agent.run_tool("get_tasks", {}, [])
    assert brief["scan"] == {"scans_flown": 0, "scanning": False, "suspects_found": 0}
    assert "placed" not in str(brief)
    # plan_scan only offers a Fly button; the user (or a typed "go") starts the flight.
    actions = []
    out = agent.run_tool("plan_scan", {"areas": [2]}, actions)
    assert out["fits_one_battery"] is True and "sweep_legs" not in out and {"type": "offer_fly", "what": "sweep"} in actions
    actions = []
    agent.run_tool("plan_confirm", {}, actions)  # nothing found yet: no confirm run to offer
    assert actions == []
    q.add_found(50.0, 50.0, None)
    actions = []
    rep = agent.run_tool("plan_confirm", {}, actions)
    assert rep["counts"]["pending"] == 1 and len(rep["legs"]) == 1
    offer = next(a for a in actions if a["type"] == "offer_fly")
    assert offer["what"] == "confirm" and offer["sensor"] == "magnetometer" and offer["swap_from"] == "thermal"
    assert rep["confirm"]["full_path"]["batteries"] > 1 and rep["confirm"]["full_path"]["supported"] is False
    # Skipping a stage: plan_confirm moves on to the next sensor; the sweep can't be skipped.
    out = agent.run_tool("skip_stage", {"stage": "magnetometer"}, [])
    assert {"id": "magnetometer", "status": "skipped"} in out["stages"] and "magnetometer" in q.skipped
    assert agent.run_tool("plan_confirm", {}, [])["confirm"]["sensor"] == "gpr"
    assert "error" in agent.run_tool("skip_stage", {"stage": "sweep"}, [])
    agent.run_tool("skip_stage", {"stage": "magnetometer", "skip": False}, [])
    brief = agent.run_tool("get_tasks", {}, [])
    assert brief["skipped_stages"] == [] and brief["clock"]["thermal"] in ("good", "fair", "poor")
    assert "error" in agent.run_tool("plan_scan", {"areas": [12]}, [])



def test_start_flight_only_for_an_offered_plan_on_the_users_turn():
    import asyncio
    import threading

    site = Site()
    state = MissionState(site)
    agent = Agent(site, state)
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    started = []

    class Flights:
        async def start_sweep(self):
            started.append("sweep")
            return {"route_m": 100}

        async def start_confirm(self, sensor):
            started.append(sensor)
            return {}

    Flights.loop = loop
    agent.flights = Flights()
    assert "error" in agent.run_tool("start_flight", {"what": "sweep"}, [])  # nothing offered yet
    actions: list[dict] = []
    agent.run_tool("select_area", {"areas": [2]}, actions)
    agent.run_tool("preview_path", {}, actions)
    agent._user_turn = False
    assert "error" in agent.run_tool("start_flight", {"what": "sweep"}, [])  # automatic update
    agent._user_turn = True
    assert agent.run_tool("start_flight", {"what": "sweep"}, [])["started"] == "sweep"
    assert started == ["sweep"]
    assert "error" in agent.run_tool("start_flight", {"what": "sweep"}, [])  # an offer flies once
    loop.call_soon_threadsafe(loop.stop)


def test_skipped_stage_drops_its_offer_and_is_told_next_turn():
    """Skipping in the Plan panel: the re-sweep's Fly offer lapses (so "go" can't fly it)
    and the next turn tells the model, so it stops offering the stage."""
    site = Site()
    agent = Agent(site, MissionState(site))
    agent._offers = {("sweep", None), ("confirm", "gpr")}
    agent.stage_skipped("resweep", True)
    assert agent._offers == {("confirm", "gpr")}
    fake = FakeMessages([([NS(type="text", text="Noted.")], "end_turn")])
    agent._client = NS(messages=fake)
    agent.chat("what's next?")
    first = agent.messages[0]["content"]
    assert first.startswith("[Since your last reply: The user skipped the thermal re-sweep") and first.endswith("what's next?")
    assert agent._notes == []


def test_hand_off_map_tool():
    from app.scan import DivotField
    from app.sim import DroneSim
    from app.task_queue import TaskQueue

    site = Site()
    state = MissionState(site)
    sim = DroneSim(site.frame)
    q = TaskQueue(site, sim)
    field = DivotField(site, q, sim)
    agent = Agent(site, state, q, field)
    assert "error" in agent.run_tool("hand_off_map", {}, [])  # no suspects yet
    q.add_found(50.0, 50.0, 2)
    agent._user_turn = False
    assert "error" in agent.run_tool("hand_off_map", {}, [])  # not on an automatic update
    agent._user_turn = True
    actions: list[dict] = []
    out = agent.run_tool("hand_off_map", {}, actions)
    assert out["suspects"] == 1 and {"type": "show_results"} in actions
    assert any("Magnetometer" in s for s in out["stages_not_done"])
