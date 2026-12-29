"""Agent-loop hooks that make Aura's tool use visible and its refusals exact."""

from __future__ import annotations

import json
import logging
import math
import threading
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ToolCallRequest,
    hook_config,
)
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.runtime import Runtime

from aura import lineage
from aura.events import emit
from aura.masking import PATTERNS_ONLY, Masker
from aura.model_replies import RETRY_WITHIN
from aura.skill_fill import by_source
from aura.skills import HOST_FILL, outcome_of
from aura.tools import status_line
from aura.tools.web import FALLBACK_NOTICE, GOAL_BARRED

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


def _recorded_args(tool: str, args: Any, declared: Collection[str] | None = None) -> str:
    """A call's arguments as a halt record keeps them. A skill's are its input names and lengths, never their
    values: the record goes to the audit log, and a skill's inputs can hold text the model copied from a private
    note (Aura's ruling, packet 16). Only a name the skill declares is written: the model chooses the keys it
    sends, and the tool drops one it doesn't know without a word, so any other key is counted, not named
    (packet 17). Where what is declared isn't known, a key is written only if it could be a name: an identifier,
    and short. Any other tool's arguments are kept as before."""
    if tool.startswith("skill_") and isinstance(args, dict):
        def is_name(key: object) -> bool:
            if not isinstance(key, str):
                return False
            return key in declared if declared is not None else key.isidentifier() and len(key) <= 40

        shown = [f"{name}: {len(value):,} characters" if isinstance(value, str) else f"{name}: {type(value).__name__}"
                 for name, value in sorted(((k, v) for k, v in args.items() if is_name(k)), key=lambda item: item[0])]
        other = len(args) - len(shown)
        if other:
            shown.append(f"{other} undeclared input{'' if other == 1 else 's'}")
        return ", ".join(shown)
    return _normalise(args)


@dataclass(frozen=True)
class CircuitBreak:
    """A safe, user-facing record of the repeated operation Aura stopped."""

    tool: str
    command: str
    result: str
    attempts: tuple[str, ...]
    limit: int = RETRY_LIMIT
    reason: str = "identical"
    # What the audit log keeps in place of `result` and `attempts`, when that differs: for a skill, the
    # result's status and length, never its text. A skill's output can quote its inputs, which may be private
    # (Aura on packet 16, question 4; packet 17). `message` is the reply in the conversation and keeps the text.
    recorded_result: str | None = None
    recorded_attempts: tuple[str, ...] | None = None

    @property
    def audit_result(self) -> str:
        return self.result if self.recorded_result is None else self.recorded_result

    @property
    def audit_attempts(self) -> tuple[str, ...]:
        return self.attempts if self.recorded_attempts is None else self.recorded_attempts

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
            self._recorded: list[str] = []  # each attempt as the audit keeps it, in step with _attempts
            self._no_progress_recorded: list[str] = []
            self._tripped = False

    def observe(self, tool: str, args: dict[str, Any], result: ToolMessage,
                declared: Collection[str] | None = None) -> CircuitBreak | None:
        """Record one completed tool call and return a halt record on the retry limit. `declared` is the
        input names the tool takes, where the caller knows them: a skill's record names no other."""
        command_args = _normalise(args)  # compared in memory: the arguments themselves (their first 800 characters, spaces collapsed)
        shown = _recorded_args(tool, args, declared)  # written to the audit log and shown in the reply
        command = f"{tool}({shown})" if shown else f"{tool}()"
        state = _normalise(result.content)
        signature = (tool, command_args, result.status or "success", state)
        attempt = f"{command} → {state or '(empty result)'}"
        # For a skill the audit keeps the result's status and length. No hash of it: a short value, a card
        # number say, could be found again by trying every candidate.
        # What happened is said in Aura's own words for it (skills.outcome_of): the skill tool reports a failure as
        # ordinary text, so the message's status alone would call a blocked or crashed skill a success.
        skill = tool.startswith("skill_")
        outcome = "error" if result.status == "error" else outcome_of(result.text)
        kept = f"{outcome}, {len(result.text):,} characters" if skill else None
        recorded = f"{command} → {kept}" if skill else attempt
        with self._lock:
            if self._tripped:
                return None
            if signature != self._signature:
                self._signature, self._attempts, self._recorded = signature, [], []
            self._attempts.append(attempt)
            self._recorded.append(recorded)
            if _no_progress(tool, result.content):
                self._no_progress_attempts.append(attempt)
                self._no_progress_recorded.append(recorded)
            else:
                self._no_progress_attempts, self._no_progress_recorded = [], []
            if len(self._no_progress_attempts) >= NO_PROGRESS_LIMIT:
                self._tripped = True
                return CircuitBreak(
                    tool,
                    command,
                    state,
                    tuple(self._no_progress_attempts[-NO_PROGRESS_LIMIT:]),
                    NO_PROGRESS_LIMIT,
                    reason="no-progress",
                    recorded_result=kept,
                    recorded_attempts=tuple(self._no_progress_recorded[-NO_PROGRESS_LIMIT:]) if skill else None,
                )
            if len(self._attempts) < self.limit:
                return None
            self._tripped = True
            return CircuitBreak(tool, command, state, tuple(self._attempts[-self.limit:]), self.limit,
                                recorded_result=kept,
                                recorded_attempts=tuple(self._recorded[-self.limit:]) if skill else None)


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

    def left(self) -> int | None:
        """How many more files this turn may read in full without being halted; None: no limit."""
        with self._lock:
            if self.limit is None:
                return None
            if self._tripped or self._evidence_exhausted:
                return 0
            room = 1 + max(0, self.evidence_limit - self._evidence_tokens - 1) // (MAX_TOOL_OUTPUT // 4)
            return max(0, min(self.limit - self._calls, room))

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
    fixed denial line instead of letting the model improvise (no apologies, no retries).

    `replies`: for a declined call whose recorded result is one of these, the sentence the turn ends on in
    its place. The model is never asked after a denial, so what the person must be told about their own
    answer is said here, as the turn's reply: every client shows a reply, Slack's included, and the
    conversation keeps it (packet 29: a Stop on a review card that couldn't be saved)."""

    def __init__(self, replies: Mapping[str, str] | None = None):
        super().__init__()
        self.replies = dict(replies or {})

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        msgs = state["messages"]
        i = len(msgs)
        while i and isinstance(msgs[i - 1], ToolMessage):
            i -= 1
        results = msgs[i:]  # the tool results answering the latest tool calls
        if results and all(_is_rejection(m) for m in results):
            # A declined call's result is the library's own lead-in, then the reason the answer gave.
            said = next((reply for m in results for reason, reply in self.replies.items() if str(m.content).endswith(reason)),
                        DENIAL)
            emit({"reply": said})
            return {"messages": [AIMessage(said, additional_kwargs=stamp())], "jump_to": "end"}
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
                return {"messages": [AIMessage(stopped, additional_kwargs=stamp())], "jump_to": "end"}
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

    def __init__(self, extra: Callable[[], set[str]] = set, load: Callable[[str], bool] = lambda name: False,
                 gate: Callable[[str], str | None] = lambda name: None) -> None:
        super().__init__()
        # While a plan runs: why a call is off the plan's path, or None (tools/plans.off_path). The
        # tools shown never change with it: swapping the tool list mid-conversation makes the model
        # read its whole prompt again at every step.
        self.gate = gate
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
        if (why := self.gate(name)) is not None:
            return ToolMessage(f"Error: not run. {why}", tool_call_id=request.tool_call["id"], name=name, status="error")
        if (visible := self._shown()) is not None and name not in visible and not self.load(name):
            shown = ", ".join(sorted(visible)) or "none"
            return ToolMessage(f"Error: {name} isn't available in this turn. Tools available now: {shown}.",
                               tool_call_id=request.tool_call["id"], name=name, status="error")  # fmt: skip
        return handler(request)


# What an affected conversation answers. No case details: not which file, not why.
HELD_CONTEXT = ("This conversation used material that is now unavailable, so I can't continue it. "
                "Start a new chat to go on.")


NOT_SENT = ("This couldn't be recorded on the outbound ledger, so nothing was sent to the model. "
            "Try again; if it keeps happening, the lineage records can't be written.")


class LineageMiddleware(AgentMiddleware):
    """Security T4: a conversation's tool calls run as its holder, so what they read and write is
    recorded for it (aura.lineage). Outside a tool call nothing is attributed.

    T4d: once the conversation is affected by a hold (`held`), its context is not used again. No
    further model call is made, and a tool call it already asked for (an approved card included) does
    not run: its arguments were written from that context."""

    def __init__(self, who: Callable[[], str | None], held: Callable[[], bool] = lambda: False,
                 sends: Callable[[], tuple[Any, str | None]] = lambda: (None, None)) -> None:
        super().__init__()
        self.who, self.held = who, held
        # T4j: (the lineage records, the destination class of the answering model) when the request
        # leaves this Mac, e.g. "model:anthropic"; (anything, None) for a model that runs here.
        self.sends = sends

    def _sent(self, stack: ExitStack) -> AIMessage | None:
        """A model request that leaves this Mac carries the whole conversation: on record as attempted
        before it goes, and settled when `stack` closes. If that can't be saved it isn't sent, and
        what is returned here is the answer to give instead."""
        records, destination = self.sends()
        if destination is None:
            return None
        try:
            stack.enter_context(lineage.sending(records, self.who(), destination))
        except (OSError, ValueError):
            return AIMessage(NOT_SENT, additional_kwargs=stamp())
        return None

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        if not self.held():
            return None
        emit({"reply": HELD_CONTEXT})
        return {"messages": [AIMessage(HELD_CONTEXT, additional_kwargs=stamp())], "jump_to": "end"}

    def _refusal(self, request: Any) -> ToolMessage:
        return ToolMessage("Error: not run. " + HELD_CONTEXT, tool_call_id=request.tool_call["id"],
                           name=request.tool_call["name"], status="error")

    @contextmanager
    def _as_conversation(self) -> Iterator[None]:
        # The conversation's name, a run in progress, and the housekeeping flag off: nothing inside a model
        # call or a tool call loads a held conversation's state "as housekeeping" (Aura's review 3).
        with lineage.acting_for(self.who()), lineage.running(), lineage.no_view():
            yield

    def wrap_model_call(self, request: Any, handler: Callable) -> Any:
        # Outermost: whatever the other middleware reads to build this request (Wisdom, the shelf,
        # the files a claim check opens) is read as this conversation.
        with self._as_conversation(), ExitStack() as stack:
            return self._sent(stack) or handler(request)

    def _stopped(self) -> bool:
        """Security T5-4: has this conversation's turn in flight been stopped? Its remaining tool calls
        don't run: one that starts a job, a build or a plan would otherwise carry on under a new name."""
        records = self.sends()[0]
        asked = getattr(records, "stopped", None)
        who = self.who()
        return bool(asked is not None and who is not None and asked(who))

    def _stopped_refusal(self, request: Any) -> ToolMessage:
        return ToolMessage("Error: not run. This work was stopped.", tool_call_id=request.tool_call["id"],
                           name=request.tool_call["name"], status="error")

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        if self.held():
            return self._refusal(request)
        if self._stopped():
            return self._stopped_refusal(request)
        with self._as_conversation():
            return handler(request)

    # The same three hooks for an async run (Aura's review 3). Today's checkpointer has no async path,
    # so no async run exists yet; a run that came with another saver would otherwise lose both the
    # attribution and the refusal.
    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        return self.before_model(state, runtime)

    async def awrap_model_call(self, request: Any, handler: Callable) -> Any:
        with self._as_conversation(), ExitStack() as stack:
            return self._sent(stack) or await handler(request)

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        if self.held():
            return self._refusal(request)
        if self._stopped():
            return self._stopped_refusal(request)
        with self._as_conversation():
            return await handler(request)


class PlanStepMiddleware(AgentMiddleware):
    """A running plan's step is marked running when its tool runs (docs/orchestration.md T6). The
    innermost hook, so it sees only calls that really run: approved, shown this turn, not refused."""

    def __init__(self, started: Callable[[str], None], private_reads: frozenset[str] = frozenset(),
                 read_private: Callable[[str], bool] = lambda name: True,
                 advance: Callable[[str, str, str, bool], str | None] | None = None,
                 guard: Callable[[str], str] = lambda text: text,
                 intent_problem: Callable[[str, dict], str | None] | None = None,
                 carried: Callable[[ToolMessage], bool] = lambda result: True,
                 ready: Callable[[str], bool] = lambda name: True,
                 may_open: Callable[[str, dict], bool] = lambda name, args: True,
                 private_now: Callable[[], bool] = lambda: False) -> None:
        super().__init__()
        self.private_now = private_now  # whether this conversation has read private data (a crawl's goal is barred then)
        self.started = started
        self.may_open = may_open  # R2: marks the conversation when a call opens a folder of saved chats or plan copies
        self.ready = ready  # R2: the running plan takes on the conversation's mark before a tool can write to it
        self.carried = carried  # R2: marks the conversation when a result quotes a private chat or plan
        self.intent_problem = intent_problem
        self.advance = advance  # code moves the plan on when a step's tool returns (guided-path-design.md)
        self.guard = guard  # defuses a reminder marker inside the tool's own output (R5)
        self.private_reads = private_reads
        self.read_private = read_private

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable) -> Any:
        name = request.tool_call["name"]
        if self.intent_problem and (why := self.intent_problem(name, request.tool_call.get("args", {}))):
            return ToolMessage(f"Error: {why}", tool_call_id=request.tool_call["id"], name=name, status="error")
        if not self.ready(name):
            return ToolMessage(f"Error: {name} didn't run: Aura couldn't record that the running plan holds private "
                               "data.", tool_call_id=request.tool_call["id"], name=name, status="error")
        # R2 across a plan (T8): during a plan, a private read first taints the conversation. If that
        # can't be recorded, the read doesn't run: Aura must never hold private data it doesn't know of.
        if ((name in self.private_reads and not self.read_private(name))
                or not self.may_open(name, request.tool_call.get("args", {}))):
            return ToolMessage(f"Error: {name} didn't run: Aura couldn't record that this conversation reads "
                               "private data, so it won't read any.", tool_call_id=request.tool_call["id"],
                               name=name, status="error")  # fmt: skip
        self.started(name)
        try:
            barred = bool(self.private_now())
        except Exception:  # noqa: BLE001  fail closed: if it can't be told, the goal doesn't choose
            barred = True
        fill = None  # a skill's call is given this conversation's last read page; any other call, nothing
        if name.startswith("skill_"):
            try:
                fill = by_source((getattr(request, "state", None) or {}).get("messages"), request.tool_call.get("id"))
            except Exception:  # noqa: BLE001  fail closed: the skill gets nothing and asks
                fill = None
        token, filling = GOAL_BARRED.set(barred), HOST_FILL.set(fill)
        try:
            result = handler(request)
        finally:
            GOAL_BARRED.reset(token)
            HOST_FILL.reset(filling)
        if isinstance(result, ToolMessage) and not self.carried(result):  # it ran; only its text is held back
            result = ToolMessage(f"Error: {name} ran, but its result isn't shown: Aura couldn't record that this "
                                 "conversation now holds private data. Don't call it again; tell the user.",
                                 tool_call_id=request.tool_call["id"], name=name, status="error")
        if self.advance is not None and isinstance(result, ToolMessage):
            note = self.advance(name, request.tool_call["id"], result.text, result.status == "error")
            if note and self.carried(ToolMessage(note, tool_call_id=request.tool_call["id"], name="plan_status")):
                # what the plan made of this result, and what comes next: Aura's own text, marked as such
                result = result.model_copy(update={"content": f"{self.guard(result.text)}\n\n{note}"})
        return result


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
            takes = getattr(getattr(request, "tool", None), "args", None)  # the input names the tool declares
            if self.circuit and (stopped := self.circuit.observe(call["name"], call["args"], result,
                                                                 declared=set(takes) if isinstance(takes, dict) else None)):
                result.additional_kwargs[RECURSION_MARKER] = stopped.message
                if self.audit:
                    self.audit.record("recursion_halted", tool=stopped.tool, command=stopped.command,
                                      result=stopped.audit_result, attempts=list(stopped.audit_attempts))
        return result


# ── fitting a request to the window (context-budgeting-design.md, C2) ───────────────────────────
#
# Nothing here is a fixed size: the smallest reply, the reply reserve and how much of a tool result
# survives all follow the window in use, because local models and their runtimes differ (B10).

AURA_TIME = "aura_time"  # when a message was said, UTC (chat-read-aloud.md); older messages have none


def stamp() -> dict[str, str]:
    return {AURA_TIME: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}

log = logging.getLogger(__name__)

CUT_TO_FIT = ("\n… [cut by Aura to fit this model's context: {omitted} more characters of this result were "
              "left out of this request. Ask for a narrower result if you need them.]")
REQUEST_CUT = "aura_request_cut"  # on a reply's response_metadata: its usage counts a shortened request
UNREPORTED_MARGIN = 1.15  # padding on the local estimate until the server has reported a real count
MAX_MARGIN = 2.0
MIN_REPLY_SHARE = 16  # a reply always gets at least 1/16 of the window
KEPT_RESULT_SHARE = 32  # a cut tool result keeps at least 1/32 of the window (in tokens)
CHARS_PER_TOKEN = 4  # LangChain's approximate count; the margin corrects it against the server's


@dataclass(frozen=True)
class FitDecision:
    """What one request was sized to. Sizes only: never a message's text (B8)."""

    window: int
    prompt: int  # estimated tokens of the request as sent, margin included
    reply: int  # the reply cap sent with it
    cut: int = 0  # tool results shortened in the request
    refused: bool = False


def _schema(tool: Any) -> Any:
    if isinstance(tool, dict):
        return tool
    try:
        return convert_to_openai_tool(tool)
    except Exception:  # noqa: BLE001 — an unusual tool object still counts for something
        return {"name": getattr(tool, "name", ""), "description": getattr(tool, "description", "")}


def request_tokens(system: Any, tools: Sequence[Any], messages: Sequence[BaseMessage]) -> int:
    """An estimate of everything a request carries: the system prompt, the tool schemas and the
    messages. The server's own count, when it reports one, corrects it (RequestFit's margin)."""
    parts = [*([system] if system is not None else []), *messages]
    schemas = sum(len(json.dumps(_schema(tool), default=str)) for tool in tools)
    return count_tokens_approximately(parts) + schemas // CHARS_PER_TOKEN


def fit_request(system: Any, tools: Sequence[Any], messages: Sequence[BaseMessage], window: int, reply_cap: int,
                ratio: float = UNREPORTED_MARGIN) -> tuple[list[BaseMessage], FitDecision]:
    """The messages to send, and what they were sized to. If the request and the smallest reply
    don't fit `window`, the largest tool results are shortened in the copy sent (the conversation
    keeps them whole). If it still doesn't fit, the decision is `refused` and nothing was changed."""
    floor = max(1, window // MIN_REPLY_SHARE)
    keep_chars = max(200, window // KEPT_RESULT_SHARE * CHARS_PER_TOKEN)

    def need(candidate: Sequence[BaseMessage]) -> int:
        return math.ceil(request_tokens(system, tools, candidate) * ratio)

    fitted, prompt, cut = list(messages), need(messages), 0
    if prompt + floor > window:
        largest = sorted((i for i, m in enumerate(fitted) if isinstance(m, ToolMessage) and len(m.text) > keep_chars),
                         key=lambda i: len(fitted[i].text), reverse=True)
        for index in largest:
            text = fitted[index].text
            excess = math.ceil((prompt + floor - window) * CHARS_PER_TOKEN / ratio) + len(CUT_TO_FIT) + 64
            kept = max(keep_chars, len(text) - excess)
            fitted[index] = fitted[index].model_copy(
                update={"content": text[:kept] + CUT_TO_FIT.format(omitted=len(text) - kept)})
            cut, prompt = cut + 1, need(fitted)
            if prompt + floor <= window:
                break
    if prompt + floor > window:
        return list(messages), FitDecision(window, need(messages), 0, 0, True)
    return fitted, FitDecision(window, prompt, max(floor, min(int(reply_cap), window - prompt)), cut)


def reply_settings(model: Any, current: dict[str, Any], cap: int) -> dict[str, Any]:
    """The request's model settings with the reply capped at `cap`. A local server takes the cap in
    the request body, beside the model's own body fields (sampling values), which must survive: a
    bare extra_body would replace them. Never above a cap already set."""
    body = getattr(model, "extra_body", None)
    if isinstance(body, dict) or "extra_body" in current:
        merged = {**(body or {}), **(current.get("extra_body") or {})}
        merged["max_tokens"] = min(int(cap), int(merged.get("max_tokens") or cap))
        return {**current, "extra_body": merged}
    return {**current, "max_tokens": min(int(cap), int(current.get("max_tokens") or cap))}


# gemma-4-12B-it-4bit on oMLX opened and closed empty thoughts until its reply cap in about 4 of 10 calls while a
# plan ran (live, 2026-12-18). The server drops them, so Aura got line breaks only, after two minutes.
EMPTY_THOUGHTS = "<think>\n</think>\n<think>\n</think>\n<think>"
# Sent with a retry only, never kept. Alone, this line or the penalty left 5 of 10 and 6 of 12 replays empty at one
# step or another; together, none of 32.
EMPTY_LINE = "Your last reply was empty. Go on: call the tool for the next step, or answer."
EMPTY_REPLY = ("The local model gave an empty answer (tries: {tries}), so I stopped here. Nothing that was done is "
               "lost. Say “go on” to continue, or choose another model.")


def _said_nothing(response: Any) -> bool:
    """Whether a model call gave neither a word nor a tool call, not even one that couldn't be read."""
    replies = [m for m in getattr(response, "result", None) or [response] if isinstance(m, AIMessage)]
    return bool(replies) and not any(m.text.strip() or m.tool_calls or m.invalid_tool_calls for m in replies)


class EmptyReplyRetry(AgentMiddleware):
    """A local model's empty reply is asked for again instead of ending the turn without a word, with a plan left
    open. `provider` and `model`: the ones answering now. Nothing is repeated but the model call: an empty reply
    started no tool. Each retry is announced, and none starts after RETRY_WITHIN seconds or when `may_retry` says no
    (Aura told the user it won't retry: oMLX is near its memory ceiling). On oMLX the loop behind it is cut short, and
    a retry says the last reply was empty and discourages repetition; an ordinary call keeps the user's own sampling values."""

    TRIES = 4

    def __init__(self, provider: Callable[[], str], model: Callable[[], str], local: frozenset[str], audit: Any = None,
                 may_retry: Callable[[], bool] = lambda: True) -> None:
        super().__init__()
        self._provider, self._model, self._local, self.audit = provider, model, local, audit
        self._may_retry = may_retry

    def _settings(self, request: Any, retry: bool) -> dict[str, Any]:
        if self._provider() != "omlx":
            return request.model_settings
        given = request.model_settings.get("stop") or []
        settings = {**request.model_settings, "stop": [*([given] if isinstance(given, str) else given), EMPTY_THOUGHTS]}
        if retry:
            body = {**(getattr(request.model, "extra_body", None) or {}), **(settings.get("extra_body") or {})}
            settings["extra_body"] = {"repetition_penalty": 1.1, **body}  # the user's own value stays
        return settings

    def wrap_model_call(self, request: Any, handler: Callable) -> Any:
        if self._provider() not in self._local:
            return handler(request)
        empty, answered, started = 0, False, monotonic()
        while not answered and empty < self.TRIES:
            if empty:
                if not self._may_retry() or monotonic() - started > RETRY_WITHIN:
                    break
                emit({"status": f"The local model gave an empty answer; asking again ({empty + 1} of {self.TRIES})..."})
            messages = [*request.messages, HumanMessage(EMPTY_LINE)] if empty else request.messages
            response = handler(request.override(model_settings=self._settings(request, retry=empty > 0), messages=messages))
            answered = not _said_nothing(response)
            empty += not answered
        if not answered:
            response = AIMessage(EMPTY_REPLY.format(tries=empty))
        if empty and self.audit is not None:
            try:
                self.audit.record("model_reply_empty", provider=self._provider(), model=self._model(), times=empty,
                                  answered=answered)
            except Exception:
                log.warning("couldn't record an empty model reply", exc_info=True)
        return response


class RequestFit(AgentMiddleware):
    """The last check before a model call: the request must fit the window with room for a reply.

    Innermost of the model-call wrappers, so it sees the system prompt and the tool schemas as
    sent. `window`: the budget in use (None for a cloud model, which owns its window: nothing is
    checked). `reply_cap`: the most a reply may be. `on_decision`: told each decision (sizes only).
    """

    KEPT = 50  # decisions kept, for the measurements (C6) and tests

    def __init__(self, window: Callable[[], int | None], reply_cap: Callable[[], int], describe: Callable[[], str],
                 audit: Any = None, on_decision: Callable[[FitDecision], None] | None = None) -> None:
        super().__init__()
        self._window, self._reply_cap, self._describe = window, reply_cap, describe
        self.audit, self.on_decision = audit, on_decision
        self.ratio = UNREPORTED_MARGIN
        self.decisions: list[FitDecision] = []
        # The system prompt and tool schemas as recently sized: what no summary shrinks. The
        # largest of the last few calls, because the schemas shown change from call to call and
        # compaction decides before the next request exists.
        self._fixed: list[int] = []

    @property
    def fixed_tokens(self) -> int | None:
        return max(self._fixed) if self._fixed else None

    def reset(self) -> None:
        """Another model or tool set: what was measured for the last one no longer holds."""
        self._fixed, self.ratio = [], UNREPORTED_MARGIN

    def reply_cap(self) -> int:
        """The reply the next request keeps room for."""
        return int(self._reply_cap())

    def _record(self, event: str, decision: FitDecision) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(event, window=decision.window, prompt_tokens=decision.prompt,
                              reply_tokens=decision.reply, results_cut=decision.cut)
        except Exception:
            log.warning("couldn't record %s", event, exc_info=True)

    def wrap_model_call(self, request: Any, handler: Callable) -> Any:
        window = self._window()
        if window is None:
            return handler(request)
        raw = request_tokens(request.system_message, request.tools, request.messages)
        self._fixed = [*self._fixed, math.ceil(request_tokens(request.system_message, request.tools, []) * self.ratio)][-8:]
        messages, decision = fit_request(request.system_message, request.tools, request.messages,
                                         int(window), self._reply_cap(), self.ratio)
        self.decisions = [*self.decisions, decision][-self.KEPT:]
        if self.on_decision is not None:
            self.on_decision(decision)
        if decision.refused:
            self._record("context_request_refused", decision)
            return AIMessage(
                f"This is too large for {self._describe()} to answer here: the conversation and Aura's own "
                f"instructions need about {decision.prompt:,} tokens, and the model's context holds {decision.window:,}. "
                "Nothing was sent. Start a new chat, ask for less at once, or choose a model with a larger context.")
        if decision.cut:
            self._record("context_request_cut", decision)
        response = handler(request.override(
            messages=messages, model_settings=reply_settings(request.model, request.model_settings, decision.reply)))
        self._learn(response, raw, decision.cut)
        if decision.cut:  # whoever derives the fixed prompt from this reply's usage must skip it
            for reply in getattr(response, "result", None) or [response]:
                if isinstance(reply, AIMessage):
                    reply.response_metadata[REQUEST_CUT] = True
        return response

    def _learn(self, response: Any, raw: int, cut: int) -> None:
        """Correct the margin with the server's own count of the request just sent."""
        if cut or raw <= 0:  # a cut request's raw estimate isn't what was sent
            return
        replies = getattr(response, "result", None) or [response]
        reported = next((u.get("input_tokens") for m in replies
                         if (u := getattr(m, "usage_metadata", None)) and u.get("input_tokens")), None)
        if isinstance(reported, int) and reported > 0:
            self.ratio = min(MAX_MARGIN, max(1.0, reported / raw * 1.03))
