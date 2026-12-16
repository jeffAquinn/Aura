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


# --- the code review (2026-12-15): a run is read strictly ---

def run_with(monkeypatch, stdout: str, exit_code: int | None = 0, timed_out: bool = False, stderr: str = ""):
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: RunResult(
        stdout=stdout, stderr=stderr, exit_code=exit_code, timed_out=timed_out, seconds=0.1, container="aura-run-test"))


PASS = 'AURA_TESTS [{"name": "test_ok", "status": "passed", "detail": ""}]'
FAIL = 'AURA_TESTS [{"name": "test_ok", "status": "failed", "detail": "AssertionError"}]'


def test_no_tests_found_is_a_failure(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, "AURA_TESTS []")
    assert script.main([str(make_skill(tmp_path))]) == 1
    assert "no test_* functions" in capsys.readouterr().out


def test_a_run_that_timed_out_after_printing_a_pass_is_a_failure(script, tmp_path, monkeypatch):
    run_with(monkeypatch, PASS, exit_code=None, timed_out=True)
    assert script.main([str(make_skill(tmp_path))]) == 1


def test_a_run_that_exited_non_zero_is_a_failure_even_with_a_pass_line(script, tmp_path, monkeypatch):
    run_with(monkeypatch, PASS, exit_code=1)
    assert script.main([str(make_skill(tmp_path))]) == 1


def test_a_result_line_the_skill_printed_itself_is_never_a_pass(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, PASS + "\n" + FAIL)  # the skill printed a pass at import; the harness's line is last
    assert script.main([str(make_skill(tmp_path))]) == 1
    assert "more than one result line" in capsys.readouterr().out


def test_a_skill_file_that_isnt_utf8_is_refused(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)
    (folder / "skill.toml").write_bytes(b'name = "demo"\npurpose = "caf\xe9 au lait for the runner tests"\n')
    assert script.main([str(folder)]) == 2 and not calls


def test_control_characters_from_the_container_are_escaped(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, 'AURA_TESTS [{"name": "test_\\u001b]52;c;eA==\\u0007x", "status": "failed", "detail": "\\u001b[2K"}]')
    assert script.main([str(make_skill(tmp_path))]) == 1
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "\\x1b" in out


def test_invisible_formatting_characters_from_the_container_are_escaped(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, 'AURA_TESTS [{"name": "test_\\u202edeliaf\\u200b", "status": "failed", "detail": "a\\u2028b\\u2066"}]')
    assert script.main([str(make_skill(tmp_path))]) == 1
    out = capsys.readouterr().out
    assert not any(c in out for c in "\u202e\u200b\u2028\u2066") and "\\u202e" in out
