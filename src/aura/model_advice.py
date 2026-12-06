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
    budget: int | None  # Aura's local context budget; None for a cloud provider's own window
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
        return sum(c.kind == "agent" and self.budget is not None and c.prompt_tokens >= self.budget for c in self.calls)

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


# ── T4: the advice rules ───────────────────────────────────────────────────────────────────

# A typical result per step, in tokens, by its tool (from 2026-11-28's runs; docs/perf-baseline.md),
# plus each step's two model calls (its tool call and finish_step).
STEP_TOKENS = {"search_vault": 1_500, "read_file": 3_000, "search_knowledge": 600, "web_search": 2_000,
               "write_file": 1_000, "think": 1_200, "review": 400}
CALL_TOKENS = 300
WINDOWS = (16_384, 32_768, 65_536, 131_072)  # the windows advice chooses from
MEMORY_SHARE = 0.75  # of the Mac's memory a model may use (macOS, the app and the rest need the rest)
DEFAULT_KV = 100_000  # bytes per token of window when the server hasn't shown a model's own cost
TRIGGER, KEEP, MIN_ROOM = 0.6, 0.3, 0.25  # as brain.UsageAwareSummarizationMiddleware


@dataclass(frozen=True)
class TaskNeed:
    """What a task will add to the conversation: its steps' tools, and where the memory stands now."""

    tools: list[str]
    overhead: int  # the fixed prompt (system prompt, tool schemas, skills)
    summary: int  # the newest summary's size (0: none yet)
    history: int  # the rest of the conversation now


@dataclass(frozen=True)
class ModelOption:
    choice: Any  # ModelChoice
    weights_bytes: int
    max_window: int  # the largest window the model takes
    window: int  # its window now
    kv_bytes_per_token: int | None = None  # memory per token of window; None: unknown (DEFAULT_KV)
    local: bool = True
    effort: str | None = None

    def memory_at(self, window: int) -> int:
        per_token = DEFAULT_KV if self.kv_bytes_per_token is None else self.kv_bytes_per_token
        return self.weights_bytes + per_token * window


@dataclass(frozen=True)
class Advice:
    problem: str  # the bottleneck, in plain words
    choice: Any  # the ModelChoice recommended
    window: int | None  # the window to load it with; None: keep its own (a cloud model's isn't Aura's)
    settings: dict[str, Any]
    summaries_now: int  # memory summaries the task needs as things are
    summaries_after: int  # with the advice
    leaves_mac: bool  # a cloud model: the conversation goes to its provider


def summaries(need: TaskNeed, window: int) -> int:
    """How many times the memory would be summarized during the task, with this window (the same
    arithmetic as the compaction middleware: summarize at 60% of the room, down to 30% plus the summary)."""
    room = max(window - need.overhead, int(window * MIN_ROOM))
    history, count = need.history + need.summary, 0
    summary = need.summary or int(room * 0.1)
    for tool in need.tools:
        history += STEP_TOKENS.get(tool, 800) + 2 * CALL_TOKENS
        if history >= room * TRIGGER:
            count += 1
            history = int(room * KEEP) + summary
    return count


def bottleneck(need: TaskNeed, window: int) -> bool:
    """Will the task make Aura summarize its memory on half its steps or more, or at least twice?
    Cheap: the advisor checks it before asking the servers about other models."""
    now = summaries(need, window)
    return now >= 2 or now * 2 >= len(need.tools) > 0


def ollama_name(name: str) -> str:
    """An Ollama model's full name: "gemma4" is "gemma4:latest"."""
    return name if ":" in name else f"{name}:latest"


def advise(need: TaskNeed, current: ModelOption, options: list[ModelOption], memory_bytes: int) -> Advice | None:
    """Advice when the current model will bottleneck the task (the memory summarized on half its steps
    or more, or at least twice), recommending the closest option that keeps summaries to one at most:
    the same model with a larger window, then another local model that fits memory, then a cloud model.
    None when the task fits, or nothing would do better."""
    if not bottleneck(need, current.window):
        return None
    now = summaries(need, current.window)
    usable = memory_bytes * MEMORY_SHARE

    def candidates():
        same = [o for o in options if o.choice == current.choice]
        others = sorted((o for o in options if o.local and o.choice != current.choice), key=lambda o: -o.weights_bytes)
        for option in [*same, *others]:
            for window in (w for w in WINDOWS if option.window <= w <= option.max_window):
                if option.memory_at(window) <= usable:
                    yield option, window
        for option in (o for o in options if not o.local):
            yield option, None

    for option, window in candidates():
        after = summaries(need, window or option.window)
        if after <= 1:
            settings = {"effort": "low"} if option.effort == "high" else {}
            name = getattr(current.choice, "model", str(current.choice))
            problem = (f"This task needs more memory than {name}'s {current.window:,}-token window leaves. The "
                       f"fixed prompt takes {need.overhead:,} tokens and the conversation's summary {need.summary:,}, "
                       f"so Aura would summarize its memory about {now} times in {len(need.tools)} steps, and "
                       "each summary is a slow model call.")
            return Advice(problem, option.choice, window if option.local else None, settings, now, after,
                          leaves_mac=not option.local)
    return None


# ── T6: advice on the wire ─────────────────────────────────────────────────────────────────

ESTIMATED_OVERHEAD = 4_000  # the fixed prompt, when no server has reported it yet (a cautious guess)


def payload(advice: Advice, ident: str, current: Any, window: int, private: str | None = None) -> dict[str, Any]:
    """What the app's advice card shows (SSE `advice`): the problem, the recommendation, the model
    and window in use now, and (R2) the private read this conversation holds, if any, for a cloud
    recommendation to name."""
    def named(choice: Any) -> dict[str, str]:
        return {"provider": choice.provider, "model": choice.model}

    return {"id": ident, "problem": advice.problem, "model": named(advice.choice), "window": advice.window,
            "settings": dict(advice.settings), "summaries_now": advice.summaries_now,
            "summaries_after": advice.summaries_after, "leaves_mac": advice.leaves_mac,
            "current": {**named(current), "window": window},
            "reload": advice.window is not None and (advice.choice != current or advice.window != window),
            "private": private if advice.leaves_mac else None}


CLOUD_PICKS = ("claude-sonnet-5-5", "claude-opus-5-5")  # the cloud model advice offers first, if listed


def options(current: Any, budget: int, ollama_sizes: dict[str, int], loaded: list[dict[str, Any]],
            max_windows: dict[str, int], ggufs: dict[str, int], llamacpp_window: int | dict[str, int],
            efforts: dict[str, str | None], cloud: list[str]) -> list[ModelOption]:
    """The models advice may offer, from what the servers report: installed Ollama models (their
    size, the largest window they take, and a window's memory cost when one is loaded: its size in
    memory less its file, per token of window), llama.cpp's model files, and one cloud model if a
    key is set. `efforts`: each model's effort in effect, by "provider:model"."""
    from aura.model_routing import ModelChoice

    found: list[ModelOption] = []
    in_use = (current.provider, ollama_name(current.model) if current.provider == "ollama" else current.model)
    for name, size in sorted(ollama_sizes.items()):
        full = ollama_name(name)
        info = next((m for m in loaded if full in {ollama_name(str(m.get("name", ""))), ollama_name(str(m.get("model", "")))}), None)
        window = int(info["context_length"]) if info and info.get("context_length") else 16_384
        in_memory = (info.get("size_vram") or info.get("size")) if info else None
        # A window's measured cost: its size in memory less its file. Not more than the file (a partial
        # offload, or an unknown size) means unknown, never free.
        kv = (int(in_memory) - size) // window if in_memory and int(in_memory) > size else None
        choice = ModelChoice("ollama", name)
        mine = ("ollama", full) == in_use
        found.append(ModelOption(current if mine else choice, weights_bytes=size,
                                 max_window=max_windows.get(name, window), window=budget if mine else window,
                                 kv_bytes_per_token=kv, effort=efforts.get(f"ollama:{name}")))
    for name, size in sorted(ggufs.items()):
        choice = ModelChoice("llamacpp", name)
        mine = ("llamacpp", name) == in_use
        # llama-server's window is Aura's to set; a model's trained length isn't known without loading
        # it, so advice never goes past the window Aura already uses for llama.cpp models.
        its = llamacpp_window.get(name, 0) if isinstance(llamacpp_window, dict) else llamacpp_window  # per model, when worked out
        found.append(ModelOption(choice, weights_bytes=size, max_window=max(its, budget if mine else 0),
                                 window=budget if mine else its, effort=efforts.get(f"llamacpp:{name}")))
    pick = next((m for m in CLOUD_PICKS if m in cloud), cloud[0] if cloud else None)
    if pick is not None:
        found.append(ModelOption(ModelChoice("anthropic", pick), weights_bytes=0, max_window=200_000,
                                 window=200_000, local=False))
    return found


# ── T7: advice accepted for a task ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TaskOverride:
    """Model advice accepted "for this task": the model it switched from, and the one in use. Ends
    (and switches back) at the end of a turn with no plan running and no card waiting."""

    previous: Any  # ModelChoice
    choice: Any  # ModelChoice
