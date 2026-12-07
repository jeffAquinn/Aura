"""What a turn cost in context, and what that says about the next one
(context-budgeting-design.md, C6 and C7).

Sizes and times only: a measurement never holds a message's text (B8). One audit entry per turn,
`context_turn`, so the Observer can show how full the window ran, how often memory was compacted
and how long prompts took, without a line of the conversation.

The same measurements steer two things, because a model's speed and a Mac's memory aren't known
ahead of time (B10):

- **Pressure** (B9). A request that had to be cut or refused, or a summary that failed, means the
  budget was too generous for what is being sent: compaction starts earlier at once. It returns to
  normal one step at a time, after ten calls in a row that left a quarter of the window free.
- **Reply time.** A reply cap that is a share of the window can be very long on a large window. Once
  a model's speed has been measured, a reply is also held to what it can write in REPLY_SECONDS, so
  a model that loops stops in bounded time whatever its window.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from statistics import median
from typing import Any

SHRINK = 0.75  # each sign of pressure starts compaction this much earlier
LOWEST = 0.5  # never earlier than half the usual point
ROOMY_SHARE = 0.75  # a prompt of at most this share of the window left headroom
ROOMY_CALLS = 10  # this many in a row before the pressure eases one step
REPLY_SECONDS = 600  # the longest a single reply may take at the model's measured speed
MEASURED_CALLS = 3  # a speed is trusted once this many replies were timed
RECENT_SPEEDS = 12
MIN_SPEED_TOKENS = 32  # a shorter reply says little about speed


@dataclass
class ContextMeter:
    pressure: float = 1.0  # the share of the usual compaction point in use (1.0: none)
    _roomy: int = 0
    _speeds: deque[float] = field(default_factory=lambda: deque(maxlen=RECENT_SPEEDS))
    _turn: dict[str, Any] = field(default_factory=dict)

    # ── what happened ────────────────────────────────────────────────────────────────────────

    def call(self, measured: dict[str, Any]) -> None:
        """A finished model call, as the performance recorder measured it."""
        kind = str(measured.get("kind", "agent"))
        turn = self._turn
        if kind == "summary":
            turn["summary_seconds"] = round(turn.get("summary_seconds", 0.0) + float(measured.get("total_duration", 0.0)), 3)
            return
        turn["calls"] = turn.get("calls", 0) + 1
        turn["prompt_tokens"] = max(turn.get("prompt_tokens", 0), int(measured.get("prompt_tokens", 0)))
        turn["output_tokens"] = turn.get("output_tokens", 0) + int(measured.get("output_tokens", 0))
        turn["prompt_seconds"] = round(turn.get("prompt_seconds", 0.0) + float(measured.get("prompt_duration") or 0.0), 3)
        turn["seconds"] = round(turn.get("seconds", 0.0) + float(measured.get("total_duration", 0.0)), 3)
        speed = float(measured.get("output_tokens_per_second") or 0.0)
        # Only a reply whose writing was timed apart from its prompt (a streamed reply, or the
        # engine's own timing), and long enough to mean something. A tool call that arrives in one
        # piece is timed over the whole call, prompt included, and would read as a very slow model.
        timed = float(measured.get("prompt_duration") or 0.0) > 0
        if speed > 0 and timed and int(measured.get("output_tokens", 0)) >= MIN_SPEED_TOKENS:
            self._speeds.append(speed)

    def fitted(self, window: int, prompt: int, reply: int, cut: int, refused: bool) -> None:
        """One request, as the request check sized it."""
        turn = self._turn
        turn["window"] = window
        turn["fitted_prompt_tokens"] = max(turn.get("fitted_prompt_tokens", 0), prompt)
        turn["reply_tokens"] = min(turn.get("reply_tokens", reply), reply) if reply else turn.get("reply_tokens", 0)
        if cut or refused:
            turn["results_cut"] = max(turn.get("results_cut", 0), cut)  # the same results are cut again on each call
            turn["refused"] = turn.get("refused", 0) + int(refused)
            if not turn.get("squeezed"):  # once a turn: a cut result stays in the history and is cut again
                turn["squeezed"] = True
                self.squeezed()
        elif prompt <= window * ROOMY_SHARE:  # the prompt alone: the reply's room is reserved, rarely used
            self._roomy += 1
            if self._roomy >= ROOMY_CALLS and self.pressure < 1.0:
                self.pressure, self._roomy = min(1.0, self.pressure / SHRINK), 0
        else:
            self._roomy = 0

    def compacted(self, summary_tokens: int) -> None:
        self._turn["compactions"] = self._turn.get("compactions", 0) + 1
        self._turn["summary_tokens"] = int(summary_tokens)

    def squeezed(self) -> None:
        """A sign that the budget was too generous: compact earlier from now on."""
        self.pressure, self._roomy = max(LOWEST, self.pressure * SHRINK), 0

    # ── what it says ─────────────────────────────────────────────────────────────────────────

    def tokens_per_second(self) -> float | None:
        """The model's measured writing speed, once enough replies were timed."""
        return median(self._speeds) if len(self._speeds) >= MEASURED_CALLS else None

    def reply_cap(self, share_cap: int, floor: int) -> int:
        """`share_cap` (the window's share for a reply), held to what the model writes in
        REPLY_SECONDS at its measured speed, and never under `floor`. Unmeasured: the share alone."""
        speed = self.tokens_per_second()
        if speed is None:
            return share_cap
        return max(floor, min(share_cap, int(speed * REPLY_SECONDS)))

    def turn(self) -> dict[str, Any] | None:
        """The turn's measurements, and a clean slate for the next one. None if nothing was measured."""
        measured, self._turn = self._turn, {}
        measured.pop("squeezed", None)
        if not measured:
            return None
        return {**measured, "pressure": round(self.pressure, 3),
                **({"tokens_per_second": round(speed, 1)} if (speed := self.tokens_per_second()) else {})}
