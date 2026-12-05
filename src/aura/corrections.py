"""Corrections (Trust Ledger B3, T7; Aura's rulings 2 and 3, 2026-12-04).

A correction is the user's text, its scope, the change records it came from, and an optional path
fence. It is permanent until the user retires it:

- Its text goes into the prompts of the agents in its scope, under their moral code ("The user's
  corrections. These are law."). Only text the user wrote goes in; log content never reaches a model.
- Its fence is a path pattern (`Wisdom/**`) that no agent in its scope may create, change or delete.
  The Vault refuses the write outright; the user is never fenced.
- Agent Smith's review receives the corrections in scope and must BLOCK a ticket that breaks one.
- Each time one holds (a fence refuses a write, or a review BLOCK cites it), `correction_held` is
  recorded with its id: the evidence that a corrected error isn't repeated.

Corrections are part of the core: only the user changes them, through the server (agents have no
token, and Neo's header is refused), and they live in `data_dir/corrections.json`, mode 0600, read
and written without following links.
"""

from __future__ import annotations

import re
import threading
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from aura.developer.computer import read_json_nofollow, write_json_atomic

FILE = "corrections.json"
MAX_TEXT = 1_000
MAX_BYTES = 1_000_000
SCOPES = ("all", "aura", "neo")  # or one agent's name: "trinity", "Agent Smith", ...
NOT_NEOS = {"aura", "trinity", "user"}  # every other agent is Neo or one of his crew
HEADING = "The user's corrections. These are law."


@dataclass
class Correction:
    id: str
    text: str
    scope: str = "all"
    fence: str | None = None
    changes: list[str] = field(default_factory=list)
    created: str = ""
    updated: str = ""
    retired: bool = False


def applies(scope: str, agent: str) -> bool:
    """Whether an agent is in a correction's scope. The user never is."""
    agent, scope = agent.strip().lower(), scope.strip().lower()
    if not agent or agent == "user":
        return False
    if scope == "all":
        return True
    if scope == "neo":
        return agent not in NOT_NEOS
    return agent == scope


def _pattern(fence: str) -> re.Pattern[str]:
    """`**` any depth, `*` and `?` within one name; `Wisdom/` means the folder and all inside it."""
    fence = fence.strip().strip("/") + ("/**" if fence.strip().endswith("/") else "")
    out = []
    for part in re.split(r"(\*\*/?|\*|\?)", fence):
        out.append({"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part, re.escape(part)))
    return re.compile("".join(out))


def check_fence(fence: str) -> str:
    """A fence the Vault can hold: a relative pattern inside it. Raises ValueError otherwise."""
    fence = fence.strip()
    parts = PurePosixPath(fence.rstrip("/")).parts
    if not fence or fence.startswith(("/", "~")) or ".." in parts or "\\" in fence:
        raise ValueError("A fence is a path pattern inside the Vault, such as Wisdom/**.")
    return fence


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def fenced(fence: str, path: str) -> bool:
    """Whether `path` is under `fence`, compared as the Mac's file system does: without regard to
    letter case or Unicode form, so 'wisdom/a.md' is inside 'Wisdom/**'."""
    fence, path = _fold(fence), _fold(path.strip("/"))
    folder = fence.strip().rstrip("/").removesuffix("/**")
    return bool(_pattern(fence).fullmatch(path)) or (fence.rstrip().endswith(("/**", "/")) and path == folder)


class CorrectionStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> list[Correction]:
        raw = read_json_nofollow(self.path, MAX_BYTES) or {}
        rows = raw.get("corrections") if isinstance(raw.get("corrections"), list) else []
        known = set(Correction.__dataclass_fields__)
        return [Correction(**{k: v for k, v in row.items() if k in known}) for row in rows
                if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("text"), str)]

    def _save(self, items: list[Correction]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.path, {"schema": 1, "corrections": [asdict(c) for c in items]}, 0o600)

    def all(self) -> list[Correction]:
        return self._load()

    def active(self) -> list[Correction]:
        return [c for c in self._load() if not c.retired]

    @staticmethod
    def _checked(text: str, scope: str, fence: str | None) -> tuple[str, str, str | None]:
        text, scope = text.strip(), scope.strip()
        if not text or len(text) > MAX_TEXT:
            raise ValueError(f"A correction's text is 1 to {MAX_TEXT} characters.")
        if not scope or len(scope) > 60:
            raise ValueError("A correction's scope is all, aura, neo, or one agent's name.")
        return text, scope, check_fence(fence) if fence is not None else None

    def add(self, text: str, scope: str = "all", fence: str | None = None, changes: list[str] | None = None) -> Correction:
        text, scope, fence = self._checked(text, scope, fence)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        made = Correction("cor-" + uuid.uuid4().hex[:8], text, scope, fence, list(changes or [])[:50], now, now)
        with self._lock:
            self._save([*self._load(), made])
        return made

    def update(self, correction_id: str, *, text: str | None = None, scope: str | None = None,
               fence: str | None = None, clear_fence: bool = False, retired: bool | None = None) -> Correction:
        with self._lock:
            items = self._load()
            found = next((c for c in items if c.id == correction_id), None)
            if found is None:
                raise KeyError(correction_id)
            new_fence = None if clear_fence else (fence if fence is not None else found.fence)
            found.text, found.scope, found.fence = self._checked(text if text is not None else found.text,
                                                                 scope if scope is not None else found.scope, new_fence)
            if retired is not None:
                found.retired = retired
            found.updated = datetime.now(UTC).isoformat(timespec="seconds")
            self._save(items)
        return found

    def fence_for(self, agent: str, path: str) -> Correction | None:
        """The first active correction whose fence holds `agent` back from `path`, or None."""
        return next((c for c in self.active() if c.fence and applies(c.scope, agent) and fenced(c.fence, path)), None)

    def section(self, agent: str) -> str:
        mine = [c for c in self.active() if applies(c.scope, agent)]
        if not mine:
            return ""
        lines = [f"- {c.id}: {c.text}" + (f" (fenced: {c.fence} — you can't create, change or delete it)"
                                           if c.fence else "") for c in mine]
        return HEADING + "\n" + "\n".join(lines)


# The store in use, installed by the Toolbox, so every prompt builder reads the same corrections.
_store: CorrectionStore | None = None


def install(store: CorrectionStore | None) -> None:
    global _store
    _store = store


def section(agent: str) -> str:
    """The corrections section for `agent`'s prompt: "" when none applies."""
    return _store.section(agent) if _store is not None else ""


def held_in_review(audit: Any, report: str, ticket: str, session: str, reviewer: str = "Agent Smith") -> list[str]:
    """Record `correction_held` for each active correction a BLOCK report cites by id."""
    if _store is None:
        return []
    cited = [c.id for c in _store.active() if c.id in report and applies(c.scope, reviewer)]
    for correction_id in cited:
        audit.record("correction_held", correction=correction_id, how="review", ticket=ticket, session=session,
                     actor=reviewer)
    return cited
