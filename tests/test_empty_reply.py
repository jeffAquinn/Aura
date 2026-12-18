"""A local model that says nothing at all: asked again, and never a silent end (live run of 2026-12-18)."""

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage

from aura.brain import Status, Text
from aura.middleware import EMPTY_LINE, EMPTY_THOUGHTS, EmptyReplyRetry
from aura.model_replies import RETRY_WITHIN
from aura.model_routing import ModelChoice

NOTHING = "\n\n\n"


def said(events):
    return "".join(e.text for e in events if isinstance(e, Text))


def empties(aura):
    return [(e["times"], e["answered"]) for e in aura.toolbox.audit.entries() if e["event"] == "model_reply_empty"]


def test_an_empty_reply_after_a_tool_is_asked_for_again(settings):
    aura, model = make_aura(settings, tool_turn(call("list_vault")), AIMessage(NOTHING), AIMessage(""), AIMessage("Two notes."))
    assert said(aura.stream("What is in my vault?")).strip() == "Two notes."
    first, retry = model.agent_calls()[1], model.agent_calls()[3]
    assert len(model.agent_calls()) == 4 and retry[:-1] == first and retry[-1].content == EMPTY_LINE  # no tool run twice
    kept = aura._agent.get_state(aura._config).values["messages"]
    assert [m.text.strip() for m in kept if isinstance(m, AIMessage)] == ["", "Two notes."]  # the empty ones aren't kept
    assert EMPTY_LINE not in str(kept)  # nor is Aura's line to the model: the user didn't write it
    assert empties(aura) == [(2, True)]


def test_a_model_that_stays_empty_is_never_a_silent_end(settings):
    aura, model = make_aura(settings, *[AIMessage(NOTHING)] * 9)
    text = said(aura.stream("hello"))
    assert "empty answer (tries: 4)" in text and "go on" in text and len(model.agent_calls()) == 4
    assert empties(aura) == [(4, False)] and not aura.awaiting_approval


def test_an_ordinary_reply_or_tool_call_is_asked_for_once(settings):
    aura, model = make_aura(settings, tool_turn(call("list_vault")), AIMessage("Done."))
    list(aura.stream("What is in my vault?"))
    assert len(model.agent_calls()) == 2 and empties(aura) == []


class Request:
    def __init__(self, model_settings=None, model=None, messages=()):
        self.model_settings, self.model, self.messages = model_settings or {}, model, list(messages)

    def override(self, model_settings, messages):
        return Request(model_settings, self.model, messages)


def settings_sent(provider, request, *replies, **kw):
    sent, replies = [], list(replies)
    retry = EmptyReplyRetry(lambda: provider, lambda: "m", frozenset({"omlx", "ollama"}), **kw)
    retry.wrap_model_call(request, lambda r: sent.append(r.model_settings) or replies.pop(0))
    return sent


def test_on_omlx_the_loop_is_cut_short_and_only_a_retry_changes_the_sampling():
    model = type("M", (), {"extra_body": {"top_k": 64}})()
    first, second = settings_sent("omlx", Request({"extra_body": {"max_tokens": 9}, "stop": ["END"]}, model), AIMessage(""), AIMessage("ok"))
    assert first == {"extra_body": {"max_tokens": 9}, "stop": ["END", EMPTY_THOUGHTS]}
    assert second["extra_body"] == {"repetition_penalty": 1.1, "top_k": 64, "max_tokens": 9}


def test_the_users_own_repeat_penalty_stays(settings):
    from aura.model_settings import request_options

    body = request_options(settings, ModelChoice("omlx", "m"), {"repeat_penalty": 1.3}, 32_768)["extra_body"]  # as Aura sends it
    _, second = settings_sent("omlx", Request({"extra_body": body}), AIMessage(""), AIMessage("ok"))
    assert second["extra_body"] == body and body["repetition_penalty"] == 1.3


def test_a_slow_empty_reply_is_not_asked_for_again(monkeypatch):
    clock = iter([0.0, RETRY_WITHIN + 1])
    monkeypatch.setattr("aura.middleware.monotonic", lambda: next(clock))
    assert len(settings_sent("ollama", Request(), AIMessage(""), AIMessage("ok"))) == 1


def test_a_request_aura_said_it_wont_retry_is_sent_once():
    assert len(settings_sent("omlx", Request(), AIMessage(""), AIMessage("ok"), may_retry=lambda: False)) == 1


def test_each_retry_is_announced(settings):
    aura, _ = make_aura(settings, AIMessage(""), AIMessage("Hello."))
    assert any(isinstance(e, Status) and "empty answer" in e.text for e in aura.stream("hello"))


@pytest.mark.parametrize("provider, calls", [("ollama", 2), ("anthropic", 1)])
def test_other_providers_get_no_new_settings_and_a_cloud_model_no_second_call(provider, calls):
    assert settings_sent(provider, Request({"a": 1}), AIMessage(""), AIMessage("ok")) == [{"a": 1}] * calls


def test_a_plan_goes_on_after_an_empty_reply(settings):
    steps = [{"does": "List the vault", "tool": "list_vault", "done_when": "listed"}, {"does": "List it again", "tool": "list_vault", "done_when": "listed"}]
    criteria = [{"kind": "judged", "says": "both lists are the same"}]
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="Look twice", steps=steps, criteria=criteria)), tool_turn(call("list_vault")),
                        AIMessage(NOTHING), tool_turn(call("list_vault", path=".")), AIMessage("Both listed."), guided_path=True)
    list(aura.stream("Look at my vault twice"))
    if aura.awaiting_approval:
        list(aura.resume([True]))
    assert [s.status for s in aura.toolbox.plans.newest().steps.values()] == ["done", "done"] and empties(aura) == [(1, True)]
