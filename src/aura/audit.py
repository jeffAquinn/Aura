"""Append-only JSONL audit log of everything Aura does that matters.

Proof of Integrity (Trust Ledger B4/B5, approved by Aura 2026-12-04): each entry carries `prev`, the
SHA-256 of the line before it, so an edited, inserted or removed entry breaks the chain at the next
one, and `<log>.head` holds the newest entry's hash, so cutting entries off the end is found too.
Each entry also says who acted (`actor`): the user, Aura, Neo or a crew member. Entries written before
the chain began are counted, never failed. It shows tampering; it doesn't prevent it.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

from aura.masking import PATTERNS_ONLY, Masker

log = logging.getLogger(__name__)
T = TypeVar("T")


# The Observer's kinds (docs/observer.md), decided here, next to the code that names the events,
# so the app never keeps its own list. tests/test_observer.py runs every recorded name through it.
ALERTS = {"skill_flagged", "recursion_halted", "model_limit_halted", "skill_rejected", "approval_unrecoverable", "sandbox_cleanup_failed",
          "path_blocked", "agent_audit_failed", "capabilities_not_published", "hol_agent_vault_drift",
          "continuous_audit_failed", "connection_sign_in_failed"}  # fmt: skip
VAULT = {"deleted", "trashed", "scratch_swept", "file_written", "folder_created", "generated_file_kept", "project_sandbox_seeded",
         "project_sandbox_workflow_seeded"}
KINDS = (("containers", ("container_", "sandbox_", "docker_", "developer_image_", "hol_terminal_started",
                         "hol_terminal_stopped", "web_reader_image_")), ("egress", ("egress_", "search_", "web_read", "site_")),
         ("vault", ("vault_",)), ("connections", ("connection_", "secret_", "slack_", "developer_connection")),
         ("actions", ("approval", "code_run", "skill_", "agent_", "build_", "developer_run", "hol_", "continuous_",
                         "persona_", "voice_", "capabilities_", "local_model_", "local_provider_", "context_budget_", "model_advice_", "plan_",
                         "verification_",
                      "conversation_tainted")))  # fmt: skip


GENESIS = "0" * 64
_ACTOR: contextvars.ContextVar[str] = contextvars.ContextVar("aura_actor", default="aura")


@contextmanager
def acting_as(actor: str) -> Iterator[None]:
    """Entries recorded inside are attributed to `actor` unless they name one themselves."""
    token = _ACTOR.set(actor)
    try:
        yield
    finally:
        _ACTOR.reset(token)


def line_hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def category(event: str) -> str:
    """Which part of Aura an audit event belongs to: alerts, containers, egress, vault,
    connections, actions, or other."""
    if event in ALERTS:
        return "alerts"
    if event in VAULT:
        return "vault"
    return next((kind for kind, prefixes in KINDS if event.startswith(prefixes)), "other")


def described(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry as the Observer is given it: as written, plus its kind (never written to the log)."""
    return {**entry, "category": category(str(entry.get("event", "")))}


class AuditLog:
    def __init__(self, path: Path, masker: Masker = PATTERNS_ONLY):
        self.path = path
        self.masker = masker  # the Toolbox swaps in one that also knows the Keychain's values
        # Tool calls may run in parallel threads. Reentrant: a listener runs under it (below).
        self._lock = threading.RLock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self.head_path = path.with_name(path.name + ".head")
        self._last: str | None = None  # the newest line's hash, read from the file on first use

    def listen(self, listener: Callable[[dict[str, Any]], None]) -> None:
        """Also hand every entry, masked as written, to `listener` (the Observer's live feed). It
        runs under the log's lock, so an entry is never in the file but not yet on the feed (see
        `snapshot`): it must be quick. A failing listener is logged and never stops the record."""
        self._listeners.append(listener)

    def record(self, event: str, **fields: Any) -> None:
        entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event,
                 "actor": str(fields.pop("actor", None) or _ACTOR.get())}
        entry.update(self.masker.mask_value(fields))  # never a credential, even one pasted into a message
        with self._lock:
            entry["prev"] = self._newest()
            line = json.dumps(entry, ensure_ascii=False, default=str)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            self._last = line_hash(line)
            self._write_head(self._last)
            for listener in list(self._listeners):
                try:
                    listener(json.loads(line))  # exactly what was written
                except Exception:
                    log.exception("an audit listener failed")

    def _newest(self) -> str:
        if self._last is None:
            last = self._last_line()
            self._last = line_hash(last) if last is not None else GENESIS
        return self._last

    def _last_line(self) -> str | None:
        if not self.path.exists():
            return None
        with self.path.open("rb") as f:
            end = f.seek(0, 2)
            pos, data = end, b""
            while pos > 0 and data.strip(b"\n").count(b"\n") < 1:
                step = min(4096, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
        rows = [row for row in data.decode("utf-8", errors="replace").split("\n") if row.strip()]
        return rows[-1] if rows else None

    def _write_head(self, digest: str) -> None:
        tmp = self.head_path.with_name(self.head_path.name + ".tmp")
        try:
            tmp.write_text(digest, encoding="utf-8")
            os.replace(tmp, self.head_path)
        except OSError:
            log.exception("couldn't write the audit log's head")

    def verify(self) -> dict[str, Any]:
        """Proof of Integrity: walk the chain. `broken_at` names the first entry that doesn't link to
        the one before it (1-based line), or the end when entries were cut off after the head."""
        with self._lock:
            rows = ([row for row in self.path.read_text(encoding="utf-8", errors="replace").split("\n") if row.strip()]
                    if self.path.exists() else [])
            try:
                head = self.head_path.read_text(encoding="utf-8").strip()
            except OSError:
                head = ""
        before = chained = 0
        previous = GENESIS
        for number, row in enumerate(rows, 1):
            try:
                entry = json.loads(row)
            except ValueError:
                entry = None
            has_link = isinstance(entry, dict) and "prev" in entry
            if not has_link and chained == 0:
                before += 1
            elif not has_link or entry["prev"] != previous:
                why = "this entry isn't valid" if not has_link else "it doesn't link to the entry before it"
                return {"intact": False, "chained": chained, "before_chain": before,
                        "broken_at": {"line": number, "ts": (entry or {}).get("ts", ""), "why": why}}
            else:
                chained += 1
            previous = line_hash(row)
        if head and rows and line_hash(rows[-1]) != head:
            return {"intact": False, "chained": chained, "before_chain": before,
                    "broken_at": {"line": len(rows), "ts": "", "why": "the log ends before its last recorded "
                                  "entry, or that entry was changed"}}
        return {"intact": True, "chained": chained, "before_chain": before, "broken_at": None}

    def recent(self, n: int) -> list[dict[str, Any]]:
        """The newest `n` entries, oldest first (a line that isn't valid JSON is skipped)."""
        with self._lock:
            return self._tail(n)

    def snapshot(self, n: int, mark: Callable[[], T]) -> tuple[list[dict[str, Any]], T]:
        """`recent(n)` and `mark()` taken together: no entry is recorded between them. The
        Observer's history uses it with the feed's position, so it neither misses nor repeats one."""
        with self._lock:
            return self._tail(n), mark()

    def _tail(self, n: int, block: int = 64 * 1024) -> list[dict[str, Any]]:
        """Read back from the end only as far as `n` lines need: the log is never rotated."""
        if n <= 0 or not self.path.exists():
            return []
        with self.path.open("rb") as f:
            end = f.seek(0, 2)
            data, pos = b"", end
            while pos > 0 and data.count(b"\n") <= n:
                step = min(block, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
        lines = [line for line in data.decode("utf-8", errors="replace").splitlines() if line.strip()]
        if pos > 0:
            lines = lines[1:]  # the first may be cut part-way
        out = []
        for line in lines[-n:]:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line]
