"""The conversation as the user saw it, kept apart from the model's context
(context-budgeting-design.md, B4).

Aura's memory compaction replaces the oldest messages in the model's context with a summary. The
transcript must not shrink with it: ChatView restores from the transcript, and the saved chat in
Chats/ is written from it. So each message compaction removes is stored here first, by conversation,
in state.sqlite. The transcript is then these stored messages followed by the ones still in context.

Only what the user saw is stored: their messages and Aura's replies. No tool calls, tool results or
summaries. Text that looks like a secret is masked, as in saved chats. A new conversation, or
deleting the chat, removes its stored messages.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aura.state import StateStore

log = logging.getLogger(__name__)

KIND = "transcript"  # state.sqlite's record kind; one record per conversation
STATE = "kept"


class TranscriptStore:
    def __init__(self, state: StateStore, mask: Callable[[str], str] = lambda text: text):
        self.state = state
        self.mask = mask

    def messages(self, conversation: str) -> list[dict[str, Any]]:
        """The stored messages, oldest first: {"id", "role", "text", "origin"?}."""
        found = self.state.record(KIND, conversation)
        stored = found[1].get("messages", []) if found else []
        return [m for m in stored if isinstance(m, dict)]

    def append(self, conversation: str, messages: list[dict[str, Any]]) -> int:
        """Store the messages not stored yet (by id), in order. Returns how many were added."""
        stored = self.messages(conversation)
        seen = {m.get("id") for m in stored}
        fresh = [{**m, "text": self.mask(str(m.get("text", "")))} for m in messages
                 if m.get("id") not in seen and str(m.get("text", "")).strip()]
        if fresh:
            self.state.put_record(KIND, conversation, STATE, {"messages": [*stored, *fresh]})
        return len(fresh)

    def clear(self, conversation: str) -> None:
        self.state.delete_record(KIND, conversation)
