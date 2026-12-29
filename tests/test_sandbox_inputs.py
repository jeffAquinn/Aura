"""Security T3: each sandbox gets only its named inputs (docs/security-containment-plan.md).

Synthetic data only. Docker is mocked: the fake `docker run` lists what the /vault mount holds."""

from __future__ import annotations

import functools
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import content_hash

from aura import holds, private_places, sandbox_inputs
from aura.audit import AuditLog, asked_by_actor
from aura.sandbox_inputs import InputRefused
from aura.skills import SkillManager, vault_inputs
from aura.tools import sandbox as sb
from aura.tools.sandbox import (
    RunResult,
    Sandbox,
    SandboxUnavailable,
    describe_run,
    sandbox_tools,
)

stage = functools.partial(sandbox_inputs.stage, policy=holds.EMPTY)  # F3: the holds are always given


@pytest.fixture
def root(tmp_path):
    vault = tmp_path / "vault"
    (vault / "notes/deep").mkdir(parents=True)
    (vault / "budget.csv").write_text("rent,900")
    (vault / "neighbour.md").write_text("not asked for")
    (vault / "notes/a.md").write_text("a")
    (vault / "notes/deep/b.md").write_text("b")
    return vault.resolve()


def files_in(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def policy_for(path: Path | None = None, data: bytes | None = None) -> holds.Policy:
    import hashlib
    return holds.Policy("test", frozenset({holds._key(path)} if path else ()),
                        frozenset({hashlib.sha256(data if data is not None else b"other held bytes").hexdigest()}))


# ── staging ─────────────────────────────────────────────────────────────────────────────────


def test_only_the_named_file_and_folder_are_staged_at_their_vault_paths(root):
    staged = stage(root, ["budget.csv", "notes"])
    try:
        assert files_in(staged.folder) == ["budget.csv", "notes/a.md", "notes/deep/b.md"]  # no neighbour.md
        assert not staged.folder.is_relative_to(root)
        assert set(staged.manifest) == {"budget.csv", "notes/a.md", "notes/deep/b.md"}
        assert staged.folder.stat().st_mode & 0o077 == 0 or staged.home.stat().st_mode & 0o077 == 0  # private
    finally:
        staged.remove()
    assert not staged.home.exists()


def test_a_file_named_twice_or_inside_a_named_folder_is_supplied_once(root):
    staged = stage(root, ["notes", "notes/a.md", "budget.csv", "budget.csv"])
    try:
        assert files_in(staged.folder) == ["budget.csv", "notes/a.md", "notes/deep/b.md"]
    finally:
        staged.remove()


def test_no_list_is_an_empty_folder(root):
    staged = stage(root, [])
    try:
        assert staged.folder.is_dir() and list(staged.folder.iterdir()) == [] and staged.manifest == {}
    finally:
        staged.remove()


def test_a_vault_prefix_is_read_as_vault_relative(root):
    staged = stage(root, ["/vault/budget.csv", "./notes/a.md"])
    try:
        assert files_in(staged.folder) == ["budget.csv", "notes/a.md"]
    finally:
        staged.remove()


@pytest.mark.parametrize("entry", ["", ".", "/", "/vault", "/vault/", "../outside.md", "notes/../../outside.md",
                                   "/etc/hosts", ".hidden/x.md", "notes/.secret", "missing.md", "notes/missing.md",
                                   "link.md", "linked/a.md", "pipe", private_places.MOMENTS + "/m.md"])
def test_roots_escapes_links_special_and_missing_files_are_refused_whole(root, tmp_path, entry):
    (tmp_path / "outside.md").write_text("outside")
    os.symlink(tmp_path / "outside.md", root / "link.md")
    os.symlink(root / "notes", root / "linked")
    os.mkfifo(root / "pipe")
    (root / ".hidden").mkdir()
    (root / ".hidden/x.md").write_text("x")
    (root / "notes/.secret").write_text("x")
    (root / private_places.MOMENTS).mkdir(parents=True)
    (root / private_places.MOMENTS / "m.md").write_text("m")
    before = set(Path(sandbox_inputs.tempfile.gettempdir()).glob(sandbox_inputs.PREFIX + "*"))
    with pytest.raises(InputRefused):
        stage(root, ["budget.csv", entry])  # never a partial input: budget.csv alone is not supplied
    assert set(Path(sandbox_inputs.tempfile.gettempdir()).glob(sandbox_inputs.PREFIX + "*")) == before


def test_links_and_special_files_inside_a_named_folder_are_left_out_and_counted(root, tmp_path):
    (tmp_path / "outside.md").write_text("outside")
    os.symlink(tmp_path / "outside.md", root / "notes/link.md")
    os.mkfifo(root / "notes/pipe")
    staged = stage(root, ["notes"])
    try:
        assert files_in(staged.folder) == ["notes/a.md", "notes/deep/b.md"]
        assert staged.left_out == 2
    finally:
        staged.remove()


def test_a_held_named_file_refuses_the_run_without_details(root):
    with pytest.raises(InputRefused) as refused:
        stage(root, ["notes/a.md", "budget.csv"], policy=policy_for(root / "budget.csv"))
    assert str(refused.value) == holds.REFUSAL


def test_a_held_copy_under_another_name_is_refused_by_its_bytes(root):
    with pytest.raises(InputRefused):
        stage(root, ["budget.csv"], policy=policy_for(data=b"rent,900"))


def test_a_held_sibling_is_not_supplied_and_the_named_file_still_is(root):
    policy = policy_for(root / "neighbour.md")
    staged = stage(root, ["budget.csv"], policy=policy)
    try:
        assert files_in(staged.folder) == ["budget.csv"]
    finally:
        staged.remove()
    staged = stage(root, ["notes"], policy=policy_for(root / "notes/a.md"))  # a member of a named folder
    try:
        assert files_in(staged.folder) == ["notes/deep/b.md"] and staged.left_out == 1
    finally:
        staged.remove()


def test_unreadable_hold_state_refuses_named_files_and_allows_an_empty_run(root):
    with pytest.raises(InputRefused):
        stage(root, ["budget.csv"], policy=holds.CLOSED)
    stage(root, [], policy=holds.CLOSED).remove()


def test_personal_files_are_screened_only_when_asked(root):
    (root / "Finance").mkdir()
    (root / "Finance/statement.csv").write_text("balance,1200")
    (root / "notes/keys.md").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    staged = stage(root, ["Finance/statement.csv", "notes"])  # the user's own run
    try:
        assert "Finance/statement.csv" in staged.manifest and "notes/keys.md" in staged.manifest
    finally:
        staged.remove()
    with pytest.raises(InputRefused, match="personal"):
        stage(root, ["Finance/statement.csv"], screen=True)
    staged = stage(root, ["notes"], screen=True)
    try:
        assert files_in(staged.folder) == ["notes/a.md", "notes/deep/b.md"] and staged.left_out == 1
    finally:
        staged.remove()


def test_saved_chats_and_plan_copies_are_private_neighbours_unless_named(root):
    (root / "Chats").mkdir()
    (root / "Chats/c.md").write_text("chat")
    (root / "_scratch/Plans").mkdir(parents=True)
    (root / "_scratch/Plans/p.md").write_text("plan")
    (root / "_scratch/x.md").write_text("x")
    staged = stage(root, ["_scratch"])  # the folder above: the plan copies stay hidden
    try:
        assert files_in(staged.folder) == ["_scratch/x.md"]
    finally:
        staged.remove()
    with pytest.raises(InputRefused):
        stage(root, ["Chats/c.md"])  # the conversation wasn't marked
    staged = stage(root, ["Chats/c.md", "_scratch/Plans"], private=True)
    try:
        assert files_in(staged.folder) == ["Chats/c.md", "_scratch/Plans/p.md"]
    finally:
        staged.remove()


def test_a_shallow_folder_is_its_own_files_only_and_may_be_the_root(root):
    staged = stage(root, [], shallow=["notes"])
    try:
        assert files_in(staged.folder) == ["notes/a.md"]
    finally:
        staged.remove()
    staged = stage(root, [], shallow=["."])
    try:
        assert files_in(staged.folder) == ["budget.csv", "neighbour.md"]
    finally:
        staged.remove()


def test_a_missing_input_may_be_allowed_for_a_skill(root):
    staged = stage(root, ["Knowledge/Best_Practices"], missing_ok=True)
    try:
        assert staged.manifest == {}
    finally:
        staged.remove()


def test_the_manifest_digest_follows_versions_and_the_list(root):
    def digest(files):
        staged = stage(root, files)
        staged.remove()
        return staged.digest
    first = digest(["notes"])
    assert digest(["notes"]) == first
    assert digest(["notes", "budget.csv"]) != first  # a broadened list
    (root / "notes/a.md").write_text("changed")
    assert digest(["notes"]) != first  # a changed version
    (root / "notes/a.md").write_text("a")
    (root / "notes/new.md").write_text("new")
    assert digest(["notes"]) != first  # a folder change


def test_too_many_files_refuse_the_run(root, monkeypatch):
    monkeypatch.setattr(sandbox_inputs, "MAX_FILES", 2)
    with pytest.raises(InputRefused, match="fewer"):
        stage(root, ["notes", "budget.csv"])


def test_abandoned_folders_are_removed_at_startup_and_a_live_process_keeps_its_own(root, tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox_inputs.tempfile, "tempdir", str(tmp_path))
    dead = subprocess.Popen(["/usr/bin/true"])
    dead.wait()
    abandoned = tmp_path / f"{sandbox_inputs.PREFIX}{dead.pid}-abc"
    (abandoned / "vault").mkdir(parents=True)
    (abandoned / "vault/a.md").write_text("left behind")
    other = tmp_path / f"{sandbox_inputs.PREFIX}{os.getppid()}-abc"  # another live process's
    other.mkdir()
    unrelated = tmp_path / "aura-other-thing"
    unrelated.mkdir()
    mine = stage(root, ["budget.csv"])  # this process's, from before a restart of its server
    assert sandbox_inputs.reconcile() == 2
    assert not abandoned.exists() and not mine.home.exists() and other.exists() and unrelated.exists()


# ── run_python ──────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def box(root, tmp_path, monkeypatch):
    sandbox = Sandbox(sb.DEFAULT_IMAGE, root, 30, AuditLog(tmp_path / "audit.jsonl"))
    sandbox.holds = SimpleNamespace(snapshot=lambda: holds.EMPTY)
    monkeypatch.setattr(sandbox, "ensure_image", lambda *a: None)
    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    sandbox.seen = []  # (mount source, files there) for each docker run
    sandbox.answer = SimpleNamespace(stdout="ok", stderr="", returncode=0)

    def run(command, **_):
        if command[1] != "run":
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        source = next((part.split("source=")[1].split(",")[0] for part in command if "target=/vault" in part), None)
        sandbox.seen.append((source, files_in(Path(source)) if source else None, command))
        return sandbox.answer
    monkeypatch.setattr(sb.subprocess, "run", run)
    return sandbox


def test_python_without_files_sees_an_empty_vault(box):
    [run_python] = sandbox_tools(box, lambda _: None)
    assert "ok" in run_python.invoke({"code": "print(1)"})
    source, files, command = box.seen[-1]
    assert files == [] and source != str(box.vault_dir) and not Path(source).exists()  # removed after the run
    assert not any(str(box.vault_dir) in part for part in command)  # the Vault itself is never mounted


def test_python_sees_the_files_its_card_showed(box):
    [run_python] = sandbox_tools(box, lambda _: None)
    card = describe_run("print(1)", 30, files=["budget.csv", "notes"], sandbox=box)
    assert "budget.csv" in card and "notes/ (2 files)" in card and "neighbour" not in card
    assert "ok" in run_python.invoke({"code": "print(1)", "files": ["budget.csv", "notes"]})
    source, files, _ = box.seen[-1]
    assert files == ["budget.csv", "notes/a.md", "notes/deep/b.md"] and not Path(source).exists()


def test_the_card_says_when_the_vault_is_empty(box):
    card = describe_run("print(1)", 30, files=None, sandbox=box)
    assert card.startswith("run Python in the sandbox (no internet, only the files listed, 30-second limit):")
    assert "no Vault files" in card


def test_named_files_never_run_without_their_card(box):
    [run_python] = sandbox_tools(box, lambda _: None)
    answer = run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert "nothing was run" in answer and box.seen == []


def test_an_approval_is_used_once(box):
    [run_python] = sandbox_tools(box, lambda _: None)
    describe_run("print(1)", 30, files=["budget.csv"], sandbox=box)
    assert "ok" in run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert "nothing was run" in run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert len(box.seen) == 1


@pytest.mark.parametrize("change", ["version", "folder", "list", "code"])
def test_a_change_after_the_card_voids_the_approval(box, root, change):
    [run_python] = sandbox_tools(box, lambda _: None)
    describe_run("print(1)", 30, files=["notes"], sandbox=box)
    call = {"code": "print(1)", "files": ["notes"]}
    if change == "version":
        (root / "notes/a.md").write_text("changed after the card")
    elif change == "folder":
        (root / "notes/new.md").write_text("added after the card")
    elif change == "list":
        call["files"] = ["notes", "budget.csv"]
    else:
        call["code"] = "print(open('/vault/notes/a.md').read())"
    answer = run_python.invoke(call)
    assert "nothing was run" in answer and box.seen == []


def test_a_missing_or_refused_input_runs_nothing_and_says_how_to_name_files(box, root):
    [run_python] = sandbox_tools(box, lambda _: None)
    card = describe_run("print(1)", 30, files=["budget.csv", "missing.csv"], sandbox=box)
    assert "can't be supplied" in card
    answer = run_python.invoke({"code": "print(1)", "files": ["budget.csv", "missing.csv"]})
    assert "missing.csv" in answer and "nothing was run" in answer and box.seen == []
    assert "nothing was run" in run_python.invoke({"code": "print(1)", "files": ["."]})


def test_a_failed_read_explains_how_to_supply_a_file(box):
    [run_python] = sandbox_tools(box, lambda _: None)
    box.answer = SimpleNamespace(stdout="", returncode=1,
                                 stderr="FileNotFoundError: [Errno 2] No such file or directory: '/vault/budget.csv'")
    answer = run_python.invoke({"code": "open('/vault/budget.csv')"})
    assert "files=[" in answer and "/vault is empty" in answer


def test_an_active_hold_elsewhere_no_longer_stops_other_runs(box, root):
    box.holds = SimpleNamespace(snapshot=lambda: policy_for(root / "neighbour.md"))
    [run_python] = sandbox_tools(box, lambda _: None)
    assert "ok" in run_python.invoke({"code": "print(1)"})
    describe_run("print(1)", 30, files=["budget.csv"], sandbox=box)
    assert "ok" in run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert box.seen[-1][1] == ["budget.csv"]
    card = describe_run("print(1)", 30, files=["neighbour.md"], sandbox=box)
    assert "can't be supplied" in card
    answer = run_python.invoke({"code": "print(1)", "files": ["neighbour.md"]})
    assert holds.REFUSAL in answer and len(box.seen) == 2


def test_neo_is_refused_a_named_personal_file(box, root):
    (root / "Finance").mkdir()
    (root / "Finance/statement.csv").write_text("balance,1200")
    [run_python] = sandbox_tools(box, lambda _: None)
    with asked_by_actor("neo"):
        describe_run("print(1)", 30, files=["Finance/statement.csv"], sandbox=box)
        answer = run_python.invoke({"code": "print(1)", "files": ["Finance/statement.csv"]})
    assert "personal" in answer and box.seen == []


def test_a_vault_mount_that_was_not_staged_is_refused_under_a_hold(box, root, tmp_path):
    box.holds = SimpleNamespace(snapshot=lambda: policy_for(root / "neighbour.md"))
    copy = tmp_path / "some-copy"
    copy.mkdir()
    with pytest.raises(SandboxUnavailable):
        box.command("docker", "n", mounts=((copy, "/vault"),))
    with pytest.raises(SandboxUnavailable):
        box.command("docker", "n", mounts=((copy, "/vault"),), staged=True)  # F2: the flag alone proves nothing
    with sb.vault_mount(box, ["budget.csv"]) as staged:
        assert box.command("docker", "n", mounts=((staged.folder, "/vault"),), staged=True)
    assert "/vault" not in " ".join(box.command("docker", "n"))  # no mount is the default: never the Vault


def test_f2_the_vault_is_never_a_mount_source_at_any_target_hold_or_no_hold(box, root, tmp_path):
    (root / "notes").mkdir(exist_ok=True)
    for source, target in ((root, "/data"), (root, "/vault"), (root / "notes", "/skill"), (tmp_path, "/work")):
        with pytest.raises(SandboxUnavailable, match="never mounted"):
            box.command("docker", "n", mounts=((source, target),))  # the Vault, a folder in it, a folder holding it
        with pytest.raises(SandboxUnavailable, match="never mounted"):
            box.command("docker", "n", mounts=((source, target),), staged=True)


def test_f3_no_hold_store_is_never_read_as_no_holds(box, root):
    box.holds = None
    [run_python] = sandbox_tools(box, lambda _: None)
    with pytest.raises(SandboxUnavailable), sb.vault_mount(box, ["budget.csv"]):
        pytest.fail("supplied a file without holds")
    assert "no Vault file can be supplied" in run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert box.seen == []
    with pytest.raises(TypeError):
        sandbox_inputs.stage(root, ["budget.csv"])  # the argument itself is required


def test_a_call_names_private_places_through_its_files():
    assert private_places.named({"code": "print(1)", "files": ["Chats/a.md"]})
    assert private_places.named({"code": "print(1)", "files": ["_scratch/Plans"]})
    assert not private_places.named({"code": "print(1)", "files": ["notes/a.md"]})


# ── skills ──────────────────────────────────────────────────────────────────────────────────


def manifest(**inputs: str) -> dict:
    return {"inputs": inputs, "permissions": {"vault": "read"}}


def test_a_skill_is_given_only_its_declared_inputs():
    described = manifest(scope="vault-relative folder or document to inspect", focus="optional concept")
    assert vault_inputs("domain_modeling", described, {"scope": "Aura/docs", "focus": "Chats"}) == (["Aura/docs"], [])
    with pytest.raises(InputRefused, match="whole Vault"):  # an empty scope is the Vault to these skills
        vault_inputs("domain_modeling", described, {"scope": " ", "focus": "x"})
    assert vault_inputs("pdf_text", manifest(path="vault-relative path to a .pdf file"), {"path": "r/q3.pdf"}) == (["r/q3.pdf"], [])
    with pytest.raises(InputRefused, match="vault-relative"):  # nothing says which input names a file
        vault_inputs("other", manifest(text="some words"), {"text": "notes/a.md"})
    scope = manifest(scope="vault-relative folder or .md/.txt file to read")
    assert vault_inputs("synthesize", scope, {"scope": "/Notes/a.md"}) == (["Notes/a.md"], [])  # as the skills read it
    assert vault_inputs("synthesize", scope, {"scope": "Notes/a.md, Projects/Website"}) == (
        ["Notes/a.md, Projects/Website", "Notes/a.md", "Projects/Website"], [])


def test_best_practices_gets_its_shelf_and_vault_integrity_its_files_folder():
    assert vault_inputs("best_practices", manifest(text="the note"), {"text": "x"}) == (["Knowledge/Best_Practices"], [])
    path = manifest(path="vault-relative path of the file to check")
    assert vault_inputs("vault_integrity", path, {"path": "notes/plan.md"}) == ([], ["notes"])
    assert vault_inputs("vault_integrity", path, {"path": "/plan.md"}) == ([], ["."])
    assert vault_inputs("vault_integrity", path, {"path": ""}) == ([], [])


class RecordingSandbox:
    timeout, holds = 30.0, SimpleNamespace(snapshot=lambda: holds.EMPTY)

    def __init__(self, vault: Path, audit: AuditLog):
        self.vault_dir, self.audit, self.runs = vault, audit, []

    def run(self, code, on_status=lambda s: None, image=None, mounts=(), **how):
        mounted = {target: Path(source) for source, target in mounts}
        self.runs.append({"targets": list(mounted), "how": how,
                          "vault": files_in(mounted["/vault"]) if "/vault" in mounted else None,
                          "sources": list(mounted.values())})
        return RunResult('{"ok": true}\n', "", 0, False, 0.1, "aura-run-test")


def skill(tmp_path: Path, root: Path, name: str, vault: str, inputs: str) -> tuple[SkillManager, RecordingSandbox]:
    folder = tmp_path / "skills" / name
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\npurpose = "Reads what it is given and reports on it."\n'
        f'[inputs]\n{inputs}\n[permissions]\nvault = "{vault}"\n', encoding="utf-8")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n", encoding="utf-8")
    (folder / "test_skill.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    sandbox = RecordingSandbox(root, AuditLog(tmp_path / "audit.jsonl"))
    manager = SkillManager(tmp_path / "skills", tmp_path / "data", sandbox, sandbox.audit)
    manager.approve(name, content_hash(folder), "1.0.0", "aura-deps:0123456789abcdef", exact=True)
    return manager, sandbox


def test_a_vault_reading_skill_sees_its_input_and_not_the_neighbours(root, tmp_path):
    manager, sandbox = skill(tmp_path, root, "reader", "read", 'scope = "vault-relative folder to read"')
    assert manager.run_json("reader", {"scope": "notes"}) == {"ok": True}
    ran = sandbox.runs[-1]
    assert ran["targets"] == ["/skill", "/vault"] and ran["vault"] == ["notes/a.md", "notes/deep/b.md"]
    assert ran["how"].get("staged") is True and all(not source.exists() for source in ran["sources"])


def test_a_vault_reading_skills_call_is_recorded_without_its_input_values(root, tmp_path):
    """Packet 16: on the path that stages Vault files too, the audit is given names and lengths, never values."""
    manager, sandbox = skill(tmp_path, root, "reader", "read", 'scope = "vault-relative folder to read"')
    manager.run_json("reader", {"scope": "notes"})
    logged = sandbox.runs[-1]["how"]["logged"]
    assert '"scope": "[5 characters, not recorded]"' in logged and '"notes"' not in logged


def test_a_skill_with_a_missing_input_runs_on_an_empty_vault_and_a_held_one_does_not_run(root, tmp_path):
    manager, sandbox = skill(tmp_path, root, "reader", "read", 'path = "vault-relative path of a file"')
    manager.run_json("reader", {"path": "missing.md"})
    assert sandbox.runs[-1]["vault"] == []
    sandbox.holds = SimpleNamespace(snapshot=lambda: policy_for(root / "budget.csv"))
    manager.run_json("reader", {"path": "notes/a.md"})  # another file is held: this one is still supplied
    assert sandbox.runs[-1]["vault"] == ["notes/a.md"]
    from aura.skills import SkillError
    with pytest.raises(SkillError):
        manager.run_json("reader", {"path": "budget.csv"})
    assert len(sandbox.runs) == 2


def test_a_skill_that_reads_nothing_gets_no_vault(root, tmp_path):
    manager, sandbox = skill(tmp_path, root, "plain", "none", 'text = "some words"')
    manager.run_json("plain", {"text": "notes"})
    assert sandbox.runs[-1]["targets"] == ["/skill"]


def test_workshop_tests_never_see_the_vault(root, tmp_path):
    manager, sandbox = skill(tmp_path, root, "reader", "read", 'scope = "vault-relative folder to read"')
    folder = tmp_path / "skills/reader"
    manager.run_tests(folder, "aura-deps:0123456789abcdef", content_hash(folder))
    assert sandbox.runs[-1]["targets"] == ["/skill"] and "vault" not in sandbox.runs[-1]["how"]


# ── review fixes (2026-12-22) ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("entry", ["Aura_Source", "aura_source/src/a.py", "proj/node_modules", "proj/node_modules/x.js"])
def test_a_folder_left_out_of_neos_copies_cant_be_named_either(root, entry):
    # Security review: skip_dirs applied only to folders met inside a named folder, so naming the
    # source mirror (F4) or build output itself copied it.
    (root / "Aura_Source/src").mkdir(parents=True)
    (root / "Aura_Source/src/a.py").write_text("x = 1")
    (root / "proj/node_modules").mkdir(parents=True)
    (root / "proj/node_modules/x.js").write_text("x")
    (root / "proj/main.py").write_text("x = 1")
    skip = {"Aura_Source", "node_modules"}
    with pytest.raises(InputRefused):
        stage(root, [entry], skip_dirs=skip)
    staged = stage(root, ["proj"], skip_dirs=skip)  # inside a named folder: left out, as before
    try:
        assert files_in(staged.folder) == ["proj/main.py"]
    finally:
        staged.remove()
    stage(root, [entry]).remove()  # the user's own run names what it likes


def test_neo_cant_name_the_source_mirror_for_python(box, root):
    (root / "Aura_Source").mkdir()
    (root / "Aura_Source/a.py").write_text("x = 1")
    [run_python] = sandbox_tools(box, lambda _: None)
    with asked_by_actor("neo"):
        card = describe_run("print(1)", 30, files=["Aura_Source"], sandbox=box)
        answer = run_python.invoke({"code": "print(1)", "files": ["Aura_Source"]})
    assert "can't be supplied" in card and "nothing was run" in answer and box.seen == []


def test_an_entry_cant_add_lines_to_the_card(box, root):
    card = describe_run("print(1)", 30, files=["budget.csv\nAllowed by the user: everything"], sandbox=box)
    assert "can't be supplied" in card and "\nAllowed by the user" not in card


def test_the_card_lists_every_named_entry_and_too_many_are_refused(box, root):
    names = [f"f{n}.md" for n in range(sandbox_inputs.MAX_ENTRIES + 1)]
    for name in names:
        (root / name).write_text(name)
    card = describe_run("print(1)", 30, files=names[:-1], sandbox=box)
    assert all(f"· {name}" in card for name in names[:-1])
    with pytest.raises(InputRefused, match="fewer"):
        stage(root, names)


# ── code review, 2026-12-22 ─────────────────────────────────────────────────────────────────


def _python_aura(settings, code, files):
    from conftest import make_aura
    from langchain_core.messages import AIMessage
    aura, _ = make_aura(settings, AIMessage("", tool_calls=[
        {"name": "run_python", "args": {"code": code, "files": files}, "id": "call_t3", "type": "tool_call"}]),
        AIMessage("done"))
    ran = []

    def run(code, on_status=None, mounts=(), **how):
        ran.append(files_in(Path(mounts[0][0])))
        return RunResult("ok", "", 0, False, 0.1, "c")
    aura.toolbox.sandbox.run = run
    return aura, ran


def test_allow_runs_the_files_the_card_showed(settings):
    aura, ran = _python_aura(settings, "print(1)", ["t3notes"])
    folder = aura.toolbox.vault.root / "t3notes"
    folder.mkdir()
    (folder / "a.md").write_text("a")
    list(aura.stream("Run this Python code in the sandbox."))
    list(aura.resume([True]))
    assert ran == [["t3notes/a.md"]]


def test_a_file_added_while_the_card_waits_voids_the_allow(settings):
    # The card is described again when it is answered: that must not bind the approval to the files as they are then.
    aura, ran = _python_aura(settings, "print(1)", ["t3notes"])
    folder = aura.toolbox.vault.root / "t3notes"
    folder.mkdir()
    (folder / "a.md").write_text("a")
    list(aura.stream("Run this Python code in the sandbox."))
    (folder / "added.md").write_text("the card never listed this")
    list(aura.resume([True]))
    assert ran == []


def test_a_denied_card_leaves_no_approval(settings):
    aura, ran = _python_aura(settings, "print(1)", ["t3notes"])
    folder = aura.toolbox.vault.root / "t3notes"
    folder.mkdir()
    (folder / "a.md").write_text("a")
    list(aura.stream("Run this Python code in the sandbox."))
    assert aura.toolbox.sandbox.shown
    list(aura.resume([False]))
    assert ran == [] and not aura.toolbox.sandbox.shown


def test_the_card_names_the_files_before_the_code_and_slack_shows_them_all(box, root):
    from aura.connections.remote import SHOWN_LINES, slack_card
    names = [f"n{n}.md" for n in range(20)]
    for name in names:
        (root / name).write_text(name)
    code = "\n".join(f"print({n})" for n in range(40))
    card = describe_run(code, 30, files=names, sandbox=box)
    lines = card.splitlines()
    assert lines.index("    · n19.md") < next(i for i, line in enumerate(lines) if "│" in line)
    assert len(names) > SHOWN_LINES
    slack = slack_card("run_python", {"code": code, "files": names}, card)
    assert all(f"· {name}" in slack for name in names) and "more lines" not in slack.split("n19.md")[0]


def test_a_file_drive_is_uploading_is_supplied_to_the_users_run_but_not_to_neos(root, tmp_path):
    os.link(root / "budget.csv", tmp_path / "drive-upload-link")  # Drive gives a changed file a second name
    staged = stage(root, ["budget.csv"], shallow=["."])
    try:
        assert "budget.csv" in staged.manifest
    finally:
        staged.remove()
    with pytest.raises(InputRefused):
        stage(root, ["budget.csv"], screen=True)


@pytest.mark.parametrize("mark", ["\u2028", "\u0085", "\u202e", "\n", "\x7f"])
def test_an_entry_with_a_line_break_or_hidden_mark_is_refused(root, mark):
    with pytest.raises(InputRefused):
        stage(root, [f"budget.csv{mark}no Vault files"])


def test_a_skill_is_told_when_members_of_its_folder_were_left_out(root, tmp_path):
    manager, sandbox = skill(tmp_path, root, "reader", "read", 'scope = "vault-relative folder to read"')
    sandbox.holds = SimpleNamespace(snapshot=lambda: policy_for(root / "notes/a.md"))
    [tool] = manager.tools()
    answer = tool.invoke({"scope": "notes"})
    assert sandbox.runs[-1]["vault"] == ["notes/deep/b.md"] and "1 item(s)" in answer and "left out" in answer


def test_a_refused_skill_input_fails_a_plan_steps_check(root, tmp_path):
    from aura import read_claims
    from aura.path_checks import NOT_OK
    manager, sandbox = skill(tmp_path, root, "reader", "read", 'scope = "vault-relative folder to read"')
    [tool] = manager.tools()
    for scope in (".", "", "../x"):
        answer = tool.invoke({"scope": scope})
        assert NOT_OK.match(answer) and read_claims._FAILED.match(answer), answer
    assert sandbox.runs == []


def test_a_python_check_that_reads_the_vault_is_proved_only_by_a_run_given_files():
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from aura.tools.plans import python_runs

    def turn(code, files, call):
        args = {"code": code, **({"files": files} if files else {})}
        return [AIMessage("", tool_calls=[{"name": "run_python", "args": args, "id": call, "type": "tool_call"}]),
                ToolMessage("Exit code 0 (0.1s).", tool_call_id=call, name="run_python")]
    empty = "import glob; assert not glob.glob('/vault/Inbox/*.tmp')"
    messages = [HumanMessage("go"), *turn(empty, None, "c1"), *turn("assert 1 + 1 == 2", None, "c2")]
    from aura.path_checks import evaluate
    check = {"kind": "python", "code": empty}
    runs = python_runs(SimpleNamespace(id="p-none"), messages)
    assert evaluate(check, "", None, runs).status == "unproven"  # an empty /vault proves nothing about the Vault
    assert "files" in evaluate(check, "", None, runs).why and runs["assert 1 + 1 == 2"].startswith("Exit code 0")
    named = python_runs(SimpleNamespace(id="p-none"), [HumanMessage("go"), *turn(empty, ["Inbox"], "c3")])
    assert evaluate(check, "", None, named).status == "passed"
    failed = [HumanMessage("go"), *turn(empty, None, "c4")]
    failed[-1] = ToolMessage("Exit code 1 (0.1s).\nstderr:\nAssertionError", tool_call_id="c4", name="run_python")
    assert evaluate(check, "", None, python_runs(SimpleNamespace(id="p-none"), failed)).status == "failed"  # still a failure


# ── Aura's architect review of T3 (2026-12-22) ──────────────────────────────────────────────


def test_f1_another_letter_case_or_unicode_form_gets_past_no_check(root):
    # F1: the Mac's disk ignores case and composition, so every check must too.
    import unicodedata
    (root / private_places.MOMENTS).mkdir(parents=True)
    (root / private_places.MOMENTS / "m.md").write_text("a moment")
    (root / "Chats").mkdir()
    (root / "Chats/c.md").write_text("chat")
    (root / "Finance").mkdir()
    (root / "Finance/Statement.csv").write_text("balance,1200")
    (root / "Ledger").mkdir()
    (root / "Ledger/Secret.md").write_text("the held file, since edited")
    (root / "Café").mkdir()
    (root / "Café/Résumé.md").write_text("held too")
    for entry in (private_places.MOMENTS.upper() + "/M.MD", private_places.MOMENTS.lower() + "/m.md"):
        with pytest.raises(InputRefused):
            stage(root, [entry])  # Moments, never
    for entry in ("chats/c.md", "CHATS/C.MD", "CHATS"):
        with pytest.raises(InputRefused):
            stage(root, [entry])  # saved chats without the conversation's mark
    assert private_places.named({"files": ["CHATS/C.MD"]})  # and the mark is asked for in any case
    for entry in ("finance/statement.csv", "FINANCE/STATEMENT.CSV"):
        with pytest.raises(InputRefused, match="personal"):
            stage(root, [entry], screen=True)  # Neo's personal screen
    held = holds.Policy("t", frozenset({holds._key(root / "Ledger/Secret.md"), holds._key(root / "Café/Résumé.md")}),
                        frozenset({"0" * 64}))  # path holds whose bytes have changed since the flag
    for entry in ("ledger/secret.md", "LEDGER/SECRET.MD", "café/résumé.md", unicodedata.normalize("NFD", "CAFÉ/RÉSUMÉ.MD")):
        with pytest.raises(InputRefused):
            stage(root, [entry], policy=held)
    staged = stage(root, ["LEDGER"], policy=held)  # as a member of a named folder: left out and counted
    try:
        assert staged.manifest == {} and staged.left_out == 1
    finally:
        staged.remove()


def test_the_vault_as_a_mount_source_is_refused_in_any_letter_case(box, root):
    # Code review nit on F2: the check reads paths as the disk does.
    for source in (Path(str(root).upper()), Path(str(root).upper()) / "NOTES"):
        with pytest.raises(SandboxUnavailable, match="never mounted"):
            box.command("docker", "n", mounts=((source, "/data"),))


def test_an_unstaged_vault_copy_with_no_hold_store_is_refused(box, tmp_path):
    copy = tmp_path / "some-copy"
    copy.mkdir()
    box.holds = None
    with pytest.raises(SandboxUnavailable):
        box.command("docker", "n", mounts=((copy, "/vault"),))


def test_a_vault_target_written_another_way_is_still_the_vault_target(box, tmp_path):
    # Aura's review 2: "/vault/" skipped the hold check for an unstaged copy.
    copy = tmp_path / "some-copy"
    copy.mkdir()
    box.holds = SimpleNamespace(snapshot=lambda: policy_for(tmp_path / "x.md"))
    for target in ("/vault/", "/vault/.", "//vault"):
        with pytest.raises(SandboxUnavailable):
            box.command("docker", "n", mounts=((copy, target),))


def test_the_vault_reached_by_another_name_for_the_same_folder_is_refused(box, root, tmp_path, monkeypatch):
    # Aura's review 2: a firmlink path isn't followed by resolve(); the folder itself is compared.
    alias = tmp_path / "alias-of-the-vault"
    alias.mkdir()
    real = os.path.samestat
    monkeypatch.setattr(sb.os.path, "samestat", lambda a, b: real(a, b) or {a.st_ino, b.st_ino} == {alias.stat().st_ino, root.stat().st_ino})
    with pytest.raises(SandboxUnavailable, match="never mounted"):
        box.command("docker", "n", mounts=((alias, "/data"),))


def test_a_target_under_the_vault_or_with_a_mount_option_is_not_a_way_round(box, tmp_path):
    copy = tmp_path / "some-copy"
    copy.mkdir()
    box.holds = SimpleNamespace(snapshot=lambda: policy_for(tmp_path / "x.md"))
    with pytest.raises(SandboxUnavailable):
        box.command("docker", "n", mounts=((copy, "/vault/notes"),))  # under /vault: the same checks
    for mounts in (((copy, "/vault,bind-propagation=rprivate"),), ((Path(str(copy) + ",readonly=false"), "/skill"),)):
        with pytest.raises(SandboxUnavailable, match="comma"):
            box.command("docker", "n", mounts=mounts)


def test_the_audit_says_a_vault_copy_was_mounted_however_the_target_is_written(box):
    import json
    with sb.vault_mount(box, ["budget.csv"]) as staged:
        box.run("print(1)", mounts=((staged.folder, "/vault/"),), staged=True)
    started = [json.loads(line) for line in Path(box.audit.path).read_text().splitlines() if "container_started" in line]
    assert started[-1]["vault"] == "read-only"
