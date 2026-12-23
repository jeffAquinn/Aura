"""Security T5: stop once, and keep the stop effective (docs/security-containment-plan.md).

Synthetic data only. Each test names the finding of Aura's it answers (her eight findings on T5 to
T7, checked against the code on 2026-12-23)."""

from __future__ import annotations

from aura.state import StateStore


def traced(store: StateStore) -> list[str]:
    """Every statement the store runs from here on, in order."""
    seen: list[str] = []
    store._db.set_trace_callback(lambda statement: seen.append(" ".join(statement.split())))
    return seen


def synced(seen: list[str], change: str) -> bool:
    """Was the statement containing `change` committed with the WAL synced at the commit: FULL set
    before its transaction began, and the lighter setting put back after the commit? (The drive flush
    itself, fullfsync, is on for the whole life of the store: see the test that reads it.)"""
    def at(text: str, start: int = 0) -> int:
        return next((i for i, statement in enumerate(seen) if i >= start and text in statement), -1)
    full = at("PRAGMA synchronous = FULL")
    begin = at("BEGIN IMMEDIATE", max(full, 0))
    changed = at(change, max(begin, 0))
    commit = at("COMMIT", max(changed, 0))
    back = at("PRAGMA synchronous = NORMAL", max(commit, 0))
    return -1 < full < begin < changed < commit < back


def settings(store: StateStore) -> tuple[int, int]:
    """(synchronous, fullfsync) as the connection has them now: 2 is FULL, 1 is NORMAL."""
    return (store._db.execute("PRAGMA synchronous").fetchone()[0], store._db.execute("PRAGMA fullfsync").fetchone()[0])


def a_card(store: StateStore, approval_id: str = "a-1", conversation: str = "c-1", turn: str = "t-1") -> None:
    # A new card supersedes an unanswered one of the same conversation, so each test card has its own.
    store.add_approval(approval_id, turn, conversation, "i-" + approval_id, "d" * 64, [], "sig")


def test_a_stop_a_claim_and_a_void_are_on_the_disk_before_they_are_acknowledged(tmp_path):
    # Finding 8: state.sqlite runs in WAL mode with synchronous = NORMAL, which syncs only at a
    # checkpoint. After a power cut a commit can roll back: a Stop is forgotten, or a claimed approval
    # reads "pending" again and its card comes back for an action that already ran.
    store = StateStore(tmp_path / "state.sqlite")
    store.begin_turn("t-1", "chat", "mac", "c-1")
    a_card(store, "a-1", "c-1")
    a_card(store, "a-2", "c-2")
    seen = traced(store)
    assert store.request_cancel("t-1") and synced(seen, "UPDATE turns SET cancel_requested")
    seen.clear()
    assert store.claim_approval("a-1") and synced(seen, "UPDATE approvals SET state = 'submitted'")
    seen.clear()
    store.settle_approval("a-1", "done")
    assert synced(seen, "UPDATE approvals SET state = 'done'")
    seen.clear()
    assert store.stale_approvals("c-2", "a hold reaches this conversation") == 1 and synced(seen, "UPDATE approvals SET state = 'stale'")
    # The lighter setting is back for everything else, which is written far more often. The drive
    # flush stays on: a later checkpoint copies these commits into the database file, and must be
    # as safe as they were.
    assert settings(store) == (1, 1)
    with store.durable_tx():
        assert settings(store) == (2, 1)
    import pytest
    with pytest.raises(RuntimeError), store.durable_tx():
        raise RuntimeError("the change failed")
    assert settings(store) == (1, 1)  # also after a failure, with nothing left open
    seen.clear()
    store.begin_turn("t-2", "chat", "mac", "c-1")
    assert not any("synchronous = FULL" in statement for statement in seen)


def test_the_durable_writes_work_without_a_file_and_leave_no_transaction_open(tmp_path):
    memory = StateStore(None)  # tests and the terminal's scratch runs: nothing to sync, same answers
    memory.begin_turn("t-1", "chat", "mac", "c-1")
    a_card(memory)
    assert memory.request_cancel("t-1") and memory.claim_approval("a-1") and not memory.claim_approval("a-1")
    store = StateStore(tmp_path / "state.sqlite")
    assert not store.request_cancel("t-none") and not store.claim_approval("a-none")  # nothing matched: still closed cleanly
    store.begin_turn("t-1", "chat", "mac", "c-1")  # would fail inside an open transaction


# ── T5-2: a stop is a record, saved before anything is signalled ────────────────────────────
# Finding 1: a build's, a task's and a session's stop were events in memory, lost at a restart.
# Finding 2: the stop and the approvals it voids are decided in one transaction.


def test_stopping_a_conversation_flags_its_turn_and_voids_its_cards_in_one_durable_step(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    store.begin_turn("t-1", "chat", "mac", "c-1")
    store.begin_turn("t-9", "chat", "mac", "c-other")
    a_card(store, "a-1", "c-1")
    a_card(store, "a-9", "c-other", "t-9")
    seen = traced(store)
    done = store.stop("thread:c-1", "a hold reaches this conversation")
    assert done == {"new": True, "turns": ["t-1"], "approvals": 1}
    assert synced(seen, "INSERT OR IGNORE INTO stops")  # one transaction, on the disk before it returns
    assert seen.count("BEGIN IMMEDIATE") == 1
    assert store.contained("t-1") and store.approval("a-1")["state"] == "stale"
    assert not store.stopped_by_user("c-1")  # a hold's stop is not the user's own Stop
    assert not store.claim_approval("a-1")  # Approve after the stop: the card is void
    assert not store.contained("t-9") and store.claim_approval("a-9")  # other work is untouched
    assert store.stop_of("thread:c-1")["state"] == "requested"


def test_a_stop_is_kept_once_settled_once_and_survives_a_restart(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    first = store.stop("build:b-0000beef", "a hold reaches what it was given")
    again = store.stop("build:b-0000beef", "asked again")
    assert first["new"] and not again["new"]  # idempotent: the first record stands
    assert store.stop_of("build:b-0000beef")["reason"] == "a hold reaches what it was given"
    assert store.stop_of("job:v-0000beef") is None
    store.settle_stop("build:b-0000beef", "confirmed")
    import pytest
    with pytest.raises(ValueError):
        store.settle_stop("build:b-0000beef", "resumed")  # a stop is never lifted
    assert not store.settle_stop("build:b-0000beef", "uncertain")  # nor does a confirmed one go back
    assert store.stop_of("build:b-0000beef")["state"] == "confirmed"
    with pytest.raises(ValueError):
        store.stop("thread:", "no name")
    store.stop("neo:h-0000beef", "its copy holds the flagged file")
    store.settle_stop("neo:h-0000beef", "uncertain")  # the engine couldn't be confirmed stopped: it stays visible
    store.close()
    reopened = StateStore(tmp_path / "state.sqlite")
    assert reopened.stop_of("build:b-0000beef")["state"] == "confirmed"
    assert [(s["holder"], s["state"]) for s in reopened.stops(["requested", "uncertain"])] == [("neo:h-0000beef", "uncertain")]
    assert reopened.stops([]) == [] and [s["holder"] for s in reopened.stops("confirmed")] == ["build:b-0000beef"]
    assert len(reopened.stops()) == 2
    assert reopened.settle_stop("neo:h-0000beef", "confirmed")  # an uncertain stop can still be confirmed


def test_when_approve_wins_the_turn_is_still_flagged_for_its_last_step(tmp_path):
    # The other order of the race: the claim came first, so the card can't be voided. The turn is
    # flagged in the same transaction as the stop, which every final dispatch asks about (T5-4).
    store = StateStore(tmp_path / "state.sqlite")
    store.begin_turn("t-1", "chat", "mac", "c-1")
    a_card(store, "a-1", "c-1")
    assert store.claim_approval("a-1")
    done = store.stop("thread:c-1", "a hold reaches this conversation")
    assert done["approvals"] == 0 and done["turns"] == ["t-1"]
    assert store.approval("a-1")["state"] == "submitted" and store.contained("t-1")


def test_the_users_stop_and_a_holds_stop_are_kept_apart_whichever_came_first(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    store.begin_turn("t-1", "chat", "mac", "c-1")
    assert store.request_cancel("t-1")  # the user pressed Stop
    store.stop("thread:c-1", "a hold reaches this conversation")
    assert store.stopped_by_user("c-1") and store.contained("t-1")
    store.begin_turn("t-2", "chat", "mac", "c-2")
    store.stop("thread:c-2", "a hold reaches this conversation")
    assert store.request_cancel("t-2")  # the other order
    assert store.stopped_by_user("c-2") and store.contained("t-2")


def test_a_card_the_stopped_turn_raises_afterwards_is_void_and_a_later_turns_card_is_not(tmp_path):
    # The stop voids the cards there are. A turn in flight can still register one after it: void from
    # the start, and never claimable. Work begun later (after a release) is new work.
    store = StateStore(tmp_path / "state.sqlite")
    store.begin_turn("t-1", "chat", "mac", "c-1")
    store.stop("thread:c-1", "a hold reaches this conversation")
    a_card(store, "a-late", "c-1")
    assert store.approval("a-late")["state"] == "stale" and not store.claim_approval("a-late")
    store.finish_turn("t-1", "cancelled")
    store.begin_turn("t-2", "chat", "mac", "c-1")
    store.add_approval("a-new", "t-2", "c-1", "i-new", "d" * 64, [], "sig")
    assert not store.contained("t-2") and store.claim_approval("a-new")
    # and a card whose turn is stopped after it was shown can't be claimed, even if a void missed it
    store.begin_turn("t-3", "chat", "mac", "c-3")
    store.add_approval("a-3", "t-3", "c-3", "i-3", "d" * 64, [], "sig")
    store._db.execute("UPDATE turns SET cancel_requested = 2 WHERE id = 't-3'")
    assert store.approval("a-3")["state"] == "pending" and not store.claim_approval("a-3")


def test_yesterdays_database_gains_the_stops_and_keeps_what_it_had(tmp_path, monkeypatch):
    import sqlite3

    from aura import state as state_module
    path = tmp_path / "state.sqlite"
    old = sqlite3.connect(path, isolation_level=None)
    old.execute("PRAGMA journal_mode = WAL")
    for version in (1, 2):
        for statement in state_module.MIGRATIONS[version]:
            old.execute(statement)
    old.execute("PRAGMA user_version = 2")
    old.execute("INSERT INTO turns (id, kind, origin, conversation, state, cancel_requested, started) "
                "VALUES ('t-old', 'chat', 'mac', 'c-1', 'finished', 1, '2026-12-22T10:00:00+00:00')")
    old.close()
    store = StateStore(path)
    assert store.version == state_module.SCHEMA_VERSION and store.stopped_by_user("c-1") and store.stops() == []
    # The app's server and a terminal can open the file at once after the upgrade: an opener that read
    # the old version before the other finished must not run the step again.
    monkeypatch.setattr(StateStore, "version", property(lambda self: 2))
    late = StateStore(path)
    monkeypatch.undo()
    assert late.version == state_module.SCHEMA_VERSION and late.stops() == []
