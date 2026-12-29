"""Synthetic conversations. No Aura runtime, credentials, model or Vault required."""

import pytest
from creation_rehearsal import Session, Step, interact


@pytest.mark.parametrize(("events", "expected", "grant"), [
    (["ready"], Step.BRIEF, False),
    (["missing"], Step.SETUP, False),
    (["ready", "accept brief", "edit"], Step.BRIEF, False),
    (["missing", "simulate", "offline"], Step.CLARIFY, False),
    (["missing", "simulate", "sample and possible charge"], Step.DECIDE, False),
    (["missing", "simulate", "sample and possible charge", "decline"], Step.DRAFT, False),
    (["missing", "simulate", "sample and possible charge", ""], Step.PAUSED, False),
    (["missing", "simulate", "sample and possible charge", "allow once"], Step.DONE, True),
])
def test_rehearsal(events, expected, grant):
    session = Session()
    for event in events:
        session = session.answer(event, card=session.card)
    assert session.step is expected
    assert session.simulated_grant is grant


def test_topic_depth_cannot_skip_a_check():
    s = Session().answer("missing").answer("simulate")
    s = s.answer("short permissions").answer("teach storage")
    assert (s.permissions, s.storage) == ("short", "deep")
    assert s.answer("allow once").step is Step.CHECK
    assert not s.answer("allow once").simulated_grant
    assert s.answer("sample and possible charge").step is Step.DECIDE


@pytest.mark.parametrize("stop", ["decline", "stop", "", "   ", "edit", "offline", "maybe"])
def test_late_allow_cannot_revive_a_stopped_or_interrupted_request(stop):
    s = Session().answer("missing").answer("simulate").answer("sample and possible charge")
    s = s.answer(stop).answer("allow once", card=s.card)
    assert not s.simulated_grant
    assert s.step in (Step.DRAFT, Step.PAUSED, Step.CLARIFY, Step.BRIEF)


def decision():
    return Session().answer("missing").answer("simulate").answer("sample and possible charge")


def test_edit_replaces_request_even_when_text_is_restored():
    first = decision()
    edited = first.answer("edit").answer("brief: Two teams")
    assert edited.brief == "Two teams"
    assert first.card and edited.card is None
    second = edited.answer("accept brief").answer("simulate").answer("sample and possible charge")
    assert second.card and second.card != first.card
    third = second.answer("edit").answer("brief: " + first.brief).answer("accept brief")
    third = third.answer("simulate").answer("sample and possible charge")
    assert third.card != first.card
    for old in (None, first.card, second.card):
        assert not third.answer("allow once", card=old).simulated_grant
    assert third.answer("allow once", card=third.card).simulated_grant


def test_retry_replaces_request():
    s = decision()
    fresh = s.answer("").answer("retry").answer("simulate").answer("sample and possible charge")
    assert fresh.step is Step.DECIDE and fresh.card
    assert not fresh.answer("allow once", card=s.card).simulated_grant


def run_script(*events):
    inputs = iter(events)
    output = []
    state = interact(lambda: next(inputs), output.append)
    return state, "\n".join(output)


def test_interactive_brief_and_topic_structure():
    state, output = run_script("ready", "brief: Four players", "short permissions",
                               "teach storage", "accept brief", "finish")
    assert state.brief == "Four players" and "Four players" in output
    assert list(state.lesson("storage")) == ["what", "why", "try"]
    assert list(state.lesson("permissions")) == ["what"]
    assert list(Session().lesson("storage")) == ["what", "why"]
    assert not state.simulated_grant


def test_expert_must_see_both_checks():
    state, output = run_script("short storage", "short permissions", "missing", "simulate",
                               "sample and possible charge", "decline")
    assert "[CHECK]" in output and "[DECIDE]" in output
    assert not state.simulated_grant


@pytest.mark.parametrize("end", [[], [""], ["   "]])
def test_interactive_empty_or_exhausted_input_pauses(end):
    s, _ = run_script("missing", "simulate", "sample and possible charge", *end)
    assert s.step is Step.PAUSED and not s.simulated_grant


def test_interactive_stale_reply_and_explicit_grant(monkeypatch):
    from uuid import UUID

    ids = iter([UUID(int=i << 96) for i in range(1, 6)])
    monkeypatch.setattr("creation_rehearsal.uuid4", lambda: next(ids))
    prefix = ["missing", "simulate", "sample and possible charge"]
    current = "000000010000"
    assert run_script(*prefix, f"allow once {current}")[0].simulated_grant
    assert not run_script(*prefix, "allow once")[0].simulated_grant
    assert not run_script(*prefix, "edit", "brief: Three teams", "accept brief", "simulate",
                          "sample and possible charge", "allow once 000000030000")[0].simulated_grant
