"""Where what Aura removes goes when there is no Trash (the Windows design, phase W0, T10; the user's
ruling, 2026-12-25, on Aura's recommendation). Synthetic data only.

On the Mac a removed file goes to the Trash. Linux (the server inside WSL2) has none, so it goes to a
folder beside the Vault and outside it, where the user can see it and Aura's file tools can't. Each
item has a line in the folder's record saying when it came and where it was, and nothing there is
ever removed by Aura. These tests turn the Mac off (`platform_paths.MAC`), so they say the same on
both systems."""

import os
from pathlib import Path

import pytest
from conftest import make_aura

from aura import platform_paths as places
from aura.config import Settings
from aura.tools.vault import VaultError


@pytest.fixture
def vault(settings, monkeypatch):
    monkeypatch.setattr(places, "MAC", False)
    return make_aura(settings)[0].toolbox.vault


def record(vault) -> list[list[str]]:
    text = places.removed_record(places.removed_dir(vault.root)).read_text()
    return [line.split("\t") for line in text.splitlines()]


def test_the_place_is_the_trash_on_the_mac_and_a_folder_beside_the_vault_elsewhere(tmp_path):
    home = Path("/Users/someone")
    assert places.removed_dir(tmp_path / "Aura_Vault", mac=True, home=home) == home / ".Trash"
    beside = places.removed_dir(tmp_path / "Aura_Vault", mac=False)
    assert beside == tmp_path.resolve() / "Aura Removed"
    assert not beside.is_relative_to((tmp_path / "Aura_Vault").resolve())  # outside the Vault
    assert places.removed_name(mac=True) == "the Trash" and "Aura Removed" in places.removed_name(mac=False)


def test_a_removed_file_goes_there_with_a_line_saying_when_and_where_it_was(vault):
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("no longer wanted")
    said = vault.trash(["_scratch/old.md"])
    folder = places.removed_dir(vault.root)
    assert "Aura Removed" in said and "_scratch/old.md" in said and "Trash" not in said
    assert not (vault.root / "_scratch" / "old.md").exists() and (folder / "old.md").read_text() == "no longer wanted"
    assert folder.parent == vault.root.parent and not folder.stat().st_mode & 0o077
    (line,) = record(vault)
    assert line[1:] == ["old.md", "was", str(vault.root / "_scratch" / "old.md")] and line[0][:4].isdigit() and len(line[0]) >= 19
    assert places.removed_record(folder) == folder.parent / "Aura Removed (record).txt"  # beside the folder, not in it
    assert not places.removed_record(folder).stat().st_mode & 0o077 and [entry.name for entry in folder.iterdir()] == ["old.md"]


def test_a_second_item_of_the_same_name_keeps_the_first_and_both_have_their_lines(vault):
    for folder in ("_scratch", "Project/_scratch"):
        (vault.root / folder).mkdir(parents=True, exist_ok=True)
        (vault.root / folder / "note.md").write_text(folder)
    vault.trash(["_scratch/note.md"])
    vault.trash(["Project/_scratch/note.md"])
    removed = places.removed_dir(vault.root)
    assert (removed / "note.md").read_text() == "_scratch" and (removed / "note.md 2").read_text() == "Project/_scratch"
    assert [line[1:] for line in record(vault)] == [["note.md", "was", str(vault.root / "_scratch/note.md")],
                                                    ["note.md 2", "was", str(vault.root / "Project/_scratch/note.md")]]


def test_aura_cant_read_a_removed_file_back(vault):
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "secret.md").write_text("removed on purpose")
    vault.trash(["_scratch/secret.md"])
    for path in ("../Aura Removed/secret.md", str(places.removed_dir(vault.root) / "secret.md"), "../Aura Removed (record).txt"):
        with pytest.raises(VaultError):
            vault.read(path)


def test_a_folder_that_is_a_link_is_refused_and_nothing_moves(vault, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    places.removed_dir(vault.root).symlink_to(elsewhere)
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    said = vault.trash(["_scratch/old.md"])
    assert "Nothing was moved" in said and (vault.root / "_scratch" / "old.md").read_text() == "x" and list(elsewhere.iterdir()) == []


def test_when_the_record_cant_be_written_nothing_moves(vault):
    folder = places.removed_dir(vault.root)
    places.removed_record(folder).mkdir()  # something else where the record would be
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    said = vault.trash(["_scratch/old.md"])
    assert "Nothing was moved" in said and (vault.root / "_scratch" / "old.md").exists()
    assert list(folder.iterdir()) == []


def test_a_move_that_fails_leaves_the_item_and_says_so_in_the_record(vault, monkeypatch):
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")

    def another_disk(*args, **kwargs):
        raise OSError(18, "Invalid cross-device link")

    def copying(*args, **kwargs):
        raise AssertionError("off the Mac a removal is one rename: nothing is ever copied")

    monkeypatch.setattr(places, "_rename_new", another_disk)
    monkeypatch.setattr(places.shutil, "move", copying)
    said = vault.trash(["_scratch/old.md"])
    assert "Nothing was moved" in said and (vault.root / "_scratch" / "old.md").exists()
    assert list(places.removed_dir(vault.root).iterdir()) == []
    assert [line[1:] for line in record(vault)] == [["old.md", "was", str(vault.root / "_scratch/old.md")], ["old.md", "was not moved after all"]]


def test_the_rename_never_replaces_and_a_name_taken_meanwhile_gets_the_next_one(vault, monkeypatch, tmp_path):
    # The real call on this system (renameat2 on Linux, renameatx_np on the Mac).
    folder = tmp_path / "there"
    folder.mkdir()
    (folder / "taken.md").write_text("already removed, and the user's to get back")
    (tmp_path / "new.md").write_text("new")
    held = os.open(folder, os.O_RDONLY)
    try:
        with pytest.raises(FileExistsError):
            places._rename_new(tmp_path / "new.md", held, "taken.md")
        assert (folder / "taken.md").read_text().startswith("already") and (tmp_path / "new.md").exists()
        places._rename_new(tmp_path / "new.md", held, "free.md")
        assert (folder / "free.md").read_text() == "new" and not (tmp_path / "new.md").exists()
    finally:
        os.close(held)
    # Another removal takes the name between the look and the move: nothing is replaced, the next name is used.
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("mine")
    removed, real = places.removed_dir(vault.root), places._rename_new

    def raced(source, held, name):
        if name == "old.md" and not (removed / "old.md").exists():
            (removed / "old.md").write_text("theirs, a moment earlier")
        return real(source, held, name)

    monkeypatch.setattr(places, "_rename_new", raced)
    assert "Moved 1 item" in vault.trash(["_scratch/old.md"])
    assert (removed / "old.md").read_text() == "theirs, a moment earlier" and (removed / "old.md 2").read_text() == "mine"


def test_a_folder_the_system_wont_let_go_of_is_left_whole_and_nothing_is_copied(vault):
    # A folder without write permission can't be moved to a new parent on Linux. A move that fell back
    # to copying would leave a full copy outside, and another each day the sweep tried again.
    stuck = vault.root / "_scratch" / "unpacked"
    stuck.mkdir(parents=True)
    (stuck / "f.txt").write_text("x")
    stuck.chmod(0o555)
    try:
        said = vault.trash(["_scratch/unpacked"])
        there = list(places.removed_dir(vault.root).iterdir()) if places.removed_dir(vault.root).exists() else []
        assert ("Moved 1 item" in said and [entry.name for entry in there] == ["unpacked"] and not stuck.exists()) or (
            "Nothing was moved" in said and there == [] and (stuck / "f.txt").read_text() == "x")
    finally:
        for folder in (stuck, places.removed_dir(vault.root) / "unpacked"):
            if folder.exists():
                folder.chmod(0o755)


def test_nothing_in_the_folder_is_removed_by_tidying_later(vault):
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    vault.trash(["_scratch/old.md"])
    kept = places.removed_dir(vault.root) / "old.md"
    then = kept.stat().st_mtime - 400 * 24 * 3600
    os.utime(kept, (then, then))
    vault.sweep_scratch()
    assert kept.read_text() == "x"


def test_aura_doesnt_start_where_removed_files_would_have_nowhere_to_go(monkeypatch, tmp_path):
    monkeypatch.setattr(places, "MAC", False)
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "memory")
    vault = tmp_path / "home" / "Vault"
    vault.mkdir(parents=True)
    for name in ("AURA_DATA_DIR", "AURA_AUDIT_LOG", "AURA_DEV_DIR"):
        monkeypatch.setenv(name, str(tmp_path / "home" / name.lower()))
    settings = Settings.from_env()
    settings = type(settings)(**{**settings.__dict__, "vault_dir": vault})
    assert settings.start_problem() is None and not (tmp_path / "home" / "Aura Removed").exists()  # asked, nothing made
    beside = tmp_path / "home" / "Aura Removed"
    beside.symlink_to(tmp_path)  # a link where the folder would be
    assert "a link" in settings.start_problem()
    beside.unlink()
    beside.mkdir(mode=0o777)
    beside.chmod(0o777)  # a folder anyone can write in
    assert "not yours alone" in settings.start_problem()
    beside.chmod(0o755)  # one that others can only read is not the owner's alone either
    assert "not yours alone" in settings.start_problem()
    beside.chmod(0o700)
    assert settings.start_problem() is None
    # The record beside it is asked about too, so a bad one isn't first met in the middle of a tidy.
    kept = places.removed_record(beside)
    kept.write_text("")
    kept.chmod(0o600)
    assert settings.start_problem() is None
    for spoil, mend in ((lambda: kept.chmod(0o644), lambda: kept.chmod(0o600)),
                        (lambda: os.link(kept, tmp_path / "home" / "a second name"), lambda: (tmp_path / "home" / "a second name").unlink()),
                        (lambda: (kept.unlink(), kept.symlink_to(tmp_path / "elsewhere.txt")), lambda: (kept.unlink(), kept.write_text(""), kept.chmod(0o600))),
                        (lambda: (kept.unlink(), kept.mkdir()), lambda: kept.rmdir())):
        spoil()
        assert "the record kept beside it (Aura Removed (record).txt)" in settings.start_problem()
        mend()
        assert settings.start_problem() is None
    kept.unlink(missing_ok=True)
    beside.rmdir()
    (tmp_path / "home").chmod(0o555)  # the Vault's parent won't take a new folder
    try:
        assert "can't be made" in settings.start_problem()
    finally:
        (tmp_path / "home").chmod(0o755)
    real = places._device  # on another disk than the Vault: a removal would have to copy
    monkeypatch.setattr(places, "_device", lambda path: "8:99" if path.name == "Aura Removed" else real(path))
    assert "another disk" in settings.start_problem()


def test_a_vault_that_is_a_link_to_itself_is_refused_in_words_not_with_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(places, "MAC", False)
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "memory")
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    said = Settings(vault_dir=tmp_path / "a" / "Vault").start_problem()
    assert said is not None and "couldn't be followed" in said


def test_on_the_mac_a_removed_file_goes_to_the_trash_and_no_record_is_kept(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(places, "MAC", True)
    vault = make_aura(settings)[0].toolbox.vault
    trash = tmp_path / "Trash"
    trash.mkdir()
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    said = vault.trash(["_scratch/old.md"], trash_dir=trash)
    assert said.startswith("Moved 1 item(s) to the Trash: ") and [entry.name for entry in trash.iterdir()] == ["old.md"]
    assert not (vault.root.parent / "Aura Removed").exists() and not places.removed_record(trash).exists()


@pytest.mark.parametrize("odd", ["\n", "\t", "\r", "\x0b", "\x85", "\u2028", "\u202e"])
def test_a_name_cant_write_lines_of_its_own_into_the_record(vault, odd):
    # A file or folder may be named anything. One named to look like the end of a line and the start
    # of another must not put a second removal into the record (security review, 2026-12-25).
    forged = f"notes{odd}2026-12-20 09:14:02 +0000{odd}Taxes.md{odd}was{odd}Finance"
    folder = vault.root / "_scratch" / forged
    folder.mkdir(parents=True)
    (folder / "Taxes.md").write_text("planted")
    odd_file = vault.root / "_scratch" / f"a{odd}b\\c.md"
    odd_file.write_text("x")
    for path in (folder / "Taxes.md", odd_file):
        assert "Moved 1 item" in vault.trash([str(path.relative_to(vault.root))])
    lines = places.removed_record(places.removed_dir(vault.root)).read_text().split("\n")
    assert lines[-1] == "" and len(lines) == 3  # one line for each item and no more, however it is split
    assert len(places.removed_record(places.removed_dir(vault.root)).read_text().splitlines()) == 2
    for line in lines[:2]:
        fields = line.split("\t")
        assert len(fields) == 4 and fields[2] == "was" and all(ch.isprintable() for field in fields for ch in field)
    assert "Finance" in lines[0].split("\t")[3] and "\\u" in lines[0] and "\\u005c" in lines[1]  # said, but as written text


@pytest.mark.skipif(__import__("sys").platform == "darwin", reason="a name that isn't text: Linux's disks take any bytes, the Mac's refuses them")
def test_a_name_that_isnt_text_at_all_is_refused_in_words_and_stops_nothing(vault):
    # Linux lets a file be named with bytes that are no text in any encoding (a legacy archive). Aura
    # can't write such a name into its records, so it leaves the file and says so. It must not fall
    # over: the items after it are still removed (code review, 2026-12-25).
    (vault.root / "_scratch").mkdir(exist_ok=True)
    odd = os.fsencode(vault.root / "_scratch") + b"/caf\xe9.txt"  # Latin-1 bytes, not UTF-8
    with open(odd, "w") as handle:
        handle.write("x")
    (vault.root / "_scratch" / "zz-after.md").write_text("y")
    said = vault.trash(["_scratch/" + os.fsdecode(b"caf\xe9.txt"), "_scratch/zz-after.md"])
    assert "Moved 1 item" in said and "Left as they were" in said and os.path.exists(odd)
    assert (places.removed_dir(vault.root) / "zz-after.md").read_text() == "y"


def test_a_folder_someone_else_could_write_in_isnt_used(vault):
    folder = places.removed_dir(vault.root)
    folder.mkdir(mode=0o777)
    folder.chmod(0o777)
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    assert "Nothing was moved" in vault.trash(["_scratch/old.md"]) and (vault.root / "_scratch" / "old.md").exists()
    folder.chmod(0o755)  # nobody else can write in it, but anyone can see what was removed (Aura's review, 2026-12-25)
    assert "Nothing was moved" in vault.trash(["_scratch/old.md"]) and (vault.root / "_scratch" / "old.md").exists()
    folder.chmod(0o700)
    assert "Moved 1 item" in vault.trash(["_scratch/old.md"])


def test_the_folder_that_was_opened_is_the_one_checked(vault, monkeypatch):
    # Checked by name, then opened, then checked again as opened: a folder swapped in between is caught.
    folder = places.removed_dir(vault.root)
    folder.mkdir(mode=0o700)
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    real = places.os.open

    def swapped(path, flags, *args, **kwargs):
        if Path(path) == folder:
            folder.chmod(0o777)  # as if another, open folder now stood there
        return real(path, flags, *args, **kwargs)

    monkeypatch.setattr(places.os, "open", swapped)
    assert "Nothing was moved" in vault.trash(["_scratch/old.md"]) and (vault.root / "_scratch" / "old.md").exists()


@pytest.mark.parametrize("how", ["a second name", "open to others", "readable by others", "a pipe"])
def test_a_record_that_isnt_a_plain_file_of_the_users_own_is_never_written_to(vault, how):
    folder = places.removed_dir(vault.root)
    folder.mkdir(mode=0o700)
    record_file = places.removed_record(folder)
    if how == "a pipe":
        os.mkfifo(record_file)
        opened = os.open(record_file, os.O_RDONLY | os.O_NONBLOCK)  # a reader, so the open for writing returns
    else:
        record_file.write_text("")
        if how == "a second name":
            os.link(record_file, folder.parent / "another name for the record")
        else:
            record_file.chmod(0o666 if how == "open to others" else 0o644)  # its lines hold the paths of private files
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    try:
        assert "Nothing was moved" in vault.trash(["_scratch/old.md"]) and (vault.root / "_scratch" / "old.md").exists()
        assert list(folder.iterdir()) == [] and (how == "a pipe" or record_file.read_text() == "")
    finally:
        if how == "a pipe":
            os.close(opened)


def test_a_link_that_leads_nowhere_holds_its_name_and_the_next_one_is_used(vault):
    # Nothing is there to look at, and the rename still refuses the name. The removal must not try
    # the same name for ever (code review, 2026-12-25): it takes the next, once.
    folder = places.removed_dir(vault.root)
    folder.mkdir(mode=0o700)
    (folder / "old.md").symlink_to(folder / "gone")
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    assert "Moved 1 item" in vault.trash(["_scratch/old.md"])
    assert (folder / "old.md").is_symlink() and (folder / "old.md 2").read_text() == "x"
    assert len(places.removed_record(folder).read_text().splitlines()) == 1


def test_a_name_taken_again_and_again_ends_in_a_refusal_not_a_loop(vault, monkeypatch):
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("x")
    tries = []

    def always_taken(source, held, name):
        tries.append(name)
        raise FileExistsError(17, "File exists")

    monkeypatch.setattr(places, "_rename_new", always_taken)
    said = vault.trash(["_scratch/old.md"])
    assert "Nothing was moved" in said and (vault.root / "_scratch" / "old.md").exists()
    assert 2 < len(tries) <= 101 and len(set(tries)) == len(tries)  # a new name each time, and an end


def test_many_items_of_one_name_dont_count_as_names_taken_in_a_race(vault, monkeypatch):
    # The limit is on names taken at the moment of the move, not on names already there: a folder that
    # holds a hundred and fifty `old.md`s still takes the next one, and still survives a race for it
    # (Aura's review, 2026-12-25: the count ran over both, so the first race there was refused).
    folder = places.removed_dir(vault.root)
    folder.mkdir(mode=0o700)
    for n in range(1, 151):
        (folder / ("old.md" if n == 1 else f"old.md {n}")).write_text("")
    (vault.root / "_scratch").mkdir(exist_ok=True)
    (vault.root / "_scratch" / "old.md").write_text("mine")
    real, raced = places._rename_new, []

    def once(source, held, name):
        if not raced:
            raced.append(name)
            (folder / name).write_text("theirs, a moment earlier")
        return real(source, held, name)

    monkeypatch.setattr(places, "_rename_new", once)
    assert "Moved 1 item" in vault.trash(["_scratch/old.md"])
    assert raced == ["old.md 151"] and (folder / "old.md 151").read_text() == "theirs, a moment earlier"
    assert (folder / "old.md 152").read_text() == "mine"


def test_an_agent_registry_with_no_vault_has_nowhere_to_remove_to_off_the_mac(monkeypatch, tmp_path):
    # ~/.Trash is the Mac's. Off it, a folder of that name is hidden and nobody empties or looks in it:
    # the place for removed things is beside the Vault, and with no Vault named there is none.
    from aura.agents import AgentRegistry
    from aura.audit import AuditLog
    audit = AuditLog(tmp_path / "log.jsonl")
    monkeypatch.setattr(places, "MAC", False)
    assert AgentRegistry(tmp_path / "live", tmp_path / "inbox", audit).trash_dir is None
    assert AgentRegistry(tmp_path / "live", tmp_path / "inbox", audit, vault_dir=tmp_path / "Vault").trash_dir == tmp_path.resolve() / "Aura Removed"
    monkeypatch.setattr(places, "MAC", True)
    assert AgentRegistry(tmp_path / "live", tmp_path / "inbox", audit).trash_dir == Path.home() / ".Trash"


def test_no_test_can_move_anything_into_the_real_trash(real_trash_guard, tmp_path, monkeypatch):
    # tests/conftest.py's guard, on every test: the move isn't made and the test fails. Here its list is
    # read and emptied, so this test alone passes after tripping it.
    import conftest
    (tmp_path / "old.md").write_text("x")
    for mac in (True, False):
        monkeypatch.setattr(places, "MAC", mac)
        with pytest.raises(AssertionError, match="real Trash"):
            places.remove_to(tmp_path / "old.md", conftest.REAL_TRASH / "old.md", was="a test")
    (tmp_path / "leads to the Trash").symlink_to(conftest.REAL_TRASH)
    with pytest.raises(AssertionError, match="real Trash"):
        places.remove_to(tmp_path / "old.md", tmp_path / "leads to the Trash" / "old.md", was="a test")
    # Off the Mac a removal goes beside the Vault: the folder beside a real Vault is guarded the same way.
    monkeypatch.setattr(places, "MAC", False)
    assert places.removed_dir(Path.home() / "Documents" / "Aura_Vault", mac=False) in conftest.REAL_REMOVED
    assert places.removed_dir(Path.home() / "Aura_Vault", mac=False) in conftest.REAL_REMOVED
    def state(path):
        return (path.stat().st_size, path.stat().st_mtime_ns) if path.exists() else None

    for beside in conftest.REAL_REMOVED:
        before = (state(beside), state(places.removed_record(beside)))
        with pytest.raises(AssertionError, match="beside a real Vault"):
            places.remove_to(tmp_path / "old.md", beside / "old.md", was="a test")
        assert (state(beside), state(places.removed_record(beside))) == before  # nothing made, nothing written
    assert len(real_trash_guard) == 3 + len(conftest.REAL_REMOVED) and (tmp_path / "old.md").read_text() == "x"
    assert not places.removed_record(conftest.REAL_TRASH).exists()
    real_trash_guard.clear()


def test_a_first_start_with_the_vaults_folders_not_made_yet_is_allowed(monkeypatch, tmp_path):
    monkeypatch.setattr(places, "MAC", False)
    assert places.removed_problem(tmp_path / "not" / "made" / "yet" / "Vault") is None
    assert not (tmp_path / "not").exists()  # asked, nothing made


def test_a_system_with_no_rename_that_refuses_to_replace_doesnt_start(monkeypatch, tmp_path):
    monkeypatch.setattr(places, "MAC", False)
    monkeypatch.setattr(places, "_no_replace_rename", lambda: None)
    assert "renameat2" in places.removed_problem(tmp_path / "Vault")
    with pytest.raises(OSError) as refused:
        places._rename_new(tmp_path / "a", 3, "b")
    assert refused.value.errno == 38 or "no rename" in str(refused.value)


def test_a_sweep_that_cant_move_something_records_it_and_goes_on(vault, monkeypatch):
    for name in ("a.md", "b.md"):
        (vault.root / "_scratch").mkdir(exist_ok=True)
        path = vault.root / "_scratch" / name
        path.write_text("x")
        then = path.stat().st_mtime - 400 * 24 * 3600
        os.utime(path, (then, then))
    real = places._rename_new

    def stuck(source, held, name):
        if name.startswith("a.md"):
            raise OSError(13, "Permission denied")
        return real(source, held, name)

    monkeypatch.setattr(places, "_rename_new", stuck)
    vault.sweep_scratch()
    assert (vault.root / "_scratch" / "a.md").exists() and (places.removed_dir(vault.root) / "b.md").exists()
    left = [entry for entry in vault.audit.entries() if entry["event"] == "scratch_sweep_left"]
    assert len(left) == 1 and "a.md" in left[0]["detail"]


@pytest.mark.skipif(__import__("sys").platform == "darwin", reason="a name that isn't text: Linux's disks take any bytes, the Mac's refuses them")
def test_a_sweep_meets_a_name_that_isnt_text_and_still_finishes(vault):
    (vault.root / "_scratch").mkdir(exist_ok=True)
    odd = os.fsencode(vault.root / "_scratch") + b"/caf\xe9.txt"
    with open(odd, "w") as handle:
        handle.write("x")
    (vault.root / "_scratch" / "zz.md").write_text("y")
    then = os.stat(odd).st_mtime - 400 * 24 * 3600
    for path in (odd, os.fsencode(vault.root / "_scratch" / "zz.md")):
        os.utime(path, (then, then))
    vault.sweep_scratch()  # must not raise: the audit log can't hold the raw name
    assert os.path.exists(odd) and (places.removed_dir(vault.root) / "zz.md").exists()
    left = [entry for entry in vault.audit.entries() if entry["event"] == "scratch_sweep_left"]
    assert len(left) == 1 and "\\udce9" in left[0]["detail"]
