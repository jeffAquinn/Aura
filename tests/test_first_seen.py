"""The first-seen record (the Windows design, phase W0, T4): decision 6 where the file system can't
carry a creation time over a save. Synthetic data only. No real owner prompt or live Vault.

On Linux nothing can set a file's creation time, so every save by replacing makes a file born now, and
a hold's line would start at the held file's last save: an edit today would hide what was made from
the file last month. The server records where each file it wrote began, and a hold's line starts
there, or at 0 for a file the record doesn't name. These tests turn the Mac's carrying off
(`holds.CARRIES_BIRTH`), so they say the same thing on the Mac and on Linux."""

import os
import shutil
import time

import pytest
from conftest import make_aura

from aura import first_seen, holds
from aura.audit import acting_as
from aura.holds import OwnerCases

MONTH = 30 * 24 * 3600


@pytest.fixture(autouse=True)
def as_on_linux(monkeypatch):
    monkeypatch.setattr(holds, "CARRIES_BIRTH", False)


@pytest.fixture
def aura(settings):
    return make_aura(settings)[0]


@pytest.fixture
def vault(aura):
    return aura.toolbox.vault


@pytest.fixture
def owner(settings, vault):
    with acting_as("user"):
        yield OwnerCases(settings.data_dir, vault.root)


def since(owner, path) -> int:
    owner.flag(path)
    return next(row["since"] for row in owner.active())


def aged(path, seconds=MONTH):
    """Set the file's last change back, as a file made a while ago has it."""
    then = time.time() - seconds
    os.utime(path, (then, then))


def made(vault, name="note.md") -> int:
    vault.write(name, "made by Aura")
    return os.stat(vault.root / name).st_mtime_ns


def test_a_file_aura_made_starts_its_line_when_it_was_made(vault, owner):
    before = time.time_ns()
    began = made(vault)
    assert before - 2_000_000_000 <= began <= time.time_ns()
    assert since(owner, vault.root / "note.md") == began


def test_an_edit_today_doesnt_move_the_line(vault, owner):
    # The case decision 6 guards: Aura rewrites a note it made a while ago. The line stays where the
    # note began, though its last change is now and it is a new file on disk, born now.
    began = made(vault)
    time.sleep(0.02)
    vault.write("note.md", "rewritten today", overwrite=True)
    time.sleep(0.02)
    vault.write("note.md", "and again", overwrite=True)
    assert os.stat(vault.root / "note.md").st_mtime_ns > began
    assert since(owner, vault.root / "note.md") == began


def test_a_file_changed_in_place_by_someone_else_keeps_its_line(vault, owner):
    began = made(vault)
    time.sleep(0.02)
    with open(vault.root / "note.md", "a") as handle:  # the same file, added to
        handle.write("\nand a line added in an editor")
    assert since(owner, vault.root / "note.md") == began


def test_a_renamed_file_keeps_its_line(vault, owner):
    # The record goes with the file, as a creation time does: Aura's own copies are made in a staging
    # folder that is then renamed into place.
    began = made(vault)
    os.replace(vault.root / "note.md", vault.root / "moved.md")
    assert since(owner, vault.root / "moved.md") == began


def test_a_copy_begins_where_its_source_did(vault, owner):
    # holds.fresh_copy, the one copy used for the Vault, also as shutil.copytree's copy_function into
    # a staging folder. A copy of a file the record doesn't name is as unknown as its source.
    began = made(vault, "folder/note.md")
    (vault.root / "folder" / "imported.md").write_text("from somewhere else")
    time.sleep(0.02)
    shutil.copytree(vault.root / "folder", vault.root / ".staging", copy_function=holds.fresh_copy)
    os.replace(vault.root / ".staging", vault.root / "copy")
    assert since(owner, vault.root / "copy" / "note.md") == began
    owner.flag(vault.root / "copy" / "imported.md")
    assert sorted(row["since"] for row in owner.active()) == [0, began]


def test_a_file_aura_never_made_starts_at_zero(vault, owner):
    # It arrived by an import, a restore or an editor: nothing says when its content began.
    (vault.root / "imported.md").write_text("from somewhere else")
    assert since(owner, vault.root / "imported.md") == 0


def test_another_file_put_in_its_place_starts_at_zero(vault, owner):
    # An old note moved onto a path Aura wrote, then edited. Its last change is after Aura's file
    # began, so only the file itself tells the two apart.
    made(vault)
    old = vault.root / "old.md"
    old.write_text("written last month")
    aged(old)
    os.replace(old, vault.root / "note.md")
    with open(vault.root / "note.md", "a") as handle:
        handle.write("\nedited today")
    assert since(owner, vault.root / "note.md") == 0


def test_what_aura_saves_over_a_file_it_never_made_stays_unknown(vault, owner):
    # What Aura writes there was made from the old note, so the new file must not begin now, nor
    # take the time of the file Aura once made at that path.
    made(vault)
    old = vault.root / "old.md"
    old.write_text("written last month")
    os.replace(old, vault.root / "note.md")
    vault.write("note.md", "the old note, rewritten by Aura", overwrite=True)
    assert since(owner, vault.root / "note.md") == 0


def test_a_last_change_before_the_record_starts_at_zero(vault, owner, settings):
    # Aura's rule on revision 2: a file whose last change is earlier than the time the server first
    # saw it wasn't seen from its beginning. (Setting a file's time back would do it on Linux; on the
    # Mac that moves the creation time too and the file is then another one, so the record is moved.)
    import sqlite3

    began = made(vault)
    db = sqlite3.connect(settings.data_dir / "security-holds" / first_seen.NAME, isolation_level=None)
    assert db.execute("UPDATE seen SET first = first + 10000000000 WHERE first = ?", (began,)).rowcount == 1
    db.close()
    assert owner.seen.first(vault.root / "note.md") == began + 10_000_000_000
    assert since(owner, vault.root / "note.md") == 0


def test_what_aura_saves_over_a_file_set_back_stays_unknown(vault, owner, settings):
    # An older version restored in place with its times kept is the same file with an earlier last
    # change: a hold on it starts at 0. One rewrite by Aura must not turn that into the record's time,
    # with a last change of now (code review, 2026-12-24).
    import sqlite3

    began = made(vault)
    db = sqlite3.connect(settings.data_dir / "security-holds" / first_seen.NAME, isolation_level=None)
    assert db.execute("UPDATE seen SET first = first + 10000000000 WHERE first = ?", (began,)).rowcount == 1
    db.close()
    vault.write("note.md", "rewritten by Aura", overwrite=True)
    assert owner.seen.first(vault.root / "note.md") is None
    assert since(owner, vault.root / "note.md") == 0


def test_what_aura_saves_over_a_file_whose_time_was_set_back_stays_unknown(vault, owner):
    # The same through the file's own time, as a restore does it. (On the Mac setting the time back
    # also makes it another file to the record; on Linux only the rule above catches it.)
    made(vault)
    aged(vault.root / "note.md")
    vault.write("note.md", "rewritten by Aura", overwrite=True)
    assert since(owner, vault.root / "note.md") == 0


def test_a_file_set_back_in_time_starts_at_zero(vault, owner):
    made(vault)
    aged(vault.root / "note.md")
    assert since(owner, vault.root / "note.md") == 0


def test_a_save_over_a_file_whose_creation_time_cant_be_read_stays_unknown(vault, owner, monkeypatch):
    # Something is there, and what it is can't be told: that is not "nothing there", so the new file
    # doesn't begin now.
    made(vault)
    real = first_seen.born_ns
    monkeypatch.setattr(first_seen, "born_ns", lambda target, dir_fd=None: None if str(target).endswith("/note.md") else real(target, dir_fd))
    vault.write("note.md", "rewritten", overwrite=True)
    monkeypatch.setattr(first_seen, "born_ns", real)
    assert since(owner, vault.root / "note.md") == 0


def test_a_file_said_twice_takes_what_was_said_last(vault, owner):
    # The same new file, first as following a file the record names and then one it doesn't: it is
    # left unknown, not left with the first answer.
    made(vault)
    (vault.root / "imported.md").write_text("from somewhere else")
    new = vault.root / ".new.tmp"
    new.write_text("x")
    owner.seen.follows(vault.root / "note.md", new)
    assert owner.seen.first(new) is not None
    owner.seen.follows(vault.root / "imported.md", new)
    assert owner.seen.first(new) is None


def test_a_record_that_cant_be_read_starts_at_zero(vault, owner, settings):
    made(vault)
    store = settings.data_dir / "security-holds" / first_seen.NAME
    assert store.is_file() and not store.stat().st_mode & 0o077
    store.write_bytes(b"not a database")
    assert since(owner, vault.root / "note.md") == 0


def test_a_record_that_cant_be_written_leaves_the_file_unknown_and_the_write_done(vault, owner, settings):
    store = settings.data_dir / "security-holds" / first_seen.NAME
    store.write_bytes(b"not a database")
    made(vault)
    assert (vault.root / "note.md").read_text() == "made by Aura"
    assert since(owner, vault.root / "note.md") == 0


def test_every_writer_that_saves_by_replacing_records_a_new_file(aura, vault, owner, settings):
    # Not only the Vault tool: the step they all share (holds.keep_birth_time) is called for a new
    # file too. A chat's file is one of them, rewritten after every turn.
    seen = owner.seen
    new, temporary = vault.root / "by-another-writer.md", vault.root / ".by-another-writer.md.tmp"
    temporary.write_text("first version")
    began = os.stat(temporary).st_mtime_ns
    holds.keep_birth_time(new, temporary)
    os.replace(temporary, new)
    assert seen.first(new) == began
    time.sleep(0.02)
    temporary.write_text("second version")
    holds.keep_birth_time(new, temporary)
    os.replace(temporary, new)
    assert seen.first(new) == began and since(owner, new) == began
    from aura.chats import ChatArchive

    path, tmp = vault.root / "Chats" / "a chat.md", vault.root / "Chats" / ".a chat.md.tmp"
    path.parent.mkdir(exist_ok=True)
    tmp.write_text("turn one")
    began = os.stat(tmp).st_mtime_ns
    ChatArchive._replace(tmp, path)
    assert seen.first(path) == began


def test_the_same_inode_given_to_a_later_file_is_not_the_file_recorded(vault, owner, monkeypatch):
    # A file is named by its inode and its creation time together. A file system hands a freed inode
    # number to a later file; that one was born at another moment and is not in the record.
    made(vault)
    path = vault.root / "note.md"
    real = first_seen.born_ns
    assert owner.seen.first(path) is not None
    monkeypatch.setattr(first_seen, "born_ns", lambda target, dir_fd=None: real(target, dir_fd) + 1)
    assert owner.seen.first(path) is None


def test_a_file_system_that_gives_no_creation_time_leaves_every_file_unknown(vault, owner, monkeypatch):
    monkeypatch.setattr(first_seen, "born_ns", lambda target, dir_fd=None: None)
    made(vault)
    assert since(owner, vault.root / "note.md") == 0


def test_the_creation_time_is_read_from_this_file_system(tmp_path):
    # On Linux through statx; on the Mac from the file's stat. By name, by open file and by folder
    # handle they agree, and a link is not followed.
    path = tmp_path / "file"
    before = time.time_ns()
    path.write_text("x")
    born = first_seen.born_ns(path)
    assert born is not None and before - 2_000_000_000 <= born <= time.time_ns()
    with open(path) as handle:
        assert first_seen.born_ns(handle.fileno()) == born
    folder = os.open(tmp_path, os.O_RDONLY)
    try:
        assert first_seen.born_ns("file", dir_fd=folder) == born
    finally:
        os.close(folder)
    time.sleep(0.02)
    (tmp_path / "link").symlink_to(path)
    assert first_seen.born_ns(tmp_path / "link") != born
    assert first_seen.born_ns(tmp_path / "missing") is None


def test_the_line_is_drawn_by_one_rule_that_a_hold_and_the_pcs_proof_both_call(monkeypatch):
    # holds.line_since (Aura's review, 2026-12-25: the PC's script had a copy of the rule). Both halves of
    # decision 6, on any machine.
    from pathlib import Path
    from types import SimpleNamespace as Stat

    second = 1_000_000_000
    held = Stat(st_mtime_ns=5 * second, st_birthtime=3.0)
    # Where a save carries the creation time: the earlier of creation and last change, and the record isn't asked.
    assert holds.line_since(held, 4 * second, carries_birth=True) == 3 * second
    assert holds.line_since(Stat(st_mtime_ns=2 * second, st_birthtime=3.0), None, carries_birth=True) == 2 * second
    assert holds.line_since(Stat(st_mtime_ns=5 * second), None, carries_birth=True) == 5 * second  # no creation time to read
    # Where it can't: the record, and 0 where there is none or the file was set back to before it.
    assert holds.line_since(held, 4 * second, carries_birth=False) == 4 * second
    assert holds.line_since(held, 5 * second, carries_birth=False) == 5 * second
    assert holds.line_since(held, None, carries_birth=False) == 0
    assert holds.line_since(held, 6 * second, carries_birth=False) == 0
    # A hold names neither: it follows the file system it is on.
    monkeypatch.setattr(holds, "CARRIES_BIRTH", False)
    assert holds.line_since(held, 4 * second) == 4 * second
    monkeypatch.setattr(holds, "CARRIES_BIRTH", True)
    assert holds.line_since(held, 4 * second) == 3 * second
    script = (Path(__file__).resolve().parents[1] / "scripts/pc-outside-edit.sh").read_text()
    assert "holds.line_since(os.stat(note), first, carries_birth=False)" in script and "first <= changed" not in script


def test_on_the_mac_nothing_is_recorded_and_the_line_is_the_creation_time(vault, owner, settings, monkeypatch):
    # The Mac's behaviour is what it was: the file system carries the creation time, and the record
    # isn't written or read.
    monkeypatch.setattr(holds, "CARRIES_BIRTH", True)
    if not hasattr(os.stat_result, "st_birthtime"):
        pytest.skip("needs a file system that carries a creation time over a save (macOS)")
    store = settings.data_dir / "security-holds" / first_seen.NAME
    store.unlink(missing_ok=True)  # what the fixture's start wrote while the carrying was off
    made(vault)
    vault.write("note.md", "rewritten", overwrite=True)
    assert not store.exists()
    info = os.stat(vault.root / "note.md")
    assert since(owner, vault.root / "note.md") == min(info.st_mtime_ns, int(info.st_birthtime * 1_000_000_000))


def test_a_save_by_folder_handle_is_recorded_too(vault, owner):
    # The Moments store saves through an open folder, by name: the same step, the same record.
    folder = os.open(vault.root, os.O_RDONLY)
    try:
        (vault.root / ".m.tmp").write_text("first")
        began = os.stat(vault.root / ".m.tmp").st_mtime_ns
        holds.keep_birth_time("m.json", ".m.tmp", dir_fd=folder)
        os.replace(".m.tmp", "m.json", src_dir_fd=folder, dst_dir_fd=folder)
        time.sleep(0.02)
        (vault.root / ".m.tmp").write_text("second")
        holds.keep_birth_time("m.json", ".m.tmp", dir_fd=folder)
        os.replace(".m.tmp", "m.json", src_dir_fd=folder, dst_dir_fd=folder)
    finally:
        os.close(folder)
    assert owner.seen.first(vault.root / "m.json") == began
