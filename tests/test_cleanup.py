"""The after-run cleanup in conftest.py: our --basetemp only, and fseventsd only when bloated."""

import subprocess
from pathlib import Path

from conftest import FSEVENTSD_LIMIT_KB, removable_basetemp, restart_fseventsd


def test_only_our_basetemp_is_removable():
    assert str(removable_basetemp("/private/tmp/aura-pytest-x")) == "/private/tmp/aura-pytest-x"
    assert str(removable_basetemp("/tmp/aura-pytest-x")) == "/private/tmp/aura-pytest-x"
    assert removable_basetemp(None) is None
    assert removable_basetemp("/private/tmp") is None
    assert removable_basetemp("/private/tmp/other") is None
    assert removable_basetemp("/private/tmp/aura-pytest-x/sub") is None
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

    folder = Path(f"/private/tmp/aura-pytest-cleanup-{uuid.uuid4().hex[:8]}")
    (folder / "inner").mkdir(parents=True)
    monkeypatch.setattr(conftest, "restart_fseventsd", lambda: "fseventsd: not checked (test)")
    config = SimpleNamespace(getoption=lambda name, default=None: str(folder))
    try:
        conftest.pytest_sessionfinish(SimpleNamespace(config=config), exitstatus=1)
        assert not folder.exists()
    finally:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
