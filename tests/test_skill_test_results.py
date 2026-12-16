"""How the Workshop's audit reads a skill's own test run (SkillManager.run_tests).

Before 2026-12-15 it took the first `AURA_TESTS` line and ignored the exit status, so a line the
skill printed itself, or a run that printed a pass and then hung or crashed, read as a pass; an
empty result list passed the post-deploy check (`all([])`). Code review of T1, best-practices-plan.md.

The tests run in the same process as the harness, so code written to forge a result can still do
it; this rule stops accidents and a stray or late result line. The audit's defences against hostile
code remain the risk scan and the sandbox."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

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
    checks = manager.run_tests(tmp_path, "aura-skill-demo:1", vault=False)
    assert checks and not all(c["status"] == "passed" for c in checks)  # the post-deploy check now fails it
