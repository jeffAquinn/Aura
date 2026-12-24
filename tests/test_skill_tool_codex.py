"""R13, rollout step 2, T4: run_skill for a Codex run (skills-in-containers-design.md revision 4,
condition 6: "Codex sessions have one actor and one mailbox"). Codex has no crew, so only the run's own
actor gets a server; a request still runs only when that actor's own call is in the stream."""

from __future__ import annotations

import json

import pytest
from test_skill_tool_lead import _agent
from test_skill_tool_trinity import OWN, _trinity
from test_skill_tool_wiring import _answer, _ask, _records

from aura import skill_tool
from aura.developer.engines import SKILL_MAILBOX, Codex, EngineEvent, WithSkillTool

LEAD = ("neo", ("implement_spec", "diagnosing_bugs"))
SERVER = "aura-skill-neo"


# ── the container's side ───────────────────────────────────────────────────────────────────────


def test_codex_gets_the_actors_server_with_its_mailbox_before_the_stdin_marker(tmp_path):
    engine = WithSkillTool(Codex(), {}, own=LEAD)
    plain, argv = Codex().command(0.0), engine.command(0.0)
    added = argv[len(plain) - 1:-1]
    # "-" stays last: Codex reads the prompt from stdin, so no prompt text can be taken for a flag.
    assert argv[:len(plain) - 1] == plain[:-1] and argv[-1] == "-"
    assert added == ["-c", f'mcp_servers.{SERVER}.command="python3"',
                     "-c", f'mcp_servers.{SERVER}.args=["/opt/aura-skill/skill_mcp.py"]',
                     "-c", f"mcp_servers.{SERVER}.tool_timeout_sec={int(skill_tool.CLIENT_TIMEOUT)}",
                     "-c", (f'mcp_servers.{SERVER}.env={{AURA_SKILL_MAILBOX="/aura-skill/neo", '
                            f'AURA_SKILL_WAIT="{int(skill_tool.MAILBOX_WAIT)}", '
                            'AURA_SKILL_NAMES="implement_spec,diagnosing_bugs"}')]
    mounts = engine.mounts(tmp_path)
    assert (tmp_path / SKILL_MAILBOX / "neo" / "requests", "/aura-skill/neo/requests") in mounts
    assert (tmp_path / SKILL_MAILBOX / "neo" / "responses", "/aura-skill/neo/responses:ro") in mounts


def test_codex_with_no_actor_of_its_own_runs_todays_command(tmp_path):
    crew = {"agent-smith": ("diff_scope_review",)}  # Codex has no crew: a crew map alone adds nothing
    assert WithSkillTool(Codex(), crew).command(0.0) == Codex().command(0.0)
    assert WithSkillTool(Codex(), {}, own=("neo", ())).command(0.0) == Codex().command(0.0)


# Codex 0.171.0's own lines for one run_skill call, recorded from a live turn in the Developer container
# on 2026-12-24 (the user's go): the call is in the stream, with its arguments, 4 s before its answer.
STARTED = ('{"type":"item.started","item":{"id":"item_1","type":"mcp_tool_call","server":"aura-skill-neo",'
           '"tool":"run_skill","arguments":{"name":"diagnosing_bugs","args":{"symptom":"probe"}},"result":null,'
           '"error":null,"status":"in_progress"}}')
COMPLETED = ('{"type":"item.completed","item":{"id":"item_1","type":"mcp_tool_call","server":"aura-skill-neo",'
             '"tool":"run_skill","arguments":{"name":"diagnosing_bugs","args":{"symptom":"probe"}},"result":{"content":'
             '[{"type":"text","text":"Skill probe 0.0.0 (000000000000): exit 0, 0.1 s.\\nPROBE-ANSWER-7731"}],'
             '"structured_content":null},"error":null,"status":"completed"}}')


def _calls(line):
    return [event for event in Codex().parse(line) if event.kind == "skill_call"]


def test_the_stream_reports_codexs_run_skill_call_when_it_starts():
    (event,) = _calls(STARTED)
    assert (event.text, event.tool_id, event.call) == ("neo", "", "item_1")
    assert event.arguments == {"name": "diagnosing_bugs", "args": {"symptom": "probe"}}
    assert json.loads(COMPLETED)["item"]["result"]["content"][0]["text"].endswith("PROBE-ANSWER-7731")
    assert _calls(COMPLETED) == []  # the same call's end is not a second call
    assert Codex().parse(COMPLETED) == []  # and its output is never a status line or a message


@pytest.mark.parametrize("change", [
    {"server": "aura-sandbox", "tool": "run_in_sandbox"},  # another of Aura's servers
    {"tool": "run_in_sandbox"},  # another tool on a skill server
    {"server": "aura-skill-"},  # no actor
    {"server": "aura-skill-Neo"},  # not a slug
    {"server": "x-aura-skill-neo"},
    {"type": "command_execution"},
])
def test_only_a_run_skill_call_on_a_skill_server_is_reported(change):
    row = json.loads(STARTED)
    row["item"].update(change)
    assert _calls(json.dumps(row)) == []


def test_a_call_with_no_readable_arguments_matches_no_request():
    row = json.loads(STARTED)
    row["item"]["arguments"] = None
    (event,) = _calls(json.dumps(row))
    assert event.arguments == {}  # a request's {"name": ..., "args": ...} never equals it


# ── the server's side, through a turn ──────────────────────────────────────────────────────────


@pytest.mark.usefixtures("editing_turns")
def test_a_codex_skill_call_writes_a_use_record(settings, monkeypatch):
    arguments = {"name": "diagnosing_bugs", "args": {"symptom": "UNIQUE-SYMPTOM"}}

    def turn(on_event, run_dir, seen):
        seen["folders"] = sorted(path.name for path in (run_dir / SKILL_MAILBOX).iterdir())
        answer = _ask(run_dir, "neo", "a" * 32, arguments)
        row = json.loads(STARTED)
        row["item"]["arguments"] = arguments
        for event in Codex().parse(json.dumps(row)):  # as the container's stream reader hands it on
            on_event(event)
        seen["answer"] = _answer(answer)

    agent, developer, seen = _agent(settings, monkeypatch, turn, engine="codex")
    result = agent.send("terminal", "Find the bug.")
    session = agent.sessions["terminal"]
    assert session.engine == "codex"
    assert isinstance(seen["engine"], WithSkillTool) and seen["engine"].roles == {}  # no crew on Codex
    assert seen["engine"].own == ("neo", ("implement_spec", "diagnosing_bugs")) and seen["folders"] == ["neo"]
    assert seen["answer"]["ok"] and "This is a skill's output" in seen["answer"]["text"]
    (run,) = developer.workshop.manager.runs
    assert run["allowed"] == {"implement_spec", "diagnosing_bugs"} and run["actor"] == "Neo"
    used = [e for e in agent.log.events(session.root.name, session.created) if e["event"] == "skill_used"]
    assert [(e["skill"], e["actor"], e["version"], e["digest"]) for e in used] == [
        ("diagnosing_bugs", "Neo", "1.4.0", "0123456789ab")]
    (audited,) = _records(settings, "hol_skill_call")
    assert audited["actor"] == "neo" and audited["outcome"] == "ran"
    assert any("Neo → skill diagnosing_bugs: exit 0" in text for text in result["output"])
    assert not any("UNIQUE-SYMPTOM" in text for text in result["output"])
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_request_with_no_call_in_codexs_stream_is_refused(settings, monkeypatch):
    arguments = {"name": "diagnosing_bugs", "args": {"symptom": "s"}}

    def turn(on_event, run_dir, seen):
        for event in Codex().parse(COMPLETED):  # a call's end alone is no call
            on_event(event)
        seen["answer"] = _answer(_ask(run_dir, "neo", "b" * 32, arguments))

    agent, developer, seen = _agent(settings, monkeypatch, turn, engine="codex")
    agent.send("terminal", "Find the bug.")
    assert not seen["answer"]["ok"] and "no matching run_skill call by Neo" in seen["answer"]["error"]
    assert developer.workshop.manager.runs == []
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_codex_with_the_setting_at_on_has_no_tool(settings, monkeypatch):
    def turn(on_event, run_dir, seen):
        seen["mailbox"] = (run_dir / SKILL_MAILBOX).exists()

    agent, _, seen = _agent(settings, monkeypatch, turn, everyone=False, engine="codex")
    agent.send("terminal", "Find the bug.")
    assert not isinstance(seen["engine"], WithSkillTool) and not seen["mailbox"]
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_trinity_on_codex_gets_her_server_in_a_reply(settings, monkeypatch):
    tickets = {"name": "to_tickets", "args": {"plan": "p"}}

    def during(run_dir, on_event, seen):
        answer = _ask(run_dir, "trinity", "a" * 32, tickets)
        on_event(EngineEvent("skill_call", "trinity", call="item_1", arguments=tickets))
        seen["answer"] = _answer(answer)

    agent, developer, _, ask, seen, _ = _trinity(settings, monkeypatch, during, engine="codex")
    ask()
    (run,) = seen["runs"]
    assert isinstance(run["engine"], WithSkillTool) and run["engine"].own == OWN
    assert seen["answer"]["ok"] and developer.workshop.manager.runs[0]["actor"] == "Trinity"
    agent.stop("terminal")
