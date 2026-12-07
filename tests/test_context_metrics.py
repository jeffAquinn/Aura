"""A turn's context cost is recorded with sizes and times only, and steers the next turn
(context-budgeting-design.md, C6 and C7)."""

import dataclasses

from conftest import make_aura
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from aura.context_meter import LOWEST, REPLY_SECONDS, ROOMY_CALLS, ContextMeter
from aura.model_routing import ModelChoice


def fitting(settings, **overrides):
    return dataclasses.replace(settings, fit_requests=True, **overrides)


def turns(aura):
    return [e for e in aura.toolbox.audit.entries() if e["event"] == "context_turn"]


def test_each_turn_records_its_sizes_and_times_and_no_text(settings):
    aura, _ = make_aura(fitting(settings, context_tokens=32_000), AIMessage("The harbour master is Ines."), report_usage=True)
    list(aura.stream("Who is the harbour master at Port Lockroy?"))
    (entry,) = turns(aura)
    assert entry["window"] == 32_000 and entry["source"] == "cap" and entry["calls"] == 1
    assert entry["model"] == aura.active_model.model and entry["provider"] == "ollama"
    assert entry["prompt_tokens"] > 0 and entry["fitted_prompt_tokens"] > 0 and entry["reply_tokens"] > 0
    assert entry["seconds"] >= 0 and entry["pressure"] == 1.0
    text = str(entry)
    assert "harbour" not in text and "Ines" not in text and "Lockroy" not in text
    allowed = {"event", "ts", "time", "actor", "prev", "model", "provider", "window", "source", "calls", "prompt_tokens",
               "output_tokens", "prompt_seconds", "seconds", "fitted_prompt_tokens", "reply_tokens", "pressure",
               "tokens_per_second", "results_cut", "refused", "compactions", "summary_tokens", "summary_seconds"}
    assert set(entry) <= allowed, set(entry) - allowed


def test_a_cut_request_is_counted_and_raises_the_pressure(settings):
    aura, _ = make_aura(fitting(settings, context_tokens=16_000), AIMessage("Summary."))
    history = [HumanMessage("Read the note."),
               AIMessage("", tool_calls=[{"name": "read_file", "args": {"path": "n.md"}, "id": "r0"}]),
               ToolMessage("a line of the big note\n" * 1_620, tool_call_id="r0", name="read_file")]
    aura._agent.update_state(aura._config, {"messages": [*history, AIMessage("I read it.")]})
    list(aura.stream("Now summarize it."))
    (entry,) = turns(aura)
    assert entry["results_cut"] == 1 and entry["pressure"] == 0.75 and "big note" not in str(entry)
    assert "squeezed" not in entry


def test_compaction_is_counted_with_the_summarys_size(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    for i in range(12):
        aura.chat(f"Fact {i}: bay {i} is {7300 + i}. " + "detail " * 60)
    compacted = [e for e in turns(aura) if e.get("compactions")]
    assert compacted and all(e["summary_tokens"] > 0 for e in compacted)
    assert not any("bay" in str(e) for e in turns(aura))


def test_pressure_rises_at_once_and_eases_one_step_after_ten_roomy_calls():
    meter = ContextMeter()
    meter.fitted(window=10_000, prompt=9_000, reply=600, cut=1, refused=False)
    assert meter.pressure == 0.75
    # Code review (2026-12-06): a cut result stays in the history and is cut again on each call of
    # the turn; that is one sign of pressure, not three.
    meter.fitted(window=10_000, prompt=9_000, reply=600, cut=1, refused=False)
    meter.fitted(window=10_000, prompt=9_500, reply=0, cut=0, refused=True)
    assert meter.pressure == 0.75 and meter.turn()["results_cut"] == 1
    meter.fitted(window=10_000, prompt=9_500, reply=0, cut=0, refused=True)  # the next turn
    assert meter.pressure == 0.75 * 0.75
    for _ in range(20):
        meter.squeezed()
    assert meter.pressure == LOWEST  # never earlier than half the usual point
    # Roomy is judged on the prompt alone: on a small window the reply's reserved quarter would
    # otherwise mean no call ever counted, and the pressure never eased (code review).
    for _ in range(ROOMY_CALLS - 1):
        meter.fitted(window=10_000, prompt=7_000, reply=2_500, cut=0, refused=False)
    assert meter.pressure == LOWEST
    meter.fitted(window=10_000, prompt=9_000, reply=900, cut=0, refused=False)  # a full call breaks the run
    for _ in range(ROOMY_CALLS):
        meter.fitted(window=10_000, prompt=7_000, reply=2_500, cut=0, refused=False)
    assert meter.pressure == LOWEST / 0.75  # one step, not all the way
    for _ in range(ROOMY_CALLS * 5):
        meter.fitted(window=10_000, prompt=7_000, reply=2_500, cut=0, refused=False)
    assert meter.pressure == 1.0  # and never past normal


def test_the_reply_cap_follows_the_models_measured_speed():
    meter = ContextMeter()
    assert meter.reply_cap(32_768, floor=8_192) == 32_768  # nothing measured: the window's share
    for speed in (20.0, 22.0, 18.0):
        meter.call({"kind": "agent", "output_tokens": 200, "output_tokens_per_second": speed, "total_duration": 10.0,
                    "prompt_duration": 1.5})
    assert meter.tokens_per_second() == 20.0
    assert meter.reply_cap(32_768, floor=8_192) == 20 * REPLY_SECONDS  # ten minutes of writing, not 32,768 tokens
    assert meter.reply_cap(4_096, floor=1_024) == 4_096  # a small window's share is already less
    meter.call({"kind": "summary", "output_tokens": 500, "output_tokens_per_second": 900.0, "total_duration": 1.0})
    meter.call({"kind": "agent", "output_tokens": 2, "output_tokens_per_second": 900.0, "total_duration": 0.1,
                "prompt_duration": 0.05})
    # Code review: a tool call that arrives in one piece is timed over the whole call, prompt
    # included (no prompt_duration of its own). It would read as a 2 tok/s model.
    for _ in range(6):
        meter.call({"kind": "agent", "output_tokens": 40, "output_tokens_per_second": 2.0, "total_duration": 20.0,
                    "prompt_duration": 0.0})
    assert meter.tokens_per_second() == 20.0  # none of those says anything about speed
    slow = ContextMeter()
    for _ in range(3):
        slow.call({"kind": "agent", "output_tokens": 100, "output_tokens_per_second": 2.0, "total_duration": 50.0,
                   "prompt_duration": 4.0})
    assert slow.reply_cap(32_768, floor=8_192) == 8_192  # never under the floor a reply is promised


def test_pressure_starts_compaction_earlier(settings):
    from langchain_openai import ChatOpenAI

    from aura.brain import UsageAwareSummarizationMiddleware

    pressure = [1.0]
    middleware = UsageAwareSummarizationMiddleware(
        model=ChatOpenAI(model="m", api_key="k"), trigger=("tokens", 19_660), keep=("tokens", 9_830), budget=32_768,
        reply_reserve=lambda: 8_192, fixed_prompt=lambda: 10_000, pressure=lambda: pressure[0])
    normal = middleware.thresholds(22_768)
    pressure[0] = 0.75
    assert middleware.thresholds(22_768) == (int(normal[0] * 0.75), int(normal[0] * 0.75) // 2)


def test_a_changed_budget_is_recorded_with_both_sizes(settings, monkeypatch):
    import aura.brain as brain_module

    aura, _ = make_aura(dataclasses.replace(settings, context_tokens=None))
    aura._injected_model = False
    monkeypatch.setattr(brain_module, "ollama_quantization", lambda _s, model: "Q4_K_M")
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: 32_768)
    aura.active_model = ModelChoice("ollama", "qwen3.5:9b")
    aura._injected_model = True  # rebuild the scripted model's budget only
    aura._budget, aura._budget_source = 8_192, "fallback"
    aura._note_budget(8_192, "fallback", 32_768, "runtime")
    (entry,) = [e for e in aura.toolbox.audit.entries() if e["event"] == "context_budget_changed"]
    assert (entry["before"], entry["after"], entry["source"]) == (8_192, 32_768, "runtime")


def test_a_turn_with_approval_cards_writes_one_entry(settings):
    # Code review (2026-12-06): an entry was written each time the turn paused on a card.
    from conftest import approving, tool_turn

    aura, _ = make_aura(fitting(settings, context_tokens=32_000),
                        tool_turn({"name": "web_search", "args": {"query": "london weather"}, "id": "w1"}),
                        AIMessage("It is raining."), report_usage=True)
    approving(aura, aura.stream("What's the weather in London?"))
    (entry,) = turns(aura)
    assert entry["calls"] == 2
