"""The read-only source mirror in the Vault (ticket F4 of sop-md-audit.md), and Aura's ruling on it:
her tools read it and can't write it, it names its commit, and it never enters Neo's copy."""

import pytest

from aura import source_mirror
from aura.audit import AuditLog
from aura.developer import vault_tasks as vt
from aura.source_mirror import MirrorError, Tracked, blob_hash
from aura.tools.vault import SOURCE_MIRROR, Vault, VaultError

FILES = {"src/aura/a.py": b"print('a')\n", "docs/b.md": b"# B\n", "app/big.bin": b"x" * 10}


def _tracked(files=FILES):
    return [Tracked(path, blob_hash(data), len(data)) for path, data in files.items()]


def _written(tmp_path, files=FILES):
    target = tmp_path / "vault" / SOURCE_MIRROR
    target.parent.mkdir(parents=True, exist_ok=True)
    counts = source_mirror.write(target, _tracked(files), lambda item: files[item.path], "abc1234", "2026-12-09")
    return target, counts


def test_git_hashes_a_file_as_git_does():
    assert blob_hash(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"  # git's well-known empty blob
    assert blob_hash(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_the_commits_file_list_keeps_plain_files_only():
    listing = ("100644 blob aaaa 12\tsrc/a.py\0" "100755 blob bbbb 30\tscripts/run.sh\0"
               "120000 blob cccc 7\tlink\0" "160000 commit dddd -\tvendor/sub\0")
    assert source_mirror.parse_tree(listing) == (
        [Tracked("src/a.py", "aaaa", 12), Tracked("scripts/run.sh", "bbbb", 30)], ["link", "vendor/sub"])
    for bad in ("100644 blob aaaa 12\t../outside\0", "100644 blob aaaa 12\t/etc/passwd\0", "nonsense\0",
                "100644 blob aaaa 12\tMIRROR.md\0"):  # the mirror's own note needs that name
        with pytest.raises(MirrorError):
            source_mirror.parse_tree(bad)


def test_the_mirror_holds_the_commits_files_read_only_and_names_the_commit(tmp_path):
    target, counts = _written(tmp_path)
    assert counts == (3, 0)
    assert (target / "src/aura/a.py").read_bytes() == b"print('a')\n"
    assert not (target / "src/aura/a.py").stat().st_mode & 0o222  # no write bit for anyone
    note = (target / source_mirror.NOTE).read_text()
    assert "Status: generated mirror of the repository at commit `abc1234` (2026-12-09)" in note
    assert "3 tracked files" in note and "leaves this folder out" in note and "only when its folder is this one" in note
    assert source_mirror.check(target, _tracked(), "abc1234") == []
    left = sorted(p.name for p in target.parent.iterdir())
    assert left == [source_mirror.LOCK, SOURCE_MIRROR]  # no staging folder left beside it


def test_a_rewrite_replaces_the_whole_mirror_and_drops_files_the_commit_no_longer_has(tmp_path):
    target, _ = _written(tmp_path)
    later = {"src/aura/a.py": b"print('a2')\n", "docs/c.md": b"# C\n"}
    source_mirror.write(target, _tracked(later), lambda item: later[item.path], "def5678", "2026-12-10")
    assert not (target / "docs/b.md").exists() and (target / "docs/c.md").is_file()
    assert source_mirror.check(target, _tracked(later), "def5678") == []
    assert source_mirror.check(target, _tracked(later), "abc1234") == ["MIRROR.md doesn't name commit abc1234."]


def test_the_check_names_what_differs(tmp_path):
    target, _ = _written(tmp_path)
    (target / "src/aura/a.py").chmod(0o644)
    (target / "src/aura/a.py").write_bytes(b"print('edited')\n")
    (target / "docs/b.md").chmod(0o644)
    (target / "docs/b.md").unlink()
    (target / "stray.txt").write_text("x")
    problems = source_mirror.check(target, _tracked(), "abc1234")
    assert problems == ["missing: docs/b.md", "not in the commit: stray.txt", "differs from the commit: src/aura/a.py"]
    assert source_mirror.check(tmp_path / "nowhere" / SOURCE_MIRROR, _tracked(), "abc1234")[0].startswith("There is no mirror")


def test_a_file_that_does_not_match_its_hash_is_refused_and_nothing_is_left(tmp_path):
    target = tmp_path / "vault" / SOURCE_MIRROR
    target.parent.mkdir(parents=True)
    with pytest.raises(MirrorError, match="hash"):
        source_mirror.write(target, _tracked(), lambda item: b"tampered", "abc1234", "2026-12-09")
    assert [p.name for p in target.parent.iterdir()] == [source_mirror.LOCK]  # no mirror, no staging
    with pytest.raises(MirrorError, match="named"):
        source_mirror.write(tmp_path / "vault" / "Elsewhere", _tracked(), lambda item: FILES[item.path], "abc1234", "x")


def test_a_file_over_the_size_limit_is_listed_and_not_copied(tmp_path, monkeypatch):
    monkeypatch.setattr(source_mirror, "MAX_BYTES", 5)
    target, counts = _written(tmp_path)
    assert counts == (1, 2) and not (target / "app/big.bin").exists()  # only docs/b.md is 5 bytes or less
    assert "`app/big.bin` (10 bytes)" in (target / source_mirror.NOTE).read_text()
    assert source_mirror.check(target, _tracked(), "abc1234") == []


def test_auras_tools_read_the_mirror_and_never_write_it(tmp_path):
    """Aura's ruling: read-only access to the committed mirror."""
    target, _ = _written(tmp_path)
    vault = Vault(target.parent, AuditLog(tmp_path / "audit.jsonl"))
    assert "print('a')" in vault.read(f"{SOURCE_MIRROR}/src/aura/a.py")
    assert "a.py" in vault.search("print", folder=SOURCE_MIRROR)
    for attempt in (lambda: vault.write(f"{SOURCE_MIRROR}/src/aura/a.py", "changed", overwrite=True),
                    lambda: vault.write(f"{SOURCE_MIRROR}/new.md", "new"),
                    lambda: vault.delete(f"{SOURCE_MIRROR}/docs/b.md"),
                    lambda: vault.make_folder(f"{SOURCE_MIRROR}/extra"),
                    lambda: vault.writable(f"{SOURCE_MIRROR.lower()}/src/aura/a.py")):  # the volume ignores case
        with pytest.raises(VaultError, match="read-only"):
            attempt()
    assert (target / "src/aura/a.py").read_bytes() == b"print('a')\n" and not (target / "extra").exists()


def test_the_mirror_never_enters_neos_copy_or_a_whole_vault_task(tmp_path):
    """Aura's ruling: left out of Neo's default Vault copy and of check snapshots (the check copies
    Neo's workspace, so what isn't in his copy isn't in a check either)."""
    target, _ = _written(tmp_path)
    (target.parent / "Aura").mkdir()
    (target.parent / "Aura" / "kept.md").write_text("kept")
    (target.parent / "note.md").write_text("kept")
    for profile in ("hol", "task"):
        files, folders = vt._walk(target.parent, profile)
        names = {path.relative_to(target.parent).as_posix() for path in [*files, *folders]}
        assert not any(name == SOURCE_MIRROR or name.startswith(SOURCE_MIRROR + "/") for name in names), profile
        assert "note.md" in names
    assert SOURCE_MIRROR in vt.HOL_EXCLUDED_ROOTS and SOURCE_MIRROR in vt.SYSTEM_ROOTS



def test_a_write_that_fails_leaves_the_mirror_that_was_there_and_no_staging(tmp_path):
    """Code review, 2026-12-09: the staging copy sat in the Vault under a visible name that nothing
    protected, and a failed write left it there."""
    target, _ = _written(tmp_path)

    def dies(item):
        if item.path == "docs/b.md":
            raise OSError("git went away")
        return FILES[item.path]

    with pytest.raises(OSError):
        source_mirror.write(target, _tracked(), dies, "def5678", "2026-12-10")
    assert source_mirror.check(target, _tracked(), "abc1234") == []  # the earlier mirror is untouched
    assert not [p for p in target.parent.iterdir() if p.name.startswith(source_mirror.STAGING)]


def test_staging_is_hidden_from_every_vault_walk_and_a_leftover_is_reported_and_cleared(tmp_path):
    target, _ = _written(tmp_path)
    leftover = target.parent / (source_mirror.STAGING + "killed")
    (leftover / "src").mkdir(parents=True)
    (leftover / "src" / "half.py").write_text("half a mirror")
    for profile in ("hol", "task"):
        files, folders = vt._walk(target.parent, profile)
        assert not any(source_mirror.STAGING in path.as_posix() for path in [*files, *folders]), profile
    vault = Vault(target.parent, AuditLog(tmp_path / "audit.jsonl"))
    assert "half.py" not in vault.search("half")
    assert "A staging folder of an unfinished write is still in the Vault." in source_mirror.check(target, _tracked(), "abc1234")
    source_mirror.write(target, _tracked(), lambda item: FILES[item.path], "abc1234", "2026-12-09")
    assert not leftover.exists() and source_mirror.check(target, _tracked(), "abc1234") == []


def test_finders_own_file_is_not_a_stray_and_links_are_named(tmp_path):
    target = tmp_path / "vault" / SOURCE_MIRROR
    target.parent.mkdir(parents=True)
    source_mirror.write(target, _tracked(), lambda item: FILES[item.path], "abc1234", "2026-12-09", links=["skills/link"])
    (target / ".DS_Store").write_bytes(b"finder")
    (target / "src" / ".DS_Store").write_bytes(b"finder")
    assert source_mirror.check(target, _tracked(), "abc1234") == []
    assert "- `skills/link`" in (target / source_mirror.NOTE).read_text()


def test_a_whole_vault_search_leaves_the_source_out_and_one_aimed_at_it_finds_it(tmp_path):
    """Code review, 2026-12-09: thousands of code files would take the lines of a search of the user's notes."""
    target, _ = _written(tmp_path)
    (target.parent / "note.md").write_text("print this note")
    vault = Vault(target.parent, AuditLog(tmp_path / "audit.jsonl"))
    everywhere = vault.search("print")
    assert "note.md" in everywhere and "a.py" not in everywhere
    assert "a.py" in vault.search("print", folder=SOURCE_MIRROR)
    assert "a.py" in vault.search("print", folder=f"{SOURCE_MIRROR}/src")


def test_the_mirror_is_in_none_of_neos_copies_and_a_task_aimed_at_it_is_told_why(tmp_path):
    """Code review, 2026-12-09: the sandbox's own copy of the Vault for work Neo asked for skipped
    only build output, and a task was advised to set its folder to the mirror, where nothing is kept."""
    from aura import personal_data
    from aura.tools.vault import BUILD_OUTPUT

    target, _ = _written(tmp_path)
    (target.parent / "note.md").write_text("kept")
    copy = tmp_path / "copy"
    personal_data.public_copy(target.parent, copy, skip_dirs=BUILD_OUTPUT | {SOURCE_MIRROR})
    assert (copy / "note.md").is_file() and not (copy / SOURCE_MIRROR).exists()
    import inspect

    from aura.tools import sandbox
    assert "SOURCE_MIRROR" in inspect.getsource(sandbox.vault_mount)  # the call itself passes it
    for task, folder in (("fix the typo in Aura_Source/src/aura/a.py please", "."),
                         ("fix the typo in a.py of the source", SOURCE_MIRROR),
                         ("fix the typo in a.py of the source", f"{SOURCE_MIRROR}/src")):
        with pytest.raises(vt.VaultTaskError, match="read-only mirror"):
            vt.check_scope(task, folder)

