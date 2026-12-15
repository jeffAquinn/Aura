"""temp_cleanup (disk-cleanup.md T1): old, unused /private/tmp entries are listed and removed;
anything in use, changed recently, or not ours stays."""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path

import pytest

from aura import temp_cleanup as tc

DAY = 24 * 3600
# "Changed" is the later of mtime and ctime, and no test can set ctime back: the module's clock is
# moved two days on instead, and each file's mtime is set relative to it.
NOW = time.time() + 2 * DAY


@pytest.fixture(autouse=True)
def later_clock(monkeypatch):
    monkeypatch.setattr(tc, "_now", lambda: NOW)


def _age(path: Path, seconds: float) -> None:
    """Set the path and everything under it to `seconds` before the module's clock."""
    when = NOW - seconds
    for current, dirs, files in os.walk(path):
        for name in dirs + files:
            os.utime(Path(current) / name, (when, when), follow_symlinks=False)
    os.utime(path, (when, when), follow_symlinks=False)


def _folder(root: Path, name: str, age: float, size: int = 1000) -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "data.bin").write_bytes(b"x" * size)
    _age(path, age)
    return path


def _idle() -> tc.InUse:
    return tc.InUse(open_paths=[], commands=[])


@pytest.fixture
def tmp(tmp_path) -> Path:
    root = tmp_path / "tmp"
    root.mkdir()
    return root.resolve()  # removal refuses a path with a link above it


def _paths(items) -> set[str]:
    return {i.path.name for i in items}


def test_old_aura_scratch_is_listed_and_recent_or_foreign_names_are_not(tmp):
    _folder(tmp, "aura-reason-focus", 25 * 3600)
    _folder(tmp, "Aura-Old-Log", 25 * 3600)
    _folder(tmp, "aura-fresh", 3600)
    _folder(tmp, "someone-else", 30 * 3600)
    stale = _folder(tmp, "aura-inner-fresh", 30 * 3600)
    (stale / "new.txt").write_text("written just now")
    os.utime(stale / "new.txt", (NOW, NOW))

    items = tc.candidates(tmp, usage=_idle())

    assert _paths(items) == {"aura-reason-focus", "Aura-Old-Log"}
    assert all(i.kind == "scratch" and i.bytes > 0 for i in items)


def test_anything_in_use_is_kept_whether_open_or_named_on_a_command_line(tmp):
    _folder(tmp, "aura-open", 30 * 3600)
    _folder(tmp, "aura-named", 30 * 3600)
    _folder(tmp, "aura-named2", 30 * 3600)
    usage = tc.InUse(open_paths=[str(tmp / "aura-open" / "data.bin")],
                     commands=[f"python run.py --data {tmp / 'aura-named'}/x"])

    assert _paths(tc.candidates(tmp, usage=usage)) == {"aura-named2"}


def test_a_command_line_naming_the_tmp_alias_counts_as_in_use(tmp, monkeypatch):
    _folder(tmp, "aura-alias", 30 * 3600)
    monkeypatch.setattr(tc, "ALIASES", {str(tmp): "/tmp-alias"})
    usage = tc.InUse(open_paths=[], commands=["tail -f /tmp-alias/aura-alias/log"])

    assert tc.candidates(tmp, usage=usage) == []


def test_an_unreadable_usage_lists_nothing(tmp, monkeypatch):
    _folder(tmp, "aura-old", 30 * 3600)
    monkeypatch.setattr(tc.InUse, "read", classmethod(lambda cls, run=None: None))

    assert tc.candidates(tmp) == []


def test_entries_owned_by_another_user_are_never_listed(tmp):
    _folder(tmp, "aura-old", 30 * 3600)

    assert tc.candidates(tmp, usage=_idle(), uid=os.getuid() + 1) == []


def test_claude_code_temp_lists_old_sessions_only(tmp):
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    _folder(claude / "s", "222222222222", 600)
    _folder(claude / "-Users-me-code-Proj", "old-session-uuid", 30 * 3600)
    _folder(claude / "-Users-me-code-Proj", "live-session-uuid", 60)
    _folder(claude, "bundled-skills", 30 * 3600)
    _folder(claude, "bash-edit-diff", 30 * 3600)

    items = tc.candidates(tmp, usage=_idle())

    assert _paths(items) == {"111111111111", "old-session-uuid"}
    assert {i.kind for i in items} == {"claude"}


def test_a_pytest_leftover_follows_the_lock_rule(tmp):
    quiet = _folder(tmp, "aura-pytest-quiet", 3600)
    (tmp / "aura-pytest-quiet.lock").touch()
    held = _folder(tmp, "aura-pytest-held", 3600)
    (tmp / "aura-pytest-held.lock").touch()
    lockless = _folder(tmp, "aura-pytest-lockless", 25 * 3600)
    _folder(tmp, "aura-pytest-young", 60).with_name("aura-pytest-young.lock").touch()
    fd = os.open(tmp / "aura-pytest-held.lock", os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        items = {i.path.name: i.kind for i in tc.candidates(tmp, usage=_idle())}
    finally:
        os.close(fd)

    assert items == {quiet.name: "tests", lockless.name: "scratch"}
    assert held.exists()


def test_remove_rechecks_each_item_and_keeps_what_changed_or_became_busy(tmp, monkeypatch):
    gone = _folder(tmp, "aura-gone", 30 * 3600)
    touched = _folder(tmp, "aura-touched", 30 * 3600)
    busy = _folder(tmp, "aura-busy", 30 * 3600)
    items = tc.candidates(tmp, usage=_idle())
    assert _paths(items) == {"aura-gone", "aura-touched", "aura-busy"}

    (touched / "new.txt").write_text("the user came back to it")
    os.utime(touched / "new.txt", (NOW, NOW))
    later = tc.InUse(open_paths=[str(busy / "data.bin")], commands=[])
    removed, kept = tc.remove(items, tmp, usage=later)

    assert _paths(removed) == {"aura-gone"} and not gone.exists()
    assert _paths(kept) == {"aura-touched", "aura-busy"}
    assert touched.exists() and busy.exists()


def test_remove_takes_a_link_away_without_following_it(tmp, tmp_path):
    target = tmp_path / "precious"
    target.mkdir()
    (target / "keep.txt").write_text("never removed")
    link = tmp / "aura-link"
    link.symlink_to(target)
    _age(link, 30 * 3600)

    items = tc.candidates(tmp, usage=_idle())
    removed, _ = tc.remove(items, tmp, usage=_idle())

    assert _paths(removed) == {"aura-link"}
    assert not os.path.lexists(link) and (target / "keep.txt").read_text() == "never removed"


def test_remove_never_touches_a_path_it_did_not_list(tmp, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _age(outside, 30 * 3600)
    fake = tc.Item(path=outside, bytes=1, kind="scratch")

    removed, kept = tc.remove([fake], tmp, usage=_idle())

    assert removed == [] and kept == [fake] and outside.exists()


def test_remove_of_a_pytest_leftover_takes_its_lock_file_too(tmp):
    quiet = _folder(tmp, "aura-pytest-quiet", 3600)
    lock = tmp / "aura-pytest-quiet.lock"
    lock.touch()

    removed, _ = tc.remove(tc.candidates(tmp, usage=_idle()), tmp, usage=_idle())

    assert _paths(removed) == {"aura-pytest-quiet"}
    assert not quiet.exists() and not lock.exists()


def test_an_old_mtime_set_by_tar_or_touch_does_not_make_new_files_old(tmp, monkeypatch):
    # Code review, 2026-12-15: an extracted or copied tree keeps old mtimes; its ctime is now.
    monkeypatch.setattr(tc, "_now", time.time)
    extracted = tmp / "aura-review"
    extracted.mkdir()
    (extracted / "repo.txt").write_text("just extracted")
    when = time.time() - 30 * 24 * 3600
    for path in (extracted / "repo.txt", extracted):
        os.utime(path, (when, when))
    assert tc.candidates(tmp, usage=_idle()) == []


def test_claude_temp_stays_while_any_claude_code_runs(tmp):
    # Code review, 2026-12-15: an open session may sit idle for a day holding nothing open.
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    _folder(tmp, "aura-old", 30 * 3600)
    for running in (["claude"], ["/usr/local/bin/claude --resume x"]):
        usage = tc.InUse(open_paths=[], commands=running)
        assert _paths(tc.candidates(tmp, usage=usage)) == {"aura-old"}
    assert usage.claude_running and not tc.InUse([], ["claudette", "vim claude.md"]).claude_running


def test_a_claude_folder_others_may_write_or_a_linked_group_is_never_walked(tmp, tmp_path):
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    claude.chmod(0o777)
    assert tc.candidates(tmp, usage=_idle()) == []
    claude.chmod(0o755)
    elsewhere = tmp_path / "elsewhere"
    _folder(elsewhere, "222222222222", 30 * 3600)
    _age(claude, 30 * 3600)
    (claude / "-Users-me-Proj").symlink_to(elsewhere)
    assert _paths(tc.candidates(tmp, usage=_idle())) == {"111111111111"}


def test_remove_refuses_a_path_reached_through_a_link(tmp, tmp_path):
    item = _folder(tmp, "aura-old", 30 * 3600)
    linked = tmp_path / "linked-tmp"
    linked.symlink_to(tmp)
    via_link = tc.Item(path=linked / "aura-old", bytes=1, kind="scratch")

    removed, kept = tc.remove([via_link], linked, usage=_idle())

    assert removed == [] and kept == [via_link] and item.exists()


def test_in_use_is_read_from_open_files_environments_and_container_mounts(monkeypatch):
    def run(argv, **kw):
        out = {"lsof": "p1\nn/private/tmp/aura-open/f\n", "ps": "claude\nAURA_DATA_DIR=/private/tmp/aura-env x\n"}
        name = os.path.basename(argv[0])
        if name == "docker":
            out = "abc\n" if argv[1] == "ps" else "/private/tmp/aura-mounted\n"
            return tc.subprocess.CompletedProcess(argv, 0, out, "")
        return tc.subprocess.CompletedProcess(argv, 0, out[name], "")

    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    usage = tc.InUse.read(run=run)
    assert usage is not None and usage.claude_running
    assert all(usage.touches(Path(f"/private/tmp/aura-{n}")) for n in ("open", "env", "mounted"))

    def broken_docker(argv, **kw):
        if os.path.basename(argv[0]) == "docker" and argv[1] == "inspect":
            return tc.subprocess.CompletedProcess(argv, 1, "", "error")
        return run(argv, **kw)

    assert tc.InUse.read(run=broken_docker) is None


def test_the_conftest_sweep_is_the_shared_one():
    import conftest

    assert conftest.sweep_stale_basetemps is tc.sweep_stale_basetemps
    assert conftest.hold_run_lock is tc.hold_run_lock
