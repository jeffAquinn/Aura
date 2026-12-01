"""NEO-007: keep the executable worker roster and persona files in parity."""

from __future__ import annotations

from pathlib import Path

from aura.neo_agents import GOVERNED_NEO_LABELS, PERSONA_ROOT, ROLES, persona_file


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_executable_worker_roster_matches_persona_filenames():
    expected_files = {Path(persona_file(role.name)).name for role in ROLES}
    actual_files = {
        path.name
        for path in (PROJECT_ROOT / PERSONA_ROOT).iterdir()
        if path.is_file() and path.suffix == ".md"
    }

    assert len(ROLES) == 11
    assert {role.name for role in ROLES} == GOVERNED_NEO_LABELS
    assert actual_files == expected_files
