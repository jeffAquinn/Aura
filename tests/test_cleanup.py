"""The after-run cleanup in conftest.py: our --basetemp only, and fseventsd only when bloated."""

import subprocess
from pathlib import Path

from conftest import FSEVENTSD_LIMIT_KB, TEST_TMP, removable_basetemp, restart_fseventsd


def test_only_our_basetemp_is_removable():
    # TEST_TMP is this platform's temporary folder under its real name: /private/tmp on the Mac,
    # where /tmp is a link to it and names the same folder.
    assert removable_basetemp(f"{TEST_TMP}/aura-pytest-x") == TEST_TMP / "aura-pytest-x"
    assert removable_basetemp("/tmp/aura-pytest-x") == TEST_TMP / "aura-pytest-x"
    assert removable_basetemp(None) is None
    assert removable_basetemp(str(TEST_TMP)) is None
    assert removable_basetemp(f"{TEST_TMP}/other") is None
    assert removable_basetemp(f"{TEST_TMP}/aura-pytest-x/sub") is None
    assert removable_basetemp("/Users/someone/aura-pytest-x") is None


def fake_run(rss_kb: int, sudo_rc: int = 0):
    calls = []

    def run(args, **_):
        calls.append(args)
        out = {"/usr/bin/pgrep": "418\n", "/bin/ps": f"{rss_kb}\n"}.get(args[0], "")
        return subprocess.CompletedProcess(args, sudo_rc if args[0] == "/usr/bin/sudo" else 0, out, "")

    return run, calls


def test_small_fseventsd_is_left_alone():
    run, calls = fake_run(FSEVENTSD_LIMIT_KB)
    assert "left alone" in restart_fseventsd(run)
    assert not any(c[0] == "/usr/bin/sudo" for c in calls)


def test_bloated_fseventsd_is_restarted_without_a_password_prompt():
    run, calls = fake_run(FSEVENTSD_LIMIT_KB * 10)
    assert "restarted" in restart_fseventsd(run)
    assert ["/usr/bin/sudo", "-n", "/usr/bin/killall", "fseventsd"] in calls


def test_missing_sudo_rule_is_reported_not_raised():
    run, _ = fake_run(FSEVENTSD_LIMIT_KB * 10, sudo_rc=1)
    assert "NOT restarted" in restart_fseventsd(run)


def test_a_runs_folder_is_removed_after_a_failure_too(monkeypatch):
    """The user, 2026-12-12: the drive is nearly full, so every run removes its own test folder, pass or
    fail. A failure's details are in the test output; the files aren't kept."""
    import uuid
    from types import SimpleNamespace

    import conftest

    folder = TEST_TMP / f"aura-pytest-cleanup-{uuid.uuid4().hex[:8]}"
    (folder / "inner").mkdir(parents=True)
    monkeypatch.setattr(conftest, "restart_fseventsd", lambda: "fseventsd: not checked (test)")
    config = SimpleNamespace(getoption=lambda name, default=None: str(folder))
    try:
        conftest.pytest_sessionfinish(SimpleNamespace(config=config), exitstatus=1)
        assert not folder.exists()
    finally:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)


def _left_behind(tmp, name, age_s=3600, lock=True):
    """A folder a stopped run left, last changed `age_s` ago, with its lock file if `lock`."""
    import os
    import time

    folder = tmp / name
    (folder / "test_x0").mkdir(parents=True)
    (folder / "test_x0" / "out.txt").write_text("x")
    if lock:
        (tmp / f"{name}.lock").touch()
    old = time.time() - age_s
    for path in (folder / "test_x0" / "out.txt", folder / "test_x0", folder):
        os.utime(path, (old, old))
    return folder


def test_a_killed_runs_folder_is_swept_at_the_next_start(tmp_path):
    """The user, 2026-12-13: a stopped or killed run never reaches its own cleanup, and eight such
    folders held 106 GB. Its lock file is held by nobody once its process is gone: the folder and
    the lock file go."""
    from conftest import sweep_stale_basetemps

    _left_behind(tmp_path, "aura-pytest-verify-1")
    assert [p.name for p in sweep_stale_basetemps(tmp_path)] == ["aura-pytest-verify-1"]
    assert list(tmp_path.iterdir()) == []


def test_a_running_tests_folder_is_never_swept(tmp_path):
    """Code review, 2026-12-13: a run whose folder isn't on its command line (PYTEST_ADDOPTS, another
    user's process) must still be safe. Liveness is the run's own lock, not what ps shows."""
    from conftest import hold_run_lock, sweep_stale_basetemps

    folder = _left_behind(tmp_path, "aura-pytest-busy", lock=False)
    fd = hold_run_lock(folder)
    try:
        assert fd is not None and sweep_stale_basetemps(tmp_path) == []
        assert folder.exists()
    finally:
        import os
        os.close(fd)


def test_a_folder_changed_recently_or_without_a_lock_is_kept(tmp_path):
    """A killed test's server may still be writing there; and a folder without a lock file was made
    by something this sweep can't judge."""
    from conftest import sweep_stale_basetemps

    _left_behind(tmp_path, "aura-pytest-recent", age_s=60)
    _left_behind(tmp_path, "aura-pytest-nolock", lock=False)
    (tmp_path / "other-folder").mkdir()
    assert sweep_stale_basetemps(tmp_path) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["aura-pytest-nolock", "aura-pytest-recent",
                                                          "aura-pytest-recent.lock", "other-folder"]


def test_a_lock_file_left_without_its_folder_goes(tmp_path):
    from conftest import sweep_stale_basetemps

    (tmp_path / "aura-pytest-gone.lock").touch()
    assert sweep_stale_basetemps(tmp_path) == []
    assert list(tmp_path.iterdir()) == []


def _flock_then(monkeypatch, action):
    """Run `action` just before the sweep's flock succeeds: another run's move landing in between."""
    import conftest

    real = conftest.fcntl.flock
    def flock(fd, op):
        action()
        return real(fd, op)
    monkeypatch.setattr(conftest.fcntl, "flock", flock)


def test_a_folder_another_run_removes_mid_sweep_is_skipped_not_a_crash(tmp_path, monkeypatch):
    """Code review, 2026-12-13: the owning run finished (folder and lock gone) between the sweep's open
    and its flock."""
    import shutil

    from conftest import sweep_stale_basetemps

    folder = _left_behind(tmp_path, "aura-pytest-race")
    def finished():
        shutil.rmtree(folder, ignore_errors=True)
        (tmp_path / "aura-pytest-race.lock").unlink(missing_ok=True)
    _flock_then(monkeypatch, finished)
    assert sweep_stale_basetemps(tmp_path) == []


def test_a_lock_replaced_mid_sweep_is_never_deleted(tmp_path, monkeypatch):
    """Code review, 2026-12-13: a new run made a fresh lock at the same path; the sweep must not unlink
    it, and must leave its folder alone."""
    from conftest import sweep_stale_basetemps

    folder = _left_behind(tmp_path, "aura-pytest-reused")
    lock = tmp_path / "aura-pytest-reused.lock"
    def new_run():
        lock.unlink()
        lock.write_text("new run")
    _flock_then(monkeypatch, new_run)
    assert sweep_stale_basetemps(tmp_path) == []
    assert folder.exists() and lock.read_text() == "new run"


def test_a_run_waits_for_a_sweep_and_refuses_a_folder_another_run_holds(tmp_path):
    """Code review, 2026-12-13: never run on with no lock. A sweep's brief hold is waited out; a lock
    another run keeps holding gives None, and the session stops."""
    import os
    import threading

    from conftest import hold_run_lock

    folder = tmp_path / "aura-pytest-shared"
    first = hold_run_lock(folder)
    assert first is not None and hold_run_lock(folder, wait_s=0.3) is None
    threading.Timer(0.3, os.close, args=(first,)).start()
    second = hold_run_lock(folder, wait_s=5)
    assert second is not None
    os.close(second)


def test_a_partly_removed_folder_keeps_its_lock_for_a_later_sweep(monkeypatch):
    """Code review, 2026-12-13: if a run's folder survives its own cleanup, the lock stays, so the
    next sweep can still remove it (a folder without a lock is never swept)."""
    import uuid
    from types import SimpleNamespace

    import conftest

    folder = TEST_TMP / f"aura-pytest-cleanup-{uuid.uuid4().hex[:8]}"
    (folder / "inner").mkdir(parents=True)
    fd = conftest.hold_run_lock(folder)
    monkeypatch.setattr(conftest, "_run_lock", (folder, fd))
    monkeypatch.setattr(conftest, "restart_fseventsd", lambda: "fseventsd: not checked (test)")
    monkeypatch.setattr(conftest.shutil, "rmtree", lambda path, ignore_errors=False: None)
    config = SimpleNamespace(getoption=lambda name, default=None: str(folder))
    try:
        conftest.pytest_sessionfinish(SimpleNamespace(config=config), exitstatus=0)
        assert folder.exists() and conftest.lock_path(folder).exists()
    finally:
        monkeypatch.undo()
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
        conftest.lock_path(folder).unlink(missing_ok=True)


def test_a_write_deep_in_a_left_folder_keeps_it(tmp_path):
    """Code review, 2026-12-13: a server a killed test left may write far below the top two levels."""
    import os
    import time

    from conftest import sweep_stale_basetemps

    folder = _left_behind(tmp_path, "aura-pytest-deep")
    deep = folder / "test_x0" / "vault" / "Aura" / "notes"
    deep.mkdir(parents=True)
    (deep / "log.md").write_text("still writing")
    old = time.time() - 3600
    for path in (folder / "test_x0" / "vault" / "Aura" / "notes", folder / "test_x0" / "vault" / "Aura",
                 folder / "test_x0" / "vault", folder / "test_x0", folder):
        os.utime(path, (old, old))  # only the deep file is new
    assert sweep_stale_basetemps(tmp_path) == [] and folder.exists()


def test_a_swept_folder_is_set_aside_then_removed_and_old_trash_goes_too(tmp_path):
    """Code review, 2026-12-13: the long removal runs after the lock is released, so a run waiting for
    that lock isn't told the folder is in use; a sweep interrupted mid-removal leaves trash, which
    the next sweep removes."""
    from conftest import sweep_stale_basetemps

    _left_behind(tmp_path, "aura-pytest-big")
    (tmp_path / "aura-pytest-old.trash-1234abcd" / "x").mkdir(parents=True)
    assert [p.name for p in sweep_stale_basetemps(tmp_path)] == ["aura-pytest-big"]
    assert list(tmp_path.iterdir()) == []


def test_a_run_starting_during_the_quiet_check_keeps_its_folder(tmp_path, monkeypatch):
    """Code review, 2026-12-13: the quiet check walks the folder without its lock. A run that takes the
    lock during the walk wins: the sweep leaves the folder to it."""
    import os

    import conftest

    folder = _left_behind(tmp_path, "aura-pytest-reused")
    held = []
    real = conftest._newest_change
    def walk_while_a_run_starts(path):
        held.append(conftest.hold_run_lock(path, wait_s=1))
        return real(path)
    monkeypatch.setattr("aura.temp_cleanup._newest_change", walk_while_a_run_starts)  # the sweep lives there (disk-cleanup T1)
    try:
        assert held == [] and conftest.sweep_stale_basetemps(tmp_path) == []
        assert held[0] is not None and folder.exists()
    finally:
        os.close(held[0])


def test_verify_removes_its_folder_when_it_is_stopped():
    """verify.sh's EXIT trap runs on a signal only when the signal is trapped too."""
    script = (Path(__file__).resolve().parent.parent / "scripts" / "verify.sh").read_text()
    assert "trap 'exit 130' INT" in script and "TERM" in script and "HUP" in script
