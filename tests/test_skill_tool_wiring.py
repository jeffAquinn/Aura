"""R13 T3: the crew's run_skill on Claude Code, behind the skill_tool setting
(skills-in-containers-design.md conditions 6, 7 and 8, and Aura's ruling B)."""

from __future__ import annotations

import dataclasses
import json
import time
from types import SimpleNamespace

import pytest
from test_hol_agent import ClaudeStub, DeveloperStub

from aura.audit import AuditLog
from aura.developer.container import DevContainer
from aura.developer.engines import (
    SKILL_MAILBOX,
    ClaudeCode,
    ClaudeCodeWithCrew,
    EngineEvent,
    WithSkillTool,
    base_engine,
)
from aura.hol_agent import HolAgent
from aura.neo_agents import crew_agents
from aura.secrets import Secrets
from aura.skill_tool import CLIENT_TIMEOUT
from aura.skills import CheckedRun, SkillRefused
from aura.tools.sandbox import RunResult
from aura.tools.vault import Vault

ROLES = {"agent-smith": ("diff_scope_review",), "agent-jones": ("spec_review",)}


def crew_engine():
    return ClaudeCodeWithCrew(crew_agents(None, {"diff-scope-review", "spec-review"}))


# ── the container's side ───────────────────────────────────────────────────────────────────────


def test_each_crew_member_gets_its_own_inline_server_and_mailbox(tmp_path):
    engine = WithSkillTool(crew_engine(), ROLES)
    argv = engine.command(0.0)
    agents = json.loads(argv[argv.index("--agents") + 1])
    smith = agents["agent-smith"]["mcpServers"]
    assert list(smith[0]) == ["aura-skill-agent-smith"]
    server = smith[0]["aura-skill-agent-smith"]
    assert server["env"]["AURA_SKILL_MAILBOX"] == "/aura-skill/agent-smith"
    assert server["env"]["AURA_SKILL_NAMES"] == "diff_scope_review"
    assert list(agents["agent-jones"]["mcpServers"][0]) == ["aura-skill-agent-jones"]
    assert all("mcpServers" not in agent for slug, agent in agents.items() if slug not in ROLES)
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert "mcp__aura-skill-agent-smith" in allowed and "mcp__aura-skill-agent-jones" in allowed
    mounts = engine.mounts(tmp_path)
    assert (tmp_path / SKILL_MAILBOX / "agent-smith" / "requests", "/aura-skill/agent-smith/requests") in mounts
    assert (tmp_path / SKILL_MAILBOX / "agent-smith" / "responses", "/aura-skill/agent-smith/responses:ro") in mounts
    assert int(engine.env_values(Secrets())["MCP_TOOL_TIMEOUT"]) >= CLIENT_TIMEOUT * 1000


def test_no_agent_container_mounts_a_skill_folder_or_the_docker_socket(tmp_path, settings):
    engine = WithSkillTool(crew_engine(), ROLES)
    engine.prepare(tmp_path)
    argv = DevContainer.argv(object(), "docker", "aura-dev-x", engine, tmp_path / "work", tmp_path,
                             engine.command(0.0), proxy_ip="10.0.0.2", network="e5" * 32)
    volumes = [argv[i + 1] for i, part in enumerate(argv) if part == "-v"]
    assert not any(str(settings.skills_dir) in volume for volume in volumes)
    assert not any("docker.sock" in volume for volume in volumes)
    assert sorted(path.name for path in (tmp_path / "skill-tool").iterdir()) == ["skill_mcp.py"]


def test_the_stream_reports_a_crew_members_run_skill_call_with_its_agent_call():
    line = json.dumps({"type": "assistant", "parent_tool_use_id": "agent-1", "message": {"content": [
        {"type": "tool_use", "id": "call-9", "name": "mcp__aura-skill-agent-smith__run_skill",
         "input": {"name": "diff_scope_review", "args": {"diff": "d"}}}]}})
    events = [event for event in ClaudeCode().parse(line) if event.kind == "skill_call"]
    assert len(events) == 1
    assert (events[0].text, events[0].tool_id, events[0].call) == ("agent-smith", "agent-1", "call-9")
    assert events[0].arguments == {"name": "diff_scope_review", "args": {"diff": "d"}}
    other = line.replace("mcp__aura-skill-agent-smith__run_skill", "mcp__aura-sandbox__run_in_sandbox")
    assert not [event for event in ClaudeCode().parse(other) if event.kind == "skill_call"]


# ── the server's side, through a turn ──────────────────────────────────────────────────────────


class Manager:
    """The Workshop's manager as the bridges see it: run_checked, recording what the server bound."""

    def __init__(self):
        self.runs: list[dict] = []

    def scan(self):  # Neo's preflight reads the registry; these tests install skills themselves
        return []

    def run_checked(self, name, inputs, **bound):
        if name not in bound["allowed"]:
            raise SkillRefused("role", f"{name} isn't one of this role's skills")
        self.runs.append({"name": name, "inputs": inputs, **bound})
        return CheckedRun(name, "1.4.0", "0123456789ab", RunResult('{"findings": []}\n', "", 0, False, 0.2, "c"))


def _agent(settings, monkeypatch, turn, on=True):
    settings = dataclasses.replace(settings, skill_tool=on, skill_match_wait=1.0)
    project = settings.vault_dir / "Aura"
    project.mkdir(parents=True, exist_ok=True)
    (project / "answer.txt").write_text("original")
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    developer.engines["claude"] = ClaudeStub()
    developer.workshop = SimpleNamespace(manager=Manager())
    agent = HolAgent(developer, Vault(settings.vault_dir, audit), audit)

    def install(self, session):
        session.skills = ("diff-scope-review", "spec-review")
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
        return SimpleNamespace(exit_code=0, ok=True, result="Checked.", stopped=False, timed_out=False, error="",
                               cost_usd=0.0)

    developer.container.run = run
    agent.start("terminal", "neo_session_protocol", "Work.", "claude", project)
    return agent, developer, seen


def _ask(run_dir, slug, request_id, arguments):
    folder = run_dir / SKILL_MAILBOX / slug
    whole = folder / "requests" / f"{request_id}.tmp"  # renamed when complete, as the real tool does (skill_mcp.py)
    whole.write_text(json.dumps({"tool": "run_skill", "args": arguments}))
    whole.replace(whole.with_suffix(".json"))
    return folder / "responses" / f"{request_id}.json"


def _answer(path, wait=4.0):
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if path.is_file():
            return json.loads(path.read_text())
        time.sleep(0.05)
    return None


def _records(settings, event):
    rows = [json.loads(line) for line in settings.audit_log.read_text().splitlines() if line.strip()]
    return [row for row in rows if row.get("event") == event]


@pytest.mark.usefixtures("editing_turns")
def test_a_crew_members_call_runs_bound_to_its_role_and_is_recorded(settings, monkeypatch):
    arguments = {"name": "diff_scope_review", "args": {"diff": "UNIQUE-DIFF-TEXT"}}

    def turn(on_event, run_dir, seen):
        answer = _ask(run_dir, "agent-smith", "a" * 32, arguments)
        on_event(EngineEvent("skill_call", "agent-smith", tool_id="t1", call="c1", arguments=arguments))
        seen["answer"] = _answer(answer)

    agent, developer, seen = _agent(settings, monkeypatch, turn)
    result = agent.send("terminal", "Check the diff.")
    session = agent.sessions["terminal"]
    assert isinstance(seen["engine"], WithSkillTool) and isinstance(base_engine(seen["engine"]), ClaudeCodeWithCrew)
    assert seen["answer"]["ok"] and "This is a skill's output" in seen["answer"]["text"]
    run = developer.workshop.manager.runs[0]
    # Aura's ruling Z1 (2026-12-24): agents that share a container are one principal. The actor on
    # record is the container's own agent; the member is what the call claimed. The role's skills still
    # limit what the member may ask for.
    assert run["allowed"] == {"diff_scope_review"} and (run["actor"], run["claimed"]) == ("Neo", "Agent Smith")
    assert run["workspace"] == session.work and run["container"] == "terminal"
    used = [e for e in agent.log.events(session.root.name, session.created) if e["event"] == "skill_used"]
    assert [(e["skill"], e["actor"], e["claimed"], e["version"], e["digest"]) for e in used] == [
        ("diff_scope_review", "Neo", "Agent Smith", "1.4.0", "0123456789ab")]
    audited = _records(settings, "hol_skill_call")
    assert (audited[0]["actor"], audited[0]["claimed"], audited[0]["outcome"]) == ("neo", "agent-smith", "ran")
    assert "UNIQUE-DIFF-TEXT" not in json.dumps(audited)  # ruling B: no arguments in the record or the line
    line = "Neo's container, as Agent Smith → skill diff_scope_review: exit 0"
    assert any(line in text for text in result["output"])
    assert not any("UNIQUE-DIFF-TEXT" in text for text in result["output"])
    assert seen["ledger_before"] == seen["ledger_after"]  # condition 8: not ticket evidence
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_request_in_another_members_mailbox_is_refused_unmatched(settings, monkeypatch):
    arguments = {"name": "spec_review", "args": {"spec": "s"}}

    def turn(on_event, run_dir, seen):
        on_event(EngineEvent("skill_call", "agent-smith", tool_id="t1", call="c1", arguments=arguments))
        seen["answer"] = _answer(_ask(run_dir, "agent-jones", "b" * 32, arguments))  # Smith's call, Jones's folder

    agent, developer, seen = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Check the spec.")
    assert not seen["answer"]["ok"] and "no matching run_skill call by Agent Jones" in seen["answer"]["error"]
    assert developer.workshop.manager.runs == []
    refused = _records(settings, "hol_skill_call")[0]
    assert (refused["reason"], refused["actor"], refused["claimed"]) == ("unmatched", "neo", "agent-jones")
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_burst_of_refusals_leaves_one_count_at_the_turns_end(settings, monkeypatch):
    """Only a turn's first few refusals are shown and audited one by one; Aura's P3 (2026-12-24): the whole
    count is on record once, so a burst of forged requests still leaves a trace."""
    from aura import skill_tool

    def turn(on_event, run_dir, seen):
        paths = [_ask(run_dir, "agent-smith", f"{n:032x}", {"name": "Bad Name", "args": {}}) for n in range(8)]
        seen["answers"] = [_answer(path) for path in paths]

    agent, _, seen = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Check the diff.")
    assert all(answer is not None and not answer["ok"] for answer in seen["answers"])  # each is still answered
    assert len(_records(settings, "hol_skill_call")) == skill_tool.MAX_REFUSALS_SHOWN
    (count,) = _records(settings, "hol_skill_refusals")
    assert (count["refused"], count["shown"], count["actor"]) == (8, skill_tool.MAX_REFUSALS_SHOWN, "neo")
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_requests_still_waiting_when_the_turn_ends_are_in_the_count(settings, monkeypatch):
    """They are refused a moment after the bridges stop (each on its own thread), so the count is read
    only once none is in hand (the fix round's code review, 2026-12-24)."""
    waiting = {"name": "diff_scope_review", "args": {"diff": "d"}}  # well-formed, and no call in the stream

    def turn(on_event, run_dir, seen):
        for n in range(8):
            _ask(run_dir, "agent-smith", f"{n:032x}", waiting)
        time.sleep(0.5)  # taken in hand, each waiting for a stream call that never comes; the turn ends first

    agent, developer, _ = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Check the diff.")
    (count,) = _records(settings, "hol_skill_refusals")
    assert count["refused"] == 8 and count["actor"] == "neo"
    assert developer.workshop.manager.runs == []
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_turn_with_few_refusals_adds_no_count(settings, monkeypatch):
    def turn(on_event, run_dir, seen):
        seen["answer"] = _answer(_ask(run_dir, "agent-smith", "a" * 32, {"name": "Bad Name", "args": {}}))

    agent, _, _ = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Check the diff.")
    assert len(_records(settings, "hol_skill_call")) == 1 and not _records(settings, "hol_skill_refusals")
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_bridge_that_fails_to_start_stops_the_ones_already_started(settings, monkeypatch):
    from aura import skill_tool

    agent, _, _ = _agent(settings, monkeypatch, lambda on_event, run_dir, seen: None)
    session = agent.sessions["terminal"]
    started, stopped = [], []

    def start(self):
        if started:
            raise OSError("the drive is full")
        started.append(self)

    monkeypatch.setattr(skill_tool.SkillBridge, "start", start)
    monkeypatch.setattr(skill_tool.SkillBridge, "stop", lambda self: stopped.append(self))
    with pytest.raises(OSError):
        agent.skill_bridges(session, ROLES, skill_tool.StreamCalls(), skill_tool.TurnBudget())
    assert stopped == started and len(started) == 1
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_with_the_setting_off_the_crew_has_no_skill_tool(settings, monkeypatch):
    def turn(on_event, run_dir, seen):
        pass

    agent, _, seen = _agent(settings, monkeypatch, turn, on=False)
    agent.send("terminal", "Check the diff.")
    assert not isinstance(seen["engine"], WithSkillTool)
    assert not (seen["run_dir"] / SKILL_MAILBOX).exists()
    assert agent.skill_roles(agent.sessions["terminal"]) == {}
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_only_crew_members_whose_role_has_an_installed_skill_get_a_mailbox(settings, monkeypatch):
    def turn(on_event, run_dir, seen):
        seen["folders"] = sorted(path.name for path in (run_dir / SKILL_MAILBOX).iterdir())

    agent, _, seen = _agent(settings, monkeypatch, turn)
    agent.send("terminal", "Check.")
    roles = agent.skill_roles(agent.sessions["terminal"])
    assert roles == {"agent-smith": ("diff_scope_review",), "agent-jones": ("spec_review",)}
    assert seen["folders"] == ["agent-jones", "agent-smith"]
    agent.stop("terminal")
