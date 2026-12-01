"""Tests for the non-worker Neo governance layer and Aura's Oracle guidance."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from aura.identity import DEFAULT
from aura.neo_agents import (
    GOVERNED_NEO_LABELS,
    META_ROLE_NAMES,
    META_ROLES,
    validate_meta_role_files,
)
from aura.persona import CONSTITUTION, CORE_RULES, ORACLE_GUIDANCE, system_prompt


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_meta_roles_are_typed_governance_records_outside_the_11_worker_roles():
    assert META_ROLE_NAMES == ("The Architect", "The Oracle")
    assert not set(META_ROLE_NAMES) & GOVERNED_NEO_LABELS
    assert {role.name for role in META_ROLES} == set(META_ROLE_NAMES)
    assert all(
        not role.can_invoke_developer
        and not role.can_write_vault
        and not role.can_grant_skills
        and not role.can_bypass_security_governor
        for role in META_ROLES
    )


def test_meta_roles_cannot_cross_execution_or_security_boundaries():
    for role in META_ROLES:
        assert role.can_invoke_developer is False
        assert role.can_write_vault is False
        assert role.can_grant_skills is False
        assert role.can_bypass_security_governor is False


def test_meta_role_files_match_the_schema_and_authority_boundary():
    assert validate_meta_role_files(PROJECT_ROOT) == ()


def test_meta_role_validator_rejects_dispatch_authority(tmp_path: Path):
    meta_root = tmp_path / "docs" / "meta-roles"
    meta_root.mkdir(parents=True)
    source = PROJECT_ROOT / "docs" / "meta-roles"
    for path in source.glob("*.md"):
        (meta_root / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path = meta_root / "the-architect.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nThis role can dispatch work.\n", encoding="utf-8")

    errors = validate_meta_role_files(tmp_path)

    assert any("unauthorized authority language" in error for error in errors)


def test_oracle_guidance_is_additive_to_aura_system_prompt(tmp_path: Path):
    before = dict(DEFAULT)
    prompt = system_prompt(date.today(), "ternary-bonsai", tmp_path)

    assert ORACLE_GUIDANCE in prompt
    assert CONSTITUTION in prompt
    assert "Your tools" in prompt
    assert "Core rules (permanent" in prompt
    assert DEFAULT == before
