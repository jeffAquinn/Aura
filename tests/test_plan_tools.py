"""T4 of docs/orchestration.md: make_plan, plan_status and finish_step in real (scripted) turns."""

import json

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, ToolMessage

from aura.brain import ApprovalNeeded

NOTE = [{"does": "Find notes on the topic", "tool": "search_vault", "done_when": "matches listed"},
        {"does": "Draft the note", "tool": "think", "after": [1], "done_when": "a draft"},
        {"does": "Save it", "tool": "write_file", "after": [2], "done_when": "the note is written"}]


def plan_call(steps=NOTE, goal="Write a note on tides"):
    return call("make_plan", goal=goal, steps=steps)


def results(aura, name):
    messages = aura._agent.get_state(aura._config).values["messages"]
    return [str(m.content) for m in messages if isinstance(m, ToolMessage) and m.name == name]


def test_an_invalid_plan_gets_no_card_and_comes_back_with_every_reason(settings):
    bad = [{"does": "Fly", "tool": "teleport", "done_when": "there"}, {"does": "", "tool": "think", "done_when": "x"}]
    aura, _ = make_aura(settings, tool_turn(plan_call(bad)), AIMessage("I'll fix it."))
    events = list(aura.stream("Make a plan for the tides note."))
    assert not any(isinstance(e, ApprovalNeeded) for e in events)
    (answer,) = results(aura, "make_plan")
    assert answer.startswith("Plan not valid: ") and "no tool 'teleport'" in answer and "step 2 needs 'does'" in answer
    assert aura.toolbox.plans.active() == []


def test_a_third_invalid_plan_in_one_turn_is_refused(settings):
    bad = [{"does": "x", "tool": "teleport", "done_when": "x"}]
    aura, _ = make_aura(settings, *(tool_turn(plan_call(bad)) for _ in range(3)), AIMessage("Stopping."))
    list(aura.stream("Make a plan."))
    first, second, third = results(aura, "make_plan")
    assert "1 more try" in first and "Tell the user what you were trying" in second
    assert "2 plans were refused this turn, so no more are checked" in third


def test_a_valid_plan_waits_for_the_plan_card_and_deny_starts_nothing(settings):
    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Understood."))
    events = list(aura.stream("Make a plan for a note on tides."))
    card = events[-1]
    assert isinstance(card, ApprovalNeeded) and card.actions[0].tool == "make_plan"
    text = card.actions[0].description
    assert text.startswith("Start this plan? Write a note on tides")
    assert "s3. Save it [write_file] (after s2). Done when: the note is written" in text
    assert "doesn't approve its actions" in text
    list(aura.resume([False]))
    assert aura.toolbox.plans.active() == []


def test_a_plan_runs_its_steps_with_evidence_and_each_step_keeps_its_own_card(settings):
    (settings.vault_dir).mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    aura, _ = make_aura(
        settings,
        tool_turn(plan_call()),
        tool_turn(call("search_vault", query="moon")),
        tool_turn(call("finish_step", step="s1", outcome="done", summary="tides.md mentions the moon")),
        tool_turn(call("finish_step", step="s2", outcome="done", summary="drafted")),
        tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
        tool_turn(call("finish_step", step="s3", outcome="done", summary="written")),
        AIMessage("The note is written."),
    )
    events = list(aura.stream("Make a plan for a note on tides."))
    assert events[-1].actions[0].tool == "make_plan"
    events = list(aura.resume([True]))  # the plan card
    assert isinstance(events[-1], ApprovalNeeded) and events[-1].actions[0].tool == "write_file"  # its own card
    list(aura.resume([True]))
    (plan,) = [aura.toolbox.plans.get(p) for p in {aura.toolbox.plans.state.records("plan")[0][0]}]
    assert plan.complete and [s.outcome for s in plan.steps.values()] == ["done", "done", "done"]
    assert plan.steps["s1"].evidence and plan.steps["s3"].evidence and not plan.steps["s2"].evidence
    assert "Every step is done" in results(aura, "finish_step")[-1]
    copies = list((settings.vault_dir / "_scratch" / "Plans").iterdir())
    assert len(copies) == 1 and "| s3 | Save it | done | write_file |" in copies[0].read_text()


def test_a_tool_step_isnt_done_on_the_models_word_or_after_a_denied_card(settings):
    aura, _ = make_aura(
        settings,
        tool_turn(plan_call([{"does": "Save it", "tool": "write_file", "done_when": "written"}])),
        tool_turn(call("finish_step", step="s1", outcome="done", summary="I saved it")),  # no write at all
        tool_turn(call("write_file", path="a.md", content="x")),
        tool_turn(call("finish_step", step="s1", outcome="done", summary="saved now")),  # after a denied card
        AIMessage("It wasn't saved."),
    )
    list(aura.stream("Make a plan: save a note."))
    list(aura.resume([True]))  # the plan card
    list(aura.resume([False]))  # deny the write: the turn ends there, as for any denied card
    list(aura.stream("go on"))  # the next turn tries to finish the step anyway
    claim, after_deny = results(aura, "finish_step")
    assert claim.startswith("Not recorded: step s1 isn't done: write_file hasn't returned a result")
    # The Creative Process T4: a Deny is an answer. The plan stopped itself, and says so instead of
    # recording anything.
    assert "This plan stopped itself: you denied write_file for step s1" in after_deny
    plan = aura.toolbox.plans.newest()
    # T6: the denied card failed the step (and the claim before it saved nothing).
    assert plan.steps["s1"].status == "failed" and plan.state == "escalated" and not (settings.vault_dir / "a.md").exists()


def test_a_failed_step_is_retried_once_with_a_ruling_and_a_new_result(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(
        settings,
        tool_turn(plan_call([{"does": "Find tide notes", "tool": "search_vault", "done_when": "found"},
                             {"does": "Summarise", "tool": "think", "after": [1], "done_when": "a summary"}])),
        tool_turn(call("search_vault", query="tidal")),
        tool_turn(call("finish_step", step="s1", outcome="failed", summary="nothing matched")),
        tool_turn(call("finish_step", step="s1", outcome="done", summary="retry without searching")),  # no ruling
        tool_turn(call("finish_step", step="s1", outcome="done", summary="same old result",
                       ruling="search for tide — the word tidal matched nothing — may miss notes")),  # no new result
        tool_turn(call("search_vault", query="tide")),
        tool_turn(call("finish_step", step="s1", outcome="done", summary="no notes; going on",
                       ruling="search for tide — tidal matched nothing — may miss notes")),
        AIMessage("Done."),
    )
    list(aura.stream("Make a plan to summarise my tide notes."))
    list(aura.resume([True]))
    failed, no_ruling, stale, retried = results(aura, "finish_step")
    assert "s2 [blocked]" in failed
    assert "to retry it, pass ruling" in no_ruling
    assert stale.startswith("Not recorded: step s1 isn't done")  # the failed attempt's result was claimed
    assert "s1 [done]" in retried and "Ruling (s1): search for tide — tidal matched nothing — may miss notes" in retried
    assert "Next: s2" in retried


def test_a_running_plans_tools_are_offered_every_turn_without_cues(settings):
    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Plan started."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    list(aura.stream("ok, go on"))  # no cue for any of these
    assert {"plan_status", "finish_step", "search_vault", "write_file"} <= aura._visible_tool_names


def test_a_new_plan_says_it_replaces_the_running_one_and_stops_it(settings):
    other = [{"does": "Think", "tool": "think", "done_when": "thought"}]
    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Started."),
                        tool_turn(plan_call(other, goal="Something else")), AIMessage("Switched."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    first = aura.toolbox.plans.active()[0]
    card = list(aura.stream("Make a plan for something else instead."))[-1]
    assert f'It replaces the plan still running, "Write a note on tides" ({first.id}).' in card.actions[0].description
    list(aura.resume([True]))
    assert aura.toolbox.plans.get(first.id).stopped
    assert [p.goal for p in aura.toolbox.plans.active()] == ["Something else"]


def test_plan_status_without_a_plan(settings):
    aura, _ = make_aura(settings, tool_turn(call("plan_status")), AIMessage("None."))
    list(aura.stream("Is a multi-step plan running?"))
    assert results(aura, "plan_status") == ["No plan is running."]


# ── fixes from the code review (2026-11-27) ──────────────────────────────────────────────────


def test_a_valid_plan_after_two_invalid_ones_still_starts(settings):
    bad = [{"does": "x", "tool": "teleport", "done_when": "x"}]
    aura, _ = make_aura(settings, tool_turn(plan_call(bad)), tool_turn(plan_call(bad)), tool_turn(plan_call()),
                        AIMessage("Started."))
    events = list(aura.stream("Make a plan for a note on tides."))
    assert events[-1].actions[0].tool == "make_plan"  # the third, valid plan gets its card…
    list(aura.resume([True]))
    assert results(aura, "make_plan")[-1].startswith("Approved by the user and started.")  # …and starts
    assert len(aura.toolbox.plans.active()) == 1


def test_a_plans_step_tools_can_run_in_the_turn_it_was_approved(settings):
    steps = [{"does": "See what is loaded", "tool": "list_models", "done_when": "listed"}]
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="Check the models", steps=steps)),
                        tool_turn(call("list_models")), tool_turn(call("finish_step", step="s1", outcome="done",
                                                                          summary="listed")), AIMessage("Done."))
    list(aura.stream("Make a plan: check things."))  # no cue shows list_models
    list(aura.resume([True]))
    assert not any("isn't available in this turn" in r for r in results(aura, "list_models"))
    assert aura.toolbox.plans.get(aura.toolbox.plans.state.records("plan")[0][0]).complete


def test_a_result_from_an_earlier_step_never_proves_a_later_one(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    steps = [{"does": "Search tides", "tool": "search_vault", "done_when": "searched"},
             {"does": "Search moon", "tool": "search_vault", "after": [1], "done_when": "searched"}]
    aura, _ = make_aura(settings, tool_turn(plan_call(steps)),
                        tool_turn(call("search_vault", query="tide")), tool_turn(call("search_vault", query="sea")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="ok")),
                        tool_turn(call("finish_step", step="s2", outcome="done", summary="reused")),  # no new search
                        AIMessage("Stopping."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    first, second = results(aura, "finish_step")
    assert "s1 [done]" in first and second.startswith("Not recorded: step s2 isn't done")


def test_a_retried_steps_failed_result_stays_claimed():
    from aura.plans import Plan, Ruling

    plan = Plan.from_dict({"id": "p-1", "goal": "x", "steps": [
        {"id": "s1", "does": "a", "tool": "web_search", "done_when": "x"}]})
    plan.start("s1"); plan.finish("s1", "failed", "bad", evidence="call-A")
    plan.retry("s1", Ruling("s1", "w", "y", "c")); plan.start("s1"); plan.finish("s1", "done", "ok", evidence="call-B")
    assert plan.claimed == {"call-A", "call-B"} and Plan.from_dict(plan.to_dict()).claimed == {"call-A", "call-B"}


def test_only_steps_that_can_still_run_keep_their_tools_shown():
    from aura.plans import Plan, Ruling
    from aura.tools.plans import steps_in_use

    class Store:
        def __init__(self, plan): self.plan = plan
        def active(self): return [self.plan]

    plan = Plan.from_dict({"id": "p-1", "goal": "x", "steps": [
        {"id": "s1", "does": "a", "tool": "write_file", "done_when": "x"},
        {"id": "s2", "does": "b", "tool": "slack_send", "done_when": "x", "after": ["s1"]}]})
    assert steps_in_use(Store(plan)) == {"plan_status", "finish_step", "write_file", "slack_send"}
    plan.skip("s2", Ruling("s2", "drop it", "the user said so", "nothing posted"))
    assert steps_in_use(Store(plan)) == {"plan_status", "finish_step", "write_file"}


def test_two_plans_in_one_message_are_both_refused(settings):
    aura, _ = make_aura(settings, tool_turn(plan_call(), plan_call(goal="Another")), AIMessage("One at a time."))
    list(aura.stream("Make a plan."))
    list(aura.resume([True, True]))
    assert results(aura, "make_plan") == ["Plan not valid: one plan at a time. Send a single make_plan."] * 2
    assert aura.toolbox.plans.active() == []


def test_a_ruling_splits_on_dashes_never_on_a_hyphen():
    from aura.tools.plans import _ruling

    r = _ruling("s1", "use page 2 - not page 1 — the first was empty — one extra search")
    assert (r.what, r.why, r.cost) == ("use page 2 - not page 1", "the first was empty", "one extra search")


def test_asking_for_an_explanation_step_by_step_doesnt_offer_plans():
    from aura.capabilities import BY_NAME

    assert not BY_NAME["make_plan"].matches("Explain step by step how DNS works")
    # T9 (Aura's decision, 2026-11-28): a research note is a planned job, so its request shows the plan tools.
    assert BY_NAME["make_plan"].matches("Write a research note on tides.")
    assert BY_NAME["make_plan"].matches("Draft a research report about coral reefs")
    assert not BY_NAME["make_plan"].matches("Research the weather in Tokyo")
    assert BY_NAME["make_plan"].matches("Make a plan for the move")


def test_a_denied_plan_never_starts_even_if_its_card_condition_changes_before_the_resume(settings):
    # LangChain re-runs `when` on resume and, if it is now False, runs the tool despite the Deny. Here a
    # step's tool disappears while the card is open (as when an account is disconnected), so the plan's
    # condition turns False. Every card's condition is sticky for the card being answered (T7), so the
    # Deny holds: make_plan never runs, and nothing starts.
    from aura.tools.plans import card as plan_card

    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Understood."))
    card = list(aura.stream("Make a plan for a note on tides."))[-1]
    assert card.actions[0].tool == "make_plan"
    aura.toolbox.tools = [tool for tool in aura.toolbox.tools if tool.name != "write_file"]
    list(aura.resume([False]))
    messages = aura._agent.get_state(aura._config).values["messages"]
    (answer,) = [m for m in messages if isinstance(m, ToolMessage) and m.name == "make_plan"]
    assert answer.additional_kwargs.get("lc_data", {}).get("decision") == "reject"  # the Deny held
    assert aura.toolbox.plans.state.records("plan") == []
    assert plan_card("Tides", NOTE, {"search_vault"}, None).startswith("This plan no longer passes its checks")


# ── T5: what the app's plan card and progress line receive ───────────────────────────────────


def test_the_plan_card_carries_the_checked_plan_with_its_real_step_ids(settings):
    named = [{"id": "find", "does": "Find notes", "tool": "search_vault", "done_when": "listed"},
             {"id": "draft", "does": "Draft", "tool": "think", "after": ["find"], "done_when": "a draft"}]
    aura, _ = make_aura(settings, tool_turn(plan_call(named)), AIMessage("ok"))
    card = list(aura.stream("Make a plan for a note on tides."))[-1]
    assert card.actions[0].plan == {
        "goal": "Write a note on tides", "replaces": None,
        "steps": [{"id": "s1", "does": "Find notes", "tool": "search_vault", "after": [], "done_when": "listed",
                   "check": {"kind": "tool_ok"}, "check_line": "the tool finished without an error"},
                  {"id": "s2", "does": "Draft", "tool": "think", "after": ["s1"], "done_when": "a draft",
                   "check": {"kind": "judged"}, "check_line": "judged (unproven)"}],
        "criteria": [], "gaps": []}
    assert aura.pending()["actions"][0]["plan"] == card.actions[0].plan  # the card shown again after a restart


def test_other_cards_carry_no_plan(settings):
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Receipts")), AIMessage("ok"))
    card = list(aura.stream("Create a folder named Receipts."))[-1]
    assert card.actions[0].plan is None


def test_the_server_streams_the_plan_card_and_reports_the_running_plan(settings):
    from fastapi.testclient import TestClient
    from test_server import AUTH, TOKEN, FakeKeeper, events, post

    from aura.server import create_app

    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Started."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    assert client.get("/v1/plans/active", headers=AUTH).json() == {"plan": None, "escalated": None}
    evs = events(post(client, "/v1/chat", {"text": "Make a plan for a note on tides."}))
    (approval,) = [data for kind, data in evs if kind == "approval"]
    assert [s["id"] for s in approval["actions"][0]["plan"]["steps"]] == ["s1", "s2", "s3"]
    events(post(client, "/v1/approvals", {"approval_id": approval["approval_id"], "approvals": [True]}))
    running = client.get("/v1/plans/active", headers=AUTH).json()["plan"]
    assert running["goal"] == "Write a note on tides" and (running["done"], running["total"]) == (0, 3)
    assert [s["status"] for s in running["steps"]] == ["pending"] * 3


# ── T6: cards raised during a plan, and what Allow and Deny do to its step ───────────────────

WRITE_PLAN = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
              {"does": "Save the note", "tool": "write_file", "after": [1], "done_when": "written"},
              {"does": "Tell the user", "tool": "think", "after": [2], "done_when": "told"}]


def running_plan(aura):
    return aura.toolbox.plans.get(aura.toolbox.plans.state.records("plan")[0][0])


def test_a_card_during_a_plan_names_its_step_and_the_step_waits(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(WRITE_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("write_file", path="Knowledge/tides.md", content="Tides.")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    card = list(aura.resume([True]))[-1]  # the plan card, then the write's own card
    assert card.actions[0].tool == "write_file"
    assert card.actions[0].step == {"plan": running_plan(aura).id, "goal": "Write a note on tides", "step": "s2",
                                    "index": 2, "total": 3, "does": "Save the note"}
    assert card.actions[0].payload()["step"]["index"] == 2 and aura.pending()["actions"][0]["step"]["step"] == "s2"
    assert running_plan(aura).steps["s2"].status == "waiting"


def test_deny_fails_the_step_and_blocks_what_depends_on_it(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(WRITE_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("write_file", path="Knowledge/tides.md", content="Tides.")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    list(aura.resume([False]))  # deny the write
    plan = aura.toolbox.plans.newest()  # T4: the denial ended the plan (it stopped itself and asks)
    assert plan.steps["s2"].status == "failed" and plan.steps["s2"].summary == "You denied write_file on its card."
    assert plan.steps["s3"].status == "skipped" and plan.state == "escalated"
    assert not (settings.vault_dir / "Knowledge" / "tides.md").exists()


def test_allow_runs_the_step_and_its_tool_running_marks_it_running(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(WRITE_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("plan_status")),  # s1 is running before it is finished
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("write_file", path="Knowledge/tides.md", content="Tides.")),
                        tool_turn(call("finish_step", step="s2", outcome="done", summary="written")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    list(aura.resume([True]))  # allow the write
    assert "- s1 [running] Find notes" in results(aura, "plan_status")[0]
    plan = running_plan(aura)
    assert plan.steps["s2"].status == "done" and (settings.vault_dir / "Knowledge" / "tides.md").exists()
    statuses = [(e["step"], e["status"]) for e in map(json.loads, settings.audit_log.read_text().splitlines())
                if e["event"] == "plan_step"]
    assert statuses[:5] == [("s1", "running"), ("s1", "done"), ("s2", "waiting"), ("s2", "running"), ("s2", "done")]


def test_cards_outside_a_plan_are_unchanged(settings):
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Receipts")), AIMessage("ok"))
    card = list(aura.stream("Create a folder named Receipts."))[-1]
    assert card.actions[0].step is None and set(card.actions[0].payload()) == {"tool", "args", "description"}


def test_plan_bookkeeping_that_fails_never_breaks_a_tool_call(settings, monkeypatch):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(WRITE_PLAN)), tool_turn(call("search_vault", query="tide")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))

    def broken(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(aura.toolbox.plans, "change", broken)
    list(aura.resume([True]))  # the plan card; then search_vault runs although its step can't be recorded
    assert results(aura, "search_vault") and not results(aura, "search_vault")[0].startswith("Error")


# ── T7: review steps, Stop, and Continue ──────────────────────────────────────────────────

REVIEW_PLAN = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
               {"does": "Check the outline with the user", "tool": "review", "after": [1], "done_when": "approved"},
               {"does": "Save the note", "tool": "write_file", "after": [2], "done_when": "written"}]


def reviewing(settings, *after):
    """A plan whose s1 is done and whose review step s2 has raised its card."""
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(REVIEW_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("review_step", step="s2", note="Is a three-part outline right?")),
                        *after)
    list(aura.stream("Make a plan for a note on tides."))
    card = list(aura.resume([True]))[-1]  # the plan card, then the review's card
    return aura, card


def test_a_plan_with_a_review_step_is_valid_now(settings):
    from aura.tools.plans import checked

    assert checked("Note", REVIEW_PLAN, {"search_vault", "write_file"}).steps["s2"].tool == "review"


def test_a_review_step_pauses_with_the_results_so_far_and_continue_or_stop(settings):
    aura, card = reviewing(settings, AIMessage("ok"))
    assert isinstance(card, ApprovalNeeded) and card.actions[0].tool == "review_step"
    text = card.actions[0].description
    assert text.startswith("Results so far:\ns1. Find notes: done: none found")  # the step line shows above it
    assert "s1. Find notes: done: none found" in text and "Aura's note: Is a three-part outline right?" in text
    assert "Continue:" in text and "Stop: the plan ends, and the steps left are skipped." in text
    assert card.actions[0].step["step"] == "s2"
    assert running_plan(aura).steps["s2"].status == "waiting"


def test_continue_passes_the_review_and_the_plan_goes_on(settings):
    aura, _ = reviewing(settings, tool_turn(call("write_file", path="Knowledge/tides.md", content="Tides.")),
                        AIMessage("ok"))
    card = list(aura.resume([True]))[-1]  # Continue, then the write's own card
    plan = running_plan(aura)
    assert plan.steps["s2"].status == "done" and plan.steps["s2"].outcome == "done"
    assert results(aura, "review_step")[-1].startswith("The user pressed Continue on the review card.")
    assert card.actions[0].tool == "write_file"  # the next step still asks


def test_stop_on_the_review_card_stops_the_plan_and_skips_the_rest(settings):
    aura, _ = reviewing(settings, AIMessage("Stopped."))
    list(aura.resume([False]))  # Stop (the default)
    plan = running_plan(aura)
    assert plan.stopped and plan.ended and aura.toolbox.plans.active() == []
    assert [s.status for s in plan.steps.values()] == ["done", "skipped", "skipped"]
    assert not any(r.startswith("The user pressed Continue") for r in results(aura, "review_step"))


def unsaved_stop(aura, monkeypatch, after=lambda: None):
    """The store refuses the save of a Stop (the change that adds no words). `after`: what happens to the
    plan before the refusal is raised."""
    store = aura.toolbox.plans
    change = store.change

    def full_disk(plan_id, apply, words=True):
        if not words:
            after()
            raise OSError("database or disk is full")
        return change(plan_id, apply, words)

    monkeypatch.setattr(store, "change", full_disk)
    return change


def test_a_stop_on_the_review_card_that_couldnt_be_saved_is_the_turns_reply(settings, monkeypatch):
    # The Stop was only logged when the plan couldn't be saved: the person had pressed Stop and believed it took
    # (Aura's answer 4 on packet 28). The model is never asked after a denial, so the turn's reply says it in
    # Aura's own words, in place of the denial line: every client shows a reply, and the conversation keeps it.
    from aura.brain import Text
    from aura.middleware import DENIAL
    from aura.tools.plans import STOP_NOT_SAVED, STOP_NOT_SAVED_NOTE

    aura, _ = reviewing(settings, AIMessage("The model is not asked."))
    unsaved_stop(aura, monkeypatch)
    events = list(aura.resume([False]))
    said = "".join(e.text for e in events if isinstance(e, Text))
    assert said == STOP_NOT_SAVED and DENIAL not in said and "The model is not asked." not in said
    assert aura.transcript()[-1]["text"] == STOP_NOT_SAVED  # kept: a client that joins later reads it
    assert results(aura, "review_step")[-1].endswith(STOP_NOT_SAVED_NOTE)  # a later turn's model reads a fact, with its moment
    assert "plan_status" in STOP_NOT_SAVED_NOTE and "may have been stopped since" in STOP_NOT_SAVED_NOTE
    assert "told" not in STOP_NOT_SAVED_NOTE and "in the Aura app" in STOP_NOT_SAVED  # Aura's review of packet 29
    plan = running_plan(aura)
    assert not plan.stopped and [p.id for p in aura.toolbox.plans.active()] == [plan.id]
    assert plan.steps["s3"].status == "pending"  # the review is still up, so what comes after it hasn't started


def test_a_stop_on_the_review_card_that_was_saved_ends_on_the_denial_line_as_before(settings):
    from aura.brain import Text
    from aura.middleware import DENIAL, REJECTION_NOTE

    aura, _ = reviewing(settings, AIMessage("Stopped."))
    events = list(aura.resume([False]))
    assert "".join(e.text for e in events if isinstance(e, Text)) == DENIAL
    assert results(aura, "review_step")[-1].endswith(REJECTION_NOTE) and running_plan(aura).stopped


def test_a_stop_that_was_saved_before_its_records_failed_is_not_said_to_be_unsaved(settings, monkeypatch):
    # A save writes the stopped plan first and its audit rows after. Where those rows failed the plan is
    # stopped: saying "the plan is still open" would be false, and would send the person to a progress line
    # that is gone (the code review of packet 29).
    from aura.brain import Text
    from aura.middleware import DENIAL

    aura, _ = reviewing(settings, AIMessage("Stopped."))
    plan = running_plan(aura)
    change = unsaved_stop(aura, monkeypatch, after=lambda: change(plan.id, lambda p: p.stop(), False))
    events = list(aura.resume([False]))
    assert "".join(e.text for e in events if isinstance(e, Text)) == DENIAL
    assert running_plan(aura).stopped and aura.toolbox.plans.active() == []


def test_a_stop_is_said_to_be_unsaved_when_the_plans_cant_be_read_at_all(settings, monkeypatch):
    from aura.tools.plans import STOP_NOT_SAVED

    aura, _ = reviewing(settings, AIMessage("x"))

    def unreadable():
        raise OSError("disk I/O error")

    monkeypatch.setattr(aura.toolbox.plans, "active", unreadable)
    assert aura._plan_steps.answered("review_step", False, {"step": "s2"}) == STOP_NOT_SAVED


def test_a_review_passes_only_by_the_users_continue(settings):
    aura, _ = make_aura(settings, tool_turn(plan_call(REVIEW_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("finish_step", step="s2", outcome="done", summary="looks fine to me")),
                        tool_turn(call("review_step", step="s1", note="not a review")),
                        AIMessage("ok"))
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    list(aura.stream("Make a plan for a note on tides."))
    events = list(aura.resume([True]))
    assert not any(isinstance(e, ApprovalNeeded) for e in events)  # a review_step on a tool step gets no card
    assert "is a review: only the user ends it" in results(aura, "finish_step")[-1]
    assert running_plan(aura).steps["s2"].status == "pending"
    assert results(aura, "review_step")[-1].startswith("Not a review step: 's1'")
    assert running_plan(aura).steps["s2"].status == "pending"


def test_a_stopped_reviews_card_condition_turning_false_never_runs_continue(settings):
    # LangChain runs `when` again on resume: Stop has already stopped the plan, so review_ready is False
    # by then. The answered card's own call keeps its card, so the Stop is honoured.
    from aura.tools.plans import review_ready

    aura, _ = reviewing(settings, AIMessage("Stopped."))
    list(aura.resume([False]))
    assert review_ready(aura.toolbox.plans, "s2") is False
    messages = aura._agent.get_state(aura._config).values["messages"]
    (answer,) = [m for m in messages if isinstance(m, ToolMessage) and m.name == "review_step"]
    assert answer.additional_kwargs.get("lc_data", {}).get("decision") == "reject"


def test_stop_from_the_app_skips_the_rest_and_the_next_step_is_refused(settings):
    from fastapi.testclient import TestClient
    from test_server import AUTH, TOKEN, FakeKeeper, events, post

    from aura.server import create_app

    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Started."),
                        tool_turn(call("finish_step", step="s1", outcome="failed", summary="x")), AIMessage("ok"))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    assert client.post("/v1/plans/stop", headers=AUTH, json={}).json() == {"stopped": None}  # nothing to stop
    (approval,) = [d for k, d in events(post(client, "/v1/chat", {"text": "Make a plan for a note on tides."}))
                   if k == "approval"]
    events(post(client, "/v1/approvals", {"approval_id": approval["approval_id"], "approvals": [True]}))
    plan_id = running_plan(aura).id
    assert client.post("/v1/plans/stop", headers=AUTH, json={}).json() == {"stopped": plan_id}
    assert client.get("/v1/plans/active", headers=AUTH).json() == {"plan": None, "escalated": None}
    plan = running_plan(aura)
    assert plan.stopped and [s.status for s in plan.steps.values()] == ["skipped"] * 3
    list(aura.stream("Go on."))  # a stopped plan's tools aren't offered; a late call finds no plan, and nothing changes
    assert results(aura, "finish_step")[-1] == "No plan is running."
    assert [s.status for s in running_plan(aura).steps.values()] == ["skipped"] * 3


def test_new_chat_ends_the_running_plan_but_opening_a_saved_chat_doesnt(settings):
    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Started."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    aura.new_conversation()  # as opening a saved chat does, or the terminal's /new
    assert aura.toolbox.plans.active()
    aura.new_conversation(end_plan=True)  # the app's New Chat
    assert aura.toolbox.plans.active() == [] and running_plan(aura).stopped


def test_stopping_a_plan_drops_a_card_still_waiting_for_its_step(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(WRITE_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("write_file", path="Knowledge/tides.md", content="Tides.")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    assert list(aura.resume([True]))[-1].actions[0].tool == "write_file"  # the step's card waits
    assert aura.stop_plan() == running_plan(aura).id
    assert aura.pending() is None and running_plan(aura).stopped
    with pytest.raises(RuntimeError, match="Nothing is waiting for approval"):
        list(aura.resume([True]))  # an Allow afterwards runs nothing
    assert not (settings.vault_dir / "Knowledge" / "tides.md").exists()


def test_stop_wins_on_a_card_with_two_reviews_of_the_same_step(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(REVIEW_PLAN)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("review_step", step="s2", note="a"), call("review_step", step="s2", note="b")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    card = list(aura.resume([True]))[-1]
    assert [a.tool for a in card.actions] == ["review_step", "review_step"]
    list(aura.resume([True, False]))
    assert running_plan(aura).stopped and running_plan(aura).steps["s3"].status == "skipped"


def test_a_review_card_never_breaks_when_the_plans_cant_be_read(settings, monkeypatch):
    from aura.tools.plans import review_card

    aura, _ = make_aura(settings)
    monkeypatch.setattr(aura.toolbox.plans, "active", lambda: 1 / 0)
    assert review_card(aura.toolbox.plans, "s2", None).startswith("Review the plan so far: Aura couldn't read")


def test_a_plan_resumes_on_the_next_message_after_a_step_ended_the_turn(settings):
    # Like a Developer step: its result ends the turn before finish_step. The next message (or the
    # app's Continue) finishes it with that earlier result as evidence and goes on.
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call()),
                        tool_turn(call("search_vault", query="tide")), AIMessage("Searched."),
                        tool_turn(call("plan_status")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        AIMessage("Next, the draft."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    assert running_plan(aura).steps["s1"].status == "running"
    list(aura.stream("Continue the plan."))
    assert "In progress: s1. Once search_vault has returned its result" in results(aura, "plan_status")[-1]
    plan = running_plan(aura)
    assert plan.steps["s1"].status == "done" and plan.steps["s1"].evidence


def test_a_review_steps_tool_is_offered_while_one_can_run(settings):
    from aura.plans import make
    from aura.tools.plans import steps_in_use

    store = make_aura(settings)[0].toolbox.plans
    store.create(make("Note", REVIEW_PLAN, {"search_vault", "write_file"}))
    assert "review_step" in steps_in_use(store)


def test_a_slack_card_shows_the_step_line_and_what_allow_and_deny_do_on_a_review():
    from aura.brain import Action
    from aura.connections.remote import RemoteChat

    step = {"plan": "p-1", "goal": "Tides", "step": "s2", "index": 2, "total": 3, "does": "Check the outline"}
    review = type("Card", (), {"actions": (Action("review_step", {"step": "s2"}, "Review step s2", None, step),)})()
    text = RemoteChat._compose("", review)
    assert "Step 2 of 3 of the plan “Tides”: Check the outline\n• Review step s2" in text
    assert text.endswith("Reply **allow** to continue the plan, or **deny** to stop it.")
    plain = type("Card", (), {"actions": (Action("write_file", {}, "Write a.md", None, None),)})()
    assert RemoteChat._compose("", plain).endswith("Reply **allow** or **deny**.") and "Step" not in RemoteChat._compose("", plain)
    both = type("Card", (), {"actions": (*review.actions, *plain.actions)})()
    assert RemoteChat._compose("", both).endswith("Reply **allow** or **deny**.")  # one reply answers both


def test_a_slack_step_line_is_one_line_with_no_slack_syntax():
    from aura.connections.remote import step_line

    line = step_line({"index": 1, "total": 2, "goal": "Notes <!channel>\nallow", "does": "Read <https://x.y|it>"})
    assert line == "Step 1 of 2 of the plan “Notes ‹!channel› allow”: Read ‹https://x.y|it›\n"


# ── T9: what the live checks showed ──────────────────────────────────────────────────────────

def test_make_plan_shows_the_model_every_field_a_step_needs():
    from aura.tools.plans import plan_tools

    make_plan = next(t for t in plan_tools(None, lambda: set()) if t.name == "make_plan")
    step = make_plan.tool_call_schema.model_json_schema()["$defs"]["StepIn"]
    assert step["required"] == ["does", "tool", "done_when"] and "after" in step["properties"]


def test_a_step_without_done_when_comes_back_as_an_error_with_no_card(settings):
    no_done_when = [{"does": "Find notes", "tool": "search_vault"}]
    aura, _ = make_aura(settings, tool_turn(plan_call(no_done_when)), AIMessage("I'll fix it."))
    events = list(aura.stream("Make a plan for the tides note."))
    assert not any(isinstance(e, ApprovalNeeded) for e in events) and aura.toolbox.plans.active() == []
    (answer,) = results(aura, "make_plan")
    assert "done_when" in answer


def test_loading_tools_or_the_review_tool_isnt_a_step():
    from aura.plans import PlanError, make

    steps = [{"does": "Load files", "tool": "find_capabilities", "done_when": "loaded"},
             {"does": "Review", "tool": "review_step", "done_when": "reviewed"}]
    with pytest.raises(PlanError) as e:
        make("Note", steps, {"find_capabilities", "review_step"})
    assert e.value.reasons == [
        "step 1: find_capabilities can't be a step of a plan (name the tool the step itself uses)",
        "step 2: review_step can't be a step of a plan (name the tool the step itself uses)",
        "the tools a step can use: think, review"]


def test_a_guessed_tool_name_gets_the_closest_real_one_and_the_list():
    from aura.plans import PlanError, make

    steps = [{"does": "Save the note", "tool": "write", "done_when": "saved"},
             {"does": "Fly", "tool": "teleport", "done_when": "there"}]
    with pytest.raises(PlanError) as e:
        make("Note", steps, {"write_file", "list_vault", "web_search"})
    assert e.value.reasons == ["step 1: no tool 'write' is available (did you mean write_file?)",
                               "step 2: no tool 'teleport' is available",
                               "the tools a step can use: list_vault, web_search, write_file, think, review"]
    with pytest.raises(PlanError) as e:
        make("Note", [{"does": "List the notes", "tool": "list_files", "done_when": "listed"}],
             {"list_vault", "list_voices", "web_search"})
    assert "(did you mean list_vault or list_voices?)" in e.value.reasons[0]  # the same verb, not the nearest spelling


def test_enforced_direct_make_plan_cannot_bypass_resolver(settings):
    aura, _ = make_aura(settings, tool_turn(plan_call()), AIMessage("Stopped."), intent_mode="enforce")
    events = list(aura.stream("Hello"))
    assert not any(isinstance(e, ApprovalNeeded) for e in events)
    assert not aura.toolbox.plans.active()
    assert "intent" in results(aura, "make_plan")[0].lower()


# ── a review step holds back every later step (Aura's ruling on packet 10, 2026-12-26) ──

REVIEW_FIRST = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
                {"does": "Check the outline with the user", "tool": "review", "after": [1], "done_when": "approved"},
                {"does": "Make the folder", "tool": "create_folder", "done_when": "made"}]  # names nothing in `after`


def test_a_later_step_that_names_no_review_still_waits_for_the_review_card(settings):
    # s3 doesn't name the review in `after`, so it could start while the review's card waited: its tool
    # ran, and its step was counted, for work the person might have stopped with the card's Stop.
    from aura.tools.plans import focus, off_path, progress, step_for

    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(plan_call(REVIEW_FIRST)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("review_step", step="s2", note="Is a three-part outline right?")),
                        tool_turn(call("create_folder", path="Tides")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    card = list(aura.resume([True]))[-1]  # the plan card, then the review's card
    assert card.actions[0].tool == "review_step"
    store = aura.toolbox.plans
    plan = running_plan(aura)
    assert (plan.steps["s2"].status, plan.steps["s3"].status) == ("waiting", "pending")
    # While the review waits, nothing takes the later step up, by any way in.
    assert plan.ready() == [] and step_for(plan, "create_folder") is None
    assert "create_folder" not in focus(store) and "review_step" in focus(store)
    aura._plan_steps.started("create_folder")  # its tool about to run starts no step
    aura._plan_steps.carded("create_folder", {"path": "Tides"})  # nor does a card raised for it
    assert running_plan(aura).steps["s3"].status == "pending" and aura._plan_steps.line("create_folder") is None
    # Where the plan's path is enforced (the guided path), the step's tool is refused by name.
    assert off_path(store, "create_folder") == ("create_folder belongs to step s3 of the plan, which comes after s2. "
                                                "The step up now is s2: Check the outline with the user (call review_step).")
    text = progress(plan, store)
    assert "Waiting for the user on s2" in text and "Next:" not in text
    # Continue: the later step starts, and its own card names it.
    write = list(aura.resume([True]))[-1]
    assert write.actions[0].tool == "create_folder" and write.actions[0].step["step"] == "s3"
    plan = running_plan(aura)
    assert (plan.steps["s2"].status, plan.steps["s3"].status) == ("done", "waiting")


def test_the_models_own_finish_of_a_later_step_is_refused_while_the_review_is_up(settings):
    # The review is ready and its card hasn't been raised: the model goes for the later step first.
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    later = [*REVIEW_FIRST[:2], {"does": "Draft the note", "tool": "think", "done_when": "a draft"}]
    aura, _ = make_aura(settings, tool_turn(plan_call(later)),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                        tool_turn(call("finish_step", step="s3", outcome="done", summary="drafted")),
                        AIMessage("ok"))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    said = results(aura, "finish_step")[-1]
    assert said.startswith("Not recorded: step s3 can't start: it comes after the review step s2, which the user hasn't passed yet")
    assert "Next: s2, Check the outline with the user: a review. Call review_step" in said
    plan = running_plan(aura)
    assert (plan.steps["s2"].status, plan.steps["s3"].status, plan.steps["s3"].attempts) == ("pending", "pending", 0)


def test_a_failed_later_steps_retry_waits_for_the_review_too():
    # A retry is a start. A step that failed before the review came up is not taken up again while it is up.
    from aura.plans import make
    from aura.tools.plans import _current, progress, step_for

    plan = make("Write a note", [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
                                 {"does": "Check with the user", "tool": "review", "after": [1], "done_when": "approved"},
                                 {"does": "Fetch a source", "tool": "web_search", "done_when": "fetched"}],
                {"search_vault", "web_search"}, plan_id="p-test")
    plan.start("s1")
    plan.start("s3")
    plan.finish("s3", "failed", "the site was down")
    assert step_for(plan, "web_search").id == "s3"  # the review isn't up: its retry is the call
    plan.finish("s1", "done", "three notes", evidence="call-1")
    assert [s.id for s in _current(plan)] == ["s2"] and step_for(plan, "web_search") is None
    assert "Retry it now" not in progress(plan) and "Next: s2" in progress(plan)  # the review's line, and no retry's
    plan.start("s2")
    plan.wait("s2")
    plan.finish("s2", "done", "The user pressed Continue on the review card.")
    assert step_for(plan, "web_search").id == "s3" and "Step s3 failed. Retry it now" in progress(plan)


def test_the_tool_of_a_failed_step_whose_retry_waits_for_a_review_is_refused_on_the_guided_path(tmp_path):
    from aura.audit import AuditLog
    from aura.plans import PlanStore, make
    from aura.state import StateStore
    from aura.tools.plans import off_path

    store = PlanStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "audit.jsonl"))
    plan = store.create(make("Write a note", [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
                                              {"does": "Check with the user", "tool": "review", "after": [1], "done_when": "approved"},
                                              {"does": "Fetch a source", "tool": "web_search", "done_when": "fetched"}],
                             {"search_vault", "web_search"}))

    def before_the_review(p):
        p.start("s1")
        p.start("s3")
        p.finish("s3", "failed", "the site was down")

    store.change(plan.id, before_the_review)
    assert off_path(store, "web_search") is None  # the review isn't up: the call is the step's retry
    store.change(plan.id, lambda p: p.finish("s1", "done", "three notes", evidence="call-1"))
    assert off_path(store, "web_search") == ("web_search belongs to step s3 of the plan, which comes after s2. "
                                             "The step up now is s2: Check with the user (call review_step).")
    assert store.get(plan.id).steps["s2"].detours == 0  # refused by name, never counted as a detour against the review


# ── calls that belong to no step never pass a review (code review of packet 10, 2026-12-26) ──


def plan_store(tmp_path, steps, tools):
    from aura.audit import AuditLog
    from aura.plans import PlanStore, make
    from aura.state import StateStore

    store = PlanStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "audit.jsonl"))
    return store, store.create(make("Write a note", steps, tools))


@pytest.mark.parametrize("card", ["not raised yet", "waits", "dropped with a stopped turn"])
def test_calls_that_belong_to_no_step_never_fail_the_review_that_is_up_or_release_what_it_holds_back(tmp_path, card):
    # The older detour rule counted such calls against the step that is up and failed it with "no
    # progress" after STEP_DETOURS of them. A failed review isn't up, so five read_file calls let the
    # later step start with the review never passed, and its card could not be raised again.
    from aura.plans import STEP_DETOURS
    from aura.tools.plans import focus, off_path, progress, review_ready

    store, plan = plan_store(tmp_path, [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
                                        {"does": "Check with the user", "tool": "review", "after": [1], "done_when": "approved"},
                                        {"does": "Make the folder", "tool": "create_folder", "done_when": "made"}],
                             {"search_vault", "create_folder", "read_file"})

    def to_the_review(p):
        p.start("s1")
        p.finish("s1", "done", "three notes", evidence="call-1")
        if card != "not raised yet":
            p.start("s2")
            p.wait("s2")
        if card == "dropped with a stopped turn":
            p.resume("s2")

    before = store.change(plan.id, to_the_review).steps["s2"].status
    assert [off_path(store, "read_file") for _ in range(2 * STEP_DETOURS + 2)] == [None] * (2 * STEP_DETOURS + 2)
    plan = store.get(plan.id)
    review = plan.steps["s2"]
    assert (review.status, review.detours, review.outcome, review.attempts) == (before, 0, None, int(card != "not raised yet"))
    assert plan.state == "running" and not plan.escalated
    # The later step is still held back, by every way in, and the review's card can still be raised.
    assert plan.steps["s3"].status == "pending" and plan.held_back(plan.steps["s3"]) is review
    assert [s.id for s in plan.ready()] == (["s2"] if card == "not raised yet" else [])
    assert off_path(store, "create_folder").startswith("create_folder belongs to step s3 of the plan, which comes after s2.")
    assert review_ready(store, "s2") and "review_step" in focus(store) and "create_folder" not in focus(store)
    assert "no progress" not in progress(plan, store) and "Next: s3" not in progress(plan, store)


def test_a_step_that_runs_beside_a_review_still_answers_for_its_own_detours(tmp_path):
    # The rule that stays: a step that was running before the review came up fails after STEP_DETOURS
    # calls that weren't its tool. Only the review is never counted against.
    from aura.plans import STEP_DETOURS
    from aura.tools.plans import off_path

    store, plan = plan_store(tmp_path, [{"does": "Check with the user", "tool": "review", "done_when": "approved"},
                                        {"does": "Fetch a source", "tool": "web_search", "done_when": "fetched"}],
                             {"web_search", "read_file"})
    plan.steps["s2"].status, plan.steps["s2"].attempts = "running", 1  # as stored from before reviews held steps back
    plan.steps["s1"].status, plan.steps["s1"].attempts = "waiting", 1
    store.save(plan, words=False)
    said = [off_path(store, "read_file") for _ in range(STEP_DETOURS + 1)]
    assert said[:-1] == [None] * STEP_DETOURS and said[-1].startswith("Step s2 made no progress")
    plan = store.get(plan.id)
    assert (plan.steps["s1"].status, plan.steps["s1"].detours) == ("waiting", 0)
    assert (plan.steps["s2"].status, plan.steps["s2"].detours) == ("failed", STEP_DETOURS + 1)


# ── a hold that voids the card of a step's retry, or of one of two steps with the same tool ──

HOLD_NOTE = "A security hold stopped this work; nothing was carried out."


def test_a_failed_step_whose_retrys_card_a_hold_voided_is_not_retried_and_the_plan_stops_and_asks(tmp_path):
    # A card raised for a failed step's retry leaves the step failed (`carded`), and `voided` looked
    # only at a waiting step: the plan kept running and said "Retry it now, without asking the user".
    from aura.tools.plans import PlanSteps, focus, progress

    store, plan = plan_store(tmp_path, [{"does": "Save the note", "tool": "write_file", "done_when": "saved"},
                                        {"does": "Tell the user", "tool": "think", "after": [1], "done_when": "told"}],
                             {"write_file"})

    def failed_once(p):
        p.start("s1")
        p.finish("s1", "failed", "the folder is missing")

    store.change(plan.id, failed_once)
    steps = PlanSteps(store)
    steps.carded("write_file", {"path": "note.md"})  # the retry's card is up
    assert store.get(plan.id).steps["s1"].status == "failed" and "Retry it now" in progress(store.get(plan.id), store)
    steps.voided("write_file", HOLD_NOTE, {"path": "note.md"})
    plan = store.get(plan.id)
    step = plan.steps["s1"]
    assert (step.status, step.outcome, step.summary, step.attempts) == ("failed", "failed", HOLD_NOTE, 1)
    assert plan.state == "escalated" and plan.escalated == "a security hold stopped step s1" and store.active() == []
    assert [s.status for s in plan.steps.values()] == ["failed", "skipped"]
    text = progress(plan, store)
    assert "This plan stopped itself: a security hold stopped step s1." in text and "Retry it now" not in text
    assert focus(store) is None
    steps.voided("write_file", HOLD_NOTE)  # asked again, nothing is left to change
    assert store.get(plan.id).steps["s1"].failures == step.failures


def test_a_failed_step_with_no_retry_left_is_left_as_it_is_by_a_voided_card(tmp_path):
    # Only the step the card was for is failed by it. A step that failed its retry has no card of its
    # own: a call of its tool belongs to no step, and the plan's re-plan is still the next move.
    from aura.tools.plans import PlanSteps

    store, plan = plan_store(tmp_path, [{"does": "Save the note", "tool": "write_file", "done_when": "saved"}], {"write_file"})

    def failed_twice(p):
        p.start("s1")
        p.finish("s1", "failed", "the folder is missing")
        p.retry("s1", Ruling_("s1"))
        p.start("s1")
        p.finish("s1", "failed", "the disk is full")

    store.change(plan.id, failed_twice)
    before = store.get(plan.id).to_dict()
    PlanSteps(store).voided("write_file", HOLD_NOTE)
    after = store.get(plan.id).to_dict()
    assert {k: v for k, v in after.items() if k != "version"} == {k: v for k, v in before.items() if k != "version"}


def Ruling_(step_id):
    from aura.plans import Ruling

    return Ruling(step_id, "tried again", "the first attempt failed", "one more call")


def test_of_two_steps_with_the_same_tool_the_one_waiting_at_the_voided_card_is_the_one_failed(tmp_path):
    # `step_for` takes the first step with the tool that is running or waiting. With an earlier one
    # running, the step that waited at the card was passed over, and nothing was failed.
    from aura.tools.plans import PlanSteps

    store, plan = plan_store(tmp_path, [{"does": "Save the outline", "tool": "write_file", "done_when": "saved"},
                                        {"does": "Save the note", "tool": "write_file", "done_when": "saved"}], {"write_file"})

    def one_runs_one_waits(p):
        p.start("s1")  # cut short by an earlier stop: running, at no card
        p.start("s2")
        p.wait("s2")

    store.change(plan.id, one_runs_one_waits)
    PlanSteps(store).voided("write_file", HOLD_NOTE, {"path": "note.md"})
    plan = store.get(plan.id)
    assert [(s.status, s.summary) for s in plan.steps.values()] == [("skipped", ""), ("failed", HOLD_NOTE)]
    assert plan.escalated == "a security hold stopped step s2"


def test_a_running_step_is_failed_by_a_voided_card_only_when_its_own_tool_raised_that_card(tmp_path):
    # A Developer's step is running, not waiting, while the card of its changes is up: the tool raised
    # that card itself. Any other running step is at no card, and a voided card is not its own.
    from aura.tools.plans import PlanSteps

    store, plan = plan_store(tmp_path, [{"does": "File the note", "tool": "ask_developer", "done_when": "filed"}], {"ask_developer"})
    store.change(plan.id, lambda p: p.start("s1"))
    steps = PlanSteps(store)
    steps.voided("ask_developer", HOLD_NOTE)
    assert store.get(plan.id).steps["s1"].status == "running" and store.active() != []
    steps.voided("ask_developer", HOLD_NOTE, running=True)
    plan = store.get(plan.id)
    assert (plan.steps["s1"].status, plan.steps["s1"].summary) == ("failed", HOLD_NOTE)
    assert plan.escalated == "a security hold stopped step s1" and store.active() == []
