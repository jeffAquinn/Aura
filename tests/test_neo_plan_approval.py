"""The plan card's approval (create-full-cycle-design.md, tickets P3 and P4).

Trinity writes a plan for one Create cycle; the server keeps its own copy and shows it for approval.
One approval, bound to the session and the plan's digest, opens every ticket from the stored text.
What the user approved is what Neo receives: nothing Trinity or the client sends later can change it."""

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest
from test_create_loop import Scripted, entries, looping
from test_hol_agent import DeveloperStub
from test_neo_plan import handoff, plan_text

from aura.audit import AuditLog
from aura.hol_agent import AUTO, PLAN_FILE, HolAgent, HolAgentError
from aura.neo_plan import digest, parse
from aura.tools.vault import Vault

EXPECTED = "No such file or directory"
GOAL_FAILS = ("failed", f"python3: can't open file 'test_wc.py': [Errno 2] {EXPECTED}")


def planning(settings, statuses=()):
    """A live session with no ticket yet, as when Trinity is asked for the plan."""
    project = settings.vault_dir / "Aura"
    project.mkdir(parents=True)
    (project / "answer.txt").write_text("original")
    settings = looping(settings, turns=0)
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    developer.container = Scripted(list(statuses))
    developer.container.statuses = list(statuses)
    agent = HolAgent(developer, Vault(settings.vault_dir, audit), audit)
    agent.start("terminal", "neo_session_protocol", "Work.", "codex", project)
    return agent, developer, agent.sessions["terminal"], settings


def proposed(settings, statuses=(), text=None):
    agent, developer, session, settings = planning(settings, statuses)
    agent.propose_plan(session, text or plan_text())
    return agent, developer, session, settings


# ── The server keeps its own copy of what Trinity wrote ──────────────────────────────────────────


def test_trinitys_plan_becomes_a_proposal_the_card_shows_whole(settings):
    agent, _, session, _ = proposed(settings)
    view = agent.neo_state("terminal")["plan"]
    assert view["state"] == "proposed" and view["digest"] == digest(parse(plan_text()), session.root.name)
    assert view["goal_check"] == "cd _scratch/wc && python3 -m unittest -q" and view["expected_failure"] == EXPECTED
    first, second = view["tickets"]
    assert (first["number"], first["title"], first["size"]) == (0, "Write the acceptance test for wc.py", "small")
    assert second["handoff"].startswith("Goal: Build wc.py") and "Non-goals: everything else" in second["handoff"]
    assert second["skills"] == ["implement_spec", "fullstack_implementer"] and second["check"] == "python3 -m unittest -q"
    assert view["estimate"] is None  # P7 builds it; until then the card says there is none
    agent.stop("terminal")


def test_a_waiting_plan_is_said_to_neo_and_not_only_shown_on_the_card(settings):
    """The user, 2026-12-09: a confirmation that waits must say so where the one who acts next is
    reading. Neo's prompt is built from the transcript, which gave no sign of a plan waiting."""
    _agent, _developer, session, _settings = proposed(settings)
    said = [text for who, text in session.transcript if who == "Aura" and "waits for the user's Approve" in text]
    assert len(said) == 1 and "None of its tickets is open" in said[0] and "plan card in ChatView" in said[0]


def test_a_reply_without_a_plan_changes_nothing_and_a_broken_plan_says_why(settings):
    agent, _, session, _ = planning(settings)
    agent.propose_plan(session, "Nothing to plan yet.\n" + handoff("one handoff alone"))
    assert "plan" not in agent.neo_state("terminal")
    agent.propose_plan(session, plan_text(expected=None))
    view = agent.neo_state("terminal")["plan"]
    assert view["state"] == "refused" and "Expected failure" in view["problem"] and view["tickets"] == []
    with pytest.raises(HolAgentError, match="no plan to approve"):
        agent.decide_plan("terminal", "0" * 64, True)
    agent.stop("terminal")


def test_a_newer_plan_replaces_the_proposal_and_the_old_digest_no_longer_approves(settings):
    agent, _, session, _ = proposed(settings)
    old = session.proposed_digest
    agent.propose_plan(session, plan_text(goal_check="true # changed"))
    assert session.proposed_digest != old
    with pytest.raises(HolAgentError, match="plan changed since the card"):
        agent.decide_plan("terminal", old, True)
    assert not session.ledger.tickets
    agent.stop("terminal")


# ── Approval ─────────────────────────────────────────────────────────────────────────────────────


def test_approve_stores_the_plan_out_of_reach_opens_every_ticket_from_it_and_starts_neo(settings):
    agent, developer, session, settings = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    plan = parse(plan_text())
    result = agent.decide_plan("terminal", session.proposed_digest, True)

    stored = json.loads((session.root / PLAN_FILE).read_text())  # beside workflow.json: no container mounts it
    assert stored["digest"] == digest(plan, session.root.name) and stored["state"] == "approved"
    assert (session.work / PLAN_FILE).exists() is False and not list(agent._run_dir(session).rglob(PLAN_FILE))
    tickets = list(session.ledger.tickets.values())
    assert [t.spec for t in tickets] == [t.handoff for t in plan.tickets]  # the stored text, word for word
    assert [t.check for t in tickets] == [t.check for t in plan.tickets]
    (row,) = entries(settings, "hol_plan_approved")
    assert (row["digest"], row["tickets"], row["belief"], row["by"]) == (stored["digest"], 2, "low", "user")
    opened = entries(settings, "hol_plan_ticket_opened")
    assert [(o["number"], o["ticket"], o["digest"]) for o in opened] == [
        (n, t.id, stored["digest"]) for n, t in enumerate(tickets)]
    assert developer.container.checks[0][1] == plan.goal_check  # the whole-goal check ran first, and failed
    started = [text for who, text in session.transcript if who == AUTO]  # Neo started, on the server's note
    assert developer.container.calls == 1 and len(started) == 1 and "approved Trinity's plan" in started[0]
    assert any("approved the plan" in line for line in result["output"])
    view = agent.neo_state("terminal")["plan"]
    assert view["state"] == "approved" and len(view["tickets"]) == 2
    with pytest.raises(HolAgentError, match="no plan to approve"):  # used up: the stored plan authorises the tickets now
        agent.decide_plan("terminal", stored["digest"], True)
    agent.stop("terminal")


@pytest.mark.parametrize("outcome, why", [
    (("passed", ""), "already passes"),
    (("failed", "sh: 1: pytest: command not found"), "for another reason"),
    (("timed_out", ""), "couldn't run"),
])
def test_a_goal_check_that_doesnt_fail_as_expected_refuses_the_plan_and_opens_nothing(settings, outcome, why):
    agent, developer, session, settings = proposed(settings, [outcome])
    with pytest.raises(HolAgentError, match=why) as refused:
        agent.decide_plan("terminal", session.proposed_digest, True)
    if outcome[1]:
        assert "command not found" in str(refused.value)  # the output is shown, so the user sees the real failure
    assert not session.ledger.tickets and not (session.root / PLAN_FILE).exists() and developer.container.calls == 0
    assert entries(settings, "hol_plan_approved") == [] and entries(settings, "hol_plan_refused")[-1]["digest"]
    assert agent.neo_state("terminal")["plan"]["state"] == "proposed"  # still there to read, or for Trinity to replace
    agent.stop("terminal")


def test_deny_is_the_default_and_drops_the_proposal(settings):
    agent, developer, session, settings = proposed(settings)
    result = agent.decide_plan("terminal", session.proposed_digest, False)
    assert "plan" not in agent.neo_state("terminal") and not session.ledger.tickets and developer.container.calls == 0
    assert entries(settings, "hol_plan_denied")[-1]["by"] == "user" and any("denied" in line for line in result["output"])
    agent.stop("terminal")


def test_no_plan_is_approved_while_a_ticket_is_open_or_files_wait(settings):
    agent, _, session, _ = proposed(settings)
    session.ledger.accept_handoff("a ticket already in work", "true", ["Aura/answer.txt"], spec="Goal: x")
    with pytest.raises(HolAgentError, match="ticket .* is still open"):
        agent.decide_plan("terminal", session.proposed_digest, True)
    agent.stop("terminal")


def test_a_plan_written_while_another_is_approved_is_not_offered(settings):
    agent, _, session, _ = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    agent.decide_plan("terminal", session.proposed_digest, True)
    agent.propose_plan(session, plan_text(goal_check="true # a second plan"))
    view = agent.neo_state("terminal")["plan"]
    assert view["state"] == "approved" and "A change to it is a handoff you forward" in view["problem"]
    agent.stop("terminal")


def test_ending_the_session_ends_the_plan_and_says_so_in_the_audit_log(settings):
    agent, _, session, settings = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    agent.decide_plan("terminal", session.proposed_digest, True)
    agent.stop("terminal")
    (row,) = entries(settings, "hol_plan_ended")
    assert row["reason"] == "the session ended" and row["digest"] == session.plan_digest


def test_a_stored_plan_that_was_changed_on_disk_is_never_reopened(settings):
    """The record is read strictly: a plan whose digest no longer matches its text is refused."""
    agent, _, session, _ = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    agent.decide_plan("terminal", session.proposed_digest, True)
    path = session.root / PLAN_FILE
    stored = json.loads(path.read_text())
    stored["plan"]["tickets"][1]["handoff"] += "\nScope: everything"
    path.write_text(json.dumps(stored))
    with pytest.raises(HolAgentError, match="doesn't match its digest"):
        agent.stored_plan(session)
    agent.stop("terminal")


# ── Only the user approves a plan ────────────────────────────────────────────────────────────────


def test_neo_cant_approve_a_plan_through_the_aura_app(settings, monkeypatch):
    from test_neo_belief import _launch_client

    from aura.hol import BUILTIN_NAME

    client, auth = _launch_client(settings, monkeypatch)
    snapshot = client.get("/v1/hol", headers=auth).json()["snapshot"]
    started = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": snapshot, "engine": "claude",
                                                                 "belief": "the_one"}, headers=auth).json()
    terminal = started["terminal"]["id"]
    body = {"digest": "0" * 64, "approve": True}
    as_neo = client.post(f"/v1/hol/terminals/{terminal}/plan", json=body, headers={**auth, "x-aura-actor": "neo"})
    assert as_neo.status_code == 403 and "Aura's core" in as_neo.text
    clarify = client.post(f"/v1/hol/terminals/{terminal}/plan/clarify",
                          json={"session": "h-test", "revision": 1, "ack": "a"*64, "answer": "new goal"},
                          headers={**auth, "x-aura-actor": "neo"})
    assert clarify.status_code == 403
    as_user = client.post(f"/v1/hol/terminals/{terminal}/plan", json=body, headers=auth)
    assert as_user.status_code == 409 and "no plan to approve" in as_user.text  # the route exists, for the user
    assert client.post(f"/v1/hol/terminals/{terminal}/plan", json={"digest": "short", "approve": True},
                       headers=auth).status_code == 422
    client.post(f"/v1/hol/terminals/{terminal}/stop", json={}, headers=auth)


def test_the_loops_own_limits_are_stored_with_the_approval(settings):
    agent, _, session, settings = proposed(dataclasses.replace(settings), [GOAL_FAILS, ("failed", ""), ("passed", "")])
    agent.decide_plan("terminal", session.proposed_digest, True)
    stored = json.loads((session.root / PLAN_FILE).read_text())
    assert set(stored["limits"]) == {"turns", "minutes"} and stored["limits"] == agent.neo_state("terminal")["plan"]["limits"]
    agent.stop("terminal")


# ── From Trinity's turn to the card ──────────────────────────────────────────────────────────────


def test_a_plan_in_trinitys_reply_is_kept_by_the_server_and_served_to_the_card(settings, monkeypatch):
    from test_neo_belief import _launch_client

    from aura.brain import Text
    from aura.hol import BUILTIN_NAME
    from aura.trinity_agent import TrinityAgent

    monkeypatch.setattr(TrinityAgent, "turn", lambda self, text, engine, cancel, **kwargs: iter([Text(plan_text())]))
    client, auth = _launch_client(settings, monkeypatch)
    snapshot = client.get("/v1/hol", headers=auth).json()["snapshot"]
    terminal = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": snapshot, "engine": "claude"},
                           headers=auth).json()["terminal"]["id"]
    asked = client.post("/v1/chat", json={"text": "Plan it.", "developer": "codex", "trinity": True}, headers=auth)
    assert asked.status_code == 200
    view = client.get(f"/v1/hol/terminals/{terminal}/plan", headers=auth).json()["plan"]
    assert view["state"] == "proposed" and len(view["tickets"]) == 2 and len(view["digest"]) == 64
    client.post(f"/v1/hol/terminals/{terminal}/stop", json={}, headers=auth)


def test_the_card_polls_the_plan_and_gets_nothing_when_there_is_none(settings, monkeypatch):
    from test_neo_belief import _launch_client

    from aura.hol import BUILTIN_NAME

    client, auth = _launch_client(settings, monkeypatch)
    snapshot = client.get("/v1/hol", headers=auth).json()["snapshot"]
    terminal = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": snapshot, "engine": "claude"},
                           headers=auth).json()["terminal"]["id"]
    assert client.get(f"/v1/hol/terminals/{terminal}/plan", headers=auth).json() == {"plan": None}
    assert client.get("/v1/hol/terminals/nope/plan", headers=auth).status_code == 404
    client.post(f"/v1/hol/terminals/{terminal}/stop", json={}, headers=auth)


# ── Code review of the plan card (2026-12-08) ────────────────────────────────────────────────────


def test_neo_is_given_the_tickets_whole_handoff_not_only_its_title_and_check(settings):
    agent, developer, session, _ = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    run, prompts = developer.container.run, []

    def recording(engine, workspace, run_dir, prompt, *args, **kwargs):
        prompts.append(prompt)
        return run(engine, workspace, run_dir, prompt, *args, **kwargs)

    developer.container.run = recording
    agent.decide_plan("terminal", session.proposed_digest, True)
    assert "Non-goals: everything else" in prompts[0] and "Acceptance: the check passes" in prompts[0]
    assert "Write the acceptance test for wc.py" in prompts[0] and "Build wc.py" not in prompts[0].split("The handoff for")[1]
    agent.stop("terminal")


def test_when_neo_cant_start_after_an_approval_the_user_is_told_what_was_opened_and_why(settings):
    agent, developer, session, _ = proposed(settings, [GOAL_FAILS])
    developer.running = lambda: True  # the Developer is busy with another job when Neo's turn would start
    result = agent.decide_plan("terminal", session.proposed_digest, True)
    assert any("approved the plan" in line for line in result["output"])
    assert any("Neo didn't start" in line and "Send him a message" in line for line in result["output"])
    assert session.plan_state == "approved" and len(session.ledger.tickets) == 2
    agent.stop("terminal")


def test_a_second_approval_while_the_first_runs_its_check_is_refused(settings):
    agent, developer, session, _ = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    check, second = developer.container.run_check, []

    def approving_again(workspace, command, timeout, stop):
        if not second:  # during the first approval's whole-goal check
            try:
                agent.decide_plan("terminal", session.proposed_digest, True)
            except HolAgentError as error:
                second.append(str(error))
        return check(workspace, command, timeout, stop)

    developer.container.run_check = approving_again
    agent.decide_plan("terminal", session.proposed_digest, True)
    assert second and "busy" in second[0] and len(session.ledger.tickets) == 2  # each ticket opened once
    agent.stop("terminal")


def test_a_plan_ends_when_its_cycle_shipped_so_the_next_plan_is_offered(settings):
    agent, _, session, settings = proposed(settings, [GOAL_FAILS, ("failed", ""), ("passed", "")])
    agent.decide_plan("terminal", session.proposed_digest, True)
    session.ledger.stage = "learn"  # as after the cycle's one Ship
    agent.propose_plan(session, plan_text(goal_check="true # the next cycle"))
    view = agent.neo_state("terminal")["plan"]
    assert view["state"] == "proposed" and view["problem"] == ""
    assert entries(settings, "hol_plan_ended")[-1]["reason"] == "its workflow shipped"
    agent.stop("terminal")


def test_an_old_refusal_goes_when_trinity_moves_on_without_a_plan(settings):
    agent, _, session, _ = planning(settings)
    agent.propose_plan(session, plan_text(expected=None))
    assert agent.plan_view("terminal")["state"] == "refused"
    agent.propose_plan(session, "What should done mean for this goal?")
    assert agent.plan_view("terminal") is None
    agent.stop("terminal")


def test_intent_card_requires_selected_skill_and_visible_acknowledgement(settings):
    from aura.neo_agents import STAGE_BY_KEY, TEAM_SKILLS

    assert "resolve_why" in TEAM_SKILLS and "resolve_why" in STAGE_BY_KEY["intake"].skills
    agent, _, session, _ = bound_proposal(settings)
    card = agent.plan_view("terminal")
    assert "edits are traceable" in card["intent"]["summary"]
    with pytest.raises(HolAgentError):
        agent.decide_plan("terminal", card["digest"], True)
    assert not session.ledger.tickets
    agent.decide_plan("terminal", card["digest"], False)
    assert not session.proposed


def bound_proposal(settings, statuses=()):
    from types import SimpleNamespace

    from aura.neo_blueprints import Blueprint

    agent, dev, s, config = planning(dataclasses.replace(settings, intent_mode="enforce"), statuses)
    s.blueprint = Blueprint("Build", "Build wc so that edits are traceable", [],
                            ["resolve_why", "acceptance_check", "implement_spec", "fullstack_implementer"])

    def run_json(name, args):
        assert name == "resolve_why"
        res = json.loads((Path(__file__).parent / "fixtures/intent/read.json").read_text())
        trace = json.loads(args["trace_log"])
        res.update(Trace_ID=trace["Trace_ID"], revision=trace["revision"])
        res["Nested_Whys"][0]["text"] = res["Resolution_Matrix"][0]["proof"] = "Build wc"
        return res

    dev.workshop = SimpleNamespace(manager=SimpleNamespace(run_json=run_json, loaded=lambda: [
        SimpleNamespace(name=n, loaded=True, manifest={}) for n in s.blueprint.skills]))
    dev.workshop.manager.scan = dev.workshop.manager.loaded
    agent.propose_plan(s, plan_text())
    return agent, dev, s, config


def test_intent_binding_survives_readback_and_rejects_ticket_edit(settings):
    agent, _, session, _ = bound_proposal(settings, [GOAL_FAILS])
    card = agent.plan_view("terminal")
    agent.send = lambda *a, **kw: {"output": []}
    agent.decide_plan("terminal", card["digest"], True, card["intent"]["ack"])
    assert agent.stored_plan(session) == session.plan
    saved = json.loads((session.root / PLAN_FILE).read_text())
    ledger = agent._ledger(session.root, session.created, lambda: session.work)
    ticket = next(iter(ledger.tickets.values()))
    assert ledger.intent["reference"] == saved["intent"]["reference"]
    assert ticket.intent["plan"] == card["digest"]
    assert ledger.evidence[0].intent["plan"] == card["digest"]
    agent.intent.verify_ledger(ledger)
    ticket.spec += "Changed"
    with pytest.raises(ValueError):
        agent.intent.verify_ledger(ledger)
    saved["session"] = "other"
    (session.root / PLAN_FILE).write_text(json.dumps(saved))
    with pytest.raises(HolAgentError):
        agent.stored_plan(session)


@pytest.mark.parametrize("change", ["snapshot", "skill", "handoff", "clarification"])
def test_intent_changes_while_check_runs_open_no_tickets(settings, change):
    agent, dev, s, _ = bound_proposal(settings, [GOAL_FAILS])
    card = agent.plan_view("terminal")
    view = card["intent"]
    check = dev.container.run_check

    def changing(*args):
        if change == "snapshot":
            (s.work / "Aura" / "answer.txt").write_text("replaced")
        elif change == "skill":
            dev.workshop.manager.loaded = list
        elif change == "handoff":
            s.proposed.tickets[0].scope.append("elsewhere/")
        else:
            agent.clarify_plan("terminal", view["session"], view["revision"], view["ack"], s.blueprint.goal)
        return check(*args)

    dev.container.run_check = changing
    with pytest.raises(HolAgentError):
        agent.decide_plan("terminal", card["digest"], True, view["ack"])
    assert not s.ledger.tickets


def test_intent_clarification_and_unselected_skill(settings):
    agent, _, s, _ = bound_proposal(settings)
    card = agent.plan_view("terminal")
    view = card["intent"]
    for session, revision in [("foreign", 1), (s.root.name, 2)]:
        with pytest.raises(HolAgentError):
            agent.clarify_plan("terminal", session, revision, view["ack"], s.blueprint.goal)
    agent.clarify_plan("terminal", s.root.name, 1, view["ack"], s.blueprint.goal)
    with pytest.raises(HolAgentError):
        agent.decide_plan("terminal", card["digest"], True, view["ack"])
    s.blueprint.skills.remove("resolve_why")
    agent.propose_plan(s, plan_text())
    assert not s.proposed and "Select Resolve Why" in s.plan_problem


# ── P8: Abandon goal, the user's way out of an approved plan ─────────────────────────────────────


def approved(settings, statuses=(("failed", ""), ("passed", ""))):
    """A plan the user approved, with Neo's first turn done and its file waiting for an answer."""
    agent, developer, session, settings = proposed(settings, [GOAL_FAILS, *statuses])
    agent.decide_plan("terminal", session.proposed_digest, True)
    assert [c.path for c in session.pending] == ["Aura/answer.txt"]
    return agent, developer, session, settings


def shown(agent):
    asked = agent.goal_to_abandon("terminal")
    return asked["digest"], asked["files"], asked["workspace"]


def full(*_):
    raise OSError(28, "No space left on device")


def test_abandon_drops_the_goals_files_cancels_its_tickets_and_ends_the_plan(settings):
    agent, _, session, settings = approved(settings)
    record, tickets = session.ledger.id, list(session.ledger.tickets)
    notes = agent._run_dir(session) / "notes"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "notes.md").write_text("answer.txt is done")
    digest_, files, seen = shown(agent)
    assert agent.plan_view("terminal")["can_abandon"] is True

    result = agent.abandon_goal("terminal", digest_, files, seen)

    assert result["changes"] == [] and session.pending == [] and not session.held and not session.user_files
    answer = settings.vault_dir / "Aura" / "answer.txt"
    assert answer.read_text() == "original" and (session.work / "Aura" / "answer.txt").read_text() == "original"
    assert session.plan_state == "ended" and agent.plan_view("terminal") is None and not notes.joinpath("notes.md").exists()
    assert entries(settings, "hol_plan_ended")[-1]["reason"] == "the user abandoned the goal"
    (row,) = entries(settings, "hol_goal_abandoned")
    assert (row["digest"], row["files"], row["cancelled"], row["by"]) == (digest_, 1, tickets, "user")
    old = json.loads((session.root / "workflow-1.json").read_text())  # the record is kept, not deleted
    assert old["id"] == record and {t["stage"] for t in old["tickets"]} == {"cancelled"}
    assert any(e["status"] == "abandoned" and "Aura/answer.txt" in e["output"] for e in old["evidence"])
    assert session.ledger.id != record and not session.ledger.tickets  # the next goal starts on a clean record
    assert "abandoned" in result["output"][0] and result["output"][0] in [text for _, text in session.transcript]
    agent.stop("terminal")


def test_after_abandon_the_next_plan_is_offered_and_can_be_approved(settings):
    agent, developer, session, settings = approved(settings)
    agent.propose_plan(session, plan_text(goal_check="true # too early"))
    assert "isn't offered" in session.plan_problem
    agent.abandon_goal("terminal", *shown(agent))
    assert agent.plan_view("terminal") is None  # the old refusal goes with the plan it was about
    agent.propose_plan(session, plan_text(goal_check="cd _scratch/wc && python3 -m unittest -q second"))
    developer.container.statuses = [GOAL_FAILS, ("failed", ""), ("passed", "")]
    agent.decide_plan("terminal", session.proposed_digest, True)
    assert session.plan_state == "approved" and len(session.ledger.tickets) == 2
    agent.stop("terminal")


def test_after_abandon_a_bound_intent_takes_a_new_plan(settings):
    agent, developer, session, _ = bound_proposal(settings, [GOAL_FAILS])
    agent.send = lambda *a, **kw: {"output": [], "changes": []}
    card = agent.plan_view("terminal")
    agent.decide_plan("terminal", card["digest"], True, card["intent"]["ack"])
    agent.abandon_goal("terminal", *shown(agent))
    assert session.binding is None and session.ledger.intent is None
    agent.propose_plan(session, plan_text())
    again = agent.plan_view("terminal")
    developer.container.statuses = [GOAL_FAILS]
    agent.decide_plan("terminal", again["digest"], True, again["intent"]["ack"])
    assert session.plan_state == "approved" and len(session.ledger.tickets) == 2
    agent.stop("terminal")


def test_abandon_keeps_what_the_user_already_allowed(settings):
    agent, _, session, settings = approved(settings)
    agent.decide("terminal", [True], override="A trial before Review.")
    answer = settings.vault_dir / "Aura" / "answer.txt"
    assert answer.read_text() == "edit 1"
    agent.abandon_goal("terminal", *shown(agent))
    assert answer.read_text() == "edit 1" and (session.work / "Aura" / "answer.txt").read_text() == "edit 1"
    agent.stop("terminal")


@pytest.mark.parametrize("case, why", [
    ("another plan", "plan changed"), ("other files", "files changed"), ("new contents", "files changed"), ("working", "when the turn ends"),
    ("deciding", "when the turn ends"), ("holding", "when the turn ends"), ("busy", "busy"),
    ("answering", "still being applied"),
    ("shipped", "already shipped"), ("no plan", "no approved plan"),
])
def test_abandon_is_refused_and_changes_nothing_when(settings, case, why):
    agent, developer, session, settings = approved(settings)
    digest_, files, seen = shown(agent)
    if case == "another plan":
        digest_ = "0" * 64
    elif case == "other files":
        files = []
    elif case == "new contents":  # the same name, other work in it (Aura's P8 review, finding 2)
        (session.work / "Aura" / "answer.txt").write_text("edit 2, never shown")
    elif case == "busy":
        developer._busy.acquire()
    elif case == "shipped":
        session.ledger.stage = "learn"
    elif case == "no plan":
        session.plan_state = "ended"
    else:
        setattr(session, {"deciding": "deciding_plan", "answering": "deciding"}.get(case, case), True)
    work, state = session.work, session.plan_state
    with pytest.raises(HolAgentError, match=why):
        agent.abandon_goal("terminal", digest_, files, seen)
    assert session.work == work and len(session.pending) == 1 and session.plan_state == state
    assert entries(settings, "hol_goal_abandoned") == []
    if case == "busy":
        developer._busy.release()
    session.working = session.deciding_plan = session.holding = session.deciding = False
    agent.stop("terminal")


def test_abandon_changes_nothing_when_a_fresh_copy_cant_be_made(settings, monkeypatch):
    agent, developer, session, settings = approved(settings)
    with monkeypatch.context() as broken:
        broken.setattr(agent, "_prepare", full)
        with pytest.raises(HolAgentError, match="Nothing was abandoned"):
            agent.abandon_goal("terminal", *shown(agent))
    assert session.plan_state == "approved" and len(session.pending) == 1
    assert (session.work / "Aura" / "answer.txt").read_text() == "edit 1"
    agent.abandon_goal("terminal", *shown(agent))  # and it can be pressed again
    assert session.plan_state == "ended" and developer._busy.acquire(blocking=False)
    developer._busy.release()
    agent.stop("terminal")


@pytest.mark.parametrize("step", ["moving the record", "writing it", "keeping it", "its anchor", "its anchor, on a full disk"])
def test_abandon_leaves_the_goal_as_it_was_when_its_record_cant_be_saved(settings, monkeypatch, step):
    """Aura's P8 review, finding 3: the cancelled tickets and the kept record are one step, or nothing."""
    agent, _, session, settings = approved(settings)
    live, record = session.root / "workflow.json", agent.audit.record
    starts = session.root / "starts"
    tickets = list(session.ledger.tickets)

    def goal():
        return (session.ledger.state(), live.read_bytes(), sorted(p.name for p in session.root.iterdir()),
                sorted(p.name for p in starts.rglob("*")))

    before = goal()
    assert before[3]  # Create's starting point, which the open ticket is compared with
    with monkeypatch.context() as broken:
        if step == "writing it":
            broken.setattr("pathlib.Path.write_bytes", lambda self, data, real=Path.write_bytes:
                           full() if self.name.startswith("workflow") else real(self, data))
        elif step == "keeping it":
            broken.setattr("pathlib.Path.replace", lambda self, to, real=Path.replace:
                           full() if self.name == "workflow-1.tmp" else real(self, to))
        elif step == "its anchor":
            broken.setattr(agent.audit, "record", lambda event, **kw: full() if event == "ledger_anchor" else record(event, **kw))
        elif step == "its anchor, on a full disk":  # nothing more can be written, so undoing it can't write either
            def anchor(event, **kw):
                if event != "ledger_anchor":
                    return record(event, **kw)
                broken.setattr("pathlib.Path.write_bytes", full)
                full()

            broken.setattr(agent.audit, "record", anchor)
        else:
            broken.setattr("pathlib.Path.replace", lambda self, to, real=Path.replace:
                           full() if self == live else real(self, to))
        with pytest.raises(HolAgentError, match="Nothing was abandoned"):
            agent.abandon_goal("terminal", *shown(agent))
    assert goal() == before
    assert session.plan_state == "approved" and len(session.pending) == 1
    assert entries(settings, "hol_goal_abandoned") == entries(settings, "hol_plan_ended") == []
    # the audit chain still vouches for the record the goal goes on with
    assert entries(settings, "ledger_anchor")[-1]["sha256"] == hashlib.sha256(live.read_bytes()).hexdigest()
    agent.abandon_goal("terminal", *shown(agent))
    assert session.plan_state == "ended" and not session.ledger.tickets and not starts.exists() and not live.exists()
    assert entries(settings, "hol_goal_abandoned")[-1]["cancelled"] == tickets
    agent.stop("terminal")


def test_abandon_never_loses_the_record_when_undoing_fails_too(settings, monkeypatch):
    """Aura's P8 review, round 3: the anchor fails, and then the old record can't be renamed back."""
    agent, _, session, settings = approved(settings)
    live, record = session.root / "workflow.json", agent.audit.record
    text, state, tickets = live.read_bytes(), session.ledger.state(), list(session.ledger.tickets)
    with monkeypatch.context() as broken:
        broken.setattr(agent.audit, "record", lambda event, **kw: full() if event == "ledger_anchor" else record(event, **kw))
        broken.setattr("pathlib.Path.replace", lambda self, to, real=Path.replace:
                       full() if self.name == "workflow.before" else real(self, to))
        for _ in range(2):  # pressing it again doesn't lose it either
            with pytest.raises(HolAgentError, match="Nothing was abandoned"):
                agent.abandon_goal("terminal", *shown(agent))
            assert (session.root / "workflow.before").read_bytes() == text  # the one copy left is kept
            assert not list(session.root.glob("workflow*.json"))  # and no record says the goal was cancelled
            assert session.ledger.state() == state and session.plan_state == "approved"
    agent.abandon_goal("terminal", *shown(agent))
    assert session.plan_state == "ended" and not (session.root / "workflow.before").exists()
    assert entries(settings, "hol_goal_abandoned")[-1]["cancelled"] == tickets
    agent.stop("terminal")


@pytest.mark.parametrize("moment", ["before its record is written", "once it is written"])
def test_abandon_cut_off_partway_leaves_one_record_the_audit_chain_vouches_for(settings, monkeypatch, moment):
    """Aura killed while the goal is abandoned: two records with one id would fail the integrity check for good."""
    agent, _, session, settings = approved(settings)
    record = agent.audit.record

    class Killed(BaseException):
        pass

    def killed(self, data, real=Path.write_bytes):
        if self.name.startswith("workflow"):
            raise Killed
        return real(self, data)

    def anchored(event, **kw):
        record(event, **kw)
        if event == "ledger_anchor":
            raise Killed

    with monkeypatch.context() as broken:
        if moment == "once it is written":
            broken.setattr(agent.audit, "record", anchored)
        else:
            broken.setattr("pathlib.Path.write_bytes", killed)
        with pytest.raises(Killed):
            agent.abandon_goal("terminal", *shown(agent))
    (left,) = session.root.glob("workflow*.json")
    assert entries(settings, "ledger_anchor")[-1]["sha256"] == hashlib.sha256(left.read_bytes()).hexdigest()


def test_abandon_waits_for_an_allow_that_is_still_being_applied(settings, monkeypatch):
    agent, _, _, settings = approved(settings)
    asked, refusals, ship = shown(agent), [], agent._ship

    def shipping(*args, **kwargs):  # the Final Integrity Check can take minutes
        assert agent.plan_view("terminal")["can_abandon"] is False
        for answer in (lambda: agent.abandon_goal("terminal", *asked), lambda: agent.decide("terminal", [False])):
            with pytest.raises(HolAgentError, match="still being applied") as refused:
                answer()
            refusals.append(refused.value)
        return ship(*args, **kwargs)

    monkeypatch.setattr(agent, "_ship", shipping)
    agent.decide("terminal", [True], override="A trial before Review.")
    assert len(refusals) == 2 and (settings.vault_dir / "Aura" / "answer.txt").read_text() == "edit 1"
    assert agent.plan_view("terminal")["can_abandon"] is True
    agent.stop("terminal")


def test_abandon_names_the_files_a_failed_turn_left(settings):
    agent, developer, session, settings = proposed(settings, [GOAL_FAILS, ("failed", "")])

    def dies(engine, workspace, *args, **kwargs):
        (workspace / "Aura" / "new.txt").write_text("half done")
        raise HolAgentError("The turn timed out.")

    developer.container.run = dies
    agent.decide_plan("terminal", session.proposed_digest, True)
    assert session.pending == [] and session.plan_state == "approved"  # nobody was shown the file
    with pytest.raises(HolAgentError, match="files changed"):
        agent.abandon_goal("terminal", session.plan_digest, [], shown(agent)[2])
    assert (session.work / "Aura" / "new.txt").exists()
    assert shown(agent)[1] == ["Aura/new.txt"]
    agent.abandon_goal("terminal", *shown(agent))
    assert entries(settings, "hol_goal_abandoned")[-1]["files"] == 1
    agent.stop("terminal")


def test_abandon_keeps_the_files_stop_kept_meanwhile(settings, monkeypatch):
    agent, _, session, settings = approved(settings)
    asked, prepare = shown(agent), agent._prepare

    def stopped_meanwhile(*args):
        made = prepare(*args)
        agent.stop("terminal")
        return made

    monkeypatch.setattr(agent, "_prepare", stopped_meanwhile)
    with pytest.raises(HolAgentError, match="The session was stopped"):
        agent.abandon_goal("terminal", *asked)
    assert (session.work / "Aura" / "answer.txt").read_text() == "edit 1"
    assert [path.name for path in session.root.glob("work*") if path.is_dir()] == [session.work.name]
    assert entries(settings, "hol_goal_abandoned") == []


def test_after_abandon_on_a_full_disk_the_next_files_are_the_ones_kept(settings, monkeypatch):
    agent, _, session, _ = approved(settings)
    old = session.work
    with monkeypatch.context() as broken:
        broken.setattr(agent, "_save_record", full)  # the session's own record, after the goal is gone
        agent.abandon_goal("terminal", *shown(agent))
    assert session.plan_state == "ended" and not old.exists()
    (session.work / "Aura" / "next.txt").write_text("the next goal's")
    agent.stop("terminal")
    _, copy, work = agent._load_kept(session.root.name)
    assert work == session.work and (work / "Aura" / "next.txt").exists() and copy.files == session.copy.files


def test_abandon_is_done_once_its_record_is_saved_even_if_the_audit_log_fails(settings, monkeypatch):
    agent, _, session, _ = approved(settings)
    asked, record = shown(agent), agent.audit.record
    with monkeypatch.context() as broken:
        broken.setattr(agent.audit, "record", lambda event, **kw: full() if event == "hol_plan_ended" else record(event, **kw))
        with pytest.raises(OSError):
            agent.abandon_goal("terminal", *asked)
    assert session.plan_state == "ended" and session.pending == [] and not session.ledger.tickets  # all of it
    assert (session.work / "Aura" / "answer.txt").read_text() == "original" and not session.working
    agent.stop("terminal")


def test_after_abandon_trinity_finds_the_skills(settings, monkeypatch):
    agent, _, session, _ = approved(settings)
    installed = []
    monkeypatch.setattr(agent, "_install_skills", lambda s: installed.append(s.work))
    agent.abandon_goal("terminal", *shown(agent))
    assert installed == [session.work]  # in the new copy, before she is asked to plan
    agent.stop("terminal")


def test_abandon_never_meets_files_held_before_the_plan(settings):
    """Aura's rule: only this goal's files are dropped. A plan is approved with no file waiting, held
    or not, so every file that waits under it is the goal's."""
    agent, developer, session, _ = approved(settings)
    agent._end_plan(session, "a test")
    for ticket in session.ledger.tickets.values():
        ticket.stage = "cancelled"
    session.held = True
    agent.propose_plan(session, plan_text())
    developer.container.statuses = [GOAL_FAILS, ("failed", ""), ("passed", "")]
    with pytest.raises(HolAgentError, match="Allow or Deny the pending file changes"):
        agent.decide_plan("terminal", session.proposed_digest, True)
    agent.stop("terminal")


def test_neo_cant_abandon_a_goal_through_the_aura_app(settings, monkeypatch):
    from test_neo_belief import _launch_client

    from aura.hol import BUILTIN_NAME

    client, auth = _launch_client(settings, monkeypatch)
    snapshot = client.get("/v1/hol", headers=auth).json()["snapshot"]
    terminal = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": snapshot, "engine": "claude",
                                                                  "belief": "the_one"}, headers=auth).json()["terminal"]["id"]
    url, body = f"/v1/hol/terminals/{terminal}/plan/abandon", {"digest": "0" * 64, "files": [], "workspace": "0" * 64}
    as_neo = client.post(url, json=body, headers={**auth, "x-aura-actor": "neo"})
    assert as_neo.status_code == 403 and "Aura's core" in as_neo.text
    as_user = client.post(url, json=body, headers=auth)
    assert as_user.status_code == 409 and "no approved plan" in as_user.text
    assert client.post(url, json={**body, "digest": "short"}, headers=auth).status_code == 422
    for seen in ("files", "workspace"):  # what the user was shown is required
        assert client.post(url, json={k: v for k, v in body.items() if k != seen}, headers=auth).status_code == 422
    client.post(f"/v1/hol/terminals/{terminal}/stop", json={}, headers=auth)
