"""The whole path of resolution-design.md in one test (S1): a complex request, its agreement, the finished plan,
what it taught, the user's approval, and its use in the next task."""

from conftest import call, make_aura, tool_turn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_server import AUTH, TOKEN, FakeKeeper

from aura.brain import ApprovalNeeded
from aura.path_planner import Path
from aura.server import create_app

GOAL = "Read meeting.md and todo.md, then summarise both."


def test_a_plans_lesson_is_approved_and_used_in_the_next_task(settings, monkeypatch):
    steps = [{"does": "Read the meeting notes", "tool": "read_file", "done_when": "read", "check": {"kind": "tool_ok"}},
             {"does": "Draft the summary", "tool": "think", "done_when": "drafted", "after": [1], "check": {"kind": "judged"}}]
    criteria = [{"kind": "file_exists", "path": "summary.md"}, {"kind": "judged", "says": "every decision has an owner"}]
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args, **kw: Path(
        goal=GOAL, state="", criteria=criteria, steps=steps, source="model", includes=["both notes"], excludes=["older notes"]))
    aura, model = make_aura(
        settings, tool_turn(call("read_file", path="meeting.md")), tool_turn(call("finish_step", step="s1", outcome="done", summary="read")),
        tool_turn(call("finish_step", step="s2", outcome="done", summary="drafted")), AIMessage("The summary is drafted."), AIMessage("On it."),
        creative_process=True, success_agreement=True)
    (aura.toolbox.vault.root / "meeting.md").write_text("Decision: ship. Owner: Ada.")

    # The agreement comes first, on the plan's card.
    card = next(e for e in aura.stream(GOAL) if isinstance(e, ApprovalNeeded))
    assert card.actions[0].plan["agreement"] == {"includes": ["both notes"], "excludes": ["older notes"]}
    list(aura.resume([True]))
    assert aura.toolbox.plans.newest().state == "goal_unmet"

    # The finished plan proposes what it taught. Nothing uses it yet.
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1", headers=AUTH)
    waiting = client.get("/v1/resolution").json()["pending"]
    limit = next(e for e in waiting if "not reached" in e["text"])
    assert aura.toolbox.resolution.section(GOAL) == ""

    # The user approves it, and the next task that fits gets it, with its source.
    assert client.post(f"/v1/resolution/{limit['id']}", json={"action": "approve"}).status_code == 200
    list(aura.stream("Tell me how to summarise the meeting notes"))
    assert limit["id"] in model.agent_calls()[-1][0].text
