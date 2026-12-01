"""NEO-008: lock persona headings and authority language to the validator contract."""

from __future__ import annotations

import re
from pathlib import Path

from aura.neo_agents import (
    PERSONA_AUTHORITY_PATTERNS,
    PERSONA_REQUIRED_SECTIONS,
    PERSONA_ROOT,
    ROLES,
    persona_file,
    validate_persona_files,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_persona_schema_and_authority_contract_is_enforced():
    heading_pattern = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
    for role in ROLES:
        path = PROJECT_ROOT / persona_file(role.name)
        text = path.read_text(encoding="utf-8")
        headings = set(heading_pattern.findall(text))

        assert set(PERSONA_REQUIRED_SECTIONS) <= headings
        assert not any(pattern.search(text) for pattern in PERSONA_AUTHORITY_PATTERNS)

    actual_files = {
        path.name
        for path in (PROJECT_ROOT / PERSONA_ROOT).iterdir()
        if path.is_file() and path.suffix == ".md"
    }
    assert actual_files == {Path(persona_file(role.name)).name for role in ROLES}
    assert validate_persona_files(PROJECT_ROOT) == ()
