"""W8a: the diff helpers copied between workflow skills stay identical.

Each skill folder must be self-contained (standard library only, no imports between skills), so the
path-safety and diff-parsing helpers are copied. A fix to one copy must reach every copy. This reads
the skills' source as text and compares it; no skill code is imported or run on the host."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[1] / "skills"
SHARED = {
    "_safe_path": ("spec_review", "security_controls", "release_notes"),
    "parse_diff": ("spec_review", "security_controls", "release_notes"),
    "HUNK": ("spec_review", "security_controls", "release_notes"),
    "TEST_FILE": ("security_controls", "release_notes"),
}


def _definition(skill: str, name: str) -> str:
    source = (SKILLS / skill / "skill.py").read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node) or ""
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"{skill} no longer defines {name}")


@pytest.mark.parametrize("name", sorted(SHARED))
def test_copied_helpers_are_identical(name):
    first, *rest = SHARED[name]
    expected = _definition(first, name)
    for skill in rest:
        assert _definition(skill, name) == expected, f"{name} in {skill} differs from {first}: change every copy"
