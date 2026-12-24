"""R13, rollout step 2, T3: Trinity gets run_skill in a reply to the user when the skill_tool setting is
`all` (skills-in-containers-design.md revision 4, conditions 1, 6, 7 and 8). The plan request the server
sends her gets no tool, and `architect_review` stays on the server's own route."""

from __future__ import annotations

import dataclasses
import json
import threading
from types import SimpleNamespace

import pytest
from test_hol_agent import ClaudeStub, DeveloperStub
from test_skill_tool_wiring import Manager, _answer, _ask, _records

from aura import skill_tool
from aura.audit import AuditLog
from aura.brain import Status
from aura.developer.container import RunOutcome
from aura.developer.engines import SKILL_MAILBOX, EngineEvent, WithSkillTool
from aura.hol_agent import HolAgent
from aura.tools.vault import Vault
from aura.trinity_agent import TrinityAgent

INSTALLED = ("to-tickets", "diff-scope-review", "architect-review", "implement-spec")
OWN = ("trinity", ("to_tickets", "diff_scope_review"))  # her role's installed skills, without architect_review
TICKETS = {"name": "to_tickets", "args": {"plan": "UNIQUE-PLAN-TEXT"}}


def _trinity(settings, monkeypatch, during, everyone=True, installed=INSTALLED, engine="claude"):
    """Trinity beside a live session on Claude Code. Each of her container runs calls
    `during(run_dir, on_event, seen)`. `ask(automatic=False)` is one reply, as its events."""
    settings = dataclasses.replace(settings, skill_tool=True, skill_tool_all=everyone, skill_match_wait=1.0)
    project = settings.vault_dir / "Aura"
    project.mkdir(parents=True, exist_ok=True)
    (project / "answer.txt").write_text("original")
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    developer.engines["claude"] = ClaudeStub()
    developer.workshop = SimpleNamespace(manager=Manager())
    agent = HolAgent(developer, Vault(settings.vault_dir, audit), audit)

    def install(self, session, idle=False):
        session.skills = tuple(installed)
        return list(session.skills)

    monkeypatch.setattr(HolAgent, "_install_skills", install)
    agent.start("terminal", "neo_session_protocol", "Work.", "claude", project)
    seen: dict = {"runs": []}

    def run(engine, workspace, run_dir, prompt, budget, timeout, on_event, stop, **kwargs):
        seen["runs"].append({"engine": engine, "run_dir": run_dir, "mounts": engine.mounts(run_dir),
                             "mailbox": (run_dir / SKILL_MAILBOX).exists()})
        during(run_dir, on_event, seen)
        return RunOutcome(exit_code=0, ok=True, result="Trinity's reply.")

    developer.container.run = run
    started = skill_tool.SkillBridge.start

    def start(self):  # every bridge a reply starts, to see that each is stopped when the reply ends
        seen.setdefault("bridges", []).append(self)
        started(self)

    monkeypatch.setattr(skill_tool.SkillBridge, "start", start)
    trinity = TrinityAgent(developer, agent, agent.audit)
    cancel = threading.Event()

    def ask(text="What do you see?", automatic=False):
        return list(trinity.turn(text, engine, cancel, automatic=automatic))

    return agent, developer, agent.sessions["terminal"], ask, seen, cancel


def _nothing(run_dir, on_event, seen):
    pass


@pytest.mark.usefixtures("editing_turns")
def test_a_reply_gives_her_a_server_and_a_mailbox_of_her_own(settings, monkeypatch):
    agent, _, _, ask, seen, _ = _trinity(settings, monkeypatch, _nothing)
    ask()
    (run,) = seen["runs"]
    assert isinstance(run["engine"], WithSkillTool) and run["engine"].own == OWN and run["engine"].roles == {}
    inside = [(str(source), where) for source, where in run["mounts"] if where.startswith("/aura-skill/")]
    box = run["run_dir"] / SKILL_MAILBOX / "trinity"
    assert inside == [(str(box / "requests"), "/aura-skill/trinity/requests"),
                      (str(box / "responses"), "/aura-skill/trinity/responses:ro")]
    assert run["mailbox"]  # her run's own folder, not Neo's
    assert agent._run_dir(agent.sessions["terminal"]) not in run["run_dir"].parents
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_her_call_runs_as_trinity_and_shows_one_line(settings, monkeypatch):
    def during(run_dir, on_event, seen):
        answer = _ask(run_dir, "trinity", "a" * 32, TICKETS)
        on_event(EngineEvent("skill_call", "trinity", call="c1", arguments=TICKETS))
        seen["answer"] = _answer(answer)

    agent, developer, session, ask, seen, _ = _trinity(settings, monkeypatch, during)
    before = repr(session.ledger)
    events = ask()
    assert seen["answer"]["ok"] and "This is a skill's output" in seen["answer"]["text"]
    (run,) = developer.workshop.manager.runs
    assert run["allowed"] == {"to_tickets", "diff_scope_review"} and run["actor"] == "Trinity"
    assert run["workspace"] == session.work and run["container"] == "terminal" and run["ticket"] == ""
    (audited,) = _records(settings, "hol_skill_call")
    assert audited["actor"] == "trinity" and audited["outcome"] == "ran" and audited["answered"] is True
    assert "UNIQUE-PLAN-TEXT" not in json.dumps(audited)  # ruling B
    line = "Trinity → skill to_tickets: exit 0"
    assert [e.text for e in events if isinstance(e, Status) and "→ skill" in e.text] == [f"[Trinity] {line}"]
    assert line in session.sandbox_lines  # and the terminal's copy
    assert not any("UNIQUE-PLAN-TEXT" in getattr(e, "text", "") for e in events)
    used = [e for e in agent.log.events(session.root.name, session.created) if e["event"] == "skill_used"]
    assert [(e["skill"], e["actor"]) for e in used] == [("to_tickets", "Trinity")]
    assert repr(session.ledger) == before  # condition 8: not evidence, and no stage moves
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_architect_review_stays_on_the_servers_own_route(settings, monkeypatch):
    review = {"name": "architect_review", "args": {"files": "a.py"}}

    def during(run_dir, on_event, seen):
        answer = _ask(run_dir, "trinity", "a" * 32, review)
        on_event(EngineEvent("skill_call", "trinity", call="c1", arguments=review))
        seen["answer"] = _answer(answer)

    agent, developer, session, ask, seen, _ = _trinity(settings, monkeypatch, during)
    ask()
    assert "architect_review" not in agent.skill_own(session, "Trinity")
    assert seen["answer"]["ok"] is False and developer.workshop.manager.runs == []
    assert _records(settings, "hol_skill_call")[0]["reason"] == "role"
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_request_runs_only_on_her_own_call_in_her_own_stream(settings, monkeypatch):
    def during(run_dir, on_event, seen):
        first = _answer(_ask(run_dir, "trinity", "a" * 32, TICKETS))  # no call in her stream at all
        on_event(EngineEvent("skill_call", "neo", call="c1", arguments=TICKETS))  # another actor's server
        on_event(EngineEvent("skill_call", "trinity", tool_id="t9", call="c2", arguments=TICKETS))  # a subagent's
        seen["answers"] = [first, _answer(_ask(run_dir, "trinity", "b" * 32, TICKETS))]

    agent, developer, _, ask, seen, _ = _trinity(settings, monkeypatch, during)
    ask()
    assert [answer["ok"] for answer in seen["answers"]] == [False, False]
    assert all("no matching run_skill call by Trinity" in answer["error"] for answer in seen["answers"])
    assert developer.workshop.manager.runs == []
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_each_reply_has_its_own_count(settings, monkeypatch):
    monkeypatch.setattr(skill_tool, "CALLS_PER_TURN", 1)

    def during(run_dir, on_event, seen):
        answers = []
        for k in range(2):
            arguments = {"name": "to_tickets", "args": {"plan": f"p{k}"}}
            answer = _ask(run_dir, "trinity", f"{k}" * 32, arguments)
            on_event(EngineEvent("skill_call", "trinity", call=f"c{k}", arguments=arguments))
            answers.append(_answer(answer))
        seen.setdefault("replies", []).append(answers)

    agent, _, _, ask, seen, _ = _trinity(settings, monkeypatch, during)
    ask()
    ask()
    for answers in seen["replies"]:  # the second reply starts at zero
        assert answers[0]["ok"] is True and "its 1 skill calls" in answers[1]["error"]
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_the_replys_stop_ends_a_waiting_call(settings, monkeypatch):
    def during(run_dir, on_event, seen):
        answer = _ask(run_dir, "trinity", "a" * 32, TICKETS)  # waits for her stream call
        cancel.set()
        seen["answer"] = _answer(answer)

    agent, developer, _, ask, seen, cancel = _trinity(settings, monkeypatch, during)
    ask()
    assert seen["answer"]["ok"] is False and "stopped" in seen["answer"]["error"]
    assert developer.workshop.manager.runs == []
    assert _records(settings, "hol_skill_call")[0]["reason"] == "stopped"
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_her_bridge_ends_with_her_reply(settings, monkeypatch):
    agent, developer, _, ask, seen, _ = _trinity(settings, monkeypatch, _nothing)
    ask()
    bridges = seen["bridges"]
    assert len(bridges) == 1 and bridges[0].actor == "Trinity" and bridges[0]._stop.is_set()
    run_dir = seen["runs"][0]["run_dir"]
    if (run_dir / SKILL_MAILBOX / "trinity" / "requests").is_dir():  # a folder still there is served by no one
        # longer than the match bound: a bridge still serving would refuse it and record that
        assert _answer(_ask(run_dir, "trinity", "a" * 32, TICKETS), wait=1.6) is None
    assert developer.workshop.manager.runs == [] and not _records(settings, "hol_skill_call")
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_the_servers_own_plan_request_gets_no_tool(settings, monkeypatch):
    agent, _, _, ask, seen, _ = _trinity(settings, monkeypatch, _nothing)
    ask("Plan the goal.", automatic=True)
    (run,) = seen["runs"]
    assert not isinstance(run["engine"], WithSkillTool) and not run["mailbox"]
    assert not any(where.startswith("/aura-skill/") for _, where in run["mounts"])
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_with_the_setting_at_on_she_has_no_tool(settings, monkeypatch):
    agent, _, session, ask, seen, _ = _trinity(settings, monkeypatch, _nothing, everyone=False)
    ask()
    (run,) = seen["runs"]
    assert agent.skill_own(session, "Trinity") == ()
    assert not isinstance(run["engine"], WithSkillTool) and not run["mailbox"]
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_with_none_of_her_roles_skills_installed_she_has_no_tool(settings, monkeypatch):
    agent, _, _, ask, seen, _ = _trinity(settings, monkeypatch, _nothing, installed=("architect-review", "implement-spec"))
    ask()
    (run,) = seen["runs"]
    assert not isinstance(run["engine"], WithSkillTool) and not run["mailbox"]
    agent.stop("terminal")
