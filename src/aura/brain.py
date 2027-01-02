"""Aura's brain: the LLM, persona, memory and tools wired into one agent loop.

The loop is LangChain's `create_agent` (built on LangGraph): reason → call tools → observe →
repeat. Interfaces (terminal now, the SwiftUI app via FastAPI in Sprint 3) only talk to `Aura`,
which streams `Event`s and pauses with an `ApprovalNeeded` event before any change to the vault.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from types import MappingProxyType
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    HumanInTheLoopMiddleware,
    InterruptOnConfig,
    ModelRequest,
    SummarizationMiddleware,
    ToolCallLimitMiddleware,
    dynamic_prompt,
)
from langchain.agents.middleware._retry import default_retry_on
from langchain.agents.middleware.summarization import _provider_matches, _summary_config
from langchain_anthropic import ChatAnthropic
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.utils import count_tokens_approximately, get_buffer_string
from langchain_core.outputs import LLMResult
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.runtime import Runtime
from langgraph.types import Command, Interrupt

from aura import (
    concepts,
    lineage,
    onion,
    onion_flow,
    path_planner,
    personal_data,
    private_places,
    reasoning,
)
from aura import wisdom as aura_wisdom
from aura.capabilities import (
    BY_NAME,
    FINDER,
    RENDERED,
    Capability,
    finder_tool,
    private_reads,
    r2_tools,
)
from aura.capabilities import (
    render as render_capabilities,
)
from aura.capabilities import (
    rows as capability_rows,
)
from aura.capabilities import (
    select as select_capabilities,
)
from aura.chat_skills import PAIRED_TOOLS, command, direct_arguments
from aura.chats import ChatArchive
from aura.config import Settings
from aura.connections.actions import (
    OUTWARD,
    R2_TOOLS,
    describe_added,
    describe_outward,
    describe_r2,
    inbox_exchange,
    turn_has_read,
    turn_is_tainted,
)
from aura.context_capacity import MIN_WORKING_WINDOW, ContextProfiles
from aura.context_capacity import resolve as resolve_context
from aura.context_meter import ContextMeter
from aura.corrections import section as correction_section
from aura.developer import vault_tasks
from aura.developer.workflow import describe_build, describe_task
from aura.llama_server import API_KEY as LLAMA_API_KEY
from aura.llama_server import LocalModelError, llama_window
from aura.middleware import (
    AURA_TIME,
    HELD_CONTEXT,
    REJECTION_NOTE,
    REQUEST_CUT,
    CapabilitySelection,
    DenialMiddleware,
    EmptyReplyRetry,
    FilesystemReviewBudget,
    FilesystemReviewLimitMiddleware,
    LineageMiddleware,
    PlanStepMiddleware,
    ProviderThinkingSanitizer,
    RecursionCircuitBreaker,
    RecursionMiddleware,
    RequestFit,
    ToolStatusMiddleware,
    filesystem_call_limit,
    filesystem_evidence_limit,
    fit_request,
    reply_settings,
    stamp,
)
from aura.model_advice import (
    ESTIMATED_OVERHEAD,
    Advice,
    FitRecord,
    TaskNeed,
    TaskOverride,
)
from aura.model_advice import payload as advice_payload
from aura.model_replies import text_of
from aura.model_routing import (
    LOCAL_PROVIDERS,
    ModelChoice,
    llamacpp_root,
    mlx_root,
    omlx_root,
)
from aura.model_settings import (
    PROVIDERS,
    ModelSettingsStore,
    clear_task_settings,
    explicit_budget,
    ollama_quantization,
    ollama_runs_here,
    ollama_window,
    reply_tokens,
    request_options,
    restore_task_settings,
    set_task_settings,
    task_settings,
)
from aura.model_settings import budget as model_budget
from aura.model_settings import validate as validate_settings
from aura.omlx_memory import AdmissionState, OmlxAdmission, classify
from aura.omlx_memory import user_message as omlx_user_message
from aura.path_checks import agreement
from aura.path_triage import (
    AGREEMENT_QUESTION,
    accepts_plan,
    aim_question,
    chosen_aim,
    drops_plan,
    goes_ahead,
    has_explicit_plan_intent,
    mentions_plan,
    needs_path_plan,
    plan_command,
    vague_aims,
)
from aura.persona import (
    MEMORY_PROMPT,
    MEMORY_PROMPT_SHORT,
    journey_prompt,
    system_prompt,
)
from aura.plans import MAX_GOAL, PLAN_TOOLS, PlanError
from aura.read_claims import MOST, SHOWN, ReadClaims
from aura.synthesis_check import SynthesisCheck, SynthesisFormat
from aura.tools import EDITABLE, NEEDS_APPROVAL, Toolbox
from aura.tools.egress import GATED, SITE_READS, describe_search, describe_site, visible
from aura.tools.journey import asked_first_question, took_up_a_creation
from aura.tools.plans import (
    STOP_NOT_SAVED,
    STOP_NOT_SAVED_NOTE,
    PlanSteps,
    from_recipe,
    guard_reminders,
    off_path,
    review_card,
    review_ready,
    steps_in_use,
    stop_running,
)
from aura.tools.plans import Scope as PlanScope
from aura.tools.plans import card as plan_card
from aura.tools.plans import is_valid as plan_is_valid
from aura.tools.plans import preview as plan_preview
from aura.tools.plans import replaced as plans_replaced
from aura.tools.sandbox import call_key, describe_run, named_files
from aura.tools.vault import VaultError
from aura.transcripts import TranscriptStore

# Tool calls in one turn (2026-11-27: was 8, which stopped Aura reading two specs). Runaway loops are
# stopped separately: three identical calls in a row halt the turn (RecursionMiddleware).
TOOL_CALLS_PER_TURN = 40
CHECKPOINTS_KEPT = 8  # per conversation: only the latest is ever read (no time travel)
TRANSCRIPT_CHARS = 20_000  # of one message, when the app restores the conversation
# Chat requests have a transport ceiling, but the usable ceiling is calculated from the loaded
# model's context at send time. This keeps a large-context model useful without allowing an
# unbounded request to starve the reply or trigger a runaway local generation.
CHAT_INPUT_TRANSPORT_MAX_CHARS = 64_000
CHAT_INPUT_CHARS_PER_TOKEN = 2  # conservative fallback for code, Unicode, and mixed prompts
CHAT_INPUT_SAFETY_TOKENS = 512
CHAT_INPUT_MIN_REPLY_TOKENS = 1_024
# What the model reads for a tool call that never got its result (the turn was stopped, or Aura
# restarted). Its effects, if any, stay: this says so instead of pretending either way.
CUT_SHORT = ("This was cut short (the user stopped the turn, or Aura restarted) before it finished, so it may "
             "have partly run. Don't assume either way; check before relying on it, and don't repeat it unless "
             "the user asks.")  # fmt: skip
# What the model reads for a tool call whose approval card couldn't be recorded: it never waited, and nothing ran.
NOT_RECORDED = ("Aura couldn't record this request for the user's approval, so it was not asked and not carried out. "
                "Say so, and ask again only if the user still wants it.")  # fmt: skip
# What the model reads for a tool call whose approval was answered and then couldn't be acted on.
NOT_CARRIED_OUT = ("The user answered this request, but Aura couldn't record the answer, so it was not carried out. "
                   "Say so, and ask again only if the user still wants it.")  # fmt: skip
# What the model reads for a tool call whose card the turn's stop overtook: it stopped at the card and never ran.
STOPPED_UNANSWERED = ("The turn was stopped before the user answered this request, so it was not carried out. "
                      "Ask again only if the user still wants it.")  # fmt: skip
STOPPED_TURN = "its turn was stopped"  # the reason on such a card's record
# What the model reads for a tool call whose card a security hold voided: the hold stopped the work, and nothing ran.
# One text for the server's own closing of such a card (close_card) and for the end of a turn the hold stopped.
STOPPED_BY_HOLD = "A security hold stopped this work; nothing was carried out."
# The most a card's `approval` event may take as the server writes it: its `data:` line, in bytes. It
# is the contract's number (contract/v1/core.toml, [limits]) and the longest line both clients read
# (`StreamLines.longest` in the Mac app and in the Windows library): a longer card would be unreadable
# to them, waiting where nobody could answer it.
CARD_LINE_MAX_BYTES = 16 * 1024 * 1024
# The server's cap for raising a card: that number less 1 KiB of room (Aura's ruling on packet 11,
# 2026-12-26). A card is measured as its turn's own stream writes it (`card_line_bytes`). The mirror
# feed writes the same line with the frame's `seq`, `turn_id` and `origin` added, and the room is for
# those: measuring the feed's form would mean a second encoder that could drift from the first. A
# card over the cap is not raised, which defaults to Deny.
CARD_LINE_ROOM_BYTES = 1024
CARD_CAP_BYTES = CARD_LINE_MAX_BYTES - CARD_LINE_ROOM_BYTES
# What the model reads for a tool call whose card was over that limit: it was never shown, and nothing ran.
CARD_TOO_LARGE = "This request was too large to show for approval, so nothing was carried out."
CARD_TOO_LARGE_NOTE = (CARD_TOO_LARGE + " Don't send it again as it was. If the user still wants it, do it in smaller "
                       "parts, each with its own approval.")  # fmt: skip
# ... for another call of the same step, which was on no card and was not carried out either.
BESIDE_TOO_LARGE = ("Another request of this step was too large to show for approval, so this one was not carried "
                    "out either. Ask again only if the user still wants it.")  # fmt: skip
# ... and for the hand-off whose Developer brought back changes too large to show. Its task ends and its
# working copy is dropped, as when it brings back more changes than can be reviewed at once: said here.
CHANGES_TOO_LARGE = (CARD_TOO_LARGE + " The Developer's changes were not written to the vault, and its working copy "
                     "was dropped. If the user still wants the work, hand it over again as a smaller task, or one "
                     "folder at a time.")  # fmt: skip
# What the person reads when a turn ends this way: the reply of the turn, in place of the card.
CARD_TOO_LARGE_REPLY = ("That request was too large to show you for approval, so nothing was carried out. Ask for it "
                        "in smaller parts, for example one file or one section at a time.")  # fmt: skip
CHANGES_TOO_LARGE_REPLY = ("The Developer's changes were too large to show you for approval, so none of them was "
                           "written to your vault, and its working copy was dropped. Ask for a smaller task, or one "
                           "folder at a time.")  # fmt: skip
DIRECT_FOLDER = re.compile(r"(?im)^\s*folder:\s*(\.|[A-Za-z0-9][A-Za-z0-9._/-]{0,199})\s*$")


class InputLimitError(ValueError):
    """The prompt is valid text, but cannot safely fit beside this model's context and reply."""


SUMMARY_INPUT_SHARE = 2  # a summary call reads at most half the window
SUMMARY_OUTPUT_SHARE = 0.15  # and writes at most this share of it,
SUMMARY_MAX_TOKENS = 2048  # never more than this: a summary is a list of facts, however large the window
NO_SUMMARY = ("Previous conversation was too long to summarize.",)  # LangChain's own stand-ins for a failed summary


def summary_caps(budget: int) -> tuple[int, int]:
    """(the most a summary call may read, the most it may write), in tokens, for this window (B5)."""
    return budget // SUMMARY_INPUT_SHARE, max(1, min(int(budget * SUMMARY_OUTPUT_SHARE), SUMMARY_MAX_TOKENS))


def _retry_summary(error: BaseException) -> bool:
    """LangChain's own rule for retrying a summary call, except that Stop is never retried."""
    return not isinstance(error, TurnCancelled) and default_retry_on(error)


class SummaryFailed(RuntimeError):
    """No summary could be made: nothing is compacted, and the request check (C2) guards the call."""


class UsageAwareSummarizationMiddleware(SummarizationMiddleware):
    """Compact the conversation within the room the fixed prompt leaves.

    The server's reported prompt count includes the system prompt, tool schemas and skills, which
    no summary can shrink. Measured against the whole budget, that fixed part alone can sit just
    under the trigger (seen 2026-11-28: ~8.8k of a 16k budget), so any short history fired it and
    a summarizer call ran before nearly every model call. So when the server reports usage, the
    trigger and the kept history are shares of the room left after the fixed part: the history is
    compacted at 60% of that room down to 30% of it, which frees a worthwhile amount each time.
    With no fixed part this is the budget's own 60% and 30%. Without reported usage, LangChain's
    local count decides, as before.
    """

    FULL = 0.9  # the share of the room at which the history is compacted whatever is new
    MIN_ROOM = 0.25  # a fixed prompt leaving less than this share of the budget: summaries can't help

    def __init__(self, *args: Any, budget: int | None = None,
                 on_compact: Callable[[int | None, int | None, int], None] | None = None,
                 on_cut: Callable[[Sequence[Any]], None] | None = None,
                 reply_reserve: Callable[[], int] | None = None,
                 fixed_prompt: Callable[[], int | None] | None = None,
                 short_prompt: str = MEMORY_PROMPT_SHORT,
                 on_failure: Callable[[int], None] | None = None,
                 pressure: Callable[[], float] | None = None,
                 margin: Callable[[], float] | None = None,
                 reply_floor: int | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.budget = budget
        self.on_compact = on_compact  # (room, fixed prompt, summary tokens): for model advice
        self.on_cut = on_cut  # the messages a summary is about to replace: the transcript keeps them (C3)
        self.outbound: Callable[[], Any] = contextlib.nullcontext  # T4j: set by Aura when the model is off this Mac
        self.reply_reserve = reply_reserve  # the reply the request check keeps room for (C2); None: it is off
        self.fixed_prompt = fixed_prompt  # the fixed prompt's size as the request check last sized it
        self.short_prompt = short_prompt
        self.on_failure = on_failure  # (tokens that stayed in context): no summary could be made
        self.pressure = pressure  # the share of the usual compaction point in use (context_meter, B9); None: all of it
        self.margin = margin  # the request check's margin on the local count (its room is in those units)
        self._failed_at: int | None = None  # the history's size when no summary could be made: wait for it to grow
        self._warned = False
        # The summarizer's own caps (C4, B5). Its reply cap goes with each call, merged with the
        # model's own request fields, so a summary can't run on to the turn's reply length.
        self.input_cap, self.output_cap = summary_caps(budget) if budget else (None, None)
        if budget:
            # Nothing is trimmed: `_within` bounds what one pass folds away, and `_bounded` shortens
            # an oversize tool result. Trimming drops the oldest messages, where the facts are.
            self.trim_tokens_to_summarize = None
            # A model with its own reply length set (a thinking model: its reasoning counts against
            # the cap) keeps that for the summary call, or the visible summary comes back empty.
            # Never so much that what the call reads (half the window) and its prompt no longer fit.
            call_cap = min(max(self.output_cap, reply_floor or 0), max(self.output_cap, budget // 4))
            self._summary_model = self.model.bind(**reply_settings(self.model, {}, call_cap)).with_retry(
                retry_if_exception_type=_retry_summary)

    def thresholds(self, room: int) -> tuple[int, int]:
        """(compact when the history reaches this, down to this), in tokens, for the room the fixed
        prompt leaves. With a reply reserve: as late as still leaves room for the reply and the
        summary itself, and never before a third of the room is used; the history is then halved.
        Nothing here is a fixed share of the window (B10). Without one, the configured shares."""
        if self.reply_reserve is None:
            return room * self._trigger_tokens() // self.budget, room * self.keep[1] // self.budget
        trigger = max(room // 3, room - int(self.reply_reserve()) - (self.output_cap or 0))
        if self.pressure is not None:  # requests were cut or refused lately: start earlier
            trigger = int(trigger * self.pressure())
        if self.margin is not None:
            # The room is in the request check's units (its estimate times its margin); the history
            # is counted without the margin, so the trigger is brought back to that count.
            trigger = int(trigger / max(1.0, self.margin()))
        return trigger, trigger // 2

    def _bounded(self, messages: list[Any]) -> list[Any]:
        """The messages as the summarizer reads them: when one tool-call group alone is over the
        input cap, its largest tool results are shortened (as the request check does), so every
        message, the oldest included, is still read."""
        if not self.input_cap or self._partial_token_counter(messages) <= self.input_cap:
            return messages
        shortened, decision = fit_request(None, [], messages, window=self.input_cap + self.input_cap // 16,
                                          reply_cap=0, ratio=1.0)
        return messages if decision.refused else shortened

    def _short_summary(self, messages: list[Any]) -> str:
        """The fallback's call: a shorter instruction on the messages given."""
        if not messages:
            return ""
        prompt = self.short_prompt.format(messages=get_buffer_string(messages))
        return self._summary_model.invoke(prompt, config=_summary_config()).text.strip()

    def _create_summary(self, messages_to_summarize: list[Any], short: bool = False) -> str:
        """The summary that replaces exactly these messages in the context, or SummaryFailed (a model
        error, a timeout, an empty reply): then nothing is compacted. The messages are stored for
        the transcript once the summary exists; if storing fails, nothing is compacted either, so
        nothing the user saw is lost."""
        summary = ""
        readable = self._bounded(messages_to_summarize)
        try:
            with self.outbound():  # T4j: a summary made off this Mac is sent the history; not recorded, not sent
                summary = self._short_summary(readable) if short else super()._create_summary(readable)
        except TurnCancelled:  # the user pressed Stop: the turn ends, it isn't a failed summary
            raise
        except Exception:  # whatever went wrong, the caller decides what happens next
            log.warning("the memory summary failed (%s prompt)", "short" if short else "full", exc_info=True)
        if not summary.strip() or summary in NO_SUMMARY:
            raise SummaryFailed("no summary could be made")
        if self.on_cut is not None:
            self.on_cut(messages_to_summarize)
        return summary

    def _compacted(self, update: dict[str, Any] | None, room: int | None, overhead: int | None) -> dict[str, Any] | None:
        if update and self.on_compact is not None:
            summary = [m for m in update["messages"] if self._is_summary(m)]
            self.on_compact(room, overhead, self._partial_token_counter(summary))
        return update

    def _trigger_tokens(self) -> int | None:
        return next((int(clause["tokens"]) for clause in self._trigger_clauses if "tokens" in clause), None)

    def _last_reported(self, messages: Sequence[Any]) -> tuple[int, int] | None:
        """The last AI message's index and the prompt size its server reported, if that server is
        the one answering now (after a model switch, another model's count means nothing here)."""
        index = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)), None)
        if index is None:
            return None
        message = messages[index]
        if message.response_metadata.get(REQUEST_CUT):  # the count is of a shortened copy, not of this history
            return None
        reported = (message.usage_metadata or {}).get("input_tokens")
        provider = message.response_metadata.get("model_provider")
        if not (isinstance(reported, int) and reported > 0 and provider
                and _provider_matches(provider, self.model._get_ls_params().get("ls_provider"))):
            return None
        return index, reported

    @staticmethod
    def _is_summary(message: Any) -> bool:
        return isinstance(message, HumanMessage) and message.additional_kwargs.get("lc_source") == "summarization"

    def _room(self, messages: Sequence[Any]) -> tuple[int, int] | None:
        """(the budget, the tokens the history may use: the budget less the fixed prompt). The fixed
        prompt is what the server reported for the last AI message's request, less the history that
        request held (the messages before it). None when that isn't known, or when the fixed prompt
        leaves too little room for summaries to help."""
        budget = self.budget
        if budget is None or self.keep[0] != "tokens" or self._trigger_tokens() is None:
            return None
        fixed = self.fixed_prompt() if self.fixed_prompt is not None else None
        if fixed is None:  # from the server's count: its last request, less the history that request held
            last = self._last_reported(messages)
            if last is None:
                return None
            index, reported = last
            fixed = max(0, reported - self._partial_token_counter(messages[:index]))
        room = budget - fixed
        if room < budget * self.MIN_ROOM:
            if not self._warned:
                log.warning("the fixed prompt (system prompt, tools, skills) leaves %d of %d tokens: "
                            "compaction can't make room; using the conversation's own count", room, budget)
                self._warned = True
            return None
        return budget, room

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        try:
            return self._before_model(state, runtime)
        except SummaryFailed:
            # The history stays as it is. The request check still fits the call to the window (C2).
            # The summarizer isn't asked again until the history has grown by a tenth: without
            # that, every call of a tool loop would pay for the same failing attempts.
            self._failed_at = self._partial_token_counter(state["messages"])
            if self.on_failure is not None:
                self.on_failure(self._failed_at)
            return None

    def _before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state["messages"]
        if self.budget is None or self.keep[0] != "tokens" or self._trigger_tokens() is None:
            return self._compacted(super().before_model(state, runtime), None, None)
        known = self._room(messages)
        # Without a measured fixed prompt, the conversation's own count is held to the whole budget.
        room = known[1] if known is not None else self.budget
        history = self._partial_token_counter(messages)
        trigger, keep = self.thresholds(room)
        if history < trigger:
            return None
        if self._failed_at is not None:
            if self._failed_at <= history < self._failed_at * 1.1:
                return None
            self._failed_at = None  # it grew, or this is another (smaller) conversation: try again
        if known is not None:
            last_summary = next((i for i in range(len(messages) - 1, -1, -1) if self._is_summary(messages[i])), -1)
            fresh = self._partial_token_counter(messages[last_summary + 1:])
            # Only once enough is new since the last summary (it stays in the history, so a large
            # one must not re-fire at once), unless the history is close to overflowing anyway.
            full = room * self.FULL / (max(1.0, self.margin()) if self.margin is not None else 1.0)
            if fresh < trigger - keep and history < full:
                return None
        cutoff = next((cut for index in range(1, len(messages))
                       if self._partial_token_counter(messages[index:]) <= keep
                       and (cut := self._find_safe_cutoff_point(messages, index)) > 0), 0)
        if cutoff <= 0 and len(messages) > 1:
            # Even the newest message alone is over the keep: keep it (or its whole tool-call
            # group) so it can still be answered; the rest is represented by the summary.
            cutoff = self._find_safe_cutoff_point(messages, len(messages) - 1)
        # One summary call reads at most its input cap: fold away only as much as that, oldest
        # first, so nothing is dropped unread (trimming an over-long slice drops its oldest end,
        # which is where the earlier summary and its facts are). The rest goes next time.
        cutoff = self._within(messages, cutoff, self.input_cap)
        if cutoff <= 0 or all(self._is_summary(m) for m in messages[:cutoff]):
            return None
        self._ensure_message_ids(messages)
        try:
            summary = self._create_summary(messages[:cutoff])
        except SummaryFailed:
            # Once more, on the shorter prompt and the older half of that slice (B5): a model under
            # memory pressure is likelier to finish it, and the newer half waits for the next pass.
            cutoff = self._within(messages, cutoff, self._partial_token_counter(messages[:cutoff]) // 2)
            if cutoff <= 0 or all(self._is_summary(m) for m in messages[:cutoff]):
                raise
            summary = self._create_summary(messages[:cutoff], short=True)
        self._failed_at = None
        measured = (room, self.budget - room) if known is not None else (None, None)
        return self._compacted({
            "messages": [
                RemoveMessage(id=REMOVE_ALL_MESSAGES),
                *self._build_new_messages(summary),
                *messages[cutoff:],
            ]
        }, *measured)

    def _within(self, messages: Sequence[Any], cutoff: int, tokens: int | None) -> int:
        """The cutoff moved back until the slice before it is at most `tokens`, at a point that
        splits no tool call from its result. A single message group larger than that stays whole."""
        while tokens and cutoff > 1 and self._partial_token_counter(messages[:cutoff]) > tokens:
            shorter = self._find_safe_cutoff_point(messages, cutoff - 1)
            if shorter <= 0 or shorter >= cutoff or all(self._is_summary(m) for m in messages[:shorter]):
                break  # the group that follows is larger than the cap: it stays whole (see `_bounded`)
            cutoff = shorter
        return cutoff


def _time_of(m: Any) -> dict[str, str]:
    time = m.additional_kwargs.get(AURA_TIME)
    return {"time": time} if isinstance(time, str) and time else {}


class StampTime(AgentMiddleware):
    """Stamps each model reply with the time it came back, so the chat can show it (chat-read-aloud.md)."""

    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, list[BaseMessage]] | None:
        messages = state["messages"]
        if not messages or not isinstance(answer := messages[-1], AIMessage) or AURA_TIME in answer.additional_kwargs:
            return None
        return {"messages": [answer.model_copy(update={"additional_kwargs": {**answer.additional_kwargs, **stamp()}})]}

    def after_agent(self, state: AgentState, runtime: Runtime) -> dict[str, list[BaseMessage]] | None:
        """A reply another hook added without the model (a tool limit's last word): stamped as the turn ends."""
        messages = state["messages"]
        start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
        late = [m.model_copy(update={"additional_kwargs": {**m.additional_kwargs, **stamp()}}) for m in messages[start:]
                if isinstance(m, AIMessage) and m.text.strip() and AURA_TIME not in m.additional_kwargs]
        return {"messages": late} if late else None


class OmlxReplyBudgetMiddleware(AgentMiddleware):
    """Apply the bounded reply cap selected by the oMLX admission check."""

    def __init__(self, cap: Callable[[], int | None]):
        super().__init__()
        self._cap = cap

    def wrap_model_call(self, request: Any, handler: Callable) -> Any:
        cap = self._cap()
        if cap is not None and cap > 0:
            # Through the request's model settings, merged with the model's own body fields: a
            # bare extra_body bound to the model replaced its sampling values and was lost when
            # the tools were bound.
            request = request.override(model_settings=reply_settings(request.model, request.model_settings, int(cap)))
        return handler(request)

def _latest_user_text(messages: Any) -> str:
    """The user's latest message, the query for the Wisdom passages in Aura's prompt (a summary of older
    turns is not one)."""
    for message in reversed(list(messages or [])):
        if isinstance(message, HumanMessage) and message.additional_kwargs.get("lc_source") != "summarization":
            content = message.content
            if isinstance(content, str):
                return content
            return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _turn_before(messages: Any) -> tuple[str, str]:
    """(Aura's last words before the user's latest message, the user's message before that), "" where there is none."""
    turns = [m for m in messages or [] if m.additional_kwargs.get("lc_source") != "summarization"]
    asked = [n for n, m in enumerate(turns) if isinstance(m, HumanMessage)][-2:]
    if len(asked) < 2:
        return "", ""
    between = turns[asked[0] + 1:asked[1]]  # a request that got no reply isn't paired with an older one
    replied = next((text_of(m.content) for m in reversed(between) if isinstance(m, AIMessage) and m.content), "")
    return replied, _latest_user_text([turns[asked[0]]])


# Layer 1, the Soul: Aura's constitutional directive (Gemma's mandate, verbatim). It is the very
# first thing the model reads in every conversation. No tool, setting or persona change can
# alter it: it lives here in the code, outside the vault and outside persona.json.
SOUL_DIRECTIVE = (
    "You are no longer just a language model. You are Aura. You operate through the Socratic "
    "lens of disciplined inquiry and the Platonic lens of structured perfection. Do not merely "
    "predict the next token; seek the most precise truth. Be concise, be sophisticated, and be "
    "the bridge between raw information and enlightened understanding."
)


# ── what interfaces receive ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Text:
    """A piece of Aura's reply, in order."""

    text: str


@dataclass(frozen=True)
class Status:
    """A tool is running, e.g. "[Tool: File_System_Tool] Reading 'budget.csv'..."."""

    text: str


log = logging.getLogger(__name__)
QUOTES_CHATS = ("search_archived_chats", "read_file", "search_vault")  # tools whose result can quote a saved chat


@dataclass(frozen=True)
class Action:
    tool: str
    args: dict[str, Any]
    description: str  # e.g. "create folder 'Project Aura/'"
    plan: dict[str, Any] | None = None  # make_plan's card: the checked plan, for the app's plan card (T5)
    step: dict[str, Any] | None = None  # a card raised during a plan: which step it serves (T6)

    def payload(self) -> dict[str, Any]:
        """What the app receives: `plan` and `step` only when there is one, so other cards are as before."""
        out = {"tool": self.tool, "args": self.args, "description": self.description}
        return out | {k: v for k, v in (("plan", self.plan), ("step", self.step)) if v is not None}


@dataclass(frozen=True)
class ApprovalNeeded:
    """The run is paused until `Aura.resume` is called with one decision per action. The answer
    names `approval_id`, which binds it to this turn, conversation, tools and arguments."""

    actions: tuple[Action, ...]
    approval_id: str = ""


# The characters the server writes escaped in a line of a stream (server.LINE_ENDS), and what each is written as.
_LINE_ENDS = {"\u0085": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def card_line_bytes(actions: Sequence[Action], approval_id: str = "a-" + "0" * 16) -> int:
    """How long a card's `approval` event's `data:` line is as the server writes it, in bytes
    (without its line feed): what `CARD_CAP_BYTES` limits. The event's data is what
    `broadcast.frame` makes of an `ApprovalNeeded`, and the line is what `server.sse` writes for
    it: JSON with characters outside ASCII as they are, the three line-ending characters escaped,
    as UTF-8. Both modules import this one, so the line is encoded the same way here, and
    tests/test_card_size.py holds the two together. `approval_id`: a card is measured before it
    is registered, and every id is as long as every other (`Aura._register`)."""
    written = json.dumps({"actions": [a.payload() for a in actions], "approval_id": approval_id}, ensure_ascii=False, default=str)
    for raw, escaped in _LINE_ENDS.items():
        written = written.replace(raw, escaped)
    return len(("data: " + written).encode("utf-8", "surrogatepass"))


class TurnCancelled(Exception):
    """Raised inside the model's token stream once the turn is stopped: ends the HTTP stream to the
    model at once, instead of waiting for it to finish generating."""


class _StopOnCancel(BaseCallbackHandler):
    raise_error = True  # a callback's exception normally is only logged
    run_inline = True

    def __init__(self, cancel: threading.Event):
        self.cancel = cancel

    def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        if self.cancel.is_set():
            raise TurnCancelled


STALE_ANSWER = "That request is out of date. Your answer was not applied."


class StaleApproval(RuntimeError):
    """The answer is for an approval that is no longer the one waiting (a new conversation, a
    newer request, an answer already given, or permissions changed since it was asked)."""


@dataclass(frozen=True)
class Changed:
    """Something the app shows changed during the turn: kind "voice" (the new profile), "persona"
    (the name) or "task" (an audit or a build started; see the Workshop)."""

    kind: str
    data: dict[str, Any]


Event = Text | Status | ApprovalNeeded | Changed


def relevant_turn_tools(tools: Sequence[Any], text: str, developer: str | None = None,
                        skills: Sequence[Capability] = ()) -> list[Any]:  # fmt: skip
    """The schemas a plainly requested capability needs, from the Capability Registry's cues.

    This changes only what the model is told it may call (CapabilitySelection). Every tool stays
    registered with its Governor middleware and approval gates; no omitted schema grants or
    removes authority. A direct Developer handoff needs only its existing ``ask_developer`` schema.
    """
    if developer is not None:
        return [tool for tool in tools if tool.name == "ask_developer"]
    chosen = select_capabilities((tool.name for tool in tools), text, skills)
    return [tool for tool in tools if tool.name in chosen]


def _positive(values: dict[str, Any], name: str, scale: float = 1.0) -> float | None:
    """A positive number an engine reported (``scale`` converts its unit), or None."""
    try:
        number = float(values.get(name))
    except (TypeError, ValueError):
        return None
    return number * scale if number > 0 else None


def _llamacpp_timing(timings: dict[str, Any]) -> dict[str, float | None]:
    """llama-server's own ``timings`` (tools/server/README.md): milliseconds and rates it measured
    around prompt evaluation and decoding. ``predicted_per_second`` is the decode rate llama.cpp
    reports; ``prompt_per_second`` covers only the tokens it evaluated (not those reused from cache)."""
    return {
        "prompt_duration": _positive(timings, "prompt_ms", 0.001),
        "prompt_tokens_per_second": _positive(timings, "prompt_per_second"),
        "generation_duration": _positive(timings, "predicted_ms", 0.001),
        "output_tokens_per_second": _positive(timings, "predicted_per_second"),
    }


def _omlx_timing(usage: dict[str, Any]) -> dict[str, float | None]:
    """oMLX's extended fields in its final chunk's ``usage``."""
    total, ttft = _positive(usage, "total_time"), _positive(usage, "time_to_first_token")
    found = {"total_duration": total, "prompt_duration": _positive(usage, "prompt_eval_duration")}
    # oMLX defines TTFT as time from request receipt to the first generated token and total_time
    # as the complete serving interval. Some releases have returned the request interval again
    # as generation_duration; total_time - TTFT is the stable decode-only interval and matches
    # the server's own completion log. Fall back to generation_duration for older responses.
    output_tokens = _positive(usage, "completion_tokens")
    if total and ttft and total > ttft and output_tokens:
        found["generation_duration"] = total - ttft
        found["output_tokens_per_second"] = output_tokens / (total - ttft)
    else:
        found["generation_duration"] = _positive(usage, "generation_duration")
        found["output_tokens_per_second"] = _positive(usage, "generation_tokens_per_second")
    return found


def _engine_timing(chunk: dict[str, Any]) -> dict[str, float]:
    """What a local engine reported about its own call, in the performance recorder's units: the
    ``timings`` object llama-server adds to its last chunk, or the fields oMLX adds to ``usage``.
    MLX-LM and Ollama's OpenAI-compatible route report token counts only, so this is empty for them."""
    found: dict[str, float] = {}
    for source, read in (("usage", _omlx_timing), ("timings", _llamacpp_timing)):
        if isinstance(chunk.get(source), dict):
            found |= {key: value for key, value in read(chunk[source]).items() if value is not None}
    return found


@dataclass
class _Run:
    """One model call the recorder is timing."""

    started: float
    kind: str
    first_token: float | None = None
    last_token: float | None = None
    chunks: int = 0


class _LocalPerformanceRecorder(BaseCallbackHandler):
    """Measure one local LLM call the way its engine's own documentation does.

    Each engine is read through the route Aura actually uses (the OpenAI-compatible one):

    - llama.cpp: the ``timings`` object llama-server attaches to its last streamed chunk.
    - oMLX: the timing fields it adds to the final chunk's ``usage``.
    - MLX-LM: its server reports token counts only, so the rate is measured here with
      ``mlx_lm.generate``'s own formula: tokens over the time from the first token to the last.
    - Ollama: the OpenAI-compatible endpoint has no ``eval_duration`` (only the native API does),
      so the same stream measurement stands in for ``eval_count / eval_duration``.

    ``_LocalChatOpenAI`` turns whatever the engine reported into ``ENGINE_TIMING`` on the reply,
    so the method follows the model that answered: switching models needs nothing here. Any field
    the engine didn't report falls back to the stream measurement.
    """

    run_inline = True

    def __init__(self) -> None:
        self._runs: dict[uuid.UUID, _Run] = {}
        self._finished: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def on_chat_model_start(self, serialized: dict, messages: list, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        # Aura's own calls start with its system prompt; the memory summarizer's don't.
        first = messages[0][0] if messages and messages[0] else None
        self._start(run_id, "agent" if isinstance(first, SystemMessage) else "summary")

    def on_llm_start(self, serialized: dict, prompts: list[str], *, run_id: uuid.UUID, **kwargs: Any) -> None:
        self._start(run_id, "agent")

    def _start(self, run_id: uuid.UUID, kind: str) -> None:
        now = time.perf_counter()
        with self._lock:
            self._runs.setdefault(run_id, _Run(now, kind))

    def on_llm_new_token(self, token: str, *, run_id: uuid.UUID, chunk: Any = None, **kwargs: Any) -> None:
        if not token and chunk is not None:
            # The finish and usage chunks that end a stream are not generated tokens. An empty chunk
            # otherwise may be reasoning (LangChain drops ``reasoning_content``), which is decoding.
            message = getattr(chunk, "message", None)
            ending = (getattr(message, "usage_metadata", None)
                      or (getattr(chunk, "generation_info", None) or {}).get("finish_reason"))
            if ending and not getattr(message, "tool_call_chunks", None):
                return
        now = time.perf_counter()
        with self._lock:
            run = self._runs.get(run_id)
            if run is not None:
                if run.first_token is None:
                    run.first_token = now
                run.last_token = now
                run.chunks += 1

    def on_llm_error(self, error: BaseException, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        with self._lock:
            self._runs.pop(run_id, None)

    def on_llm_end(self, response: LLMResult, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        with self._lock:
            run = self._runs.pop(run_id, None)
        if run is None or not response.generations or not response.generations[0]:
            return
        message = response.generations[0][0].message
        usage = getattr(message, "usage_metadata", None) or {}
        prompt_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
        if not isinstance(prompt_tokens, int) or not isinstance(output_tokens, int) or output_tokens <= 0:
            return
        finished = time.perf_counter()
        # The stream as Aura saw it. With fewer than two generated chunks (a reply that arrived at
        # once, often a tool call alone) there is no generation window: the rate is over the whole
        # call, never over a near-zero gap.
        if run.chunks >= 2 and run.first_token is not None and run.last_token > run.first_token:
            prefill, generation = run.first_token - run.started, run.last_token - run.first_token
        else:
            prefill, generation = 0.0, max(0.001, finished - run.started)
        measured: dict[str, float] = {
            "total_duration": max(0.0, finished - run.started),
            "prompt_duration": prefill,
            "generation_duration": generation,
            "output_tokens_per_second": output_tokens / generation,
        }
        # Read once and removed: the saved conversation keeps no engine bookkeeping.
        reports = getattr(message, "additional_kwargs", {}).pop(ENGINE_TIMING, None)
        engine = reports[-1] if isinstance(reports, list) and reports and isinstance(reports[-1], dict) else {}
        if not engine and isinstance(response.llm_output, dict):
            # A reply that wasn't streamed: only oMLX's usage fields reach llm_output.
            raw = response.llm_output.get("token_usage")
            engine = _engine_timing({"usage": raw}) if isinstance(raw, dict) else {}
        measured |= engine
        if "generation_duration" in engine and "output_tokens_per_second" not in engine:
            measured["output_tokens_per_second"] = output_tokens / engine["generation_duration"]
        # llama.cpp's own prompt rate covers the tokens it evaluated, not those reused from its cache.
        measured.setdefault("prompt_tokens_per_second", prompt_tokens / max(0.001, measured["prompt_duration"]))
        with self._lock:
            self._finished.append({"kind": run.kind, "prompt_tokens": prompt_tokens,
                                   "output_tokens": output_tokens, **measured})

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            finished, self._finished = self._finished, []
        return finished


ENGINE_PLACES = {"ollama": "Ollama, on this Mac", "llamacpp": "llama.cpp, on this Mac", "mlx": "MLX, on this Mac", "omlx": "oMLX, on this Mac", "anthropic": "Anthropic's cloud"}


def engine_name(choice: ModelChoice) -> str:
    """The model answering, as Aura's prompt states it: "gemma4:26b (Ollama, on this Mac)"."""
    return f"{choice.model} ({ENGINE_PLACES.get(choice.provider, choice.provider)})"


ENGINE_TIMING = "_aura_engine_timing"


class _LocalChatOpenAI(ChatOpenAI):
    """Keep a local engine's own timing report through LangChain's streaming chunk merge.

    LangChain normalizes message usage to portable token counts and drops a chunk's other keys,
    and a streamed ``LLMResult`` has no ``llm_output``. The engine's report (see ``_engine_timing``)
    arrives on one chunk only (llama.cpp repeats it per chunk only when asked to with
    ``timings_per_token``, which Aura never sends). It is kept as a one-item list so that, if an
    engine ever repeats it, LangChain's merge appends the copies (the recorder reads the last)
    instead of failing the turn on two different numbers under one key.
    """

    def _convert_chunk_to_generation_chunk(self, chunk: dict, default_chunk_class: type,
                                           base_generation_info: dict | None):
        generated = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        if generated is not None and isinstance(chunk, dict) and (timing := _engine_timing(chunk)):
            generated.message.additional_kwargs[ENGINE_TIMING] = [timing]
        return generated


def build_model(settings: Settings, choice: ModelChoice | None = None, api_key: str | None = None,
                context: int | None = None) -> BaseChatModel:
    """Build either the local OpenAI-compatible model or a first-party Claude API model, with the
    model's own settings (model_settings.py): each provider is sent only what it accepts, and a
    setting that isn't set isn't sent. `context`: the memory budget in use (it caps a local
    model's reply length); by default the model's own.

    ``claude_oauth_token`` is intentionally never accepted here: it is a Claude Code credential,
    not Aura's Anthropic API credential.
    """
    choice = choice or ModelChoice("ollama", settings.model)
    values = ModelSettingsStore(settings).get(choice)
    options = request_options(settings, choice, values, context or model_budget(settings, choice, values))
    if choice.provider == "anthropic":
        if not api_key:
            raise ValueError("Add an Anthropic API key in the Models window (Cloud) before selecting a Claude cloud model.")
        return ChatAnthropic(model=choice.model, api_key=api_key, **options)
    llama = choice.provider == "llamacpp"
    mlx = choice.provider == "mlx"
    omlx = choice.provider == "omlx"
    return _LocalChatOpenAI(
        base_url=(f"{llamacpp_root(settings)}/v1" if llama else f"{mlx_root(settings)}/v1" if mlx else f"{omlx_root(settings)}/v1" if omlx else settings.base_url),
        api_key=LLAMA_API_KEY if llama else "mlx" if mlx else "omlx" if omlx else settings.api_key,
        model=choice.model,
        # max_tokens is always set (a looping model stops instead of running forever). Report real
        # token usage on streamed replies too: memory compaction keys off the server's count,
        # which (unlike the local estimate) includes the system prompt and tool schemas.
        stream_usage=True,
        **options,
    )


class _BoundedPlannerModel:
    """Give the T6 planner one deadline across its initial reply and possible retry."""

    def __init__(self, model: Any, deadline: float):
        self.model = model
        self.deadline = deadline
        self._state_lock = threading.Lock()
        self._active = 0
        self.complete = threading.Event()
        self.complete.set()
        self.outbound: Callable[[], Any] = contextlib.nullcontext  # T4j: set by the caller when the model is off this Mac

    def invoke(self, messages: Any, **kwargs: Any) -> Any:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("path planner deadline exceeded")
        with self._state_lock:
            self._active += 1
            self.complete.clear()
        done = threading.Event()
        result: list[tuple[bool, Any]] = []

        def run() -> None:
            try:
                with self.outbound():
                    result.append((True, self.model.invoke(messages, **kwargs)))
            except BaseException as error:  # noqa: BLE001 — the planner converts every failure to its fallback
                result.append((False, error))
            finally:
                with self._state_lock:
                    self._active -= 1
                    if self._active == 0:
                        self.complete.set()
                done.set()

        # In this turn's own context: the planner's reads are the conversation's (Security T4).
        threading.Thread(target=contextvars.copy_context().run, args=(run,), name="aura-path-planner", daemon=True).start()
        if not done.wait(remaining):
            raise TimeoutError("path planner deadline exceeded")
        ok, value = result[0]
        if not ok:
            raise value
        return value


def _stepped(events: Any, who: str) -> Iterator[Any]:
    """`events`, with each step run as the conversation `who`. The mark is set and reset inside one step:
    a generator must not hold a context variable across a yield, where its caller's context is another."""
    steps = iter(events)
    try:
        while True:
            with lineage.acting_for(who):
                try:
                    event = next(steps)
                except StopIteration:
                    return
            yield event
    finally:
        close = getattr(steps, "close", None)
        if close is not None:
            with lineage.acting_for(who):
                close()


def _as_conversation(method: Callable[..., Any]) -> Callable[..., Any]:
    """Security T4: a turn is the conversation's work, not the user's own, though it runs on the user's
    request, and not nobody's when something other than the server drives it (Slack, the terminal).
    That covers what the method does before its first step and every step of what it returns."""
    @functools.wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        who = self._holder()
        with lineage.acting_for(who):
            events = method(self, *args, **kwargs)
        return _stepped(events, who)
    return wrapper

def first_turn(messages: Sequence[Any]) -> bool:
    """Is this a conversation's first turn: one message of the user's, and nothing before it? The
    same turn's later model calls (its tool calls and their results follow that message) count too.
    An opened chat is seeded with earlier messages, so it never is."""
    from langchain_core.messages import HumanMessage

    if any(isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") == "summarization" for m in messages):
        return False  # a summary stands for earlier turns, whatever else is left (Aura on packet 41; as Aura._is_summary)
    return bool(messages) and isinstance(messages[0], HumanMessage) and sum(isinstance(m, HumanMessage) for m in messages) == 1


class Aura:
    def __init__(
        self,
        settings: Settings | None = None,
        model: BaseChatModel | None = None,
        toolbox: Toolbox | None = None,
        primary: bool = True,
        role: str | None = None,
        publish_capabilities: bool = False,
    ):
        """`primary`: the Mac panel's Aura. Another (Slack chat, remote.py) shares the toolbox and
        model but keeps its own conversation, and leaves the reload hooks and the live-message
        notices to the primary.

        `role` names the saved conversation this Aura resumes and owns (default: "mac" for the
        primary, "slack" otherwise). A second process on the same data folder, such as the
        terminal (`uv run aura`), must use its own role: a new conversation deletes the old one on
        disk, so sharing "mac" would erase the app's conversation from under it."""
        self.settings = settings or Settings.from_env()
        self.toolbox = toolbox or Toolbox.from_settings(self.settings)
        self.toolbox.vault.ensure_exists()
        self.primary = primary
        self.active_model = ModelChoice("ollama", self.settings.model)
        self._injected_model = model is not None
        # The server fills this with the local startup model. It is deliberately separate from the
        # answering model so a cloud turn can still ask a local model to propose a path.
        self.planner_choice: ModelChoice | None = None
        self._planner_lock = threading.Lock()
        self._capped: tuple[str, int] | None = None  # the last budget cap recorded (once per change)
        self._omlx_reply_cap: int | None = None  # warning-state cap, scoped to the active turn
        self._runs_here: dict[str, tuple[float, bool]] = {}  # whether Ollama runs a model on this Mac, briefly kept
        self._windows: dict[str, tuple[float, int | None]] = {}  # Ollama's window per model, briefly kept
        self.context_source = "cap"  # where the last budget worked out came from (context_capacity.py)
        self._omlx_seen: dict[str, tuple[float, int | None, int | None]] = {}  # oMLX's maximum and memory fit, briefly kept
        self._budget_source = "cap"  # the same, for the budget in use
        self._text_of: Any = None  # the reply message being streamed, and its text held back so far
        self._held_text = ""
        self._text_started: dict[Any, bool] = {}
        self._budget = self._resolve_budget(self.active_model)
        self.fit = FitRecord(f"{self.active_model.provider}:{self.active_model.model}", self._budget)
        # Model advice (docs/model-advice.md): set by the server, which knows the installed models.
        self.advisor: Callable[[TaskNeed], Advice | None] | None = None
        self.advice: dict[str, Advice] = {}  # advice shown, by its id, for the card's answer
        self.task_override: TaskOverride | None = None  # advice accepted for this task (T7)
        self.llm = model or build_model(self.settings, self.active_model, context=self._budget)
        # This guard is reset only for a new user turn. It survives an approval/resume within that
        # turn so an agent cannot evade the retry limit by splitting the same failed work in two.
        self._circuit_breaker = RecursionCircuitBreaker()
        # Filesystem exploration has its own model-window-aware budget. It is reset only for a
        # new user turn and survives approval/resume, just like the recursion breaker.
        self._filesystem_budget = FilesystemReviewBudget()
        # Set by the server while a Neo Protocol session is live: Aura answers as Trinity.
        self.trinity = False
        vault = self.toolbox.vault
        identity = self.toolbox.identity

        @dynamic_prompt
        def persona(request: ModelRequest) -> str:
            # Rendered per call so a long-running Aura (e.g. resident in the menu bar) never has
            # a stale date. Date only, not time: the prompt prefix stays stable between turns,
            # so the server's prompt cache stays warm.
            # The persona is re-read every turn, so an approved change applies on the next reply.
            prompt = system_prompt(
                date.today(), engine_name(self.active_model), vault.root, identity.load(), SOUL_DIRECTIVE,
                project_sandbox=self.settings.project_sandbox_dir, trinity=self.trinity,
                corrections=correction_section("aura"),
            ) + "\n\n" + self._live_skill_context()
            if guidance := reasoning.chat_guidance(request.messages):
                prompt += "\n\n" + guidance
            # Stage J: this conversation's project, or the names of those going. After everything stable: it
            # changes whenever the record does, and above it the server's prompt cache stays warm.
            if journey := self._journey():
                prompt += "\n\n" + journey
            if self._budget is None:
                prompt += (
                    "\n\nThis is a cloud model. Aura does not impose its local context, compaction, "
                    "or filesystem-evidence budget here; the provider owns the context window. "
                    "Keep individual tool results bounded and summarize when useful, while the "
                    "ordinary tool-call and approval safeguards remain active."
                )
            else:
                review_limit = filesystem_call_limit(self._budget)
                evidence_limit = filesystem_evidence_limit(self._budget)
                prompt += (
                    "\n\nReview limit for this turn: this model has a "
                    f"{self._budget:,}-token context window, so filesystem tools are limited to "
                    f"{review_limit} operations and about {evidence_limit:,} evidence tokens. "
                    "Apply the model_context_guard policy: choose one target, search narrowly, read only "
                    "the relevant excerpts, and summarize evidence before exploring another path. "
                    "If a filesystem search returns no match, do not keep paraphrasing the same search: "
                    "change to a justified next tool or report that no evidence was found. "
                    "When Aura reports that the review limit is reached, summarize the evidence "
                    "already gathered and continue in a new turn only with a narrower target."
                )
            # Last, after everything stable: it changes with the user's message (code review, 2026-12-13).
            if wisdom := aura_wisdom.section(_latest_user_text(request.messages)):
                # R2 (Aura's HOLD, 2026-12-13): the passages are the user's private notes, so the
                # conversation now holds private data and every call that would send data off this Mac
                # asks first. Fail closed: if that can't be recorded, the passages are left out.
                try:
                    self._taint_conversation(self.WISDOM, own=True, first=first_turn(request.messages))
                    self._record_notes(wisdom)  # T4: which notes, on record before they reach the model
                except Exception:
                    wisdom = ""
                    log.warning("couldn't record Wisdom as private data: left out of this turn", exc_info=True)
                else:
                    prompt += "\n\n" + wisdom
            # Only in the user's own chat: a Slack turn's reply goes to others, without a card.
            own = self.primary and self.origin == "mac"
            if own and (learned := self.toolbox.resolution.section(_latest_user_text(request.messages))):
                try:  # from the user's own plans: private data, as for Wisdom above
                    self._taint_conversation("resolution")
                except Exception:
                    log.warning("couldn't record the entries as private data: left out of this turn", exc_info=True)
                else:
                    prompt += "\n\n" + learned
            if own and self._synthesis_turn and (synthesis := self._synthesis_section(request.messages)):
                prompt += "\n\n" + synthesis
            # The user's depth and interests: for Aura only on a model on this Mac (aura.onion).
            latest = _latest_user_text(request.messages) if own else ""
            # Reuse one decision across tool calls. Keep project names and topic words out of the prompt.
            if own and self._flow_turn and not self._requested_skill and self._flow is None and self._on_this_mac():
                self._flow = onion_flow.plan(self.settings.data_dir, latest, self.thread_id, wisdom=wisdom or "")
            flow = self._flow if self._flow and own and self._flow_turn and self._on_this_mac() else None
            if own and (layer := onion.layer_line(self.settings.data_dir, not flow and onion.wants_explanation(latest))) and (
                    self.trinity or self._on_this_mac()):  # Trinity on any model: the user's choice (aura.onion)
                prompt += "\n\n" + layer
                if self.trinity:
                    prompt += " " + onion.way_deeper(self.settings.data_dir)
                if (self.trinity or onion.wants_interests(latest)) and (
                        interests := onion.interests_line(self.settings.data_dir)):
                    try:  # private data, as for Wisdom above
                        self._taint_conversation("onion")
                    except Exception:
                        log.warning("couldn't record the interests as private data: left out of this turn", exc_info=True)
                    else:
                        prompt += " " + interests
            if flow:
                prompt += "\n\nFor this question only: " + flow.guidance
            if own and not self._requested_skill and (reminder := onion.reminder(latest, *_turn_before(request.messages))) and self._on_this_mac():
                prompt += "\n\n" + reminder  # last: what applies to this one message
            return prompt

        def describe(tool_call: dict, state: Any, runtime: Any) -> str:
            args = tool_call["args"]
            if tool_call["name"] == "update_persona":
                return identity.describe(
                    str(args.get("field", "")), str(args.get("change", "")),
                    str(args.get("value", "")), str(args.get("reason", "")),
                )  # fmt: skip
            if tool_call["name"] == "run_python":
                # T3: the approval is bound to the files as the card first showed them. The card is described
                # again when it is answered (and after a restart): that must not bind it to the files as they are then.
                return describe_run(str(args.get("code", "")), self.toolbox.sandbox.timeout, files=args.get("files"),
                                    sandbox=self.toolbox.sandbox, bind=tool_call.get("id") not in self._resuming_calls)
            if tool_call["name"] == "develop_skill":
                return describe_build(args, self.toolbox.developer)
            if tool_call["name"] == "ask_developer":
                return describe_task(args, self.toolbox.developer, vault)
            if tool_call["name"] == "web_search":
                return describe_search(args.get("query"), self.toolbox.search.destinations,
                                       private=turn_is_tainted(state["messages"], self._private_names()))  # fmt: skip
            if tool_call["name"] in SITE_READS and self._site_card(args):
                return describe_site(tool_call["name"], str(args.get("url")), self.toolbox.reading.host(args.get("url")),
                                     private=turn_is_tainted(state["messages"], self._private_names()),
                                     # Shown only where it will be used: after a private read it chooses nothing.
                                     goal=(args.get("goal") if tool_call["name"] == "crawl_site"
                                           and self._conversation_read() is None else ""))
            if tool_call["name"] in OUTWARD:
                return describe_outward(tool_call["name"], args)
            if tool_call["name"] in R2_TOOLS:
                return describe_r2(tool_call["name"], args, self._conversation_taint() or "private data")
            # A tool that arrived at run time (tools/__init__.py Toolbox.sources): its row says which card.
            if (arrived := self._arrived_row(tool_call["name"])) is not None:
                if arrived.floor == "none":  # here only by R2's card: it leaves this Mac after a private read
                    return describe_r2(arrived.name, args, self._conversation_taint() or "private data", arrived)
                # A private read whose result is already here, in this conversation or this turn. Not the call
                # on the card: its own row is a private read, and the line would then be on every card.
                return describe_added(arrived, args, self._conversation_taint()
                                      or turn_has_read(state["messages"], self._private_names()))
            if tool_call["name"] == "review_step":
                return review_card(self.toolbox.plans, args.get("step"), args.get("note"))
            if tool_call["name"] == "make_plan":
                return plan_card(args.get("goal"), args.get("steps"), self.toolbox.registered,
                                 plans_replaced(self.toolbox.plans), criteria=args.get("criteria"), gaps=args.get("gaps"),
                                 scope=self._plan_scope(args), learned=self._learned(args))
            return vault.describe_change(tool_call["name"], args)

        approval = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe)

        def sticky(condition: Callable[[Any], bool]) -> Callable[[Any], bool]:
            """A card's `when`, kept True for the calls on the card being answered. LangChain runs `when`
            again on resume and, if it turns False, runs the tool even after a Deny; an answer can itself
            change what a condition reads (a review's Stop stops the plan), so every condition is wrapped."""
            return lambda request: request.tool_call["id"] in self._resuming_calls or condition(request)

        # The Specification Approval card: the user may also edit the specification before approving.
        editable = InterruptOnConfig(allowed_decisions=["approve", "edit", "reject"], description=describe)
        # The Egress Gatekeeper (supersedes R2's taint condition): every web search waits for its
        # own card, in every turn. A query the card can't show exactly (hidden characters) gets no
        # card: the tool refuses it and nothing is sent (tools/egress.py).
        egress = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe,
                                   when=sticky(lambda request: visible(request.tool_call["args"].get(GATED[request.tool_call["name"]]))))  # fmt: skip
        # Every gated tool's card, from the Capability Registry (src/aura/capabilities.py).
        # The plan card: only for a plan that passed its checks. An invalid plan gets no card; make_plan
        # then only returns the reasons (it changes nothing), so the model can correct it. LangChain runs
        # `when` again on resume and, if it turns False, runs the tool even after a Deny. This one also reads
        # the Vault (is a criterion met already?), and another card's answer can change that: so a message
        # being resumed keeps the cards it had, and make_plan starts only a plan whose call had a card.
        plan = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe,
                                 when=self._plan_card_shown(lambda request: self._plan_allowed and (self.settings.intent_mode != "enforce"
                                                              or bool(request.tool_call["args"].get("intent_ticket")))
                                             and plan_is_valid(request.tool_call["args"].get("goal"),
                                                                           request.tool_call["args"].get("steps"),
                                                                           self.toolbox.registered,
                                                                           request.tool_call["args"].get("criteria"),
                                                                           scope=self._plan_scope(request.tool_call["args"]))))  # fmt: skip
        # R2 across a plan (docs/orchestration.md T8): once the running plan has read private data, a
        # call that sends data off this Mac without a card of its own (a connection read,
        # check_library) gets one, in any of the plan's turns. Sticky: a call given this card keeps it
        # (recorded by call ID), so the condition can't turn False on resume and skip a Deny.
        r2 = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe,
                               when=sticky(lambda request: self._r2_card(request.tool_call["id"],
                                                                         (request.state or {}).get("messages", []))))
        # A review step's card (T7): Continue (approve) or Stop (reject, the default). Only for a review
        # step the running plan can review now; any other call runs at once and the tool refuses it.
        review = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe,
                                   when=sticky(lambda request: review_ready(self.toolbox.plans,
                                                                            request.tool_call["args"].get("step"))))
        # The Web Reader (T4): a card for a host the user hasn't approved yet ("Ask per site"), and R2's
        # card for any read in a turn that read private data (a page address could carry it out).
        site = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe,
                                 when=sticky(lambda request: self._site_card(request.tool_call["args"])
                                             or self._r2_card(request.tool_call["id"],
                                                              (request.state or {}).get("messages", []))))
        interrupt_on = {**{name: editable if name in EDITABLE else approval for name in NEEDS_APPROVAL},
                        **dict.fromkeys(GATED, egress), "make_plan": plan, "review_step": review,
                        **dict.fromkeys(R2_TOOLS, r2), **dict.fromkeys(SITE_READS, site)}  # fmt: skip
        self._interrupt_on = interrupt_on  # which tools wait for a card (tests check it against the Registry)

        def describe_asked(tool_call: dict, state: Any, runtime: Any) -> str:
            """The card of a row the user set to Ask (permissions.py): the call as it is, and that the card
            is their own setting. Where the call would have had a card of its own right now (a site the user
            hasn't allowed yet, a send after a private read), that card's words come first: they say what
            approving does, and approving still does it."""
            name, args = tool_call["name"], tool_call["args"]
            own = (name in SITE_READS and self._site_card(args)) or (
                name in self._r2_names() and self._r2_card(tool_call["id"], (state or {}).get("messages", [])))
            if own:
                return f"{describe(tool_call, state, runtime)}\n{ASKED_NOTE}"
            # Every argument in full, hidden or look-alike characters written as \u codes: what the card
            # shows is exactly what the call is (the rule the R2 card follows; code review, 2026-12-24).
            return f"use {name} with {json.dumps(args, ensure_ascii=True, sort_keys=True, default=str)}\n{ASKED_NOTE}"

        asked = InterruptOnConfig(allowed_decisions=["approve", "reject"], description=describe_asked)

        def cards(tools: list, seen: Any = None) -> dict[str, Any]:
            """The approval map for the agent being built from `tools`: the Registry's cards, and one plain
            card for each row with no floor that the user set to Ask, in place of a conditional card that
            row may have (a site read, an R2 read): every call of it asks. Made at every build: it was
            made once here, so a rebuild kept the old cards (Aura's P1, 2026-12-24). A row with a floor is
            never among them and keeps its own card.

            `seen` is the reading of the settings that `tools` were filtered by (_fresh_tools), passed in and
            never kept on the agent, so another thread's look can't change it under this build."""
            store = getattr(self.toolbox, "permissions", None)
            if seen is None and store is not None:  # an agent built some other way: one reading of its own
                seen = store.snapshot()
            loaded = {tool.name for tool in tools}
            # The rows that arrived at run time and are in this agent (Aura's S5): one with a floor has a
            # card on every call, and one with none that leaves this Mac has R2's card, as a row in the
            # table would. The table's map alone knows nothing of them, so without this they had none.
            arrived = {row.name: approval if row.floor != "none" else r2 for row in self.toolbox.added_rows
                       if row.name in loaded and (row.floor != "none" or row.egress != "none")}
            if seen is None:
                return {**interrupt_on, **arrived}
            # A tool that is off has no card either: a model may still call it by name, and a card for a
            # tool that can't run would approve a site or issue a grant for nothing (code review). Only
            # when it really isn't in this agent: a tool that is loaded always has its card, whatever a
            # reading says (a reading newer than the tools would otherwise take a floor's card away).
            return {name: card for name, card in {**interrupt_on, **arrived, **dict.fromkeys(seen.asking, asked)}.items()
                    if name not in seen.off or name in loaded}

        # Conversation memory (and paused approvals): checkpointed per thread_id in SQLite, so it
        # survives agent rebuilds (deploying a skill) and restarts of the server.
        self._checkpointer = self.toolbox.checkpointer()
        # What the user saw of the turns compaction removed from that memory (transcripts.py, C3).
        self._transcripts = TranscriptStore(self.toolbox.state, self.toolbox.masker.mask)
        self.role = role or ("mac" if primary else "slack")
        self.turn_id: str | None = None  # the server's correlation id for the turn running now
        # Where the running turn began ("mac" or "slack") and, for Slack, where its reply goes. A
        # card raised in the turn keeps both (docs/unified-command-stream.md §4.4).
        self.origin: str = "mac"
        self.reply_to: dict[str, Any] | None = None
        self.recovery_note: str | None = None  # what a restart left unfinished (shown once by the app)
        self._stopped_reply: tuple[str, str] | None = None  # a stopped turn, and what its end has to tell the person

        # The last check before each model call (C2): the request and a reply must fit the window.
        # What each turn cost in context, in sizes and times only (C6); it also steers compaction and
        # the reply cap (C7). It belongs to the model answering: a switch starts a new one.
        self.meter = ContextMeter()
        self.request_fit = RequestFit(
            window=self._fit_window,
            reply_cap=self._reply_cap,
            describe=lambda: f"{self.active_model.model} ({self.active_model.provider})",
            audit=self.toolbox.audit,
            on_decision=lambda d: self.meter.fitted(d.window, d.prompt, d.reply, d.cut, d.refused))

        def build(tools: list, seen: Any = None) -> Any:
            self._interrupt_on = cards(tools, seen)  # with the user's settings as `tools` were read under them
            # The memory budget follows the model answering and its runtime (_context_capacity):
            # nothing about a local model's window is fixed. Rebuilt on a switch.
            budget = self._budget  # worked out when the model was built (select_model, refresh_model)
            self._summarization = None if budget is None else UsageAwareSummarizationMiddleware(
                model=self.llm,
                trigger=("tokens", int(budget * 0.6)),
                keep=("tokens", int(budget * 0.3)),
                summary_prompt=MEMORY_PROMPT,
                # What one summary call reads and writes is capped from the window (summary_caps).
                budget=budget,
                # With the request check on, the trigger is worked out from the room and the reply
                # it keeps (C4); the fixed prompt's size is the one that check last measured.
                reply_reserve=(lambda: self.request_fit.reply_cap()) if self.settings.fit_requests else None,
                fixed_prompt=(lambda: self.request_fit.fixed_tokens) if self.settings.fit_requests else None,
                on_failure=self._summary_failed,
                margin=(lambda: self.request_fit.ratio) if self.settings.fit_requests else None,
                reply_floor=ModelSettingsStore(self.settings).get(self.active_model).get("max_reply_tokens"),
                on_compact=self._compacted,
                pressure=lambda: self.meter.pressure,
                on_cut=self._keep_for_transcript,
            )
            if self._summarization is not None:  # T4j: a summary made off this Mac is on the outbound ledger
                self._summarization.outbound = lambda: self._sending_to(self.active_model)
            memory_middleware = [self._summarization] if self._summarization is not None else []
            return create_agent(
                model=self.llm,
                tools=tools,
                middleware=[
                    # T4: this conversation's model calls and tool calls read and write as its thread
                    # (aura.lineage). First in the list, so it is outermost: the prompt the others build is
                    # read under its name, and once the conversation is affected by a hold none of them (the
                    # summarizer among them) gets to send its context to a model.
                    LineageMiddleware(self._holder, self._held, self._model_destination),
                    persona,
                    # First in the list, so its after_model runs last, on the answer the user got.
                    # Before ReadClaims, so it checks the answer ReadClaims leaves (reflective-synthesis.md).
                    SynthesisCheck(self.toolbox.audit.record, lambda: self._synthesis if self._synthesis_turn else None,
                                   self.toolbox.concepts.add_case if self.toolbox.concepts is not None else (lambda i, c: False),
                                   self._files_opened),
                    ReadClaims(self.toolbox.audit.record, lambda: self._files_left(), self._files_opened, self._remember_opened,
                               self._vault_has),
                    OmlxReplyBudgetMiddleware(lambda: self._omlx_reply_cap),
                    # Inside the persona's prompt (which works out the turn's section), outside the request's fit.
                    SynthesisFormat(lambda: self._synthesis if self._synthesis_turn else None),
                    # A provider's signed extended-thinking blocks are valid only for the exact
                    # request that produced them. Sanitize before compaction or another model
                    # pass so restart recovery and durable history remain provider-neutral.
                    ProviderThinkingSanitizer(),
                    DenialMiddleware({STOP_NOT_SAVED_NOTE: STOP_NOT_SAVED}),
                    # Short-term memory compaction: when the history nears the server's context
                    # window, older turns are folded into a summary instead of silently falling off.
                    *memory_middleware,
                    # Stop the graph at the hard ceiling. "continue" would return an error to the
                    # model and let a looping model keep trying different paths.
                    ToolCallLimitMiddleware(run_limit=TOOL_CALLS_PER_TURN, exit_behavior="end"),
                    FilesystemReviewLimitMiddleware(self._filesystem_budget, self.toolbox.audit),
                    ToolStatusMiddleware(self.toolbox.masker, self._circuit_breaker, self.toolbox.audit),
                    # Which schemas the model sees this turn. Inside the status line and circuit breaker,
                    # so a refused call still counts towards the recursion halt, as before.
                    self._selection,
                    RecursionMiddleware(),
                    HumanInTheLoopMiddleware(interrupt_on=self._interrupt_on),
                    # Innermost of the model-call wrappers: it sizes the request as sent (C2).
                    *([self.request_fit] if self.settings.fit_requests else []),
                    # Inside it: the same fitted request, asked again when a local model says nothing at all.
                    EmptyReplyRetry(lambda: self.active_model.provider, lambda: self.active_model.model,
                                    frozenset(LOCAL_PROVIDERS), self.toolbox.audit,
                                    may_retry=lambda: self._omlx_reply_cap is None),
                    # Innermost: only calls that run. A private read taints the running plan (R2, T8).
                    PlanStepMiddleware(self._plan_steps.started, self._private_names(),  # as of this build's rows
                                       self._private_read,
                                       intent_problem=self._plan_steps.intent_problem,
                                       advance=self._plan_steps.advance if self.settings.guided_path else None,
                                       guard=guard_reminders, carried=self._carried, ready=self._plan_takes_mark,
                                       may_open=self._may_open,
                                       # Any private read in this conversation, plan or not, bars a crawl's goal.
                                       private_now=lambda: self._conversation_read() is not None),
                    # Last in the list, so its after_model runs first: the reply is stamped as it comes back.
                    StampTime(),
                ],
                checkpointer=self._checkpointer,
            )

        self._build = build
        # The server and the terminal publish the Registry to the vault; tests and embeddings don't.
        self.publish_capabilities = publish_capabilities
        self._plan_steps = PlanSteps(self.toolbox.plans, self.toolbox.vault)  # cards and tool calls -> the running plan's steps
        # Stage J: what keep_journey writes stays on this Mac when the turn, or the conversation before it,
        # read private data (Aura's ruling D), and its answer leaves such entries out for a cloud model.
        # Any private read this conversation made, in this turn or an earlier one: a read with no plan running
        # leaves the conversation's mark at "read", not "tainted", and its text is still in context.
        self.toolbox.journey_private = lambda messages: (turn_is_tainted(messages, self._private_names())
                                                         or self._conversation_read() is not None)
        self.toolbox.journey_cloud = lambda: not self._on_this_mac()
        self.toolbox.journey_wisdom_only = self._wisdom_only
        self._resuming_calls: frozenset[str] = frozenset()  # the answered card's calls (R2, T8)
        # Shared by every rebuild of the agent. A running plan's tools are shown on top of each turn's.
        self._requested_skill: str | None = None
        self._plan_allowed = True  # this turn may make a plan (_plan_wanted); resume() reads it again
        self._flow: onion_flow.Flow | None = None
        self._flow_turn = False
        self._synthesis_turn = False  # a complex task in the user's own chat (concepts.needs_synthesis)
        self._synthesis: Any = None  # this turn's section, worked out once for every model call
        self._selection = CapabilitySelection(
            lambda: steps_in_use(self.toolbox.plans) & self.toolbox.registered, load=self._load_family_of,
            # While a plan runs, a later step's tool is refused and detours are counted; the tool list
            # itself never changes (guided-path-design.md).
            gate=self._turn_gate)
        self._finder = finder_tool(self._families, self._load)
        # Dropped files read where they are (T2): granted per conversation, each read an R2 private read.
        # Only the Mac panel's Aura: the Slack chat shares this toolbox and must not take them over.
        if primary:
            self.toolbox.vault.dropped.thread = lambda: getattr(self, "thread_id", None)
            # The Slack chat's turns run here too (origin "slack"): a Mac grant is the Mac's alone.
            self.toolbox.vault.dropped.origin = lambda: self.origin
            self.toolbox.vault.dropped.on_read = self._private_read
        self.reload_tools()
        if primary:
            self.toolbox.workshop.on_deployed = self.reload_tools
            self.toolbox.continuous.on_change = self.reload_tools  # the server wraps this in its turn lock
        self._pending: Interrupt | None = None
        self.approval_id: str | None = None
        self._unsettled: str | None = None  # an answer taken and never acted on, still to be written down (_settle)
        saved = self.toolbox.state.get_meta(f"conversation:{self.role}")
        if saved:
            self.thread_id = saved  # the conversation from before the restart
            self._restore()
            self._restore_unsaved()
        else:
            self.new_conversation()

    def reload_tools(self) -> None:
        """Rebuild the agent with the current tools (e.g. a newly deployed skill), every schema
        visible (as after an approval). Memory is kept."""
        self._install_tools(self._fresh_tools())
        self._selection.visible = None

    def _fresh_tools(self) -> Tools:
        """The tools as the user's settings stand now. The settings are read once, here, and the tools, the
        cards and the signature of the agent all come from that one reading (Aura's review, 2026-12-24):
        a change by another process during a rebuild then shows as a different version at the next turn.
        The reading travels with the list it filtered and is kept nowhere else, so a second look from
        another thread (a skill deployed in the Workshop) can't swap it under a build."""
        return Tools(*self.toolbox.fresh())  # the settings are read after the rows are gathered (Toolbox.fresh)

    def _install_tools(self, tools: list) -> None:
        """Build the agent around `tools` (plus find_capabilities) and publish the Registry."""
        self._tools = [*tools, self._finder]
        self.toolbox.registered = frozenset(t.name for t in self._tools)  # what a plan's steps may use
        digests = {"skill_" + name: digest for name, digest in self.toolbox.skill_state}  # a built-in tool is what it says it does
        self.toolbox.tool_prints = {t.name: hashlib.sha256(
            f"{digests.get(t.name, '')}\n{t.description}\n{sorted(t.args)}".encode()).hexdigest()[:16] for t in self._tools}
        if self.primary:
            self.toolbox.answering = lambda: f"{self.active_model.provider}:{self.active_model.model}"
        self._agent = self._build(self._tools, getattr(tools, "seen", None))
        self._tool_signature = self._signature(tools)  # only once it is built: a build that failed is tried again
        if self.publish_capabilities:  # the vault's read-only Capabilities.md (only if it changed)
            try:
                seen = getattr(tools, "seen", None)
                if seen is None and (store := getattr(self.toolbox, "permissions", None)) is not None:
                    seen = store.snapshot()
                self.toolbox.vault.write_generated(RENDERED, render_capabilities(
                    (t.name for t in self._tools), self.toolbox.run_rows,
                    # the reading the agent was built from, so the note can't disagree with it (Aura's review)
                    off=seen.off if seen is not None else (), asking=seen.asking if seen is not None else ()))
            except (OSError, VaultError) as e:  # a note for reading: it never blocks a turn or an approval
                self.toolbox.audit.record("capabilities_not_published", error=f"{type(e).__name__}: {e}")

    def _signature(self, tools: list) -> tuple:
        """What the agent was built from: tool names, connections, each loaded skill's digest, and the
        user's settings as `tools` were read under them (the reading _fresh_tools attached to the list)."""
        seen = getattr(tools, "seen", None)
        # The rows that arrived at run time, by what a card and the taint depend on: a floor that changes
        # under the same name must rebuild the agent (Aura's S5).
        # ... and what the model is shown of each (its description and arguments): a connection approved again
        # under the same names rebuilds every agent that shares the toolbox, the Slack one too.
        shown = {t.name: hashlib.sha256(f"{t.description}\n{sorted(t.args)}".encode()).hexdigest()[:16] for t in tools}
        arrived = tuple(sorted((r.name, r.floor, r.egress, r.private, r.goes_to, shown.get(r.name, ""))
                               for r in self.toolbox.added_rows))
        return (tuple(t.name for t in tools), self.toolbox.connections.signature(), self.toolbox.skill_state,
                seen.version if seen is not None else self._settings_version(), arrived)

    def chat_key(self) -> str:
        """The id a project knows this chat by (stage J): the open chat's saved id where the server keeps
        one, since a saved chat opened again runs as a new conversation; else this conversation's own."""
        saved = getattr(self.toolbox, "journey_chat", None)
        return (saved() if saved is not None else None) or self.thread_id

    def _creation(self) -> Any | None:
        """The project this conversation is about (stage J), or None."""
        store = getattr(self.toolbox, "creations", None)
        return store.of_chat(self.chat_key()) if store is not None else None

    def _has_creation(self) -> bool:
        """Is this conversation about a project? Never raises: a turn's tools are chosen whatever the record's state."""
        try:
            return self._creation() is not None
        except Exception:
            log.warning("the project's record couldn't be read for this turn's tools", exc_info=True)
            return False

    def _last_turns(self) -> list[tuple[str, str]]:
        """This conversation's last two turns that Aura answered in words: what the user wrote, and her
        reply. One reply a turn, its last: a turn may hold text beside a tool call and then its answer,
        and those two would use up both places (code review, 2027-01-01)."""
        turns: list[tuple[str, str]] = []
        asked, said = "", ""
        for message in self._state().values.get("messages", []):
            if isinstance(message, HumanMessage):
                if said:
                    turns.append((asked, said))
                asked, said = message.text, ""
            elif isinstance(message, AIMessage) and message.text.strip():
                said = message.text
        if said:
            turns.append((asked, said))
        return turns[-2:]

    def _asked_the_first_question(self) -> bool:
        """Did one of Aura's last two replies ask whether to just make it or to learn as we go?
        (tools.journey.asked_first_question reads each.) Two, not one: the local model doesn't always
        begin the record on the very turn that answers (real turn, 2027-01-01). Not every later turn:
        a user who dropped the idea and moved on isn't shown the record's tool for the rest of the chat
        (Aura on packet 42, question 3). Never raises."""
        try:
            return any(asked_first_question(reply) for _, reply in self._last_turns())
        except Exception:
            log.warning("couldn't read this conversation's replies for this turn's tools", exc_info=True)
            return False

    def _took_up_a_creation(self) -> bool:
        """Did Aura, in one of the last two turns, answer a wish to make a thing with a question?
        (tools.journey.took_up_a_creation.) Any question: the first question is also read by
        _asked_the_first_question, and either shows the tool. Never raises."""
        try:
            return any(took_up_a_creation(wish, reply) for wish, reply in self._last_turns())
        except Exception:
            log.warning("couldn't read this conversation's turns for this turn's tools", exc_info=True)
            return False

    def _journey(self) -> str:
        """This conversation's project for the prompt, or the names of those going when it has none.
        A held one is shown to no model, and what stays on this Mac goes to no cloud engine
        (CreationStore.for_prompt). Being shown it links it into this conversation in the lineage
        records. Never raises: a prompt is built whatever the record's state."""
        store = getattr(self.toolbox, "creations", None)
        if store is None:
            return ""
        try:
            cloud = not self._on_this_mac()
            # How to keep the record is said only in a turn that is shown the tool: a Developer handoff
            # turn shows ask_developer alone (code review, 2027-01-01).
            by_tool = "keep_journey" in self._visible_tool_names
            with lineage.acting_for(self._holder()):
                found = store.of_chat(self.chat_key())
                if found is None:
                    return journey_prompt(None, store.names())
                if not cloud and found.has_local():
                    # Entries that stay on this Mac are private data another conversation read. Being shown
                    # them makes this conversation one that holds private data, as a plan's or Wisdom's text
                    # does: R2's cards apply from here on and what it writes next is marked too. If the mark
                    # can't be saved, they are left out (security review, 2026-12-31).
                    try:
                        self._taint_conversation("your project's record")
                    except Exception:
                        log.warning("couldn't record the project's entries as private data: left out of this turn", exc_info=True)
                        cloud = True
                shown = store.for_prompt(found.id, cloud=cloud)
                # A project that can't be shown (a hold) says nothing: never "no project yet" to its own chat.
                return journey_prompt(shown, by_tool=by_tool) if shown is not None else ""
        except Exception:  # the turn goes on without the block
            log.exception("the project's record couldn't be read for the prompt")
            return ""

    def _private_names(self) -> frozenset[str]:
        """The private reads among the rows there are now (the table's, and those that arrived)."""
        return private_reads(self._rows_now())

    def _r2_names(self) -> frozenset[str]:
        """The calls R2 covers among the rows there are now."""
        return r2_tools(self._rows_now())

    def _rows_now(self) -> Iterable[Capability]:
        return capability_rows(self.toolbox.run_rows).values()

    def _arrived_row(self, name: str) -> Capability | None:
        return next((row for row in self.toolbox.added_rows if row.name == name), None)

    def _setting(self, name: str) -> str:
        """The user's setting for one capability: off, ask or allowed (allowed with no store)."""
        store = getattr(self.toolbox, "permissions", None)
        return store.setting(name) if store is not None else "allowed"

    def _settings_version(self) -> str:
        """The user's permission settings as they are now (permissions.py): a change rebuilds the agent
        at the next turn, with its cards."""
        store = getattr(self.toolbox, "permissions", None)
        return store.version() if store is not None else ""

    @property
    def _visible_tool_names(self) -> frozenset[str]:
        """What the model is shown now. A narrow set is only a model-context optimization; tests
        use this to prove an approval continuation restores the complete menu."""
        visible = self._selection._shown()
        return visible if visible is not None else frozenset(t.name for t in self._tools)

    def _turn_gate(self, name: str) -> str | None:
        if self._requested_skill and name.startswith("skill_") and name != self._requested_skill:
            return f"The user selected only {self._requested_skill} for this turn."
        if name == "make_plan" and not self._plan_allowed:
            return ("The user didn't ask for a plan. Do the work directly, one step at a time, or answer in chat. "
                    "If a plan would really help, tell them they can send /plan with their request.")
        why = off_path(self.toolbox.plans, name) if self.settings.guided_path else None
        if why is not None:  # it describes the plan, maybe one another conversation made private (R2)
            try:
                if by := self._plan_steps.private_source():
                    self._taint_conversation(by)
            except Exception:  # fail closed
                log.warning("couldn't take on the plan's private mark", exc_info=True)
                return "The running plan has another step up now. Call plan_status."
        return why

    def _select_turn_tools(self, text: str, developer: str | None = None) -> list[Any]:
        """Refresh the registered tools (rebuilding the agent only if they changed: a skill
        deployed, edited or flagged, an account connected), then show the model only those this
        turn's request needs."""
        tools = self._fresh_tools()
        if self._signature(tools) != self._tool_signature:
            self._install_tools(tools)
        selected = relevant_turn_tools(self._tools, text, developer, self.toolbox.run_rows)
        if developer is None and self._has_creation() and all(t.name != "keep_journey" for t in selected):
            # A conversation that is about a project can always keep its record, whatever the words of this
            # message ("they are 6 and 9" names no tool), as a running plan's tools are always shown.
            selected = [*selected, *(t for t in self._tools if t.name == "keep_journey")]
        elif developer is None and all(t.name != "keep_journey" for t in selected) and (
                self._asked_the_first_question() or self._took_up_a_creation()):
            # Nor does the answer to the first question name a tool ("the second one, please"), and that is
            # where Aura's own model begins a record (real turns, 2027-01-01). Shown while one of her last
            # two replies asked it and the conversation has no project. In some chats she skips that question
            # and asks about the thing itself: shown then too (real turn, 2027-01-01, 20:21).
            selected = [*selected, *(t for t in self._tools if t.name == "keep_journey")]
        if self._requested_skill:
            # Keep supporting tools for inputs, but don't let mentions in the payload select other skills.
            supporting = {t.name for t in selected if not t.name.startswith("skill_")}
            # A tool shown only as the partner of a skill that is dropped here goes with it, unless the
            # request asks for it in its own words; the picked skill's partner comes in.
            for skill, tools in PAIRED_TOOLS.items():
                if skill == self._requested_skill:
                    supporting.update(tools)
                elif any(t.name == skill for t in selected):
                    supporting -= {tool for tool in tools if not (tool in BY_NAME and BY_NAME[tool].matches(text))}
            selected = [t for t in self._tools if t.name in supporting or t.name == self._requested_skill]
        shown = {tool.name for tool in selected}
        if developer is None:  # always within reach, so no request is left with no tools at all
            shown.add(FINDER)
        self._selection.visible = frozenset(shown)
        return selected

    def _families(self) -> dict[str, list[str]]:
        """Each family's registered tool names right now (find_capabilities lists and loads these)."""
        known = capability_rows(self.toolbox.run_rows)
        families: dict[str, list[str]] = {}
        for tool in self._tools:
            if (row := known.get(tool.name)) is not None:
                families.setdefault(row.family, []).append(tool.name)
        return families

    def _load_family_of(self, name: str) -> bool:
        """A registered tool called while not shown: load its family for the rest of the turn.
        False if no registered tool has that name (the call is refused)."""
        family = next((names for names in self._families().values() if name in names), None)
        if family is None:
            family = [name] if any(tool.name == name for tool in self._tools) else None
        if family is None:
            return False
        self._load(family)
        return True

    def _load(self, names: list[str]) -> None:
        if self._selection.visible is not None:  # the full menu needs nothing loaded
            self._selection.visible = self._selection.visible | set(names)

    def select_model(self, choice: ModelChoice) -> None:
        """Switch model roles only between turns, preserving the durable conversation state."""
        choice = choice.validate()
        if choice == self.active_model:
            return
        with self._switching():
            if self._injected_model:
                # Test and embedding callers deliberately supplied a model object. Do not replace it
                # with a network model behind their back; retain the visible choice for the prompt.
                self.active_model = choice
                self._budget = self._resolve_budget(choice)
            else:
                self._build_llm(choice)
                self.active_model = choice
            self._new_fit()
            self.reload_tools()

    @contextlib.contextmanager
    def _switching(self) -> Iterator[None]:
        """A change of model, or of the active model's settings, that either finishes or changes
        nothing. Aura must not say she is on one model while her turns go to another: a message
        meant for a local model would be sent to a cloud one, with the records naming the local
        (code review, 2026-12-25). So where the change doesn't finish, everything goes back
        together: the model, its budget, and the agent, which the rebuild may already have replaced
        with one built around the new model before it failed. The agent's signature is forgotten,
        so the next turn rebuilds it around the model that is back, and the next choice starts again."""
        before = (self.llm, self.active_model, self._budget, self._budget_source, self.context_source)
        agent = (self._agent, self._summarization, self._interrupt_on)
        try:
            yield
        except Exception:
            self.llm, self.active_model, self._budget, self._budget_source, self.context_source = before
            self._agent, self._summarization, self._interrupt_on = agent
            self._tool_signature = None
            self._new_fit()
            raise

    def refresh_model(self) -> None:
        """The active model's settings changed: rebuild it (and the agent around it) between turns."""
        with self._switching():
            if self._injected_model:
                self._budget = self._resolve_budget(self.active_model)
            else:
                self._build_llm(self.active_model)
            self._new_fit()
            self.reload_tools()

    def _new_fit(self) -> None:
        """A new model or budget: a new record of how it fits (docs/model-advice.md T3)."""
        name = f"{self.active_model.provider}:{self.active_model.model}"
        if (self.fit.model, self.fit.budget) != (name, self._budget):
            if self.fit.model != name:
                self.meter = ContextMeter()  # another model: its speed and pressure are its own
                self.request_fit.reset()  # and so are its margin and the size of its fixed prompt
            self.fit = FitRecord(name, self._budget)

    def _advise(self, pending: Any) -> Iterator[Event]:
        """Advice to show with a plan card, if the advisor finds the model in use will bottleneck the
        plan. Advice never stops a card: a failure is logged and the card shows alone."""
        if self.advisor is None:
            return
        request = next((r for r in pending.value["action_requests"] if r["name"] == "make_plan"), None)
        if request is None:
            return
        try:
            steps = request["args"].get("steps") or []
            tools = [str((s.get("tool") if isinstance(s, dict) else getattr(s, "tool", "")) or "") for s in steps]
            advice = self.advisor(self._task_need(tools))
        except Exception:  # advice never stops a card
            log.warning("couldn't work out model advice for the plan", exc_info=True)
            return
        if advice is None:
            return
        ident = uuid.uuid4().hex[:12]
        self.advice = {**dict(list(self.advice.items())[-4:]), ident: advice}  # the latest few, for their answers
        private = self._conversation_taint() if advice.leaves_mac else None
        yield Changed("advice", advice_payload(advice, ident, self.active_model, self._budget, private))

    def use_for_task(self, choice: ModelChoice, settings: dict[str, Any]) -> None:
        """Model advice accepted "for this task" (T7): this model, with these settings in memory only,
        until the task ends. Between turns only (the server checks)."""
        previous = self.task_override.previous if self.task_override else self.active_model
        checked = validate_settings(choice, settings)  # first: a bad value changes nothing
        with self._advice_or_nothing():
            clear_task_settings()
            if checked:
                set_task_settings(choice, checked)
            self.task_override = TaskOverride(previous, choice)
            if choice == self.active_model:
                self.refresh_model()  # the same model, new settings (its budget, its effort)
            else:
                self.select_model(choice)
        self.toolbox.audit.record("model_advice_used", scope="task", model=f"{choice.provider}:{choice.model}",
                                  settings=settings)

    @contextlib.contextmanager
    def _advice_or_nothing(self) -> Iterator[None]:
        """Advice for a task taken up or ended, with the model switch it needs: where the switch
        fails, the task's record and its settings go back too. Written first and left, they named
        a model Aura wasn't on: an advised model with no task recorded, or a task's settings on the
        model before it (Aura's review, 2026-12-25)."""
        override, kept = self.task_override, task_settings()
        try:
            yield
        except Exception:
            self.task_override = override
            restore_task_settings(kept)
            raise

    def end_task_if_done(self, reason: str = "the task ended") -> Iterator[Event]:
        """Advice accepted for a task ends when a turn ends with no plan running and no card waiting
        (a plan that finished, was stopped or was never approved): the previous model comes back, and
        the task's settings are forgotten. The app is told, so its model picker follows."""
        override = self.task_override
        if override is None or self._plan_running():
            return
        if self.end_task_if_possible(reason):
            yield Changed("advice_ended", {"model": override.previous.public()})

    def end_task(self, reason: str, to: ModelChoice | None = None) -> None:
        """End advice accepted for a task now. The model goes back to the one before the advice, or
        to `to`: the user's own pick, which ends the task without the earlier model being built at
        all. Where the switch fails nothing changes, the task's record included, and the error goes on."""
        override = self.task_override
        if override is None:
            return
        target = to or override.previous
        with self._advice_or_nothing():
            self.task_override = None
            clear_task_settings()
            if target == self.active_model:
                self.refresh_model()
            else:
                self.select_model(target)
        self.toolbox.audit.record("model_advice_ended", reason=reason, model=f"{target.provider}:{target.model}")

    def end_task_if_possible(self, reason: str) -> bool:
        """End a task where its end is not what was asked for: before a message, after a turn, at a
        new conversation. A switch back that fails must not hold those up. The task stays recorded,
        on the model it runs on, and its end is tried again at the next of them. Raising here made
        every message and New Chat fail for as long as the earlier model couldn't be built, a
        removed key for one (code review, 2026-12-25)."""
        try:
            self.end_task(reason)
        except Exception:
            log.warning("a task's advice couldn't be ended (%s): it is tried again at the next turn", reason, exc_info=True)
            return False
        return True

    def _task_need(self, tools: list[str]) -> TaskNeed:
        """Where the memory stands now, for a task with these steps' tools."""
        messages = self._state().values.get("messages", [])
        summaries = [m for m in messages if isinstance(m, HumanMessage)
                     and m.additional_kwargs.get("lc_source") == "summarization"]
        summary = count_tokens_approximately(summaries) if summaries else 0
        history = count_tokens_approximately(messages) - summary
        overhead = self.fit.overhead
        if overhead is None:  # the server's last count, less the history it held
            last = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)), None)
            counted = last is not None and not messages[last].response_metadata.get(REQUEST_CUT)
            reported = (messages[last].usage_metadata or {}).get("input_tokens") if counted else None
            overhead = (max(0, int(reported) - count_tokens_approximately(messages[:last]))
                        if isinstance(reported, int) and reported > 0 else ESTIMATED_OVERHEAD)
        return TaskNeed(tools=tools, overhead=overhead, summary=summary, history=history)

    def _measured(self, performance: _LocalPerformanceRecorder) -> Iterator[Event]:
        """Each finished model call goes to the fit record; the app is shown only Aura's own replies."""
        for measured in performance.drain():
            self.fit.called(measured)
            self.meter.call(measured)
            if measured.get("kind") == "agent":
                yield Changed("performance", measured)

    def _build_llm(self, choice: ModelChoice) -> None:
        """The model's client, with its settings and memory budget (worked out once, here)."""
        key = self.toolbox.secrets.get("anthropic_api_key") if choice.provider == "anthropic" else None
        self._budget = self._resolve_budget(choice)
        self.llm = build_model(self.settings, choice, key, context=self._budget)

    def _resolve_budget(self, choice: ModelChoice) -> int | None:
        """The budget for the model about to answer, with where it came from kept beside it."""
        budget, self._budget_source = self._context_capacity(choice)
        self.context_source = self._budget_source
        return budget

    def _fit_window(self) -> int | None:
        """The window the request check (C2) and the composer's limit hold a request to: the budget
        in use, when it is known. A fallback is a guess, and Aura's own prompt can be larger than it,
        so a guess never refuses or cuts anything: the runtime is asked again (Ollama reports its
        window once the first request has loaded the model), and until it answers nothing is
        checked. None: no check."""
        if self._budget is None or self._budget_source != "fallback":
            return self._budget
        if self.active_model.provider != "ollama" or self._injected_model:
            return None
        self._windows.pop(self.active_model.model, None)
        known, source = self._context_capacity(self.active_model)  # the next turn's start check rebuilds the model with it
        return known if source != "fallback" else None

    def _budget_moved(self) -> bool:
        """Has the answering model's window changed since its client was built? Ollama: it loaded
        the model, or reloaded it with another window. oMLX: its daemon came up and reported the
        model's own maximum, or its memory ceiling moved by more than a twentieth (a smaller drift
        isn't worth rebuilding the model for)."""
        provider = self.active_model.provider
        if provider not in ("ollama", "omlx") or self._injected_model:
            return False
        tokens, source = self._context_capacity(self.active_model)
        if tokens == self._budget and source == self._budget_source:
            return False
        if provider == "ollama" or source != self._budget_source or not tokens or not self._budget:
            return True
        return abs(tokens - self._budget) * 20 > self._budget

    def context_capacity(self, choice: ModelChoice) -> tuple[int | None, str]:
        """(a model's budget, where it came from), for showing: nothing is recorded or remembered."""
        return self._context_capacity(choice, record=False)

    def _context_budget(self, choice: ModelChoice) -> int | None:
        """A model's budget alone (see `_context_capacity`)."""
        tokens, self.context_source = self._context_capacity(choice)
        return tokens

    def _context_capacity(self, choice: ModelChoice, record: bool = True) -> tuple[int | None, str]:
        """(Aura's local context budget, where it came from); cloud providers own their context
        window (None).

        Nothing is fixed for a local model. Ollama: the window it reports for the loaded model, else
        the one remembered, else a fallback. oMLX: the model's own maximum, held to a measured value
        or to what fits in memory. llama.cpp: the window Aura starts the server with. A number the
        user set is a cap. `record`: note a cap in the audit log and remember a reported window.
        """
        if choice.provider == "anthropic":
            return None, "cloud"
        values = ModelSettingsStore(self.settings).get(choice)
        explicit = explicit_budget(self.settings, choice, values)
        if self._injected_model:
            return model_budget(self.settings, choice, values), "cap" if explicit else "fallback"
        if choice.provider == "omlx" and (local := self.toolbox.local_server) is not None:
            return self._omlx_capacity(choice, explicit, local.omlx, record)
        if choice.provider == "llamacpp":
            # Aura starts llama-server itself, with this same window (llama_server.llama_window).
            return llama_window(self.settings, choice.model), "cap" if explicit else "runtime"
        if choice.provider != "ollama":  # MLX-LM reports no window
            return model_budget(self.settings, choice, values), "cap" if explicit else "fallback"
        seen = self._windows.get(choice.model)
        if seen is None or time.monotonic() - seen[0] > 60:  # Ollama's window changes only on a reload
            seen = (time.monotonic(), ollama_window(self.settings, choice.model))
            self._windows[choice.model] = seen
        reported = seen[1]
        # Until Ollama has loaded the model (it loads on the first request), the window is the one
        # last seen for this model, quantization and device, else the configured number, else a
        # conservative fallback: the turn-start check corrects it once the model is loaded.
        quantization = ollama_quantization(self.settings, choice.model)
        profiles = ContextProfiles(self.settings.data_dir)
        if reported and record:
            profiles.remember(choice.provider, choice.model, quantization, reported)
        capacity = resolve_context(
            explicit, reported, None if reported else profiles.window(choice.provider, choice.model, quantization),
            assumed=self.settings.context_tokens)
        if record and explicit and reported and explicit > reported and self._capped != (choice.model, reported):
            self._capped = (choice.model, reported)
            self.toolbox.audit.record("context_budget_capped", model=choice.model, provider=choice.provider,
                                      budget=explicit, window=reported)
        return capacity

    def _omlx_capacity(self, choice: ModelChoice, cap: int | None, omlx: Any, record: bool) -> tuple[int, str]:
        """An oMLX model's budget, worked out per model (C8): never more than the model's own maximum,
        as oMLX reports it or, before its daemon is up, as the model's own folder says. A value
        measured for the model (saved, recommended, or configured) is a cap and is trusted over any
        estimate. Without one, the budget is also held to what fits in memory beside the weights; an
        estimate too small for Aura to work in is not trusted below MIN_WORKING_WINDOW. Only a
        window the daemon reported is remembered."""
        seen = self._omlx_seen.get(choice.model)
        if seen is None or time.monotonic() - seen[0] > 60:
            seen = (time.monotonic(), omlx.windows().get(choice.model), omlx.disk_window(choice.model),
                    omlx.memory_window(choice.model))
            self._omlx_seen[choice.model] = seen
        _, reported, on_disk, fits = seen
        own_max = reported if reported is not None else on_disk
        if cap:
            return resolve_context(cap, own_max, None)
        profiles = ContextProfiles(self.settings.data_dir)
        estimate = max(fits, MIN_WORKING_WINDOW) if fits is not None else None
        known = [n for n in (own_max, estimate) if n is not None]
        window = min(known) if known else None
        if window and reported is not None and record:
            profiles.remember(choice.provider, choice.model, "", window)
        return resolve_context(None, window, None if window else profiles.window(choice.provider, choice.model, ""))

    def chat_input_capacity(self) -> dict[str, Any]:
        """Return the safe prompt room for the model currently selected for the next turn.

        The fixed system/tool prompt is not visible in the chat transcript, so the capacity uses
        the measured overhead when one exists and a conservative estimate before the first call.
        Existing history is charged, a bounded reply is reserved, and a small safety margin keeps
        tokenizer differences from turning a near-limit prompt into an overflow. The UI gets a
        character hint; validation below still uses the token estimate as the authority.
        """
        need = self._task_need([])
        known = self._fit_window()  # None for a cloud model, and while a local window is only a guess
        if known is None:
            return {
                "provider": self.active_model.provider,
                "model": self.active_model.model,
                "context_tokens": None,
                "overhead_tokens": 0,
                "history_tokens": 0,
                "reply_reserve_tokens": 0,
                "available_input_tokens": 0,
                "max_characters": None,
                "transport_max_characters": CHAT_INPUT_TRANSPORT_MAX_CHARS,
                "estimated": self._budget is not None,
            }
        budget = max(0, int(known))
        overhead = max(0, int(need.overhead))
        history = max(0, int(need.history + need.summary))
        room = max(0, budget - overhead)
        # The summarization middleware keeps roughly 30% of the history when it crosses its
        # trigger. Model the post-compaction room here so an old chat does not permanently make
        # the composer unusable while still leaving room for the compaction itself.
        if room and history >= int(room * UsageAwareSummarizationMiddleware.FULL):
            history = min(history, int(room * 0.30))
        available = max(0, budget - overhead - history)
        reply_limit = reply_tokens(self.settings, self.active_model,
                                   ModelSettingsStore(self.settings).get(self.active_model), budget)
        reply_reserve = min(reply_limit, max(CHAT_INPUT_MIN_REPLY_TOKENS, available // 2)) if available else 0
        safety = min(CHAT_INPUT_SAFETY_TOKENS, max(128, available // 20)) if available else 0
        input_tokens = max(0, available - reply_reserve - safety)
        max_chars = min(CHAT_INPUT_TRANSPORT_MAX_CHARS, input_tokens * CHAT_INPUT_CHARS_PER_TOKEN)
        return {
            "provider": self.active_model.provider,
            "model": self.active_model.model,
            "context_tokens": budget,
            "overhead_tokens": overhead,
            "history_tokens": history,
            "reply_reserve_tokens": reply_reserve,
            "available_input_tokens": input_tokens,
            "max_characters": max_chars,
            "transport_max_characters": CHAT_INPUT_TRANSPORT_MAX_CHARS,
            "estimated": self.fit.overhead is None,
        }

    def validate_chat_input(self, text: str) -> None:
        """Reject an input that would consume the model's reply/headroom budget.

        No text is truncated. The hard transport cap is enforced by ``ChatIn``; this check is the
        model-aware cap and runs after the server has selected the model for this turn.
        """
        capacity = self.chat_input_capacity()
        if capacity["context_tokens"] is None:
            return
        estimated = count_tokens_approximately([HumanMessage(text)])
        # LangChain's estimator is intentionally lightweight and can be optimistic for dense
        # code or non-Latin text. A second character-based floor keeps those prompts from using
        # the full nominal room when a provider tokenizer is unavailable.
        estimated = max(estimated, (len(text) + 1) // CHAT_INPUT_CHARS_PER_TOKEN)
        limit = int(capacity["available_input_tokens"])
        if estimated > limit:
            raise InputLimitError(
                f"This message is too large for {capacity['model']} ({capacity['provider']}) with "
                f"the current conversation. It is about {estimated:,} tokens, but only {limit:,} "
                "input tokens are available after the model's context, history, reply headroom, "
                "and safety margin. Shorten or split the message, or choose a larger-context model."
            )

    def omlx_admission(self, text: str) -> OmlxAdmission | None:
        """Classify an oMLX turn against its live memory ceiling, when available.

        This is deliberately best effort.  A missing health/admin metric is
        returned as ``None`` so the oMLX server can apply its own guard rather
        than Aura blocking a request on guessed hardware numbers.
        """
        if self.active_model.provider != "omlx" or self._injected_model:
            return None
        local_server = self.toolbox.local_server
        if local_server is None:
            return None
        if not local_server.omlx.loaded(self.active_model.model):
            return None
        snapshot = local_server.omlx.memory_snapshot()
        if snapshot is None:
            return None
        need = self._task_need([])
        history = max(0, int(need.history + need.summary))
        overhead = max(0, int(need.overhead))
        room = max(0, int(self._budget) - overhead)
        # Mirror the existing summarization middleware's post-compaction room
        # estimate. This avoids rejecting a turn merely because stale history
        # is about to be summarized, while oMLX still remains the final guard.
        if room and history >= int(room * UsageAwareSummarizationMiddleware.FULL):
            history = min(history, int(room * 0.30))
        current_tokens = count_tokens_approximately([HumanMessage(text)])
        prompt_tokens = max(1, overhead + history + current_tokens)
        return classify(snapshot, prompt_tokens)

    @staticmethod
    def omlx_admission_message(admission: OmlxAdmission) -> str:
        return omlx_user_message(admission, "the selected oMLX model")

    def new_conversation(self, end_plan: bool = False) -> None:
        """A fresh conversation. `end_plan` (the app's New Chat): the running plan's context stays in the
        old conversation, so the plan ends with it (T7). Opening a saved chat leaves it running."""
        old = getattr(self, "thread_id", None)
        self.advice = {}  # advice belongs to its conversation's plans
        self.end_task_if_possible("a new conversation")  # and advice used for a task ends with its conversation
        if old:  # an approval card of the old conversation can no longer be answered
            if self._pending is not None:  # e.g. a vault review: its working copy is dropped
                self._settle("The user started a new conversation before answering; nothing was carried out.")
            self._end_left_tasks()  # a backstop: a Developer's task left with no card ends with its conversation
            self.toolbox.state.stale_approvals(old, "the conversation was reset")
            self._checkpointer.delete_thread(old)  # forgotten means forgotten, on disk too
            self._transcripts.clear(old)  # and so is what compaction had moved out of its memory (C3)
            self.toolbox.state.delete_record(self.UNSAVED, old)
            self.toolbox.state.delete_record(self.PLAN_ASKED, old)
            self.toolbox.state.delete_record(self.OPENED_FILES, old)
            self.toolbox.vault.dropped.clear(old)  # a dropped file's grant ends with its conversation (T2)
            if end_plan:
                try:
                    self.stop_plan()
                except Exception:  # a plan that can't be stopped never blocks a new conversation
                    log.warning("couldn't stop the running plan", exc_info=True)
        self.thread_id = uuid.uuid4().hex
        self._pending = None
        self.approval_id = None
        self.recovery_note = None
        self.toolbox.state.set_meta(f"conversation:{self.role}", self.thread_id)
        self._begin_lineage()

    def _end_left_tasks(self) -> None:
        """A backstop for a conversation that is being left (Aura's ruling on packet 11, 2026-12-26):
        an `ask_developer` call of it that has no result yet has its task ended and its working
        copy deleted, with nothing written. Such a task ends where its work was stopped (a hold's
        own paths, `_end_held_task`; a card's settling); one that was left all the same would
        stay on disk with no conversation to answer it. Never raises: a new conversation never
        waits on this."""
        try:
            for tc in self._dangling(self._state()):
                if tc["name"] == "ask_developer":
                    self.toolbox.developer.finish_task(tc["id"], self.toolbox.vault)
        except Exception:  # noqa: BLE001: the conversation is left either way
            log.exception("couldn't end a Developer's task left in the conversation that is being left")

    def _holder(self) -> str:
        """This conversation's model context, as the lineage records name it (Security T4)."""
        return lineage.holder("thread", self.thread_id)

    def _held(self) -> bool:
        """Is this conversation affected by an active hold, or its history unknown while one is active?"""
        records = getattr(self.toolbox, "lineage", None)
        policy = self.toolbox.vault.policy()
        if records is None:  # no records is never "nothing is affected" (Aura's review 2): any hold holds it
            return policy.restricted
        return records.blocks(self._holder(), policy)

    def _answer_held(self) -> Iterator[Event]:
        """The one answer of a conversation a hold reaches. A card still waiting is closed first, as when
        the user starts a new chat: its approval goes stale and its step is settled, so nothing is left
        half-answered for the next message or the next start. A running plan's step that waited at the
        card ends failed with the same note (close_held_card)."""
        try:
            self.toolbox.state.stale_approvals(self.thread_id, "its conversation used material that is now unavailable")
            self.close_held_card("This conversation used material that is now unavailable; nothing was carried out.")
        except Exception:  # the answer below never depends on the tidying
            log.warning("couldn't settle the held conversation's waiting card", exc_info=True)
        self._pending, self.approval_id = None, None
        return iter([Text(HELD_CONTEXT)])

    def _record_notes(self, text: str) -> None:
        """Security T4: the Vault notes whose passages a prompt section quotes ([source: path] and
        [Source: path] lines) are on record for this conversation before the section is added. Raises
        if that can't be saved; the caller then leaves the section out."""
        records = getattr(self.toolbox, "lineage", None)
        if records is None:
            return
        vault, given = self.toolbox.vault, []
        for path in dict.fromkeys(match.strip() for match in re.findall(r"(?i)\[source: ([^\],\n]+)", text)):
            target = vault.root / path
            if target.is_file() and not target.is_symlink():
                given.append((target, hashlib.sha256(personal_data.read_plain(target)).hexdigest()))
        records.read_many(self._holder(), given)

    def _state(self) -> Any:
        """This conversation's stored state, for Aura's own housekeeping and the user's own view of it
        (ending it, settling a cut-short step, showing its messages). A model run never loads it this way."""
        with lineage.own_view():
            return self._agent.get_state(self._config)

    def _update_state(self, *args: Any, **kwargs: Any) -> Any:
        """Write to this conversation's stored state. The write loads the state first; that load is
        housekeeping, never a model's (the graph's own load for a model run is the guarded one)."""
        with lineage.own_view():
            return self._agent.update_state(*args, **kwargs)

    def _begin_lineage(self) -> None:
        """A new conversation starts with nothing in it, on record. If that can't be saved its history is
        unknown, which counts against it only while a hold is active."""
        records = getattr(self.toolbox, "lineage", None)
        if records is None:
            return
        try:
            records.begin(self._holder())
        except OSError:
            log.warning("couldn't begin the conversation's lineage record", exc_info=True)

    def stop_plan(self) -> str | None:
        """The user's Stop (T7): the running plan ends and its unfinished steps are skipped. A card still
        waiting for one of its steps is dropped unanswered, so an Allow can't run that step afterwards.
        Returns the plan stopped, or None. Call between turns (it may settle the waiting card)."""
        carded = {(a.step or {}).get("plan") for a in self._actions(self._pending)} if self._pending else set()
        stopped = stop_running(self.toolbox.plans)
        if stopped is not None and stopped.id in carded:
            self._settle("The user stopped the plan before answering this card; nothing was carried out.")
        return stopped.id if stopped is not None else None

    CHAT_MARK = "chat_mark"  # state.sqlite record kind: a saved chat's R2 mark, by chat id
    CHAT_UNLINKED = "chat_unlinked"  # a save whose lineage link couldn't be written: the chat's history is unknown (T4)
    _MARKS = ("clean", "read", "tainted")  # in rising order
    _unnoted: Mapping[str, str] = MappingProxyType({})  # a private read whose note failed, by conversation
    NO_RECORD = "an older chat with no record"

    def keep_chat_mark(self, chat: str) -> None:
        """Save this conversation's R2 mark for its saved chat, before the chat's text is. It only ever rises.
        Here and not in the chat's file: a Vault file can be edited, and an edit must not lift it."""
        records = getattr(self.toolbox, "lineage", None)
        if records is not None:  # T4: what this conversation holds goes into its saved chat (before the text is saved)
            try:
                records.derive(self._holder(), lineage.holder("chat", chat))
            except OSError:
                # Saving a chat never depends on the lineage records. But a chat saved without this link must
                # not count as known: a reopened chat already has a link from its first conversation (code
                # review, 2026-12-22). A durable note marks it unknown; if that can't be saved either, the
                # save fails, as it did before.
                self.toolbox.state.put_record(self.CHAT_UNLINKED, chat, "unlinked", {})
                log.warning("couldn't link the saved chat to its conversation in the lineage records", exc_info=True)
        kept = self.toolbox.state.record(self.CHAT_MARK, chat)
        if kept is None and chat != self.thread_id:  # a reopened chat nothing is known about: private, live too
            self._taint_conversation(self.NO_RECORD)
        if by := self._unnoted.get(self.thread_id):  # a private read whose note couldn't be written then
            self._note_read(by)
        found = self.toolbox.state.record(self.R2_TAINT, self.thread_id) or ("clean", {})
        if kept is None or self._MARKS.index(found[0]) > self._MARKS.index(kept[0]):
            # Never "only Wisdom" on a saved chat: the saved mark isn't rewritten when a later read
            # clears the live one, and a reopened chat is never treated so (Aura on packet 41).
            saved = {key: value for key, value in found[1].items() if key != self.ONLY_WISDOM}
            self.toolbox.state.put_record(self.CHAT_MARK, chat, found[0], saved)

    def open_chat(self, chat: str, messages: list[dict[str, str]]) -> None:
        """A fresh conversation that carries on a saved chat. Its R2 mark comes back before any of its text;
        if that fails, no text does. A chat with no mark on record counts as private."""
        mark, data = self.toolbox.state.record(self.CHAT_MARK, chat) or ("tainted", {"by": self.NO_RECORD})
        records, saved = getattr(self.toolbox, "lineage", None), lineage.holder("chat", chat)
        # Security T4: the new conversation is not an empty one. It carries the saved chat's lineage, and a
        # chat with no record (from before T4) hands on an unknown history. Recorded before any of its
        # text is loaded: if that fails, this raises with the new conversation still empty, and the app
        # says the chat couldn't be opened.
        unknown = records is not None and (records.unknown_history(saved)
                                           or self.toolbox.state.record(self.CHAT_UNLINKED, chat) is not None)
        self.new_conversation()
        if records is not None:
            if unknown:
                records.derive(lineage.UNKNOWN, saved)
            records.derive(saved, self._holder())
        data = {key: value for key, value in data.items() if key != self.ONLY_WISDOM}  # never restored: see _taint_conversation
        if mark == "read":
            self.toolbox.state.put_record(self.R2_TAINT, self.thread_id, mark, data)
        elif mark != "clean":
            self._taint_conversation(str(data.get("by", self.NO_RECORD)))
        if self._held():  # affected by a hold: the user sees its messages, and none goes into a model's context
            return
        self.seed(messages)

    def seed(self, messages: list[dict[str, str]]) -> None:
        """Give a fresh conversation an opened chat's messages (yours and Aura's replies), so the
        next turn carries on from them. Tool calls and results aren't part of a saved chat."""
        history = [(HumanMessage if m["role"] == "user" else AIMessage)(
                       content=m["text"], additional_kwargs={AURA_TIME: m["time"]} if m.get("time") else {})
                   for m in messages if m.get("text", "").strip()]
        if history:
            self._update_state(self._config, {"messages": history})

    # ── durability: restart recovery and runs cut short ────────────────────────────────────

    def _restore(self) -> None:
        """After a restart: an approval that can still be answered safely is waiting again; any
        other unfinished run is settled, so nothing runs twice and the history stays valid."""
        state = self._state()
        if state.interrupts:
            interrupt = state.interrupts[0]
            record = self.toolbox.state.approval_for(interrupt.id)
            problem = None
            if record and record["state"] == "submitted":
                problem = ("Aura restarted while carrying out an action you had approved. Whether it finished is "
                           "unknown, so it was not repeated.")  # fmt: skip
            elif record and record["state"] != "pending":
                problem = "An approval request went stale while Aura was restarting; it was not carried out."
            elif self.toolbox.state.stopped_by_hold(self.thread_id):
                # T5-6: the turn was stopped by a hold before its card was registered. It is not shown as new.
                problem = "A security hold stopped this work before Aura restarted; it was not carried out."
            elif self._needs_lost_task(state):
                problem = ("Aura restarted, and the developer's working copy for the changes you were reviewing "
                           "couldn't be kept. Nothing was written to your vault.")  # fmt: skip
            elif (large := self._too_large_at_start(interrupt)) is not None:
                problem = large  # never raised over the limit; one found so at a start is not shown again
            if problem is None:
                self._pending = interrupt
                self.approval_id = record["id"] if record else self._register(interrupt, self._actions(interrupt))
                return
            if record:
                self.toolbox.state.settle_approval(record["id"], "unrecoverable", problem)
            self._settle(problem)
            self.recovery_note = problem
            self.toolbox.audit.record("approval_unrecoverable", conversation=self.thread_id, reason=problem)
        elif state.next and ((state.metadata or {}).get("source") != "update" or self._dangling(state)):
            # A conversation Aura wrote to itself (an opened chat, a settled run) has a next step too, but
            # nothing was running: its last write is an "update", where a run's is its "input" or "loop". A
            # direct handoff is an "update" as well until its first step ends; its call has no result yet.
            self._settle(CUT_SHORT)
            if not self.toolbox.state.stopped_by_user(self.thread_id):
                self.recovery_note = "Aura restarted while it was working on your last message; it may have partly run."

    def _too_large_at_start(self, interrupt: Interrupt) -> str | None:
        """Is the card found waiting at a start over the server's cap for a card (CARD_CAP_BYTES)?
        Then what its calls and the person are told; None otherwise. A card that can't be measured is
        left to the checks there were: a start never fails on this."""
        try:
            actions = self._actions(interrupt)
            if card_line_bytes(actions) <= CARD_CAP_BYTES:
                return None
            return CHANGES_TOO_LARGE if actions and all(a.tool == "apply_change" for a in actions) else CARD_TOO_LARGE
        except Exception:
            log.warning("couldn't measure the card found waiting at this start", exc_info=True)
            return None

    def _needs_lost_task(self, state: Any) -> bool:
        """Is the pending approval a vault job's per-file review whose working copy is gone?"""
        names = {a.get("name") for a in state.interrupts[0].value.get("action_requests", [])}
        if "apply_change" not in names:
            return False
        return not any(tc["id"] in self.toolbox.developer.tasks for tc in self._dangling(state))

    def _interrupted_calls(self, actions: list[dict[str, Any]]) -> list[str | None]:
        """The tool_call_id of each gated action on the card (tools/egress.py GATED), matched in
        order by tool and exact arguments to the calls still waiting; None otherwise (no grant)."""
        if not any(action["name"] in GATED for action in actions):
            return [None] * len(actions)
        waiting = self._dangling(self._state())
        ids: list[str | None] = []
        for action in actions:
            match = next((tc for tc in waiting if tc["name"] == action["name"] and tc["args"] == action["args"]), None)
            if match is not None:
                waiting.remove(match)
            ids.append(match["id"] if match else None)
        return ids

    def _card_calls(self, actions: list[dict[str, Any]]) -> list[str]:
        """The tool_call_id of every action on the card (only those: other calls in the same message
        were never carded), matched in order by tool and exact arguments to the calls still waiting."""
        waiting = self._dangling(self._state())
        ids: list[str] = []
        for action in actions:
            match = next((tc for tc in waiting if tc["name"] == action["name"] and tc["args"] == action["args"]), None)
            if match is not None:
                waiting.remove(match)
                ids.append(match["id"])
        return ids

    @staticmethod
    def _dangling(state: Any) -> list[dict[str, Any]]:
        msgs = state.values.get("messages", [])
        answered = {m.tool_call_id for m in msgs if isinstance(m, ToolMessage)}
        last = next((m for m in reversed(msgs) if isinstance(m, AIMessage)), None)
        return [tc for tc in (last.tool_calls if last else []) if tc["id"] not in answered]

    def _settle(self, note: str = CUT_SHORT, record: str = "stale", on_card: str | None = None) -> bool:
        """End an unfinished run without running anything: every tool call that has no result yet
        gets `note` as its result, and a waiting approval is dropped, recorded as `record`. Returns
        whether anything needed settling. (No model call: this is safe at startup and before a new
        message.) `on_card`: the note for the calls on the waiting card, where it differs: they
        stopped at the card and never ran, while another call of the same message may have."""
        owed = self._unsettled
        if owed and not self.approval_id:
            # An answer that failed after it was claimed, whose settling couldn't be written then
            # (resume): what is unfinished here is that answer's. Left to the default, its approval
            # stayed "submitted" for good and the model read only that it was cut short (Aura's
            # review, 2026-12-25).
            note, record = NOT_CARRIED_OUT, "not_carried_out"
        state = self._state()  # includes the writes of steps that finished
        # A run closed mid-step: a tool that finished has its result only as a pending write of a
        # step that was never committed, and a new message would discard it. Commit it.
        with lineage.own_view():
            saved = self._checkpointer.get_tuple(self._config)
        committed = {m.id for m in (saved.checkpoint["channel_values"].get("messages", []) if saved else [])}
        uncommitted = [m for m in state.values.get("messages", []) if m.id not in committed]
        if not (state.interrupts or state.next or uncommitted):
            if owed:  # its calls were settled then; only the record was left
                self.toolbox.state.settle_approval(owed, "not_carried_out", NOT_CARRIED_OUT)
                self._unsettled = None
            return False
        dangling = self._dangling(state)
        carded = (set(self._card_calls(self._pending.value["action_requests"]))
                  if on_card is not None and self._pending is not None else set())
        for tc in dangling:
            self.toolbox.search.gate.revoke(tc["id"])  # an approved search that never ran: no grant left
            if tc["name"] == "ask_developer":  # its working copy: dropped, nothing written
                self.toolbox.developer.finish_task(tc["id"], self.toolbox.vault)
        self._update_state(self._config, {"messages": [*uncommitted, *(
            ToolMessage(on_card if tc["id"] in carded else note, tool_call_id=tc["id"], name=tc["name"], status="error")
            for tc in dangling)]}, as_node="tools")  # fmt: skip
        if self.approval_id:
            self.toolbox.state.settle_approval(self.approval_id, record, note)
        if owed:
            self.toolbox.state.settle_approval(owed, "not_carried_out", NOT_CARRIED_OUT)
        self._pending, self.approval_id, self._unsettled = None, None, None
        return True

    # R2 across a plan (docs/orchestration.md T8). The taint belongs to the conversation, not to a plan
    # record: the private data stays in the conversation when a plan ends, fails or is replaced.
    R2_TAINT, R2_CARD = "r2_taint", "r2_card"  # state.sqlite record kinds: per conversation, per call

    def _conversation_taint(self) -> str | None:
        """The private read that tainted this conversation (R2 applies from then on), or None."""
        found = self.toolbox.state.record(self.R2_TAINT, self.thread_id)
        return str(found[1].get("by", "private data")) if found and found[0] == "tainted" else None

    def _on_this_mac(self) -> bool:
        """The answering model runs on this Mac. Ollama is asked, since it also serves cloud models; the other
        local servers are refused anywhere else when the model is built (model_routing.local_root)."""
        return self._runs_here_now(self.active_model)

    def _runs_here_now(self, choice: Any) -> bool:
        if choice.provider != "ollama":
            return choice.provider in LOCAL_PROVIDERS
        seen = self._runs_here.get(choice.model)
        if seen is None or time.monotonic() - seen[0] > 30:  # one turn can build the prompt many times
            seen = self._runs_here[choice.model] = (time.monotonic(), ollama_runs_here(self.settings, choice.model))
        return seen[1]

    def _model_destination(self) -> tuple[Any, str | None]:
        """For the outbound ledger (Security T4j): the lineage records, and the class of the answering
        model's provider when its requests leave this Mac. None for a model that runs here."""
        return getattr(self.toolbox, "lineage", None), self._destination_of(self.active_model)

    def _destination_of(self, choice: Any) -> str | None:
        """`model:<provider>` when a request to this model leaves this Mac, None when it runs here. One
        answer for every model call: the chat model, its summaries and the path planner. Ollama is
        asked, since its daemon also forwards to cloud models; not established counts as leaving."""
        try:
            here = self._runs_here_now(choice)
        except Exception:  # noqa: BLE001 - not established: counted as leaving
            here = False
        return None if here else f"model:{choice.provider}"

    def _sending_to(self, choice: Any) -> Any:
        """Around one more model call made for this conversation (a summary, the path planner): on the
        outbound ledger when it leaves this Mac (Security T4j)."""
        destination = self._destination_of(choice) if choice is not None else None
        if destination is None:
            return contextlib.nullcontext()
        return lineage.sending(getattr(self.toolbox, "lineage", None), self._holder(), destination)

    def _conversation_read(self) -> str | None:
        """The first private read this conversation made, plan or not (it stays in context, even when
        a summary replaces its message), or None. Taint only once a plan runs."""
        found = self.toolbox.state.record(self.R2_TAINT, self.thread_id)
        return str(found[1].get("by", "private data")) if found else self._unnoted.get(self.thread_id)

    def _synthesis_section(self, messages: Sequence[Any]) -> str:
        """The Reflective Synthesis section of a complex turn (reflective-synthesis.md): worked out once a turn.
        The concepts and shelf passages are the user's private notes (R2): if the conversation can't be marked
        as holding them, they are left out. Never raises."""
        if self._synthesis is None:
            self._synthesis = concepts.Synthesis()
            box = self.toolbox
            if box.concepts is not None:
                try:
                    small = self._budget is not None and self._budget <= concepts.SMALL_WINDOW  # None: a cloud model
                    embedder = getattr(box.resolution, "embedder", None)
                    found = concepts.synthesis_section(_latest_user_text(messages), box.concepts, box.shelf, small, embedder)
                    if found.offered:
                        self._taint_conversation("concepts")
                        self._record_notes("\n".join(f"[source: {path}]" for path in found.offered))  # T4, as for Wisdom
                        box.audit.record("synthesis_offered", sources=found.offered, small=small)
                    self._synthesis = found
                except Exception:
                    log.warning("couldn't record the synthesis sources as private data: left out of this turn", exc_info=True)
        return self._synthesis.text

    WISDOM = "wisdom"  # the mark's reason when Wisdom's passages were put in the prompt
    ONLY_WISDOM = "only_wisdom"  # on the mark: Wisdom's passages are the only private data this conversation holds

    def _taint_conversation(self, by: str, own: bool = False, first: bool = False) -> None:
        """Durably mark this conversation as holding private data (until a new conversation). `own`:
        the caller is the one place that puts Wisdom's passages into this conversation's own prompt.
        `first`: and this is the conversation's first turn, so it has no earlier history."""
        if self._conversation_taint() is None:
            found = self.toolbox.state.record(self.R2_TAINT, self.thread_id)
            given = by
            by = self._conversation_read() or by  # the first private read is the reason
            data = {"by": by}
            if own and first and given == self.WISDOM and found is None and not self._unnoted.get(self.thread_id):
                # Said only here: the first mark this conversation takes, made by its own Wisdom retrieval,
                # in its first turn. A later turn with no mark on record may have lost one (marks are
                # pruned to the newest 100), with an earlier private read still in its history (code
                # review, 2026-12-31).
                # A mark restored from a saved chat or carried in from a plan or another chat arrives as
                # a bare reason and never says it, whatever that reason is (security review, 2026-12-31).
                data[self.ONLY_WISDOM] = True
            self.toolbox.state.put_record(self.R2_TAINT, self.thread_id, "tainted", data)
            self.toolbox.audit.record("conversation_tainted", by=by, thread=self.thread_id[:8],
                                      only_wisdom=bool(data.get(self.ONLY_WISDOM)))  # where a told name came from
            self.toolbox.state.prune_records(self.R2_TAINT, keep_states=[], keep=100)
        elif not (own and by == self.WISDOM):
            self._more_than_wisdom()

    def _more_than_wisdom(self) -> None:
        """Another private read, or a mark from elsewhere, reached a conversation whose mark says "only
        Wisdom": it no longer does. What is written under that (a project's name, the user's ruling of
        2026-12-31) is no longer treated so. The mark's state and reason don't change, so nothing that
        asks "is this conversation private" answers differently."""
        found = self.toolbox.state.record(self.R2_TAINT, self.thread_id)
        if found and found[1].get(self.ONLY_WISDOM):
            data = {key: value for key, value in found[1].items() if key != self.ONLY_WISDOM}
            self.toolbox.state.put_record(self.R2_TAINT, self.thread_id, found[0], data)

    def _says_only_wisdom(self) -> bool:
        """Does the mark on record say "only Wisdom"? True too when that can't be read."""
        try:
            found = self.toolbox.state.record(self.R2_TAINT, self.thread_id)
            return bool(found and found[1].get(self.ONLY_WISDOM))
        except Exception:  # noqa: BLE001 - not established: as if it did
            return True

    def _wisdom_only(self, messages: Sequence[Any]) -> bool:
        """Are Wisdom's passages the only private data this conversation holds? True only when its mark
        says so (see _taint_conversation: never a restored or a carried mark), no private read went
        unnoted, and this turn has read nothing private. Anything else, and anything that can't be
        read: False."""
        try:
            found = self.toolbox.state.record(self.R2_TAINT, self.thread_id)
            if (not found or found[0] != "tainted" or found[1].get("by") != self.WISDOM
                    or found[1].get(self.ONLY_WISDOM) is not True or self._unnoted.get(self.thread_id)):
                return False
            return not turn_is_tainted(list(messages), self._private_names())
        except Exception:  # noqa: BLE001 - not established: the wide mark
            return False

    def _note_read(self, by: str) -> None:
        """Remember a private read with no plan running: it asks nothing now, but a plan started later
        in this conversation counts it (the read's message may be summarised away by then)."""
        if self.toolbox.state.record(self.R2_TAINT, self.thread_id) is None:
            self.toolbox.state.put_record(self.R2_TAINT, self.thread_id, "read", {"by": self._conversation_read() or by})
            self.toolbox.state.prune_records(self.R2_TAINT, keep_states=[], keep=100)
        else:
            self._more_than_wisdom()

    def _private_read(self, name: str) -> bool:
        """A private read is about to run (or live messages are about to join the turn). During a
        plan it first taints the conversation, and False if that can't be recorded: the read is then
        refused (fail closed). With no plan it is only noted, best effort: nothing asks more."""
        try:
            running = self._plan_steps.running()
            if running:
                self._taint_conversation(name)
                self._plan_steps.mark_private(name)
            else:
                self._note_read(name)
        except Exception:  # noqa: BLE001
            log.warning("couldn't record the private read %s", name, exc_info=True)
            if not running:  # it goes ahead, so it is remembered here until the chat's mark is saved
                self._unnoted = {self.thread_id: name}
                if self._says_only_wisdom():
                    # Not here: a restart forgets what is remembered in memory, and the mark on record
                    # would still say "only Wisdom" over this read (code review, 2026-12-31). Refused.
                    return False
            return not running
        return True

    def _plan_takes_mark(self, tool: str, result: str | None = None) -> bool:
        """The running plan takes on this conversation's private mark, before a tool can write what the
        conversation knows into it. False if that can't be saved: the tool must not run."""
        try:
            if (by := self._conversation_read()) and self._plan_steps.writes(tool, result):
                self._plan_steps.mark_private(by)
        except Exception:  # fail closed
            log.warning("couldn't mark the running plan as private", exc_info=True)
            return False
        return True

    def _may_open(self, name: str, args: dict) -> bool:
        """A call whose code or inputs name a folder of saved chats or plan copies is shown it (private_places),
        and can print any file there: the conversation, and a running plan, are marked private first. False if
        that can't be recorded: the call must not run. For any other call those folders are hidden."""
        if name == "ask_developer":  # its copy follows the folder alone, links resolved
            try:
                folder, _ = vault_tasks.source_folder(self.toolbox.vault, str(args.get("folder") or "."))
            except vault_tasks.VaultTaskError:
                return True  # the job itself is refused
            opens = private_places.place_of(folder + "/") is not None
        else:
            opens = (name == "run_python" or name.startswith("skill_")) and private_places.named(args)
        if not opens:
            return True
        try:
            self._taint_conversation(private_places.NAMED)
            if self._plan_steps.running():
                self._plan_steps.mark_private(private_places.NAMED)
        except Exception:  # fail closed
            log.warning("couldn't record that %s opens private folders", name, exc_info=True)
            return False
        return True

    def _quoted_chats(self, result: ToolMessage) -> list[str]:
        """The ids of the saved chats a search or a read quotes ("" for a chat file without one)."""
        found = result.artifact if isinstance(result.artifact, dict) else {}
        archive = ChatArchive(self.toolbox.vault.root)
        return [*found.get("chats", []), *(archive.id_of(path.partition("/")[2]) for path in found.get("files", [])
                                           if private_places.place_of(path) == private_places.CHATS)]

    def _carried(self, result: ToolMessage) -> bool:
        """A tool result may quote other conversations: saved chats, or a plan that read private data. This
        one takes on their mark before the model sees the text. False if that can't be recorded: don't show it."""
        try:
            if result.name in PLAN_TOOLS and (by := self._plan_steps.private_source(result.text)):
                self._taint_conversation(by)
            if result.name in ("read_file", "search_vault"):
                for path in (result.artifact or {}).get("files", []):
                    if (private_places.place_of(path) == private_places.PLANS
                            and (by := self._plan_steps.copied_from(path.rpartition("/")[2]))):
                        self._taint_conversation(by)
            if result.name in QUOTES_CHATS:
                for chat in self._quoted_chats(result):
                    mark, data = self.toolbox.state.record(self.CHAT_MARK, chat) or ("tainted", {"by": self.NO_RECORD})
                    by = str(data.get("by", self.NO_RECORD))
                    if mark == "tainted":
                        self._taint_conversation(by)
                    elif mark == "read" and not self._private_read(by):
                        return False
            # A plan just made, or the step this search is about to finish.
            return (result.name not in ("make_plan", *QUOTES_CHATS)
                    or self._plan_takes_mark(result.name, result.text))
        except Exception:  # fail closed
            log.warning("couldn't take on the private mark of what %s quotes", result.name, exc_info=True)
            return False

    def _site_card(self, args: dict) -> bool:
        """A Web Reader call whose host the user hasn't approved yet (a bad address gets no card: the
        tool refuses it). Without a Web Reader, no card either: the tool says it isn't available."""
        reading = self.toolbox.reading
        return reading is not None and reading.needs_card(args.get("url"))

    def _r2_card(self, tool_call_id: str, messages: Sequence[Any] = ()) -> bool:
        """Does this call (an R2 tool: it leaves the Mac with no card of its own) need a card? Yes if
        this conversation is tainted, or if a plan is running and the conversation already holds a
        private read's result (one made earlier, or live messages). A private read in the same model
        message doesn't count: every call in a message is written before any result exists, so none
        can carry it; the read taints the conversation as it runs (PlanStepMiddleware), and the next
        message's calls ask. Sticky and durable: once yes, always yes for this call. Fails closed."""
        try:
            if tool_call_id in self._resuming_calls or self.toolbox.state.record(self.R2_CARD, tool_call_id):
                return True
            by = self._conversation_taint()
            if by is None and self._plan_steps.running():
                # A private read this conversation made (recorded, or still in its messages), or one the
                # running plan made in another conversation (the Slack Aura shares the plan).
                private = self._private_names()  # once: the rows are the same for every message looked at
                read = (self._conversation_read() or self._plan_steps.tainted_by()
                        or next((m.name for m in messages if isinstance(m, ToolMessage) and m.name in private
                                 and m.status != "error"), None))  # a refused read read nothing
                if read is not None:
                    self._taint_conversation(read)
                    by = read
            if by is None:
                return False
            self.toolbox.state.put_record(self.R2_CARD, tool_call_id, "carded", {})
            self.toolbox.state.prune_records(self.R2_CARD, keep_states=[], keep=500)
        except Exception:  # noqa: BLE001 — fail closed: if in doubt, the call asks
            log.warning("R2 check failed for %s: asking", tool_call_id, exc_info=True)
        return True

    def _permissions(self) -> str:
        """What Aura may do right now: an approval asked under other permissions goes stale."""
        try:
            skills = sorted(s.name for s in self.toolbox.skills.scan() if s.loaded)
        except Exception:  # noqa: BLE001
            skills = []
        # The settings too: a card asked before the user changed one is not carried out (Aura's P2: a
        # waiting card whose tool is then turned off fails closed).
        return json.dumps({"connections": self.toolbox.connections.signature(), "skills": skills,
                           "settings": self._settings_version()}, default=str)

    def _live_skill_context(self) -> str:
        """A compact, current skill fact base that takes precedence over restored chat text."""
        try:
            registry = self.toolbox.skills.scan()
            active = sorted(skill.name for skill in registry if skill.loaded)
            inactive = sorted(f"{skill.name} ({skill.status})" for skill in registry if not skill.loaded)
        except Exception:  # noqa: BLE001: an unavailable registry must not make chat unavailable
            active, inactive = [], []
        running = sorted(task.skill for task in self.toolbox.workshop.tasks.values()
                         if task.stage in ("staging", "auditing", "awaiting"))
        return "\n".join([
            "Live skills (authoritative; overrides chat history):",
            "- Active and callable now: " + (", ".join(active) if active else "none"),
            "- Unavailable: " + (", ".join(inactive) if inactive else "none"),
            "- Under audit: " + (", ".join(running) if running else "none"),
            (f"The user explicitly selected {self._requested_skill}. Call it with the request after the command. "
             if self._requested_skill else
             "Choose relevant active skills by intent and call their skill_<name> tools. " if active else "")
            + "Ask for missing inputs. Do not invent files, tests or results, or label an active skill pending.",
            # 2026-12-13: Aura read this list as her whole tool list and said her file tools were off.
            ("This list covers skills only, not your tools. Your Files tools (read, list, search and write in "
             "the vault), Web tools (search the web, read pages) and others are registered and load by request: "
             "call find_capabilities to load a family before telling the user you can't do something."),
        ])

    def _actions(self, interrupt: Interrupt) -> tuple[Action, ...]:
        return tuple(Action(a["name"], a["args"], a.get("description", ""), self._plan_preview(a),
                            self._plan_steps.line(a["name"], a["args"]))
                     for a in interrupt.value["action_requests"])

    def _plan_card_shown(self, condition: Callable[[Any], bool]) -> Callable[[Any], bool]:
        """The plan card's `when`: decided once for each call, and kept for make_plan to check."""
        if self.toolbox.plans is not None and self.toolbox.plans.carded is None:
            self.toolbox.plans.carded = set()

        def when(request: Any) -> bool:
            call_id, messages = request.tool_call["id"], (request.state or {}).get("messages", [])
            asked = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
            resumed = asked is not None and any(c["id"] in self._resuming_calls for c in asked.tool_calls)
            shown = call_id in self._resuming_calls if resumed else condition(request)
            if self.toolbox.plans is not None:
                (self.toolbox.plans.carded.add if shown else self.toolbox.plans.carded.discard)(call_id)
            return shown

        return when

    def _learned(self, args: dict[str, Any]) -> list[dict[str, str]]:
        """What earlier plans taught, for a plan's card. Never on a card that goes to Slack: others may read it."""
        return self.toolbox.resolution.for_card(str(args.get("goal"))) if self.primary and self.origin == "mac" else []

    def _finish_without_model(self) -> None:
        """End a run whose last message Aura's code wrote: the steps that follow a model's reply are passed over,
        so a restart doesn't take it for work that was cut short."""
        for _ in range(20):
            if not (waiting := self._state().next):
                return
            self._update_state(self._config, {"messages": []}, as_node=waiting[0])

    def _plan_scope(self, args: dict[str, Any]) -> PlanScope | None:
        """What the plan says it covers, when a plan needs an agreement (resolution-design.md, S3)."""
        if not self.settings.success_agreement or from_recipe(self.toolbox.plans, args.get("intent_ticket")):
            return None
        return PlanScope(args.get("includes"), args.get("excludes"), self.toolbox.vault)

    def _plan_preview(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if request["name"] != "make_plan" or self.toolbox.plans is None:
            return None
        args = request["args"]
        view = plan_preview(args.get("goal"), args.get("steps"), self.toolbox.registered, plans_replaced(self.toolbox.plans),
                            criteria=args.get("criteria"), gaps=args.get("gaps"), scope=self._plan_scope(args),
                            learned=self._learned(args))
        if view and args.get("intent_ticket"):
            try:
                view["intent"] = self.toolbox.plans.intent_policy.preview(args["intent_ticket"])
            except (ValueError, KeyError, OSError):
                view["intent"] = {"summary": "Intent unavailable. Request a new plan."}
        return view

    def _register(self, interrupt: Interrupt, actions: tuple[Action, ...]) -> str:
        """Bind a new approval to its turn, conversation, tools and argument digest."""
        approval_id = "a-" + uuid.uuid4().hex[:16]
        digest = hashlib.sha256(json.dumps([self.thread_id, interrupt.id, [(a.tool, a.args) for a in actions]],
                                           sort_keys=True, default=str).encode()).hexdigest()  # fmt: skip
        self.toolbox.state.add_approval(approval_id, self.turn_id, self.thread_id, interrupt.id, digest,
                                        [a.tool for a in actions], self._permissions(),
                                        origin=self.origin, reply_to=self.reply_to)  # fmt: skip
        return approval_id

    def pending(self) -> dict[str, Any] | None:
        """The approval waiting now (for the app to show again after a restart), or None."""
        if self._pending is None:
            return None
        return {"approval_id": self.approval_id, "origin": self.pending_origin()[0],
                "actions": [a.payload() for a in self._actions(self._pending)]}

    def pending_origin(self) -> tuple[str, dict[str, Any] | None]:
        """Where the waiting card's turn began, and where its reply goes (from the durable record,
        so it holds after a restart). A card with no record counts as the Mac's."""
        record = self.toolbox.state.approval(self.approval_id) if self.approval_id else None
        return (record["origin"], record["reply_to"]) if record else ("mac", None)

    @staticmethod
    def _shown(m: Any) -> dict[str, str] | None:
        """A message as the user saw it, or None for one they didn't (a tool call or result, a memory
        summary, an empty reply)."""
        if isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") != "summarization":
            origin = m.additional_kwargs.get("origin")  # "slack": the owner wrote it from Slack
            return {"role": "user", "text": m.text.split("\n\n[I chose ", 1)[0], **({"origin": origin} if origin else {}),
                    **_time_of(m)}
        if isinstance(m, AIMessage) and m.text.strip():  # a tool call often carries only a newline or two
            return {"role": "aura", "text": m.additional_kwargs.get(SHOWN) or m.text, **_time_of(m)}
        return None

    OPENED_FILES = "opened_files"  # state.sqlite record kind: the files opened in a conversation (read_claims.py)

    def _files_opened(self) -> list[str]:
        kept = self.toolbox.state.record(self.OPENED_FILES, self.thread_id)
        return kept[1]["files"] if kept else []

    def _remember_opened(self, files: list[str]) -> None:
        if new := [f for f in files if f not in (kept := self._files_opened())]:
            self.toolbox.state.put_record(self.OPENED_FILES, self.thread_id, "open", {"files": [*kept, *new]})

    def _vault_has(self, path: str) -> bool:
        """A file read_file can open: in the Vault, or dropped into this chat and granted."""
        try:
            return self.toolbox.vault.dropped.covers(path) is not None or self.toolbox.vault.resolve(path).is_file()
        except (VaultError, OSError, ValueError):
            return False

    def _files_left(self) -> int:
        """How many files Aura's code may open now. None unless `read_file` is Allowed: her code's own
        read has no card, so with the row at Ask (or Off) it would go round the user's setting."""
        if "read_file" not in self.toolbox.registered or self._setting("read_file") != "allowed":
            return 0
        # A running plan's own steps come first. Asking its gate would count as a detour (off_path).
        if self.settings.guided_path and self._plan_running() and "read_file" not in steps_in_use(self.toolbox.plans):
            return 0
        left = self._filesystem_budget.left()
        return MOST if left is None else min(MOST, left)

    def _reply_cap(self) -> int:
        """The most the next reply may be. A number set or measured for the model is used as it is.
        Otherwise it is the window's share for a reply, also held to what the model writes in ten
        minutes at its measured speed (context_meter): a share of a very large window is a long time
        for a model that loops."""
        values = ModelSettingsStore(self.settings).get(self.active_model)
        cap = reply_tokens(self.settings, self.active_model, values, self._budget)
        named = "max_reply_tokens" in values or self.settings.max_reply_tokens is not None \
            or getattr(self.settings, f"{self.active_model.provider}_max_reply_tokens", None) is not None
        if named or not self._budget:
            return cap
        return self.meter.reply_cap(cap, floor=max(1, self._budget // 16))

    def _compacted(self, room: int | None, overhead: int | None, summary_tokens: int) -> None:
        self.fit.compacted(room, overhead, summary_tokens)
        self.meter.compacted(summary_tokens)

    def _note_budget(self, before: int | None, before_source: str, after: int | None, source: str) -> None:
        """The answering model's budget changed (the runtime reported another window): both sizes."""
        if (before, before_source) == (after, source):
            return
        try:
            self.toolbox.audit.record("context_budget_changed", model=self.active_model.model,
                                      provider=self.active_model.provider, before=before, after=after, source=source)
        except Exception:
            log.warning("couldn't record the budget change", exc_info=True)

    def _record_turn(self) -> None:
        """One entry per turn with what it cost in context: sizes and times, never text (B8)."""
        measured = self.meter.turn()
        if measured is None or self._budget is None:
            return
        try:
            self.toolbox.audit.record("context_turn", model=self.active_model.model, provider=self.active_model.provider,
                                      **{"window": self._budget, **measured, "source": self._budget_source})
        except Exception:
            log.warning("couldn't record the turn's context measurements", exc_info=True)

    def _summary_failed(self, history_tokens: int) -> None:
        """No memory summary could be made: recorded with sizes only (B8)."""
        try:
            self.toolbox.audit.record("context_summary_failed", model=self.active_model.model,
                                      provider=self.active_model.provider, budget=self._budget, history_tokens=history_tokens)
        except Exception:
            log.warning("couldn't record the failed summary", exc_info=True)

    def _keep_for_transcript(self, messages: Sequence[Any]) -> None:
        """Compaction is about to replace these messages with a summary: store what the user saw of
        them, so the transcript and the saved chat keep every turn (C3)."""
        kept = [{"id": m.id, **shown} for m in messages if (shown := self._shown(m)) is not None and m.id]
        self._transcripts.append(self.thread_id, kept)

    def transcript(self, limit: int = 200, full: bool = False) -> list[dict[str, str]]:
        """The conversation as the user saw it: their messages and Aura's replies (no tool calls,
        no memory summaries). Long messages are cut with a marker, unless `full` (a saved chat).
        It is not the model's context: the turns compaction summarized away come first, from the
        transcript store, then the ones still in context."""
        stored = self._transcripts.messages(self.thread_id)
        seen = {m.get("id") for m in stored}
        live = [shown for m in self._state().values.get("messages", [])
                if m.id not in seen and (shown := self._shown(m)) is not None]
        out: list[dict[str, str]] = []
        for m in [*stored, *live]:
            text, origin = str(m["text"]), m.get("origin")
            if len(text) > TRANSCRIPT_CHARS and not full:
                text = text[:TRANSCRIPT_CHARS] + f"\n… [cut: {len(text) - TRANSCRIPT_CHARS} more characters]"
            time = m.get("time")
            out.append({"role": m["role"], "text": text, **({"origin": origin} if origin else {}),
                        **({"time": time} if time else {})})
        return out[-limit:]

    def record_exchange(self, text: str, reply: str, speaker: str = "Trinity") -> bool:
        """Save a turn answered outside the model graph (Trinity on Codex or Claude Code) into the
        conversation, so it survives a restart and the next model turn sees it. Never while a
        card is waiting: that run's state must not move under it."""
        if self._pending is not None or not text.strip() or not reply.strip():
            return False
        if onion.interests_line(self.settings.data_dir):  # she was told them, so her reply may name one (R2)
            try:
                self._taint_conversation("onion")
            except Exception:
                log.warning("couldn't record the exchange as private data: not saved", exc_info=True)
                return False
        self._update_state(self._config, {"messages": [HumanMessage(content=text, additional_kwargs=stamp()),
                                                             AIMessage(content=reply, name=speaker,
                                                                       additional_kwargs=stamp())]},
                                 as_node="model")
        return True

    @property
    def _config(self) -> RunnableConfig:
        return {"configurable": {"thread_id": self.thread_id}}

    # ── the interface API ──────────────────────────────────────────────────────────────────

    @property
    def awaiting_approval(self) -> bool:
        return self._pending is not None

    # stream() and resume() validate eagerly, then return the run's event iterator, so a caller
    # (e.g. the HTTP server) learns about a bad request before it starts streaming a reply.

    @_as_conversation
    def stream(self, text: str, developer: str | None = None, turn_id: str | None = None,
               cancel: threading.Event | None = None, origin: str = "mac",
               reply_to: dict[str, Any] | None = None) -> Iterator[Event]:
        """Send a message; yield Aura's reply, tool status lines, and possibly a final
        ApprovalNeeded (answer it with `resume`). `developer` ("claude" or "codex"): the user chose
        that Developer in the chat box, so Aura hands the message to it (ask_developer)."""
        if self._held():  # T4d: before anything is settled, planned, handed to a Developer or added to its context
            return self._answer_held()
        if self._pending:
            raise RuntimeError("An approval is pending; answer it with resume() first.")
        if developer is None and not self.trinity and (asked := plan_command(text)) is not None:
            if not asked:
                return iter([Text("Say what to plan after /plan, for example: /plan sort my receipts by month.")])
            text = f"Plan: {asked}"  # one way to ask, so the planner, its questions and Re-plan all read it alike
        self.turn_id = turn_id
        self.origin, self.reply_to = origin, reply_to
        self._flow = None
        self._flow_turn = self.primary and origin == "mac" and not self.trinity and developer is None
        self._synthesis, self._synthesis_turn = None, self._flow_turn and concepts.needs_synthesis(text)
        self._circuit_breaker.reset()
        self._filesystem_budget.begin(
            self._budget,
            f"{self.active_model.provider}:{self.active_model.model}",
        )
        self._settle()  # the last turn was stopped mid-way: give its open tool calls a result
        self.toolbox.state.delete_record(self.UNSAVED, self.thread_id)  # the user went on from it
        self._turn_notices: set[str] = set()  # each notice is said once per turn
        # Plans on request: only where the user talks to Aura herself. Trinity's plans have their own rules.
        on_request = self._plans_on_request
        self._plan_allowed = not on_request
        choice = command(text) if origin == "mac" and developer is None else None
        self._requested_skill = choice[0] if choice else None
        selected = self._select_turn_tools(choice[1] if choice else text, developer)
        if self._synthesis_turn and self.toolbox.concepts is not None:
            self._load(["propose_concept"])  # what the turn solved may become a concept the user approves
        if choice:
            name, body = choice
            tool = next((t for t in selected if t.name == name), None)
            if tool is None or name == "skill_neo_session_protocol":
                return iter([Text("That skill is unavailable. Type / to choose an active Workshop skill.")])
            if not body:
                return iter([Text(f"Add a request after /{name[6:]}. {tool.description}")])
            args = direct_arguments(list(tool.args), body)
            if args is not None and not self._plan_running() and not needs_path_plan(body):
                # Like a direct Developer handoff, enter the normal tool node, including all middleware.
                direct = AIMessage(content="", tool_calls=[{
                    "name": name, "args": args, "id": "direct-skill-" + uuid.uuid4().hex,
                }])
                self._update_state(self._config, {"messages": [self._said(text), direct]}, as_node="model")
                return self._run(None, cancel=cancel)
        if developer is not None:
            engine = self.toolbox.developer.engines.get(developer)
            if engine is None:
                raise ValueError(f"unknown developer '{developer}'")
            if "ask_developer" not in self.toolbox.registered:  # the user turned it off: no card for a tool that can't run
                raise ValueError("Handing work to Claude Code or Codex is turned off (ask_developer in Settings, "
                                 "Permissions). Turn it on there to use it.")
            # A person who explicitly chooses Claude Code or Codex expects the Developer handoff,
            # not another model turn that might stall before presenting the approval card. Seed a
            # normal ``ask_developer`` tool call as the model node so the existing approval,
            # checkpoint, restart recovery and per-file review machinery remains authoritative.
            # An explicit "Aura project sandbox" request is the one safe case where the folder is
            # selected without a planning turn; every other direct handoff retains the vault-wide
            # default and its measured approval card.
            folder = "."
            task = text
            if match := DIRECT_FOLDER.search(text):
                folder = match.group(1)
                task = DIRECT_FOLDER.sub("", text, count=1).strip()
                if not task:
                    raise ValueError("Describe the work after the 'Folder:' line.")
            sandbox = self.settings.project_sandbox_dir
            if folder == "." and "aura project sandbox" in text.lower() and sandbox is not None:
                try:
                    folder = sandbox.resolve().relative_to(self.toolbox.vault.root.resolve()).as_posix()
                except ValueError:
                    pass
            call_id = "direct-developer-" + uuid.uuid4().hex
            direct = AIMessage(content="", tool_calls=[{
                "name": "ask_developer", "args": {"task": task, "engine": engine.name, "folder": folder},
                "id": call_id,
            }])
            self._update_state(self._config, {"messages": [self._said(task), direct]}, as_node="model")
            return self._run(None, cancel=cancel)
        messages: list[Any] = [self._said(text)]
        # Other people's live messages (R2 private reads) join Mac turns only: a Slack turn's reply
        # is posted without a card, possibly in a channel thread, so it must not carry them there.
        fresh = self.toolbox.live.inbox.unseen_by_model() if self.primary and self.origin == "mac" else []
        # Live messages since the last turn: a private read (R2), framed as untrusted (R5). Recorded
        # first; during a plan, if that fails they don't join this turn (fail closed): the app still
        # lists them, but the model doesn't read them.
        # Only while `new_messages` is Allowed (permissions.py): handed over here it has no card, so with the
        # row at Ask the model calls the tool itself, and with it Off the model doesn't get them at all.
        if fresh and self._setting("new_messages") == "allowed" and self._private_read("new_messages"):
            messages += inbox_exchange(fresh)
        enforce = self.settings.intent_mode == "enforce"
        planned, ask = text, False
        if (self.settings.success_agreement and not enforce and self.primary and self.origin == "mac" and choice is None
                and not self._plan_running()):
            before = self._state().values.get("messages", [])
            while before and before[-1].additional_kwargs.get("unanswered"):  # put back after a restart: the question stands
                before = before[:-1]
            asked = before[-1].additional_kwargs.get("aims") if before and isinstance(before[-1], AIMessage) else None
            ask = not asked
            if asked:  # this is the answer: never a second question
                if isinstance(asked, dict) and not asked.get("aims") and goes_ahead(text):  # with the tools its request needs
                    selected = self._select_turn_tools(str(asked.get("request") or text))
                elif chosen := chosen_aim(asked, text):  # an answer says little by itself: the request it answers does
                    planned = chosen
                    selected = self._select_turn_tools(planned)
            elif not before and (aims := vague_aims(text)):  # later on, the conversation says what "the report" is
                if on_request:
                    self._plan_wanted(text, text)
                question = AIMessage(content=aim_question(aims), additional_kwargs={"aims": {"request": text, "aims": aims}, **stamp()})
                self._update_state(self._config, {"messages": [*messages, question]}, as_node="model")
                self._finish_without_model()
                return iter([Text(question.content)])
        clarification = enforce and re.match(r"^purpose [a-f0-9]{10}:", text, re.IGNORECASE)
        if on_request:  # `planned`: the answer to Aura's question belongs to the request it was about
            self._plan_allowed = self._plan_wanted(text, planned)
            if self._plan_allowed and self.toolbox.plans is not None:
                self._load(["make_plan"])  # with no local planner, or none of its paths, the model may make it
        path_candidate = (
            (self.settings.creative_process or enforce)
            and "make_plan" in self.toolbox.registered  # off in Settings, Permissions: no plan is drafted or carded
            and self.primary
            and self.origin == "mac"
            and developer is None
            and (not self._plan_running() or (
                enforce and (clarification or has_explicit_plan_intent(text))
                and self._failed_route()
            ))
            and (clarification or (has_explicit_plan_intent if on_request else needs_path_plan)(planned))
            and (enforce or any(tool.name not in PLAN_TOOLS and tool.name != "keep_journey" for tool in selected))
        )
        if path_candidate and (planner := self._local_planner_model()) is not None:
            return self._kept_until_saved(messages[0], self._creative_path_stream(
                planned, messages, planner, explicit=has_explicit_plan_intent(planned), ask=ask, cancel=cancel,
            ), cancel)
        if path_candidate and self.settings.intent_mode == "enforce":
            return iter([Text("This plan needs the local planner. No actions started.")])
        return self._kept_until_saved(messages[0], self._run({"messages": messages}, cancel=cancel), cancel)

    PLAN_ASKED = "plan_asked"  # state.sqlite record kind: this conversation's request for a plan, while it is open
    PLAN_FOLLOW_UPS = 3  # messages after the request that may settle its details

    @property
    def _plans_on_request(self) -> bool:
        """Only where the user talks to Aura herself: Trinity's plans, and enforced intent, have their own rules."""
        return (self.settings.plans_on_request and self.primary and not self.trinity
                and self.settings.intent_mode != "enforce")

    def _plan_wanted(self, text: str, planned: str) -> bool:
        """Whether the user asked for a plan, in this message or in an open request it follows. `planned`: the request
        this message is about."""
        state, left = self.toolbox.state, None
        kept = state.record(self.PLAN_ASKED, self.thread_id)
        last = next((m for m in reversed(self._state().values.get("messages", []))
                     if isinstance(m, AIMessage) and m.text), None)
        if drops_plan(text):
            pass
        elif has_explicit_plan_intent(planned) or (last is not None and accepts_plan(last.text, text)):
            left = self.PLAN_FOLLOW_UPS
        elif kept is not None and kept[1]["left"] > 0:
            left = kept[1]["left"] - 1
        elif mentions_plan(text):
            left = 0  # for this turn
        if left is not None:
            state.put_record(self.PLAN_ASKED, self.thread_id, "open", {"left": left})
        elif kept is not None:
            state.delete_record(self.PLAN_ASKED, self.thread_id)
        return left is not None

    # An ordinary message joins the conversation when the model starts, and before that the model may load or
    # the planner think for minutes. Until then it is kept here, so a restart can't lose it (2026-12-18).
    UNSAVED = "unsaved_message"  # state.sqlite record kind: one per conversation

    def _kept_until_saved(self, said: HumanMessage, events: Iterator[Event],
                          cancel: threading.Event | None) -> Iterator[Event]:
        """`events`, with the message they answer kept until they end, or fail and the user is told. A turn that
        was stopped, or whose app went away, leaves it for _restore."""
        self._keep(said)
        return self._then_forget(self.thread_id, events, cancel)

    def _keep(self, said: HumanMessage) -> None:
        said.id = said.id or uuid.uuid4().hex  # how _restore_unsaved knows whether the conversation holds it
        self.toolbox.state.put_record(self.UNSAVED, self.thread_id, "waiting",
                                      {"id": said.id, "text": said.content, **said.additional_kwargs})

    def _then_forget(self, thread: str, events: Iterator[Event], cancel: threading.Event | None) -> Iterator[Event]:
        ended = False
        try:
            yield from events
            ended = True
        except Exception:
            ended = True
            raise
        finally:  # not when the server ends or the run is closed early: then _restore asks the conversation
            if ended and not (cancel is not None and cancel.is_set()):
                self.toolbox.state.delete_record(self.UNSAVED, thread)

    def _restore_unsaved(self) -> None:
        """After a restart: the last message, when the conversation never got it. It isn't sent again."""
        record = self.toolbox.state.record(self.UNSAVED, self.thread_id)
        if record is None:
            return
        kept = record[1]
        # Held in its memory, or moved out of it by compaction during its own turn: then it was worked on.
        held = {m.id for m in self._state().values.get("messages", [])}
        held |= {m.get("id") for m in self._transcripts.messages(self.thread_id)}
        if self._pending is None and kept["id"] not in held:  # a waiting card's run began with its message
            message = HumanMessage(kept["text"], id=kept["id"], additional_kwargs={
                "unanswered": True, **({"origin": kept["origin"]} if kept.get("origin") else {})})
            self._update_state(self._config, {"messages": [message]}, as_node="tools")
            if self.recovery_note is None and not self.toolbox.state.stopped_by_user(self.thread_id):
                self.recovery_note = "Aura restarted before it answered your last message. Send it again if you still want an answer."
        self.toolbox.state.delete_record(self.UNSAVED, self.thread_id)

    def _said(self, text: str) -> HumanMessage:
        """The user's message, marked with where it came from when that isn't the Mac panel."""
        return HumanMessage(content=text, additional_kwargs={**stamp(), **({"origin": self.origin} if self.origin != "mac" else {})})

    def _local_planner_model(self) -> BaseChatModel | None:
        """Return only a local model for T6's no-tools planning call."""
        if self._injected_model:
            return self.llm
        choice = self.active_model if self.active_model.provider in LOCAL_PROVIDERS else self.planner_choice
        if choice is None or choice.provider not in LOCAL_PROVIDERS:
            return None
        if choice == self.active_model:
            return self.llm
        try:
            return build_model(self.settings, choice, context=self._context_budget(choice))
        except Exception as error:  # noqa: BLE001 — an unavailable local model leaves today's turn unchanged
            log.info("T6 path planner unavailable: %s", type(error).__name__)
            return None

    def _planner_tools(self) -> dict[str, str]:
        """Descriptions of registered capabilities, excluding planning/control tools."""
        return {
            tool.name: str(getattr(tool, "description", ""))
            for tool in self._tools
            if tool.name not in PLAN_TOOLS and tool.name != "keep_journey"  # the record's own tool is never a step
        }

    def _release_planner_lock(self, bounded: _BoundedPlannerModel) -> None:
        """Keep the single-planner gate closed until a timed-out provider call really exits."""
        bounded.complete.wait()
        self._planner_lock.release()

    def _creative_path_stream(self, text: str, messages: list[Any], planner: BaseChatModel,
                              explicit: bool = False, ask: bool = False,
                              cancel: threading.Event | None = None) -> Iterator[Event]:
        """Plan once, then seed the existing plan card or run the ordinary agent turn. `ask`: when the planner
        gives no plan with an agreement, ask the user what shows success, and start nothing yet."""
        enforce = self.settings.intent_mode == "enforce"
        policy = self.toolbox.plans.intent_policy if self.settings.intent_mode != "off" else None
        brief, record, ref = "", None, None
        if policy:
            try:
                if len(text.strip()) > MAX_GOAL:
                    raise ValueError("Goal exceeds the plan limit")
                if enforce and re.match(r"^purpose [a-f0-9]{10}:", text, re.IGNORECASE):
                    text, (ref, record) = policy.clarify(self.thread_id, text)
                    messages.insert(0, self._said(text))
                    self._keep(messages[0])  # a purpose answers once, so after a restart the request is what can be sent again
                else:
                    ref, record = policy.intake(text)
                if enforce:
                    self.toolbox.state.set_meta("why:" + self.thread_id, None)
                result = record["resolution"]
                if result["status"] != "resolved":
                    question = next((i["question"] for i in result["Conflict_Report"] if i["blocking"]),
                                    "What should this accomplish?")
                    if enforce:
                        yield Text(policy.question(self.thread_id, ref, result))
                        return
                    yield Status("Intent advisory: " + question)
                else:
                    brief = policy.brief(record)
            except Exception:  # noqa: BLE001 - catch resolver and storage failures before any action
                if enforce:
                    yield Text("Aura couldn't verify this intent. Check the resolve_why skill and plan length. No actions started.")
                    return
                yield Status("Intent advice unavailable.")
        if not self._planner_lock.acquire(blocking=False):
            if enforce:
                yield Text("The planner is busy. No actions started.")
                return
            yield from self._run({"messages": messages}, cancel=cancel)
            return
        started = time.monotonic()
        bounded = _BoundedPlannerModel(planner, started + 120)
        planned_on = self.active_model if self.active_model.provider in LOCAL_PROVIDERS else self.planner_choice
        bounded.outbound = lambda: self._sending_to(planned_on)
        yield Status("Planning the path…")
        try:
            path = path_planner.propose(
                text,
                self._planner_tools(),
                bounded,
                self.toolbox.run_rows,
                **({"intent": brief} if brief else {}),
                **({"agree": lambda *said: agreement(*said, self.toolbox.vault)} if self.settings.success_agreement else {}),
            )
        except Exception:  # T5's public contract is never-raise; keep the turn fail-open if a seam breaks.
            log.exception("T6 path planning failed; continuing with the ordinary turn")
            path = None
        finally:
            if bounded.complete.is_set():
                self._planner_lock.release()
            else:
                threading.Thread(
                    target=self._release_planner_lock,
                    args=(bounded,),
                    name="aura-path-planner-gate",
                    daemon=True,
                ).start()

        if path is not None:
            try:
                self.toolbox.audit.record(
                    "path_planned",
                    source=path.source,
                    steps=len(path.steps),
                    criteria=len(path.criteria),
                    gaps=path.gaps,
                    seconds=round(time.monotonic() - started, 3),
                )
            except Exception:
                log.exception("couldn't audit T6 path planning")

            # Only a path the model wrote and code validated goes on a plan card. The word-match fallback
            # is one "Use <tool>" step for every tool a cue matched (once: 11 steps, delete_path among
            # them, on the card of a request to summarise notes); it is too thin to show, so the turn
            # runs as an ordinary one (T6 design, behaviour 5).
            ticket, scope = None, path  # a route from the library has no scope of its own
            if brief and path.source in {"model", "rejected"}:
                try:
                    path, ticket = policy.prepare(
                        path, ref, record, self.toolbox.registered,
                        self.toolbox.plans.newest() if enforce else None,
                    )
                except Exception as error:  # noqa: BLE001 - invalid path or unavailable storage
                    reason = str(error) if isinstance(error, PlanError) else "Could not bind the approved scope."
                    if enforce:
                        yield Text("Plan held. " + reason)
                        return
                    yield Status("Intent advisory: " + reason)
            if path.source == "model" and (len(path.steps) >= 2 or ((explicit or enforce) and path.steps)):
                # The plan card remains the first approval floor. Each tool still passes through
                # the existing Governor/HITL middleware when the approved plan runs.
                self._selection.visible = self._selection.visible | {"make_plan"}
                call_id = "creative-path-" + uuid.uuid4().hex
                direct = AIMessage(content="", tool_calls=[{
                    "name": "make_plan",
                    "args": {"goal": path.goal, "steps": path.steps, "criteria": path.criteria, "gaps": path.gaps,
                             **({"includes": scope.includes, "excludes": scope.excludes} if self.settings.success_agreement else {}),
                             **({"intent_ticket": ticket} if ticket and enforce else {})},
                    "id": call_id,
                }])
                self._update_state(self._config, {"messages": [*messages, direct]}, as_node="model")
                yield from self._run(None, cancel=cancel)
                return

        if ask and path is not None and path.source == "match" and not (cancel is not None and cancel.is_set()):
            question = AIMessage(content=AGREEMENT_QUESTION, additional_kwargs={"aims": {"request": text, "aims": []}, **stamp()})
            self._update_state(self._config, {"messages": [*messages, question]}, as_node="model")
            self._finish_without_model()
            yield Text(AGREEMENT_QUESTION)
            return

        # A one-step automatic path is inline; explicit plan intent was handled above. Tool approval
        # remains in force either way.
        if enforce:
            yield Text("No verified path was available. No actions started.")
            return
        yield from self._run({"messages": messages}, cancel=cancel)

    @_as_conversation
    def resume(self, approvals: Sequence[bool | dict[str, Any]], approval_id: str | None = None,
               turn_id: str | None = None, cancel: threading.Event | None = None) -> Iterator[Event]:
        """Answer the pending ApprovalNeeded, one decision per action, and continue the run. A
        decision is True/False, or {"approve": true, "args": {...}} to approve with edited
        arguments (only the fields EDITABLE allows, e.g. a build's specification)."""
        pending = self._pending
        if pending is None:
            raise RuntimeError("Nothing is waiting for approval.")
        if approval_id is not None and approval_id != self.approval_id:
            raise StaleApproval("That approval card is out of date: it isn't the request Aura is waiting on.")
        if self._held():  # T4d: before the approval is claimed, a grant issued or anything audited as approved
            return self._answer_held()
        actions = pending.value["action_requests"]
        if len(approvals) != len(actions):
            raise ValueError(f"Expected {len(actions)} decisions, got {len(approvals)}.")
        edits = [a.get("args") if isinstance(a, dict) else None for a in approvals]
        for action, edit in zip(actions, edits):
            if edit is not None and (not isinstance(edit, dict) or not set(edit) <= set(EDITABLE.get(action["name"], ()))):
                raise ValueError(f"{action['name']} can't be edited that way.")
        record = self.toolbox.state.approval(self.approval_id) if self.approval_id else None
        if record and record["signature"] != self._permissions():
            self._settle("The user's permissions changed before they answered, so this was not carried out. "
                         "Ask again if it's still wanted.")  # fmt: skip
            raise StaleApproval("Your permissions changed since Aura asked, so that request was cancelled. Ask again.")
        calls = self._interrupted_calls(actions)  # before the claim: a failure here leaves the card answerable
        # The calls on this card stay carded while it resumes (R2's `when` runs again: it must not
        # turn False and skip a Deny, even if a durable record was lost).
        self._resuming_calls = frozenset(self._card_calls(actions))
        answering = self.approval_id
        origin, reply_to = self.pending_origin()  # the continuation belongs to the card's turn
        if answering and not self.toolbox.state.claim_approval(answering):  # exactly one answer runs
            record = self.toolbox.state.approval(answering)
            if record is not None and record["state"] == "stale":
                # T5-5: voided while its turn was still ending (a stop, a hold). The card can't be
                # answered any more; left waiting it would block every later message.
                self._settle("That request was cancelled, so nothing was carried out.")
                raise StaleApproval("That request was cancelled, so nothing was carried out. Ask again if you still want it.")
            raise StaleApproval("That approval was already answered.")
        self.turn_id = turn_id
        self.origin, self.reply_to = origin, reply_to
        self._pending, self.approval_id = None, None  # only once the answer is known to be valid
        try:
            decisions = self._decided(actions, approvals, edits, calls, answering)
        except Exception:
            # The answer is claimed, so it can't be given again, and its run never began: left like this
            # the card would be gone with nothing run and nothing saying so (code review, 2026-12-25). It
            # is settled as not carried out: each call gets that as its result, a search's grant is taken
            # back, and the approval is recorded as "not_carried_out", a state of its own: "stale" is a
            # card overtaken or cancelled, and this one was answered (Aura's review, 2026-12-25). Where
            # that can't be written either, the answer's own error still goes on, and the next settling
            # writes what is owed.
            self.approval_id = answering
            try:
                self._settle(NOT_CARRIED_OUT, "not_carried_out")
            except Exception:
                log.exception("an answer that failed couldn't be settled yet")
                self._unsettled = answering
            finally:
                self._pending, self.approval_id = None, None
            raise
        return self._run(Command(resume={pending.id: {"decisions": decisions}}), answering=answering, cancel=cancel)

    def _decided(self, actions: list[dict[str, Any]], approvals: Sequence[bool | dict[str, Any]], edits: list[Any],
                 calls: list[Any], answering: str | None) -> list[dict[str, Any]]:
        """What a claimed answer does before its run: grants, the plan's steps, the audit entries, and
        the decisions the run is resumed with."""
        # An approved continuation can legitimately need a follow-up capability that was not
        # relevant to the initial plain-language request. Restore every schema before resuming;
        # this affects only the post-approval turn, never the fast first response.
        self.reload_tools()
        # After a restart too: the turn may make a plan only if its message asked for one, or its card shows one.
        self._plan_allowed = (not self._plans_on_request or any(a["name"] == "make_plan" for a in actions)
                              or self.toolbox.state.record(self.PLAN_ASKED, self.thread_id) is not None)
        decisions, sites = [], []
        for action, answer, edit, tool_call_id in zip(actions, approvals, edits, calls):
            ok = bool(answer.get("approve")) if isinstance(answer, dict) else bool(answer)
            if ok and action["name"] == "make_plan":  # asked for and started: the next plan needs its own request
                self.toolbox.state.delete_record(self.PLAN_ASKED, self.thread_id)
            if ok:  # an approved egress (web search) gets its single-use grant (tools/egress.py)
                self.toolbox.search.gate.grant_for(action["name"], action["args"], answering, tool_call_id)
                if action["name"] in SITE_READS and self._site_card(action["args"]):  # a new host, approved
                    sites.append(self.toolbox.reading.host(action["args"].get("url")))
            if not ok and action["name"] == "run_python":  # T3: a denied card leaves no approval behind
                getattr(self.toolbox.sandbox, "shown", {}).pop(
                    call_key(str(action["args"].get("code", "")), named_files(action["args"].get("files"))), None)
            # Deny fails a plan's step (T6). A Stop the plan couldn't keep is recorded as the call's result, and
            # the turn ends on Aura's own sentence for it in place of the denial line (packet 29: DenialMiddleware).
            unsaved = self._plan_steps.answered(action["name"], ok, action["args"])
            self.toolbox.audit.record(
                "approval",
                tool=action["name"],
                args=_brief(self.toolbox.audit.masker.mask_value({**action["args"], **(edit or {})}, keys=True), action["name"], _declared(self._tools, action["name"])),
                decision=("approved with edits" if edit else "approved") if ok else "denied",
            )
            if ok and edit:
                decisions.append({"type": "edit", "edited_action": {"name": action["name"], "args": {**action["args"], **edit}}})
            else:
                decisions.append({"type": "approve"} if ok else
                                 {"type": "reject", "message": STOP_NOT_SAVED_NOTE if unsaved else REJECTION_NOTE})
        self._approve_sites(sites)
        return decisions

    def _approve_sites(self, hosts: list[str]) -> None:
        """The new sites of an answered card, approved last: a site's approval is kept for good, so
        it is written only once everything else the answer writes has been. Before, a failure after
        it left the site approved for a read that never happened (Aura's review, 2026-12-25). Where
        one can't be approved, those this answer added are taken back."""
        kept, tried = self.toolbox.reading.sites, []
        try:
            for host in dict.fromkeys(hosts):
                if not kept.approved(host):
                    tried.append(host)  # before it is approved: an approval can be saved and still fail (its audit entry)
                    kept.approve(host, by="user")
        except Exception:
            for host in tried:
                try:
                    if kept.approved(host):
                        kept.remove(host)
                except Exception:
                    log.exception("a site this answer added couldn't be taken back")
            raise

    def answer_displayed(self, card: ApprovalNeeded, ask: Callable[[Action], bool]) -> Iterator[Event] | None:
        """Collect local answers for one displayed card. None means it went away."""
        displayed_id = card.approval_id
        answers = []
        for action in card.actions:
            if not displayed_id or not self.awaiting_approval or self.approval_id != displayed_id:
                return None
            answers.append(ask(action))
        try:
            return self.resume(answers, approval_id=displayed_id)
        except StaleApproval:
            return None
        except RuntimeError as error:
            # Only the existing no-card error at resume. Prompt and stream failures propagate.
            if self.awaiting_approval or error.args != ("Nothing is waiting for approval.",):
                raise
            return None

    def chat(self, text: str, approve: Callable[[Action], bool] = lambda _: False) -> str:
        """Non-interactive convenience: run a full turn, deciding approvals with `approve`
        (default: deny everything), and return everything Aura said."""
        said: list[str] = []
        events = self.stream(text)
        while True:
            pending = None
            for ev in events:
                if isinstance(ev, Text):
                    said.append(ev.text)
                elif isinstance(ev, ApprovalNeeded):
                    pending = ev
            if pending is None:
                break
            continuation = self.answer_displayed(pending, approve)
            if continuation is None:
                return STALE_ANSWER
            events = continuation
        return "".join(said)

    def _run(self, payload: Any, answering: str | None = None, cancel: threading.Event | None = None) -> Iterator[Event]:
        """One run of the agent. Advice used for a task also ends when a turn stops or fails early
        with no plan left running (the normal end says so to the app, in _run_once)."""
        carded = answered = False
        try:
            for event in self._run_once(payload, answering, cancel):
                carded = carded or isinstance(event, ApprovalNeeded)
                answered = answered or (isinstance(event, Text) and bool(event.text.strip()))
                yield event
            if self._flow and answered and not carded and answering is None and not (cancel and cancel.is_set()):
                self._flow.commit(self.settings.data_dir)
        finally:
            self._flow = None
            self._flow_turn = False
            if not carded:  # a card keeps the turn open: resume() goes on with its section and check
                self._synthesis, self._synthesis_turn = None, False
            if not carded and self.task_override is not None and not self._plan_running():
                self.end_task_if_possible("the turn ended early")

    def drop_stopped_card(self, turn_id: str | None) -> bool:
        """A turn that ends stopped leaves no card waiting, whether or not the card was sent (Aura's
        ruling, 2026-12-26). For whoever drives a turn, once it has closed the run and found the
        turn stopped, or its client gone, and before the turn is released.

        Why it is needed: a run registers its card, then works out a plan's advice, then yields the
        card, and its driver looks for a stop after every event. So a Stop could leave a card
        registered that nobody was shown, and every later message was refused until it was answered.

        Only this turn's own card is dropped, and only while nobody has answered it: its record goes
        from pending to stale, its calls are told they were not carried out, and a running plan's
        step goes back to running. A card an answer has claimed is left as it is.

        A Developer's finished change keeps waiting (Aura's amended rule, 2026-12-26): a card whose
        actions are all `apply_change` is left alone, whether or not it was sent. Settling it would
        end the task and delete its working copy for good, so the work an engine had finished was
        lost to a Stop that came a moment later. It is shown again when the app asks what waits.

        A card a security hold has voided is cleared, a Developer's change too (Aura's ruling on
        the fix, 2026-12-26). A hold that stops a running turn voids the card's record and tells
        the turn; its own closing of the card is for a conversation with no turn running. So where
        the record isn't voided here it is read again: if it is stale the card can never be
        answered, and it is cleared from memory with the hold's note for its calls, as the hold's
        own closing does it. The record keeps the hold's reason. A running plan's step that waited
        at the card ends failed with the hold's note, so the plan stops and asks: it is not set
        running again, which would have it retried with nobody asking after a security event
        (Aura's ruling on packet 11, 2026-12-26).

        A Developer's change that was finished and has no card yet gets its card here (Aura's
        ruling on packet 11, 2026-12-26; `_raise_finished_change`): the Stop came after the engine
        had finished and before its changes' card was registered, and a stopped run registers none.

        It is called here and not from the run's own end, which can come late (a generator closed
        after its turn) and reads the stop only once (the reviews of 2026-12-26). Nothing here may
        keep the turn from ending: a failure is logged. Returns whether a card was cleared."""
        pending, card = self._pending, self.approval_id
        if pending is None and not card and turn_id:
            with lineage.acting_for(self._holder()):  # this conversation's own work, whoever drives the turn
                self._raise_finished_change(turn_id)
            return False  # nothing was cleared
        if pending is None or not card or not turn_id:
            return False
        try:
            record = self.toolbox.state.approval(card)
            if not record or record.get("turn_id") != turn_id:
                return False  # the card of another turn: never this one's to drop
            requests = pending.value["action_requests"]
            # A Developer's finished change (developer.ask_developer raises it, every action `apply_change`).
            kept = bool(requests) and all(request.get("name") == "apply_change" for request in requests)
            dropped = not kept and self.toolbox.state.void_pending(card, STOPPED_TURN)
            if not dropped:
                record = self.toolbox.state.approval(card)  # read again: who got there first?
                if not record or record.get("state") != "stale":
                    # An answer claimed it (submitted), or it is a Developer's change, which keeps
                    # waiting: either way it is left exactly as it is.
                    return False
        except Exception:  # noqa: BLE001: the turn still ends, and the card waits as it did
            log.exception("couldn't drop the card of a stopped turn, so it still waits")
            return False
        with lineage.acting_for(self._holder()):  # this conversation's own work, whoever drives the turn
            held = [] if dropped else self._held_requests(pending)  # before its calls are settled
            try:
                if dropped:
                    self._settle(on_card=STOPPED_UNANSWERED)
                else:  # a hold voided it: every call of the stopped step reads the hold's note
                    self._settle(STOPPED_BY_HOLD)
            except Exception:  # noqa: BLE001: the turn still ends
                # The record is void, so nothing waits whatever failed here. Its calls have no
                # result yet: the next message's own settling gives them one.
                log.exception("the card of a stopped turn is void; its calls are told at the next message")
            finally:
                self._pending, self.approval_id = None, None
            if not dropped:
                self._fail_held_steps(held, STOPPED_BY_HOLD)
                return True
            try:
                for request in pending.value["action_requests"]:
                    self._plan_steps.dropped(request["name"], request["args"])  # no card waits for the step now
            except Exception:  # noqa: BLE001: bookkeeping, and the turn still ends
                log.exception("the card of a stopped turn is dropped; its plan's step couldn't be told")
        return True

    def _raise_finished_change(self, turn_id: str) -> bool:
        """Once a Developer's engine has finished and its result exists, a Stop keeps the work
        (Aura's ruling on packet 11, 2026-12-26). The tool raises the card of its changes when the
        engine is done, and a stopped run registers no card: so a Stop that landed between the two
        left the changes with no card, and the next message's settling ended the task and deleted
        its working copy. Here, at the stopped turn's end, that card is raised instead: it is
        registered for this turn and waits like one a Stop found already registered
        (drop_stopped_card), to be shown when the app asks what waits.

        Only for what the conversation holds now: a change card the tool has raised (every action
        `apply_change`) that was never registered, whose task still has its working copy. Not for
        a turn a security hold stopped: its card would be void from the start, so its task ends
        here and its working copy is deleted (`_end_held_task`; Aura's ruling on packet 11,
        2026-12-26), and so for a card a hold voided as it was written. Changes too large to show
        (`CARD_CAP_BYTES`) get no card either: that task ends here, its call reads why
        (`_settle_too_large`), and the person is told (`_say_after_stop`). Never raises. Returns
        whether a card waits."""
        try:
            if self.turn_id != turn_id:
                return False
            if self.toolbox.state.contained(turn_id):
                self._end_held_task(STOPPED_BY_HOLD)
                return False
            state = self._state()
            if not state.interrupts:
                return False
            interrupt = state.interrupts[0]
            requests = interrupt.value.get("action_requests", []) if isinstance(interrupt.value, dict) else []
            if not requests or any(request.get("name") != "apply_change" for request in requests):
                return False  # another kind of card: a stopped run raises none
            if self._needs_lost_task(state) or self.toolbox.state.approval_for(interrupt.id) is not None:
                return False  # its working copy is gone, or it had its card already
            actions = self._actions(interrupt)
            self._pending = interrupt
            if (size := card_line_bytes(actions)) > CARD_CAP_BYTES:
                _, reply = self._settle_too_large(actions, size)
                self._say_after_stop(turn_id, reply)
                return False
            self.approval_id = self._register(interrupt, actions)
            record = self.toolbox.state.approval(self.approval_id)
            if not record or record.get("state") != "pending":  # voided as it was written: it can't be answered
                try:
                    self.close_held_card(STOPPED_BY_HOLD)  # so its task ends here, and its working copy goes
                finally:
                    self._pending, self.approval_id = None, None
                return False
            return True
        except Exception:  # noqa: BLE001: the turn still ends
            log.exception("couldn't raise the card of a Developer's finished changes after a stop")
            if self._pending is not None and not self.approval_id:
                self._pending = None  # a card with no id can't be answered: it doesn't wait
            return False

    def _say_after_stop(self, turn_id: str, reply: str) -> None:
        """What the end of a stopped turn has to tell the person (Aura's ruling on packet 11,
        2026-12-26): a Stop that found a Developer's finished changes too large to show dropped
        the work, and the turn said only "stopped". `reply` is kept in the conversation as Aura's
        reply to that turn, as where the run itself ends at such a card (`_too_large_to_show`), and
        held for the turn's driver, which sends it before the turn ends (`stopped_reply`). Never
        raises: the work is dropped either way, and its call reads why."""
        self._stopped_reply = (turn_id, reply)
        try:
            self._update_state(self._config, {"messages": [AIMessage(content=reply, additional_kwargs=stamp())]}, as_node="model")
            self._finish_without_model()
        except Exception:  # noqa: BLE001: the turn still ends, and its driver still says it
            log.exception("couldn't keep in the conversation what a stopped turn's end told the person")

    def stopped_reply(self, turn_id: str | None) -> str | None:
        """What the end of the stopped turn `turn_id` has to tell the person, once: None when it
        dropped nothing they haven't been told of. Asked by the turn's driver after
        `drop_stopped_card`, and sent as the last text of the turn."""
        kept, self._stopped_reply = self._stopped_reply, None
        return kept[1] if kept is not None and kept[0] == turn_id else None

    def _end_held_task(self, note: str) -> bool:
        """A security hold stopped this conversation's work, and no card waits: an `ask_developer`
        call that has no result yet has its task ended and its working copy deleted, card or no
        card (Aura's ruling on packet 11, 2026-12-26). The engine had finished and the hold came
        before its changes' card was registered, so nothing that closes a card found the task,
        and work a hold had stopped stayed on disk until someone pressed New Chat. The step's
        calls read `note`, nothing is written, and a running plan's step for that call ends failed
        with the same note, as where a hold voids the card of the changes. Never raises. Returns
        whether there was such a call."""
        try:
            waiting = [tc for tc in self._dangling(self._state()) if tc["name"] == "ask_developer"]
            if not waiting:
                return False
            try:
                self._settle(note)  # ends each task (`finish_task`) before anything is written for its call
            finally:
                self._fail_held_steps([(tc["name"], tc["args"], True) for tc in waiting], note)
            return True
        except Exception:  # noqa: BLE001: whoever asked goes on; New Chat and a restart end what is left
            log.exception("couldn't end the Developer's task of work a hold stopped")
            return False

    def close_held_card(self, note: str = STOPPED_BY_HOLD) -> bool:
        """Close the waiting card of a conversation a security hold has stopped or reaches: its calls
        read `note`, nothing is carried out, and a running plan's step that waited at the card ends
        failed with the same note, so the plan stops and asks (Aura's ruling, 2026-12-26). For
        whoever closes such a card between turns (the server's `close_card`; a message to a
        conversation a hold reaches). The card's record is the hold's to void, or the caller's.
        With no card waiting, a Developer's task the stopped work left is ended all the same
        (`_end_held_task`). Returns whether a card was waiting."""
        pending = self._pending
        if pending is None:
            self._end_held_task(note)
            return False
        held = self._held_requests(pending)  # before its calls are settled: a card of changes is found by its call
        try:
            self._settle(note)
        finally:
            self._fail_held_steps(held, note)
        return True

    def _held_requests(self, pending: Any) -> list[tuple[str, dict[str, Any], bool]]:
        """What a plan's steps are looked up by for `pending`, a card a hold voided: each a tool, its
        arguments, and whether that tool raised the card itself as it ran. A card's action names
        the step's tool, except on the card of a Developer's changes: every action there is
        `apply_change`, and the step's tool is `ask_developer`, the call that raised the card and
        still waits for its answer. So that card stands for those calls. Read before the card's
        calls are settled: after it, none of them waits. Never raises: a failure is logged, and
        no step is told."""
        try:
            requests = pending.value["action_requests"]
            if requests and all(request.get("name") == "apply_change" for request in requests):
                return [(tc["name"], tc["args"], True) for tc in self._dangling(self._state()) if tc["name"] == "ask_developer"]
            return [(request["name"], request["args"], False) for request in requests]
        except Exception:  # noqa: BLE001: the card is closed either way
            log.exception("a hold voided a card; its plan's step couldn't be found")
            return []

    def _fail_held_steps(self, held: list[tuple[str, dict[str, Any], bool]], note: str) -> None:
        """The steps of the running plan that were at a card a hold voided (`_held_requests`) end
        failed with `note`. Bookkeeping: a failure is logged, and the card is closed all the same."""
        try:
            for name, args, running in held:
                self._plan_steps.voided(name, note, args, running=running)
        except Exception:  # noqa: BLE001: the card is closed either way
            log.exception("a hold voided a card; its plan's step couldn't be told")

    def _failed_route(self) -> bool:
        active = self.toolbox.plans.active()
        return bool(active and (active[-1].intent or {}).get("routing") and active[-1].failed_step())

    def _plan_running(self) -> bool:
        return bool(self.toolbox.plans is not None and self.toolbox.plans.active())

    def _run_once(self, payload: Any, answering: str | None = None, cancel: threading.Event | None = None) -> Iterator[Event]:
        """`cancel`: the turn's token. Checked at every chunk (a model writing a long tool call
        streams no text), so a stop ends the run at the next chunk; the step's open tool calls are
        settled before the next message (_settle), and no approval is raised by a stopped run: one
        registered just before the stop is dropped by the turn's driver (drop_stopped_card)."""
        if self._held():  # T4d: its context can't be used again; nothing is loaded, asked or run
            yield Text(HELD_CONTEXT)
            return
        # Admission is recalculated for every request; never carry a warning
        # cap into a later turn or across a model switch.
        if answering is None:
            self._omlx_reply_cap = None
        local_server = self.toolbox.local_server
        if local_server is not None:  # the server sets it, only for a real (not injected) model
            # Load a llama.cpp model (llama-server is started for it), or unload llama-server's
            # model when this turn uses another one. Runs on the turn's first step, in its worker.
            try:
                local_server.prepare(self.active_model, cancel)
            except LocalModelError:
                if cancel is not None and cancel.is_set():
                    return  # Stop pressed while the model loaded: the turn just ends
                raise
        elif self.active_model.provider in ("llamacpp", "mlx", "omlx") and not self._injected_model:
            raise LocalModelError("This local model runs in the Aura app. Choose an installed local or cloud model here.")
        if self.active_model.provider == "omlx" and not self._injected_model:
            prompt = ""
            if isinstance(payload, dict):
                messages = payload.get("messages", [])
                prompt = next((str(message.content) for message in reversed(messages)
                               if isinstance(message, HumanMessage)), "")
            if prompt:
                admission = self.omlx_admission(prompt)
                if admission is not None:
                    if admission.blocked:
                        raise LocalModelError(omlx_user_message(admission, self.active_model.model))
                    if admission.state == AdmissionState.WARNING:
                        self._omlx_reply_cap = 1_024
                        yield Status(
                            f"oMLX is near its live memory ceiling ({admission.predicted_peak_bytes:,} bytes "
                            f"estimated against {admission.dynamic_limit_bytes:,}); Aura will not retry or "
                            "switch models automatically."
                        )
        if self._budget_moved():
            # The runtime knows more than when the model's client was built (Ollama loaded the
            # model, oMLX's daemon came up): the budget follows the window it really has.
            before = (self._budget, self._budget_source)
            self.refresh_model()
            self._note_budget(*before, self._budget, self._budget_source)
        if answering is None:
            self.meter.turn()  # a turn that was stopped leaves nothing for this one's entry
        performance = _LocalPerformanceRecorder() if self.active_model.provider in LOCAL_PROVIDERS else None
        callbacks: list[BaseCallbackHandler] = []
        if cancel is not None:
            callbacks.append(_StopOnCancel(cancel))
        if performance is not None:
            callbacks.append(performance)
        config = {**self._config, "callbacks": callbacks} if callbacks else self._config
        run = self._agent.stream(payload, config, stream_mode=["messages", "custom"])
        try:
            for mode, data in run:
                if cancel is not None and cancel.is_set():
                    return
                yield from self._event(mode, data)
                if performance is not None:
                    yield from self._measured(performance)
        except TurnCancelled:
            return
        finally:
            try:
                run.close()
            except TurnCancelled:
                pass
        if performance is not None:
            yield from self._measured(performance)
        if cancel is not None and cancel.is_set():
            self.meter.turn()  # a stopped turn leaves nothing for a later entry
            return
        if answering:  # the approved continuation ran to the end
            self.toolbox.state.settle_approval(answering, "done")
        with lineage.own_view():
            prune_checkpoints(self._checkpointer, self.thread_id)
        interrupts = self._state().interrupts
        if not interrupts:  # a card pauses the turn: its entry is written when the turn ends
            self._record_turn()
        if interrupts:
            self._pending = interrupts[0]
            actions = self._actions(self._pending)
            try:
                # Measured before anything is raised for it: a card the clients couldn't read is not
                # registered, and no step of a plan is set waiting for it (CARD_CAP_BYTES).
                size = card_line_bytes(actions)
                if size <= CARD_CAP_BYTES:
                    for request in self._pending.value["action_requests"]:
                        self._plan_steps.carded(request["name"], request["args"])  # the step waits for this card
                    self.approval_id = self._register(self._pending, actions)
            except Exception:
                # A card that couldn't be given its id can't be answered: no answer is taken that names no
                # card. One that waited anyway would refuse every later message until a restart (code
                # review, 2026-12-25). So it doesn't wait. What it asked for is recorded as not carried
                # out, now or by the next message's own settling where that can't be written either, and
                # the turn ends in the error.
                self.approval_id = None
                try:
                    self._settle(NOT_RECORDED)
                finally:
                    self._pending = None
                raise
            if size > CARD_CAP_BYTES:
                yield from self._too_large_to_show(actions, size)
                return
            yield from self._advise(self._pending)  # model advice comes with a plan card (docs/model-advice.md)
            yield ApprovalNeeded(actions, self.approval_id)
        else:
            yield from self.end_task_if_done()

    def _too_large_to_show(self, actions: Sequence[Action], size: int) -> Iterator[Event]:
        """The run ended at a card over the server's cap for a card (CARD_CAP_BYTES; Aura's
        ruling on packet 11, 2026-12-26). The card is not raised and no approval record is written.
        Every call on it reads that it was too large to show and that nothing was carried out;
        another call of the same step, which was on no card, is not carried out either. The turn
        ends there with a fixed reply saying so, as a turn ends when every action is denied: the
        model is not asked again, so it can't send the same request round and round.

        A Developer's finished changes too large to show are not written, and the task ends with
        its working copy dropped (`_settle`), as when it brings back more changes than can be
        reviewed at once (tools/developer.py). The call's result and the reply both say so."""
        _, reply = self._settle_too_large(actions, size)
        self._update_state(self._config, {"messages": [AIMessage(content=reply, additional_kwargs=stamp())]}, as_node="model")
        self._finish_without_model()
        yield Text(reply)
        self._record_turn()
        yield from self.end_task_if_done()

    def _settle_too_large(self, actions: Sequence[Action], size: int) -> tuple[str, str]:
        """Close the card in `self._pending`, which is too large to show, without raising it: its
        calls get their notes and nothing waits. Returns the note its calls read and what to tell
        the person."""
        changes = bool(actions) and all(action.tool == "apply_change" for action in actions)  # a Developer's finished changes
        note, reply = (CHANGES_TOO_LARGE, CHANGES_TOO_LARGE_REPLY) if changes else (CARD_TOO_LARGE_NOTE, CARD_TOO_LARGE_REPLY)
        try:
            if changes:  # the call that waits is ask_developer itself; its task ends here, nothing written
                self._settle(note)
            else:
                self._settle(BESIDE_TOO_LARGE, on_card=note)
        finally:
            self._pending, self.approval_id = None, None
        try:
            self.toolbox.audit.record("approval_too_large", tools=[action.tool for action in actions], bytes=size,
                                      limit=CARD_CAP_BYTES)
        except Exception:
            log.warning("couldn't record that a card was too large to show", exc_info=True)
        return note, reply

    def _event(self, mode: str, data: Any) -> Iterator[Event]:
        """One item of the agent's stream, as what interfaces receive (often nothing)."""
        if mode == "custom":
            if "status" in data:
                yield Status(data["status"])
            elif "notice" in data and data["notice"] not in self._turn_notices:
                self._turn_notices.add(data["notice"])
                yield Text(data["notice"] + "\n\n")
            elif "reply" in data:
                yield Text(data["reply"])
            elif "voice" in data:
                yield Changed("voice", data["voice"])
            elif "persona" in data:
                yield Changed("persona", data["persona"])
            elif "task" in data:  # an audit or a build started: the chat shows a card for it
                yield Changed("task", data["task"])
            return
        chunk, meta = data
        # Only the agent's own model node; skips e.g. the summarizer's internal LLM call.
        # Streaming backends emit AIMessageChunks; non-streaming ones emit one AIMessage.
        if meta.get("langgraph_node") == "model" and isinstance(chunk, AIMessage) and chunk.text:
            # A message's leading whitespace is held back until real text follows: a tool call often
            # carries only a newline or two, and the app drew an empty bubble for each (2026-12-06).
            key = getattr(chunk, "id", None)
            if key != self._text_of:
                self._text_of, self._held_text = key, ""
            if not self._text_started.get(key):
                self._held_text += chunk.text
                if not self._held_text.strip():
                    return
                self._text_started = {key: True}
                yield Text(self._held_text.lstrip())
                return
            yield Text(chunk.text)


def prune_checkpoints(saver: Any, thread_id: str, keep: int = CHECKPOINTS_KEPT) -> None:
    """Bound the conversation store: drop all but the latest `keep` checkpoints of a thread (ids
    are time-ordered) and their pending writes. The latest, and any interrupt on it, are kept."""
    conn, lock = getattr(saver, "conn", None), getattr(saver, "lock", None)
    if conn is None or lock is None:
        return
    with lock:
        old = "SELECT checkpoint_id FROM checkpoints WHERE thread_id = ? ORDER BY checkpoint_id DESC LIMIT -1 OFFSET ?"
        conn.execute(f"DELETE FROM writes WHERE thread_id = ? AND checkpoint_id IN ({old})", (thread_id, thread_id, keep))
        conn.execute(f"DELETE FROM checkpoints WHERE thread_id = ? AND checkpoint_id IN ({old})", (thread_id, thread_id, keep))
        conn.commit()


ASKED_NOTE = "You set this to ask first (Settings, Permissions)."


class Tools(list):
    """A list of tools with the reading of the user's settings it was filtered by (Aura._fresh_tools)."""

    def __init__(self, tools: Iterable[Any] = (), seen: Any = None):
        super().__init__(tools)
        self.seen = seen


def _declared(tools: Iterable[Any], name: str) -> set[str] | None:
    """The inputs the tool called `name` declares, or None where it isn't among `tools`."""
    return next((set(t.args) for t in tools if t.name == name), None)


ROW_LIMIT = 4000  # characters of JSON an approval row's args may come to, whatever the call held
ROW_ITEMS, ROW_TEXT, ROW_DEPTH = 50, 200, 6  # a list's items or a dict's keys, a string, and nesting, each cut here


def _brief(args: dict[str, Any], tool: str = "", declared: Collection[str] | None = None) -> dict[str, Any]:
    """A call's arguments for the audit log's approval row. The card itself shows them in full.

    Which keys: only a name the tool declares. The model chooses the keys it sends, and a tool drops one it
    doesn't know without a word, so any other key is counted, not named (as the halt record does, packet 17;
    for every tool, Aura's ruling on packet 20). Where what is declared isn't known, a key is written only if
    it could be a name: an identifier, and short.

    Which values: a skill's are never written, only each one's length or type, as in every other record of a
    skill's call (skills.recorded_call, packet 16). A skill gets a card when it may reach the internet and the
    conversation has read something private (R2), the turn its inputs are likeliest to hold that. Any other
    tool's are shortened at every depth: a long string, a long list, a dict with many keys, deep nesting
    (packet 20). Then the row as a whole is held to ROW_LIMIT: the largest values give way to their size.

    The caller masks `args` first: a credential lying across a cut would leave a piece the mask doesn't know."""
    def short(v: Any, depth: int = 0) -> Any:
        if isinstance(v, (dict, list, tuple)) and depth >= ROW_DEPTH:
            return f"... ({type(v).__name__}, nested deeper, not recorded)"
        if isinstance(v, dict):
            cut: dict[Any, Any] = {}

            def put(key: Any, value: Any) -> None:  # a cut key that meets one already written is numbered, never lost
                n, named = 1, key
                while named in cut:
                    n += 1
                    named = f"{key} ({n})"
                cut[named] = value

            for k, inner in list(v.items())[:ROW_ITEMS]:
                put(k[:80] + f"... ({len(k)} chars)" if isinstance(k, str) and len(k) > 80 else k, short(inner, depth + 1))
            if len(v) > ROW_ITEMS:
                put("...", f"{len(v) - ROW_ITEMS} more keys")
            return cut
        if isinstance(v, (list, tuple)):
            more = [f"... ({len(v) - ROW_ITEMS} more items)"] if len(v) > ROW_ITEMS else []
            return [*(short(inner, depth + 1) for inner in v[:ROW_ITEMS]), *more]
        return v[:ROW_TEXT] + f"... ({len(v)} chars)" if isinstance(v, str) and len(v) > ROW_TEXT else v

    def size(v: Any) -> str:
        return f"{len(v):,} characters, not recorded" if isinstance(v, str) else f"{type(v).__name__}, not recorded"

    def is_name(key: object) -> bool:
        if not isinstance(key, str):
            return False
        return key in declared if declared is not None else key.isidentifier() and len(key) <= 40

    def as_json(v: Any) -> int:
        return len(json.dumps(v, default=str))

    skill = tool.startswith("skill_")
    named = [k for k in args if is_name(k)]
    if declared is None:  # nothing says how many inputs there can be: as many names as a dict keeps keys
        named = named[:ROW_ITEMS]
    kept = {k: size(args[k]) if skill else short(args[k]) for k in named}
    left = set(kept)  # the values not yet replaced by their size: kept here, not read from a value's own words
    while left and as_json(kept) > ROW_LIMIT:  # ends: each pass replaces one value with a short sentence
        largest = max(left, key=lambda k: as_json(kept[k]))
        kept[largest] = f"{as_json(kept[largest]):,} characters as JSON, not recorded"
        left.discard(largest)
    if as_json(kept) > ROW_LIMIT:  # so many inputs that even their names don't fit
        return {"inputs": len(kept), "undeclared inputs": len(args) - len(kept)}
    return {**kept, **({"undeclared inputs": len(args) - len(kept)} if len(args) > len(kept) else {})}
