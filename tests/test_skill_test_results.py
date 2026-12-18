"""How the Workshop's audit reads a skill's own test run (SkillManager.run_tests).

Before 2026-12-15 it took the first `AURA_TESTS` line and ignored the exit status, so a line the
skill printed itself, or a run that printed a pass and then hung or crashed, read as a pass; an
empty result list passed the post-deploy check (`all([])`). Code review of T1, best-practices-plan.md.

The tests run in the same process as the harness, so code written to forge a result can still do
it; this rule stops accidents and a stray or late result line. The audit's defences against hostile
code remain the risk scan and the sandbox."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import content_hash

from aura.audit import AuditLog
from aura.skills import SkillManager, read_test_results
from aura.tools.sandbox import RunResult, Sandbox

OK = {"name": "test_ok", "status": "passed", "detail": ""}


def run(stdout: str = "", exit_code: int | None = 0, timed_out: bool = False, stderr: str = "") -> RunResult:
    return RunResult(stdout, stderr, exit_code, timed_out, 0.1, "aura-run-test")


def line(results) -> str:
    return "AURA_TESTS " + json.dumps(results) + "\n"


def failed_with(results, words: str) -> bool:
    return (len(results) == 1 and results[0]["status"] == "failed" and results[0]["name"] == "test_skill.py"
            and words in results[0]["detail"])


def test_a_clean_run_returns_its_results():
    assert read_test_results(run(line([OK]))) == [OK]


def test_a_run_that_timed_out_after_printing_a_pass_fails():
    assert failed_with(read_test_results(run(line([OK]), exit_code=None, timed_out=True)), "timed out")


def test_a_run_that_exited_non_zero_after_printing_a_pass_fails():
    assert failed_with(read_test_results(run(line([OK]), exit_code=1, stderr="Traceback: boom")), "boom")


def test_a_second_result_line_fails_whichever_comes_first():
    fake, real = line([OK]), line([{"name": "test_ok", "status": "failed", "detail": "x"}])
    assert failed_with(read_test_results(run(fake + real)), "more than one result line")
    assert failed_with(read_test_results(run(real + fake)), "more than one result line")  # printed at exit


def test_no_tests_found_fails():
    assert failed_with(read_test_results(run(line([]))), "no test_* functions")


@pytest.mark.parametrize("bad", ["AURA_TESTS {not json", 'AURA_TESTS {"name": "x"}', 'AURA_TESTS [{"name": 1}]',
                                 'AURA_TESTS ["passed"]'])
def test_a_malformed_result_line_fails_instead_of_raising(bad):
    assert read_test_results(run(bad + "\n"))[0]["status"] == "failed"


@pytest.mark.parametrize("bad", ["AURA_TESTS " + "[" * 200_000, "AURA_TESTS " + json.dumps([OK] * 30_000)])
def test_a_hostile_result_line_fails_instead_of_raising(bad):
    """Code review, 2026-12-15: a deeply nested line raised RecursionError, which at the post-deploy check
    would skip disabling the skill. A line over the size cap isn't parsed at all."""
    results = read_test_results(run(bad + "\n"))
    assert results[0]["status"] == "failed" and results[0]["name"] == "test_skill.py"


def test_no_result_line_fails_with_the_output():
    assert failed_with(read_test_results(run("", exit_code=1, stderr="ImportError: skill")), "ImportError: skill")


class FakeSandbox(Sandbox):
    def __init__(self, result: RunResult):
        self.result = result

    def run(self, code, on_status=lambda _: None, image=None, mounts=(), vault=True, pull_never=False):
        return self.result


def test_run_tests_reads_with_this_rule(tmp_path: Path):
    audit = AuditLog(tmp_path / "audit.jsonl")
    manager = SkillManager(tmp_path / "skills", tmp_path, FakeSandbox(run(line([OK]), exit_code=None, timed_out=True)), audit)
    example = Path(__file__).resolve().parents[1] / "examples" / "skills" / "pdf_text"
    folder = tmp_path / "pdf_text"
    shutil.copytree(example, folder, ignore=shutil.ignore_patterns("__pycache__"))
    checks = manager.run_tests(folder, "aura-skill-demo:1", content_hash(folder))
    assert checks and not all(c["status"] == "passed" for c in checks)  # the post-deploy check now fails it


# --- Aura's HOLD on 9cc4d41: an unterminated print hid the harness's own line ---

def harness_run(tmp_path: Path, test_skill: str) -> RunResult:
    """The real harness (skills.TESTS) over a fixture this test writes, in its own isolated Python,
    pointed at the fixture instead of /skill. The fixture is test data, not a skill."""
    import subprocess
    import sys

    from aura.skills import TESTS

    folder = tmp_path / "fixture"
    folder.mkdir()
    (folder / "test_skill.py").write_text(test_skill)
    code = TESTS.replace('"/skill"', repr(str(folder)))
    assert code != TESTS
    done = subprocess.run([sys.executable, "-I", "-"], input=code, capture_output=True, text=True, timeout=30, check=False)
    return run(done.stdout, done.returncode, False, done.stderr)


def test_a_fake_line_then_an_unfinished_line_cannot_hide_the_real_result(tmp_path):
    """Aura's reproduction: a fake passing line, then `print("progress: ", end="")`, so the harness's
    line was glued to "progress: " and only the fake one was read: a pass, with a failing test."""
    fixture = (
        "print('AURA_TESTS ' + '[{\"name\": \"test_ok\", \"status\": \"passed\", \"detail\": \"\"}]')\n"
        "print('progress: ', end='')\n"
        "def test_bad():\n    assert False\n"
    )
    results = read_test_results(harness_run(tmp_path, fixture))
    assert failed_with(results, "more than one result line")


def test_an_unfinished_line_alone_does_not_hide_an_honest_result(tmp_path):
    fixture = "print('progress: ', end='')\ndef test_ok():\n    assert True\n"
    assert read_test_results(harness_run(tmp_path, fixture)) == [{"name": "test_ok", "status": "passed", "detail": ""}]
