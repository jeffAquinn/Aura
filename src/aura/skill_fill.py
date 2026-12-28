"""What Aura fills a skill's [host_inputs] with: the conversation's own last read page (packet 15).

Pure: it reads the list of messages it is given, one conversation's, and nothing else. No store, no
shared page cache, no parsing of the page's links. The rules are Aura's rulings on packet 15:

- Only a `read_page` tool message counts, matched by its id to a call the model made to `read_page`.
  A summary, the user's words or the model's own reply can look like a result and is never one.
- A result that read nothing doesn't count: an error, "Not read: …", "Nothing was read: …".
- The address is the one the page was finally read from (the line `read_page` writes under its label),
  checked as the Web Reader checks one. After a redirect a page's links resolve against it.
- What a running plan appends after a result is Aura's own note, not page text, and is taken off.
- One part of a page at most.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from aura.tools.plans import REMINDER
from aura.tools.web import CITE as CLOSING  # the line read_page ends a result with

READ = "read_page"
PAGE_CHARS = 6_000  # one part, as web_browsing's own limit: more is cut, never an error
LABEL = re.compile(r"\A\[Content from [^\n]*\]\n")  # connections.actions.untrusted's first line
NOTE = re.compile(rf"\n\n<{REMINDER}>\n.*?\n</{REMINDER}>\s*\Z", re.DOTALL)  # tools.plans.reminder, as advance appends it
NOTHING = ("Not read:", "Nothing was read")


@dataclass(frozen=True)
class Fill:
    text: str  # the page as read_page returned it, without its label and closing line
    address: str  # where it was finally read from
    next_start: str  # where its next part starts, or "" when read_page gave none
    addresses: tuple[str, ...]  # every page read that is still in the messages, oldest first


def _address(text: str, asked: object) -> str | None:
    """The page's final address: the line under an optional title, if it is on the site that was asked for,
    or else the address asked for. None if the address asked for isn't one the Web Reader would read. A
    read reaches one approved site, so a line naming another site is the page's own text, not an address:
    that also holds for a result saved before read_page wrote this line."""
    from aura.developer.web_reader import WebReaderError, host_of

    try:
        site = host_of(asked)
    except WebReaderError:
        return None
    lines = text.split("\n", 2)
    candidate = lines[1] if lines[0].startswith("# ") and len(lines) > 1 else lines[0]
    try:
        return candidate.strip() if host_of(candidate) == site else asked.strip()
    except WebReaderError:
        return asked.strip()


def _read(message: ToolMessage, asked: object) -> tuple[str, str, str] | None:
    """(text, address, next start) of a result that read a page, or None. The address and the next start are
    what read_page attached to its result, where the page's own text can't write; the address is still checked.
    A result from before read_page attached them has its address from the text, and no next start."""
    if message.status == "error":
        return None
    text = NOTE.sub("", message.text)
    if text.startswith(NOTHING):
        return None
    text = LABEL.sub("", text, count=1).removesuffix(CLOSING)
    if text.startswith(NOTHING):
        return None
    facts = message.artifact if isinstance(message.artifact, dict) else {}
    attached = facts.get("address")
    address = _address(f"{attached}\n" if isinstance(attached, str) and "\n" not in attached else text, asked)
    if not address:
        return None
    step = facts.get("next_start")
    return text[:PAGE_CHARS], address, str(step) if type(step) is int and step >= 0 else ""


def last_page(messages: Sequence[Any] | None, call_id: str | None = None) -> Fill | None:
    """The newest page this conversation read, with the addresses of all it read; None if there is none.
    `call_id` is the skill call being filled: if the model asked for a page in that same message, the page
    isn't in the conversation yet and the one before it would be handed over as if it were, so there is none."""
    calls: dict[str, object] = {}
    pages: list[tuple[str, str, str]] = []
    for message in messages or ():
        if isinstance(message, AIMessage):
            ids = {call.get("id") for call in message.tool_calls}
            reads = {call["id"]: (call.get("args") or {}).get("url") for call in message.tool_calls
                     if call.get("name") == READ and call.get("id")}
            if call_id is not None and call_id in ids and reads:
                return None
            calls.update(reads)
        elif isinstance(message, ToolMessage) and message.name == READ and message.tool_call_id in calls:
            found = _read(message, calls[message.tool_call_id])
            if found is not None:
                pages.append(found)
    if not pages:
        return None
    text, address, next_start = pages[-1]
    return Fill(text, address, next_start, tuple(address for _, address, _ in pages))


def by_source(messages: Sequence[Any] | None, call_id: str | None = None) -> dict[str, str]:
    """What each source in skills.HOST_SOURCES holds for this conversation, for the skill call `call_id`.
    With no page read every one is "", so a skill asks instead of guessing."""
    page = last_page(messages, call_id)
    if page is None:
        return dict.fromkeys(("last_page_text", "last_page_address", "last_page_next_start", "pages_read_addresses"), "")
    return {"last_page_text": page.text, "last_page_address": page.address, "last_page_next_start": page.next_start,
            "pages_read_addresses": "\n".join(page.addresses)}


def values(sources: Mapping[str, str], messages: Sequence[Any] | None) -> dict[str, str]:
    """Each host-filled input's value, by the source its manifest names."""
    found = by_source(messages)
    return {name: found.get(source, "") for name, source in sources.items()}
