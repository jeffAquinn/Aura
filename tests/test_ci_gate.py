"""Tests for the NEO-006 non-skippable JUnit gate."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CHECKER = PROJECT_ROOT / "scripts" / "check-junit-no-skips.py"


def run_checker(report: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), str(report)],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_junit_gate_accepts_passing_report(tmp_path: Path):
    report = tmp_path / "passing.xml"
    report.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="meta" name="boundary" />'
        '</testsuite>',
        encoding="utf-8",
    )

    result = run_checker(report)

    assert result.returncode == 0
    assert "no skips" in result.stdout


def test_junit_gate_rejects_skipped_report(tmp_path: Path):
    report = tmp_path / "skipped.xml"
    report.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="1">'
        '<testcase classname="meta" name="boundary"><skipped /></testcase>'
        '</testsuite>',
        encoding="utf-8",
    )

    result = run_checker(report)

    assert result.returncode == 1
    assert "skipped tests are not allowed" in result.stderr
