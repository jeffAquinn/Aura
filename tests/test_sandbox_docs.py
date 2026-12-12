"""S8 (docker-sandboxes-s8-plan.md revision 2): the docs say what the sandbox tool is and how it may be used.

This file imports nothing from `aura`, so it also runs in Aura's check container, which has pytest but none
of Aura's dependencies: `python3 -m pytest -q --noconftest tests/test_sandbox_docs.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return " ".join((ROOT / rel).read_text(encoding="utf-8").split())  # one line: wrapping never matters


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find(" #", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def test_workflow_loop_gives_reviewers_s7s_rule_for_the_sandbox():
    part = _section(_read("docs/workflow-loop.md"), "**What a reviewer can do.**")
    assert "`run_in_sandbox`" in part
    assert "only to test a claim you can't settle by reading" in part
    assert "never evidence on its own" in part
    assert "a PASS rests on the diff, the spec and Aura's agreed check" in part


def test_hol_workflow_has_a_sandbox_tool_section_led_by_when_to_use_it():
    text = _read("docs/HOL_WORKFLOW.md")
    part = _section(text, "## The sandbox tool")
    lead = part[:900]
    assert "Python 3.14" in lead and "Python 3.11" in lead
    assert "Check again" in part and "S5" in part
    for limit in ("offline", "no root", "no Docker"):
        assert limit in part, limit
    assert not re.search(r"\bjq\b|\bmake\b", part), "the package inventory stays out (Aura, plan review)"
    assert "a PASS rests on the diff, the spec and Aura's agreed check" in part  # Aura's S8 review
    rows = [line for line in (ROOT / "docs/HOL_WORKFLOW.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("| **Aura's server**")]
    assert len(rows) == 1
    for clause in ("use the sandbox only to test a claim", "never evidence on its own",
                   "a PASS rests on the diff, the spec and Aura's agreed check"):
        assert clause in rows[0], clause  # S7's full rule, in the row itself (Aura's S8 review)


def test_readme_keeps_the_sandbox_tool_out_of_auras_own_tools():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not [line for line in text.splitlines() if line.startswith("| `run_in_sandbox`")], \
        "every tool in that table has a row in capabilities.py; run_in_sandbox has none (S8 code review)"
    note = [line for line in text.split("\n\n") if line.startswith("**The sandbox tool**")]
    assert len(note) == 1
    note_text = " ".join(note[0].split())
    assert "off by default" in note_text and "no approval card" in note_text
    assert "build turns" in note_text and "reviewer" in note_text
