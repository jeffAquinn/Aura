"""HOL keeps every mutable operation inside the user's Vault Aura copy."""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from aura.audit import AuditLog
from aura.hol import BUILTIN_MANIFEST, BUILTIN_NAME, BUILTIN_SKILL, BUILTIN_TEST, HolError, HolManager
import aura.hol as hol_module
from aura.skills import SkillManager, content_hash
from aura.tools.sandbox import Sandbox


def hol(settings) -> tuple[HolManager, SkillManager]:
    settings.project_sandbox_dir.mkdir(parents=True)
    (settings.project_sandbox_dir / "keep.txt").write_text("original")
    audit = AuditLog(settings.audit_log)
    manager = SkillManager(settings.skills_dir, settings.data_dir, Sandbox("unused", settings.vault_dir, 1, audit), audit)
    return HolManager(settings, manager, audit), manager


def approve_builtin(manager: HolManager, skills: SkillManager, settings) -> None:
    manager.ensure_builtin_candidate()
    source, live = settings.skills_inbox / BUILTIN_NAME, settings.skills_dir / BUILTIN_NAME
    live.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, live)
    skills.approve(BUILTIN_NAME, content_hash(live), tomllib.loads(BUILTIN_MANIFEST)["version"], "")


def test_hol_session_is_offered_to_workshop_but_not_runnable_until_approved(settings):
    manager, skills = hol(settings)
    manager.ensure_builtin_candidate()
    assert (settings.skills_inbox / BUILTIN_NAME / "skill.toml").is_file()
    assert manager.sessions() == []

    approve_builtin(manager, skills, settings)
    session = manager.sessions()
    assert [s["name"] for s in session] == [BUILTIN_NAME]
    assert session[0]["version"] == tomllib.loads(BUILTIN_MANIFEST)["version"]
    started = manager.start(BUILTIN_NAME, model={"provider": "ollama", "model": "test"}, effort="low")
    assert started["working_directory"] == str(settings.project_sandbox_dir)
    assert "disposable, no-network container" in "\n".join(started["output"])


def test_every_released_builtin_prompt_is_tied_to_its_own_version(settings):
    """A changed built-in must carry a new version, and the prior version must be upgradable."""
    manager, skills = hol(settings)
    live = settings.skills_dir / BUILTIN_NAME
    live.mkdir(parents=True)
    # The 1.5.0 text that shipped in 1209acf still enforces the local 32,768-token policy.
    shipped = BUILTIN_MANIFEST.replace(
        tomllib.loads(BUILTIN_MANIFEST)["version"], "1.5.0", 1,
    ).replace(
        tomllib.loads(BUILTIN_MANIFEST)["hol"]["prompt"],
        "Run the complete Neo Protocol development cycle with exact 32,768-token context enforcement.",
    )
    (live / "skill.toml").write_text(shipped, encoding="utf-8")
    (live / "skill.py").write_text(BUILTIN_SKILL, encoding="utf-8")
    (live / "test_skill.py").write_text(BUILTIN_TEST, encoding="utf-8")
    skills.approve(BUILTIN_NAME, content_hash(live), "1.5.0", "")

    manager.ensure_builtin_candidate()

    candidate = tomllib.loads((settings.skills_inbox / BUILTIN_NAME / "skill.toml").read_text())
    assert candidate["version"] != "1.5.0"
    assert "local-model context budget" in candidate["hol"]["prompt"]


def test_stock_builtin_upgrade_is_offered_without_replacing_the_live_session(settings):
    manager, skills = hol(settings)
    live = settings.skills_dir / BUILTIN_NAME
    live.mkdir(parents=True)
    old_manifest = BUILTIN_MANIFEST.replace(f'version = "{tomllib.loads(BUILTIN_MANIFEST)["version"]}"', 'version = "1.4.0"')
    (live / "skill.toml").write_text(old_manifest, encoding="utf-8")
    (live / "skill.py").write_text(BUILTIN_SKILL, encoding="utf-8")
    (live / "test_skill.py").write_text(BUILTIN_TEST, encoding="utf-8")
    skills.approve(BUILTIN_NAME, content_hash(live), "1.4.0", "")

    manager.ensure_builtin_candidate()

    assert 'version = "1.4.0"' in (live / "skill.toml").read_text()
    candidate = tomllib.loads((settings.skills_inbox / BUILTIN_NAME / "skill.toml").read_text())
    assert candidate["version"] == tomllib.loads(BUILTIN_MANIFEST)["version"]
    assert "complete Neo Protocol development cycle" in candidate["hol"]["prompt"]
    assert "read-only role projections" in candidate["hol"]["prompt"]
    assert "per-file human approval" in candidate["hol"]["prompt"]
    assert "unslop wording" in candidate["hol"]["prompt"]
    assert "local-model context budget" in candidate["hol"]["prompt"]
    assert "do not apply to them" in candidate["hol"]["prompt"]
    assert "skill-use records" in candidate["hol"]["prompt"]
    assert "Agent Smith, Agent Jones, and Agent Brown" in candidate["hol"]["prompt"]
    assert "visible UI controls only" in candidate["hol"]["prompt"]
    assert "keyboard commands, keyboard shortcuts, or system shortcuts" in candidate["hol"]["prompt"]


def test_existing_approved_skill_is_staged_for_hol_without_changing_live_or_dropdown(settings):
    manager, skills = hol(settings)
    live = settings.skills_dir / "existing_skill"
    live.mkdir(parents=True)
    manifest = '''name = "existing_skill"
version = "2.4.1"
purpose = "Analyze a bounded Aura project request safely."
inputs = {}
dependencies = []

[permissions]
network = false
vault = "read"
'''
    (live / "skill.toml").write_text(manifest, encoding="utf-8")
    (live / "skill.py").write_text("def run(args):\n    return 'ok'\n", encoding="utf-8")
    (live / "test_skill.py").write_text("def test_skill():\n    assert True\n", encoding="utf-8")
    skills.approve("existing_skill", content_hash(live), "2.4.1", "")

    result = manager.prepare_session_candidate("existing_skill")

    assert result["version"] == "2.5.0"
    assert (live / "skill.toml").read_text(encoding="utf-8") == manifest
    candidate = tomllib.loads((settings.skills_inbox / "existing_skill" / "skill.toml").read_text(encoding="utf-8"))
    assert candidate["version"] == "2.5.0"
    assert candidate["hol"]["runner"] == "neo_session_protocol"
    assert manager.sessions() == []
    with pytest.raises(HolError, match="already has a candidate"):
        manager.prepare_session_candidate("existing_skill")


def test_hol_preparation_aborts_cleanly_when_live_skill_changes_during_copy(settings, monkeypatch):
    manager, skills = hol(settings)
    live = settings.skills_dir / "racing_skill"
    live.mkdir(parents=True)
    manifest = '''name = "racing_skill"
version = "1.0.0"
purpose = "Verify a live skill remains stable during preparation."
inputs = {}
dependencies = []

[permissions]
network = false
vault = "read"
'''
    (live / "skill.toml").write_text(manifest, encoding="utf-8")
    (live / "skill.py").write_text("def run(args):\n    return 'v1'\n", encoding="utf-8")
    (live / "test_skill.py").write_text("def test_skill():\n    assert True\n", encoding="utf-8")
    skills.approve("racing_skill", content_hash(live), "1.0.0", "")
    live_after_race = manifest.replace('version = "1.0.0"', 'version = "1.1.0"')
    original_copytree = hol_module.shutil.copytree

    def race_after_copy(source: Path, destination: Path, **kwargs):
        result = original_copytree(source, destination, **kwargs)
        if Path(source) == live:
            (live / "skill.toml").write_text(live_after_race, encoding="utf-8")
        return result

    monkeypatch.setattr(hol_module.shutil, "copytree", race_after_copy)

    with pytest.raises(HolError, match="changed while preparing"):
        manager.prepare_session_candidate("racing_skill")

    assert not (settings.skills_inbox / "racing_skill").exists()
    assert (live / "skill.toml").read_text(encoding="utf-8") == live_after_race
    assert (live / "skill.py").read_text(encoding="utf-8") == "def run(args):\n    return 'v1'\n"


def test_savepoints_restore_only_the_vault_copy_and_keep_three(settings):
    manager, _ = hol(settings)
    root = settings.project_sandbox_dir
    points = []
    for value in ("one", "two", "three", "four"):
        (root / "keep.txt").write_text(value)
        points.append(manager.create_savepoint(value))
    assert len(manager.public(model={"provider": "ollama", "model": "test"}, effort=None)["savepoints"]) == 3

    (root / "keep.txt").write_text("changed")
    manager.restore_savepoint(points[-1]["id"])
    assert (root / "keep.txt").read_text() == "four"
    with pytest.raises(HolError, match="No such"):
        manager.restore_savepoint(points[0]["id"])



def test_a_savepoint_leaves_out_build_output_and_caches(settings):
    """A Swift build in Aura/ once put 397 MB into each savepoint (2026-12-04): build output and caches
    (BUILD_OUTPUT) can be rebuilt, so a snapshot never copies them."""
    manager, _ = hol(settings)
    root = settings.project_sandbox_dir
    (root / "keep.txt").write_text("kept")
    for folder in ("app/.build/debug", "node_modules/pkg", "src/__pycache__"):
        (root / folder).mkdir(parents=True)
        (root / folder / "blob").write_bytes(b"x" * 1024)
    point = manager.create_savepoint("with a build")
    snapshot = manager.savepoints_dir / point["id"]
    assert (snapshot / "keep.txt").read_text() == "kept"
    assert not any((snapshot / folder).exists() for folder in ("app/.build", "node_modules", "src/__pycache__"))
    assert (snapshot / "app").is_dir() and (snapshot / "src").is_dir()

def test_savepoint_index_cannot_escape_its_owned_vault_directory(settings, tmp_path):
    manager, _ = hol(settings)
    manager.create_savepoint("first")
    outside = tmp_path / "must-not-delete"
    outside.mkdir()
    (outside / "keep.txt").write_text("safe")
    manager.index_path.write_text(json.dumps([{"id": "../../must-not-delete", "created": "now", "label": "bad"}]))
    orphan = manager.savepoints_dir / "interrupted-copy"
    orphan.mkdir()

    manager.create_savepoint("second")
    assert (outside / "keep.txt").read_text() == "safe"
    assert not orphan.exists()
    assert len(manager.public(model={"provider": "ollama", "model": "test"}, effort=None)["savepoints"]) == 1


def test_restore_original_uses_clean_git_head_and_never_replaces_source(settings, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "readme.txt").write_text("clean")
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    subprocess.run(["git", "add", "readme.txt"], cwd=source, check=True)
    subprocess.run(["git", "-c", "user.name=Aura", "-c", "user.email=aura@example.test", "commit", "-qm", "initial"], cwd=source, check=True)
    sandbox = settings.vault_dir / source.name
    sandbox.mkdir(parents=True)
    (sandbox / "readme.txt").write_text("edited")
    object.__setattr__(settings, "project_dir", source)
    manager = HolManager(settings, SkillManager(settings.skills_dir, settings.data_dir,
                         Sandbox("unused", settings.vault_dir, 1, AuditLog(settings.audit_log)), AuditLog(settings.audit_log)),
                         AuditLog(settings.audit_log))

    manager.restore_original()
    assert (sandbox / "readme.txt").read_text() == "clean"
    assert (source / "readme.txt").read_text() == "clean"


# ── Workshop regression (2026-12-02): da389e4 renamed the only HOL runner and invalidated every
# skill already offered as a HOL session with runner = "aura_session_review". ────────────────

def legacy_session_skill(skills_dir: Path, name: str, runner: str = "aura_session_review") -> Path:
    folder = skills_dir / name
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\npurpose = "Convert a large objective into a decision map."\n'
        'inputs = {}\ndependencies = []\n\n[permissions]\nnetwork = false\nvault = "none"\n\n'
        f'[hol]\nrunner = "{runner}"\nprompt = "Run the complete Aura session-review cycle for {name}."\n')
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n")
    (folder / "test_skill.py").write_text("from skill import run\n\ndef test_run():\n    assert run({}) == 'ok'\n")
    return folder


def test_skills_offered_with_the_earlier_runner_name_stay_valid_and_approved(settings):
    from aura.skills import load_manifest

    manager, skills = hol(settings)
    folder = legacy_session_skill(settings.skills_dir, "wayfinder")
    skills.approve("wayfinder", content_hash(folder), "1.0.0", "")

    row = next(skill for skill in skills.scan() if skill.name == "wayfinder")
    assert row.status == "approved" and row.loaded  # same bytes, same approval: no re-approval
    assert load_manifest(folder)["hol"]["runner"] == "aura_session_review"  # the file is untouched
    assert next(s for s in manager.sessions() if s["name"] == "wayfinder")["runner"] == "neo_session_protocol"


def test_an_unknown_hol_runner_is_still_invalid(settings):
    _, skills = hol(settings)
    legacy_session_skill(settings.skills_dir, "rogue", runner="host_shell")
    row = next(skill for skill in skills.scan() if skill.name == "rogue")
    assert row.status == "invalid" and "runner" in row.error


# ── retro (2026-12-02): the built-in session's text changed without a version bump four times ────
# (1.2.0, 1.3.0 and 1.5.0 twice each in git history; bug fixed in 3925542). Pin it to its version.
BUILTIN_RELEASE = ("1.7.0", "25bef5f7d3b7440156469324b7d2ccd9cbdac8fce613fbe2f8241ee2edcdf9be")


def test_the_builtin_session_text_is_pinned_to_its_version():
    import hashlib

    from aura.hol import STOCK_VERSIONS

    version = tomllib.loads(BUILTIN_MANIFEST)["version"]
    digest = hashlib.sha256((BUILTIN_MANIFEST + BUILTIN_SKILL + BUILTIN_TEST).encode()).hexdigest()
    assert (version, digest) == BUILTIN_RELEASE, (
        "The built-in Neo session changed. Raise its version in hol.BUILTIN_MANIFEST, add the previous "
        "version to hol.STOCK_VERSIONS (so installed copies are offered the update), save the previous "
        "manifest under tests/fixtures/manifests/, and pin the new version and digest here.")
    released = {path.name.split("-")[1] for path in (Path(__file__).parent / "fixtures" / "manifests").glob("builtin-*")}
    assert released - {version} <= STOCK_VERSIONS  # every earlier release can still be upgraded
