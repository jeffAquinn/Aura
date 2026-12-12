"""The loop's transition and evidence contract (workflow-loop plan W1b, Aura's amendment A2)."""

from __future__ import annotations

import json

import pytest

from aura.neo_agents import USER
from aura.neo_workflow import (
    MAX_OUTPUT,
    TICKET_MOVES,
    WorkflowError,
    WorkflowLedger,
    per_slice_stages,
    workspace_snapshot,
)


def planned(tmp_path, check="uv run pytest -q tests/test_answer.py"):
    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1")
    ledger.advance("explore", "outcome confirmed", "Trinity")
    ledger.advance("plan", "files and risks named", "Neo")
    ticket = ledger.open_ticket("answer.txt says hello", check, ["Aura/answer.txt"])
    ledger.advance("tickets", "user said go", USER)
    return ledger, ticket


def through_verify(ledger, ticket, snapshot="S1"):
    ledger.record(ticket.id, "check", "failed", "S0", command=ticket.check, cwd="/work", output="1 failed",
                  actor="Aura")
    ledger.move(ticket.id, "implement", "fails for the expected reason", "Neo")
    ledger.move(ticket.id, "verify", "slice done", "Neo")
    ledger.record(ticket.id, "check", "passed", snapshot, command=ticket.check, cwd="/work", output="1 passed",
                  actor="Aura")
    ledger.move(ticket.id, "review", "check passed", "Neo", snapshot=snapshot)


def review(ledger, ticket, verdicts, snapshot="S1"):
    for reviewer, verdict in verdicts.items():
        ledger.record(ticket.id, "verdict", verdict, snapshot, actor=reviewer)


def test_ticket_stages_follow_the_loops_per_slice_stages():
    assert per_slice_stages() == ["check_first", "implement", "verify", "review"]
    assert set(per_slice_stages()) <= set(TICKET_MOVES)


def test_one_ticket_through_the_loop_is_saved_move_by_move_with_evidence(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket)
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    ledger.move(ticket.id, "passed", "all three passed", "Trinity")
    ledger.advance("ship", "every ticket passed", "Trinity")
    ledger.advance("learn", "user allowed the files", USER)
    ledger.advance("closed", "handoff written", "Trinity")

    saved = json.loads((tmp_path / "workflow.json").read_text())
    assert saved["stage"] == "closed" and saved["tickets"][0]["stage"] == "passed"
    to_review = next(m for m in saved["moves"] if m["to_stage"] == "review")
    check = next(e for e in saved["evidence"] if e["id"] == to_review["evidence"][0])
    assert check["status"] == "passed" and check["command"] == ticket.check and check["cwd"] == "/work"
    assert check["snapshot"] == "S1" and check["check"] == ticket.check  # bound to the check and the revision


def test_moves_outside_the_contract_are_refused(tmp_path):
    ledger, ticket = planned(tmp_path)
    with pytest.raises(WorkflowError, match="can't move"):
        ledger.move(ticket.id, "review", "skip ahead", "Neo")
    with pytest.raises(WorkflowError, match="run and failed"):
        ledger.move(ticket.id, "implement", "no failing check yet", "Neo")
    with pytest.raises(WorkflowError, match="every ticket passed"):
        ledger.advance("ship", "too early", "Trinity")
    with pytest.raises(WorkflowError, match="Plan stage"):
        WorkflowLedger(tmp_path / "other.json", "h-2").open_ticket("x", "y")


def test_a_failed_or_stale_check_keeps_the_ticket_out_of_review(tmp_path):
    ledger, ticket = planned(tmp_path)
    ledger.record(ticket.id, "check", "failed", "S0", command=ticket.check, actor="Aura")
    ledger.move(ticket.id, "implement", "red", "Neo")
    ledger.move(ticket.id, "verify", "done", "Neo")
    for status in ("failed", "timed_out", "interrupted", "missing"):
        ledger.record(ticket.id, "check", status, "S1", command=ticket.check, output=status, actor="Aura")
        with pytest.raises(WorkflowError, match="pass before Review"):
            ledger.move(ticket.id, "review", "try", "Neo", snapshot="S1")
    ledger.record(ticket.id, "check", "passed", "S1", command=ticket.check, output="ok", actor="Aura")
    with pytest.raises(WorkflowError, match="changed after the check passed"):
        ledger.move(ticket.id, "review", "edited since", "Neo", snapshot="S2")  # an edit after the pass
    ledger.move(ticket.id, "implement", "recover from the failed run", "Neo")  # recovery path
    assert ledger.tickets[ticket.id].stage == "implement"


def test_a_block_sends_the_ticket_back_and_only_the_user_can_override(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket)
    review(ledger, ticket, {"Agent Smith": "BLOCK", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    with pytest.raises(WorkflowError, match="PASS from Agent Smith"):
        ledger.move(ticket.id, "passed", "two of three", "Trinity")
    with pytest.raises(WorkflowError, match="Only the user"):
        ledger.override_block(ticket.id, "it's fine", "Trinity")
    ledger.move(ticket.id, "implement", "Smith blocked", "Trinity")
    assert ledger.tickets[ticket.id].stage == "implement"
    # A fresh round: verify again, then review again on the new revision.
    ledger.move(ticket.id, "verify", "fixed", "Neo")
    ledger.record(ticket.id, "check", "passed", "S2", command=ticket.check, output="ok again", actor="Aura")
    ledger.move(ticket.id, "review", "passed again", "Neo", snapshot="S2")
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"}, snapshot="S1")
    with pytest.raises(WorkflowError, match="revision that passed Verify"):
        ledger.move(ticket.id, "passed", "verdicts on the old revision", "Trinity")
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"}, snapshot="S2")
    ledger.move(ticket.id, "passed", "fresh review passed", "Trinity")


def test_a_user_override_is_recorded(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket)
    review(ledger, ticket, {"Agent Smith": "BLOCK", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    ledger.override_block(ticket.id, "false positive: the token is a test fixture", USER)
    assert ledger.tickets[ticket.id].stage == "passed"
    assert ledger.moves[-1].actor == USER and "false positive" in ledger.moves[-1].reason


def test_restart_duplicates_and_retries(tmp_path):
    ledger, ticket = planned(tmp_path)
    first = ledger.record(ticket.id, "check", "failed", "S0", command=ticket.check, output="1 failed", actor="Aura")
    again = ledger.record(ticket.id, "check", "failed", "S0", command=ticket.check, output="1 failed", actor="Aura")
    retry = ledger.record(ticket.id, "check", "failed", "S0", command=ticket.check, output="2 failed", actor="Aura")
    assert again.id == first.id and retry.id != first.id  # a duplicate is kept once; a retry appends

    reloaded = WorkflowLedger(tmp_path / "workflow.json", "h-1")  # after a restart
    assert reloaded.state() == ledger.state()
    reloaded.move(ticket.id, "implement", "red", "Neo")
    with pytest.raises(WorkflowError, match="another workflow"):
        WorkflowLedger(tmp_path / "workflow.json", "h-other")


def test_evidence_output_is_masked_and_trimmed(tmp_path):
    ledger, ticket = planned(tmp_path)
    token = "ghp_" + "a" * 36
    item = ledger.record(ticket.id, "check", "failed", "S0", command=ticket.check, output=f"{token}\n" + "x" * 9_000, actor="Aura")
    assert token not in item.output and len(item.output) <= MAX_OUTPUT
    with pytest.raises(WorkflowError, match="verdict"):
        ledger.record(ticket.id, "verdict", "PASS", "S0", actor="Neo")  # only the review chain gives verdicts


def test_a_workspace_snapshot_changes_with_any_file(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    before = workspace_snapshot(tmp_path)
    assert workspace_snapshot(tmp_path) == before
    (tmp_path / "a.txt").write_text("b")
    assert workspace_snapshot(tmp_path) != before


@pytest.mark.parametrize("change", [
    pytest.param(lambda root: (root / "a.txt").chmod(0o755), id="file-mode"),
    pytest.param(lambda root: (root / "link").symlink_to("a.txt"), id="new-symlink"),
    pytest.param(lambda root: (root / "empty").mkdir(), id="empty-folder"),
])
def test_a_snapshot_also_changes_with_modes_links_and_empty_folders(tmp_path, change):
    """Aura's W4 review, finding 3: a chmod, a link or a folder-only change makes a pass stale."""
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "a.txt").chmod(0o644)
    before = workspace_snapshot(tmp_path)
    change(tmp_path)
    assert workspace_snapshot(tmp_path) != before


def test_a_retargeted_link_changes_the_snapshot(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")
    (tmp_path / "link").symlink_to("a.txt")
    before = workspace_snapshot(tmp_path)
    (tmp_path / "link").unlink()
    (tmp_path / "link").symlink_to("b.txt")
    assert workspace_snapshot(tmp_path) != before


def test_with_a_workspace_the_ledger_computes_every_snapshot_itself(tmp_path):
    """Aura's W4 review, finding 4: no caller-supplied snapshot can authorize Review."""
    current = {"value": "S1"}
    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1", snapshot=lambda: current["value"])
    ledger.advance("explore", "ok", "Trinity")
    ledger.advance("plan", "ok", "Neo")
    ticket = ledger.open_ticket("t", "true")
    ledger.advance("tickets", "go", USER)
    ledger.record(ticket.id, "check", "failed", "ignored", actor="Aura")
    ledger.move(ticket.id, "implement", "fails", "Neo")
    ledger.move(ticket.id, "verify", "done", "Neo")
    passed = ledger.record(ticket.id, "check", "passed", "FORGED", actor="Aura")
    assert passed.snapshot == "S1"  # the ledger's own snapshot, not the caller's
    current["value"] = "S2"  # the workspace changed after the pass
    with pytest.raises(WorkflowError, match="changed after the check passed"):
        ledger.move(ticket.id, "review", "passed", "Neo", snapshot="S1")  # a stale snapshot is ignored
    current["value"] = "S1"
    ledger.move(ticket.id, "review", "passed", "Neo")


def test_only_the_server_records_a_check(tmp_path):
    ledger, ticket = planned(tmp_path)
    with pytest.raises(WorkflowError, match="Only Aura's server"):
        ledger.record(ticket.id, "check", "failed", "S0", actor="Neo")


def test_each_saved_ticket_move_and_evidence_is_announced_once(tmp_path):
    """W3: the HOL Terminal and Neo_Logs see the same events the record saves."""
    heard: list[tuple[str, dict]] = []
    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1", listener=lambda event, row: heard.append((event, row)))
    ledger.advance("explore", "outcome confirmed", "Trinity")
    ledger.advance("plan", "files and risks named", "Neo")
    ticket = ledger.open_ticket("answer.txt says hello", "uv run pytest -q", ["Aura/answer.txt"])
    ledger.record(ticket.id, "check", "failed", "S0", command="uv run pytest -q", output="1 failed", actor="Aura")
    ledger.record(ticket.id, "check", "failed", "S0", command="uv run pytest -q", output="1 failed", actor="Aura")  # duplicate

    assert [event for event, _ in heard] == ["workflow_move", "workflow_move", "workflow_ticket", "workflow_move",
                                             "workflow_evidence"]
    assert heard[2][1]["title"] == "answer.txt says hello" and heard[3][1]["to_stage"] == "check_first"
    assert heard[4][1]["status"] == "failed" and heard[4][1]["ticket"] == ticket.id
    saved = json.loads((tmp_path / "workflow.json").read_text())
    assert heard[4][1] == saved["evidence"][0]  # the same row that was saved


def test_a_failing_listener_never_stops_the_record(tmp_path):
    def broken(event, row):
        raise RuntimeError("log disk full")

    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1", listener=broken)
    ledger.advance("explore", "outcome confirmed", "Trinity")
    assert json.loads((tmp_path / "workflow.json").read_text())["stage"] == "explore"


def test_a_forwarded_handoff_records_why_each_earlier_stage_counts_as_done(tmp_path):
    """W4b (design 3b, Aura's Q2): the user's Forward is the recorded reason for Intake, Explore and Plan."""
    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1")
    first = ledger.accept_handoff("say hello", "python3 -m unittest", ["Aura/answer.txt"])
    second = ledger.accept_handoff("say goodbye", "", [])  # a later handoff adds a ticket
    assert ledger.stage == "tickets" and first.check == "python3 -m unittest" and second.check == ""
    assert [m.to_stage for m in ledger.moves if m.subject == "h-1"] == ["explore", "plan", "tickets"]
    assert all(m.actor == USER for m in ledger.moves if m.subject == "h-1")


def test_a_handoff_after_ship_is_refused(tmp_path):
    ledger, ticket = planned(tmp_path)
    ledger.move(ticket.id, "cancelled", "dropped", "Trinity")
    ledger.open_ticket("another", "true")
    for t in list(ledger.tickets.values())[1:]:
        through_verify(ledger, t)
        review(ledger, t, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
        ledger.move(t.id, "passed", "ok", "Trinity")
    ledger.advance("ship", "every ticket passed", "Trinity")
    with pytest.raises(WorkflowError, match="past its tickets"):
        ledger.accept_handoff("late", "true", [])


def test_a_ticket_without_a_check_can_never_pass_verify(tmp_path):
    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1")
    ticket = ledger.accept_handoff("say hello", "", [])
    ledger.record(ticket.id, "check", "missing", "S0", actor="Aura")
    with pytest.raises(WorkflowError):
        ledger.move(ticket.id, "implement", "no check", "Neo")


# ── W6: Review is bound to the revision that passed Verify (R-e) ───────────────────────────────


def test_review_cannot_pass_a_revision_other_than_the_one_that_passed_verify(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket, "S1")
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    with pytest.raises(WorkflowError, match="changed after Verify"):
        ledger.move(ticket.id, "passed", "all three passed", "Aura", snapshot="S2")  # files denied since
    ledger.move(ticket.id, "implement", "the workspace changed after Verify", "Aura", snapshot="S2")
    assert ticket.stage == "implement"


def test_a_block_from_an_earlier_round_does_not_send_the_next_round_back(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket, "S1")
    review(ledger, ticket, {"Agent Smith": "BLOCK"}, "S1")
    ledger.move(ticket.id, "implement", "Smith's BLOCK", USER, snapshot="S1")
    ledger.move(ticket.id, "verify", "fixed", "Neo")
    ledger.record(ticket.id, "check", "passed", "S2", command=ticket.check, actor="Aura")
    ledger.move(ticket.id, "review", "check passed", "Aura", snapshot="S2")

    assert ledger.blocking(ticket) == [] and ledger.verdicts(ticket) == {}
    with pytest.raises(WorkflowError, match="only on a reviewer's BLOCK"):
        ledger.move(ticket.id, "implement", "old BLOCK", USER, snapshot="S2")


def test_with_a_workspace_an_override_needs_the_revision_that_passed_verify(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "answer.txt").write_text("hello")
    ledger = WorkflowLedger(tmp_path / "workflow.json", "h-1", snapshot=lambda: workspace_snapshot(work))
    ledger.advance("explore", "outcome confirmed", "Trinity")
    ledger.advance("plan", "files named", "Neo")
    ticket = ledger.open_ticket("answer.txt says hello", "true", spec="Goal: hello")
    ledger.advance("tickets", "go", USER)
    ledger.record(ticket.id, "check", "failed", actor="Aura")
    ledger.move(ticket.id, "implement", "fails", "Aura")
    ledger.move(ticket.id, "verify", "changed", "Neo")
    ledger.record(ticket.id, "check", "passed", actor="Aura")
    ledger.move(ticket.id, "review", "passed", "Aura")
    ledger.record(ticket.id, "verdict", "BLOCK", actor="Agent Smith")
    assert ticket.spec == "Goal: hello" and not ledger.revision_changed(ticket)

    (work / "answer.txt").write_text("denied")  # the user denied the file: the workspace was refreshed
    assert ledger.revision_changed(ticket)
    with pytest.raises(WorkflowError, match="changed after Verify"):
        ledger.override_block(ticket.id, "ship it anyway", USER)


def test_only_a_failed_recheck_at_ship_reopens_a_passed_ticket(tmp_path):
    """H5 (Aura's ruling, Q2): `passed` has one way out, the server's Final Integrity Check at Ship."""
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket)
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    ledger.move(ticket.id, "passed", "three PASS verdicts", "Aura", snapshot="S1")
    with pytest.raises(WorkflowError, match="Final Integrity Check"):
        ledger.move(ticket.id, "implement", "reopen without evidence", "Aura", snapshot="S1")

    item = ledger.recheck(ticket.id, "failed", "S2", command=ticket.check, cwd="/work", output="1 failed")
    assert (item.stage, item.kind, item.status, item.actor) == ("ship", "check", "failed", "Aura")
    with pytest.raises(WorkflowError, match="server"):
        ledger.move(ticket.id, "implement", "the user reopens it", USER, snapshot="S2")

    move = ledger.move(ticket.id, "implement", "Final Integrity Check failed at Ship", "Aura", snapshot="S2")

    assert ticket.stage == "implement" and move.evidence == [item.id]
    with pytest.raises(WorkflowError, match="passed ticket"):  # only a passed ticket is re-checked
        ledger.recheck(ticket.id, "failed", "S3", command=ticket.check)


def test_a_stale_failed_recheck_never_reopens_a_ticket(tmp_path):
    """H5 review: the failed re-run must be on the revision now, and after the ticket last passed."""
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket)
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    ledger.move(ticket.id, "passed", "three PASS verdicts", "Aura", snapshot="S1")
    ledger.recheck(ticket.id, "failed", "S2", command=ticket.check)
    with pytest.raises(WorkflowError, match="this revision"):  # re-run on S2, the workspace is now S3
        ledger.move(ticket.id, "implement", "Final Integrity Check failed at Ship", "Aura", snapshot="S3")
    with pytest.raises(WorkflowError, match="Unknown check status"):
        ledger.recheck(ticket.id, "PASS", "S3", command=ticket.check)


# ── The ONE's goals review (first live run, 2026-12-07): a BLOCK reopens the passed ticket ──────


def test_a_passed_ticket_reopens_on_a_goals_block_recorded_by_the_server_on_this_revision(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket, "S1")
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    ledger.move(ticket.id, "passed", "all three passed", "Aura", snapshot="S1")
    with pytest.raises(WorkflowError, match="reopens only"):
        ledger.move(ticket.id, "implement", "goals", "Aura", snapshot="S1")  # nothing on record yet

    found = ledger.goals(ticket.id, "BLOCK", "S1", output="It widens the scope: a.py:3.")

    assert (found.stage, found.kind, found.status, found.actor) == ("ship", "goals", "BLOCK", "Goals review")
    with pytest.raises(WorkflowError, match="Only the server"):
        ledger.move(ticket.id, "implement", "goals", "Neo", snapshot="S1")
    with pytest.raises(WorkflowError, match="this revision"):
        ledger.move(ticket.id, "implement", "goals", "Aura", snapshot="S2")
    move = ledger.move(ticket.id, "implement", "the goals review's BLOCK", "Aura", snapshot="S1")
    assert move.evidence == [found.id] and ticket.stage == "implement"


def test_a_goals_pass_reopens_nothing(tmp_path):
    ledger, ticket = planned(tmp_path)
    through_verify(ledger, ticket, "S1")
    review(ledger, ticket, {"Agent Smith": "PASS", "Agent Jones": "PASS", "Agent Brown": "PASS"})
    ledger.move(ticket.id, "passed", "all three passed", "Aura", snapshot="S1")
    ledger.goals(ticket.id, "PASS", "S1", output="Fits the goals.")
    with pytest.raises(WorkflowError, match="reopens only"):
        ledger.move(ticket.id, "implement", "goals", "Aura", snapshot="S1")


def test_intent_milestones_have_a_stable_reference_after_reload(settings):
    from test_neo_plan_approval import GOAL_FAILS, bound_proposal

    agent, _, s, _ = bound_proposal(settings, [GOAL_FAILS])
    card = agent.plan_view("terminal")
    agent.send = lambda *a, **kw: {"output": []}
    agent.decide_plan("terminal", card["digest"], True, card["intent"]["ack"])
    saved = WorkflowLedger(s.root / "workflow.json", s.root.name)
    assert all(move.intent["reference"] == s.intent_ref for move in saved.moves)
    agent.intent.verify_ledger(saved)
    saved.evidence[0].status = "corrupt"
    with pytest.raises(ValueError):
        agent.intent.verify_ledger(saved)
