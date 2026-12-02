"""W4a: Aura's server runs the agreed check itself, and only that run becomes Verify evidence.

The check runs in its own container: no engine, no credentials, no network, the workspace read-only
(design: Aura/docs/specs/w4-verify-gate-design.md, section 3a).
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from aura.developer import container as dc
from aura.developer.container import (
    CHECK_OUTPUT,
    CheckOutcome,
    check_argv,
    execute_check,
)


def test_the_check_container_has_no_network_no_credentials_and_a_read_only_workspace(tmp_path):
    argv = check_argv("docker", "aura-check-1", tmp_path, "python3 -m unittest -q")
    joined = " ".join(argv)
    assert argv[argv.index("--network") + 1] == "none"
    assert f"{tmp_path}:/work:ro" in argv and argv[argv.index("-w") + 1] == "/work"
    assert "--read-only" in argv and "ALL" == argv[argv.index("--cap-drop") + 1]
    assert "no-new-privileges" in argv
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in joined and "OPENAI" not in joined and "--add-host" not in joined
    assert argv[-3:] == ["sh", "-c", "python3 -m unittest -q"]  # the agreed command, as one argument
    assert argv[argv.index("--name") + 1] == "aura-check-1"


@pytest.mark.parametrize(("command", "status", "code"), [
    ("echo ok", "passed", 0),
    ("echo broken >&2; exit 3", "failed", 3),
])
def test_the_exit_code_decides_passed_or_failed_and_output_is_kept(command, status, code):
    outcome = execute_check(["sh", "-c", command], 10, threading.Event(), kill=lambda: None)
    assert (outcome.status, outcome.exit_code) == (status, code)
    assert ("ok" if code == 0 else "broken") in outcome.output


def test_a_check_that_runs_too_long_is_timed_out_and_killed():
    killed: list[bool] = []
    outcome = execute_check(["sh", "-c", "sleep 5"], 0.3, threading.Event(), kill=lambda: killed.append(True))
    assert outcome.status == "timed_out" and killed


def test_stop_interrupts_the_check():
    stop = threading.Event()
    stop.set()
    outcome = execute_check(["sh", "-c", "sleep 5"], 10, stop, kill=lambda: None)
    assert outcome.status == "interrupted"


def test_long_output_keeps_its_end_where_test_failures_are():
    outcome = execute_check(["sh", "-c", "seq 1 20000"], 10, threading.Event(), kill=lambda: None)
    assert outcome.output.endswith("20000\n") and len(outcome.output) <= CHECK_OUTPUT


def test_when_docker_is_unavailable_the_check_is_interrupted_not_passed(tmp_path, monkeypatch):
    def down(self, on_status):
        raise dc.SandboxUnavailable("Docker isn't running.")

    monkeypatch.setattr(dc.DevContainer, "ensure", down)
    box = dc.DevContainer.__new__(dc.DevContainer)
    box.audit = type("A", (), {"record": lambda *a, **k: None})()
    outcome = box.run_check(Path(tmp_path), "true", 10, threading.Event())
    assert outcome == CheckOutcome("interrupted", None, "Docker isn't running.", outcome.seconds)
