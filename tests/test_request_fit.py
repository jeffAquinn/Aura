"""Every model call is fitted to the window before it is sent (context-budgeting-design.md, C2):
system prompt, tool schemas, messages and a reply reserve. Nothing here is a fixed size: each
number follows the window in use (B10)."""

import dataclasses

from conftest import make_aura, tool_turn
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from aura.brain import Text
from aura.middleware import CUT_TO_FIT, fit_request, reply_settings, request_tokens
from aura.model_routing import ModelChoice
from aura.model_settings import reply_tokens

QWEN = ModelChoice("ollama", "qwen3.5:9b")
SYSTEM = SystemMessage("You are Aura. " + "rule " * 400)
TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read a file. " * 20,
                                           "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]


def conversation(result_chars: int) -> list:
    return [HumanMessage("Read the report."),
            AIMessage("", tool_calls=[{"name": "read_file", "args": {"path": "report.md"}, "id": "c1"}]),
            ToolMessage("line of the report\n" * (result_chars // 19), tool_call_id="c1", name="read_file")]


def fitting(settings, **overrides):
    return dataclasses.replace(settings, fit_requests=True, **overrides)


def test_a_request_that_fits_is_sent_whole_with_the_reply_capped_to_what_is_left():
    messages = conversation(2_000)
    fitted, decision = fit_request(SYSTEM, TOOLS, messages, window=8192, reply_cap=4096)
    assert fitted == messages and not decision.cut and not decision.refused
    assert decision.prompt + decision.reply <= 8192
    assert decision.reply == min(4096, 8192 - decision.prompt)


def test_the_tool_schemas_and_system_prompt_count():
    bare = request_tokens(None, [], conversation(400))
    assert request_tokens(SYSTEM, [], conversation(400)) > bare + 300
    assert request_tokens(None, TOOLS, conversation(400)) > bare + 50


def test_an_oversized_tool_result_is_cut_with_a_marker_and_the_original_is_left_alone():
    messages = conversation(60_000)  # about 15k tokens: over a 8k window by itself
    fitted, decision = fit_request(SYSTEM, TOOLS, messages, window=8192, reply_cap=2048)
    assert decision.cut == 1 and not decision.refused
    assert decision.prompt + decision.reply <= 8192 and decision.reply >= 8192 // 16
    assert CUT_TO_FIT.split("{")[0] in fitted[2].content and len(fitted[2].content) < 60_000
    assert fitted[2].tool_call_id == "c1" and fitted[:2] == messages[:2]  # the pair stays whole
    assert len(messages[2].content) >= 59_000  # only the request's copy was cut


def test_the_largest_results_are_cut_first_and_small_ones_are_kept():
    messages = [*conversation(40_000), ToolMessage("ok", tool_call_id="c2", name="list_vault")]
    fitted, decision = fit_request(SYSTEM, TOOLS, messages, window=8192, reply_cap=1024)
    assert decision.cut == 1 and fitted[3].content == "ok"


def test_a_prompt_that_cannot_fit_is_refused_with_its_sizes_and_no_text():
    huge = [HumanMessage("word " * 20_000)]  # no tool result to cut
    fitted, decision = fit_request(SYSTEM, TOOLS, huge, window=4096, reply_cap=1024)
    assert decision.refused and decision.prompt > 4096 and fitted == huge


def test_a_missing_usage_report_is_covered_by_a_margin_and_a_report_corrects_it():
    messages = conversation(2_000)
    _, unreported = fit_request(SYSTEM, TOOLS, messages, window=8192, reply_cap=4096)
    _, exact = fit_request(SYSTEM, TOOLS, messages, window=8192, reply_cap=4096, ratio=1.0)
    assert unreported.prompt > exact.prompt  # the estimate is padded until a server says otherwise
    _, heavy = fit_request(SYSTEM, TOOLS, messages, window=8192, reply_cap=4096, ratio=1.6)
    assert heavy.prompt > unreported.prompt and heavy.prompt + heavy.reply <= 8192


def test_the_reply_reserve_is_a_share_of_the_window_not_a_fixed_number(settings):
    auto = dataclasses.replace(settings, max_reply_tokens=None, omlx_max_reply_tokens=None)
    assert reply_tokens(auto, QWEN, {}, 32768) == 8192
    assert reply_tokens(auto, QWEN, {}, 4096) == 1024
    assert reply_tokens(auto, ModelChoice("omlx", "some-model"), {}, 65536) == 16384
    assert reply_tokens(auto, QWEN, {"max_reply_tokens": 2048}, 32768) == 2048  # the user's number is a cap
    assert reply_tokens(auto, QWEN, {"max_reply_tokens": 30000}, 32768) == 16384  # never over half the window
    assert reply_tokens(auto, ModelChoice("anthropic", "claude-sonnet-5-5"), {}, None) == 8192  # cloud: its own


def test_the_reply_cap_joins_the_models_own_request_fields():
    from types import SimpleNamespace

    def Local():
        return SimpleNamespace(extra_body={"top_k": 20, "max_tokens": 8192})

    assert reply_settings(Local(), {}, 1500) == {"extra_body": {"top_k": 20, "max_tokens": 1500}}
    assert reply_settings(Local(), {"extra_body": {"min_p": 0.1}}, 9000) == {
        "extra_body": {"top_k": 20, "min_p": 0.1, "max_tokens": 8192}}  # never above the model's own cap
    assert reply_settings(object(), {}, 1500) == {"max_tokens": 1500}


def test_every_captured_request_fits_when_the_history_holds_large_tool_results(settings):
    # One result of about 8.5k tokens in a 16k window: under the compaction trigger (60% of the
    # window), but with Aura's own prompt and a reply it can't be sent whole.
    aura, model = make_aura(fitting(settings, context_tokens=16_000), AIMessage("Summary of the notes."))
    history = [HumanMessage("Read the note."),
               AIMessage("", tool_calls=[{"name": "read_file", "args": {"path": "n.md"}, "id": "r0"}]),
               ToolMessage("a line of the big note\n" * 1_620, tool_call_id="r0", name="read_file")]
    aura._agent.update_state(aura._config, {"messages": [*history, AIMessage("I read it.")]})
    events = list(aura.stream("Now summarize them."))
    assert any(isinstance(e, Text) and "Summary" in e.text for e in events)
    (decision,) = aura.request_fit.decisions
    assert decision.prompt + decision.reply <= decision.window == 16_000 and not decision.refused
    assert decision.cut == 1 and decision.reply >= 16_000 // 16
    sent = [m for m in model.agent_calls()[-1] if isinstance(m, ToolMessage)]
    assert sum(CUT_TO_FIT.split("{")[0] in m.content for m in sent) == decision.cut
    kept = [m for m in aura._agent.get_state(aura._config).values["messages"] if isinstance(m, ToolMessage)]
    assert len(kept) == 1 and all(CUT_TO_FIT.split("{")[0] not in str(m.content) for m in kept)  # the conversation keeps them whole
    cut = [e for e in aura.toolbox.audit.entries() if e["event"] == "context_request_cut"]
    assert len(cut) == 1 and cut[0]["results_cut"] == decision.cut and "big note" not in str(cut[0])


def test_a_request_is_fitted_again_after_an_approval_resume(settings):
    from conftest import approving

    s = fitting(settings, context_tokens=32_000)
    aura, _ = make_aura(s, tool_turn({"name": "web_search", "args": {"query": "london weather"}, "id": "w1"}),
                            AIMessage("It is raining."))
    events = approving(aura, aura.stream("What's the weather in London?"))
    assert any(isinstance(e, Text) and "raining" in e.text for e in events)
    assert len(aura.request_fit.decisions) == 2  # the call before the card, and the one after Allow
    assert all(d.prompt + d.reply <= d.window for d in aura.request_fit.decisions)


def test_a_fixed_prompt_larger_than_the_window_gets_a_plain_refusal_and_no_model_call(settings):
    aura, model = make_aura(fitting(settings, context_tokens=4_096))
    events = list(aura.stream("hello"))
    text = " ".join(e.text for e in events if isinstance(e, Text))
    assert "too large" in text and "4,096" in text and "larger context" in text
    assert model.agent_calls() == []
    refused = [e for e in aura.toolbox.audit.entries() if e["event"] == "context_request_refused"]
    assert len(refused) == 1 and refused[0]["window"] == 4096 and "hello" not in str(refused[0])


def test_a_cloud_model_is_never_fitted(settings):
    aura, model = make_aura(fitting(settings))
    aura._budget = None  # a cloud model: its provider owns the window
    list(aura.stream("hello"))
    assert aura.request_fit.decisions == [] and len(model.agent_calls()) == 1


def test_a_guessed_window_never_refuses_and_the_runtime_is_asked_again(settings, monkeypatch):
    """Aura's own prompt is larger than the fallback. Before Ollama has loaded the model nothing is
    known, so the first request goes through and loads it; after that its real window is used."""
    import aura.brain as brain_module

    auto = fitting(settings, context_tokens=None, max_reply_tokens=None)
    aura, model = make_aura(auto)
    assert aura._budget_source == "fallback" and aura._fit_window() is None
    list(aura.stream("hello"))
    assert len(model.agent_calls()) == 1 and aura.request_fit.decisions == []  # sent, unchecked
    aura._injected_model = False  # from here on, as with a real Ollama
    monkeypatch.setattr(brain_module, "ollama_quantization", lambda _s, name: "Q4_K_M")
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, name: None)  # still not loaded
    assert aura._fit_window() is None
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, name: 32768)  # loaded by that request
    assert aura._fit_window() == 32768


def test_a_guessed_window_limits_nothing_in_the_composer(settings):
    # Code review (2026-12-06): validation enforced the 8,192 guess, which Aura's own prompt nearly
    # fills, so a fresh install could type 3,870 characters and was later refused everything.
    aura, _ = make_aura(fitting(settings, context_tokens=None, max_reply_tokens=None))
    capacity = aura.chat_input_capacity()
    assert capacity["context_tokens"] is None and capacity["max_characters"] is None and capacity["estimated"]
    aura.validate_chat_input("word " * 5_000)  # nothing known: not refused
    known, _ = make_aura(fitting(settings, context_tokens=16384))
    assert known.chat_input_capacity()["context_tokens"] == 16384


def test_a_reply_to_a_cut_request_is_marked_and_its_count_is_not_taken_for_the_fixed_prompt(settings):
    # Code review (2026-12-06): the server's count of a shortened request, less the uncut history,
    # understated Aura's fixed prompt.
    from aura.middleware import REQUEST_CUT

    aura, _ = make_aura(fitting(settings, context_tokens=16_000), AIMessage("Summary."), report_usage=True)
    history = [HumanMessage("Read the note."),
               AIMessage("", tool_calls=[{"name": "read_file", "args": {"path": "n.md"}, "id": "r0"}]),
               ToolMessage("a line of the big note\n" * 1_620, tool_call_id="r0", name="read_file")]
    aura._agent.update_state(aura._config, {"messages": [*history, AIMessage("I read it.")]})
    list(aura.stream("Now summarize it."))
    assert aura.request_fit.decisions[-1].cut == 1
    messages = aura._agent.get_state(aura._config).values["messages"]
    assert messages[-1].response_metadata.get(REQUEST_CUT) is True and messages[-1].usage_metadata
    assert aura._summarization._last_reported(messages) is None
    from aura.model_advice import ESTIMATED_OVERHEAD

    aura.fit.overhead = None
    assert aura._task_need([]).overhead == ESTIMATED_OVERHEAD
