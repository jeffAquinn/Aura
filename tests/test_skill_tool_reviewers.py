"""R13, rollout step 2, T2: each reviewer of Aura's review pass gets run_skill in its own run when the
skill_tool setting is `all` (skills-in-containers-design.md revision 4, conditions 1, 6, 7 and 8). The
reviewer stays read-only by construction; a skill run changes no verdict and no ticket evidence."""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace

from test_create_loop import ticketed
from test_hol_agent import CheckingContainer, ClaudeStub
from test_skill_tool_wiring import Manager, _answer, _ask, _records

from aura import skill_tool
from aura.developer.container import RunOutcome
from aura.developer.engines import (
    SKILL_MAILBOX,
    ClaudeCodeReviewer,
    EngineEvent,
    WithSkillTool,
    base_engine,
)
from aura.hol_agent import HolAgent

PASS = "VERDICT: PASS\nIt does what the ticket says."
INSTALLED = ("diff-scope-review", "spec-review", "security-controls", "implement-spec")
OWN = {"agent-smith": "diff_scope_review", "agent-jones": "spec_review", "agent-brown": "security_controls"}
DIFF = {"name": "diff_scope_review", "args": {"diff": "UNIQUE-DIFF-TEXT"}}


def _reviewed(settings, monkeypatch, review, everyone=True):
    """A session with one ticket whose check passes after Neo's turn, so the review pass runs.
    `review(n, run_dir, on_event)` is reviewer n's run (0 is Agent Smith) and returns his reply."""

    class Reviewing(CheckingContainer):
        def run(self, engine, workspace, run_dir, prompt, *args, **kwargs):
            self.engines.append(engine)
            if len(self.engines) == 1:  # Neo's turn
                return super().run(engine, workspace, run_dir, prompt, *args, **kwargs)
            self.mounted.append(engine.mounts(run_dir))
            self.told.append(prompt)
            reply = review(len(self.engines) - 2, run_dir, args[2])
            return RunOutcome(exit_code=0, ok=True, result=reply or PASS)

    statuses = ["failed", "passed"]  # the check fails before Neo's turn and passes after it
    container = Reviewing(statuses)
    container.engines, container.mounted, container.told = [], [], []
    settings = dataclasses.replace(settings, skill_tool=True, skill_tool_all=everyone, skill_match_wait=1.0)

    def install(self, session):
        session.skills = INSTALLED
        return list(session.skills)

    monkeypatch.setattr(HolAgent, "_install_skills", install)
    agent, developer, ticket = ticketed(settings, list(statuses), container=container)
    developer.engines["claude"] = ClaudeStub()  # the review pass runs on Claude Code, whatever Neo's engine is
    developer.workshop = SimpleNamespace(manager=Manager())
    return agent, developer, ticket


def _servers(engine):
    argv = engine.command(0.0)
    return argv, json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]


def test_each_reviewer_gets_its_own_server_and_keeps_every_refusal(settings, monkeypatch):
    agent, developer, _ = _reviewed(settings, monkeypatch, lambda n, run_dir, on_event: PASS)
    agent.send("terminal", "Make it pass.")
    reviewers = developer.container.engines[1:]
    assert len(reviewers) == 3
    for engine, (slug, skill), mounts in zip(reviewers, OWN.items(), developer.container.mounted, strict=True):
        assert isinstance(engine, WithSkillTool) and type(base_engine(engine)) is ClaudeCodeReviewer
        argv, servers = _servers(engine)
        assert list(servers) == [f"aura-skill-{slug}"]
        assert servers[f"aura-skill-{slug}"]["env"]["AURA_SKILL_NAMES"] == skill
        assert servers[f"aura-skill-{slug}"]["env"]["AURA_SKILL_MAILBOX"] == f"/aura-skill/{slug}"
        allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
        assert sorted(allowed) == ["Glob", "Grep", "Read", f"mcp__aura-skill-{slug}"]
        refused = argv[argv.index("--disallowedTools") + 1:argv.index("--strict-mcp-config")]
        assert tuple(refused) == ClaudeCodeReviewer.REFUSED_TOOLS and "--agents" not in argv
        assert argv[argv.index("--tools") + 1] == "Read,Glob,Grep"  # the built-in tools; run_skill is MCP's
        inside = [where for _, where in mounts if where.startswith("/aura-skill/")]
        assert inside == [f"/aura-skill/{slug}/requests", f"/aura-skill/{slug}/responses:ro"]  # no one else's mailbox
    agent.stop("terminal")


def test_a_reviewers_call_runs_as_that_reviewer_on_the_ticket_under_review(settings, monkeypatch):
    seen = {}

    def review(n, run_dir, on_event):
        if n == 0:
            ledger = agent.sessions["terminal"].ledger
            seen["before"] = len(ledger.evidence)
            answer = _ask(run_dir, "agent-smith", "a" * 32, DIFF)
            on_event(EngineEvent("skill_call", "agent-smith", call="c1", arguments=DIFF))
            seen["answer"] = _answer(answer)
            seen["after"] = len(ledger.evidence)
        return PASS

    agent, developer, ticket = _reviewed(settings, monkeypatch, review)
    result = agent.send("terminal", "Make it pass.")
    session = agent.sessions["terminal"]
    assert seen["answer"]["ok"] and "This is a skill's output" in seen["answer"]["text"]
    (run,) = developer.workshop.manager.runs
    assert run["allowed"] == {"diff_scope_review"} and run["actor"] == "Agent Smith"
    assert run["ticket"] == ticket.id and run["workspace"] == session.work and run["container"] == "terminal"
    (audited,) = _records(settings, "hol_skill_call")
    assert audited["actor"] == "agent-smith" and audited["outcome"] == "ran" and audited["answered"] is True
    assert audited["claimed"] == "" and run["claimed"] == ""  # a reviewer is alone in his run: the actor is himself
    assert "UNIQUE-DIFF-TEXT" not in json.dumps(audited)  # ruling B
    line = "Agent Smith → skill diff_scope_review: exit 0"
    assert any(line in text for text in result["output"])
    assert any(line in text for _, text in session.transcript)
    used = [e for e in agent.log.events(session.root.name, session.created) if e["event"] == "skill_used"]
    assert ("diff_scope_review", "Agent Smith") in [(e["skill"], e["actor"]) for e in used]
    # condition 8: the run added no evidence, and the verdicts are the reviewers' own replies
    assert seen["before"] == seen["after"]
    assert {name: v.status for name, v in session.ledger.verdicts(session.ledger.tickets[ticket.id]).items()} == {
        "Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"}
    agent.stop("terminal")


def test_each_reviewer_has_a_budget_and_a_mailbox_of_its_own(settings, monkeypatch):
    monkeypatch.setattr(skill_tool, "CALLS_PER_TURN", 1)
    answers: dict = {0: [], 1: []}
    left: list = []
    spec = {"name": "spec_review", "args": {"spec": "s"}}

    def review(n, run_dir, on_event):
        if n == 0:
            for k in range(2):
                arguments = {"name": "diff_scope_review", "args": {"diff": f"d{k}"}}
                answer = _ask(run_dir, "agent-smith", f"{k}" * 32, arguments)
                on_event(EngineEvent("skill_call", "agent-smith", call=f"c{k}", arguments=arguments))
                answers[0].append(_answer(answer))
        if n == 1:
            box = run_dir / SKILL_MAILBOX / "agent-jones"
            left.append(sorted(p.name for folder in ("requests", "responses") for p in (box / folder).iterdir()))
            answer = _ask(run_dir, "agent-jones", "9" * 32, spec)
            on_event(EngineEvent("skill_call", "agent-jones", call="c9", arguments=spec))
            answers[1].append(_answer(answer))
            # Smith's run has ended: a request left in his mailbox reaches no one
            late = _ask(run_dir, "agent-smith", "8" * 32, DIFF)
            on_event(EngineEvent("skill_call", "agent-smith", call="c8", arguments=DIFF))
            answers[1].append(_answer(late, wait=1.6))  # longer than the match bound: a bridge still serving would refuse it
        return PASS

    agent, developer, _ = _reviewed(settings, monkeypatch, review)
    agent.send("terminal", "Make it pass.")
    assert answers[0][0]["ok"] is True and "its 1 skill calls" in answers[0][1]["error"]
    assert left == [[]]
    assert answers[1][0]["ok"] is True  # Jones starts at zero
    assert answers[1][1] is None
    assert [run["actor"] for run in developer.workshop.manager.runs] == ["Agent Smith", "Agent Jones"]
    agent.stop("terminal")


def test_a_request_runs_only_on_the_reviewers_own_call_in_his_own_stream(settings, monkeypatch):
    answers: list = []

    def review(n, run_dir, on_event):
        if n == 0:
            answers.append(_answer(_ask(run_dir, "agent-smith", "a" * 32, DIFF)))  # no call in the stream at all
            on_event(EngineEvent("skill_call", "agent-jones", call="c1", arguments=DIFF))  # another's server
            on_event(EngineEvent("skill_call", "agent-smith", tool_id="t9", call="c2", arguments=DIFF))  # a subagent's
            answers.append(_answer(_ask(run_dir, "agent-smith", "b" * 32, DIFF)))
        return PASS

    agent, developer, _ = _reviewed(settings, monkeypatch, review)
    agent.send("terminal", "Make it pass.")
    assert [answer["ok"] for answer in answers] == [False, False]
    assert all("no matching run_skill call by Agent Smith" in answer["error"] for answer in answers)
    assert developer.workshop.manager.runs == []
    assert [row["reason"] for row in _records(settings, "hol_skill_call")] == ["unmatched", "unmatched"]
    agent.stop("terminal")


def test_a_reviewer_asking_for_another_roles_skill_is_refused(settings, monkeypatch):
    answers: list = []
    spec = {"name": "spec_review", "args": {"spec": "s"}}  # installed, and Agent Jones's

    def review(n, run_dir, on_event):
        if n == 0:
            answer = _ask(run_dir, "agent-smith", "a" * 32, spec)
            on_event(EngineEvent("skill_call", "agent-smith", call="c1", arguments=spec))
            answers.append(_answer(answer))
        return PASS

    agent, developer, _ = _reviewed(settings, monkeypatch, review)
    agent.send("terminal", "Make it pass.")
    assert answers[0]["ok"] is False and developer.workshop.manager.runs == []
    assert _records(settings, "hol_skill_call")[0]["reason"] == "role"
    agent.stop("terminal")


def test_with_the_setting_at_on_the_reviewers_run_todays_command(settings, monkeypatch):
    agent, developer, _ = _reviewed(settings, monkeypatch, lambda n, run_dir, on_event: PASS, everyone=False)
    agent.send("terminal", "Make it pass.")
    reviewers = developer.container.engines[1:]
    assert len(reviewers) == 3 and all(type(engine) is ClaudeCodeReviewer for engine in reviewers)
    chosen = developer.models.apply(ClaudeCodeReviewer(), "create")
    assert reviewers[0].command(0.0) == chosen.command(0.0)
    assert not any("/aura-skill/" in where for mounts in developer.container.mounted for _, where in mounts)
    agent.stop("terminal")


def test_a_reviewer_whose_role_has_no_installed_skill_runs_todays_command(settings, monkeypatch):
    agent, developer, _ = _reviewed(settings, monkeypatch, lambda n, run_dir, on_event: PASS)

    def install(self, session):
        session.skills = ("diff-scope-review",)  # Agent Smith's only
        return list(session.skills)

    monkeypatch.setattr(HolAgent, "_install_skills", install)
    agent.send("terminal", "Make it pass.")
    smith, jones, brown = developer.container.engines[1:]
    assert isinstance(smith, WithSkillTool)
    assert type(jones) is ClaudeCodeReviewer and type(brown) is ClaudeCodeReviewer
    agent.stop("terminal")


SKILL_NOTE = ("run_skill, which runs one of your role's Aura skills ({names}) in Aura's offline skill sandbox")
COUNTS = "never evidence on its own and never your verdict"


def test_each_reviewer_is_told_what_he_has_and_how_it_counts(settings, monkeypatch):
    agent, developer, _ = _reviewed(settings, monkeypatch, lambda n, run_dir, on_event: PASS)
    agent.send("terminal", "Make it pass.")
    assert len(developer.container.told) == 3
    for prompt, skill in zip(developer.container.told, OWN.values(), strict=True):
        assert SKILL_NOTE.format(names=skill) in prompt and COUNTS in prompt
        assert "and nothing else" not in prompt and "You can't edit, run commands, delegate, or reach the web." in prompt
        assert "a PASS rests on the diff, the spec and Aura's check" in prompt
    agent.stop("terminal")


def test_a_reviewer_without_the_tool_is_told_what_he_was_before(settings, monkeypatch):
    agent, developer, _ = _reviewed(settings, monkeypatch, lambda n, run_dir, on_event: PASS, everyone=False)
    agent.send("terminal", "Make it pass.")
    for prompt in developer.container.told:
        assert "and nothing else. You can't edit, run commands, delegate, or reach the web." in prompt
        assert "run_skill" not in prompt
    agent.stop("terminal")


def test_the_prompt_names_both_tools_when_a_reviewer_has_both():
    from aura.neo_agents import review_prompt

    plain = review_prompt("Agent Smith", "spec", "diff", "evidence", {})
    sandbox = review_prompt("Agent Smith", "spec", "diff", "evidence", {}, sandbox=True)
    assert review_prompt("Agent Smith", "spec", "diff", "evidence", {}, skills=()) == plain  # nothing changes without it
    both = review_prompt("Agent Smith", "spec", "diff", "evidence", {}, sandbox=True, skills=("diff_scope_review",))
    assert "run_in_sandbox, which runs one command in a throwaway microVM" in both
    assert SKILL_NOTE.format(names="diff_scope_review") in both and COUNTS in both
    assert "Use the sandbox only to test a claim you can't settle by reading" in both
    assert "run_skill" not in sandbox and "and nothing else" not in both

