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
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aura.state import StateStore

log = logging.getLogger(__name__)

KIND = "transcript"  # state.sqlite's record kind; one record per conversation
STATE = "kept"
MAX_MESSAGE = 4_000  # characters of one message in a search result
MAX_RESULT = 20_000  # characters of a whole search result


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

    def search(self, conversation: str, query: str, limit: int = 20) -> str:
        """The stored messages of this conversation that contain a word of `query`, best match first,
        role-labelled and capped; "" when nothing matches. A plain word match: nothing is indexed,
        and nothing leaves the Mac."""
        terms = sorted({word.casefold() for word in re.findall(r"[\w'-]{2,}", query)})
        if not terms:
            return ""
        scored = []
        for position, message in enumerate(self.messages(conversation)):
            text = str(message.get("text", ""))
            score = sum(text.casefold().count(term) for term in terms)
            if score:
                scored.append((-sum(term in text.casefold() for term in terms), -score, position, message))
        lines, shown = [], 0
        for _, _, _, message in sorted(scored, key=lambda item: item[:3])[:max(1, min(limit, 50))]:
            text = str(message["text"]).strip()
            if len(text) > MAX_MESSAGE:
                text = text[:MAX_MESSAGE] + " …[message truncated]"
            lines.append(f"  {'User' if message.get('role') == 'user' else 'Aura'}: {text}")
            shown += len(text)
            if shown >= MAX_RESULT:
                lines.append("[Result capped at 20,000 characters; narrow the query for more detail.]")
                break
        return "\n".join(lines)
