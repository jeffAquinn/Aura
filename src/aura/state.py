"""Aura's runtime state: a small SQLite database in Aura's data folder (state.sqlite).

What it keeps, so a restart loses nothing silently:
- turns: every chat turn, approval continuation and Slack turn, with its lifecycle state;
- approvals: each approval Aura asked for, bound to its turn, conversation, tools and argument
  digest, and whether it was answered (so a retry can never run an action twice);
- records: Developer builds and vault tasks, saved before work starts and after every transition;
- events: bounded feeds of status lines (a build's live progress);
- meta: small values (the current conversation of each Aura, the last failure).

What it never keeps: secrets, tokens, or full tool payloads (file contents, diffs, mail). Records
hold metadata only; anything long is cut with an explicit marker.

WAL mode (readers never block the writer), a busy timeout, schema versioning with forward-only
migrations, and state transitions that are atomic compare-and-set updates.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 3
FEED_KEEP = 300  # status lines kept per feed
RECORDS_KEEP = 100  # finished records kept per kind
TEXT_CAP = 2_000  # characters of any one stored text field

MIGRATIONS: dict[int, list[str]] = {
    1: [
        """CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
        """CREATE TABLE turns (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, origin TEXT NOT NULL, conversation TEXT NOT NULL,
            state TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0, tools INTEGER NOT NULL DEFAULT 0,
            chars INTEGER NOT NULL DEFAULT 0, error TEXT, started TEXT NOT NULL, finished TEXT)""",
        """CREATE INDEX turns_by_state ON turns (state)""",
        """CREATE TABLE approvals (
            id TEXT PRIMARY KEY, turn_id TEXT, conversation TEXT NOT NULL, interrupt_id TEXT NOT NULL,
            digest TEXT NOT NULL, tools TEXT NOT NULL, signature TEXT NOT NULL, state TEXT NOT NULL,
            reason TEXT, created TEXT NOT NULL, decided TEXT)""",
        """CREATE INDEX approvals_by_interrupt ON approvals (interrupt_id)""",
        """CREATE TABLE records (
            kind TEXT NOT NULL, id TEXT NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL, updated TEXT NOT NULL,
            PRIMARY KEY (kind, id))""",
        """CREATE TABLE events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, ref TEXT NOT NULL, ts TEXT NOT NULL,
            text TEXT NOT NULL)""",
        """CREATE INDEX events_by_ref ON events (scope, ref, seq)""",
    ],
    # The Unified Command Stream (docs/unified-command-stream.md): where a card's turn began, and
    # where its reply goes (a Slack channel and thread, as JSON), so the rule "Slack answers only
    # Slack's cards" and the reply's destination both survive a restart.
    2: [
        """ALTER TABLE approvals ADD COLUMN origin TEXT NOT NULL DEFAULT 'mac'""",
        """ALTER TABLE approvals ADD COLUMN reply_to TEXT""",
    ],
    # Security T5 (docs/security-containment-plan.md): a stop is a record, kept for good. `holder` is
    # the work's name in the lineage records (thread:<id>, job:v-<id>, build:b-<id>, neo:h-<id>,
    # plan:p-<id>). requested: saved before anything is signalled. confirmed: the work is known to
    # have ended. uncertain: it couldn't be confirmed, and says so until someone looks.
    3: [
        """CREATE TABLE stops (
            holder TEXT PRIMARY KEY, state TEXT NOT NULL, reason TEXT NOT NULL, requested TEXT NOT NULL,
            settled TEXT)""",
        """CREATE INDEX stops_by_state ON stops (state)""",
    ],
}

STOP_STATES = ("requested", "confirmed", "uncertain")
# turns.cancel_requested holds both kinds of stop, as bits: the user's own Stop and a stop made by a
# hold. Either may come first, and neither erases the other.
USER_STOP, CONTAINED = 1, 2
HOLDER_NAME = re.compile(r"[a-z_]{1,24}:[^\x00-\x1f]{1,200}")  # as aura.lineage names a holder


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def cap(text: str | None, limit: int = TEXT_CAP) -> str | None:
    """Shorten with an explicit marker, never silently."""
    if text is None or len(text) <= limit:
        return text
    return text[:limit] + f"… [cut: {len(text) - limit} more characters]"


class StateError(RuntimeError):
    pass


class StateStore:
    """One connection, serialized by a lock: Aura's server threads share it. `path` None keeps the
    state in memory (tests, and a Developer built without a store)."""

    def __init__(self, path: Path | None):
        self.path = path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False,
                                   isolation_level=None, timeout=10)  # fmt: skip
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA busy_timeout = 10000")
        if path is not None:
            mode = self._db.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise StateError(f"couldn't switch {path.name} to WAL mode (got {mode})")
            self._db.execute("PRAGMA synchronous = NORMAL")  # durable at every checkpoint in WAL mode
            # On macOS a plain fsync leaves the data in the drive's cache. With this, every sync SQLite
            # makes (a checkpoint, a FULL commit) asks the drive to flush. Left on for good: a durable
            # commit is later copied into the database file by a checkpoint, and that copy must be as
            # safe as the commit was (code review, 2026-12-23). A NORMAL commit makes no sync at all.
            self._db.execute("PRAGMA fullfsync = ON")
        self._migrate()

    # ── plumbing ────────────────────────────────────────────────────────────────────────────

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One atomic transaction (BEGIN IMMEDIATE: it takes the write lock up front)."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    @contextmanager
    def durable_tx(self) -> Iterator[sqlite3.Connection]:
        """One transaction that is on the disk itself before it returns (Security T5, Aura's finding 8).

        The rest of this store runs with synchronous = NORMAL, which in WAL mode syncs only at a
        checkpoint: after a power cut or a kernel crash a committed change can roll back. That is
        acceptable for a feed line and not for a stop, a claimed approval or a voided one. A Stop that
        rolls back is forgotten, and a claim that rolls back reads "pending" again, so the card of an
        action that already ran would be shown once more. For these few writes the WAL is synced at
        the commit (FULL), which with fullfsync (set when the store opens) flushes the drive; the
        lighter setting is put back afterwards. The setting can't change inside a transaction, so it is set around it."""
        with self._lock:
            synced = self.path is not None  # nothing to sync for a store kept in memory
            try:
                if synced:
                    self._db.execute("PRAGMA synchronous = FULL")
                with self.tx() as db:
                    yield db
            finally:
                if synced:
                    self._db.execute("PRAGMA synchronous = NORMAL")

    def _query(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    @property
    def version(self) -> int:
        return int(self._query("PRAGMA user_version")[0][0])

    def _migrate(self) -> None:
        current = self.version
        if current > SCHEMA_VERSION:
            raise StateError(f"state.sqlite is from a newer Aura (schema {current}; this Aura knows {SCHEMA_VERSION})")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            with self.tx() as db:
                # Asked again under the write lock: the app's server and a terminal can open the same
                # file at once after an upgrade, and the second must not run the step twice.
                if int(db.execute("PRAGMA user_version").fetchone()[0]) >= version:
                    continue
                for statement in MIGRATIONS[version]:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {version}")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ── meta ────────────────────────────────────────────────────────────────────────────────

    def get_meta(self, key: str) -> str | None:
        rows = self._query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str | None) -> None:
        with self.tx() as db:
            if value is None:
                db.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                db.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                           (key, value))  # fmt: skip

    # ── turns ───────────────────────────────────────────────────────────────────────────────

    def begin_turn(self, turn_id: str, kind: str, origin: str, conversation: str) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO turns (id, kind, origin, conversation, state, started) VALUES (?, ?, ?, ?, 'running', ?)",
                       (turn_id, kind, origin, conversation, now()))  # fmt: skip

    def request_cancel(self, turn_id: str) -> bool:
        with self.durable_tx() as db:
            return db.execute("UPDATE turns SET cancel_requested = cancel_requested | ? WHERE id = ? AND state = 'running'",
                              (USER_STOP, turn_id)).rowcount == 1  # fmt: skip

    def finish_turn(self, turn_id: str, state: str, tools: int = 0, chars: int = 0, error: str | None = None) -> bool:
        """running → state, once (a second finish is a no-op and returns False)."""
        with self.tx() as db:
            return db.execute("UPDATE turns SET state = ?, tools = ?, chars = ?, error = ?, finished = ? "
                              "WHERE id = ? AND state = 'running'",
                              (state, tools, chars, cap(error, 500), now(), turn_id)).rowcount == 1  # fmt: skip

    def turn(self, turn_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM turns WHERE id = ?", (turn_id,))
        return dict(rows[0]) if rows else None

    def stopped_by_user(self, conversation: str) -> bool:
        """Did the user press Stop in this conversation's last turn? (Only Stop asks for a cancel here: a turn
        whose app went away doesn't. A refused turn never ran.)"""
        rows = self._query("SELECT cancel_requested FROM turns WHERE conversation = ? AND state != 'refused' "
                           "ORDER BY rowid DESC LIMIT 1", (conversation,))  # fmt: skip
        return bool(rows and rows[0]["cancel_requested"] & USER_STOP)  # a hold's stop (T5) is another bit

    def conversation_contained(self, conversation: str) -> bool:
        """Is a turn of this conversation that is still running stopped by a hold? (A turn begun later
        is new work: it carries no flag.)"""
        return bool(self._query("SELECT 1 FROM turns WHERE conversation = ? AND state = 'running' AND cancel_requested & ? "
                                "LIMIT 1", (conversation, CONTAINED)))  # fmt: skip

    def stopped_by_hold(self, conversation: str) -> bool:
        """Was this conversation's last turn stopped by a hold? Asked at start, before a card of it is
        shown again (Security T5-6)."""
        rows = self._query("SELECT cancel_requested FROM turns WHERE conversation = ? AND state != 'refused' "
                           "ORDER BY rowid DESC LIMIT 1", (conversation,))  # fmt: skip
        return bool(rows and rows[0]["cancel_requested"] & CONTAINED)

    def pending_conversations(self) -> list[str]:
        """The conversations with a card still waiting for an answer."""
        return [row["conversation"] for row in self._query("SELECT DISTINCT conversation FROM approvals WHERE state = 'pending'")]

    def contained(self, turn_id: str | None) -> bool:
        """Was this turn stopped by a hold? Asked at each of its last steps (Security T5)."""
        rows = self._query("SELECT cancel_requested FROM turns WHERE id = ?", (turn_id,)) if turn_id else []
        return bool(rows and rows[0]["cancel_requested"] & CONTAINED)

    # ── stops (Security T5) ─────────────────────────────────────────────────────────────────

    def stop(self, holder: str, reason: str) -> dict[str, Any]:
        """Record that `holder`'s work is stopped, before anything is signalled. One durable transaction.
        The first record stands: asking again changes nothing ("new" is False). For a conversation
        ("thread:<id>") the same transaction flags its running turns and voids its unanswered cards,
        so an Approve and the stop can't both win: whichever commits first decides, and a turn whose
        card was already claimed is still flagged for its last step (Aura's findings 1 and 2).
        Returns what it did: {"new", "turns", "approvals"}."""
        if not HOLDER_NAME.fullmatch(holder):
            raise ValueError("not a holder name")
        with self.durable_tx() as db:
            new = db.execute("INSERT OR IGNORE INTO stops (holder, state, reason, requested) VALUES (?, 'requested', ?, ?)",
                             (holder, cap(reason, 500) or "stopped", now())).rowcount == 1  # fmt: skip
            turns: list[str] = []
            voided = 0
            if holder.startswith("thread:"):
                conversation = holder.removeprefix("thread:")
                turns = [row["id"] for row in db.execute("SELECT id FROM turns WHERE conversation = ? AND state = 'running'",
                                                         (conversation,))]  # fmt: skip
                db.execute("UPDATE turns SET cancel_requested = cancel_requested | ? WHERE conversation = ? AND state = 'running'",
                           (CONTAINED, conversation))
                voided = db.execute("UPDATE approvals SET state = 'stale', reason = ?, decided = ? "
                                    "WHERE conversation = ? AND state = 'pending'",
                                    (cap(reason, 500), now(), conversation)).rowcount  # fmt: skip
                if turns and not new:  # stopped before, and a turn is running again: not confirmed until it ends
                    db.execute("UPDATE stops SET state = 'requested', settled = NULL WHERE holder = ?", (holder,))
            return {"new": new, "turns": turns, "approvals": voided}

    def stop_of(self, holder: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM stops WHERE holder = ?", (holder,))
        return dict(rows[0]) if rows else None

    def settle_stop(self, holder: str, state: str) -> bool:
        """requested → confirmed (the work is known to have ended) or uncertain (it couldn't be confirmed).
        An uncertain stop can still be confirmed later. Nothing lifts a stop."""
        if state not in ("confirmed", "uncertain"):
            raise ValueError("a stop is confirmed or uncertain, never lifted")
        with self.durable_tx() as db:
            return db.execute("UPDATE stops SET state = ?, settled = ? WHERE holder = ? AND state != 'confirmed'",
                              (state, now(), holder)).rowcount == 1  # fmt: skip

    def stops(self, states: Iterable[str] | str | None = None) -> list[dict[str, Any]]:
        """Every stop on record, the oldest first; with `states`, only those."""
        asked = STOP_STATES if states is None else [states] if isinstance(states, str) else list(states)
        wanted = [s for s in asked if s in STOP_STATES]
        if not wanted:
            return []
        marks = ",".join("?" * len(wanted))
        return [dict(row) for row in self._query(f"SELECT * FROM stops WHERE state IN ({marks}) ORDER BY requested, holder", wanted)]

    def interrupt_unfinished_turns(self) -> int:
        """At startup: a turn still 'running' was cut off by the restart."""
        with self.tx() as db:
            n = db.execute("UPDATE turns SET state = 'interrupted', finished = ?, error = 'Aura restarted during this turn.' "
                           "WHERE state = 'running'", (now(),)).rowcount  # fmt: skip
            # Bounded: keep the latest turns only.
            db.execute("DELETE FROM turns WHERE id NOT IN (SELECT id FROM turns ORDER BY started DESC LIMIT 500)")
            return n

    # ── approvals ───────────────────────────────────────────────────────────────────────────

    def add_approval(self, approval_id: str, turn_id: str | None, conversation: str, interrupt_id: str, digest: str,
                     tools: list[str], signature: str, origin: str = "mac",
                     reply_to: dict[str, Any] | None = None) -> None:  # fmt: skip
        with self.tx() as db:
            # An earlier approval of this conversation that was never answered is superseded.
            db.execute("UPDATE approvals SET state = 'stale', reason = 'superseded', decided = ? "
                       "WHERE conversation = ? AND state = 'pending'", (now(), conversation))  # fmt: skip
            # T5: a card raised by a turn a hold has already stopped is void from the start. The stop
            # voided the cards there were; this one came after, from the same stopped work.
            stopped = bool(turn_id) and db.execute("SELECT 1 FROM turns WHERE id = ? AND cancel_requested & ?",
                                                   (turn_id, CONTAINED)).fetchone() is not None  # fmt: skip
            db.execute("INSERT INTO approvals (id, turn_id, conversation, interrupt_id, digest, tools, signature, state, "
                       "reason, created, origin, reply_to) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (approval_id, turn_id, conversation, interrupt_id, digest, json.dumps(tools), signature,
                        "stale" if stopped else "pending", "its turn was stopped by a hold" if stopped else None, now(),
                        origin, json.dumps(reply_to) if reply_to else None))  # fmt: skip

    @staticmethod
    def _approval_row(row: sqlite3.Row) -> dict[str, Any]:
        record = dict(row)
        record["reply_to"] = json.loads(record["reply_to"]) if record.get("reply_to") else None
        return record

    def approval(self, approval_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM approvals WHERE id = ?", (approval_id,))
        return self._approval_row(rows[0]) if rows else None

    def approval_for(self, interrupt_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM approvals WHERE interrupt_id = ? ORDER BY created DESC LIMIT 1", (interrupt_id,))
        return self._approval_row(rows[0]) if rows else None

    def claim_approval(self, approval_id: str) -> bool:
        """pending → submitted, atomically: exactly one answer wins; a retry gets False."""
        with self.durable_tx() as db:
            # In the one statement that decides: never the card of a turn a hold has stopped (T5).
            return db.execute("UPDATE approvals SET state = 'submitted', decided = ? WHERE id = ? AND state = 'pending' "
                              "AND NOT EXISTS (SELECT 1 FROM turns WHERE turns.id = approvals.turn_id "
                              "AND turns.cancel_requested & ?)", (now(), approval_id, CONTAINED)).rowcount == 1  # fmt: skip

    def settle_approval(self, approval_id: str, state: str, reason: str | None = None) -> None:
        """submitted → done (the continuation finished), or any open state → stale (overtaken or
        cancelled), not_carried_out (answered, and the answer couldn't be acted on) or unrecoverable."""
        with self.durable_tx() as db:
            db.execute("UPDATE approvals SET state = ?, reason = COALESCE(?, reason), decided = COALESCE(decided, ?) "
                       "WHERE id = ? AND state IN ('pending', 'submitted')", (state, reason, now(), approval_id))  # fmt: skip

    def void_pending(self, approval_id: str, reason: str) -> bool:
        """pending → stale, and from pending only: a card nobody answered, dropped with the turn that
        raised it. One an answer has already claimed is left exactly as it is, and this says so (False):
        `settle_approval` would move that one too (Aura's ruling, 2026-12-26)."""
        with self.durable_tx() as db:
            return db.execute("UPDATE approvals SET state = 'stale', reason = ?, decided = ? WHERE id = ? AND state = 'pending'",
                              (reason, now(), approval_id)).rowcount == 1  # fmt: skip

    def stale_approvals(self, conversation: str, reason: str) -> int:
        with self.durable_tx() as db:
            return db.execute("UPDATE approvals SET state = 'stale', reason = ?, decided = ? "
                              "WHERE conversation = ? AND state = 'pending'", (reason, now(), conversation)).rowcount  # fmt: skip

    # ── records (builds, vault tasks) ───────────────────────────────────────────────────────

    def put_record(self, kind: str, record_id: str, state: str, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, default=str)
        with self.tx() as db:
            db.execute("INSERT INTO records (kind, id, state, data, updated) VALUES (?, ?, ?, ?, ?) "
                       "ON CONFLICT(kind, id) DO UPDATE SET state = excluded.state, data = excluded.data, "
                       "updated = excluded.updated", (kind, record_id, state, payload, now()))  # fmt: skip

    def transition(self, kind: str, record_id: str, from_states: Iterable[str], to_state: str) -> bool:
        """Compare-and-set: move a record to `to_state` only from one of `from_states`."""
        allowed = list(from_states)
        marks = ",".join("?" * len(allowed))
        with self.tx() as db:
            return db.execute(f"UPDATE records SET state = ?, updated = ? WHERE kind = ? AND id = ? AND state IN ({marks})",
                              (to_state, now(), kind, record_id, *allowed)).rowcount == 1  # fmt: skip

    def change_record(self, kind: str, record_id: str,
                      change: Callable[[str, dict[str, Any]], tuple[str, dict[str, Any]]]) -> tuple[str, dict[str, Any]]:
        """Read a record, change it and write it back in one transaction, so two writers can't erase
        each other's part of it. `change` is given (state, data) and returns what to store. When it
        raises, nothing is written and the error passes on. KeyError when there is no such record.

        `tx()` begins a transaction every time it is entered, so `record` and `put_record` can't be
        used inside one another: the read and the write here are plain SQL in a single `tx()`.
        `change` runs with the store's lock held: it must not read a file or wait on anything."""
        with self.tx() as db:
            row = db.execute("SELECT state, data FROM records WHERE kind = ? AND id = ?", (kind, record_id)).fetchone()
            if row is None:
                raise KeyError(record_id)
            state, data = change(row["state"], json.loads(row["data"]))
            db.execute("UPDATE records SET state = ?, data = ?, updated = ? WHERE kind = ? AND id = ?",
                       (state, json.dumps(data, ensure_ascii=False, default=str), now(), kind, record_id))
            return state, data

    def replace_record(self, kind: str, record_id: str, state: str, data: dict[str, Any], version: int) -> bool:
        """Compare-and-set on a whole record: write `data` (whose "version" is `version` + 1) only if
        the stored record is still at `version`. False if it changed meanwhile, or doesn't exist."""
        payload = json.dumps({**data, "version": version + 1}, ensure_ascii=False, default=str)
        with self.tx() as db:
            return db.execute("UPDATE records SET state = ?, data = ?, updated = ? WHERE kind = ? AND id = ? "
                              "AND json_extract(data, '$.version') = ?",
                              (state, payload, now(), kind, record_id, version)).rowcount == 1  # fmt: skip

    def record(self, kind: str, record_id: str) -> tuple[str, dict[str, Any]] | None:
        rows = self._query("SELECT state, data FROM records WHERE kind = ? AND id = ?", (kind, record_id))
        return (rows[0]["state"], json.loads(rows[0]["data"])) if rows else None

    def records(self, kind: str, states: Iterable[str] | None = None) -> list[tuple[str, str, dict[str, Any]]]:
        """(id, state, data), oldest first."""
        sql, args = "SELECT id, state, data FROM records WHERE kind = ?", [kind]
        if states is not None:
            wanted = list(states)
            sql += f" AND state IN ({','.join('?' * len(wanted))})"
            args += wanted
        return [(r["id"], r["state"], json.loads(r["data"])) for r in self._query(sql + " ORDER BY updated, id", args)]

    def delete_record(self, kind: str, record_id: str) -> None:
        with self.tx() as db:
            db.execute("DELETE FROM records WHERE kind = ? AND id = ?", (kind, record_id))
            db.execute("DELETE FROM events WHERE scope = ? AND ref = ?", (kind, record_id))

    def prune_records(self, kind: str, keep_states: Iterable[str], keep: int = RECORDS_KEEP) -> int:
        """Drop the oldest records of a kind beyond `keep`, never those in `keep_states`."""
        protected = list(keep_states)
        marks = ",".join("?" * len(protected)) or "''"
        with self.tx() as db:
            doomed = [r[0] for r in db.execute(
                f"SELECT id FROM records WHERE kind = ? AND state NOT IN ({marks}) ORDER BY updated DESC LIMIT -1 OFFSET ?",
                (kind, *protected, keep)).fetchall()]  # fmt: skip
            for record_id in doomed:
                db.execute("DELETE FROM records WHERE kind = ? AND id = ?", (kind, record_id))
                db.execute("DELETE FROM events WHERE scope = ? AND ref = ?", (kind, record_id))
            return len(doomed)

    # ── bounded event feeds ─────────────────────────────────────────────────────────────────

    def add_event(self, scope: str, ref: str, text: str, keep: int = FEED_KEEP) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO events (scope, ref, ts, text) VALUES (?, ?, ?, ?)", (scope, ref, now(), cap(text, 500)))
            db.execute("DELETE FROM events WHERE scope = ? AND ref = ? AND seq <= "
                       "(SELECT seq FROM events WHERE scope = ? AND ref = ? ORDER BY seq DESC LIMIT 1 OFFSET ?)",
                       (scope, ref, scope, ref, keep))  # fmt: skip

    def events(self, scope: str, ref: str) -> list[dict[str, str]]:
        return [{"t": r["ts"], "text": r["text"]}
                for r in self._query("SELECT ts, text FROM events WHERE scope = ? AND ref = ? ORDER BY seq", (scope, ref))]  # fmt: skip
