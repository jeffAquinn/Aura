"""Security T4: which conversation, plan or job used which file version, and what it made from it.

A *holder* is anything that can carry content onward: a model context ("thread:<id>"), a saved chat
("chat:<id>"), a plan, a Developer job, a Concept Ledger entry. Three kinds of record:

- an input edge: the holder was given these bytes (their SHA-256, and the key of the path they came
  from, as the hold ledger keeps paths);
- an output edge: the holder wrote these bytes;
- a link: one holder's content went into another (a thread saved as a chat, a chat's text copied
  into a plan).

`affected(policy)` follows these from the active holds: whoever read held bytes or a held path, what
they link to, what they wrote, and whoever read that, to the end, with every holder visited once.
Descendants are *potentially affected*; nothing here says a file is malicious.

The records live in their own database in Aura's data folder, outside the Vault and Documents, and
are written with full sync before the call returns: an input edge is saved before the content is
disclosed, an output edge before it is published. They are never pruned. Paths are stored as keys
only and no content is stored. If the database was lost or damaged after its first use, a new one is
started so Aura can go on recording, and a marker keeps every answer "scope uncertain" while a hold
is active: without the old records nothing can be shown to be separate. Only the user clears that
marker (`.lineage-uncertain` beside the database).
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aura.holds import Policy, _key

OUTCOMES = ("attempted", "confirmed", "failed", "unknown")
_DESTINATION = re.compile(r"[a-z][a-z0-9_]{0,31}(?::[a-z0-9][a-z0-9_.\-]{0,47})?")  # a class, never a URL or a payload
_HOLDER = re.compile(r"[a-z_]{1,24}:[^\x00-\x1f]{1,200}")
_CHUNK = 400  # values in one IN (...) list

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS holders (name TEXT PRIMARY KEY, seq INTEGER NOT NULL, at INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS edges (
    kind TEXT NOT NULL CHECK (kind IN ('in', 'out')), holder TEXT NOT NULL, digest TEXT NOT NULL,
    path TEXT NOT NULL, seq INTEGER NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY (kind, holder, digest, path)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS edges_by_digest ON edges (digest, kind);
CREATE INDEX IF NOT EXISTS edges_by_path ON edges (path, kind);
CREATE TABLE IF NOT EXISTS links (
    parent TEXT NOT NULL, child TEXT NOT NULL, seq INTEGER NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY (parent, child)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS links_by_parent ON links (parent);
CREATE INDEX IF NOT EXISTS links_by_child ON links (child);
CREATE TABLE IF NOT EXISTS outbound (
    id INTEGER PRIMARY KEY AUTOINCREMENT, holder TEXT NOT NULL, destination TEXT NOT NULL,
    at INTEGER NOT NULL, outcome TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS outbound_by_holder ON outbound (holder);
"""
# Every record takes the next number of one counter, inside its own transaction. "Wrote after it
# read" is decided by these numbers, never by the clock, which can step back (Aura's L2, 2026-12-22).
_SEQ = "(SELECT value FROM meta WHERE key = 'seq')"


# Whose work is running now. Four states, and "nobody said" is its own state, never the same as
# "the user's own" (Aura's reviews 2 and 3, 2026-12-22):
#   a holder name:    a conversation's turn (its steps, model calls and tool calls). Reads and writes are recorded.
#   USER:             the user's own action (a request from their app). Never recorded, never refused.
#   "background:…":   a job that said who it is (a build, the Workshop, HOL, a listener). Counted; its own
#                     records come with T4i.
#   None:             nobody said. While any conversation is running, its Vault reads, writes, searches and
#                     staged inputs are refused: it may be that conversation's content on a path that lost
#                     its holder, and a refusal shows a missed path at once where a count would not.
USER = "user:self"
BACKGROUND = "background:"
_CURRENT: contextvars.ContextVar[str | None] = contextvars.ContextVar("aura_lineage_holder", default=None)
_RUNS = 0  # model calls and tool calls of any conversation in progress, in this process
_RUNS_LOCK = threading.Lock()
unattributed_seen = 0  # refused: Vault work nobody attributed while a conversation was running
background_seen = 0  # allowed and counted: Vault work by a marked job


class Unattributed(OSError):
    """Vault work with no holder, no user mark and no background mark, while a conversation is running."""


@contextmanager
def acting_for(who: str | None) -> Iterator[None]:
    token = _CURRENT.set(who)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def run_as(who: str | None, work: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """`work`, run as `who`: for one call inside a longer function, e.g. an engine's run as its job or
    session, so the outbound ledger and the Vault record it for the right holder."""
    with acting_for(who):
        return work(*args, **kwargs)


def as_user() -> Any:
    """The user's own action: marked as such, so that it is never mistaken for unattributed work."""
    return acting_for(USER)


def background(name: str) -> Any:
    """A job that says who it is, e.g. background("job:build"). Set at each job's entry point."""
    if not re.fullmatch(r"[a-z]{1,16}:[a-z0-9_.\-]{1,48}", name):
        raise ValueError("not a job name")
    if current() is not None:
        # Inside a conversation's turn the work is the conversation's: a job mark there would turn its
        # reads into counted, unrecorded work (Aura's review 4).
        raise RuntimeError("a conversation's work can't be marked as a background job")
    return acting_for(BACKGROUND + name)


def in_background(name: str, work: Callable[..., Any]) -> Callable[..., Any]:
    """`work`, to be run as the job `name`: for a thread's target, which starts with no mark of its own."""
    def marked(*args: Any, **kwargs: Any) -> Any:
        with background(name):
            return work(*args, **kwargs)
    return marked


def current() -> str | None:
    """The holder to record for, or None (the user's own action, a background job, or nobody)."""
    who = _CURRENT.get()
    return None if who is None or who == USER or who.startswith(BACKGROUND) else who


def unattributed() -> bool:
    return _CURRENT.get() is None


@contextmanager
def running() -> Iterator[None]:
    """Around a conversation's model call or tool call."""
    global _RUNS
    with _RUNS_LOCK:
        _RUNS += 1
    try:
        yield
    finally:
        with _RUNS_LOCK:
            _RUNS -= 1


def runs_active() -> int:
    return _RUNS


def attribute(what: str) -> None:
    """Called where Vault content is about to be read, written, searched or staged with no holder to
    record it for. The user's own action passes. A marked job passes and is counted. Nobody's work
    passes while no conversation is running (start-up, tests, a script), and is refused while one is."""
    global unattributed_seen, background_seen
    who = _CURRENT.get()
    if who is None:
        if not runs_active():
            return
        unattributed_seen += 1
        if unattributed_seen <= 5:
            logging.getLogger(__name__).warning("refused a Vault %s during a conversation's run: no holder, not the "
                                                "user's own, not a marked job", what, stack_info=True)
        raise Unattributed(f"This {what} couldn't be attributed to a conversation, a job or the user.")
    if who.startswith(BACKGROUND):
        background_seen += 1


class Stopped(OSError):
    """The work this record is for has been stopped (Security T5): nothing is recorded for it, so by
    the rule every caller already follows, nothing is read, written or sent."""


class Sent:
    """One send being made. `outcome` is what is recorded when it ends: the caller sets "unknown" for a
    call it gave up waiting for, since it may still have arrived."""

    def __init__(self) -> None:
        self.outcome = "confirmed"


@contextmanager
def sending(records: Any, who: str | None, destination: str) -> Iterator[Sent]:
    """Around a send that carries `who`'s content off this Mac, or to another program on it (Security
    T4j). The attempt is on record before anything leaves: OSError if it can't be saved, and then
    nothing is sent. When the send ends it is settled: confirmed, or unknown when it raised (a stop, a
    timeout or an error reply all come after the content went), or what the caller set: "failed" is
    for a caller that knows nothing was transmitted. One that is never settled stays "attempted",
    which reads as unknown. Only the
    destination's class is kept ("model:anthropic", "connector:slack"): never an address, never a
    payload. With no records, or no holder (the user's own action), nothing is recorded."""
    sent = Sent()
    if records is None or who is None:
        yield sent
        return
    ident = records.outbound(who, destination)
    try:
        yield sent
    except BaseException:
        if sent.outcome == "confirmed":
            sent.outcome = "unknown"
        raise
    finally:
        try:
            records.settle(ident, sent.outcome)
        except (OSError, ValueError):
            logging.getLogger(__name__).warning("a send to %s couldn't be settled: it stays attempted", destination)


# A holder whose history is not on record: a chat saved before T4. Whatever is opened from one is
# linked under this name, so the unknown history is handed on with the text.
UNKNOWN = "unknown:history"

# Neo acting through the Aura app (a request with his header). One holder for all of it, linked both
# ways with every session he runs: the header doesn't say which session a request belongs to, and
# guessing would record under the wrong one (Aura's ruling B, 2026-12-23).
NEO = "neo:app"


class HeldContext(RuntimeError):
    """A conversation's stored state was asked for while the conversation is affected by a hold."""


# Aura's own housekeeping and the user's own view of a conversation (ending it, showing its messages)
# may load its stored state. Anything else, a model run first of all, may not while it is affected.
_VIEW: contextvars.ContextVar[bool] = contextvars.ContextVar("aura_lineage_view", default=False)


@contextmanager
def own_view() -> Iterator[None]:
    token = _VIEW.set(True)
    try:
        yield
    finally:
        _VIEW.reset(token)


@contextmanager
def no_view() -> Iterator[None]:
    """Inside a model call or a tool call the housekeeping flag is off, whatever the caller had set."""
    token = _VIEW.set(False)
    try:
        yield
    finally:
        _VIEW.reset(token)


def guard_checkpointer(saver: Any, held: Callable[[str], bool]) -> None:
    """Make a LangGraph checkpointer refuse to load the state of a thread that `held` says is affected
    (Aura's ruling on T4d, 2026-12-22): one point that covers a model call, a resumed approval, another
    channel's turn and a summary. The guard deletes nothing: a release makes the state loadable again.
    (New Chat still forgets its old thread, as it always has; the saved chat keeps the lineage.)"""
    if getattr(saver, "_aura_held_guard", False):
        return
    def thread_of(config: Any) -> str | None:
        thread = ((config or {}).get("configurable") or {}).get("thread_id")
        return str(thread) if thread else None

    def refuse(config: Any) -> None:
        thread = thread_of(config)
        if thread and not _VIEW.get() and held(thread):
            raise HeldContext("This conversation used material that is now unavailable.")

    def shown(item: Any, asked: dict[str, bool]) -> bool:
        """A listing across threads (no thread named) leaves out each affected thread's checkpoints
        (Aura's review 3): the item's own thread decides, not the config that was passed."""
        thread = thread_of(getattr(item, "config", None))
        if thread is None or _VIEW.get():
            return True
        if thread not in asked:
            asked[thread] = held(thread)
        return not asked[thread]

    inner_get_tuple, inner_listing = saver.get_tuple, saver.list

    def get_tuple(config: Any, *args: Any, **kwargs: Any) -> Any:
        refuse(config)
        return inner_get_tuple(config, *args, **kwargs)

    def listing(config: Any, *args: Any, **kwargs: Any) -> Any:
        refuse(config)
        asked: dict[str, bool] = {}
        for item in inner_listing(config, *args, **kwargs):
            if shown(item, asked):
                yield item

    saver.get_tuple, saver.list = get_tuple, listing

    # Every other way this saver reads one thread's stored state (code review, 2026-12-22): with a
    # checkpoint id in the config, the channel history is read by SQL without going through get_tuple.
    for name in ("get_delta_channel_history",):
        inner = getattr(saver, name, None)
        if inner is not None:
            def history(*args: Any, _inner: Any = inner, **kwargs: Any) -> Any:
                refuse(kwargs.get("config", args[0] if args else None))
                return _inner(*args, **kwargs)

            setattr(saver, name, history)
    inner_history = getattr(saver, "aget_delta_channel_history", None)
    if inner_history is not None:
        async def ahistory(*args: Any, **kwargs: Any) -> Any:
            refuse(kwargs.get("config", args[0] if args else None))
            return await inner_history(*args, **kwargs)

        saver.aget_delta_channel_history = ahistory

    # The async pair too (Aura's review 2): an async run, endpoint or channel loads through these.
    inner_get = getattr(saver, "aget_tuple", None)
    if inner_get is not None:
        async def aget_tuple(config: Any, *args: Any, **kwargs: Any) -> Any:
            refuse(config)
            return await inner_get(config, *args, **kwargs)

        saver.aget_tuple = aget_tuple
    inner_list = getattr(saver, "alist", None)
    if inner_list is not None:
        async def alist(config: Any, *args: Any, **kwargs: Any) -> Any:
            refuse(config)
            asked: dict[str, bool] = {}
            async for item in inner_list(config, *args, **kwargs):
                if shown(item, asked):
                    yield item

        saver.alist = alist
    saver._aura_held_guard = True


def holder(kind: str, ident: str) -> str:
    """The name of a holder, e.g. holder("chat", chat_id)."""
    name = f"{kind}:{ident}"
    if not _HOLDER.fullmatch(name):
        raise ValueError("not a holder name")
    return name


@dataclass(frozen=True)
class Affected:
    holders: frozenset[str]  # potentially affected: they used held content, or something made from it
    digests: frozenset[str]  # what those holders wrote
    uncertain: bool = False  # records are missing or holds can't be read: nothing can be shown to be separate


NONE = Affected(frozenset(), frozenset())
UNCERTAIN = Affected(frozenset(), frozenset(), True)


class Lineage:
    def __init__(self, data_dir: Path, vault: Path | None = None):
        self.directory = data_dir.resolve()
        self.path = self.directory / "lineage.sqlite"
        self.marker = self.directory / ".lineage-initialized"
        self.uncertain_marker = self.directory / ".lineage-uncertain"
        if (vault is not None and self.path.is_relative_to(vault.resolve())) or self.path.is_relative_to(Path.home() / "Documents"):
            raise ValueError("Lineage records must be outside the Vault and Documents.")
        self._lock = threading.RLock()
        self._seen: set[tuple[str, ...]] = set()  # rows this process knows are on disk: no second sync for them
        self._writes = 0
        self._cache: tuple[tuple[str, int, int], Affected] | None = None
        self._db: sqlite3.Connection | None = None
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.marker.exists() and not self.path.exists():
            self._mark_uncertain("the record file was missing")  # never an empty one after first use
        try:
            self._db = self._open()
        except sqlite3.OperationalError:
            # Not damage: locked by another process, or a full drive. The file is left alone. Until a
            # restart nothing can be recorded, so reads are withheld and answers are uncertain.
            self._db = None
        except sqlite3.DatabaseError:  # damaged: kept aside for the user, and a new one started
            self._mark_uncertain("the record file was damaged")
            for part in self.directory.glob("lineage.sqlite*"):
                if ".damaged-" not in part.name:
                    part.rename(part.with_name(f"{part.name}.damaged-{time.time_ns()}"))
            self._db = self._open()
        if not self.marker.exists():
            self._touch(self.marker, b"1\n")
        if self._db is not None and not self._anchored():
            # Sticky: the counter would otherwise climb past the anchor by itself, and only the user's
            # trust-records may end the uncertainty (code review, 2026-12-22).
            self._mark_uncertain("the record file doesn't fit the hold records")

    def _touch(self, path: Path, data: bytes) -> None:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(fd)

    def _mark_uncertain(self, why: str) -> None:
        if not self.uncertain_marker.exists():
            self._touch(self.uncertain_marker, f"{time.time_ns()} {why}\n".encode())

    def _open(self) -> sqlite3.Connection:
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))  # private from the start; -wal and -shm take its mode
        db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=10)
        try:
            db.execute("PRAGMA journal_mode = WAL")
            # Durable at every commit, on the disk itself (macOS needs fullfsync for that): a record that
            # was acknowledged is never lost to a power cut (Aura's finding on synchronous=NORMAL, 2026-12-22).
            db.execute("PRAGMA synchronous = FULL")
            db.execute("PRAGMA fullfsync = 1")
            db.execute("PRAGMA checkpoint_fullfsync = 1")
            for table in ("edges", "links"):
                # A file from before the sequence numbers (a development start, 2026-12-22) is brought up
                # in place. Its records keep counting, as the earliest ones.
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                if columns and "seq" not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN seq INTEGER NOT NULL DEFAULT 0")
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('id', ?)", (uuid.uuid4().hex,))
            db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('seq', 0)")
        except BaseException:
            db.close()
            raise
        return db

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # ── recording ───────────────────────────────────────────────────────────────────────────

    def _commit(self, statements: list[tuple[str, tuple]], seen: Iterable[tuple[str, ...]] = (),
                follows: bool = True) -> int:
        """These rows, committed and synced as one step with the next sequence number, or OSError: the
        caller then withholds what it was about to pass on. Rows this process already saved are skipped."""
        seen = list(seen)
        with self._lock:
            if seen and all(row in self._seen for row in seen):
                return 0
            if self._db is None:
                raise OSError("the lineage records are closed")
            last = 0
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute("UPDATE meta SET value = value + 1 WHERE key = 'seq'")
                for sql, row in statements:
                    last = self._db.execute(sql, row).lastrowid or 0
                self._db.execute("COMMIT")
            except sqlite3.Error as error:
                try:
                    self._db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise OSError(f"a lineage record couldn't be saved ({type(error).__name__})") from None
            if follows:  # the outbound ledger is not followed by a hold: it leaves the affected() cache alone
                self._writes += 1
            self._seen.update(seen)
            return last

    def begin(self, who: str) -> None:
        """A holder that starts now, with nothing in it: from here on its history is on record. One that
        was never begun (a chat from before T4) has an unknown history."""
        if not _HOLDER.fullmatch(who):
            raise ValueError("not a holder name")
        self._commit([(f"INSERT OR IGNORE INTO holders (name, seq, at) VALUES (?, {_SEQ}, ?)", (who, time.time_ns()))],
                     seen=[("holder", who)])

    def _edges(self, kind: str, who: str, files: Iterable[tuple[Path | None, str]]) -> None:
        if not _HOLDER.fullmatch(who):
            raise ValueError("not a holder name")
        self._refuse_stopped(who)
        rows = []
        for path, digest in files:
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("not a SHA-256")
            rows.append((kind, who, digest, _key(path) if path is not None else ""))
        if rows:
            self._commit([(f"INSERT OR IGNORE INTO edges (kind, holder, digest, path, seq, at) VALUES (?, ?, ?, ?, {_SEQ}, ?)",
                           (*row, time.time_ns())) for row in rows], seen=rows)

    # Security T5-4: set where Aura is built (Containment.stopped_now). Asked at every last step that
    # needs a record: an input about to be given, an output about to be published, a send about to
    # leave. A stop on record for that work refuses the record, and with it the step.
    stopped: Callable[[str], bool] | None = None

    def _refuse_stopped(self, who: str) -> None:
        if self.stopped is not None and self.stopped(who):
            raise Stopped("this work was stopped, so nothing more is recorded for it")

    def refuse_stopped(self, who: str | None) -> None:
        """Raise Stopped if `who`'s work has been stopped. For a last step that needs no record of its
        own: a deletion, a new folder, an emptied file, a decision about to be applied."""
        if who is not None:
            self._refuse_stopped(who)

    def read(self, who: str, path: Path | None, digest: str) -> None:
        """`who` is about to be given these bytes (from `path`, if they have one). Saved before it returns."""
        self._edges("in", who, [(path, digest)])

    def read_many(self, who: str, files: Iterable[tuple[Path | None, str]]) -> None:
        """Several input edges in one committed, synced step (a search's files, a run's manifest)."""
        self._edges("in", who, files)

    def wrote(self, who: str, path: Path | None, digest: str) -> None:
        """`who` is about to publish these bytes (to `path`, if they have one). Saved before it returns."""
        self._edges("out", who, [(path, digest)])

    def added_to(self, shared: str, path: Path, digest: str, by: str | None = None) -> None:
        """A file that several holders add to (a log) is about to get these bytes. The file has its own
        holder, `shared`: every version is its output, and whoever adds a line (`by`) is linked into
        it. So a hold that reaches one writer reaches every version of the file, and no other writer:
        a link from each writer's earlier version would taint the next one to append (code review,
        2026-12-23). One committed step."""
        if not _HOLDER.fullmatch(shared) or (by is not None and not _HOLDER.fullmatch(by)):
            raise ValueError("not a holder name")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("not a SHA-256")
        if by is not None:
            self._refuse_stopped(by)
        now, key = time.time_ns(), _key(path)
        statements = [(f"INSERT OR IGNORE INTO holders (name, seq, at) VALUES (?, {_SEQ}, ?)", (shared, now))]
        seen: list[tuple[str, ...]] = [("out", shared, digest, key)]
        if by is not None and by != shared:
            statements.append((f"INSERT OR IGNORE INTO links (parent, child, seq, at) VALUES (?, ?, {_SEQ}, ?)", (by, shared, now)))
            seen.append(("link", by, shared))
        statements.append((f"INSERT OR IGNORE INTO edges (kind, holder, digest, path, seq, at) VALUES (?, ?, ?, ?, {_SEQ}, ?)",
                           ("out", shared, digest, key, now)))
        self._commit(statements, seen=seen)

    def wrote_many(self, who: str, files: Iterable[tuple[Path | None, str]]) -> None:
        """Several output edges in one committed, synced step (a folder copied into the Vault)."""
        self._edges("out", who, files)

    def derive(self, parent: str, child: str) -> None:
        """`parent`'s content goes into `child` (a thread saved as a chat, a chat's text copied into a plan)."""
        if not _HOLDER.fullmatch(parent) or not _HOLDER.fullmatch(child):
            raise ValueError("not a holder name")
        if parent != child:
            self._commit([(f"INSERT OR IGNORE INTO links (parent, child, seq, at) VALUES (?, ?, {_SEQ}, ?)",
                           (parent, child, time.time_ns()))], seen=[("link", parent, child)])

    def wrote_digests(self, who: str, path: Path) -> set[str]:
        """Every version of `path` that `who` is on record as having written (the journey's "Written"
        evidence, creations.py): digests only."""
        return {row[0] for row in self._rows("SELECT digest FROM edges WHERE kind = 'out' AND holder = ? AND path = ?",
                                             first=(who, _key(path)))}  # fmt: skip

    def parents(self, who: str) -> set[str]:
        """The holders linked into `who`. OSError when the records can't be asked."""
        with self._lock:
            try:
                return {row[0] for row in self._rows("SELECT parent FROM links WHERE child = ?", first=(who,))}
            except sqlite3.Error as error:
                raise OSError("the lineage records can't be read") from error

    def passes(self, parent: str, child: str) -> None:
        """derive(), and an unknown history stays with it, on both sides. A parent that was never begun
        (a conversation or session from before its records) counts as unknown, yet a plain link from
        it would leave the child looking fully on record. And a child that was never begun counts as
        unknown only while nothing is linked into it: its first link from a known parent would make
        it look on record too (code reviews, 2026-12-23). So a new holder is begun before it is
        linked, and one that is unknown at this moment is marked as such for good."""
        if parent != UNKNOWN:
            # T5-4: stopped work starts nothing and hands nothing on: no new job, plan or reply is made
            # from it under another name.
            self._refuse_stopped(parent)
        if (child != UNKNOWN and self.unknown_history(child)) or (parent != UNKNOWN and self.unknown_history(parent)):
            self.derive(UNKNOWN, child)
        self.derive(parent, child)

    def outbound(self, who: str, destination: str) -> int:
        """`who`'s content is about to leave for a destination of this class ("model:anthropic",
        "connector:slack", "ship"). Recorded as attempted before the send; settle() says how it ended.
        No address and no payload is ever stored."""
        if not _HOLDER.fullmatch(who) or not _DESTINATION.fullmatch(destination):
            raise ValueError("not a holder name or a destination class")
        self._refuse_stopped(who)
        return self._commit([("INSERT INTO outbound (holder, destination, at, outcome) VALUES (?, ?, ?, 'attempted')",
                              (who, destination, time.time_ns()))], follows=False)

    def settle(self, sent: int, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ValueError("not an outcome")
        self._commit([("UPDATE outbound SET outcome = ? WHERE id = ?", (outcome, sent))], follows=False)

    # ── the anchor: is this still the database the holds were made against? ───────────────────

    def identity(self) -> tuple[str, int]:
        """This database's own id and how many records it has taken."""
        with self._lock:
            rows = dict(self._rows("SELECT key, value FROM meta WHERE key IN ('id', 'seq')"))
        return str(rows["id"]), int(rows["seq"])

    @property
    def anchor_path(self) -> Path:
        return self.directory / "security-holds" / "lineage-anchor.json"

    def write_anchor(self, trusted: bool = False) -> bool:
        """The owner's hold command notes, beside the hold ledger, which lineage database a hold was made
        against and how far it had counted. A database with another id (lost and started again) or a
        lower count (restored from an older backup) is then known to be missing records (Aura's L1).
        An anchor that doesn't fit this database is left alone and the uncertainty is marked: only
        `trusted` (clear_uncertain, the user's own decision) moves it. False when it wasn't written."""
        if not trusted and (self.uncertain_marker.exists() or not self._anchored()):
            self._mark_uncertain("the record file doesn't fit the hold records")
            return False
        ident, seq = self.identity()
        self.anchor_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.anchor_path.with_name(f".{self.anchor_path.name}.{os.getpid()}")
        self._touch(temporary, json.dumps({"id": ident, "seq": seq}).encode())
        os.replace(temporary, self.anchor_path)
        return True

    def checkpoint(self) -> bool:
        """At a clean shutdown: move the anchor up to how far this database has counted (Aura's review
        3). The anchor otherwise moves only when a hold is flagged, so a database rolled back to a
        point after the last flag fitted it and the loss went unseen. Only when an anchor exists and
        still fits. Never raises."""
        try:
            return self._db is not None and self.anchor_path.exists() and self.write_anchor()
        except (OSError, sqlite3.Error, ValueError, KeyError):
            return False

    def _anchored(self) -> bool:
        """Does the anchor, when there is one, fit this database?"""
        try:
            raw = self.anchor_path.read_bytes()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        try:
            anchor = json.loads(raw)
            ident, seq = self.identity()
            return anchor["id"] == ident and int(anchor["seq"]) <= seq
        except (ValueError, KeyError, TypeError, sqlite3.Error):
            return False

    def clear_uncertain(self) -> bool:
        """The user's own decision, made through the owner command and audited there: the records are
        taken as complete from here on. The anchor moves to this database. True if anything was cleared."""
        cleared = self.uncertain_marker.exists() or not self._anchored()
        if self.anchor_path.exists():
            self.write_anchor(trusted=True)
        self.uncertain_marker.unlink(missing_ok=True)
        return cleared

    # ── asking ──────────────────────────────────────────────────────────────────────────────

    def _rows(self, sql: str, values: Iterable[str] = (), first: tuple = ()) -> list[tuple]:
        """`sql` with {} for an IN list of `values`, asked in chunks; or once when it has none."""
        if self._db is None:
            raise sqlite3.ProgrammingError("closed")
        if "{}" not in sql:
            return self._db.execute(sql, first).fetchall()
        found: list[tuple] = []
        values = list(values)
        for start in range(0, len(values), _CHUNK):
            chunk = values[start:start + _CHUNK]
            found += self._db.execute(sql.format(",".join("?" * len(chunk))), (*first, *chunk)).fetchall()
        return found

    def known(self, who: str) -> bool:
        """Is there any record of this holder? One from before T4 has none: its history is unknown."""
        with self._lock:
            try:
                return bool(self._rows("SELECT 1 FROM holders WHERE name = ? LIMIT 1", first=(who,))
                            or self._rows("SELECT 1 FROM edges WHERE holder = ? LIMIT 1", first=(who,))
                            or self._rows("SELECT 1 FROM links WHERE parent = ? OR child = ? LIMIT 1", first=(who, who)))
            except sqlite3.Error:
                return False

    def outbound_of(self, who: str) -> list[dict]:
        with self._lock:
            rows = self._rows("SELECT id, holder, destination, at, outcome FROM outbound WHERE holder = ? ORDER BY id",
                              first=(who,))
        return [dict(zip(("id", "holder", "destination", "at", "outcome"), row, strict=True)) for row in rows]

    def lost(self) -> bool:
        """Were records lost (the mark only the user's trust-records clears)? Not the same as records
        that can't be asked in this run, which a restart ends by itself."""
        return self.uncertain_marker.exists()

    def affected(self, policy: Policy) -> Affected:
        """Everything the active holds reach. Uncertain when holds can't be read, or when records were
        lost while a hold is active."""
        if policy.unavailable:
            return UNCERTAIN
        if not policy.digests and not policy.paths:
            return NONE  # no active hold: nothing to follow
        if self.uncertain_marker.exists():
            return UNCERTAIN
        if self._db is None:
            # Locked at start (another process, a full drive): nothing can be asked in this run, so the
            # answer is uncertain, but nothing was lost. Not the sticky marker, which only the user's
            # trust-records clears: a restart ends this by itself (Aura's review 3: safe, but noisy).
            return UNCERTAIN
        with self._lock:
            if not self._anchored():
                self._mark_uncertain("the record file doesn't fit the hold records")
                return UNCERTAIN
            try:
                version = self._rows("PRAGMA data_version")[0][0]  # moves when another connection commits
                key = (policy.revision, version, self._writes)
                if self._cache is not None and self._cache[0] == key:
                    return self._cache[1]
                found = self._follow(policy)
            except sqlite3.Error:
                return UNCERTAIN
            self._cache = (key, found)
            return found

    def _follow(self, policy: Policy) -> Affected:
        """A holder is affected from the moment it first took held content (or something made from it);
        only what it wrote from then on is a descendant, so work it finished earlier is shown to be
        separate. "From then on" goes by the records' sequence numbers. A linked holder (a saved chat, a
        plan) is affected whole."""
        since, digests = self._trace(policy)
        return Affected(frozenset(since), frozenset(digests))

    def _trace(self, policy: Policy) -> tuple[dict[str, int], set[str]]:
        since: dict[str, int] = {}  # holder -> from when
        digests: set[str] = set()
        pending: dict[str, int] = {}

        def reach(who: str, at: int) -> None:
            if at < since.get(who, at + 1) and at < pending.get(who, at + 1):
                pending[who] = at

        # Whoever was given the held bytes or read the held path, and whoever wrote them: a conversation
        # that wrote a file the user then flags carries that content too (code review, 2026-12-22).
        for sql, values in (("SELECT holder, MIN(seq) FROM edges WHERE digest IN ({}) GROUP BY holder", policy.digests),
                            ("SELECT holder, MIN(seq) FROM edges WHERE path IN ({}) GROUP BY holder", policy.paths)):
            for who, at in self._rows(sql, values):
                reach(who, at)
        while pending:  # a holder comes back only with an earlier time, and times are finite: a cycle ends
            batch, pending = pending, {}
            since.update(batch)
            for (child,) in self._rows("SELECT child FROM links WHERE parent IN ({})", batch):
                reach(child, 0)
            written = {digest for who, digest, at in self._rows(
                "SELECT holder, digest, seq FROM edges WHERE kind = 'out' AND holder IN ({})", batch) if at >= since[who]} - digests
            digests |= written
            for who, at in self._rows("SELECT holder, MIN(seq) FROM edges WHERE kind = 'in' AND digest IN ({}) GROUP BY holder", written):
                reach(who, at)
        return since, digests

    def report(self, policy: Policy) -> dict[str, Any] | None:
        """For the user's own case card (Security T6): what these holds reach, in the records' own
        terms. {"holders": names, "outputs": the path keys of what they wrote from then on, "sends":
        (destination, outcome, count) for every send they made}. Every send of an affected holder is
        listed, whenever it was made: the ledger has no sequence number to place it by, and "may have
        carried it" is the safe reading. None when the records are uncertain or can't be asked. Not
        cached: it must not displace the answer the hot path keeps."""
        if policy.unavailable or self.uncertain_marker.exists() or self._db is None:
            return None
        with self._lock:
            if not self._anchored():
                self._mark_uncertain("the record file doesn't fit the hold records")
                return None
            try:
                since, _ = self._trace(policy)
                outputs = {path for who, path, at in self._rows(
                    "SELECT holder, path, seq FROM edges WHERE kind = 'out' AND holder IN ({})", since) if path and at >= since[who]}
                sends = self._rows("SELECT destination, outcome, COUNT(*) FROM outbound WHERE holder IN ({}) "
                                   "GROUP BY destination, outcome ORDER BY destination, outcome", since)
            except sqlite3.Error:
                return None
        return {"holders": sorted(since), "outputs": outputs, "sends": [tuple(row) for row in sends]}

    def earliest_use(self, policy: Policy) -> int | None:
        """When the held bytes or the held paths were first given to or written by anyone, as far as the
        records that are left show (wall time in nanoseconds), or None when they show none. For decision
        6's line. Raises OSError when the records can't be asked: that is not "no earlier use"."""
        with self._lock:
            try:
                found = [row[0] for row in (*self._rows("SELECT MIN(at) FROM edges WHERE digest IN ({})", policy.digests),
                                            *self._rows("SELECT MIN(at) FROM edges WHERE path IN ({})", policy.paths))
                         if row[0] is not None]
            except sqlite3.Error as error:
                raise OSError(f"the lineage records couldn't be asked ({type(error).__name__})") from None
        return min(found) if found else None

    def unknown_history(self, who: str) -> bool:
        """Is `who`'s history not on record? On record means: begun under T4 with nothing in it, or made
        only from holders whose history is on record (a chat saved from such a conversation). A
        conversation from before T4 is not, whatever it has read since; nor is anything opened from a
        chat that isn't (the UNKNOWN link hands that on)."""
        with self._lock:
            try:
                reached, frontier = {UNKNOWN}, {UNKNOWN}
                while frontier:
                    frontier = {row[0] for row in self._rows("SELECT child FROM links WHERE parent IN ({})", frontier)} - reached
                    reached |= frontier
                seen: set[str] = set()

                def unknown(name: str) -> bool:
                    if name in reached:
                        return True
                    if self._rows("SELECT 1 FROM holders WHERE name = ? LIMIT 1", first=(name,)):
                        return False
                    if name in seen:  # a cycle: the other branches decide
                        return False
                    seen.add(name)
                    parents = [row[0] for row in self._rows("SELECT parent FROM links WHERE child = ?", first=(name,))]
                    return not parents or any(unknown(parent) for parent in parents)

                return unknown(who)
            except (sqlite3.Error, RecursionError):
                return True

    def blocks(self, who: str, policy: Policy, unknown_ok: bool = False) -> bool:
        """May nothing of `who` be reused under the active holds? A holder with no record at all (a chat
        or plan from before T4) has an unknown history: while any hold is active that counts as
        uncertain for reuse by a model (Aura's ruling, 2026-12-22). `unknown_ok`: only a known
        connection to held content counts, as when the user themselves looks at an old chat."""
        found = self.affected(policy)
        if found.uncertain or who in found.holders:
            return True
        return bool(policy.digests or policy.paths) and not unknown_ok and self.unknown_history(who)
