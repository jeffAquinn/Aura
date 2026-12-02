"""Manifest rules never reject a skill Aura has already written or approved (retro, 2026-12-02).

da389e4 narrowed the HOL runner rule and turned 13 approved live skills "invalid" with no failing
test. These frozen manifests are the shapes Aura has actually written: every live skill as of
2026-12-02 and every released built-in session (tests/fixtures/manifests). A rule change that
rejects one of them fails here; for the real registry, run `uv run python scripts/check-live-skills.py`.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from aura.skills import load_manifest

FIXTURES = Path(__file__).parent / "fixtures" / "manifests"
REPO_SKILLS = Path(__file__).resolve().parents[1] / "skills"


@pytest.mark.parametrize("manifest", sorted(FIXTURES.glob("*.toml")), ids=lambda path: path.stem)
def test_every_manifest_aura_has_written_still_passes(manifest, tmp_path):
    text = manifest.read_text(encoding="utf-8")
    folder = tmp_path / tomllib.loads(text)["name"]
    folder.mkdir()
    (folder / "skill.toml").write_text(text, encoding="utf-8")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n", encoding="utf-8")
    (folder / "test_skill.py").write_text("from skill import run\n\n\ndef test_run():\n    assert run({}) == 'ok'\n",
                                          encoding="utf-8")
    load_manifest(folder)  # raises SkillError if a rule now rejects what Aura already wrote


@pytest.mark.parametrize("folder", sorted(p.parent for p in REPO_SKILLS.glob("*/skill.toml")), ids=lambda p: p.name)
def test_every_repository_skill_passes_the_manifest_check(folder):
    """The Workshop offers these to the Skills Inbox; each must be able to pass the audit's first rule."""
    load_manifest(folder)
