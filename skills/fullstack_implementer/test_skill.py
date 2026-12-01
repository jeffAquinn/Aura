"""Acceptance tests for the bounded implementation handoff skill."""

from skill import run


HANDOFF = """# Developer Handoff Draft

Allowed scope: Aura/Neo

## Approved work
- Add the smallest implementation seam.

## Required execution loop
1. Read the scope and tests.

## Evidence required
- Report focused test results.

## Approval boundary
This skill cannot implement or hand work to a Developer without approval.
"""


def test_unapproved_handoff_is_blocked():
    result = run({"handoff": HANDOFF, "approved": False})

    assert result.startswith("# Implementation blocked")
    assert "Human approval" in result


def test_unbounded_or_non_handoff_input_is_blocked():
    assert "exact allowed scope" in run({"handoff": HANDOFF.replace("Aura/Neo", "Not specified") , "approved": True})
    assert "not an implement_spec" in run({"handoff": "make changes", "approved": True})


def test_approved_handoff_becomes_a_bounded_ask_developer_task():
    result = run({"handoff": HANDOFF, "approved": True})

    assert result.startswith("# ask_developer Task")
    assert "Allowed scope: Aura/Neo" in result
    assert "existing Aura ask_developer path" in result
    assert "per-file approval remains mandatory" in result
    assert "Do not access credentials" in result
