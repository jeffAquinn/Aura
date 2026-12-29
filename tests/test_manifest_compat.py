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


# ── [host_inputs]: inputs Aura fills from the conversation (packet 15, Aura's ruling D1, 2026-12-27) ──


def _skill(tmp_path, body: str, name: str = "browse"):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "skill.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\npurpose = "Turn a command into the next step for a page."\ndependencies = []\n' + body,
        encoding="utf-8")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n", encoding="utf-8")
    (folder / "test_skill.py").write_text("def test_run():\n    pass\n", encoding="utf-8")
    return folder


INPUTS = '\n[inputs]\ncommand = "what was said"\npage = "the page"\nwhere = "its address"\n'


def test_host_inputs_name_an_input_and_one_of_the_fixed_sources(tmp_path):
    from aura.skills import HOST_SOURCES

    assert HOST_SOURCES == ("last_page_text", "last_page_address", "last_page_next_start", "pages_read_addresses")
    body = INPUTS + '\n[host_inputs]\npage = "last_page_text"\nwhere = "last_page_address"\n\n[permissions]\nnetwork = false\nvault = "none"\n'
    manifest = load_manifest(_skill(tmp_path, body))
    assert manifest["host_inputs"] == {"page": "last_page_text", "where": "last_page_address"}
    assert set(manifest["inputs"]) == {"command", "page", "where"}  # still declared: the audit shows what each is
    assert load_manifest(_skill(tmp_path, INPUTS, "plain"))["host_inputs"] == {}  # none: every skill written so far


@pytest.mark.parametrize("table, why", [
    ('[host_inputs]\nmissing = "last_page_text"\n', "isn't one of its inputs"),
    ('[host_inputs]\npage = "the_whole_vault"\n', "must be one of"),
    ('[host_inputs]\npage = 7\n', "must be one of"),
    ('host_inputs = "page"\n', "must be a table"),
    ('[host_inputs]\npage = "last_page_text"\n\n[permissions]\nvault = "read"\n', "reads the Vault"),
])
def test_host_inputs_that_break_the_rule_are_refused(tmp_path, table, why):
    from aura.skills import SkillError

    top = table if not table.startswith("[") else ""
    body = top + INPUTS + ("\n" + table if table.startswith("[") else "")
    with pytest.raises(SkillError, match=why):
        load_manifest(_skill(tmp_path, body))

