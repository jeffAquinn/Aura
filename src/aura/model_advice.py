"""Model advice (docs/model-advice.md): how well the model in use fits the task, measured from the
calls Aura already makes, and (later tickets) the advice that follows from it.

T3: the FitRecord. One per model in use, started again on a switch. It keeps the recent model
calls (Aura's own and the memory summarizer's), the compactions, and the room the fixed prompt last
left. Nothing extra is ever sent to a model to measure it.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

RECENT = 12  # model calls kept: enough to see a pattern within a task


@dataclass(frozen=True)
class CallFit:
    """One model call, as the local performance recorder measured it."""

    kind: str  # "agent" (Aura's own reply) or "summary" (memory compaction)
    prompt_tokens: int
    output_tokens: int
    seconds: float
    tokens_per_second: float


@dataclass
class FitRecord:
    model: str  # "provider:model"
    budget: int  # the context budget in effect
    calls: deque[CallFit] = field(default_factory=lambda: deque(maxlen=RECENT))
    compactions: int = 0
    room: int | None = None  # tokens the history may use, after the fixed prompt (None: unknown)
    overhead: int | None = None  # the fixed prompt: system prompt, tool schemas, skills
    summary_tokens: int | None = None  # the newest summary's size
    _compacted_at: deque[int] = field(default_factory=lambda: deque(maxlen=RECENT))  # agent-call index
    _agents: int = 0  # agent calls since the record started

    def called(self, measured: dict[str, Any]) -> None:
        """A finished model call, from the performance recorder's measurement."""
        self.calls.append(CallFit(
            kind=str(measured.get("kind", "agent")),
            prompt_tokens=int(measured.get("prompt_tokens", 0)),
            output_tokens=int(measured.get("output_tokens", 0)),
            seconds=float(measured.get("total_duration", 0.0)),
            tokens_per_second=float(measured.get("output_tokens_per_second", 0.0)),
        ))
        if measured.get("kind", "agent") == "agent":
            self._agents += 1

    def compacted(self, room: int | None, overhead: int | None, summary_tokens: int) -> None:
        """The memory was compacted before the next agent call."""
        self.compactions += 1
        self._compacted_at.append(self._agents)
        self.room, self.overhead, self.summary_tokens = room, overhead, summary_tokens

    def agent_calls(self) -> int:
        return sum(c.kind == "agent" for c in self.calls)

    def overflows(self) -> int:
        """Recent agent calls whose prompt reached the budget (the server may have dropped part of it)."""
        return sum(c.kind == "agent" and c.prompt_tokens >= self.budget for c in self.calls)

    def compaction_share(self) -> float:
        """Compactions per agent call, over the recent agent calls."""
        recent = self.agent_calls()
        if not recent:
            return 0.0
        first = self._agents - recent
        return sum(at >= first for at in self._compacted_at) / recent

    def summary_seconds(self) -> float:
        """The time the recent summaries took."""
        return sum(c.seconds for c in self.calls if c.kind == "summary")
