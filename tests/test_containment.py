"""Security T5: stop once, and keep the stop effective (docs/security-containment-plan.md).

Synthetic data only. Each test names the finding of Aura's it answers (her eight findings on T5 to
T7, checked against the code on 2026-12-23)."""

from __future__ import annotations

import pytest
from test_governor import EXAMPLE, env, offline_provenance, workshop_client  # noqa: F401 (fixtures)
from test_vault_tasks import vault_files  # noqa: F401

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


# ── T5-3: stop one piece of work by its name ────────────────────────────────────────────────
# Finding 3: nothing mapped a holder to what stops it. A vault task and a plan had no stop by id, a
# session only by its terminal. Finding 1: the record comes before the signal.


def contain(tmp_path, **workers):
    from types import SimpleNamespace

    from aura.containment import Containment
    store = StateStore(tmp_path / "state.sqlite")
    events: list[dict] = []
    found = Containment(store, SimpleNamespace(record=lambda event, **fields: events.append({"event": event, **fields})))
    for name, worker in workers.items():
        setattr(found, name, worker)
    return found, store, events


def test_a_stop_is_on_record_before_its_work_is_told_and_says_how_it_stands(tmp_path):
    from types import SimpleNamespace
    seen = []

    def stop_build(build_id):
        seen.append((build_id, found.stopped("build:" + build_id)))  # the record is there when the signal arrives
        return build_id == "b-0000beef"
    found, store, events = contain(tmp_path, developer=SimpleNamespace(stop_build=stop_build, stop_task=lambda task_id: False))
    told = found.stop_holder("build:b-0000beef", "a hold reaches what it was given")
    assert seen == [("b-0000beef", True)] and told["state"] == "requested" and told["new"]  # told: its own end confirms it
    found.ended("build:b-0000beef")
    assert store.stop_of("build:b-0000beef")["state"] == "confirmed"
    gone = found.stop_holder("build:b-00000000", "a hold reaches what it was given")
    assert gone["state"] == "confirmed" and gone["found"] == "none"  # nothing running: still on record, for a Retry to ask
    assert found.stopped("build:b-00000000") and not found.stopped("build:b-11111111")
    again = found.stop_holder("build:b-0000beef", "asked again")
    assert not again["new"] and len(seen) == 3  # harmless: the first record stands, and the work is told again
    # by kind, never by name; and once per change: asking again, with the stop standing as it stood, adds nothing
    assert [e["event"] for e in events] == ["containment_stop"] * 2 and "b-0000beef" not in str(events)


def test_work_that_cant_be_told_leaves_an_uncertain_stop_and_a_failed_record_signals_nothing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    told = []

    def breaks(task_id):
        told.append(task_id)
        raise RuntimeError("the worker went away")
    found, store, _ = contain(tmp_path, developer=SimpleNamespace(stop_task=breaks, stop_build=lambda build_id: False))
    assert found.stop_holder("job:v-0000beef", "a hold reaches it")["state"] == "uncertain"  # visible until someone looks

    def fails(holder, reason):
        raise OSError("the disk is full")
    monkeypatch.setattr(store, "stop", fails)
    import pytest
    with pytest.raises(OSError):
        found.stop_holder("job:v-11111111", "a hold reaches it")
    assert told == ["v-0000beef"]  # not saved, so not signalled


def test_each_kind_of_work_is_reached_by_its_own_name(tmp_path, settings):
    import threading
    from types import SimpleNamespace

    from test_plans import TOOLS, step

    from aura.audit import AuditLog
    from aura.developer.workflow import Developer
    from aura.lifecycle import Lifecycle
    from aura.plans import PlanStore, make
    from aura.tools.plans import stop_plan
    store = StateStore(tmp_path / "state.sqlite")
    # a conversation's turn
    cancelled = []
    lifecycle = Lifecycle(store, threading.Lock(), on_cancel=lambda: cancelled.append(True))
    turn = lifecycle.begin("chat", "mac", "c-1")
    assert not lifecycle.stop_conversation("c-other") and not turn.cancel.is_set()
    assert lifecycle.stop_conversation("c-1") and turn.cancel.is_set() and cancelled == [True]
    lifecycle.end(turn, "stopped")
    assert not lifecycle.stop_conversation("c-1")  # nothing running
    # a vault task and a build, each by its own id
    task = SimpleNamespace(id="v-0000beef", stop=threading.Event())
    build = SimpleNamespace(stage="developing", stop=threading.Event(), say=lambda text: None)
    waiting = SimpleNamespace(id="v-waiting", stop=threading.Event())
    stages = {"call-1": ("running", {}), "call-2": ("awaiting", {})}
    developer = SimpleNamespace(tasks={"call-1": task, "call-2": waiting}, state=SimpleNamespace(record=lambda kind, key: stages.get(key)),
                                builds={"b-0000beef": build, "b-done": SimpleNamespace(stage="ready")})
    assert Developer.stop_task(developer, "v-0000beef") and task.stop.is_set() and not Developer.stop_task(developer, "v-none")
    assert not Developer.stop_task(developer, "v-waiting") and waiting.stop.is_set()  # awaiting a decision: nothing is running
    assert Developer.stop_build(developer, "b-0000beef") and build.stop.is_set()
    assert not Developer.stop_build(developer, "b-done") and not Developer.stop_build(developer, "b-none")
    # a plan
    plans = PlanStore(store, AuditLog(tmp_path / "audit.jsonl"))
    plan = plans.create(make("Tidy the notes", [step("Search the vault", tool="search_vault", done_when="listed")], TOOLS))
    assert not stop_plan(plans, "p-none") and stop_plan(plans, plan.id) and plans.get(plan.id).stopped
    assert not stop_plan(plans, plan.id)  # already ended


def test_the_users_own_stop_is_saved_before_the_turn_is_told(tmp_path):
    import threading

    from aura.lifecycle import Lifecycle
    store = StateStore(tmp_path / "state.sqlite")
    lifecycle = Lifecycle(store, threading.Lock())
    turn = lifecycle.begin("chat", "mac", "c-1")
    order = []
    real = store.request_cancel

    def saved(turn_id):
        order.append(("saved", turn.cancel.is_set()))
        return real(turn_id)
    store.request_cancel = saved
    lifecycle.stop(turn.id, wait=0.0)
    assert order == [("saved", False)] and turn.cancel.is_set() and store.stopped_by_user("c-1")


@pytest.mark.usefixtures("editing_turns")
def test_a_live_session_is_stopped_by_its_own_id(settings):
    from test_lineage_jobs import neo
    agent, _aura, project = neo(settings)
    agent.start("terminal", "review", "Make the requested scoped change.", "codex", project)
    session = agent.sessions["terminal"].root.name
    assert not agent.stop_session("h-00000000") and "terminal" in agent.sessions
    assert agent.stop_session(session) and "terminal" not in agent.sessions
    assert not agent.stop_session(session)  # nothing live


# ── T5-4: the stop is asked again at every last step ────────────────────────────────────────
# Finding 2: the hold was asked before the claim, and Ship's last recheck asked about holds, not a
# stop. Now the lineage records ask at every step that needs a record: an input about to be given,
# an output about to be published, a send about to leave.


@pytest.fixture
def contained_aura(settings):
    from conftest import make_aura
    aura, _ = make_aura(settings)
    return aura, aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.containment, aura.toolbox.state


def test_a_stopped_job_reads_writes_and_sends_nothing_more(contained_aura):
    from aura import lineage as lin
    from aura.lineage import holder
    from aura.tools.vault import VaultError
    _, vault, records, containment, _ = contained_aura
    job, other = holder("job", "v-0000beef"), holder("job", "v-11111111")
    for who in (job, other):
        records.begin(who)
    (vault.root / "note.md").write_text("a note\n")
    with lin.acting_for(job):
        assert vault.read("note.md") == "a note\n"
    assert containment.stop_holder(job, "a hold reaches what it was given")["state"] == "confirmed"  # nothing running to tell
    (vault.root / "keep.md").write_text("to be kept\n")
    with lin.acting_for(job):
        with pytest.raises(VaultError, match="stopped"):
            vault.write("result.md", "what the job made\n")
        with pytest.raises(VaultError):
            vault.read("note.md")
        # The changes that need no record of their own are refused too (code review, 2026-12-23).
        with pytest.raises(VaultError, match="stopped"):
            vault.delete("keep.md")
        with pytest.raises(VaultError, match="stopped"):
            vault.make_folder("Made by a stopped job")
        with pytest.raises(VaultError, match="stopped"):
            vault.write_atomic("keep.md", b"", overwrite=True)
        with pytest.raises(VaultError, match="stopped"):
            vault.trash(["_scratch/x.md"])
        with pytest.raises(lin.Stopped):  # and it starts nothing under a new name, nor adds to a shared file
            records.passes(job, holder("job", "v-22222222"))
        with pytest.raises(lin.Stopped):
            records.added_to(holder("log", "outcomes"), vault.root / "Neo_Logs" / "outcomes.log", "a" * 64, by=job)
        made = []
        with pytest.raises(lin.Stopped), lin.sending(records, job, "engine:anthropic"):
            made.append("sent")
    assert (vault.root / "keep.md").read_text() == "to be kept\n" and not (vault.root / "Made by a stopped job").exists()
    assert made == [] and not (vault.root / "result.md").exists() and records.outbound_of(job) == []
    with lin.acting_for(other):  # other work is untouched
        vault.write("other.md", "another job's work\n")
        assert vault.read("note.md") == "a note\n"


def test_a_stopped_conversation_takes_no_further_step_and_its_next_turn_is_new_work(contained_aura):
    from aura import lineage as lin
    from aura.tools.vault import VaultError
    aura, vault, records, containment, state = contained_aura
    thread, conversation = aura._holder(), aura.thread_id
    records.begin(thread)
    state.begin_turn("t-1", "chat", "mac", conversation)
    assert not containment.stopped_now(thread)
    containment.stop_holder(thread, "a hold reaches this conversation")
    assert containment.stopped_now(thread)
    with lin.acting_for(thread), pytest.raises(VaultError, match="stopped"):
        vault.write("late.md", "written after the stop\n")
    state.finish_turn("t-1", "stopped")
    state.begin_turn("t-2", "chat", "mac", conversation)  # what the user starts later
    assert not containment.stopped_now(thread)
    with lin.acting_for(thread):
        vault.write("new.md", "new work\n")
    assert state.stop_of(thread) is not None  # the record of the stop stays


def test_a_turns_end_confirms_its_conversations_stop(tmp_path):
    import threading

    from aura.lifecycle import Lifecycle
    store = StateStore(tmp_path / "state.sqlite")
    lifecycle = Lifecycle(store, threading.Lock())
    turn = lifecycle.begin("chat", "mac", "c-1")
    store.stop("thread:c-1", "a hold reaches this conversation")
    assert store.stop_of("thread:c-1")["state"] == "requested"
    lifecycle.end(turn)
    assert store.stop_of("thread:c-1")["state"] == "confirmed"
    other = lifecycle.begin("chat", "mac", "c-2")
    lifecycle.end(other)
    assert store.stop_of("thread:c-2") is None  # an ordinary turn leaves no stop behind


def test_a_stopped_sessions_ship_and_a_stopped_builds_deploy_are_refused(contained_aura):
    from types import SimpleNamespace

    from aura.governor.workshop import Workshop, WorkshopError
    from aura.hol_agent import HolAgent
    from aura.lineage import holder
    aura, vault, records, containment, _ = contained_aura
    session = "h-0000beef"
    records.begin(holder("neo", session))
    assert not HolAgent._session_held(vault, session)
    containment.stop_holder(holder("neo", session), "its copy holds the flagged file")
    assert HolAgent._session_held(vault, session)  # with no hold active: a stop is never lifted
    containment.stop_holder(holder("build", "b-0000beef"), "a hold reaches what it was given")
    workshop = aura.toolbox.workshop
    task = SimpleNamespace(id="w-1", stage="awaiting", kind="skill", skill="pdf_text", worktree=vault.root,
                           report=SimpleNamespace(blocked=False), origin={"build": "b-0000beef"})
    workshop.tasks["w-1"] = task
    with pytest.raises(WorkshopError, match="stopped"):
        Workshop.decide(workshop, "w-1", approve=True)
    assert task.stage == "awaiting"  # nothing installed; rejecting stays possible


def test_when_the_stops_cant_be_read_nothing_goes_on(contained_aura):
    aura, _, _, containment, state = contained_aura
    state.close()
    assert containment.stopped_now("job:v-0000beef") and containment.stopped_now(aura._holder())


# ── from the code review of T5-3 and T5-4 (2026-12-23) ──────────────────────────────────────


def test_only_work_in_flight_can_be_stopped(tmp_path):
    # A stop is never lifted. On a name that isn't a piece of work it would close that name for good:
    # Neo's every later read through the app, or the user's own edit of a concept.
    found, store, _ = contain(tmp_path)
    for name in ("neo:app", "concept:CL-001", "concept_copy:CL-001", "chat:c-1", "log:outcomes", "resolution:files", "unknown:history"):
        with pytest.raises(ValueError):
            found.stop_holder(name, "a hold reaches it")
    assert store.stops() == []
    assert found.stop_holder("neo:h-0000beef", "its copy holds the flagged file")["state"] == "confirmed"


def test_a_stopped_turns_remaining_tool_calls_dont_run(tmp_path):
    from types import SimpleNamespace

    from aura.middleware import LineageMiddleware
    stopped = {"now": False}
    records = SimpleNamespace(stopped=lambda who: stopped["now"])
    middleware = LineageMiddleware(lambda: "thread:c-1", sends=lambda: (records, None))
    request = SimpleNamespace(tool_call={"id": "call-1", "name": "ask_developer", "args": {}})
    ran = []
    assert middleware.wrap_tool_call(request, lambda r: ran.append(r) or "done") == "done"
    stopped["now"] = True
    refused = middleware.wrap_tool_call(request, lambda r: ran.append(r) or "done")
    assert len(ran) == 1 and "stopped" in refused.content and refused.status == "error"


def test_a_stopped_job_proposal_is_never_partly_applied(settings, vault_files, monkeypatch):  # noqa: F811
    # Creates and modifies were refused by the record; deletions and emptied files were applied.
    from conftest import call, tool_turn
    from langchain_core.messages import AIMessage
    from test_lineage_jobs import job_of
    from test_vault_tasks import TASK, FakeVaultContainer, aura_with, run, tidy
    aura, _ = aura_with(settings, FakeVaultContainer(tidy), tool_turn(call("ask_developer", task=TASK, engine="Claude Code")),
                        AIMessage("Done."))
    import aura.developer.workflow as workflow_module
    applying, real_apply = [], workflow_module.vt.apply
    monkeypatch.setattr(workflow_module.vt, "apply", lambda *args, **kwargs: applying.append(1) or real_apply(*args, **kwargs))
    vault = aura.toolbox.vault
    before = {p.relative_to(vault.root).as_posix(): p.read_bytes() for p in vault.root.rglob("*") if p.is_file()}
    run(aura.stream("Have Claude Code file my forms note."))
    _, per_file = run(aura.resume([True]))
    assert per_file is not None and aura.toolbox.developer.tasks
    job = job_of(aura)
    assert aura.toolbox.containment.stop_holder(job, "a hold reaches what it was given")["state"] == "confirmed"
    run(aura.resume([True] * len(per_file.actions)))
    after = {p.relative_to(vault.root).as_posix(): p.read_bytes() for p in vault.root.rglob("*") if p.is_file()}
    changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name) and not name.startswith(("Chats/", "Capabilities"))}
    assert changed == set()  # nothing of it landed: not the new files, and not its deletions either
    assert applying == []  # refused as one, before the first change was tried


def test_trinitys_run_ends_with_her_session(settings):
    import threading

    from test_trinity_agent import TrinityAgent, live_neo

    from aura.developer.container import RunOutcome
    developer, hol_agent, audit = live_neo(settings)
    session = hol_agent.sessions["terminal"]
    watched = []

    def run(engine, workspace, run_dir, prompt, budget, timeout, on_event, stop, **kwargs):
        watched.append(stop)
        return RunOutcome(exit_code=0, ok=True, result="Reviewed.")
    developer.container.run = run
    cancel = threading.Event()
    list(TrinityAgent(developer, hol_agent, audit).turn("Review it.", "codex", cancel))
    assert watched and not watched[0].is_set()
    session.stop.set()  # the session is stopped: her engine's run sees it
    assert watched[0].is_set()


def test_stop_states_say_what_is_so(tmp_path):
    import threading
    from types import SimpleNamespace

    from test_plans import TOOLS, step

    from aura.audit import AuditLog
    from aura.developer.workflow import Developer
    from aura.lifecycle import Lifecycle
    from aura.plans import PlanStore, make
    store = StateStore(tmp_path / "state.sqlite")
    lifecycle = Lifecycle(store, threading.Lock())
    plans = PlanStore(store, AuditLog(tmp_path / "audit.jsonl"), copy_dir=tmp_path / "vault" / "_scratch" / "Plans")
    found, _, _ = contain(tmp_path / "other")
    found.state, found.lifecycle, found.plans = store, lifecycle, plans
    ended = []
    found.end_session = lambda session_id: ended.append(session_id) or session_id == "h-0000beef"
    # a conversation: told, then confirmed by its turn's end; stopped again while a new turn runs, requested again
    first = lifecycle.begin("chat", "mac", "c-1")
    assert found.stop_holder("thread:c-1", "a hold reaches it")["state"] == "requested" and first.cancel.is_set()
    lifecycle.end(first)
    assert store.stop_of("thread:c-1")["state"] == "confirmed"
    second = lifecycle.begin("chat", "mac", "c-1")
    assert found.stop_holder("thread:c-1", "another hold reaches it")["state"] == "requested"
    lifecycle.end(second)
    # a session: ended the way the user's Stop ends it
    assert found.stop_holder("neo:h-0000beef", "a hold reaches it")["state"] == "confirmed" and ended == ["h-0000beef"]
    # a plan: ended, and its copy says so
    plan = plans.create(make("Tidy the notes", [step("Search the vault", tool="search_vault", done_when="listed")], TOOLS))
    assert found.stop_holder("plan:" + plan.id, "a hold reaches it")["state"] == "confirmed"
    assert plans.get(plan.id).stopped and "stopped" in plans.copy_path(plan).read_text().lower()
    assert not found.stopped_now("plan:" + plan.id)  # its own state refuses every further step
    # a job's or a build's own end confirms a stop that was waiting for it
    store.stop("build:b-0000beef", "a hold reaches it")
    Developer._ended(SimpleNamespace(containment=found), "build:b-0000beef")
    assert store.stop_of("build:b-0000beef")["state"] == "confirmed"


def test_the_users_stop_still_stops_the_turn_when_its_record_cant_be_saved(tmp_path):
    import threading

    from aura.lifecycle import Lifecycle
    store = StateStore(tmp_path / "state.sqlite")
    lifecycle = Lifecycle(store, threading.Lock())
    turn = lifecycle.begin("chat", "mac", "c-1")

    def fails(turn_id):
        raise OSError("the drive is full")
    store.request_cancel = fails
    with pytest.raises(OSError):
        lifecycle.stop(turn.id, wait=0.0)
    assert turn.cancel.is_set()


def test_the_server_gives_containment_its_workers(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient
    from test_lineage import TOKEN

    from aura.server import create_app
    aura, _ = make_aura(settings)
    TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    found = aura.toolbox.containment
    assert found.lifecycle is not None and found.hol_agent is not None and found.developer is aura.toolbox.developer
    assert found.plans is aura.toolbox.plans and aura.toolbox.developer.containment is found
    assert aura.toolbox.lineage.stopped == found.stopped_now
    assert found.end_session("h-00000000") is False  # nothing live by that name


# ── T5-5: a hold stops what it reaches ──────────────────────────────────────────────────────
# The plan: cancel affected chats, child sessions, Developer jobs, builds, queued tool calls and
# unused approvals; a failed cancellation stays visible. A default of mine, put to Aura: work whose
# history is only unknown is refused while the hold is active, as before, but not stopped for good.


def test_a_new_hold_stops_the_work_in_flight_that_it_reaches_and_only_that(contained_aura):
    import threading
    from types import SimpleNamespace

    from test_lineage import flag

    from aura.lifecycle import Lifecycle
    from aura.lineage import holder
    aura, vault, records, containment, state = contained_aura
    settings = aura.settings
    reached, apart, old = holder("job", "v-0000beef"), holder("job", "v-11111111"), holder("job", "v-from-before")
    for who in (reached, apart, aura._holder()):
        records.begin(who)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(reached, vault.root / "report.md", "0" * 64)  # a digest that is not the file's: by path
    records.read(aura._holder(), vault.root / "report.md", "0" * 64)
    tasks = {name: SimpleNamespace(id=name.split(":")[1], stop=threading.Event()) for name in (reached, apart, old)}
    containment.developer = SimpleNamespace(tasks={f"call-{i}": t for i, t in enumerate(tasks.values())}, builds={},
                                            stop_task=lambda task_id: bool(next(t for t in tasks.values() if t.id == task_id).stop.set()) or True,
                                            stop_build=lambda build_id: False)
    containment.lifecycle = Lifecycle(state, threading.Lock())
    turn = containment.lifecycle.begin("chat", "mac", aura.thread_id)
    state.add_approval("a-1", turn.id, aura.thread_id, "i-1", "d" * 64, [], "sig")
    assert containment.sweep(records, vault.policy()) == []  # no hold: nothing is stopped
    flag(settings, aura, "report.md")
    done = {row["holder"]: row["state"] for row in containment.sweep(records, vault.policy())}
    assert set(done) == {reached, aura._holder()}  # the job that read it and the conversation that read it
    assert tasks[reached].stop.is_set() and turn.cancel.is_set() and state.approval("a-1")["state"] == "stale"
    assert not tasks[apart].stop.is_set()  # shown to be separate: it goes on
    assert not tasks[old].stop.is_set() and state.stop_of(old) is None  # unknown history: refused, not stopped for good
    assert records.blocks(old, vault.policy())
    assert containment.sweep(records, vault.policy()) and len(state.stops()) == 2  # asked again: the same two, no new record


def test_when_the_records_are_uncertain_everything_in_flight_is_stopped(contained_aura):
    import threading
    from types import SimpleNamespace

    from test_lineage import flag

    from aura.lineage import holder
    aura, vault, records, containment, _ = contained_aura
    apart = holder("job", "v-11111111")
    records.begin(apart)
    task = SimpleNamespace(id="v-11111111", stop=threading.Event())
    containment.developer = SimpleNamespace(tasks={"call-1": task}, builds={}, stop_task=lambda task_id: bool(task.stop.set()) or True,
                                            stop_build=lambda build_id: False)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.uncertain_marker.write_text("lost\n")
    assert containment.sweep(records, vault.policy()) == [] and not task.stop.is_set()  # uncertain, but no hold: nothing to stop
    flag(aura.settings, aura, "report.md")
    assert [row["holder"] for row in containment.sweep(records, vault.policy())] == [apart] and task.stop.is_set()


def test_holds_that_cant_be_read_refuse_everything_but_stop_nothing_for_good(contained_aura):
    import threading
    from types import SimpleNamespace

    from test_lineage import flag

    from aura.holds import OwnerCases
    from aura.lineage import holder
    aura, vault, records, containment, state = contained_aura
    job = holder("job", "v-11111111")
    records.begin(job)
    task = SimpleNamespace(id="v-11111111", stop=threading.Event())
    containment.developer = SimpleNamespace(tasks={"call-1": task}, builds={}, stop_task=lambda task_id: bool(task.stop.set()) or True,
                                            stop_build=lambda build_id: False)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    flag(aura.settings, aura, "report.md")
    OwnerCases(aura.settings.data_dir, vault.root).path.write_bytes(b"not the hold records")
    policy = vault.policy()
    assert policy.unavailable and records.blocks(job, policy)  # refused while it lasts
    assert containment.sweep(records, policy) == [] and state.stops() == [] and not task.stop.is_set()


def test_a_card_waiting_with_no_turn_running_is_closed_when_its_conversation_is_stopped(contained_aura):
    from test_lineage import flag
    aura, vault, records, containment, state = contained_aura
    records.begin(aura._holder())
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(aura._holder(), vault.root / "report.md", "0" * 64)
    state.add_approval("a-1", None, aura.thread_id, "i-1", "d" * 64, [], "sig")  # a card from an earlier turn, still waiting
    closed = []
    containment.close_card = closed.append
    flag(aura.settings, aura, "report.md")
    done = containment.sweep(records, vault.policy())
    assert [row["state"] for row in done] == ["confirmed"] and state.approval("a-1")["state"] == "stale"
    assert closed == [aura.thread_id]  # the brain's own waiting card is dropped too, or it would come back


# ── T5-6: a restart keeps every stop ────────────────────────────────────────────────────────
# Finding 1: after a restart a stopped build offered Retry, a stopped session's kept files could be
# Shipped, and a card the stopped turn never registered was shown as new.


def test_after_a_restart_a_stop_that_was_waiting_is_confirmed_and_stays(tmp_path):
    from aura.containment import Containment
    path = tmp_path / "state.sqlite"
    first = StateStore(path)
    first.begin_turn("t-1", "chat", "mac", "c-1")
    first.stop("thread:c-1", "a hold reaches it")
    first.stop("build:b-0000beef", "a hold reaches it")
    first.stop("neo:h-0000beef", "a hold reaches it")
    first.settle_stop("neo:h-0000beef", "uncertain")
    first.close()
    again = StateStore(path)
    again.interrupt_unfinished_turns()
    # A turn ran in the process that ended. A build's and a session's containers outlive a killed
    # process, so their stops are confirmed only once Aura's containers are known to be gone.
    assert Containment(again).at_start() == 1
    assert Containment(again).at_start(lambda: False) == 0
    assert {s["holder"]: s["state"] for s in again.stops()} == {
        "thread:c-1": "confirmed", "build:b-0000beef": "requested", "neo:h-0000beef": "uncertain"}
    asked = []
    assert Containment(again).at_start(lambda: asked.append(1) or True) == 2 and asked == [1]  # removed once, for both
    assert {s["state"] for s in again.stops()} == {"confirmed"}
    assert Containment(again).at_start(lambda: asked.append(1) or True) == 0 and asked == [1]  # nothing waiting: nothing removed
    assert again.stopped_by_hold("c-1") and not again.stopped_by_user("c-1")


def test_a_stopped_build_offers_no_retry_after_a_restart(env, tmp_path):  # noqa: F811
    from test_developer import SPEC, FakeContainer, developer, good

    from aura.developer.workflow import DeveloperError
    settings, workshop = env[0], env[1]
    kept = StateStore(tmp_path / "kept-state.sqlite")  # the same store before and after the restart
    d = developer(env, FakeContainer(good, error="the engine stopped"), state=kept)
    build = d.start("csv_rows", SPEC, "claude", wait=True)
    _, data = d.state.record("build", build.id)
    d.state.put_record("build", build.id, "developing", data)  # as a restart finds a build that was running
    d.state.stop("build:" + build.id, "a hold reaches what it was given")
    restarted = developer(env, FakeContainer(good), state=kept)
    found = restarted.builds[build.id]
    assert found.stage == "interrupted" and not found.recoverable and "stopped" in found.message
    with pytest.raises(DeveloperError, match="stopped"):
        restarted.retry(build.id)
    assert settings and workshop
    d.state.put_record("build", build.id, "ready", data)  # or one that was ready, its Audit Card lost
    found = developer(env, FakeContainer(good), state=kept).builds[build.id]
    assert found.stage == "interrupted" and not found.recoverable and "Retry" not in found.message and "stopped" in found.message


def test_a_card_from_a_turn_a_hold_stopped_is_not_shown_again_after_a_restart(settings):
    from conftest import call, make_aura, tool_turn
    from langchain_core.messages import AIMessage
    aura, _ = make_aura(settings, tool_turn(call("write_file", path="note.md", content="x")), AIMessage("Done."))
    events = list(aura.stream("Write a note."))
    assert aura._pending is not None and events
    state = aura.toolbox.state
    state.begin_turn("t-1", "chat", "mac", aura.thread_id)
    state.stop("thread:" + aura.thread_id, "a hold reaches this conversation")
    state.interrupt_unfinished_turns()
    state._db.execute("DELETE FROM approvals")  # as when the stopped turn never got to register its card
    restarted, _ = make_aura(settings, fresh=False)
    assert restarted._pending is None and "hold" in (restarted.recovery_note or "")
    assert not (settings.vault_dir / "note.md").exists()


def test_a_card_a_stop_voided_is_not_shown_again_after_a_restart(settings):
    from conftest import call, make_aura, tool_turn
    from langchain_core.messages import AIMessage
    aura, _ = make_aura(settings, tool_turn(call("write_file", path="note.md", content="x")), AIMessage("Done."))
    list(aura.stream("Write a note."))
    assert aura._pending is not None
    aura.toolbox.state.stop("thread:" + aura.thread_id, "a hold reaches this conversation")
    restarted, _ = make_aura(settings, fresh=False)
    assert restarted._pending is None and "not carried out" in (restarted.recovery_note or "")
    assert not (settings.vault_dir / "note.md").exists()


def test_the_watch_runs_the_sweep_when_the_holds_change_and_once_at_start(contained_aura):
    from types import SimpleNamespace

    from test_lineage import flag

    from aura.server import hold_watch
    aura, vault, records, containment, _ = contained_aura
    swept = []
    aura.toolbox.containment = SimpleNamespace(sweep=lambda found, policy: swept.append(policy.revision) or [])
    first, made = hold_watch(aura.toolbox, None)
    assert swept == [first] and made  # the first look of a process
    assert hold_watch(aura.toolbox, first) == (first, True) and len(swept) == 1  # nothing changed: nothing done
    records.begin("job:v-0000beef")  # with no hold, new records are no reason to sweep
    assert hold_watch(aura.toolbox, first) == (first, True) and len(swept) == 1
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    flag(aura.settings, aura, "report.md")
    second, made = hold_watch(aura.toolbox, first)
    assert second != first and second.startswith(vault.policy().revision) and made and len(swept) == 2
    assert hold_watch(aura.toolbox, second) == (second, True) and len(swept) == 2
    # While a hold is active, new records sweep again: work that recorded what it took only after the
    # last sweep is reached now, and the holds' own revision doesn't move for that (Aura's audit, P1).
    records.begin("job:v-11111111")
    third, made = hold_watch(aura.toolbox, second)
    assert third != second and made and len(swept) == 3
    assert containment is not None
    # A stop that couldn't be made is tried again: the revision isn't taken as seen (code review).
    aura.toolbox.containment = SimpleNamespace(sweep=lambda found, policy: [{"holder": "job:v-1", "state": "uncertain"}])
    assert hold_watch(aura.toolbox, first) == (first, False)


# ── from the code review of T5-5 and T5-6 (2026-12-23) ──────────────────────────────────────


def test_what_is_in_flight_is_named_as_the_records_name_it(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace
    builds = {"b-running": SimpleNamespace(stage="developing", decision=None), "b-ready": SimpleNamespace(stage="ready", decision=None),
              "b-decided": SimpleNamespace(stage="ready", decision="approved"), "b-failed": SimpleNamespace(stage="failed", decision=None)}
    found, store, _ = contain(
        tmp_path, developer=SimpleNamespace(tasks={"call-1": SimpleNamespace(id="v-0000beef")}, builds=builds),
        hol_agent=SimpleNamespace(sessions={"terminal": SimpleNamespace(root=Path("/sessions/h-0000beef"))}),
        plans=SimpleNamespace(active=lambda: [SimpleNamespace(id="p-0000beef")]),
        lifecycle=SimpleNamespace(current=SimpleNamespace(conversation="c-1")))
    a_card(store, "a-2", "c-2", "t-2")
    # A build that is ready and waiting on its Audit Card is in flight too: Approve would install it.
    assert found.in_flight() == ["thread:c-1", "thread:c-2", "job:v-0000beef", "build:b-running", "build:b-ready",
                                 "neo:h-0000beef", "plan:p-0000beef"]


def test_records_that_cant_be_asked_in_this_run_stop_nothing_for_good(contained_aura):
    import threading
    from types import SimpleNamespace

    from test_lineage import flag

    from aura.lineage import holder
    aura, vault, records, containment, state = contained_aura
    job = holder("job", "v-11111111")
    records.begin(job)
    task = SimpleNamespace(id="v-11111111", stop=threading.Event())
    containment.developer = SimpleNamespace(tasks={"call-1": task}, builds={}, stop_task=lambda task_id: bool(task.stop.set()) or True,
                                            stop_build=lambda build_id: False)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    flag(aura.settings, aura, "report.md")
    records._db = None  # as when the record file was locked at start: a restart ends it, and nothing was lost
    policy = vault.policy()
    assert records.affected(policy).uncertain and not records.lost() and records.blocks(job, policy)
    assert containment.sweep(records, policy) == [] and state.stops() == [] and not task.stop.is_set()


def test_a_stop_tried_again_is_written_to_the_audit_log_once(tmp_path):
    from types import SimpleNamespace
    found, _, events = contain(tmp_path, developer=SimpleNamespace(stop_task=lambda task_id: False))
    for _ in range(3):
        assert found.stop_holder("job:v-0000beef", "a hold reaches it")["state"] == "confirmed"
    assert len(events) == 1


def test_at_start_a_plan_that_is_still_running_is_stopped_before_its_stop_is_confirmed(tmp_path):
    from test_plans import TOOLS, step

    from aura.audit import AuditLog
    from aura.plans import PlanStore, make
    found, store, _ = contain(tmp_path)
    plans = PlanStore(store, AuditLog(tmp_path / "audit.jsonl"), copy_dir=tmp_path / "vault" / "_scratch" / "Plans")
    plan = plans.create(make("Tidy the notes", [step("Search the vault", tool="search_vault", done_when="listed")], TOOLS))
    store.stop("plan:" + plan.id, "a hold reaches it")
    store.settle_stop("plan:" + plan.id, "uncertain")  # it couldn't be told: the plan is still active
    assert found.at_start() == 0 and store.stop_of("plan:" + plan.id)["state"] == "uncertain"  # no plans to ask: not known
    found.plans = plans
    assert found.at_start() == 1 and plans.get(plan.id).stopped and plans.active() == []


def waiting_card(settings):
    from conftest import call, make_aura, tool_turn
    from fastapi.testclient import TestClient
    from langchain_core.messages import AIMessage
    from test_lineage import TOKEN

    from aura.server import create_app
    aura, _ = make_aura(settings, tool_turn(call("write_file", path="note.md", content="x")), AIMessage("Done."))
    app = create_app(aura, TOKEN, None)
    TestClient(app, base_url="http://127.0.0.1")
    list(aura.stream("Write a note."))
    assert aura._pending is not None and aura.approval_id
    return aura, app


def test_the_servers_own_closing_of_a_stopped_card_waits_for_the_turn_lock(settings, monkeypatch):
    from aura import server
    monkeypatch.setattr(server, "CARD_CLOSE_WAIT_S", 0.05)
    aura, app = waiting_card(settings)
    found = aura.toolbox.containment
    found.close_card("another-conversation")
    assert aura._pending is not None  # not this conversation's card
    with app.state.turn:  # a turn, or anything else that changes the conversation, is at work
        found.close_card(aura.thread_id)
        assert aura._pending is not None
    assert found.stop_holder("thread:" + aura.thread_id, "a hold reaches it")["state"] == "confirmed"
    assert aura._pending is None and aura.approval_id is None  # stopped with no turn running: the card is closed
    assert not (settings.vault_dir / "note.md").exists()


def test_a_card_voided_while_its_turn_was_ending_is_closed_when_it_is_answered(settings):
    from aura.brain import StaleApproval
    aura, _ = waiting_card(settings)
    aura.toolbox.state.stop("thread:" + aura.thread_id, "a hold reaches it")  # the record is void; the card still waits
    with pytest.raises(StaleApproval, match="cancelled"):
        list(aura.resume([True]))
    assert aura._pending is None  # a later message isn't blocked by a card nobody can answer
    assert not (settings.vault_dir / "note.md").exists()


# ── from Aura's audit of T1 to T7 (2026-12-23), P1 ──────────────────────────────────────────


def test_a_job_whose_file_is_flagged_while_it_is_copied_sends_nothing(settings, vault_files, monkeypatch):  # noqa: F811
    # The sweep runs when the holds change. A vault job records what it was given at the end of its
    # copy and joins the work in flight after that, so a flag that lands during the copy is swept
    # too early. Nothing asked the hold again before the engine's send.
    from conftest import call, tool_turn
    from langchain_core.messages import AIMessage
    from test_lineage import flag
    from test_lineage_jobs import job_of
    from test_vault_tasks import TASK, aura_with, run

    from aura import lineage as lin
    from aura.developer import vault_tasks as vt
    from aura.developer.container import RunOutcome
    from aura.server import hold_watch

    class Engine:
        """As the real container's run: the send is put on record before the engine starts, and an
        engine whose send can't be recorded doesn't start (developer/container.py)."""
        started = 0

        def problem(self):
            return None

        def run(self, engine, workspace, run_dir, prompt, budget_usd, timeout, on_event, stop):
            try:
                with lin.sending(aura.toolbox.lineage, lin.current(), "engine:mock"):
                    self.started += 1
            except OSError as refused:
                return RunOutcome(error=str(refused))
            return RunOutcome(exit_code=0, ok=True, result="Tidied.")

    engine = Engine()
    aura, _ = aura_with(settings, engine, tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Done."))
    real_prepare = vt.prepare

    def prepare(vault, folder, work):
        copy = real_prepare(vault, folder, work)  # forms.md is in the copy, and on record as given to the job
        flag(settings, aura, "forms.md")
        hold_watch(aura.toolbox, None)  # the sweep for that flag: the job is not yet among the work in flight
        return copy
    monkeypatch.setattr(vt, "prepare", prepare)
    run(aura.stream("Have Claude Code file my forms note."))
    run(aura.resume([True]))
    job = job_of(aura)
    records, state = aura.toolbox.lineage, aura.toolbox.state
    assert engine.started == 0 and records.outbound_of(job) == []  # nothing left for the engine's vendor
    assert state.stop_of(job) is not None  # and the job is stopped for good, not only refused while the hold lasts
    events = [e for e in aura.toolbox.audit.entries() if e["event"] == "containment_stop"]
    assert [e["kind"] for e in events].count("job") == 1


def test_the_hold_is_asked_at_the_step_only_for_work_it_reaches(contained_aura):
    from test_lineage import flag

    from aura import lineage as lin
    from aura.lineage import holder
    aura, vault, records, containment, state = contained_aura
    reached, apart, old = holder("job", "v-0000beef"), holder("job", "v-11111111"), holder("job", "v-from-before")
    for who in (reached, apart):
        records.begin(who)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(reached, vault.root / "report.md", "0" * 64)
    assert not containment.stopped_now(reached)  # no hold: nothing is asked for
    flag(aura.settings, aura, "report.md")
    assert containment.stopped_now(reached) and state.stop_of(reached)["state"] == "requested"  # on record, so it holds after a release
    assert not containment.stopped_now(apart) and state.stop_of(apart) is None  # shown to be separate: it goes on
    assert containment.stopped_now(old) and state.stop_of(old) is None  # unknown history: refused while the hold lasts, no stop
    with pytest.raises(lin.Stopped):
        records.outbound(reached, "engine:mock")
    records.outbound(apart, "engine:mock")
    assert not containment.stopped_now("plan:p-0000beef") and not containment.stopped_now("neo:app")  # not work this gate stops
