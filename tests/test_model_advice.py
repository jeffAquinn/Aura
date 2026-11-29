"""Model advice (docs/model-advice.md): measuring how well the model fits the task (T3)."""

from __future__ import annotations

from conftest import make_aura

from aura.brain import Changed
from aura.model_advice import FitRecord


def measured(prompt: int, output: int = 40, seconds: float = 2.0, kind: str = "agent") -> dict:
    return {"kind": kind, "prompt_tokens": prompt, "output_tokens": output, "generation_duration": seconds,
            "output_tokens_per_second": output / seconds, "total_duration": seconds + 1}


def test_a_record_keeps_recent_calls_compactions_and_overflows():
    fit = FitRecord("ollama:gemma4:26b", budget=16_384)
    for prompt in (9_000, 12_000):
        fit.called(measured(prompt))
    fit.called(measured(3_000, output=3_500, seconds=280, kind="summary"))
    fit.compacted(room=7_600, overhead=8_800, summary_tokens=5_900)
    fit.called(measured(16_500))  # over the window

    assert [c.kind for c in fit.calls] == ["agent", "agent", "summary", "agent"]
    assert fit.agent_calls() == 3 and fit.compactions == 1
    assert (fit.room, fit.overhead, fit.summary_tokens) == (7_600, 8_800, 5_900)
    assert fit.overflows() == 1
    assert fit.compaction_share() == 1 / 3  # compactions per agent call, over the recent calls
    assert fit.summary_seconds() == 281  # the time the summaries took


def test_a_turn_fills_the_record_and_the_app_sees_only_agent_calls(settings):
    import dataclasses

    from langchain_core.messages.utils import count_tokens_approximately

    probe, probe_model = make_aura(settings)
    probe.chat("hi")
    budget = max(2000, 2 * count_tokens_approximately(probe_model.agent_calls()[0][:1]))  # room: about half
    aura, _ = make_aura(dataclasses.replace(settings, data_dir=settings.data_dir / "2"),
                            context_tokens=budget, report_usage=True)  # fmt: skip
    shown = []
    for i in range(60):
        shown += [e for e in aura.stream(f"Fact {i}: " + "detail " * 20)
                  if isinstance(e, Changed) and e.kind == "performance"]

    fit = aura.fit
    assert fit.model == f"{aura.active_model.provider}:{aura.active_model.model}" and fit.budget == budget
    assert fit.compactions >= 1 and fit.summary_tokens and fit.room
    assert {c.kind for c in fit.calls} == {"agent", "summary"}
    assert shown and all(e.data.get("kind", "agent") == "agent" for e in shown)  # a summary's speed isn't the reply's


def test_switching_models_starts_a_new_record(settings):
    from aura.model_routing import ModelChoice

    aura, _ = make_aura(settings, report_usage=True)
    aura.chat("hi")
    assert aura.fit.calls
    aura.select_model(ModelChoice("ollama", "qwen3.5:9b"))

    assert aura.fit.model == "ollama:qwen3.5:9b" and not aura.fit.calls
