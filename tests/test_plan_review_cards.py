"""A review card's Continue and Stop act on the plan that holds the review the card names (packet 26).

A review card is matched to its step by the step's id. A re-plan now keeps the review that is up, id and all,
so a card shown for it before the re-plan still names its step: Continue passes the review the user saw. A card
whose step is in no active plan does nothing, Stop included: with no step to tie it to a plan, a Stop would end
whichever plan happened to be running (the code review of this packet's first build, which did that).
"""

from __future__ import annotations

import dataclasses

from conftest import make_aura

from aura.plans import make
from aura.tools.plans import REVIEW_TOOL

STEPS = [{"does": "Find the notes", "tool": "search_vault", "done_when": "listed"},
         {"does": "Check the outline with the user", "tool": "review", "done_when": "the user said go on"}]


def running(settings):
    aura, _ = make_aura(dataclasses.replace(settings, guided_path=True))
    plan = make("Write a note", STEPS, {"search_vault"}, criteria=[{"kind": "judged"}])
    aura.toolbox.plans.create(plan)
    return aura


def test_stop_on_a_card_whose_review_step_is_in_no_plan_stops_nothing(settings):
    aura = running(settings)
    aura._plan_steps.answered(REVIEW_TOOL, False, {"step": "s9"})  # no such step: a card from some other plan
    assert not aura.toolbox.plans.newest().stopped


def test_continue_on_a_card_whose_review_step_is_gone_passes_nothing(settings):
    aura = running(settings)
    before = aura.toolbox.plans.newest().to_dict()
    aura._plan_steps.answered(REVIEW_TOOL, True, {"step": "s9"})
    after = aura.toolbox.plans.newest()
    assert not after.stopped and {i: s["status"] for i, s in ((s["id"], s) for s in after.to_dict()["steps"])} == \
        {s["id"]: s["status"] for s in before["steps"]}


def test_stop_on_the_waiting_reviews_own_card_stops_the_plan_as_before(settings):
    aura = running(settings)
    store = aura.toolbox.plans

    def to_the_review(p):
        p.start("s1")
        p.finish("s1", "done", "three notes", evidence="call-1")
        p.start("s2")
        p.wait("s2")

    store.change(store.newest().id, to_the_review)
    links = len(aura.toolbox.lineage.links()) if hasattr(aura.toolbox.lineage, "links") else None
    aura._plan_steps.answered(REVIEW_TOOL, False, {"step": "s2"})
    assert store.newest().stopped
    # A Stop adds no words to the plan, so it links nobody into it (code review, packet 26).
    assert links is None or len(aura.toolbox.lineage.links()) == links


def test_continue_on_the_card_shown_before_a_replan_passes_the_review_the_user_saw(settings):
    """Aura on packet 26: the re-plan keeps the review that is up, id and all, so the card the user was shown
    for it still names a step, and their Continue passes that review, not a second identical card."""
    from aura.plans import Ruling

    aura, _ = make_aura(dataclasses.replace(settings, guided_path=True))
    steps = [{"does": "Find the notes", "tool": "search_vault", "done_when": "listed"},
             {"does": "Fetch a source", "tool": "web_search", "done_when": "fetched"},
             {"does": "Check the outline with the user", "tool": "review", "done_when": "the user said go on", "after": [1]}]
    tools = {"search_vault", "web_search"}
    store = aura.toolbox.plans
    store.create(make("Write a note", steps, tools, criteria=[{"kind": "file_exists", "path": "a.md"}]))

    def to_a_replan_with_the_card_up(p):
        p.start("s1")
        p.finish("s1", "done", "three notes", evidence="call-1")
        p.start("s2")
        p.start("s3")
        p.wait("s3")  # the review's card is on screen
        p.finish("s2", "failed", "the site was down")
        p.retry("s2", Ruling("s2", "another site", "the first was down", "a weaker source"))
        p.start("s2")
        p.finish("s2", "failed", "the page was empty")
        p.replan(make("Write a note", [{"does": "Ask if it is fine", "tool": "review", "done_when": "yes"},
                                       {"does": "Fetch another source", "tool": "web_search", "done_when": "fetched", "after": [1]}],
                      tools), Ruling("s2", "another source", "two sites failed", "a weaker note"))

    store.change(store.newest().id, to_a_replan_with_the_card_up)
    assert store.newest().steps["s3"].status == "waiting"
    aura._plan_steps.answered(REVIEW_TOOL, True, {"step": "s3"})  # Continue on the card shown before the re-plan
    after = store.newest()
    assert after.steps["s3"].status == "done" and after.steps["s3"].does == "Check the outline with the user"
    assert not after.stopped
