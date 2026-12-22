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

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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


class ChatArchive:
    def __init__(self, vault_root: Path, mask: Any = None):
        self.root = vault_root / FOLDER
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

    def save(self, chat_id: str, messages: list[dict[str, str]]) -> Path | None:
        """Write (or rewrite) the chat's file. A chat with nothing from the user isn't saved."""
        messages = [m for m in messages if m.get("role") in _LABEL and m.get("text", "").strip()]
        if not any(m["role"] == "user" for m in messages):
            return None
        path = self._find(chat_id)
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
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(body), encoding="utf-8")
        os.replace(tmp, path)
        return path

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        """The saved chats, most recently updated first."""
        chats = []
        for path in self._files():
            meta = _front(path.read_text(encoding="utf-8", errors="replace")[:2000])
            if meta.get("aura-chat"):
                chats.append({"id": meta["aura-chat"], "title": meta.get("title") or path.stem,
                              "updated": meta.get("updated", ""), "file": f"{FOLDER}/{path.name}",
                              "archived": meta.get("archived", "").casefold() == "true"})
        return sorted(chats, key=lambda c: c["updated"], reverse=True)[:limit]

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
        updated = _FRONT.sub(front, text, count=1)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(updated, encoding="utf-8")
        os.replace(tmp, path)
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
            if not chat["archived"]:
                continue
            messages = self.load(chat["id"]) or []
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

    def load(self, chat_id: str) -> list[dict[str, str]] | None:
        """A saved chat's messages, in order; None if there is no such chat."""
        path = self._find(chat_id)
        if path is None:
            return None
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
