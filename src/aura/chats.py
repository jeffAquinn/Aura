"""Saved chats: every Mac conversation, kept as a readable Markdown file in the vault's Chats folder.

A chat is saved after each turn, and before Aura starts a new one or opens an old one, so New
Chat no longer forgets the last conversation: it stays in Chats/ until the user deletes the file.
Opening a chat makes it the current conversation again (its messages are seeded back into Aura's
memory), and later turns keep updating the same file.

The file is a transcript a person can read: front matter, a title, then "You" and "Aura" in
turn. Each message starts with an HTML comment marker (invisible in Markdown viewers) so Aura can
load it back exactly. Text that looks like a secret is masked before it is written.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aura.holds import keep_birth_time

log = logging.getLogger(__name__)

FOLDER = "Chats"
MARK = "<!-- aura:{} -->"
# A message's time, when it has one (chat-read-aloud.md): "<!-- aura:you 2026-12-21T23:46:13Z -->".
_MARK = re.compile(r"^<!-- aura:(you|aura)(?: (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ))? -->$", re.M)
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_LABEL = {"user": ("you", "**You**"), "aura": ("aura", "**Aura**")}
_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)
TITLE_CHARS = 60


def title_of(messages: list[dict[str, str]]) -> str:
    """A chat's title: its first message's first line, shortened (as Claude names a new chat)."""
    first = next((m["text"] for m in messages if m["role"] == "user" and m["text"].strip()), "New chat")
    line = " ".join(first.strip().splitlines()[0].split())
    return line if len(line) <= TITLE_CHARS else line[: TITLE_CHARS - 1].rstrip() + "…"


def _slug(title: str) -> str:
    return re.sub(r"[^\w\- ]+", "", title).strip()[:40].rstrip() or "Chat"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _front(text: str) -> dict[str, str]:
    match = _FRONT.match(text)
    if not match:
        return {}
    pairs = (line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in pairs}


UNLINKED = "chat_unlinked"  # state.sqlite record kind: a save whose lineage link was lost (brain.CHAT_UNLINKED)
ON_HOLD = "Chat on hold"  # what the list shows in place of a held chat's title (Aura's ruling, 2026-12-22)


class ChatOnHold(Exception):
    """The chat's text isn't given out: its own file is held, or (for a model) it may not be reused."""


class HoldsUnreadable(OSError):
    """A chat can't be saved because the holds can't be read: a failed save, told to the user."""


@dataclass
class ChatGuard:
    """Security T4e: what the holds and the lineage records say about a saved chat.

    Two questions with different answers. The user looking at their own chat (`unknown_ok=True`): only a
    known connection to held content counts, and what it hides is the title, which may itself be held
    text. A model reusing it, by search or by opening it (`unknown_ok=False`): a chat with no record, or
    one saved without its link, has an unknown history and is left out while any hold is active. A chat
    whose own file is held is shown to nobody."""

    policy: Callable[[], Any]  # the active holds (holds.Policy)
    lineage: Any = None  # aura.lineage.Lineage, or None when it isn't wired
    unlinked: Callable[[str], bool] = lambda chat: False  # was a save's lineage link lost? (brain.CHAT_UNLINKED)

    def active(self, policy: Any = None) -> bool:
        return bool((policy or self.policy()).restricted)

    def file_held(self, path: Path, policy: Any = None) -> bool:
        """Is the chat's own file under the owner's hold (flagged by its path or its bytes)? Not: was it
        written from held content. The records add those digests to the policy too, and a chat's last
        saved file is one of them, yet the user may still look at that chat (code review, 2026-12-22)."""
        policy = policy or self.policy()
        if not policy.restricted:
            return False
        try:
            return bool(policy.owner_held(path, path.read_bytes()))
        except OSError:
            return True

    def affected(self, chat_id: str, unknown_ok: bool, policy: Any = None) -> bool:
        from aura.lineage import holder

        policy = policy or self.policy()
        if not policy.restricted:
            return False
        if self.lineage is None:  # no records is never "nothing is affected"
            return True
        try:
            name = holder("chat", chat_id)
        except ValueError:
            return True
        if not unknown_ok and self.unlinked(chat_id):
            return True
        return bool(self.lineage.blocks(name, policy, unknown_ok=unknown_ok))

    def wrote(self, who: str, path: Path, data: bytes, strict: bool = False) -> None:
        """`who` is about to publish these bytes as a chat's file: an output edge, so the file is a
        descendant of what its conversation read. A save never depends on it (the Vault also asks about
        a chat file by its chat, see Vault._chat_on_hold): a failure is logged. `strict` (a rewrite
        the user asked for, which can wait): the failure is raised."""
        if self.lineage is None or not data:
            return
        try:
            self.lineage.wrote(who, path, hashlib.sha256(data).hexdigest())
        except (OSError, ValueError):
            if strict:
                raise
            log.warning("couldn't record the saved chat's file in the lineage records", exc_info=True)


def guard_for(toolbox: Any) -> ChatGuard:
    return ChatGuard(toolbox.vault.policy, getattr(toolbox, "lineage", None),
                     lambda chat: toolbox.state.record(UNLINKED, chat) is not None)


class ChatArchive:
    def __init__(self, vault_root: Path, mask: Any = None, guard: ChatGuard | None = None):
        self.root = vault_root / FOLDER
        self.guard = guard
        self.mask = mask or (lambda text: text)

    def _files(self) -> list[Path]:
        return sorted(self.root.glob("*.md")) if self.root.is_dir() else []

    def _find(self, chat_id: str) -> Path | None:
        for path in self._files():
            if _front(path.read_text(encoding="utf-8", errors="replace")[:2000]).get("aura-chat") == chat_id:
                return path
        return None

    def id_of(self, name: str) -> str:
        """The id of the chat saved in the file `name`, or "" when the file doesn't say."""
        path = self.root / name
        return _front(path.read_text(encoding="utf-8", errors="replace")[:2000]).get("aura-chat", "") if path.is_file() else ""

    def save(self, chat_id: str, messages: list[dict[str, str]], holder: str | None = None) -> Path | None:
        """Write (or rewrite) the chat's file. A chat with nothing from the user isn't saved. `holder`: the
        conversation whose chat this is, for the lineage records (T4e)."""
        messages = [m for m in messages if m.get("role") in _LABEL and m.get("text", "").strip()]
        if not any(m["role"] == "user" for m in messages):
            return None
        path = self._find(chat_id)
        if path is not None and self.guard is not None:
            policy = self.guard.policy()
            if policy.unavailable:
                # Every file counts as held while the holds can't be read, but that is not "nothing to
                # save": the save fails, so the chat stays open and nothing unwritten is dropped
                # (Aura's review 6). The same for a chat file that can't be read (code review).
                raise HoldsUnreadable("the holds can't be read")
            if policy.restricted:
                path.read_bytes()  # an OSError here is a failed save, never a held chat
                if self.guard.file_held(path, policy):
                    raise ChatOnHold(chat_id)  # the owner's hold: its file is left exactly as it is, by a save too
        metadata = _front(path.read_text(encoding="utf-8")) if path else {}
        created = metadata.get("created") if path else None
        archived = metadata.get("archived", "").casefold() == "true"
        title = title_of(messages)
        if path is None:
            self.root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d %H%M")
            path = self.root / f"{stamp} {_slug(title)}.md"
            n = 2
            while path.exists():
                path = self.root / f"{stamp} {_slug(title)} {n}.md"
                n += 1
        archived_line = "archived: true\n" if archived else ""
        body = [f"---\naura-chat: {chat_id}\ntitle: {title}\ncreated: {created or _now()}\nupdated: {_now()}\n"
                f"{archived_line}---\n",
                f"# {title}\n"]
        for m in messages:
            marker, label = _LABEL[m["role"]]
            text = self.mask(m["text"]).replace("<!-- aura:", "<!-- aura :")  # a message can't fake a marker
            time = str(m.get("time", ""))
            stamp = f"{marker} {time}" if _TIME.fullmatch(time) else marker
            body.append(f"{MARK.format(stamp)}\n{label}\n\n{text.strip()}\n")
        text = "\n".join(body)
        if self.guard is not None and holder:
            self.guard.wrote(holder, path, text.encode("utf-8"))  # before the file is published
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        self._replace(tmp, path)
        return path

    @staticmethod
    def _replace(tmp: Path, path: Path) -> None:
        """Publish `tmp` as `path`. A chat's file is rewritten after every turn: it keeps its first
        creation time, where a hold on the chat draws its line (decision 6, Aura's review 5)."""
        try:
            if path.exists():
                keep_birth_time(path, tmp)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def exists(self, chat_id: str) -> bool:
        """Is there a saved chat with this id? No text is loaded."""
        return self._find(chat_id) is not None

    def owner_held(self, chat_id: str) -> bool:
        """Is this chat's own file under the owner's hold? Then it is neither shown, rewritten nor deleted."""
        path = self._find(chat_id)
        return path is not None and self.guard is not None and self.guard.file_held(path)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        """The saved chats, most recently updated first."""
        chats = []
        policy = self.guard.policy() if self.guard is not None else None  # asked once for the whole list
        for path in self._files():
            meta = _front(path.read_text(encoding="utf-8", errors="replace")[:2000])
            if meta.get("aura-chat"):
                entry = {"id": meta["aura-chat"], "title": meta.get("title") or path.stem,
                         "updated": meta.get("updated", ""), "file": f"{FOLDER}/{path.name}",
                         "archived": meta.get("archived", "").casefold() == "true"}
                if self._held(path, entry["id"], unknown_ok=True, policy=policy):
                    # The title is the chat's first message and the file's name repeats it: either can be
                    # held text. The entry stays, so the user knows the chat exists and gets it back on release.
                    entry.update(title=f"{ON_HOLD} · {entry['updated'][:10]}".rstrip(" ·"), file="", held=True)
                chats.append(entry)
        return sorted(chats, key=lambda c: c["updated"], reverse=True)[:limit]

    def _held(self, path: Path, chat_id: str, unknown_ok: bool, policy: Any = None) -> bool:
        guard = self.guard
        if guard is None:
            return False
        policy = policy or guard.policy()
        if not guard.active(policy):
            return False
        return guard.file_held(path, policy) or guard.affected(chat_id, unknown_ok, policy)

    def set_archived(self, chat_id: str, archived: bool = True) -> bool:
        """Mark a saved chat archived without changing its transcript or last-used time."""
        path = self._find(chat_id)
        if path is None:
            return False
        text = path.read_text(encoding="utf-8", errors="replace")
        metadata = _front(text)
        if archived:
            metadata["archived"] = "true"
        else:
            metadata.pop("archived", None)
        front = "---\n" + "\n".join(f"{key}: {value}" for key, value in metadata.items()) + "\n---\n"
        updated = _FRONT.sub(lambda _: front, text, count=1)  # not a template: a title may hold a backslash
        if self.guard is not None:
            if self.guard.file_held(path):
                raise ChatOnHold(chat_id)  # the owner's hold: the file is left exactly as it is
            from aura.lineage import holder

            # The rewritten file is still the chat's: on record before it is published, or its new bytes
            # would match no record and read_file could show a chat that drew on held content (T4e review).
            self.guard.wrote(holder("chat", chat_id), path, updated.encode("utf-8"), strict=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(updated, encoding="utf-8")
        self._replace(tmp, path)
        return True

    def delete(self, chat_id: str) -> bool:
        """Delete one saved transcript. The caller decides what to do if it is the open chat."""
        path = self._find(chat_id)
        if path is None:
            return False
        path.unlink()
        return True

    def search_archived(self, query: str, limit: int = 20, quoted: set[str] | None = None) -> str:
        """Search archived transcripts and return bounded, role-labelled evidence. `quoted` collects the ids of
        the chats it quotes, whose private marks come with their text (R2).

        Chat files are the source of truth. Searching parsed messages rather than Markdown
        formatting prevents a heading or front-matter marker from being mistaken for a reply.
        """
        terms = sorted({word.casefold() for word in re.findall(r"[\w'-]{2,}", query)})
        if not terms:
            return "Give a more specific archived-chat search query."
        matches: list[tuple[int, dict[str, Any], list[dict[str, str]]]] = []
        for chat in self.list(limit=10_000):
            if not chat["archived"] or chat.get("held"):
                continue
            # Left out before anything is ranked or quoted, and nothing says that it was (T4e): a count of
            # what is hidden would answer whether the words are in a held chat.
            try:
                messages = self.load(chat["id"], for_model=True) or []
            except ChatOnHold:
                continue
            haystack = " ".join([chat["title"], *(m["text"] for m in messages)]).casefold()
            score = sum(haystack.count(term) for term in terms)
            if score:
                matching = [m for m in messages if any(term in m["text"].casefold() for term in terms)]
                matches.append((score, chat, matching or messages[:1]))
        if not matches:
            return f"No archived chat matched '{query}'."
        matches.sort(key=lambda item: (-item[0], item[1]["updated"], item[1]["id"]), reverse=False)
        lines = [f"Archived chat matches for '{query}' (transcripts are source material):"]
        shown = 0
        for _, chat, messages in matches[:max(1, min(limit, 50))]:
            if quoted is not None:
                quoted.add(chat["id"])
            lines.append(f"\n- {chat['title']} · id={chat['id']} · archived · updated={chat['updated']}")
            for message in messages:
                text = message["text"].strip()
                if len(text) > 4_000:
                    text = text[:4_000] + " …[message truncated]"
                lines.append(f"  {message['role'].title()}: {text}")
                shown += len(text)
                if shown >= 20_000:
                    lines.append("\n[Search result capped at 20,000 characters; narrow the query for more detail.]")
                    return "\n".join(lines)
        return "\n".join(lines)

    def load(self, chat_id: str, for_model: bool = False) -> list[dict[str, str]] | None:
        """A saved chat's messages, in order; None if there is no such chat. Raises ChatOnHold when the
        chat's own file is held, and, `for_model`, when the chat may not be reused under the active holds
        (affected, or its history unknown). The user's own view of an affected chat is still given."""
        path = self._find(chat_id)
        if path is None:
            return None
        guard = self.guard
        if guard is not None:
            policy = guard.policy()
            if guard.active(policy) and (guard.file_held(path, policy) or (for_model and guard.affected(chat_id, False, policy))):
                raise ChatOnHold(chat_id)
        text = _FRONT.sub("", path.read_text(encoding="utf-8"), count=1)
        parts = _MARK.split(text)  # [header, kind, time, body, kind, time, body, ...]
        messages = []
        for kind, time, body in zip(parts[1::3], parts[2::3], parts[3::3]):
            body = body.strip()
            label = _LABEL["user" if kind == "you" else "aura"][1]
            if body.startswith(label):
                body = body[len(label):].strip()
            messages.append({"role": "user" if kind == "you" else "aura", "text": body, **({"time": time} if time else {})})
        return messages
