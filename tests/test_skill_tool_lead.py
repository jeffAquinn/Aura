"""R13, rollout step 2, T1: Create (Neo) gets run_skill on Claude Code when the skill_tool setting is
`all` (skills-in-containers-design.md revision 4, conditions 1, 6, 7 and 8). With `on` the crew alone
has it, as before."""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace

import pytest
from test_hol_agent import ClaudeStub, DeveloperStub
from test_skill_tool_wiring import ROLES, Manager, _answer, _ask, _records, crew_engine

from aura import skill_tool
from aura.audit import AuditLog
from aura.config import Settings
from aura.developer.engines import (
    SKILL_MAILBOX,
    ClaudeCode,
    ClaudeCodeWithCrew,
    EngineEvent,
    WithSkillTool,
    base_engine,
)
from aura.hol_agent import HolAgent
from aura.secrets import Secrets
from aura.skill_tool import CLIENT_TIMEOUT
from aura.tools.vault import Vault

LEAD = ("neo", ("implement_spec", "diagnosing_bugs"))
SERVER = "aura-skill-neo"


# ── the setting ────────────────────────────────────────────────────────────────────────────────


def test_all_turns_the_tool_on_for_everyone_and_on_only_for_the_crew(monkeypatch):
    assert (Settings().skill_tool, Settings().skill_tool_all) == (False, False)
    monkeypatch.delenv("AURA_SKILL_TOOL", raising=False)
    assert (Settings.from_env().skill_tool, Settings.from_env().skill_tool_all) == (False, False)
    monkeypatch.setenv("AURA_SKILL_TOOL", "on")
    assert (Settings.from_env().skill_tool, Settings.from_env().skill_tool_all) == (True, False)
    monkeypatch.setenv("AURA_SKILL_TOOL", " All ")
    assert (Settings.from_env().skill_tool, Settings.from_env().skill_tool_all) == (True, True)
    monkeypatch.setenv("AURA_SKILL_TOOL", "everyone")  # an unknown word is off, never the wider setting
    assert (Settings.from_env().skill_tool, Settings.from_env().skill_tool_all) == (False, False)


# ── the container's side ───────────────────────────────────────────────────────────────────────


def test_the_lead_gets_one_server_in_the_sessions_configuration_with_its_own_mailbox(tmp_path):
    engine = WithSkillTool(crew_engine(), ROLES, own=LEAD)
    argv = engine.command(0.0)
    servers = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]
    assert list(servers) == [SERVER]
    assert servers[SERVER]["command"] == "python3" and servers[SERVER]["args"] == ["/opt/aura-skill/skill_mcp.py"]
    assert servers[SERVER]["env"]["AURA_SKILL_MAILBOX"] == "/aura-skill/neo"
    assert servers[SERVER]["env"]["AURA_SKILL_NAMES"] == "implement_spec,diagnosing_bugs"
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert allowed.count(f"mcp__{SERVER}") == 1
    assert "mcp__aura-skill-agent-smith" in allowed  # the crew keep theirs
    mounts = engine.mounts(tmp_path)
    assert (tmp_path / SKILL_MAILBOX / "neo" / "requests", "/aura-skill/neo/requests") in mounts
    assert (tmp_path / SKILL_MAILBOX / "neo" / "responses", "/aura-skill/neo/responses:ro") in mounts
    engine.prepare(tmp_path)
    assert (tmp_path / SKILL_MAILBOX / "neo" / "requests").is_dir()
    assert int(engine.env_values(Secrets())["MCP_TOOL_TIMEOUT"]) >= CLIENT_TIMEOUT * 1000


def test_every_crew_definition_withholds_the_leads_server():
    argv = WithSkillTool(crew_engine(), ROLES, own=LEAD).command(0.0)
    agents = json.loads(argv[argv.index("--agents") + 1])
    assert agents and all(agent.get("disallowedTools") == [f"mcp__{SERVER}"] for agent in agents.values())
    for agent in agents.values():  # and no crew member is given it as its own
        assert SERVER not in [name for server in agent.get("mcpServers", []) for name in server]
    assert list(agents["agent-smith"]["mcpServers"][0]) == ["aura-skill-agent-smith"]


def test_a_lead_with_no_installed_skill_gets_no_server(tmp_path):
    engine = WithSkillTool(crew_engine(), ROLES, own=("neo", ()))
    assert engine.command(0.0) == WithSkillTool(crew_engine(), ROLES).command(0.0)
    assert engine.mounts(tmp_path) == WithSkillTool(crew_engine(), ROLES).mounts(tmp_path)


def test_without_a_lead_the_crews_argv_is_what_it_was(tmp_path):
    argv = WithSkillTool(crew_engine(), ROLES).command(0.0)
    assert argv[argv.index("--mcp-config") + 1] == '{"mcpServers": {}}'
    agents = json.loads(argv[argv.index("--agents") + 1])
    assert all("disallowedTools" not in agent for agent in agents.values())
    assert not any("mcp__aura-skill-neo" in part for part in argv)
    assert not any("/neo/" in inside for _, inside in WithSkillTool(crew_engine(), ROLES).mounts(tmp_path))


def test_the_lead_alone_works_on_an_engine_with_no_crew(tmp_path):
    engine = WithSkillTool(ClaudeCode(), {}, own=LEAD)  # one actor, no --agents: a reviewer's shape
    argv = engine.command(0.0)
    assert list(json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]) == [SERVER]
    assert "--agents" not in argv
    assert f"mcp__{SERVER}" in argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]


def test_the_stream_reports_the_leads_run_skill_call_with_no_agent_call():
    line = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "call-3", "name": f"mcp__{SERVER}__run_skill",
         "input": {"name": "implement_spec", "args": {"spec": "s"}}}]}})
    events = [event for event in ClaudeCode().parse(line) if event.kind == "skill_call"]
    assert [(e.text, e.tool_id, e.call) for e in events] == [("neo", "", "call-3")]
    assert events[0].arguments == {"name": "implement_spec", "args": {"spec": "s"}}


# ── the server's side, through a turn ──────────────────────────────────────────────────────────


def _agent(settings, monkeypatch, turn, everyone=True, installed=("implement-spec", "diagnosing-bugs", "diff-scope-review"),
           engine="claude"):
    settings = dataclasses.replace(settings, skill_tool=True, skill_tool_all=everyone, skill_match_wait=1.0)
    project = settings.vault_dir / "Aura"
    project.mkdir(parents=True, exist_ok=True)
    (project / "answer.txt").write_text("original")
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    developer.engines["claude"] = ClaudeStub()
    developer.workshop = SimpleNamespace(manager=Manager())
    agent = HolAgent(developer, Vault(settings.vault_dir, audit), audit)

    def install(self, session):
        session.skills = tuple(installed)
        return list(session.skills)

    monkeypatch.setattr(HolAgent, "_install_skills", install)
    seen = {}

    def run(engine, workspace, run_dir, prompt, budget, timeout, on_event, stop, **kwargs):
        seen["engine"], seen["run_dir"] = engine, run_dir
        on_event(EngineEvent("delegate", "Check the diff", agent="agent-smith", tool_id="t1"))
        seen["ledger_before"] = repr(agent.sessions["terminal"].ledger)
        turn(on_event, run_dir, seen)
        seen["ledger_after"] = repr(agent.sessions["terminal"].ledger)
        on_event(EngineEvent("report", "VERDICT: PASS", tool_id="t1"))
        return SimpleNamespace(exit_code=0, ok=True, result="Done.", stopped=False, timed_out=False, error="",
                               cost_usd=0.0)

    developer.container.run = run
    agent.start("terminal", "neo_session_protocol", "Work.", engine, project)
    return agent, developer, seen


@pytest.mark.usefixtures("editing_turns")
def test_the_leads_call_runs_bound_to_neos_role_and_is_recorded(settings, monkeypatch):
    arguments = {"name": "implement_spec", "args": {"spec": "UNIQUE-SPEC-TEXT"}}

    def turn(on_event, run_dir, seen):
        answer = _ask(run_dir, "neo", "a" * 32, arguments)
        on_event(EngineEvent("skill_call", "neo", tool_id="", call="c1", arguments=arguments))
        seen["answer"] = _answer(answer)

    agent, developer, seen = _agent(settings, monkeypatch, turn)
    result = agent.send("terminal", "Build the ticket.")
    session = agent.sessions["terminal"]
    assert isinstance(seen["engine"], WithSkillTool) and isinstance(base_engine(seen["engine"]), ClaudeCodeWithCrew)
    assert seen["engine"].own == LEAD
    assert seen["answer"]["ok"] and "This is a skill's output" in seen["answer"]["text"]
    run = developer.workshop.manager.runs[0]
    assert run["allowed"] == {"implement_spec", "diagnosing_bugs"} and (run["actor"], run["claimed"]) == ("Neo", "")
    assert run["workspace"] == session.work and run["container"] == "terminal"
    used = [e for e in agent.log.events(session.root.name, session.created) if e["event"] == "skill_used"]
    assert [(e["skill"], e["actor"], e["version"], e["digest"]) for e in used] == [
        ("implement_spec", "Neo", "1.4.0", "0123456789ab")]
    audited = _records(settings, "hol_skill_call")
    assert (audited[0]["actor"], audited[0]["claimed"], audited[0]["outcome"]) == ("neo", "", "ran")  # his own call
    assert "UNIQUE-SPEC-TEXT" not in json.dumps(audited)  # ruling B: no arguments in the record or the line
    assert any("Neo → skill implement_spec: exit 0" in text for text in result["output"])
    assert not any("UNIQUE-SPEC-TEXT" in text for text in result["output"])
    assert seen["ledger_before"] == seen["ledger_after"]  # condition 8: not ticket evidence
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_crew_members_call_on_the_leads_server_never_runs_as_the_lead(settings, monkeypatch):
    arguments = {"name": "implement_spec", "args": {"spec": "s"}}

    def turn(on_event, run_dir, seen):
        # Agent Smith (inside Agent call t1) reaches Neo's server: the request lands in Neo's mailbox
        on_event(EngineEvent("skill_call", "neo", tool_id="t1", call="c1", arguments=arguments))
        # and a call inside an Agent call the server never saw start is nobody's, least of all Neo's
        on_event(EngineEvent("skill_call", "neo", tool_id="t-unknown", call="c2", arguments=arguments))
        seen["answer"] = _answer(_ask(run_dir, "neo", "b" * 32, arguments))

    agent, developer, seen = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Build the ticket.")
    assert not seen["answer"]["ok"] and "no matching run_skill call by Neo" in seen["answer"]["error"]
    assert developer.workshop.manager.runs == []
    assert _records(settings, "hol_skill_call")[0]["reason"] == "unmatched"
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_call_counts_only_on_its_own_actors_server(settings, monkeypatch):
    lead = {"name": "implement_spec", "args": {"spec": "s"}}
    crew = {"name": "diff_scope_review", "args": {"diff": "d"}}

    def turn(on_event, run_dir, seen):
        # Neo's call on Agent Smith's server, and Agent Smith's on Neo's: neither is a call on its own
        # mailbox's server, so a request file with the same arguments in either mailbox runs nothing
        on_event(EngineEvent("skill_call", "agent-smith", tool_id="", call="c1", arguments=lead))
        on_event(EngineEvent("skill_call", "agent-smith", tool_id="", call="c2", arguments=crew))
        on_event(EngineEvent("skill_call", "neo", tool_id="t1", call="c3", arguments=crew))
        first = _ask(run_dir, "neo", "c" * 32, lead)
        second = _ask(run_dir, "agent-smith", "d" * 32, crew)
        seen["answers"] = [_answer(first), _answer(second)]

    agent, developer, seen = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Build the ticket.")
    assert [answer["ok"] for answer in seen["answers"]] == [False, False]
    assert developer.workshop.manager.runs == []
    assert sorted(row["reason"] for row in _records(settings, "hol_skill_call")) == ["unmatched", "unmatched"]
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_skill_outside_neos_role_is_refused(settings, monkeypatch):
    arguments = {"name": "diff_scope_review", "args": {"diff": "d"}}  # installed, and Agent Smith's, not Neo's

    def turn(on_event, run_dir, seen):
        answer = _ask(run_dir, "neo", "e" * 32, arguments)
        on_event(EngineEvent("skill_call", "neo", tool_id="", call="c1", arguments=arguments))
        seen["answer"] = _answer(answer)

    agent, developer, seen = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Check the diff.")
    assert not seen["answer"]["ok"] and developer.workshop.manager.runs == []
    assert _records(settings, "hol_skill_call")[0]["reason"] == "role"
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_the_lead_and_the_crew_share_one_turn_budget_and_one_stop(settings, monkeypatch):
    agent, _, _ = _agent(settings, monkeypatch, lambda on_event, run_dir, seen: None)
    session = agent.sessions["terminal"]
    calls, budget = skill_tool.StreamCalls(), skill_tool.TurnBudget()
    bridges = agent.skill_bridges(session, agent.skill_roles(session), calls, budget,
                                  lead=agent.skill_own(session, "Neo"))
    try:
        assert sorted(bridge.actor for bridge in bridges) == ["Agent Smith", "Neo"]
        assert all(bridge.budget is budget and bridge.calls is calls for bridge in bridges)
        assert all(bridge.session_stop is session.stop for bridge in bridges)
    finally:
        for bridge in bridges:
            bridge.stop()
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_lead_bridge_that_fails_to_start_stops_the_crews(settings, monkeypatch):
    agent, _, _ = _agent(settings, monkeypatch, lambda on_event, run_dir, seen: None)
    session = agent.sessions["terminal"]
    started, stopped = [], []

    def start(self):
        if self.actor == "Neo":
            raise OSError("the drive is full")
        started.append(self)

    monkeypatch.setattr(skill_tool.SkillBridge, "start", start)
    monkeypatch.setattr(skill_tool.SkillBridge, "stop", lambda self: stopped.append(self))
    with pytest.raises(OSError):
        agent.skill_bridges(session, agent.skill_roles(session), skill_tool.StreamCalls(), skill_tool.TurnBudget(),
                            lead=agent.skill_own(session, "Neo"))
    assert stopped == started and [bridge.actor for bridge in started] == ["Agent Smith"]
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_with_the_setting_at_on_the_lead_has_no_server_and_no_mailbox(settings, monkeypatch):
    def turn(on_event, run_dir, seen):
        seen["folders"] = sorted(path.name for path in (run_dir / SKILL_MAILBOX).iterdir())
        on_event(EngineEvent("skill_call", "neo", tool_id="", call="c1", arguments={"name": "implement_spec", "args": {}}))

    agent, developer, seen = _agent(settings, monkeypatch, turn, everyone=False)
    agent.send("terminal", "Build the ticket.")
    session = agent.sessions["terminal"]
    assert agent.skill_own(session, "Neo") == ()
    assert isinstance(seen["engine"], WithSkillTool) and seen["engine"].own is None
    assert seen["folders"] == ["agent-smith"]
    argv = seen["engine"].command(0.0)
    assert not any(SERVER in part for part in argv)
    assert developer.workshop.manager.runs == []
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_lead_with_none_of_its_roles_skills_installed_gets_nothing(settings, monkeypatch):
    def turn(on_event, run_dir, seen):
        seen["folders"] = sorted(path.name for path in (run_dir / SKILL_MAILBOX).iterdir())

    agent, _, seen = _agent(settings, monkeypatch, turn, installed=("diff-scope-review",))
    agent.send("terminal", "Check.")
    assert agent.skill_own(agent.sessions["terminal"], "Neo") == ()
    assert seen["engine"].own is None and seen["folders"] == ["agent-smith"]
    agent.stop("terminal")


def test_the_session_summary_calls_the_crews_in_turn_verdicts_advice(tmp_path):
    """The same words Aura's P2 relabelled in the commit body: what the crew said in Create's own turn
    is read from his engine's stream, which his container could have written."""
    from aura.neo_log import NeoLog

    log = NeoLog(tmp_path)
    log.record("h-1", "2026-12-24T00:00:00+00:00", "session_started", engine="claude")
    log.record("h-1", "2026-12-24T00:00:00+00:00", "neo_turn", engine="claude", verdicts={"Agent Smith": "PASS"})
    text = log.summarize("h-1", "2026-12-24T00:00:00+00:00").read_text()
    assert "- Crew in Create's turn (advisory): Agent Smith PASS." in text and "Review chain" not in text

