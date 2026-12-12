"""skills-audit-plan.md Step 4 (R5 + R8): the shared diff module stays one module, and the batch's
host-side acceptance checks. Skill code is only read here, never imported or run."""

import ast

from aura.config import PROJECT_DIR

SKILLS = PROJECT_DIR / "skills"
SOURCE = SKILLS / "_shared" / "difftools.py"
USERS = ("release_notes", "security_controls", "spec_review", "diff_scope_review", "handoff")
TOKEN_TESTS = ("security_controls", "diff_scope_review", "handoff")


def test_each_skill_that_uses_the_shared_module_carries_an_identical_copy():
    source = SOURCE.read_bytes()
    carriers = sorted(path.parent.name for path in SKILLS.glob("*/difftools.py") if path.parent.name != "_shared")
    assert carriers == sorted(USERS)
    for name in USERS:
        assert (SKILLS / name / "difftools.py").read_bytes() == source, f"skills/{name}/difftools.py differs from {SOURCE}"
        assert "from difftools import" in (SKILLS / name / "skill.py").read_text(encoding="utf-8"), name


def _shared_tokens(name: str) -> str:
    tree = ast.parse((SKILLS / name / "test_skill.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SHARED_TOKENS")
    return ast.dump(node.value)


def test_the_three_secret_checking_skills_test_the_same_token_set():
    first = _shared_tokens(TOKEN_TESTS[0])
    assert all(_shared_tokens(name) == first for name in TOKEN_TESTS[1:])


def test_no_manifest_names_the_old_session_runner():
    assert [p for p in SKILLS.glob("*/skill.toml") if "aura_session_review" in p.read_text(encoding="utf-8")] == []
