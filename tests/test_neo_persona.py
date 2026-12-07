"""Static validation for the descriptive Neo persona files."""

from __future__ import annotations

from pathlib import Path
import shutil

from aura.neo_agents import PERSONA_REQUIRED_SECTIONS, validate_persona_files


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _copy_personas(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    shutil.copytree(PROJECT_ROOT / "docs" / "neo-agents", project / "docs" / "neo-agents")
    return project


def test_persona_files_match_the_governed_roster_and_schema():
    assert validate_persona_files(PROJECT_ROOT) == ()
    assert PERSONA_REQUIRED_SECTIONS == (
        "Identity",
        "Psychology",
        "Strengths",
        "Blind Spots",
        "Failure Modes",
        "Archetype Mapping",
        "Lifecycle Focus",
        "Authority Boundary",
    )


def test_persona_validator_rejects_missing_extra_and_malformed_files(tmp_path: Path):
    missing = _copy_personas(tmp_path / "missing")
    (missing / "docs" / "neo-agents" / "neo.md").unlink()
    assert "missing persona file: neo.md" in validate_persona_files(missing)

    extra = _copy_personas(tmp_path / "extra")
    (extra / "docs" / "neo-agents" / "unexpected.md").write_text("# Unexpected\n", encoding="utf-8")
    assert "unexpected persona file: unexpected.md" in validate_persona_files(extra)

    malformed = _copy_personas(tmp_path / "malformed")
    path = malformed / "docs" / "neo-agents" / "neo.md"
    text = path.read_text(encoding="utf-8").replace("## Failure Modes", "## Removed Section", 1)
    path.write_text(text, encoding="utf-8")
    assert "neo.md missing section: Failure Modes" in validate_persona_files(malformed)


def test_persona_validator_rejects_authority_granting_language(tmp_path: Path):
    project = _copy_personas(tmp_path)
    path = project / "docs" / "neo-agents" / "neo.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nThis role can directly execute skills.\n", encoding="utf-8")

    errors = validate_persona_files(project)

    assert any("neo.md contains unauthorized authority language" in error for error in errors)


def test_auras_instructions_say_who_does_what_in_create():
    """Aura once described Create with the roles inverted (2026-12-06): nothing she read said who does what."""
    from datetime import date
    from pathlib import Path

    from aura.persona import system_prompt

    for trinity in (False, True):
        text = " ".join(system_prompt(date(2026, 12, 6), "test", Path("/tmp/vault"), trinity=trinity).split())
        assert "Trinity plans and reviews in ChatView" in text
        assert "Neo builds and integrates in the HOL Terminal" in text
        assert "ships there by the user's Allow and Push" in text
        assert "Aura/docs/specs/create-roles.md" in text
