"""Plans are made only when the user asks (the user, 2026-12-21): /plan, `Plan:`, or plain words."""

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage
from test_creative_path import _path

from aura.brain import ApprovalNeeded, Status, Text
from aura.path_triage import has_explicit_plan_intent, plan_command

STEPS = [
    {"does": "Read the notes", "tool": "read_file", "done_when": "notes read", "check": {"kind": "tool_ok"}},
    {"does": "Summarize them", "tool": "think", "done_when": "drafted", "after": [1], "check": {"kind": "judged"}},
]
WORK = "Read notes.md and todo.md from my vault, then compare the two documents."


def plan_cards(events):
    return [e for e in events if isinstance(e, ApprovalNeeded) and e.actions[0].tool == "make_plan"]


@pytest.fixture
def planned(monkeypatch):
    asked = []
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda text, *a, **k: asked.append(text) or _path(STEPS))
    return asked


def test_only_the_command_at_the_start_counts():
    assert plan_command("/plan sort my receipts") == "sort my receipts"
    assert plan_command("  /Plan\nsort them\nby month ") == "sort them\nby month"
    assert plan_command("/plan") == plan_command("/plan  ") == ""
    for other in ("/planner x", "/plans/a.md", "use /plan here", "plan it", ""):
        assert plan_command(other) is None


@pytest.mark.parametrize("text, wanted", [
    ("Plan: tidy a.md", True), ("Make a plan for a note on tides.", True), ("Can you write me a step-by-step plan?", True),
    ("Use plan mode for this", True), ("Plan: move the notes, and do not plan the weekend", True),
    ("Don't make a plan, just give feedback. Read a.md and b.md.", False), ("Don’t make a plan for this", False),
    ("Do it without a plan", False), ("No need to use plan mode", False), ("Make a meal plan for Monday", False),
    ("What did the plan say?", False), (WORK, False),
    # code review, 2026-12-21: a "not" elsewhere in the message refuses nothing
    ("Don't start yet, make a plan first.", True), ("I'm not sure how to start, make a plan", True),
    ("Make a plan to migrate. Do not delete the old plan.", True), ("I don't want you to make a plan", False),
    ("Show me the plan", False), ("Give me the plan again", False), ("Write the plan to plan.md", False),
    ("Make a detailed plan for my trip", True), ("Come up with a plan for the move", True), ("I want a plan for the launch", True),
    ("Can you plan my week?", True), ("Please write up a plan", True), ("Do I need a plan?", False), ("I don't need a plan", False),
])
def test_what_counts_as_asking(text, wanted):
    assert has_explicit_plan_intent(text) is wanted


@pytest.mark.parametrize("text", [WORK, "Refactor the importer", "Don't make a plan. " + WORK])
def test_work_is_done_directly_unless_a_plan_is_asked_for(settings, planned, text):
    aura, model = make_aura(settings, AIMessage("Here it is."), creative_process=True, plans_on_request=True)
    events = list(aura.stream(text))
    assert not planned and not plan_cards(events)
    assert [e.text for e in events if isinstance(e, Text)] == ["Here it is."] and model.agent_calls()


@pytest.mark.parametrize("text", ["/plan " + WORK, "Plan: " + WORK, "Make me a plan. " + WORK])
def test_asking_brings_the_plan_card(settings, planned, text):
    aura, _ = make_aura(settings, creative_process=True, plans_on_request=True)
    events = list(aura.stream(text))
    assert isinstance(events[0], Status) and len(plan_cards(events)) == 1
    assert len(planned) == 1 and "/plan" not in planned[0] and WORK in planned[0]


def test_the_command_alone_says_what_to_add(settings, planned):
    aura, model = make_aura(settings, creative_process=True, plans_on_request=True)
    (said,) = aura.stream("/plan")
    assert "/plan" in said.text and not planned and not model.agent_calls()


def test_a_plan_the_model_makes_unasked_is_refused_with_no_card(settings):
    plan = call("make_plan", goal="Compare the notes", steps=STEPS)
    aura, model = make_aura(settings, tool_turn(plan), AIMessage("Compared."), plans_on_request=True)
    events = list(aura.stream(WORK))
    assert not plan_cards(events) and not aura.toolbox.plans.active()
    assert "/plan" in str(model.calls[-1][-1].content)  # it is told to work directly
    assert [e.text for e in events if isinstance(e, Text)][-1] == "Compared."


def test_a_plan_the_model_makes_when_asked_has_its_card_and_starts_after_a_restart(settings):
    plan = call("make_plan", goal="Compare the notes", steps=STEPS)
    aura, _ = make_aura(settings, tool_turn(plan), plans_on_request=True)
    assert "make_plan" not in aura._visible_tool_names or aura._selection.visible is None
    (card,) = plan_cards(aura.stream("/plan " + WORK))
    assert "make_plan" in aura._visible_tool_names
    again, _ = make_aura(settings, AIMessage("Started."), fresh=False, plans_on_request=True)
    list(again.resume([True], approval_id=card.approval_id))
    assert again.toolbox.plans.active()


def test_the_question_about_the_finish_keeps_the_users_wish_for_a_plan(settings, monkeypatch):
    asked = []
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda text, *a, **k: asked.append(text) or _path(STEPS))
    aura, _ = make_aura(settings, creative_process=True, success_agreement=True, plans_on_request=True)
    (question,) = aura.stream("/plan improve my notes")
    assert "success" in question.text and not asked
    list(aura.stream("2"))
    assert len(asked) == 1 and "improve my notes" in asked[0] and "What success means" in asked[0]


def test_auras_instructions_say_the_same_as_the_code():
    from aura.persona import ORACLE_GUIDANCE

    assert "Work directly unless the user asks for a plan" in ORACLE_GUIDANCE and "/plan" in ORACLE_GUIDANCE
    assert "Use a plan for clear multi-step work" not in ORACLE_GUIDANCE


PLAN = {"goal": "Compare the notes", "steps": STEPS}


def turns(settings, *script, **kw):
    return make_aura(settings, *script, plans_on_request=True, **kw)[0]


def test_a_plan_request_stays_open_while_its_details_are_settled(settings):
    aura = turns(settings, AIMessage("Which notes?"), tool_turn(call("make_plan", **PLAN)),
                 tool_turn(call("make_plan", **PLAN)))
    assert not plan_cards(aura.stream("/plan a comparison of my notes"))
    assert plan_cards(aura.stream("notes.md and todo.md"))
    list(aura.resume([False]))
    assert plan_cards(aura.stream("Make step 2 smaller"))  # a denied card can be corrected


def test_a_new_chat_forgets_the_request(settings):
    aura = turns(settings, AIMessage("Which notes?"))
    list(aura.stream("/plan a comparison of my notes"))
    assert aura.toolbox.state.records(aura.PLAN_ASKED)
    aura.new_conversation()
    assert not aura.toolbox.state.records(aura.PLAN_ASKED)


def test_saying_yes_to_aura_s_offer_of_a_plan_is_asking(settings):
    aura = turns(settings, AIMessage("That has several parts. Do you want a structured plan first?"), tool_turn(call("make_plan", **PLAN)))
    assert not plan_cards(aura.stream("Sort out my workshop files"))
    assert plan_cards(aura.stream("Yes please"))


@pytest.mark.parametrize("closing", ["Never mind", "Do it without a plan", "Don't make a plan after all"])
def test_a_plan_request_ends_when_the_user_drops_it(settings, closing):
    aura = turns(settings, AIMessage("Which notes?"), tool_turn(call("make_plan", **PLAN)), AIMessage("Fine."))
    list(aura.stream("/plan a comparison of my notes"))
    assert not plan_cards(aura.stream(closing))


def test_a_plan_request_ends_once_its_plan_started_or_the_talk_goes_on(settings):
    aura = turns(settings, tool_turn(call("make_plan", **PLAN)), AIMessage("Started."))
    list(aura.stream("/plan a comparison of my notes"))
    list(aura.resume([True]))
    assert not aura._plan_wanted("Now read a.md", "Now read a.md")
    aura._plan_wanted("/plan x", "Plan: x")
    assert [aura._plan_wanted("and then?", "and then?") for _ in range(4)] == [True, True, True, False]


def test_a_restart_lets_in_no_plan_that_was_not_asked_for(settings):
    aura = turns(settings, tool_turn(call("create_folder", path="Plans-2027")))
    (card,) = [e for e in aura.stream("Make a folder for next year.") if isinstance(e, ApprovalNeeded)]
    again = turns(settings, tool_turn(call("make_plan", **PLAN)), AIMessage("Made it."), fresh=False)
    assert not plan_cards(again.resume([True], approval_id=card.approval_id))


def test_a_message_about_a_plan_lets_the_model_propose_one(settings):
    aura = turns(settings, tool_turn(call("make_plan", **PLAN)))
    assert plan_cards(aura.stream("It would be good to have some kind of plan here."))
