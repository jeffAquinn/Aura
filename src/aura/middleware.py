"""Agent-loop hooks that make Aura's tool use visible and its refusals exact."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import threading
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState, ToolCallRequest, hook_config
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.runtime import Runtime

from aura.events import emit
from aura.masking import PATTERNS_ONLY, Masker
from aura.tools import status_line
from aura.tools.web import FALLBACK_NOTICE

DENIAL = "[Action Denied by User]. I will not perform that action. How else can I help?"
# What the model reads in place of the declined tool's result (visible in later turns).
REJECTION_NOTE = "The user declined this action. Do not retry it unless they ask."
MAX_TOOL_OUTPUT = 24_000  # characters of one tool result the model reads (about 6k tokens)
REVIEW_EVIDENCE_RATIO = 0.35  # reserve the rest of the window for instructions, history and reply
MIN_REVIEW_EVIDENCE_TOKENS = 2_048
MAX_REVIEW_EVIDENCE_TOKENS = 12_000
RETRY_LIMIT = 3
NO_PROGRESS_LIMIT = 3
RECURSION_MARKER = "aura_recursion_breaker"
MODEL_LIMIT_MARKER = "aura_model_limit"
_PROVIDER_THINKING_BLOCKS = {"thinking", "redacted_thinking", "reasoning"}

# A filesystem-heavy review is unusually easy for a local model to turn into a path-by-path
# exploration loop. The limit follows the active context window: a smaller window gets fewer
# observations before Aura requires a report, while a larger one gets room for a bounded review.
FILESYSTEM_TOOLS = frozenset({
    "list_vault", "read_file", "search_vault", "search_knowledge", "find_clutter",
    "write_file", "create_folder", "delete_path", "tidy_vault",
})


def filesystem_call_limit(context_budget: int) -> int:
    """Return the maximum filesystem operations for one model turn.

    This is deliberately a small, explainable policy rather than a model-quality guess. Tool
    results consume the same context window as the conversation, so the review must yield to a
    concise evidence report before a small-window model can spend the turn exploring paths.
    """
    if context_budget <= 16_384:
        return 8
    if context_budget <= 32_768:
        return 12
    return 16


def filesystem_evidence_limit(context_budget: int) -> int:
    """Return the token budget available to filesystem evidence in one model turn.

    Counting calls alone is unsafe: a single large document can consume more context than many
    tiny searches.  This budget is intentionally conservative and leaves room for the system
    prompt, conversation history, tool schemas and the model's final answer.
    """
    return max(
        MIN_REVIEW_EVIDENCE_TOKENS,
        min(MAX_REVIEW_EVIDENCE_TOKENS, int(context_budget * REVIEW_EVIDENCE_RATIO)),
    )


def bound(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    """Cut a tool result to `limit`, keeping its start and end, with an explicit marker."""
    if len(text) <= limit:
        return text
    head, tail = text[: limit * 3 // 4], text[-(limit // 4):]
    return f"{head}\n… [cut by Aura: {len(text) - len(head) - len(tail)} characters of this tool's output omitted] …\n{tail}"


def _normalise(value: Any, limit: int = 800) -> str:
    """Make equivalent tool calls/results comparable without retaining an unbounded transcript."""
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    return " ".join(text.split())[:limit]


def _no_progress(tool: str, content: Any) -> bool:
    """Whether a filesystem result contains no evidence for the model to build on.

    Local models often vary a search phrase after an empty result, so comparing the complete
    call is not enough to detect a loop.  Keep this deliberately limited to deterministic
    retrieval outcomes; a real file listing, file body, or search hit resets the streak.
    """
    if tool not in {"search_vault", "search_knowledge"} or not isinstance(content, str):
        return False
    text = " ".join(content.casefold().split())
    return (
        text.startswith("no file in ")
        or text.startswith("no knowledge sources matched ")
        or text.startswith("the knowledge library has not been created")
        or text.startswith("no matching files")
        or text.startswith("give some words to search for")
    )


@dataclass(frozen=True)
class CircuitBreak:
    """A safe, user-facing record of the repeated operation Aura stopped."""

    tool: str
    command: str
    result: str
    attempts: tuple[str, ...]
    limit: int = RETRY_LIMIT
    reason: str = "identical"

    @property
    def message(self) -> str:
        attempts = "\n".join(f"{i}. {attempt}" for i, attempt in enumerate(self.attempts, start=1))
        description = (
            f"{self.limit} consecutive filesystem attempts produced no new evidence"
            if self.reason == "no-progress"
            else f"{self.limit} consecutive identical tool attempts"
        )
        return (
            "HALT: RECURSION DETECTED\n\n"
            f"Aura stopped after {description}.\n"
            f"Tool / command: {self.command}\n"
            f"Repeated result or state: {self.result or '(empty result)'}\n\n"
            f"Last {self.limit} attempts:\n{attempts}\n\n"
            "No further automated retries will run in this turn. Please change the approach or provide guidance."
        )


class RecursionCircuitBreaker:
    """Per-turn circuit breaker for a tool call that keeps returning the same state.

    It intentionally keys on the canonical tool arguments *and* its completed result. Three
    reads with changing results are not a loop; three identical failures (or no-progress reads)
    are. The lock also makes this safe if LangGraph executes a batch of tool calls concurrently.
    """

    def __init__(self, limit: int = RETRY_LIMIT):
        if limit < 1:
            raise ValueError("retry limit must be positive")
        self.limit = limit
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self._signature: tuple[str, str, str, str] | None = None
            self._attempts: list[str] = []
            self._no_progress_attempts: list[str] = []
            self._tripped = False

    def observe(self, tool: str, args: dict[str, Any], result: ToolMessage) -> CircuitBreak | None:
        """Record one completed tool call and return a halt record on the retry limit."""
        command_args = _normalise(args)
        command = f"{tool}({command_args})" if command_args else f"{tool}()"
        state = _normalise(result.content)
        signature = (tool, command_args, result.status or "success", state)
        attempt = f"{command} → {state or '(empty result)'}"
        with self._lock:
            if self._tripped:
                return None
            if signature != self._signature:
                self._signature, self._attempts = signature, []
            self._attempts.append(attempt)
            if _no_progress(tool, result.content):
                self._no_progress_attempts.append(attempt)
            else:
                self._no_progress_attempts = []
            if len(self._no_progress_attempts) >= NO_PROGRESS_LIMIT:
                self._tripped = True
                return CircuitBreak(
                    tool,
                    command,
                    state,
                    tuple(self._no_progress_attempts[-NO_PROGRESS_LIMIT:]),
                    NO_PROGRESS_LIMIT,
                    reason="no-progress",
                )
            if len(self._attempts) < self.limit:
                return None
            self._tripped = True
            return CircuitBreak(tool, command, state, tuple(self._attempts[-self.limit:]), self.limit)


@dataclass(frozen=True)
class ModelLimitBreak:
    """A user-facing stop when filesystem work has used the model's review budget."""

    limit: int
    context_budget: int | None
    model: str
    attempts: tuple[str, ...]
    evidence_limit: int | None = None
    evidence_used: int = 0
    reason: str = "operations"

    @property
    def message(self) -> str:
        recent = "\n".join(f"{i}. {attempt}" for i, attempt in enumerate(self.attempts, start=1))
        if self.reason == "evidence":
            limit_line = (
                f"Aura stopped after {self.evidence_used:,} estimated evidence tokens for {self.model}. "
                f"The per-turn evidence budget is {self.evidence_limit:,} tokens inside this model's "
                f"{self.context_budget:,}-token context window.\n\n"
            )
        else:
            limit_line = (
                f"Aura stopped after {self.limit} filesystem operations for {self.model}. "
                f"This model has a {self.context_budget:,}-token context window, so continuing to "
                "explore paths would risk losing the evidence already collected.\n\n"
            )
        return (
            "HALT: MODEL REVIEW LIMIT REACHED\n\n"
            + limit_line
            + "Recent filesystem operations:\n"
            f"{recent or '(none)'}\n\n"
            "No further filesystem calls will run in this turn. Summarize the evidence gathered "
            "or continue the review in a new turn with a narrower target."
        )


class FilesystemReviewBudget:
    """Per-turn guard that makes filesystem exploration yield to the active model's limits."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.begin(16_384, "unknown model")

    def begin(self, context_budget: int | None, model: str) -> None:
        with self._lock:
            self.context_budget = context_budget
            self.model = model
            # Cloud providers own their context window. Aura still keeps the ordinary tool-call
            # circuit breaker, but does not impose the local model's filesystem/evidence budget.
            self.limit = filesystem_call_limit(context_budget) if context_budget is not None else None
            self.evidence_limit = filesystem_evidence_limit(context_budget) if context_budget is not None else None
            self._calls = 0
            self._evidence_tokens = 0
            self._evidence_exhausted = False
            self._attempts: list[str] = []
            self._tripped = False

    def observe(self, tool: str, args: dict[str, Any]) -> ModelLimitBreak | None:
        """Count a filesystem call, returning a halt before the call beyond the budget runs."""
        if tool not in FILESYSTEM_TOOLS:
            return None
        command_args = _normalise(args)
        command = f"{tool}({command_args})" if command_args else f"{tool}()"
        with self._lock:
            if self.limit is None:
                return None
            if self._tripped:
                return None
            if self._evidence_exhausted:
                self._tripped = True
                return ModelLimitBreak(
                    self.limit,
                    self.context_budget,
                    self.model,
                    tuple(self._attempts[-5:]),
                    evidence_limit=self.evidence_limit,
                    evidence_used=self._evidence_tokens,
                    reason="evidence",
                )
            if self._calls < self.limit:
                self._calls += 1
                self._attempts.append(command)
                return None
            self._tripped = True
            return ModelLimitBreak(self.limit, self.context_budget, self.model,
                                   tuple(self._attempts[-5:]))

    def observe_result(self, tool: str, result: ToolMessage) -> None:
        """Account for a bounded filesystem result before the model sees another tool call.

        The result is already masked and bounded by ``ToolStatusMiddleware``.  We estimate tokens
        from UTF-8-safe character count; this is deliberately a guard, not billing telemetry.
        The current result remains available for synthesis.  A subsequent filesystem call receives
        the explicit halt report once the evidence budget has been exhausted.
        """
        if (tool not in FILESYSTEM_TOOLS or self.evidence_limit is None
                or not isinstance(result, ToolMessage) or not isinstance(result.content, str)):
            return
        estimated_tokens = (len(result.content) + 3) // 4
        with self._lock:
            if self._tripped:
                return
            self._evidence_tokens += estimated_tokens
            if self._evidence_tokens >= self.evidence_limit:
                self._evidence_exhausted = True


def _is_rejection(m: BaseMessage) -> bool:
    return (
        isinstance(m, ToolMessage)
        and m.additional_kwargs.get("lc_source") == "hitl_interrupt_decision"
        and m.additional_kwargs.get("lc_data", {}).get("decision") == "reject"
    )


def without_provider_thinking(message: BaseMessage) -> BaseMessage:
    """Drop opaque provider reasoning blocks while retaining visible text and tool calls.

    Anthropic signs extended-thinking blocks against the complete preceding request. Aura's
    durable conversation can legitimately change that prefix through restart recovery,
    compaction, or a refreshed dynamic prompt, so retaining those blocks makes an otherwise
    valid conversation impossible to continue. They are not user-visible history or tool input;
    removing them also avoids storing provider chain-of-thought in Aura's checkpoints.
    """
    if not isinstance(message, AIMessage) or not isinstance(message.content, list):
        return message
    content = [
        block for block in message.content
        if not (isinstance(block, dict) and block.get("type") in _PROVIDER_THINKING_BLOCKS)
    ]
    return message if len(content) == len(message.content) else message.model_copy(update={"content": content})


class ProviderThinkingSanitizer(AgentMiddleware):
    """Keep signed provider reasoning out of durable agent state and future requests."""

    @staticmethod
    def _update(state: AgentState) -> dict[str, list[BaseMessage]] | None:
        cleaned = [without_provider_thinking(message) for message in state["messages"]]
        return {"messages": cleaned} if any(new is not old for new, old in zip(cleaned, state["messages"])) else None

    def before_model(self, state: AgentState, runtime: Runtime) -> dict[str, list[BaseMessage]] | None:
        # Repairs old checkpoints written before this middleware existed, before any model or
        # summarizer sees their invalid signed blocks.
        return self._update(state)

    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, list[BaseMessage]] | None:
        # Prevents newly received extended-thinking content from ever reaching a checkpoint.
        return self._update(state)


class DenialMiddleware(AgentMiddleware):
    """When the user declines every action the model just requested, end the turn with the
    fixed denial line instead of letting the model improvise (no apologies, no retries)."""

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        msgs = state["messages"]
        i = len(msgs)
        while i and isinstance(msgs[i - 1], ToolMessage):
            i -= 1
        results = msgs[i:]  # the tool results answering the latest tool calls
        if results and all(_is_rejection(m) for m in results):
            emit({"reply": DENIAL})
            return {"messages": [AIMessage(DENIAL)], "jump_to": "end"}
        return None


class RecursionMiddleware(AgentMiddleware):
    """End an agent turn as soon as ToolStatusMiddleware marks a recursion circuit break."""

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        for message in reversed(state["messages"]):
            if not isinstance(message, ToolMessage):
                break
            stopped = (message.additional_kwargs.get(RECURSION_MARKER)
                       or message.additional_kwargs.get(MODEL_LIMIT_MARKER))
            if stopped:
                # A custom event makes the exact halt report visible to every interface. Jumping
                # to end prevents another model pass from rationalising its way into a fourth try.
                emit({"reply": stopped})
                return {"messages": [AIMessage(stopped)], "jump_to": "end"}
        return None


class CapabilitySelection(AgentMiddleware):
    """Which tool schemas the model sees this turn (the Capability Registry's cues: capabilities.py).

    Every permitted tool stays registered; this only narrows what each model call is shown, so a
    local model's prompt stays small. A call to a registered tool not shown this turn loads its
    family (as find_capabilities would) and runs: a model that used a tool in an earlier turn calls
    it again from the history, and each turn starts narrow (F4, 2026-11-28). A call to a tool that
    isn't registered is refused. It grants and removes no authority: floors, cards and egress grants
    apply inside each tool.
    """

    def __init__(self, extra: Callable[[], set[str]] = set, load: Callable[[str], bool] = lambda name: False) -> None:
        super().__init__()
        self.visible: frozenset[str] | None = None  # None: every registered tool
        # Shown on top of `visible`, re-read on every call: a running plan's tools, so the steps of a
        # plan approved mid-turn can run in that same turn (docs/orchestration.md T4).
        self.extra = extra
        self.load = load  # loads a registered tool's family for the rest of the turn; False: not registered

    def _shown(self) -> frozenset[str] | None:
        return None if self.visible is None else self.visible | self.extra()

    @staticmethod
    def _name(tool: Any) -> str | None:
        return tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)

    def wrap_model_call(self, request: Any, handler: Callable) -> Any:
        if (shown := self._shown()) is not None:
            request = request.override(tools=[t for t in request.tools if self._name(t) in shown])
        return handler(request)

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable) -> Any:
        name = request.tool_call["name"]
        if (visible := self._shown()) is not None and name not in visible and not self.load(name):
            shown = ", ".join(sorted(visible)) or "none"
            return ToolMessage(f"Error: {name} isn't available in this turn. Tools available now: {shown}.",
                               tool_call_id=request.tool_call["id"], name=name, status="error")  # fmt: skip
        return handler(request)


class PlanStepMiddleware(AgentMiddleware):
    """A running plan's step is marked running when its tool runs (docs/orchestration.md T6). The
    innermost hook, so it sees only calls that really run: approved, shown this turn, not refused."""

    def __init__(self, started: Callable[[str], None], private_reads: frozenset[str] = frozenset(),
                 read_private: Callable[[str], bool] = lambda name: True) -> None:  # fmt: skip
        super().__init__()
        self.started = started
        self.private_reads = private_reads
        self.read_private = read_private

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable) -> Any:
        name = request.tool_call["name"]
        # R2 across a plan (T8): during a plan, a private read first taints the conversation. If that
        # can't be recorded, the read doesn't run: Aura must never hold private data it doesn't know of.
        if name in self.private_reads and not self.read_private(name):
            return ToolMessage(f"Error: {name} didn't run: Aura couldn't record that this conversation reads "
                               "private data, so it won't read any.", tool_call_id=request.tool_call["id"],
                               name=name, status="error")  # fmt: skip
        self.started(name)
        return handler(request)


class FilesystemReviewLimitMiddleware(AgentMiddleware):
    """Stop filesystem exploration once the active model's bounded review budget is used."""

    def __init__(self, budget: FilesystemReviewBudget, audit: Any = None):
        super().__init__()
        self.budget = budget
        self.audit = audit

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable) -> Any:
        call = request.tool_call
        if stopped := self.budget.observe(call["name"], call["args"]):
            if self.audit:
                self.audit.record(
                    "model_limit_halted",
                    limit=stopped.limit,
                    context_budget=stopped.context_budget,
                    model=stopped.model,
                    tool=call["name"],
                    attempts=list(stopped.attempts),
                    reason=stopped.reason,
                    evidence_limit=stopped.evidence_limit,
                    evidence_used=stopped.evidence_used,
                )
            result = ToolMessage(
                stopped.message,
                tool_call_id=call["id"],
                name=call["name"],
                status="error",
            )
            result.additional_kwargs[MODEL_LIMIT_MARKER] = stopped.message
            return result
        result = handler(request)
        self.budget.observe_result(call["name"], result)
        return result


class ToolStatusMiddleware(AgentMiddleware):
    """Announce each tool as it actually runs (after any approval), and flag fallback search.
    Every result the model reads is masked (no credential reaches the model, the conversation
    store or a reply) and bounded (a huge output can't flood the context)."""

    def __init__(self, masker: Masker = PATTERNS_ONLY, circuit: RecursionCircuitBreaker | None = None,
                 audit: Any = None):
        super().__init__()
        self.masker = masker
        self.circuit = circuit
        self.audit = audit

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable) -> Any:
        call = request.tool_call
        if line := status_line(call["name"], call["args"]):  # "" for a tool that announces itself
            emit({"status": line})
        result = handler(request)
        if isinstance(result, ToolMessage):
            if isinstance(result.content, str):
                result.content = bound(self.masker.mask(result.content))
            if isinstance(result.artifact, dict) and result.artifact.get("fallback"):
                emit({"notice": FALLBACK_NOTICE})
            if self.circuit and (stopped := self.circuit.observe(call["name"], call["args"], result)):
                result.additional_kwargs[RECURSION_MARKER] = stopped.message
                if self.audit:
                    self.audit.record("recursion_halted", tool=stopped.tool, command=stopped.command,
                                      result=stopped.result, attempts=list(stopped.attempts))
        return result
