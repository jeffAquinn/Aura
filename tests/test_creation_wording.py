"""How Aura talks while someone is making something: she asks about what it should do, fills in
what is missing as choices, and reports what now works (the user's direction, 2026-12-31: from
technician to director, for a game, a book or anything else, whether they want to learn how it is
made or only to make it).

These tests hold the instructions to that. They can't show how a model follows them: that is seen
in real conversations, which the roadmap's stage for this names.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from aura import persona
from aura.persona import (
    CONSTITUTION,
    CORE_RULES,
    CREATION_GUIDANCE,
    CREATION_GUIDANCE_IN_CREATE,
    TRINITY_GUIDANCE,
    system_prompt,
)

DAY = date(2026, 12, 31)


def _flat(text: str) -> str:
    return " ".join(text.split())


GUIDANCE = _flat(CREATION_GUIDANCE)

# Each rule the user approved, by the words that carry it.
RULES = {
    "the first question": "ask once whether they want to just make it or to learn how it is made as you go",
    "the answer is kept": "Keep to that answer for the rest of the project",
    "it can change": "change it the moment they say so",
    "what, never how": "Ask what it should do, how it should behave or feel, and who it is for",
    "one choice at a time": "One choice at a time",
    "options and a default": "two or three concrete options and the one you would start with",
    "missing pieces": "name what is still undecided as a choice about the thing itself",
    "outcomes": "say what now exists and what they can do with it",
    "then the next decision": "then offer the next decision",
    "the how stays out": "Leave out file names, data formats, tools and the steps you took",
    "learning adds the how": "add a short account of how it works after the outcome",
    "any kind of work": "a game, an app, a book, a plan or anything else",
    "writing is hers, outside Create": "Outside a Create session you write the drafts yourself",
    "never asked twice": "never ask twice",
    "an answer she can't see": "carry on as just make it, say so in one line the first time",
    "one question a reply": "as the one question of that reply",
}


@pytest.mark.parametrize("rule", sorted(RULES))
def test_the_guidance_holds_each_rule(rule):
    assert RULES[rule] in GUIDANCE, rule


def test_what_must_stay_in_view_is_never_abstracted_away():
    # The shield is from the how, never from what the person is agreeing to.
    for kept in ("an approval", "a cost", "anything leaving this Mac", "a failure"):
        assert kept in GUIDANCE, kept
    assert "in plain words, whichever they chose" in GUIDANCE
    assert "Understanding is never permission" in GUIDANCE


def test_an_outcome_is_only_reported_once_it_is_confirmed():
    assert "only once a check or a tool result shows it" in GUIDANCE
    assert "say what is not working yet" in GUIDANCE


def test_it_is_additive_and_changes_no_permanent_rule():
    assert "additive guidance, not a permission layer" in GUIDANCE
    for trinity in (False, True):
        prompt = system_prompt(DAY, "test", Path("/tmp/vault"), trinity=trinity)
        assert CREATION_GUIDANCE in prompt
        assert CONSTITUTION in prompt
        # The constitution comes before it and the core rules after: what the model weighs most is unchanged.
        assert prompt.index(CONSTITUTION) < prompt.index(CREATION_GUIDANCE) < prompt.index("Core rules (permanent")
    assert "CREATION" not in CORE_RULES and "director" not in CONSTITUTION.lower()


def test_it_is_for_projects_and_leaves_plain_requests_alone():
    # Code review, 2026-12-31: "anything else" would have met "draft an email" with an interview.
    assert "a project the user is making with you over several turns" in GUIDANCE
    assert "A quick fact, a summary or a one-step action is not a creation" in GUIDANCE
    assert "neither is a single chart, email, note or file they ask for: do those directly" in GUIDANCE
    assert "if their goal itself is unclear, ask about the goal first" in GUIDANCE


def test_the_how_is_left_out_of_talk_about_the_project_and_nowhere_else():
    # A review that named no file, or an approval that hid what runs, would be the shield turned on the user.
    assert "This is for what you tell them about their project" in GUIDANCE
    assert "anything they must approve still name the files, the evidence and what will run" in GUIDANCE


def test_in_a_create_session_nobody_is_told_to_write_files():
    # Trinity can't change files. Under Claude Code her prompt is her own, and it holds only the
    # sentence that is true of a Create session (Aura's review of packet 38).
    in_create = _flat(CREATION_GUIDANCE_IN_CREATE)
    assert "You change no file: the writing goes to Neo by handoff" in in_create
    assert "write the drafts yourself" not in in_create
    assert "{writing}" not in CREATION_GUIDANCE + CREATION_GUIDANCE_IN_CREATE
    # Apart from that sentence and how each keeps the record (ticket J4), it is the same text.
    def rest(text: str, record: str, writing: str) -> str:
        return text.replace(record, "").replace(writing, "")

    from aura import persona

    assert rest(CREATION_GUIDANCE, persona._RECORD_BY_TOOL, persona._WRITES_HERSELF) == rest(
        CREATION_GUIDANCE_IN_CREATE, persona._RECORD_BY_BLOCK, persona._WRITING_GOES_TO_NEO)
    # Aura's own prompt keeps one text in both modes: Trinity's guidance is only ever added to it
    # (tests/test_trinity.py). So that text says where the sentence applies, and Trinity's guidance
    # says what holds in a session.
    aura, as_trinity = (system_prompt(DAY, "test", Path("/tmp/vault"), trinity=mode) for mode in (False, True))
    assert as_trinity.replace(TRINITY_GUIDANCE + "\n\n", "") == aura
    assert "Outside a Create session you write the drafts yourself" in GUIDANCE
    assert "In a Create session you change no file, for writing as for code" in _flat(TRINITY_GUIDANCE)


def test_trinity_says_what_the_user_will_get_before_any_handoff_or_plan():
    trinity = _flat(TRINITY_GUIDANCE)
    assert "What you'll get:" in trinity
    assert "Before a handoff or a plan" in trinity
    assert "the technical brief for Neo" in trinity
    # The block is what the user approves: nothing tells them they may skip it (code review, 2026-12-31).
    assert "need not read" not in trinity
    assert "it is what the user approves" in trinity
    assert "what approving it will run or install" in trinity
    # The review keeps its files and evidence, and the outcome comes after it.
    assert "after the review itself, which names its files and evidence as before" in trinity
    # The blocks the server reads are as they were.
    for marker in (persona.NEO_HANDOFF_START, persona.NEO_HANDOFF_END, persona.NEO_PLAN_START, persona.NEO_PLAN_END):
        assert marker in TRINITY_GUIDANCE
    for line in ("Goal: one sentence", "Scope: the files or folders Neo may change", "Check: one shell command"):
        assert line in TRINITY_GUIDANCE, line


def test_a_request_from_the_server_is_never_answered_with_the_first_question():
    # The server asks Trinity for a plan at the start of a creation, which is when the first question
    # would be asked: that question in reply would leave no plan to show.
    trinity = _flat(TRINITY_GUIDANCE)
    assert "A request from Aura's server" in trinity
    assert "Never answer one with the just-make-it-or-learn question" in trinity
    assert "Ask it only in reply to a message of theirs" in GUIDANCE


def test_what_done_means_may_still_be_asked_of_a_server_request():
    # Aura's review of packet 38: "never answer one with a question" contradicted two rules that tell
    # Trinity to ask what done means, and would have led to a made-up goal check. Both rules must be
    # in her prompt together, and so must the server's own request.
    from aura import neo_plan

    trinity = _flat(TRINITY_GUIDANCE)
    assert "The one question you may return in its place is what done means, when the goal doesn't say" in trinity
    assert "If the goal doesn't say what done means, ask the user for it instead of guessing a check" in trinity
    assert "Never answer one with a question for the user" not in trinity
    request = _flat(neo_plan.plan_request("a word counter", "feature", [], []))
    assert "doesn't say what done means, ask the user for it instead of planning" in request


def test_for_a_plan_the_paragraph_is_the_plans_own_few_lines():
    trinity = _flat(TRINITY_GUIDANCE)
    assert "this paragraph is the few lines the plan's own rule asks for" in trinity
    assert "write no second summary" in trinity


def test_the_paragraph_goes_above_the_markers_and_a_plan_under_it_still_reads():
    from test_neo_plan import plan_text

    from aura import neo_plan

    assert "above the opening marker, never between the markers" in _flat(TRINITY_GUIDANCE)
    plain = neo_plan.parse(plan_text())
    assert plain is not None
    said = ("What you'll get: a word counter you can run on any note. It tells you how many words a file has.\n\n"
            "The technical brief for Neo follows. Approving it will run its checks in Aura's check container.\n\n")
    with_paragraph = neo_plan.parse(said + plan_text())
    assert with_paragraph is not None
    assert with_paragraph.goal_check == plain.goal_check
    assert [ticket.handoff for ticket in with_paragraph.tickets] == [ticket.handoff for ticket in plain.tickets]


def test_trinity_under_claude_code_carries_the_same_guidance():
    # Trinity's own prompt is built apart from Aura's (trinity_agent.py): it must hold the guidance too.
    import inspect

    from aura import trinity_agent

    assert "CREATION_GUIDANCE" in inspect.getsource(trinity_agent)
    source = inspect.getsource(trinity_agent.TrinityAgent)
    assert "{CREATION_GUIDANCE_IN_CREATE}" in source and "{CREATION_GUIDANCE}" not in source


def test_the_guidance_keeps_its_own_rule_about_plain_words():
    # What Aura is told to keep from the user isn't how she is told it either: no engineering terms
    # as instructions to use, and no dashes or filler (the unslop rules apply to her instructions too).
    for word in ("schema", "JSON", "API", "backend", "database"):
        assert word not in CREATION_GUIDANCE, word
    assert " — " not in CREATION_GUIDANCE and " – " not in CREATION_GUIDANCE


def test_the_guidance_is_short_enough_to_be_read_every_turn():
    assert len(CREATION_GUIDANCE) < 4200, len(CREATION_GUIDANCE)
