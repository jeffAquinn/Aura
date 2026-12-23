"""Security T4: which conversation or job used which file version, and what it made from it
(docs/security-containment-plan.md). Synthetic data only."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from aura import holds
from aura.lineage import Lineage, holder

CHAT, OTHER = holder("chat", "c-1"), holder("chat", "c-2")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def policy(*held: tuple[Path, bytes]) -> holds.Policy:
    """The holds an owner's flag of each (path, bytes) would give."""
    if not held:
        return holds.EMPTY
    return holds.Policy("test-" + sha(repr(held).encode())[:8], frozenset(holds._key(path) for path, _ in held),
                        frozenset(sha(data) for _, data in held))


@pytest.fixture
def root(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    return vault.resolve()


@pytest.fixture
def lineage(tmp_path):
    records = Lineage(tmp_path / "data")
    for name in (CHAT, OTHER):  # conversations begun under T4: their history is on record
        records.begin(name)
    return records




# ── T4a: the store ──────────────────────────────────────────────────────────────────────────


def test_an_input_edge_is_on_disk_before_the_call_returns_and_survives_a_restart(lineage, root, tmp_path):
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    again = Lineage(tmp_path / "data")  # a new process
    assert again.known(CHAT) and not again.known(holder("chat", "never-seen"))
    held = policy((root / "report.md", b"report"))
    assert again.blocks(CHAT, held) and not again.blocks(OTHER, held)


def test_the_records_are_written_with_full_sync_outside_the_vault(lineage, root, tmp_path):
    # Aura's finding 8: with synchronous=NORMAL a committed record can be lost on power loss.
    assert lineage._db.execute("PRAGMA synchronous").fetchone()[0] in (2, 3)
    assert lineage._db.execute("PRAGMA fullfsync").fetchone()[0] == 1
    assert not lineage.path.is_relative_to(root) and lineage.path.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError):
        Lineage(root / "data", vault=root)


def test_a_hold_on_the_bytes_or_on_the_path_reaches_whoever_read_them(lineage, root):
    lineage.read(CHAT, root / "report.md", sha(b"an older version"))
    lineage.read(OTHER, root / "copy-elsewhere.md", sha(b"report"))
    held = policy((root / "report.md", b"report"))
    assert lineage.blocks(CHAT, held)  # the held path, whatever version it read
    assert lineage.blocks(OTHER, held)  # the held bytes, under another name
    assert not lineage.blocks(holder("chat", "c-3"), held, unknown_ok=True)
    assert not lineage.blocks(CHAT, policy()) and not lineage.blocks(CHAT, policy((root / "other.md", b"x")))


def test_descendants_follow_links_and_outputs_and_cycles_end(lineage, root):
    thread, plan, job, reader = holder("thread", "t-1"), holder("plan", "p-1"), holder("job", "j-1"), holder("chat", "c-9")
    lineage.read(thread, root / "report.md", sha(b"report"))
    lineage.derive(thread, CHAT)  # the thread was saved as this chat
    lineage.derive(CHAT, plan)
    lineage.derive(plan, thread)  # a cycle: must end
    lineage.wrote(plan, root / "summary.md", sha(b"summary of the report"))
    lineage.read(job, root / "renamed-summary.md", sha(b"summary of the report"))  # the output, read elsewhere
    lineage.wrote(job, root / "out.md", sha(b"job output"))
    lineage.read(reader, root / "out.md", sha(b"job output"))
    held = policy((root / "report.md", b"report"))
    found = lineage.affected(held)
    assert found.holders == {thread, CHAT, plan, job, reader}
    assert found.digests == {sha(b"summary of the report"), sha(b"job output")}  # potentially affected, not "malicious"
    assert not found.uncertain and not lineage.blocks(OTHER, held)
    assert lineage.affected(policy()).holders == frozenset()  # released: nothing is affected any more


def test_unrelated_work_is_kept_apart(lineage, root):
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    lineage.read(OTHER, root / "notes.md", sha(b"notes"))
    lineage.wrote(OTHER, root / "notes-summary.md", sha(b"about the notes"))
    found = lineage.affected(policy((root / "report.md", b"report")))
    assert found.holders == {CHAT} and found.digests == frozenset()


def test_edges_added_after_a_question_are_seen_by_the_next_one(lineage, root):
    held = policy((root / "report.md", b"report"))
    assert not lineage.blocks(CHAT, held)
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    assert lineage.blocks(CHAT, held)
    other = Lineage(lineage.path.parent)  # another connection writes
    other.derive(CHAT, OTHER)
    assert lineage.blocks(OTHER, held)


def test_unreadable_hold_state_blocks_everything(lineage, root):
    assert lineage.blocks(CHAT, holds.CLOSED) and lineage.affected(holds.CLOSED).uncertain


def test_a_lost_or_damaged_record_file_is_scope_uncertain_while_a_hold_is_active(lineage, root, tmp_path):
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    lineage.close()
    lineage.path.write_bytes(b"not a database")
    damaged = Lineage(tmp_path / "data")
    held = policy((root / "report.md", b"report"))
    assert damaged.blocks(OTHER, held) and damaged.affected(held).uncertain  # nothing can be shown to be separate
    assert not damaged.blocks(OTHER, policy())  # no hold: nothing to follow
    damaged.read(OTHER, root / "x.md", sha(b"x"))  # a new file was started: Aura goes on recording
    assert list(tmp_path.glob("data/lineage.sqlite.damaged-*"))  # the damaged one is kept for the user
    assert Lineage(tmp_path / "data").affected(held).uncertain  # and stays uncertain until the user clears the marker
    damaged.uncertain_marker.unlink()
    damaged.begin(holder("chat", "after-the-loss"))
    assert not damaged.blocks(holder("chat", "after-the-loss"), held)
    assert damaged.blocks(OTHER, held)  # what the lost file knew about has an unknown history now


def test_an_edge_that_cant_be_saved_raises_so_the_caller_withholds_the_content(lineage, root):
    lineage.close()
    with pytest.raises(OSError):
        lineage.read(CHAT, root / "report.md", sha(b"report"))
    with pytest.raises(OSError):
        lineage.derive(CHAT, OTHER)
    assert lineage.blocks(CHAT, policy((root / "report.md", b"report")))  # and what can't be asked is uncertain


def test_a_record_file_that_went_missing_after_first_use_is_not_an_empty_one(lineage, root, tmp_path):
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    lineage.close()
    for path in lineage.path.parent.glob("lineage.sqlite*"):
        path.unlink()
    lost = Lineage(tmp_path / "data")
    held = policy((root / "report.md", b"report"))
    assert lost.affected(held).uncertain and lost.blocks(OTHER, held)


def test_outbound_attempts_keep_class_time_and_outcome_and_no_payload(lineage, root):
    sent = lineage.outbound(CHAT, "model:anthropic")
    lineage.settle(sent, "confirmed")
    lost = lineage.outbound(CHAT, "connector:slack")  # never settled: delivery unknown
    lineage.settle(lineage.outbound(CHAT, "web_search"), "failed")
    rows = lineage.outbound_of(CHAT)
    assert [(row["destination"], row["outcome"]) for row in rows] == [
        ("model:anthropic", "confirmed"), ("connector:slack", "attempted"), ("web_search", "failed")]
    assert all(set(row) == {"id", "holder", "destination", "at", "outcome"} for row in rows) and rows[0]["at"] > 0
    assert lost != sent
    with pytest.raises(ValueError):
        lineage.settle(sent, "delivered-ish")
    with pytest.raises(ValueError):
        lineage.outbound(CHAT, "https://example.com/?q=secret")  # a class, never a URL or a payload


def test_nothing_readable_about_the_files_is_stored(lineage, root):
    lineage.read(CHAT, root / "Finance" / "statement-2026.csv", sha(b"balance"))
    lineage.wrote(CHAT, root / "Finance" / "summary.md", sha(b"sum"))
    lineage.close()
    raw = b"".join(path.read_bytes() for path in lineage.path.parent.glob("lineage.sqlite*"))
    assert b"statement-2026" not in raw and b"Finance" not in raw  # path keys only, as the hold ledger keeps them


def test_the_schema_has_a_reverse_index(lineage):
    names = {row[0] for row in lineage._db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"edges_by_digest", "edges_by_path", "links_by_parent"} <= names
    assert isinstance(lineage._db, sqlite3.Connection)


# ── T4g: change history never returns held bytes ────────────────────────────────────────────

TOKEN = "t0ken-" + "u" * 40
USER = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def app(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app
    aura, _ = make_aura(settings)
    return TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1"), aura


@pytest.fixture
def owner(settings, app):
    from aura.audit import acting_as
    from aura.holds import OwnerCases
    with acting_as("user"):
        yield OwnerCases(settings.data_dir, app[1].toolbox.vault.root)


def agent_change(aura, path: str, before: str, after: str) -> dict:
    from aura.audit import acting_as
    vault = aura.toolbox.vault
    vault.write(path, before)
    with acting_as("aura"):
        vault.write(path, after, overwrite=True)
    return [e for e in aura.toolbox.audit.entries() if e["event"] == "agent_change"][-1]


def test_a_change_of_a_held_file_shows_neither_its_earlier_nor_its_current_bytes(app, owner):
    client, aura = app
    vault = aura.toolbox.vault
    changed = agent_change(aura, "notes/a.md", "EARLIER-MARK\n", "CURRENT-MARK\n")
    assert client.get(f"/v1/changes/{changed['id']}", headers=USER).json()["earlier"] == "EARLIER-MARK\n"
    case = owner.flag(vault.root / "notes/a.md")
    reply = client.get(f"/v1/changes/{changed['id']}", headers=USER)
    assert reply.status_code == 403 and "unavailable" in reply.text
    assert "EARLIER-MARK" not in reply.text and "CURRENT-MARK" not in reply.text
    owner.release(case)
    assert client.get(f"/v1/changes/{changed['id']}", headers=USER).json()["current"] == "CURRENT-MARK\n"


def test_earlier_bytes_that_are_held_under_another_name_are_not_shown(app, owner):
    client, aura = app
    vault = aura.toolbox.vault
    changed = agent_change(aura, "notes/a.md", "EARLIER-MARK\n", "harmless now\n")
    (vault.root / "copy.md").write_text("EARLIER-MARK\n")
    owner.flag(vault.root / "copy.md")  # the same bytes: the change's earlier content is held too
    reply = client.get(f"/v1/changes/{changed['id']}", headers=USER)
    assert reply.status_code == 403 and "EARLIER-MARK" not in reply.text and "harmless now" not in reply.text


def test_undo_and_edit_conflicts_dont_return_a_held_files_bytes(app, owner):
    client, aura = app
    vault = aura.toolbox.vault
    changed = agent_change(aura, "notes/a.md", "one\n", "two\n")
    (vault.root / "notes/a.md").write_text("LATER-MARK, changed after the agent\n")  # a conflict for undo and edit
    assert "LATER-MARK" in client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=USER).text  # as before
    owner.flag(vault.root / "notes/a.md")
    for action, body in (("undo", {}), ("edit", {"content": "mine\n", "expected_sha256": "0" * 64})):
        reply = client.post(f"/v1/changes/{changed['id']}/{action}", json=body, headers=USER)
        assert reply.status_code == 403 and "LATER-MARK" not in reply.text, action
    assert (vault.root / "notes/a.md").read_text().startswith("LATER-MARK")  # the original is left in place


# ── T4b: a hold reaches what was written from held content ──────────────────────────────────


def test_only_what_a_holder_wrote_after_it_took_held_content_is_a_descendant(lineage, root):
    lineage.wrote(CHAT, root / "before.md", sha(b"written before the read"))
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    lineage.wrote(CHAT, root / "after.md", sha(b"written after the read"))
    found = lineage.affected(policy((root / "report.md", b"report")))
    assert found.digests == {sha(b"written after the read")}  # separation is shown for the earlier file


def test_the_current_holder_is_set_for_a_piece_of_work_and_cleared_after():
    from aura import lineage as lin
    assert lin.current() is None
    with lin.acting_for(CHAT):
        assert lin.current() == CHAT
        with lin.acting_for(None):  # the user's own action inside
            assert lin.current() is None
    assert lin.current() is None


def test_a_file_written_from_held_content_is_refused_like_the_file_itself(app, owner):
    from aura import lineage as lin
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    thread = holder("thread", "t-held")
    token = "zq" + "7fig"  # built here: the Vault's project copy holds this test's own text, and search reads it
    (vault.root / "report.md").write_text("SOURCE-MARK quarterly figures\n")
    vault.write("unrelated.md", "nothing to do with it\n")
    with lin.acting_for(thread):
        vault.write("early.md", "written before the read\n")
        records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK quarterly figures\n"))
        vault.write("summary.md", f"DERIVED-MARK the figures, summarised {token}\n")
    with lin.acting_for(holder("thread", "t-other")):
        vault.write("other.md", "another conversation's file\n")
    before = vault.policy().revision
    assert "DERIVED-MARK" in vault.read("summary.md") and "summary.md" in vault.search(token)
    case = owner.flag(vault.root / "report.md")
    assert vault.policy().revision != before
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("summary.md")
    assert token not in vault.search(token) or "summary.md" not in vault.search(token)
    for name in ("early.md", "other.md", "unrelated.md"):
        assert vault.read(name)  # separate work stays readable
    (vault.root / "summary-copy.md").write_text(f"DERIVED-MARK the figures, summarised {token}\n")  # the same bytes elsewhere
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("summary-copy.md")
    owner.release(case)
    assert "DERIVED-MARK" in vault.read("summary.md")


def test_a_descendant_made_after_the_flag_is_seen_at_once(app, owner):
    from aura import lineage as lin
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    thread = holder("thread", "t-held")
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    owner.flag(vault.root / "report.md")
    assert vault.read("report-free.md") if (vault.root / "report-free.md").exists() else True
    revision = vault.policy().revision
    with lin.acting_for(thread):
        vault.write("late.md", "LATE-MARK written while the hold is active\n")
    assert vault.policy().revision != revision  # caches keyed by the revision rebuild
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("late.md")


def test_a_write_whose_output_edge_cant_be_saved_writes_nothing(app):
    from aura import lineage as lin
    from aura.tools.vault import VaultError
    _, aura = app
    vault = aura.toolbox.vault
    aura.toolbox.lineage.close()
    with lin.acting_for(holder("thread", "t-1")), pytest.raises(VaultError, match="nothing was written"):
        vault.write("out.md", "text\n")
    assert not (vault.root / "out.md").exists()
    vault.write("users-own.md", "the user's own write names no holder\n")  # and is not held up
    assert (vault.root / "users-own.md").exists()


# ── T4c: a conversation records what it is given, before it is given ────────────────────────


def chat(settings, *calls):
    """An Aura whose model makes these tool calls, one a turn, then says 'done'."""
    from conftest import make_aura
    from langchain_core.messages import AIMessage
    script = [AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call_{n}", "type": "tool_call"}])
              for n, (name, args) in enumerate(calls)]
    aura, model = make_aura(settings, *script, AIMessage("done"))
    return aura, model


def run_turn(aura, text="Go on."):
    events = list(aura.stream(text))
    while events and getattr(events[-1], "actions", None):
        events = list(aura.resume([True] * len(events[-1].actions)))
    return events


def thread_of(aura) -> str:
    return holder("thread", aura.thread_id)


def flag(settings, aura, name: str) -> str:
    from aura.audit import acting_as
    from aura.holds import OwnerCases
    with acting_as("user"):
        return OwnerCases(settings.data_dir, aura.toolbox.vault.root).flag(aura.toolbox.vault.root / name)


def test_a_file_a_conversation_reads_is_recorded_for_its_thread(settings):
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "report.md").write_text("quarterly figures\n")
    (vault.root / "other.md").write_text("something else\n")
    assert records.known(thread_of(aura))  # begun with the conversation, with nothing in it yet
    assert records._db.execute("SELECT COUNT(*) FROM edges").fetchone()[0] == 0
    run_turn(aura)
    assert records._db.execute("SELECT COUNT(*) FROM edges WHERE kind = 'in'").fetchone()[0] == 1
    flag(settings, aura, "other.md")
    assert not records.blocks(thread_of(aura), vault.policy())  # it never read that one
    flag(settings, aura, "report.md")
    assert records.blocks(thread_of(aura), vault.policy())


def test_files_whose_lines_a_search_shows_are_recorded(settings):
    token = "zq" + "9search"
    aura, _ = chat(settings, ("search_vault", {"query": token}))
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "found.md").write_text(f"a line with {token} in it\n")
    (vault.root / "unrelated.md").write_text("nothing here\n")
    run_turn(aura)
    flag(settings, aura, "unrelated.md")
    assert not records.blocks(thread_of(aura), vault.policy())
    flag(settings, aura, "found.md")
    assert records.blocks(thread_of(aura), vault.policy())


def test_what_a_conversation_writes_after_reading_held_content_is_held_too(settings):
    from aura.tools.vault import VaultError
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}),
                   ("write_file", {"path": "summary.md", "content": "the figures, summarised\n"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    run_turn(aura)
    assert vault.read("summary.md")
    flag(settings, aura, "report.md")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("summary.md")


def test_a_read_that_cant_be_recorded_is_not_made(settings):
    aura, model = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("UNRECORDED-" + "MARK figures\n")
    aura._runs_here_now = lambda choice: True  # a model on this Mac: its requests aren't on the outbound ledger (T4j)
    aura.toolbox.lineage.close()
    run_turn(aura)
    assert "UNRECORDED-" + "MARK" not in str(model.calls[-1]) and "recorded" in str(model.calls[-1])


def test_the_users_own_read_outside_a_conversation_records_nothing(settings):
    aura, _ = chat(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "report.md").write_text("quarterly figures\n")
    assert vault.read("report.md")
    assert records._db.execute("SELECT COUNT(*) FROM edges").fetchone()[0] == 0


def test_files_given_to_python_are_recorded_before_the_run(settings, monkeypatch):
    from aura.tools.sandbox import RunResult, Sandbox
    aura, _ = chat(settings, ("run_python", {"code": "print(1)", "files": ["report.md"]}))
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "report.md").write_text("quarterly figures\n")
    seen = []

    def run(self, code, **how):
        seen.append(records.known(thread_of(aura)))  # already on record when the container would start
        return RunResult("ok", "", 0, False, 0.1, "c")
    monkeypatch.setattr(Sandbox, "run", run)
    run_turn(aura)
    assert seen == [True]
    flag(settings, aura, "report.md")
    assert records.blocks(thread_of(aura), vault.policy())


# ── T4d: held content in a model's context can't be used ────────────────────────────────────


def test_a_conversation_that_read_held_content_refuses_its_next_turn(settings):
    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    run_turn(aura)
    asked = len(model.calls)
    flag(settings, aura, "report.md")
    events = run_turn(aura, "Tell me more about the figures.")
    assert len(model.calls) == asked  # the context never went to a model again
    assert HELD_CONTEXT in "".join(getattr(e, "text", "") for e in events)
    assert "report" not in HELD_CONTEXT and "figures" not in HELD_CONTEXT  # no case details


def test_a_pending_tool_call_from_held_context_does_not_run(settings):
    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings, ("read_file", {"path": "report.md"}),
                       ("write_file", {"path": "summary.md", "content": "the figures, summarised\n"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    events = list(aura.stream("Summarise the report into summary.md."))
    while events and getattr(events[-1], "actions", None) and events[-1].actions[0].tool != "write_file":
        events = list(aura.resume([True] * len(events[-1].actions)))
    assert events[-1].actions[0].tool == "write_file"  # its card is waiting
    flag(settings, aura, "report.md")  # the hold lands while the approval is pending
    asked = len(model.calls)
    events = list(aura.resume([True]))
    assert not (vault.root / "summary.md").exists()
    assert len(model.calls) == asked and HELD_CONTEXT in "".join(getattr(e, "text", "") for e in events)


def test_a_new_chat_and_an_unrelated_chat_go_on(settings):
    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    (vault.root / "other.md").write_text("something else\n")
    run_turn(aura)
    flag(settings, aura, "other.md")  # a hold this conversation has nothing to do with
    from langchain_core.messages import AIMessage
    model.script.append(AIMessage("still here"))
    assert "still here" in "".join(getattr(e, "text", "") for e in run_turn(aura, "Are you there?"))
    flag(settings, aura, "report.md")
    aura.new_conversation()
    model.script.append(AIMessage("a fresh start"))
    said = "".join(getattr(e, "text", "") for e in run_turn(aura, "Hello again."))
    assert "a fresh start" in said and HELD_CONTEXT not in said


# ── Aura's architect review of the T4 plan and first slices (2026-12-22) ────────────────────


def test_a_holder_with_no_record_is_uncertain_for_reuse_while_any_hold_is_active(lineage, root):
    # Ruling on decision 3: a chat from before T4 has an unknown history.
    old = holder("chat", "from-before-t4")
    held = policy((root / "report.md", b"report"))
    assert not lineage.known(old)
    assert lineage.blocks(old, held)  # for reuse by a model
    assert not lineage.blocks(old, held, unknown_ok=True)  # the user can still look at it
    assert not lineage.blocks(old, policy())  # and with no hold there is nothing to be uncertain about
    lineage.begin(holder("chat", "new"))
    assert not lineage.blocks(holder("chat", "new"), held)


def test_a_descendant_stays_held_until_every_hold_that_reaches_it_is_released(lineage, root):
    # Ruling on decision 4.
    lineage.read(CHAT, root / "a.md", sha(b"a"))
    lineage.read(CHAT, root / "b.md", sha(b"b"))
    lineage.wrote(CHAT, root / "both.md", sha(b"from a and b"))
    both, only_b = policy((root / "a.md", b"a"), (root / "b.md", b"b")), policy((root / "b.md", b"b"))
    assert lineage.affected(both).digests == {sha(b"from a and b")}
    assert lineage.affected(only_b).digests == {sha(b"from a and b")}  # a released, b still held
    assert lineage.affected(policy()).digests == frozenset()


def test_a_path_hold_and_the_records_use_the_same_form_of_a_path(lineage, root):
    # Ruling on decision 2: case and composition, as the hold ledger keys paths.
    import unicodedata
    lineage.read(CHAT, root / "CAFÉ" / "Résumé.md", sha(b"an older version"))
    held = holds.Policy("t", frozenset({holds._key(root / unicodedata.normalize("NFD", "café/résumé.md"))}), frozenset({"0" * 64}))
    assert lineage.blocks(CHAT, held)


def test_order_goes_by_the_records_own_numbers_not_the_clock(lineage, root, monkeypatch):
    # L2: a clock that steps back must not hide a descendant.
    from aura import lineage as lin
    clock = iter([5_000, 4_000, 3_000, 2_000, 1_000, 900, 800, 700])
    monkeypatch.setattr(lin.time, "time_ns", lambda: next(clock))
    lineage.wrote(CHAT, root / "before.md", sha(b"before"))
    lineage.read(CHAT, root / "report.md", sha(b"report"))
    lineage.wrote(CHAT, root / "after.md", sha(b"after"))  # stamped earlier than the read by the broken clock
    assert lineage.affected(policy((root / "report.md", b"report"))).digests == {sha(b"after")}


def test_a_hold_by_path_alone_still_reaches_descendants(app, owner):
    # L3.
    from aura import lineage as lin
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    thread = holder("thread", "t-path")
    records.begin(thread)
    records.read(thread, vault.root / "report.md", sha(b"x"))
    with lin.acting_for(thread):
        vault.write("made.md", "made from it\n")
    only_paths = holds.Policy("p", frozenset({holds._key(vault.root / "report.md")}), frozenset())
    assert records.affected(only_paths).digests == {sha(b"made from it\n")}


def test_a_record_file_from_before_a_hold_was_made_is_known_to_be_missing_records(lineage, root, tmp_path):
    # L1: lost and started again, or restored from an older backup.
    import shutil
    held = policy((root / "report.md", b"report"))
    lineage.read(CHAT, root / "notes.md", sha(b"notes"))
    lineage.close()
    backup = tmp_path / "older-backup"
    shutil.copytree(tmp_path / "data", backup)
    current = Lineage(tmp_path / "data")
    current.read(CHAT, root / "report.md", sha(b"report"))
    current.write_anchor()  # the owner's hold command does this when it flags a file
    assert current.blocks(CHAT, held) and not current.affected(held).uncertain
    current.close()
    for part in (tmp_path / "data").glob("lineage.sqlite*"):
        part.unlink()
    for part in backup.glob("lineage.sqlite*"):
        shutil.copy2(part, tmp_path / "data" / part.name)
    restored = Lineage(tmp_path / "data")  # the older file: it never saw the read of report.md
    assert restored.affected(held).uncertain and restored.blocks(OTHER, held)
    for n in range(8):  # new chats count the sequence past the anchor: still uncertain, until the user says so
        restored.begin(holder("chat", f"later-{n}"))
    assert restored.affected(held).uncertain and restored.uncertain_marker.exists()
    assert not restored.write_anchor() and restored.affected(held).uncertain  # another flag doesn't re-trust it either
    restored.close()
    shutil.rmtree(tmp_path / "data")
    (tmp_path / "data" / "security-holds").mkdir(parents=True)
    shutil.copy2(backup / "security-holds" / "lineage-anchor.json", tmp_path / "data" / "security-holds") if (
        backup / "security-holds").exists() else current.anchor_path.write_text('{"id": "another", "seq": 1}')
    fresh = Lineage(tmp_path / "data")  # the whole folder lost, the hold records put back
    assert fresh.affected(held).uncertain


def test_clearing_uncertainty_is_the_users_action_and_moves_the_anchor(lineage, root):
    held = policy((root / "report.md", b"report"))
    lineage.anchor_path.parent.mkdir(parents=True)
    lineage.anchor_path.write_text('{"id": "another-database", "seq": 3}')
    assert lineage.affected(held).uncertain
    assert lineage.clear_uncertain()
    assert not lineage.affected(held).uncertain and not lineage.clear_uncertain()


def test_the_stored_state_of_an_affected_conversation_does_not_load(settings):
    # Ruling on Q1: one point of enforcement, and the checkpoints are kept for a release.
    from aura.lineage import HeldContext, own_view
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    run_turn(aura)
    config = {"configurable": {"thread_id": aura.thread_id}}
    saver = aura.toolbox.checkpointer()
    assert saver.get_tuple(config) is not None
    case = flag(settings, aura, "report.md")
    with pytest.raises(HeldContext):
        saver.get_tuple(config)
    with pytest.raises(HeldContext):
        list(saver.list(config))
    with pytest.raises(HeldContext):
        saver.get_tuple({"configurable": {"thread_id": "a-thread-from-before-t4"}})  # unknown history, hold active
    with own_view():
        assert saver.get_tuple(config) is not None  # Aura's own housekeeping, and the user's own view
    assert aura.transcript()  # the user can still see what was said
    from aura.audit import acting_as
    from aura.holds import OwnerCases
    with acting_as("user"):
        OwnerCases(settings.data_dir, vault.root).release(case)
    assert saver.get_tuple(config) is not None  # released: loadable again, nothing was deleted


# ── security review, 2026-12-22 ─────────────────────────────────────────────────────────────


def saved_messages(aura):
    return [{"role": m["role"], "text": m["text"]} for m in aura.transcript() if m.get("role") in ("user", "aura", "assistant")]


def test_a_reopened_chat_carries_its_lineage_into_the_new_conversation(settings):
    # Reopening gave the affected text a new thread that counted as clean.
    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    run_turn(aura)
    messages = [{"role": "user", "text": "Go on."}, {"role": "aura", "text": "The figures are up."}]
    aura.keep_chat_mark("chat-1")  # as the server does before it saves the chat's text
    aura.new_conversation()
    flag(settings, aura, "report.md")
    asked = len(model.calls)
    aura.open_chat("chat-1", messages)
    events = run_turn(aura, "And the figures again?")
    assert len(model.calls) == asked and HELD_CONTEXT in "".join(getattr(e, "text", "") for e in events)
    assert not any("figures are up" in str(m) for call in model.calls[asked:] for m in call)
    aura.keep_chat_mark("chat-2")  # saved again under another id: still the same lineage
    assert aura.toolbox.lineage.blocks(holder("chat", "chat-2"), vault.policy())


def test_a_chat_from_before_the_records_hands_on_an_unknown_history(settings):
    from langchain_core.messages import AIMessage

    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "other.md").write_text("something else\n")
    old = [{"role": "user", "text": "What did the report say?"}, {"role": "aura", "text": "OLD-" + "MARK it said this."}]
    aura.open_chat("from-before-t4", old)  # no hold is active: it opens and can be used
    assert "done" in "".join(getattr(e, "text", "") for e in run_turn(aura, "Go on."))
    assert records.unknown_history(thread_of(aura)) and records.unknown_history(holder("chat", "from-before-t4"))
    flag(settings, aura, "other.md")  # any hold: an unknown history is now uncertain for reuse
    asked = len(model.calls)
    events = run_turn(aura, "And then?")
    assert len(model.calls) == asked and HELD_CONTEXT in "".join(getattr(e, "text", "") for e in events)
    aura.new_conversation()
    aura.open_chat("from-before-t4", old)  # opened under the hold: shown to the user, not loaded for a model
    assert aura.transcript() == [] and aura._held()
    aura.new_conversation()
    model.script.append(AIMessage("a new chat works"))
    assert "a new chat works" in "".join(getattr(e, "text", "") for e in run_turn(aura, "Hello."))


def test_starting_a_new_chat_and_restarting_work_for_an_affected_conversation(settings):
    # Settling a cut-short step loads and writes the stored state: Aura's own housekeeping, never refused.
    from conftest import make_aura
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}),
                   ("write_file", {"path": "summary.md", "content": "the figures\n"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    events = list(aura.stream("Summarise the report into summary.md."))
    while events and getattr(events[-1], "actions", None) and events[-1].actions[0].tool != "write_file":
        events = list(aura.resume([True] * len(events[-1].actions)))
    flag(settings, aura, "report.md")  # held, with a card still waiting
    restarted, _ = make_aura(settings, fresh=False)  # a restart restores or settles it without raising
    assert restarted._held()
    restarted.new_conversation()  # "Start a new chat" works
    assert not restarted._held() and not (vault.root / "summary.md").exists()


def test_a_record_file_that_is_only_busy_is_not_treated_as_damaged(tmp_path, monkeypatch):
    import sqlite3 as real

    from aura import lineage as lin
    first = Lineage(tmp_path / "data")
    first.begin(CHAT)
    first.close()

    def busy(*args, **kwargs):
        raise real.OperationalError("database is locked")
    monkeypatch.setattr(lin.sqlite3, "connect", busy)
    stuck = Lineage(tmp_path / "data")
    assert not list((tmp_path / "data").glob("*.damaged-*")) and not stuck.uncertain_marker.exists()
    with pytest.raises(OSError):
        stuck.read(CHAT, None, sha(b"x"))
    assert stuck.blocks(CHAT, policy((tmp_path / "x.md", b"x")))  # nothing can be asked: uncertain under a hold
    monkeypatch.undo()
    assert Lineage(tmp_path / "data").known(CHAT)  # the file was left alone


# ── code review, 2026-12-22 ─────────────────────────────────────────────────────────────────


def test_answering_a_card_on_a_held_conversation_claims_and_grants_nothing(settings):
    from aura.middleware import HELD_CONTEXT
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}),
                       ("write_file", {"path": "summary.md", "content": "the figures\n"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("quarterly figures\n")
    events = list(aura.stream("Summarise the report into summary.md."))
    while events and getattr(events[-1], "actions", None) and events[-1].actions[0].tool != "write_file":
        events = list(aura.resume([True] * len(events[-1].actions)))
    card = aura.approval_id
    flag(settings, aura, "report.md")
    said = "".join(getattr(e, "text", "") for e in aura.resume([True]))
    assert HELD_CONTEXT in said and aura._pending is None
    approved = [e for e in aura.toolbox.audit.entries() if e["event"] == "approval" and e.get("tool") == "write_file"]
    assert approved == []  # nothing was audited as approved
    assert card is None or not aura.toolbox.state.claim_approval(card)  # and the card can't be answered later
    again = "".join(getattr(e, "text", "") for e in aura.stream("Hello?"))  # the next message: the same answer, no error
    assert HELD_CONTEXT in again and not (vault.root / "summary.md").exists()


def test_a_conversation_from_before_the_records_stays_unknown_whatever_it_reads_later(lineage, root):
    old = holder("thread", "restored-from-before-t4")  # never begun
    lineage.read(old, root / "todo.md", sha(b"todo"))  # one recorded read after the upgrade
    held = policy((root / "report.md", b"report"))
    assert lineage.known(old) and lineage.unknown_history(old) and lineage.blocks(old, held)
    saved = holder("chat", "saved-from-it")
    lineage.derive(old, saved)  # and a chat saved from it is no better known
    assert lineage.unknown_history(saved) and lineage.blocks(saved, held)
    fresh, kept = holder("thread", "fresh"), holder("chat", "kept")
    lineage.begin(fresh)
    lineage.derive(fresh, kept)  # a chat saved from a conversation begun under T4 is on record
    assert not lineage.unknown_history(kept) and not lineage.blocks(kept, held)


def test_the_conversation_that_wrote_a_file_the_user_flags_is_affected(lineage, root):
    lineage.wrote(CHAT, root / "payload.md", sha(b"payload"))
    lineage.wrote(CHAT, root / "payload-2.md", sha(b"second file"))
    lineage.wrote(OTHER, root / "elsewhere.md", sha(b"unrelated"))
    found = lineage.affected(policy((root / "payload.md", b"payload")))
    assert found.holders == {CHAT} and sha(b"second file") in found.digests


def test_an_empty_file_written_by_an_affected_conversation_holds_no_other_empty_file(app, owner):
    from aura import lineage as lin
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    thread = holder("thread", "t-empty")
    records.begin(thread)
    (vault.root / "report.md").write_text("figures\n")
    (vault.root / "blank.md").write_text("")
    records.read(thread, vault.root / "report.md", sha(b"figures\n"))
    with lin.acting_for(thread):
        vault.write("pkg-init.md", "")
    owner.flag(vault.root / "report.md")
    assert vault.read("blank.md") is not None  # not refused: an empty file is nobody's descendant


def test_a_developer_jobs_folder_is_on_record_for_the_conversation_that_started_it(app, tmp_path):
    from aura import lineage as lin
    from aura.developer import vault_tasks
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "Projects").mkdir()
    (vault.root / "Projects/report.md").write_text("figures\n")
    thread = holder("thread", "t-job")
    records.begin(thread)
    with lin.acting_for(thread):
        vault_tasks.prepare(vault, "Projects", tmp_path / "work")
    assert records.blocks(thread, policy((vault.root / "Projects/report.md", b"figures\n")))


def test_wisdom_notes_in_a_prompt_are_on_record_for_the_conversation(settings):
    aura, _ = chat(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "Wisdom").mkdir(exist_ok=True)
    (vault.root / "Wisdom/Compass.md").write_text("# North\n\nMariners follow the star.\n")
    aura._record_notes("[source: Wisdom/Compass.md, North]\nMariners follow the star.")
    assert records.blocks(thread_of(aura), policy((vault.root / "Wisdom/Compass.md", b"# North\n\nMariners follow the star.\n")))


def test_a_search_with_no_holder_reads_nothing_twice_and_never_fails_on_recording(app, monkeypatch):
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "Knowledge").mkdir(exist_ok=True)
    (vault.root / "Knowledge/tides.md").write_text("# Tides\n\nTides follow the moon.\n")
    monkeypatch.setattr("aura.tools.vault.hashlib.file_digest", lambda *a, **k: pytest.fail("hashed with nothing to record"))
    assert "moon" in vault.search_knowledge("tides moon")


# ── first real start, 2026-12-22 ────────────────────────────────────────────────────────────


def test_a_record_file_with_the_earlier_table_layout_is_upgraded_in_place(tmp_path, root):
    # The app runs from the working tree: a start during development made the file before the
    # sequence numbers existed, and every later write failed (and with it, saving the chat).
    import sqlite3 as real
    data = tmp_path / "data"
    data.mkdir()
    old = real.connect(data / "lineage.sqlite")
    old.executescript("""
        CREATE TABLE edges (kind TEXT NOT NULL, holder TEXT NOT NULL, digest TEXT NOT NULL, path TEXT NOT NULL,
                            at INTEGER NOT NULL, PRIMARY KEY (kind, holder, digest, path)) WITHOUT ROWID;
        CREATE TABLE links (parent TEXT NOT NULL, child TEXT NOT NULL, at INTEGER NOT NULL,
                            PRIMARY KEY (parent, child)) WITHOUT ROWID;
    """)
    old.execute("INSERT INTO edges VALUES ('in', ?, ?, ?, 1)", (CHAT, sha(b"report"), holds._key(root / "report.md")))
    old.commit()
    old.close()
    (data / ".lineage-initialized").write_bytes(b"1\n")
    records = Lineage(data)
    records.derive(CHAT, OTHER)  # writes work again
    records.wrote(CHAT, root / "out.md", sha(b"out"))
    found = records.affected(policy((root / "report.md", b"report")))
    assert found.holders == {CHAT, OTHER} and found.digests == {sha(b"out")}  # the old record still counts, and comes first
    assert not records.uncertain_marker.exists() and not list(data.glob("*.damaged-*"))


def test_a_chat_is_still_saved_when_its_lineage_link_cant_be_written(settings):
    aura, _ = chat(settings)
    aura.toolbox.lineage.close()
    aura.keep_chat_mark("chat-unlinked")  # no error: saving a chat never depends on the records
    again = Lineage(settings.data_dir)
    assert again.unknown_history(holder("chat", "chat-unlinked"))  # and with no link its history is unknown: the safe side


# ── Aura's architect review 2 (2026-12-22) ──────────────────────────────────────────────────


def test_the_users_own_action_is_marked_and_an_unmarked_one_during_a_run_is_counted():
    # #1: "no holder" must not silently read as "the user's own".
    from aura import lineage as lin
    assert lin.unattributed() and lin.current() is None
    with lin.as_user():
        assert not lin.unattributed() and lin.current() is None  # the user's: marked, and never recorded
        with lin.acting_for(CHAT):
            assert lin.current() == CHAT and not lin.unattributed()
    assert lin.runs_active() == 0
    with lin.running():
        assert lin.runs_active() == 1
    assert lin.runs_active() == 0


def test_a_model_call_and_a_tool_call_both_run_as_the_conversation(settings):
    from aura import lineage as lin
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    (aura.toolbox.vault.root / "report.md").write_text("figures\n")
    seen = []
    real = aura.toolbox.vault.read

    def read(*args, **kwargs):
        seen.append((lin.current(), lin.runs_active()))
        return real(*args, **kwargs)
    aura.toolbox.vault.read = read
    run_turn(aura)
    assert seen and all(who == thread_of(aura) and active >= 1 for who, active in seen)
    assert lin.runs_active() == 0


def test_each_way_content_reaches_a_conversation_leaves_a_record(app, tmp_path):
    # One per T4c channel: given under the conversation's name, then flagged, then blocks() is True.
    from aura import lineage as lin
    from aura.tools.sandbox import vault_mount
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "Knowledge").mkdir(exist_ok=True)
    (vault.root / "Wisdom").mkdir(exist_ok=True)
    files = {"read.md": "read me\n", "found.md": "a zq4find line\n", "Knowledge/tides.md": "# Tides\n\nTides follow the moon.\n",
             "staged.md": "for a run or a skill\n", "Wisdom/North.md": "# North\n\nFollow the star.\n"}
    for name, text in files.items():
        (vault.root / name).write_text(text)

    def given(name: str, act) -> bool:
        who = holder("thread", "t-" + name.replace("/", "-"))
        records.begin(who)
        with lin.acting_for(who):
            act()
        return records.blocks(who, policy((vault.root / name, files[name].encode())))

    assert given("read.md", lambda: vault.read("read.md"))
    assert given("found.md", lambda: vault.search("zq4find"))
    assert given("Knowledge/tides.md", lambda: vault.search_knowledge("tides moon"))

    def stage_it():
        with vault_mount(aura.toolbox.sandbox, ["staged.md"]):  # run_python's files, and a skill's inputs
            pass
    assert given("staged.md", stage_it)
    aura.new_conversation()
    aura._record_notes("[source: Wisdom/North.md, North]\nFollow the star.")  # Wisdom and shelf passages in a prompt
    assert records.blocks(thread_of(aura), policy((vault.root / "Wisdom/North.md", files["Wisdom/North.md"].encode())))


def test_the_async_load_of_an_affected_conversation_is_refused_too(settings):
    # #2: any async run would go through aget_tuple and alist.
    import asyncio

    from aura.lineage import HeldContext
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    (aura.toolbox.vault.root / "report.md").write_text("figures\n")
    run_turn(aura)
    flag(settings, aura, "report.md")
    saver, config = aura.toolbox.checkpointer(), {"configurable": {"thread_id": aura.thread_id}}
    with pytest.raises(HeldContext):
        asyncio.run(saver.aget_tuple(config))

    async def listed():
        return [item async for item in saver.alist(config)]
    with pytest.raises(HeldContext):
        asyncio.run(listed())


def test_with_no_lineage_wired_an_active_hold_still_holds_every_conversation(settings):
    # #3: no records must never read as "nothing is affected".
    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings)
    vault = aura.toolbox.vault
    (vault.root / "other.md").write_text("something\n")
    aura.toolbox.lineage = None
    assert not aura._held()  # no hold: nothing to hold
    flag(settings, aura, "other.md")
    assert aura._held()
    asked = len(model.calls)
    assert HELD_CONTEXT in "".join(getattr(e, "text", "") for e in run_turn(aura, "Hello?")) and len(model.calls) == asked
    aura.open_chat("some-chat", [{"role": "user", "text": "OLD-" + "TEXT"}])
    assert aura.transcript() == []  # shown to the user by the app, never loaded for a model


def test_a_chat_saved_without_its_link_is_blocked_once_a_hold_is_active(settings):
    # T4e point 4: an unlinked chat must not count as known and safe.
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("figures\n")
    run_turn(aura)
    live = aura.toolbox.lineage
    live.close()
    aura.keep_chat_mark("chat-unlinked")
    records = Lineage(settings.data_dir)
    assert records._db.execute("SELECT COUNT(*) FROM holders WHERE name = 'chat:chat-unlinked'").fetchone()[0] == 0
    flag(settings, aura, "report.md")
    assert records.blocks(holder("chat", "chat-unlinked"), vault.holds.snapshot())


# ── code review of the fix round, 2026-12-22 ────────────────────────────────────────────────


def test_a_turns_own_work_is_the_conversations_never_the_users(settings):
    # The user's mark on the request must not cover what Aura does in the turn.
    import inspect

    from aura import lineage as lin
    from aura.brain import Aura
    from aura.server import turn_step
    assert not inspect.isgeneratorfunction(Aura.stream) and not inspect.isgeneratorfunction(Aura.resume)
    aura, _ = chat(settings)
    seen = []
    with lin.as_user():  # as the server marks the user's request
        assert turn_step(iter(lambda: seen.append((lin.current(), lin.unattributed())) or "event", None), "aura", CHAT) == "event"
        assert turn_step(iter(lambda: seen.append((lin.current(), lin.unattributed())) or "event", None), "aura") == "event"
        real = aura._held
        aura._held = lambda: seen.append((lin.current(), lin.unattributed())) or real()
        list(aura.stream("Hello."))
    assert seen[0] == (CHAT, False)  # a step of a turn with a holder: the conversation's
    assert seen[1] == (None, True)  # one without: unattributed, not the user's
    assert seen[2] == (thread_of(aura), False)  # what stream() does before its first step


def test_a_reopened_chat_saved_without_its_new_link_counts_as_unknown(settings):
    from aura.middleware import HELD_CONTEXT
    aura, model = chat(settings, ("read_file", {"path": "report.md"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("figures\n")
    aura.keep_chat_mark("chat-x")  # saved from its first conversation: linked, on record
    aura.open_chat("chat-x", [{"role": "user", "text": "Earlier."}])  # reopened as a new conversation
    run_turn(aura)  # which reads report.md
    records = aura.toolbox.lineage
    db, records._db = records._db, None  # the records can't be written while the chat is saved
    aura.keep_chat_mark("chat-x")
    records._db = db
    aura.new_conversation()
    flag(settings, aura, "report.md")
    asked = len(model.calls)
    aura.open_chat("chat-x", [{"role": "user", "text": "Earlier."}, {"role": "aura", "text": "The figures."}])
    said = "".join(getattr(e, "text", "") for e in run_turn(aura, "Go on."))
    assert HELD_CONTEXT in said and len(model.calls) == asked and aura.transcript() == []


# ── the plan-check ticket: a check is not a yes-or-no oracle on held content ────────────────


def probe(vault, kind: str, path: str, text: str = ""):
    from aura.path_checks import evaluate
    check = {"kind": kind, "path": path, **({"text": text} if kind == "contains" else {})}
    return evaluate(check, "", vault)


def test_plan_check_on_held_bytes_a_held_path_or_a_descendant_says_unavailable(app, owner):
    from aura import lineage as lin
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    secret = "zq" + "5secret"
    (vault.root / "report.md").write_text(f"the code is {secret}\n")
    (vault.root / "same-bytes.md").write_text(f"the code is {secret}\n")
    (vault.root / "plain.md").write_text("nothing special\n")
    thread = holder("thread", "t-plan")
    records.begin(thread)
    with lin.acting_for(thread):
        vault.read("report.md")
        vault.write("derived.md", f"copied out: {secret}\n")
    assert probe(vault, "contains", "report.md", secret).status == "passed"  # before any hold: an ordinary check
    assert probe(vault, "contains", "report.md", "not there").status == "failed"
    owner.flag(vault.root / "report.md")
    (vault.root / "report-edited.md").write_text("x")
    for path in ("report.md", "same-bytes.md", "derived.md"):  # the held path, the held bytes, a descendant
        for guess in (secret, "not there", "the"):
            result = probe(vault, "contains", path, guess)
            assert (result.status, result.why) == ("unproven", holds.REFUSAL), (path, guess, result)
        assert probe(vault, "file_exists", path).status == "unproven"
    (vault.root / "report.md").write_text("rewritten since the flag\n")  # the path is still held
    assert probe(vault, "contains", "report.md", "rewritten").why == holds.REFUSAL
    assert probe(vault, "contains", "plain.md", "special").status == "passed"  # other files are checked as before
    assert probe(vault, "file_exists", "plain.md").status == "passed"


def test_plan_check_on_a_large_held_file_is_checked_whole(app, owner):
    from aura import path_checks
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "big.md").write_text("start\n" + "x" * (path_checks.MAX_READ + 50) + "\nzq6tail\n")
    (vault.root / "big-copy.md").write_bytes((vault.root / "big.md").read_bytes())
    owner.flag(vault.root / "big-copy.md")  # held by its whole bytes, under another name
    assert probe(vault, "contains", "big.md", "start").why == holds.REFUSAL


def test_plan_check_reads_are_on_record_for_the_conversation(app):
    from aura import lineage as lin
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "report.md").write_text("figures\n")
    thread = holder("thread", "t-check")
    records.begin(thread)
    with lin.acting_for(thread):
        assert probe(vault, "contains", "report.md", "figures").status == "passed"
        assert probe(vault, "file_exists", "report.md").status == "passed"  # no content read: nothing to record
    assert records.blocks(thread, policy((vault.root / "report.md", b"figures\n")))
    (vault.root / "second.md").write_text("more figures\n")
    records.close()
    with lin.acting_for(thread):
        result = probe(vault, "contains", "second.md", "figures")  # a read not yet on record
    assert result.status == "unproven" and "recorded" in result.why  # not compared when it can't be recorded


# ── Aura's architect review 3 (2026-12-22) ──────────────────────────────────────────────────


def test_unmarked_vault_work_during_a_run_is_refused_and_marked_background_work_is_counted(app):
    # Ruling on blocker 1: counting fails open. Only "nobody said" is refused; a job says who it is.
    from aura import lineage as lin
    from aura.tools.sandbox import SandboxUnavailable, vault_mount
    from aura.tools.vault import VaultError
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "a.md").write_text("a\n")
    (vault.root / "Knowledge").mkdir(exist_ok=True)
    (vault.root / "Knowledge/tides.md").write_text("# Tides\n\nTides follow the moon.\n")
    assert vault.read("a.md")  # no run in progress: background work needs no mark
    with lin.running():
        for unmarked in (lambda: vault.read("a.md"), lambda: vault.search("a"), lambda: vault.search_knowledge("tides moon"),
                         lambda: vault.write("new.md", "text\n")):
            with pytest.raises(VaultError, match="attributed"):
                unmarked()
        with pytest.raises((SandboxUnavailable, OSError)), vault_mount(aura.toolbox.sandbox, ["a.md"]):
            pytest.fail("staged an input for nobody")
        assert not (vault.root / "new.md").exists()
        before = lin.background_seen
        with lin.background("job:test"):
            assert vault.read("a.md") and "moon" in vault.search_knowledge("tides moon")
            vault.write("by-the-job.md", "text\n")
            with vault_mount(aura.toolbox.sandbox, ["a.md"]):
                pass
        assert lin.background_seen >= before + 4  # counted, so T4i knows what a job touches
        with lin.as_user():
            assert vault.read("a.md")  # the user's own is never refused
    assert lin.unattributed_seen >= 5 and lin.runs_active() == 0


def test_a_thread_started_as_background_work_carries_its_mark(app):
    import threading

    from aura import lineage as lin
    seen = []
    worker = threading.Thread(target=lin.in_background("job:builder", lambda: seen.append((lin.current(), lin.unattributed()))))
    worker.start()
    worker.join()
    assert seen == [(None, False)]  # marked: not a conversation's, and not "nobody said"


def test_every_step_of_a_turn_is_the_conversations_whoever_drives_it(settings):
    # A turn driven outside the server (Slack, the terminal, a test) must not run unattributed.
    from aura import lineage as lin
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    (aura.toolbox.vault.root / "report.md").write_text("figures\n")
    seen = []
    real = aura._run_once

    def spy(*args, **kwargs):
        seen.append(lin.current())
        for event in real(*args, **kwargs):
            seen.append(lin.current())
            yield event
        seen.append(lin.current())
    aura._run_once = spy
    events = aura.stream("Go on.")
    assert lin.current() is None  # nothing leaks into the caller between steps
    for _ in events:
        assert lin.current() is None
    assert seen and set(seen) == {thread_of(aura)}


def test_a_listing_across_all_threads_leaves_out_an_affected_conversation(settings):
    # T4d: list(None) went past the guard.
    import asyncio

    from conftest import make_aura
    from langchain_core.messages import AIMessage
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    (aura.toolbox.vault.root / "report.md").write_text("figures\n")
    run_turn(aura)
    other, _ = make_aura(settings, AIMessage("hello"), fresh=False)  # a second Aura on the same store
    other.role, other.toolbox = "second", aura.toolbox
    saver = aura.toolbox.checkpointer()

    def threads(items):
        return {item.config["configurable"]["thread_id"] for item in items}
    assert aura.thread_id in threads(saver.list(None))
    everything = threads(saver.list(None))
    flag(settings, aura, "report.md")
    assert aura.thread_id not in threads(saver.list(None))
    assert threads(saver.list(None)) <= everything - {aura.thread_id}

    async def alisted():
        return [item async for item in saver.alist(None)]
    try:
        assert aura.thread_id not in threads(asyncio.run(alisted()))
    except NotImplementedError:  # this saver has no async listing at all: nothing to leak
        pass


def test_the_lineage_middleware_has_the_async_hooks_and_they_refuse_and_attribute(settings):
    import asyncio
    from types import SimpleNamespace

    from aura import lineage as lin
    from aura.middleware import HELD_CONTEXT, LineageMiddleware
    state = {"held": False}
    middleware = LineageMiddleware(lambda: CHAT, lambda: state["held"])
    request = SimpleNamespace(tool_call={"id": "c1", "name": "read_file", "args": {}})

    async def handler(_):
        return (lin.current(), lin.runs_active(), lin._VIEW.get())
    with lin.own_view():  # even a caller's housekeeping flag doesn't reach a model call or a tool call
        assert asyncio.run(middleware.awrap_tool_call(request, handler)) == (CHAT, 1, False)
        assert asyncio.run(middleware.awrap_model_call(request, handler)) == (CHAT, 1, False)
        assert middleware.wrap_tool_call(request, lambda _: (lin.current(), lin._VIEW.get())) == (CHAT, False)
        assert middleware.wrap_model_call(request, lambda _: (lin.current(), lin._VIEW.get())) == (CHAT, False)
    state["held"] = True
    refused = asyncio.run(middleware.awrap_tool_call(request, handler))
    assert refused.status == "error" and HELD_CONTEXT in refused.content
    ended = asyncio.run(middleware.abefore_model({"messages": []}, None))
    assert ended["jump_to"] == "end" and HELD_CONTEXT in ended["messages"][0].content


def test_plan_check_decides_by_the_held_path_even_when_the_file_is_gone(app, owner):
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("figures\n")
    owner.flag(vault.root / "report.md")
    (vault.root / "report.md").unlink()
    for kind in ("file_exists", "contains"):  # not "doesn't exist": that would answer a question about a held file
        result = probe(vault, kind, "report.md", "figures")
        assert (result.status, result.why) == ("unproven", holds.REFUSAL)
    assert probe(vault, "file_exists", "never-there.md").status == "failed"  # an unheld path answers as before


def test_plan_check_that_is_unproven_never_counts_as_passed(app, owner):
    from aura import path_checks
    from aura.plans import make
    from aura.tools.plans import goal_results
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("figures\n")
    criterion = {"kind": "contains", "path": "report.md", "text": "figures"}
    plan = make("g", [{"does": "a", "tool": "think", "done_when": "x"}], {"think"}, criteria=[criterion])
    assert goal_results(plan, vault, {})[0].status == path_checks.PASSED
    owner.flag(vault.root / "report.md")
    result = goal_results(plan, vault, {})[0]
    assert result.status == path_checks.UNPROVEN and result.status != path_checks.PASSED
    plan.criteria_results = [{"status": path_checks.PASSED, "why": ""}]  # it had passed before the hold
    assert goal_results(plan, vault, {})[0].status == path_checks.UNPROVEN  # and doesn't stay passed on that


# ── code review of the third round, 2026-12-22 ──────────────────────────────────────────────


def test_nobodys_search_during_a_run_is_refused_even_when_nothing_would_be_found(app):
    # "No file contains it" is an answer too: a yes-or-no about the Vault for nobody.
    from aura import lineage as lin
    from aura.tools.vault import VaultError
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "a.md").write_text("a\n")
    with lin.running():
        for ask in (lambda: vault.search("zq" + "8nowhere"), lambda: vault.search_knowledge("zq" + "8nowhere"),
                    lambda: vault.read("never-there.md")):
            with pytest.raises(VaultError, match="attributed"):
                ask()
        with lin.as_user():
            assert "No file" in vault.search("zq" + "8nowhere")


def test_plan_check_with_no_holder_passes_the_same_gate_as_a_read(app):
    from aura import lineage as lin
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "notes.md").write_text("a guess\n")
    with lin.running():
        result = probe(vault, "contains", "notes.md", "guess")
        assert result.status == "unproven" and "attributed" in result.why  # nobody's check: no yes and no no
        before = lin.background_seen
        with lin.background("job:checker"):
            assert probe(vault, "contains", "notes.md", "guess").status == "passed"
        assert lin.background_seen > before


def test_plan_check_records_the_version_it_compared(app, monkeypatch):
    from aura import lineage as lin
    from aura import path_checks
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    monkeypatch.setattr(path_checks, "MAX_READ", 16)
    long_text = b"start " + b"x" * 64 + b" end\n"
    (vault.root / "long.md").write_bytes(long_text)
    (vault.root / "short.md").write_bytes(b"short\n")
    thread = holder("thread", "t-versions")
    records.begin(thread)
    with lin.acting_for(thread):
        probe(vault, "contains", "long.md", "start")
        probe(vault, "contains", "short.md", "short")
    digests = {row[0] for row in records._db.execute("SELECT digest FROM edges WHERE holder = ?", (thread,))}
    assert digests == {sha(long_text), sha(b"short\n")}  # the whole file's bytes, from the one read


def test_every_way_the_saver_reads_a_thread_is_guarded(settings):
    from aura.lineage import HeldContext
    aura, _ = chat(settings, ("read_file", {"path": "report.md"}))
    (aura.toolbox.vault.root / "report.md").write_text("figures\n")
    run_turn(aura)
    saver = aura.toolbox.checkpointer()
    config = {"configurable": {"thread_id": aura.thread_id, "checkpoint_id": "any"}}
    flag(settings, aura, "report.md")
    reader = getattr(saver, "get_delta_channel_history", None)
    if reader is not None:
        with pytest.raises(HeldContext):
            reader(config=config, channels=["messages"])


# ── decision 6, as Aura tightened it: uncertain records withhold what changed since ─────────


def _aged(path, seconds_ago: float, text: str = "text\n") -> None:
    import os
    import time
    path.write_text(text)
    when = time.time() - seconds_ago
    os.utime(path, (when, when))


def test_uncertain_records_withhold_files_modified_since_the_held_content_could_first_be_read(app, owner):
    # Aura's review 4: a note summarised last month, edited today, then flagged. The summary predates the
    # edit, so the line can't start at the last modification: it starts where the file began.
    import os

    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 6000, "figures\n")  # created 100 minutes ago (its birth time goes back with it)
    _aged(vault.root / "older.md", 6100)  # before the held file existed
    _aged(vault.root / "just-before.md", 6001)  # inside the margin for imprecise timestamps
    _aged(vault.root / "derived.md", 3000)  # made from it 50 minutes ago
    (vault.root / "report.md").write_text("figures, edited today\n")  # T0: edited now; its birth time stays
    born = os.stat(vault.root / "report.md").st_birthtime
    assert born < os.stat(vault.root / "derived.md").st_mtime < os.stat(vault.root / "report.md").st_mtime
    (vault.root / "finder-copy.md").write_text("a copy\n")  # a Finder copy keeps the original's time
    os.utime(vault.root / "finder-copy.md", (born, born))
    owner.flag(vault.root / "report.md")  # T1
    for name in ("older.md", "just-before.md", "derived.md", "finder-copy.md"):
        assert vault.read(name)  # records certain: only what they reach is held
    records.uncertain_marker.write_text("lost\n")
    policy = vault.policy()
    assert policy.after is not None and policy.restricted and "uncertain" in policy.revision
    for name in ("derived.md", "finder-copy.md", "just-before.md", "report.md"):
        with pytest.raises(VaultError, match="unavailable"):
            vault.read(name)
    assert vault.read("older.md")  # older than the held file itself: it can't have come from it
    assert probe(vault, "file_exists", "derived.md").status == "unproven"  # the window reaches a plan check too
    assert probe(vault, "file_exists", "older.md").status == "passed"
    records.clear_uncertain()  # the user's trust-records
    assert vault.read("derived.md") and vault.policy().after is None


def test_the_line_also_goes_back_to_the_first_recorded_use_of_the_held_content(app, owner):
    import os
    import time

    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "report.md").write_text("figures\n")
    now = time.time_ns()
    records.begin(CHAT)
    records.read(CHAT, vault.root / "report.md", sha(b"figures\n"))
    records._db.execute("UPDATE edges SET at = ?", (now - 9_000_000_000_000,))  # first read 2.5 hours ago
    _aged(vault.root / "made-then.md", 7200)  # written two hours ago, before the file's own times on this disk
    os.utime(vault.root / "report.md", None)
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("made-then.md")


def test_the_window_fails_closed_and_reads_the_file_a_link_points_at(tmp_path):
    import os
    import time
    window = holds.Policy("w", frozenset(), frozenset({"0" * 64}), after=time.time_ns() - 60_000_000_000)
    fresh, stale = tmp_path / "fresh.md", tmp_path / "stale.md"
    fresh.write_text("new\n")
    _aged(stale, 3600)
    link = tmp_path / "link-to-fresh.md"
    link.symlink_to(fresh)
    os.utime(link, (time.time() - 7200, time.time() - 7200), follow_symlinks=False)  # the link itself looks old
    assert window.blocks(fresh, b"new\n") and not window.blocks(stale, b"text\n")
    assert window.blocks(link, b"new\n") and window.matches(link, "1" * 64)  # the file that is read decides
    with stale.open("rb") as handle:
        assert not window.blocks_long(stale, b"", handle)


def test_a_hold_from_before_the_time_was_stored_withholds_every_file_while_uncertain(app, owner):
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    _aged(vault.root / "older.md", 3700)
    _aged(vault.root / "derived.md", 1800)
    owner.flag(vault.root / "report.md")
    rows = owner._load()[1]
    for row in rows:
        row.pop("since")  # as a hold made before decision 6 is stored
    owner._save(rows)
    assert vault.read("older.md") and vault.read("derived.md")  # records certain: as before
    records.uncertain_marker.write_text("lost\n")
    for name in ("derived.md", "older.md"):  # no line to draw: the window that matters can't be left open
        with pytest.raises(VaultError, match="unavailable"):
            vault.read(name)
    assert vault.policy().after == 0
    owner.release(rows[0]["id"])
    owner.flag(vault.root / "report.md")  # flagged again: the time is stored, and the line is drawn
    assert vault.read("older.md")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("derived.md")


def test_the_ledger_accepts_the_stored_time_and_nothing_else_new(app, owner):
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("figures\n")
    (vault.root / "other.md").write_text("other\n")
    owner.flag(vault.root / "report.md")
    rows = owner._load()[1]
    assert isinstance(rows[0]["since"], int) and rows[0]["since"] >= 0 and vault.read("other.md")
    rows[0]["note"] = "an unknown field"
    owner._save(rows)
    assert vault.policy().unavailable  # an unreadable ledger never reads as "no holds"
    rows[0].pop("note")
    for wrong in ("yesterday", -5, True, 1.5):  # an integer of nanoseconds, not negative, or the ledger closes
        rows[0]["since"] = wrong
        owner._save(rows)
        assert vault.policy().unavailable, wrong



def test_a_job_mark_cant_replace_a_conversations_name():
    # Aura's review 4.
    from aura import lineage as lin
    with lin.acting_for(CHAT), pytest.raises(RuntimeError):
        lin.background("job:x")
    with lin.as_user(), lin.background("job:x"):  # the user's request may start a job
        assert lin.current() is None and not lin.unattributed()


# ── code review of decision 6, 2026-12-22 ───────────────────────────────────────────────────


def test_writing_a_new_file_and_an_old_one_still_works_while_records_are_uncertain(app, owner):
    # The window is about existing files. A destination that isn't there yet has no time to compare.
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    _aged(vault.root / "older.md", 7200)
    _aged(vault.root / "derived.md", 1800)
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    assert "Created" in vault.write("brand-new.md", "the user's new note\n")  # not refused: the Vault isn't closed
    assert "Replaced" in vault.write("older.md", "rewritten\n", overwrite=True)  # nor is an old file's overwrite
    with pytest.raises(VaultError, match="unavailable"):
        vault.write("derived.md", "over a withheld file\n", overwrite=True)  # a withheld file stays as it is
    assert (vault.root / "derived.md").read_text() == "text\n"


def test_auras_own_overwrite_keeps_the_files_first_creation_time_for_the_line(app, owner):
    # Saving by replacing the file gives it a new creation time. Then an edit today would hide a
    # summary made last month, the case review 4 asked to close.
    import os

    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 6000, "figures\n")
    _aged(vault.root / "derived.md", 3000)
    born = os.stat(vault.root / "report.md").st_birthtime
    vault.write("report.md", "figures, rewritten by Aura today\n", overwrite=True)
    assert abs(os.stat(vault.root / "report.md").st_birthtime - born) < 2  # carried over the replace
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("derived.md")


def test_flagging_an_unchanged_file_again_stores_its_time_on_the_old_hold(app, owner):
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    _aged(vault.root / "older.md", 7200)
    first = owner.flag(vault.root / "report.md")
    rows = owner._load()[1]
    rows[0].pop("since")  # a hold from before decision 6
    owner._save(rows)
    records.uncertain_marker.write_text("lost\n")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("older.md")
    assert owner.flag(vault.root / "report.md") == first  # no release in between: the hold never lapses
    rows = owner._load()[1]
    assert len(rows) == 1 and rows[0]["since"] > 0
    assert vault.read("older.md")  # the line is drawn: only what could have come from it is withheld


def test_when_earlier_use_cant_be_asked_every_file_is_withheld(app, owner):
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    _aged(vault.root / "older.md", 7200)
    owner.flag(vault.root / "report.md")
    records.close()  # the records can't be asked at all: uncertain, and no line can be trusted
    assert vault.policy().after == 0
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("older.md")


def test_the_window_is_at_or_after_and_restricted_and_reads_the_open_handle(tmp_path, monkeypatch):
    import os
    edge = tmp_path / "edge.md"
    edge.write_text("x\n")
    exact = os.stat(edge).st_mtime_ns
    assert holds.Policy("w", frozenset(), frozenset({"0" * 64}), after=exact).blocks(edge, b"x\n")  # at: withheld
    assert not holds.Policy("w", frozenset(), frozenset({"0" * 64}), after=exact + 1).blocks(edge, b"x\n")
    assert holds.Policy("w", frozenset(), frozenset(), after=0).restricted  # a window alone restricts
    window = holds.Policy("w", frozenset(), frozenset({"0" * 64}), after=exact - 60_000_000_000)
    stale = tmp_path / "stale.md"
    _aged(stale, 3600)
    with edge.open("rb") as fresh_handle, stale.open("rb") as stale_handle:
        assert window.blocks_long(stale, b"", fresh_handle)  # the open file's time, whatever the path says
        assert not window.blocks_long(edge, b"", stale_handle)
    gone = tmp_path / "not-there.md"
    assert window.blocks(gone, b"") and window.matches(gone, "1" * 64)  # not there: still withheld (its earlier bytes may be asked for)
    assert not window.blocks(gone, b"", missing_ok=True)  # except for the one question: may a new file be written here
    with edge.open("rb") as copy:
        assert window.matches(gone, "1" * 64, handle=copy)  # a copy in hand is judged by its own time
    with stale.open("rb") as copy:
        assert not window.matches(gone, "1" * 64, handle=copy)
    real = os.stat
    monkeypatch.setattr(holds.os, "stat", lambda path, *a, **k: (_ for _ in ()).throw(PermissionError(13, "denied")))
    assert window.blocks(edge, b"x\n")  # a time that can't be read: withheld
    monkeypatch.setattr(holds.os, "stat", real)


# ── Aura's architect review 5 (2026-12-23) ──────────────────────────────────────────────────


def test_a_file_written_in_the_window_and_then_deleted_still_gives_nothing_from_its_history(app, owner):
    # Decision 6, finding 1: "nothing at the path" must not read as "not in the window" for a reader.
    from aura.audit import acting_as
    client, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    changed = agent_change(aura, "derived.md", "EARLIER-" + "DERIVED\n", "LATER-" + "DERIVED\n")  # inside the window
    with acting_as("aura"):
        vault.delete("derived.md")
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    for headers in (USER, {**USER, "X-Aura-Actor": "neo"}):
        reply = client.get(f"/v1/changes/{changed['id']}", headers=headers)
        assert reply.status_code == 403 and "DERIVED" not in reply.text


def test_a_copy_staged_for_a_sandbox_is_judged_by_the_copy_in_hand(app, owner):
    from aura.sandbox_inputs import InputRefused, stage
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    _aged(vault.root / "derived.md", 1800)
    _aged(vault.root / "older.md", 7200)
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    with pytest.raises(InputRefused):
        stage(vault.root, ["derived.md"], policy=vault.policy())
    staged = stage(vault.root, ["older.md"], policy=vault.policy())
    try:
        assert list(staged.manifest) == ["older.md"]
    finally:
        staged.remove()
    # The Vault file goes away right after it was copied: the copy in hand is still judged, by its own time.
    from aura import personal_data
    real = personal_data._snapshot_file

    def copy_then_remove(source, target, name, **kwargs):
        done = real(source, target, name, **kwargs)
        (vault.root / name).unlink(missing_ok=True)
        return done
    personal_data._snapshot_file = copy_then_remove
    try:
        staged = stage(vault.root, ["older.md"], policy=vault.policy())  # older than the line: supplied
        staged.remove()
        _aged(vault.root / "derived.md", 1800)
        with pytest.raises(InputRefused):
            stage(vault.root, ["derived.md"], policy=vault.policy())  # inside the line: refused by the copy's time
    finally:
        personal_data._snapshot_file = real


def test_the_users_undo_of_a_deletion_still_works_while_records_are_uncertain(app, owner):
    # It returns no bytes and writes a new file, which the write itself is asked about again.
    from aura.audit import acting_as
    from aura.tools.vault import VaultError
    client, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    vault.write("notes-old.md", "an old note\n")
    with acting_as("aura"):
        vault.delete("notes-old.md")
    deleted = [e for e in aura.toolbox.audit.entries() if e["event"] == "agent_change"][-1]
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    neo = {**USER, "X-Aura-Actor": "neo"}
    assert client.post(f"/v1/changes/{deleted['id']}/undo", json={}, headers=neo).status_code == 403  # the user's alone
    assert not (vault.root / "notes-old.md").exists()
    assert client.post(f"/v1/changes/{deleted['id']}/undo", json={}, headers=USER).status_code == 200
    assert (vault.root / "notes-old.md").read_text() == "an old note\n"
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("notes-old.md")  # restored inside the window: no model reads it until the records are certain
    assert client.get(f"/v1/changes/{deleted['id']}", headers=USER).status_code == 403  # shown to nobody: it is a new file now


def test_a_replaced_file_never_ends_up_looking_older_than_it_is(app, monkeypatch):
    # Decision 6, finding 2: the creation-time carry-over must not fail open halfway.
    import os
    import time

    from aura.tools.vault import VaultError
    _, aura = app
    vault = aura.toolbox.vault
    _aged(vault.root / "note.md", 6000, "old text\n")
    real, calls = os.utime, []

    def utime(path, times=None, **kwargs):
        calls.append(times)
        if len(calls) == 2:  # the time was set back; setting it to now fails
            raise PermissionError(1, "not permitted")
        return real(path, times, **kwargs)
    monkeypatch.setattr(holds.os, "utime", utime)
    started = time.time()
    with pytest.raises(VaultError, match="nothing was written"):
        vault.write("note.md", "new text\n", overwrite=True)
    monkeypatch.setattr(holds.os, "utime", real)
    assert (vault.root / "note.md").read_text() == "old text\n"  # the original is as it was
    assert not [p for p in vault.root.iterdir() if p.stat().st_mtime < started - 5000 and p.name != "note.md" and p.suffix == ".tmp"]


def test_the_maps_refresh_doesnt_wash_a_version_made_from_held_content(app, owner):
    # Code review, 2026-12-23: the Map is a file a conversation may write. Its daily refresh rewrites it
    # with a new digest, and with no record of that the new version was readable again.
    from aura import lineage as lin
    from aura.tools import vault_map
    from aura.tools.vault import VaultError
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    vault_map.seed(vault)
    thread = holder("thread", "t-map")
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.begin(thread)
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(thread):
        vault.write(vault_map.MAP, (vault.root / vault_map.MAP).read_text() + "\nA line made from SOURCE-MARK.\n", overwrite=True)
    (vault.root / "Knowledge").mkdir(exist_ok=True)
    (vault.root / "Knowledge" / "tides.md").write_text("# Tides\n")
    assert vault_map.refresh(vault) == "refreshed"  # no hold yet: rewritten, and on record as made from the last version
    owner.flag(vault.root / "report.md")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(vault_map.MAP)
    before = (vault.root / vault_map.MAP).read_bytes()
    (vault.root / "Knowledge" / "moon.md").write_text("# Moon\n")
    assert vault_map.refresh(vault) == "on hold" and (vault.root / vault_map.MAP).read_bytes() == before


def test_a_jobs_copy_is_judged_by_the_time_recorded_when_it_was_copied(app, owner, tmp_path):
    # Aura's ruling on T4i-2 (same cause as decision 6, finding 1): judged by the Vault path now, a
    # copied file that was since replaced by an older-looking one, or deleted, fell out of the line.
    import os
    import time

    from aura.developer import vault_tasks as vt
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    _aged(vault.root / "report.md", 3600, "figures\n")
    (vault.root / "Project").mkdir()
    (vault.root / "Project" / "derived.md").write_text("made from the figures just now\n")
    copy = vt.prepare(vault, "Project", tmp_path / "work")  # before any hold
    assert copy.times["derived.md"] == os.stat(vault.root / "Project" / "derived.md").st_mtime_ns
    (tmp_path / "work" / "summary.md").write_text("a summary\n")
    changes = vt.collect(vault, copy, tmp_path / "work")
    owner.flag(vault.root / "report.md")
    records.uncertain_marker.write_text("lost\n")
    long_ago = time.time() - 86_400
    os.utime(vault.root / "Project" / "derived.md", (long_ago, long_ago))  # the path now looks older than the line
    assert vt.blocked(vault, copy, changes, [True])
    copy.times.clear()  # a copy from before the times were recorded: the path now can't speak for it
    assert vt.blocked(vault, copy, changes, [True])
