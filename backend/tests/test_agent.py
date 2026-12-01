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
    field.scatter(4, areas=[2], seed=1)
    agent = Agent(site, state, q, field)
    actions = []
    out = agent.run_tool("plan_scan", {"areas": [1, 2]}, actions)
    assert out["areas"] == [1, 2] and out["route_m"] > 0 and isinstance(out["fits_one_battery"], bool)
    assert [p["area"] for p in out["per_area"]] == [1, 2]
    assert state.route() is not None and {a["type"] for a in actions} == {"preview", "focus"}
    # The whole field is too much for one battery by the placeholder model, and the tool says so;
    # each area on its own fits.
    assert out["fits_one_battery"] is False and out["est_mah"] > out["usable_mah_per_battery"]
    assert all(p["mah"] <= out["usable_mah_per_battery"] for p in out["per_area"])
    # The agent sees what was found, never where the hidden divots are or how many were missed.
    brief = agent.run_tool("get_tasks", {}, [])
    assert brief["scan"] == {"scans_flown": 0, "scanning": False, "suspects_found": 0}
    assert "placed" not in str(brief)
    # The agent never flies. It can only make the app show a Fly button, and only for a sweep that fits.
    actions = []
    out = agent.run_tool("plan_scan", {"areas": [2]}, actions)
    assert out["fits_one_battery"] is True and {"type": "offer_fly", "what": "sweep"} in actions
    actions = []
    agent.run_tool("plan_confirm", {}, actions)  # nothing found yet: no confirm run to offer
    assert actions == []
    q.add_found(50.0, 50.0, None)
    actions = []
    rep = agent.run_tool("plan_confirm", {}, actions)
    assert rep["counts"]["pending"] == 1 and len(rep["legs"]) == 1
    assert {"type": "offer_fly", "what": "confirm"} in actions
    assert "error" in agent.run_tool("plan_scan", {"areas": [12]}, [])

