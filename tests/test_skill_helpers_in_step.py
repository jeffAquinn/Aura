"""W8a: the diff helpers copied between workflow skills stay identical.

Each skill folder must be self-contained (standard library only, no imports between skills). The
path-safety and diff-parsing helpers live in skills/_shared/difftools.py, copied whole into each skill
that uses it (tests/test_skill_shared_module.py keeps the copies equal, Step 4a, 2026-12-12). What is
still copied inside a skill.py is checked here; a fix to one copy must reach every copy. This reads
the skills' source as text and compares it; no skill code is imported or run on the host."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[1] / "skills"
SHARED = {
    "TEST_FILE": ("security_controls", "release_notes"),
}
# Defined once, in difftools.py: a skill.py that defines one again would shadow the shared copy.
IN_DIFFTOOLS = ("safe_path", "_safe_path", "parse_diff", "HUNK", "secret_label", "redact", "TOKENS", "SECRET_VALUE")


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


def test_no_skill_redefines_a_helper_the_shared_module_holds():
    for folder in sorted(p.parent for p in SKILLS.glob("*/difftools.py") if p.parent.name != "_shared"):
        source = (folder / "skill.py").read_text(encoding="utf-8")
        defined = {n.name for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}
        defined |= {t.id for n in ast.parse(source).body if isinstance(n, ast.Assign) for t in n.targets
                    if isinstance(t, ast.Name)}
        assert not defined & set(IN_DIFFTOOLS), f"{folder.name} redefines {sorted(defined & set(IN_DIFFTOOLS))}"
