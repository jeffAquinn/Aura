"""Security T2. Synthetic data only. No real owner prompt or live Vault."""

import shutil
from types import SimpleNamespace

import pytest
from conftest import make_aura

from aura import holds
from aura.audit import acting_as, asked_by_actor
from aura.developer import vault_tasks
from aura.developer.container import DevContainer
from aura.hol_agent import HolAgent, ShipRefused
from aura.holds import OwnerCases
from aura.sandbox_inputs import InputRefused
from aura.shelf_index import ShelfIndex
from aura.tools.sandbox import Sandbox, SandboxUnavailable, vault_mount
from aura.tools.vault import VaultError
from aura.wisdom import WisdomIndex


@pytest.fixture
def vault(settings):
    aura, _ = make_aura(settings)
    return aura.toolbox.vault


@pytest.fixture
def owner(settings, vault):
    with acting_as("user"):
        yield OwnerCases(settings.data_dir, vault.root)


def test_hold_follows_exact_copy_and_edited_path_across_restart(vault, settings, owner):
    path = vault.root / "example.md"
    path.write_bytes(b"denied material")
    store = owner
    case = store.flag(path)
    path.rename(vault.root / "renamed.md")
    path.write_bytes(b"new version")
    other, _ = make_aura(settings, fresh=False)
    for name in ("example.md", "renamed.md"):
        with pytest.raises(VaultError, match="unavailable"):
            other.toolbox.vault.read(name)
    with acting_as("neo"), pytest.raises(PermissionError):
        store.release(case)
    store.release(case)
    assert other.toolbox.vault.read("example.md") == "new version"


def test_no_search_cache_or_write_bypass(vault, settings, owner):
    note = vault.root / "Wisdom" / "Test.md"
    note.parent.mkdir(exist_ok=True)
    note.write_text("# Mariners\n\nMariners follow celestial navigation. " * 100)
    vault.corrections.add("Test", scope="all", fence="Wisdom/*.md")
    wisdom = WisdomIndex(vault.root, settings.data_dir, vault.corrections, holds=vault.holds)
    shelf = ShelfIndex(vault.root, ("Wisdom",), holds=vault.holds)
    query = "celestial navigation"
    assert wisdom.section(query) and shelf.search(query, 2)
    assert "Mariners" in vault.search(query, folder="Wisdom")
    source = vault.root / "Knowledge" / "duplicate.md"
    source.parent.mkdir(exist_ok=True)
    shutil.copyfile(note, source)
    assert "Mariners" in vault.search_knowledge(query)
    owner.flag(note)
    assert not wisdom.section(query)
    assert not shelf.search(query, 2)
    assert "Mariners" not in vault.search(query, folder="Wisdom")
    assert "Mariners" not in vault.search_knowledge(query)
    original = note.read_bytes()
    with pytest.raises(VaultError):
        vault.write_atomic("shipped.md", original)
    with pytest.raises(VaultError):
        vault.write_atomic("Wisdom/Test.md", "replacement", overwrite=True)
    with pytest.raises(VaultError):
        vault.delete("Knowledge/duplicate.md")
    assert note.read_bytes() == source.read_bytes() == original
    assert not (vault.root / "shipped.md").exists()
    assert vault.write("unrelated.md", "unaffected")
    assert vault.read("unrelated.md") == "unaffected"


@pytest.mark.parametrize("failure", ["missing", "corrupt"])
def test_damaged_store_never_becomes_empty(vault, owner, failure):
    path = vault.root / "held.md"
    path.write_bytes(b"not for a model")
    owner.flag(path)
    ledger = vault.holds.path
    assert not ledger.is_relative_to(vault.root)
    if failure == "missing":
        ledger.unlink()
    else:
        ledger.write_bytes(b"{}")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("held.md")
    assert not ledger.exists() or ledger.read_bytes() == b"{}"


def test_developer_cannot_receive_held_input(vault, owner, tmp_path):
    path = vault.root / "Project" / "note.md"
    path.parent.mkdir()
    path.write_bytes(b"never stage")
    owner.flag(path)
    work = tmp_path / "work"
    with pytest.raises(vault_tasks.VaultTaskError):
        vault_tasks.prepare(vault, "Project", work)
    assert not (work / "note.md").exists()


def test_owner_only_and_overlapping_holds(vault, owner):
    note = vault.root / "unique-private-filename.md"
    note.write_bytes(b"unique private bytes")
    first = owner.flag(note)
    second = owner.flag(note)
    assert not hasattr(vault.holds, "release")
    assert note.name.encode() not in owner.path.read_bytes()
    assert note.read_bytes() not in owner.path.read_bytes()
    with asked_by_actor("neo"):
        for attempt in (owner.active, lambda: owner.release(first), lambda: owner.flag(note)):
            with pytest.raises(PermissionError):
                attempt()
    owner.release(first)
    with pytest.raises(VaultError):
        vault.read(note.name)
    with pytest.raises(ValueError):
        owner.release(first)
    owner.release(second)
    assert vault.read(note.name) == "unique private bytes"


def test_reauth_denial_never_releases(vault, owner, monkeypatch):
    path = vault.root / "note.md"
    path.write_bytes(b"keep private")
    case = owner.flag(path)
    monkeypatch.setattr(holds.sys, "platform", "darwin")
    monkeypatch.setattr(holds.sys, "argv", ["holds", "release", case])
    for channel in (holds.sys.stdin, holds.sys.stdout):
        monkeypatch.setattr(channel, "isatty", lambda: True)
    monkeypatch.setattr(holds.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    with acting_as("aura"):
        assert holds.main() == 1
    assert owner.active()[0]["id"] == case


def test_block_before_ship_including_a_late_flag_and_a_mixed_batch(vault, owner, tmp_path):
    project = vault.root / "Project"
    project.mkdir()
    source = project / "source.md"
    source.write_bytes(b"input")
    work = tmp_path / "work"
    copy = vault_tasks.prepare(vault, "Project", work)
    (work / "report.md").write_bytes(b"report")
    (work / "another.md").write_bytes(b"other output")
    changes = vault_tasks.collect(vault, copy, work)
    assert len(changes) == 2
    case = owner.flag(source)
    allowed = [True, True]
    with pytest.raises(ShipRefused) as refusal:
        HolAgent._ship(SimpleNamespace(vault=vault), "session", "", "", None, copy,
                       work, changes, allowed, "override", "test")
    assert not refusal.value.takes_reason
    assert all("Not applied" in line for line in vault_tasks.apply(vault, copy, work, changes, allowed))
    assert not vault_tasks.blocked(vault, copy, changes, [False, False])
    owner.release(case)
    duplicate = vault.root / "other.md"
    duplicate.write_bytes(b"report")
    owner.flag(duplicate)
    assert all("Not applied" in line for line in vault_tasks.apply(vault, copy, work, changes, allowed))
    assert list(project.iterdir()) == [source]


def test_broad_mount_snapshot_and_check_refused_before_launch(vault, owner, tmp_path):
    note = vault.root / "aaa.md"
    note.write_bytes(b"no launch")
    owner.flag(note)
    sandbox = Sandbox("unused", vault.root, 1, vault.audit)
    sandbox.holds = vault.holds
    with pytest.raises(InputRefused), vault_mount(sandbox, ["aaa.md"]):  # T3: the held file itself
        pytest.fail("unexpected mount")
    (vault.root / "bbb.md").write_bytes(b"not held")
    with vault_mount(sandbox, ["bbb.md"]) as staged:  # and no longer every other file with it
        assert [p.name for p in staged.folder.iterdir()] == ["bbb.md"]
    with pytest.raises(SandboxUnavailable):  # a copy that wasn't checked file by file is still refused
        sandbox.command("docker", "test", mounts=((vault.root, "/vault"),))
    assert "/vault" not in " ".join(sandbox.command("docker", "test"))
    container = DevContainer(sandbox, None, vault.audit)
    assert container.run_check(tmp_path, "unused", 1, None).status == "interrupted"
    with pytest.raises(vault_tasks.VaultTaskError):
        HolAgent._prepare(SimpleNamespace(vault=vault), vault.root, tmp_path / "workspace")
    assert not (tmp_path / "workspace" / note.name).exists()


def test_restart_does_not_reinitialize_after_loss(vault, settings, owner):
    owner.path.unlink()
    assert holds.HoldStore(settings.data_dir, vault.root).snapshot().unavailable
    assert not owner.path.exists()
    with pytest.raises(ValueError):
        holds.HoldStore(vault.root / "nested", vault.root)


# Code review of T1-T2 (2026-12-22): one test for each fix.


@pytest.mark.parametrize("left", ["no ledger", "empty ledger"])
def test_a_first_start_stopped_before_the_marker_resumes(vault, tmp_path, left):
    data = tmp_path / "fresh-data"
    holds.HoldStore(data, vault.root)
    marker = data / ".security-holds-initialized"
    marker.unlink()  # the start was stopped between the ledger and the marker
    if left == "no ledger":
        (data / "security-holds" / "cases.json").unlink()
    again = holds.HoldStore(data, vault.root)
    assert marker.exists() and not again.snapshot().unavailable


def test_a_ledger_with_cases_and_no_marker_stays_closed(vault, settings, owner):
    path = vault.root / "held.md"
    path.write_bytes(b"not for a model")
    owner.flag(path)
    owner.marker.unlink()
    assert holds.HoldStore(settings.data_dir, vault.root).snapshot().unavailable
    assert not owner.marker.exists()


def test_a_path_hold_matches_through_a_linked_vault_root(vault, owner, tmp_path):
    note = vault.root / "Wisdom" / "Linked.md"
    note.parent.mkdir(exist_ok=True)
    note.write_bytes(b"first text")
    owner.flag(note)
    note.write_bytes(b"edited text")  # the digest no longer matches: only the path can
    link = tmp_path / "linked-vault"
    link.symlink_to(vault.root)
    assert vault.holds.snapshot().blocks(link / "Wisdom" / "Linked.md", b"edited text")


def test_a_large_file_is_checked_whole_not_dropped(vault, owner, monkeypatch):
    from aura import shelf_index
    from aura.tools import vault as vault_module

    monkeypatch.setattr(vault_module, "KNOWLEDGE_READ_BYTES", 64)
    monkeypatch.setattr(shelf_index, "FILE_BYTES", 64)
    folder = vault.root / "Knowledge"
    folder.mkdir(exist_ok=True)
    (folder / "large.md").write_text("# Guide\n\nLighthouse keepers trim wicks nightly.\n" + "padding " * 50)
    held = folder / "secret.md"
    held.write_text("# Secret\n\nLighthouse keepers hide a code.\n" + "padding " * 50)
    unrelated = vault.root / "unrelated.md"
    unrelated.write_bytes(b"any held note")
    owner.flag(unrelated)
    owner.flag(held)
    found = vault.search_knowledge("lighthouse keepers")
    assert "trim wicks" in found and "hide a code" not in found
    shelf = shelf_index.ShelfIndex(vault.root, ("Knowledge",), holds=vault.holds)
    assert [p.path for p in shelf.search("lighthouse keepers", 5)] == ["Knowledge/large.md"]


def test_a_refresh_that_meets_a_hold_leaves_no_partial_copy(vault, owner, tmp_path):
    from aura.hol_agent import HolAgentError

    project = vault.root / "Project"
    project.mkdir()
    (project / "a.md").write_bytes(b"first")
    (project / "b.md").write_bytes(b"second")
    owner.flag(project / "b.md")
    agent = SimpleNamespace(vault=vault, _save_record=lambda s: pytest.fail("saved a refused refresh"))
    agent._prepare = lambda source, work: HolAgent._prepare(agent, source, work)
    session = SimpleNamespace(root=tmp_path / "session", copy=SimpleNamespace(folder="Project"), work=tmp_path / "old")
    session.root.mkdir()
    with pytest.raises(HolAgentError, match="unavailable"):
        HolAgent._refresh_workspace(agent, session)
    assert list(session.root.iterdir()) == [] and session.work == tmp_path / "old"


def test_flag_and_release_are_audited_by_case_only(vault, settings, monkeypatch, capsys):
    import subprocess
    import sys

    from aura.config import Settings

    path = vault.root / "audited.md"
    path.write_bytes(b"held bytes")
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["holds", "flag", "audited.md"])
    with asked_by_actor("user"):
        assert holds.main() == 0
        case = capsys.readouterr().out.split()[-1]
        monkeypatch.setattr(sys, "argv", ["holds", "release", case])
        assert holds.main() == 0
    log = settings.audit_log.read_text()
    assert '"vault_hold_flagged"' in log and '"vault_hold_released"' in log and log.count(case) == 2
    assert "audited.md" not in log and holds.hashlib.sha256(b"held bytes").hexdigest() not in log


def test_a_flagged_file_cant_be_moved_out_of_the_vault_by_tidying(vault, owner, tmp_path):
    # Aura's review 6: "only moves out" must not be a way around a hold. Tidying moves clutter to the
    # Trash; a flagged file stays where it is, and so does any folder while a hold is active.
    scratch = vault.root / "_scratch"
    (scratch / "build").mkdir(parents=True)
    (scratch / "held.md").write_bytes(b"not for a model")
    (scratch / "other.md").write_bytes(b"plain clutter")
    owner.flag(scratch / "held.md")
    trash = tmp_path / "trash"
    trash.mkdir(mode=0o700)  # the owner's alone, as the folder for removed things must be
    said = vault.trash(["_scratch/held.md", "_scratch/build", "_scratch/other.md"], trash_dir=trash)
    assert (scratch / "held.md").exists() and (scratch / "build").is_dir()
    assert [p.name for p in trash.iterdir()] == ["other.md"]
    assert "not for a model" not in said and "unavailable" in said


def test_a_fresh_copy_carries_the_creation_time_and_arrives_now(tmp_path):
    # The one copy used for the Vault (holds.fresh_copy), also as shutil.copytree's copy_function.
    import os

    source = tmp_path / "from" / "tool.sh"
    source.parent.mkdir()
    source.write_text("#!/bin/sh\n")
    source.chmod(0o755)
    os.utime(source, (1_700_000_000, 1_700_000_000))  # on APFS this moves the creation time back too
    born = os.stat(source).st_birthtime
    shutil.copytree(source.parent, tmp_path / "to", copy_function=holds.fresh_copy)
    copied = os.stat(tmp_path / "to" / "tool.sh")
    assert abs(copied.st_birthtime - born) < 2 and copied.st_mtime > born + 1000 and copied.st_mode & 0o111
    link, new = tmp_path / "link.sh", tmp_path / "new.sh"
    link.symlink_to(source)  # a link made today to an old file: the earlier of the two is carried
    new.write_text("made today\n")
    holds.keep_birth_time(link, new)
    assert abs(os.stat(new).st_birthtime - born) < 2 and os.stat(new).st_mtime > born + 1000
