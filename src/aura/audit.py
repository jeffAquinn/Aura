"""Append-only JSONL audit log of everything Aura does that matters.

Proof of Integrity (Trust Ledger B4/B5, approved by Aura 2026-12-04): each entry carries `prev`, the
SHA-256 of the line before it, so an edited, inserted or removed entry breaks the chain at the next
one, and `<log>.head` holds the newest entry's hash, so cutting entries off the end is found too.
Each entry also says who acted (`actor`): the user, Aura, Neo or a crew member. Entries written before
the chain began are counted, never failed. It shows tampering; it doesn't prevent it.
"""

from __future__ import annotations

import contextvars
import fcntl
import functools
import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext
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
          "continuous_audit_failed", "continuous_audit_own_failed", "continuous_audit_own_flagged", "connection_sign_in_failed", "dropped_file_refused",
          "wisdom_failed", "containment_stop",
          "owner_key_replace_refused",  # off the Mac: the enrolled owner key didn't say yes to its replacement
          "owner_key_recovery_refused", "owner_key_recovered",  # a wrong recovery code; and a key enrolled with the code, in a lost key's place
          "permissions_unreadable"}  # fmt: skip  (the user's settings couldn't be read: every unfloored row asks)
VAULT = {"deleted", "trashed", "scratch_swept", "scratch_sweep_left", "file_written", "folder_created", "generated_file_kept", "project_sandbox_seeded", "project_sandbox_failed",
         "project_sandbox_workflow_seeded", "dropped_file_granted", "dropped_file_read", "dropped_file_copied",
         "wisdom_retrieved"}
KINDS = (("containers", ("container_", "sandbox_", "docker_", "developer_image_", "needs_image_", "hol_terminal_started",
                         "hol_terminal_stopped", "web_reader_image_")), ("egress", ("egress_", "search_", "web_read", "site_")),
         ("vault", ("vault_", "owner_key_")), ("connections", ("connection_", "secret_", "slack_", "developer_connection", "mcp_")),
         ("actions", ("approval", "code_run", "skill_", "module_", "resolution_", "agent_", "build_", "developer_run", "developer_model_", "hol_", "continuous_", "scout_",
                         "persona_", "voice_", "capabilities_", "local_model_", "local_provider_", "context_", "model_advice_", "model_reply_", "plan_",
                         "verification_", "correction_", "ledger_", "change_", "disk_cache_", "personal_data_", "path_",
                      "conversation_tainted", "defensive_analysis_", "agency_", "read_claim", "concept_", "synthesis_",
                      "permission", "runtime_")))  # fmt: skip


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


# Who asked for the work running now: "user", or "neo" when the Aura app carries out his request
# (2026-12-04). Set by the server's Guard for each request and, unlike the actor above, kept through
# a turn's own steps, so a rule about Neo still holds while Aura works for him.
_ASKED_BY: contextvars.ContextVar[str] = contextvars.ContextVar("aura_asked_by", default="user")


@contextmanager
def asked_by_actor(actor: str) -> Iterator[None]:
    token = _ASKED_BY.set(actor)
    try:
        yield
    finally:
        _ASKED_BY.reset(token)


def asked_by() -> str:
    return _ASKED_BY.get()


def current_actor() -> str:
    """Who is acting now (B5): what an entry recorded here would say."""
    return _ACTOR.get()


def attributed_to(actor: str) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """A function whose every entry is `actor`'s: `acting_as(actor)` around each call."""
    def wrap(fn: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(fn)
        def call(*args: Any, **kwargs: Any) -> T:
            # Neo's own work is also work he asked for: the rules about what Neo asks hold in it.
            with acting_as(actor), asked_by_actor("neo") if actor == "neo" else nullcontext():
                return fn(*args, **kwargs)
        return call
    return wrap


def line_hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def write_head(path: Path, digest: str) -> None:
    """A chain's head file: the newest entry's hash, replaced whole."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(digest, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.exception("couldn't write the head of %s", path.name)


def read_head(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def check_chain(rows: Iterable[bytes], head: str | None,
                seen: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Walk one hash chain (the audit log, or a Neo_Logs session): each row as written, without its
    newline. `broken_at` names the first entry that doesn't link to the one before it (1-based line),
    or the end when entries were cut off after the head (`head` None: none is kept, only links are
    checked). Rows before the chain began are counted."""
    before = chained = number = 0
    previous = earlier = GENESIS  # the newest line's hash, and the one before it

    def result(line: int = 0, ts: str = "", why: str = "") -> dict[str, Any]:
        broken = {"line": line, "ts": ts, "why": why} if why else None
        return {"intact": broken is None, "chained": chained, "before_chain": before, "broken_at": broken}

    for row in rows:
        if not row.strip():
            continue
        number += 1
        try:
            entry = json.loads(row)
        except ValueError:
            entry = None
        has_link = isinstance(entry, dict) and "prev" in entry
        if not has_link and chained == 0:
            before += 1
        elif not has_link or entry["prev"] != previous:
            when = str(entry.get("ts") or entry.get("at") or "") if isinstance(entry, dict) else ""
            return result(number, when, "this entry isn't valid" if not has_link
                          else "it doesn't link to the entry before it")
        else:
            chained += 1
        if seen is not None and isinstance(entry, dict):
            seen(entry)
        earlier, previous = previous, hashlib.sha256(row).hexdigest()  # the bytes `record` hashed
    if head is None:
        return result()
    if head and head != GENESIS and number == 0:
        return result(0, "", "the log is empty or missing, but its head names an entry")
    if chained and not head:
        return result(number, "", "the head file, which marks the newest entry, is missing")
    # One behind is allowed: the head is written just after its entry, so Aura may have stopped between.
    if head and number and head not in (previous, earlier):
        return result(number, "", "the log ends before its last recorded entry, or that entry was changed")
    return result()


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


FIELD_LIMIT = 2000  # characters of any one text in a row. A writer's own shorter cut stays as it is.


def _bounded(value: Any) -> Any:
    """`value` with every text in it, keys too, held to FIELD_LIMIT, each cut saying that it was cut. Writers
    cut their own fields, but some wrote an error's own words whole, and those can quote what was being read."""
    if isinstance(value, str):
        # A lone surrogate (JSON's \ud800) can't be written as UTF-8: the write raised and the row was lost, and
        # with it the thread that was recording (code review, packet 22). It is written as "?".
        value = value.encode("utf-8", "replace").decode("utf-8")
        if len(value) <= FIELD_LIMIT:
            return value
        return f"{value[:FIELD_LIMIT]}... ({len(value):,} characters, cut by the audit log)"
    if isinstance(value, dict):
        cut: dict[Any, Any] = {}
        for key, inner in value.items():
            name = named = _bounded(key)
            n = 1
            while named in cut:  # two long keys alike up to the cut: both kept
                n += 1
                named = f"{name} ({n})"
            cut[named] = _bounded(inner)
        return cut
    if isinstance(value, (list, tuple)):
        return [_bounded(inner) for inner in value]
    return value


class AuditLog:
    def __init__(self, path: Path, masker: Masker = PATTERNS_ONLY):
        self.path = path
        self.masker = masker  # the Toolbox swaps in one that also knows the Keychain's values
        # Tool calls may run in parallel threads. Reentrant: a listener runs under it (below).
        self._lock = threading.RLock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self.head_path = path.with_name(path.name + ".head")
        self._last: str | None = None  # the newest line's hash, read from the file on first use
        self._size: int | None = None  # the log's size after this instance's last entry
        # Its own lock file: Vault._write_lock already flocks the log itself around its records.
        self.lock_path = path.with_name(path.name + ".lock")

    def listen(self, listener: Callable[[dict[str, Any]], None]) -> None:
        """Also hand every entry, masked as written, to `listener` (the Observer's live feed). It
        runs under the log's lock, so an entry is never in the file but not yet on the feed (see
        `snapshot`): it must be quick. A failing listener is logged and never stops the record."""
        self._listeners.append(listener)

    def anchor_intent(self, reference: dict) -> None:
        """Only identifiers and a digest enter the Observer."""
        self.record("plan_intent_anchor", **reference)

    def record(self, event: str, **fields: Any) -> None:
        entry = self._entry(event, fields)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._across_processes(), self.path.open("a+b") as f:
                written = []
                if (size := f.seek(0, 2)) != self._size:  # first use, or another Aura process wrote since
                    self._last = None
                    if dropped := self._drop_partial(f, size):
                        written.append(self._append(f, self._entry("audit_partial_entry_dropped",
                                                                   {"bytes": dropped, "actor": "aura"})))
                written.append(self._append(f, entry))
                self._size = f.tell()
                self._write_head(self._last or GENESIS)
            for line in written:
                for listener in list(self._listeners):
                    try:
                        listener(json.loads(line))  # exactly what was written
                    except Exception:
                        log.exception("an audit listener failed")

    def _entry(self, event: str, fields: dict[str, Any]) -> dict[str, Any]:
        actor = str(fields.pop("actor", None) or _ACTOR.get())
        # First as the plain data the row is written as: an exception or a path given as a value became text only
        # at the write, after the mask and the cut, and skipped both (Aura on packet 21). Then never a
        # credential, even one pasted into a message or sent as a key. Then never longer than FIELD_LIMIT: after
        # the mask, so a credential across the cut leaves nothing (her ruling 2). The actor is text like the rest.
        plain = json.loads(json.dumps({"actor": actor, **fields}, ensure_ascii=False, default=str))
        safe = _bounded(self.masker.mask_value(plain, keys=True))
        entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, "actor": safe.pop("actor")}
        for name, value in safe.items():  # a field named like one of the row's own is kept beside it, never over it
            name = f"field_{name}" if name in ("ts", "event", "actor", "prev") else name
            while name in entry:  # nor over a field that already has that name
                name = f"field_{name}"
            entry[name] = value
        return entry

    def _append(self, f: Any, entry: dict[str, Any]) -> str:
        entry["prev"] = self._newest()
        line = json.dumps(entry, ensure_ascii=False, default=str)
        f.write((line + "\n").encode("utf-8"))
        f.flush()
        self._last = line_hash(line)
        return line

    @staticmethod
    def _drop_partial(f: Any, size: int) -> int:
        """An entry cut off part-way (Aura stopped mid-write) was never recorded: cut it back to the last
        whole line, so the next entry neither joins it nor breaks the chain. The bytes dropped."""
        if size == 0:
            return 0
        f.seek(size - 1)
        if f.read(1) == b"\n":
            return 0
        pos = size
        while pos > 0:
            step = min(4096, pos)
            pos -= step
            f.seek(pos)
            if (cut := f.read(step).rfind(b"\n")) >= 0:
                pos += cut + 1
                break
        f.truncate(pos)
        f.seek(0, 2)
        return size - pos

    @contextmanager
    def _across_processes(self) -> Iterator[None]:
        """The server and a `uv run aura` process may share the log: one writer at a time."""
        descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _newest(self) -> str:
        if self._last is None:
            last = self._tail_lines(1)
            self._last = line_hash(last[-1]) if last else GENESIS
        return self._last

    def _write_head(self, digest: str) -> None:
        write_head(self.head_path, digest)

    def verify(self, seen: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        """Proof of Integrity: walk the chain (`check_chain`). `seen` is handed each valid entry, so a
        caller reads the ledger anchors in the same pass."""
        with self._lock:  # only the size and head: entries recorded after this aren't checked this time
            size = self.path.stat().st_size if self.path.exists() else 0
            head = read_head(self.head_path)
        def rows() -> Iterator[bytes]:
            if not size:
                return
            with self.path.open("rb") as f:
                while f.tell() < size:  # streamed: the log can be large
                    yield f.readline().rstrip(b"\n")

        return check_chain(rows(), head, seen)

    def recent(self, n: int) -> list[dict[str, Any]]:
        """The newest `n` entries, oldest first (a line that isn't valid JSON is skipped)."""
        with self._lock:
            return self._tail(n)

    def snapshot(self, n: int, mark: Callable[[], T]) -> tuple[list[dict[str, Any]], T]:
        """`recent(n)` and `mark()` taken together: no entry is recorded between them. The
        Observer's history uses it with the feed's position, so it neither misses nor repeats one."""
        with self._lock:
            return self._tail(n), mark()

    def _tail_lines(self, n: int, block: int = 64 * 1024) -> list[str]:
        """The newest `n` lines as written, read back from the end only as far as they need (the log
        is never rotated). Split on newlines only, as written: a line may hold U+2028."""
        if n <= 0 or not self.path.exists():
            return []
        with self.path.open("rb") as f:
            end = f.seek(0, 2)
            data, pos = b"", end
            while pos > 0 and data.strip(b"\n").count(b"\n") < n:
                step = min(block, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
        lines = [line for line in data.decode("utf-8", errors="replace").split("\n") if line.strip()]
        if pos > 0:
            lines = lines[1:]  # the first may be cut part-way
        return lines[-n:]

    def _tail(self, n: int, block: int = 64 * 1024) -> list[dict[str, Any]]:
        out = []
        for line in self._tail_lines(n, block):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def scan(self) -> Iterator[dict[str, Any]]:
        """Every entry, oldest first, read a line at a time (a line that isn't a JSON object is skipped)."""
        if not self.path.exists():
            return
        with self.path.open("rb") as f:
            for row in f:
                try:
                    entry = json.loads(row)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    yield entry

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line]
