"""The summarizer has its own caps and a fallback, and nothing it folds away is lost
(context-budgeting-design.md, C4)."""

import dataclasses
import re
from typing import Any

from conftest import ScriptedModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from aura.brain import (
    SUMMARY_MAX_TOKENS,
    Aura,
    UsageAwareSummarizationMiddleware,
    summary_caps,
)
from aura.persona import MEMORY_PROMPT, MEMORY_PROMPT_SHORT
from aura.tools import Toolbox

MARKED = re.compile(r"(?:FACT|CORRECTION) \d+: [^.\n]+\.")


class Memory(ScriptedModel):
    """Answers a turn "ok", and a summary request with every FACT and CORRECTION line it was shown:
    what a faithful summarizer keeps. It records each summary request's size and reply cap."""

    summaries: list[dict[str, Any]] = Field(default_factory=list)
    fail_first: bool = False

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kw: Any):
        if isinstance(messages[0], SystemMessage) and "You are Aura" in messages[0].text:
            self.calls.append(list(messages))
            return ChatResult(generations=[ChatGeneration(message=AIMessage("ok"))])
        text = messages[0].text
        self.summaries.append({"tokens": count_tokens_approximately(messages), "cap": kw.get("max_tokens"),
                               "short": text.startswith(MEMORY_PROMPT_SHORT[:40])})
        if self.fail_first and not self.summaries[-1]["short"]:  # the full prompt never succeeds
            raise RuntimeError("the summarizer ran out of memory")
        kept = list(dict.fromkeys(MARKED.findall(text)))
        return ChatResult(generations=[ChatGeneration(message=AIMessage("## Facts to remember (verbatim)\n" + "\n".join(kept)))])


def remembering(settings, budget, **kw):
    s = dataclasses.replace(settings, context_tokens=budget)
    model = Memory(**kw)
    aura = Aura(settings=s, model=model, toolbox=Toolbox.from_settings(s))
    aura.new_conversation()
    return aura, model


def summary_in_context(aura) -> str:
    return "\n".join(m.text for m in aura._agent.get_state(aura._config).values["messages"]
                     if m.additional_kwargs.get("lc_source") == "summarization")


def test_the_summary_caps_follow_the_window_and_never_pass_their_limit():
    assert summary_caps(1000) == (500, 150)  # input: half the window; output: 15% of it
    assert summary_caps(8192) == (4096, 1228)
    assert summary_caps(131072) == (65536, SUMMARY_MAX_TOKENS)  # a summary is never long, whatever the window


def test_an_early_fact_and_its_later_correction_survive_repeated_compaction(settings):
    aura, model = remembering(settings, 1000)
    aura.chat("FACT 1: the locker code is 7319. " + "detail " * 40)
    for i in range(10):
        aura.chat(f"filler {i} " + "detail " * 60)
    aura.chat("CORRECTION 1: the locker code is now 7320, not 7319. " + "detail " * 40)
    for i in range(24):
        aura.chat(f"more {i} " + "detail " * 60)
    assert len(model.summaries) >= 3  # compacted at least three times
    kept = summary_in_context(aura)
    assert "FACT 1: the locker code is 7319." in kept
    assert "CORRECTION 1: the locker code is now 7320, not 7319." in kept
    input_cap, output_cap = summary_caps(1000)
    assert all(s["cap"] == output_cap for s in model.summaries)  # every summary call has its own reply cap
    prompt = count_tokens_approximately([HumanMessage(MEMORY_PROMPT)])
    # and a bounded input: its cap and the instructions, with a little slack for the role labels
    assert all(s["tokens"] <= (input_cap + prompt) * 1.1 for s in model.summaries)


def test_the_summary_prompt_keeps_a_correction_with_what_it_replaced():
    assert "what it replaced" in MEMORY_PROMPT and "corrected from" in MEMORY_PROMPT
    assert "keep only the latest value" not in MEMORY_PROMPT
    assert "{messages}" in MEMORY_PROMPT_SHORT and len(MEMORY_PROMPT_SHORT) < len(MEMORY_PROMPT) // 3
    assert "correction" in MEMORY_PROMPT_SHORT.lower()


def test_a_failed_summary_runs_once_more_on_the_shorter_prompt(settings):
    aura, model = remembering(settings, 1000, fail_first=True)
    aura.chat("FACT 1: the locker code is 7319. " + "detail " * 40)
    for i in range(12):
        aura.chat(f"filler {i} " + "detail " * 60)
    kinds = [s["short"] for s in model.summaries]
    assert kinds[0] is False and True in kinds  # the full prompt first (with its retries), then the short one
    short = model.summaries[kinds.index(True)]
    assert short["tokens"] < model.summaries[0]["tokens"] // 2 + 60  # half the input, a shorter prompt
    assert "FACT 1: the locker code is 7319." in summary_in_context(aura)


def test_when_no_summary_can_be_made_the_turn_goes_on_and_nothing_is_dropped(settings, monkeypatch):
    aura, _ = remembering(settings, 1000)

    def broken(self, messages):
        raise RuntimeError("no summary")

    monkeypatch.setattr("langchain.agents.middleware.summarization.SummarizationMiddleware._create_summary", broken)
    monkeypatch.setattr(UsageAwareSummarizationMiddleware, "_short_summary", lambda self, messages: "")
    for i in range(14):
        assert aura.chat(f"turn {i} " + "detail " * 60) == "ok"
    live = aura._agent.get_state(aura._config).values["messages"]
    assert sum(isinstance(m, HumanMessage) for m in live) == 14  # nothing left the context without a summary
    assert aura.transcript()[0]["text"].startswith("turn 0")
    failed = [e for e in aura.toolbox.audit.entries() if e["event"] == "context_summary_failed"]
    assert failed and "turn 0" not in str(failed)


def test_the_trigger_is_worked_out_from_the_room_and_the_reply_reserve(settings):
    from langchain_openai import ChatOpenAI

    def middleware(budget, reserve, fixed):
        return UsageAwareSummarizationMiddleware(
            model=ChatOpenAI(model="m", api_key="k"), trigger=("tokens", int(budget * 0.6)), keep=("tokens", int(budget * 0.3)),
            budget=budget, reply_reserve=lambda: reserve, fixed_prompt=lambda: fixed)

    # 32k window, 10k of fixed prompt, an 8k reply: compact when the history would crowd the reply out.
    assert middleware(32768, 8192, 10_000).thresholds(22_768) == (22_768 - 8192 - 2048, (22_768 - 8192 - 2048) // 2)
    # A window mostly taken by the fixed prompt and the reply still compacts at a third of the room.
    assert middleware(16384, 8192, 10_000).thresholds(6_384) == (6_384 // 3, 6_384 // 6)
    # No reply reserve given (the request check is off): the shares of the room, as before.
    legacy = UsageAwareSummarizationMiddleware(model=ChatOpenAI(model="m", api_key="k"), trigger=("tokens", 600),
                                               keep=("tokens", 300), budget=1000)
    assert legacy.thresholds(500) == (300, 150)
