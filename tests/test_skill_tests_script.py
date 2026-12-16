"""scripts/skill-tests.py runs one skill's own tests in its sandbox image, never on the host
(CLAUDE.md: skill code never runs on the host). Ticket T1 of best-practices-plan.md.

The container itself is replaced here: these tests check what the script asks of Aura's Sandbox
and how it reads the answer. The Sandbox's own isolation is proved in tests/test_sandbox.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from aura.tools.sandbox import RunResult, Sandbox

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skill-tests.py"


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("skill_tests", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_skill(root: Path, name: str = "demo", deps: str = "[]") -> Path:
    folder = root / name
    folder.mkdir()
    (folder / "skill.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\npurpose = "A demonstration skill for the runner\'s tests."\n'
        f"dependencies = {deps}\n\n[permissions]\nnetwork = false\nvault = \"read\"\n")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n")
    (folder / "test_skill.py").write_text("def test_ok():\n    assert True\n")
    return folder


def answer(results, exit_code: int = 0, stderr: str = "") -> RunResult:
    return RunResult(stdout="AURA_TESTS " + json.dumps(results), stderr=stderr, exit_code=exit_code, timed_out=False, seconds=0.1, container="aura-run-test")


@pytest.fixture
def calls(monkeypatch):
    seen: list[dict] = []

    def fake_run(self, code, on_status=lambda _: None, image=None, mounts=(), vault=True, pull_never=False):
        seen.append({"code": code, "image": image, "mounts": mounts, "vault": vault, "pull_never": pull_never})
        return answer([{"name": "test_ok", "status": "passed", "detail": ""}])

    monkeypatch.setattr(Sandbox, "run", fake_run)
    return seen


def test_passing_tests_exit_0_and_run_only_in_the_sandbox(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)

    assert script.main([str(folder)]) == 0

    (call,) = calls
    assert call["image"] == "aura-sandbox:1" and call["pull_never"] is True
    assert call["vault"] is False  # a skill's tests build their own vault in /tmp
    assert call["mounts"] == ((folder.resolve(), "/skill"),)
    assert "test_skill" in call["code"]
    assert "1 passed, 0 failed" in capsys.readouterr().out


def test_a_failing_test_exits_1_with_its_detail(script, tmp_path, calls, monkeypatch, capsys):
    folder = make_skill(tmp_path)
    failed = answer([{"name": "test_ok", "status": "passed", "detail": ""},
                     {"name": "test_rule", "status": "failed", "detail": "AssertionError: the rule"}])
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: failed)

    assert script.main([str(folder)]) == 1
    out = capsys.readouterr().out
    assert "FAILED test_rule" in out and "AssertionError: the rule" in out and "1 passed, 1 failed" in out


def test_no_result_line_is_a_failure_not_a_pass(script, tmp_path, monkeypatch, capsys):
    folder = make_skill(tmp_path)
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: RunResult(stdout="", stderr="ImportError: x", exit_code=1, timed_out=False, seconds=0.1, container="aura-run-test"))

    assert script.main([str(folder)]) == 1
    assert "ImportError: x" in capsys.readouterr().out


def test_an_invalid_skill_is_refused_before_any_container(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)
    (folder / "test_skill.py").unlink()

    assert script.main([str(folder)]) == 2
    assert not calls and "missing test_skill.py" in capsys.readouterr().err


def test_a_skill_with_dependencies_is_left_to_the_workshop(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path, deps='["pypdf==7.1.1"]')

    assert script.main([str(folder)]) == 2
    assert not calls and "Workshop" in capsys.readouterr().err
