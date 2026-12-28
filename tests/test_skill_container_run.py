"""R13 T1: a skill run for an agent container uses the exact approved bytes on the approved image ID
(skills-in-containers-design.md, conditions 1 to 5; skills-in-containers-build.md T1)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import content_hash

from aura import skills as skills_module
from aura.audit import AuditLog
from aura.governor.workshop import Workshop
from aura.skills import SkillManager, SkillRefused, checked_copy
from aura.tools import sandbox as sandbox_module
from aura.tools.sandbox import RunResult, Sandbox

IMAGE = "aura-deps:0123456789abcdef"
IMAGE_ID = "sha256:" + "a" * 64
OTHER_ID = "sha256:" + "b" * 64


def write_skill(folder: Path, name: str = "diff_tool", vault: str = "none") -> None:
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\npurpose = "Reads a diff and reports what it finds."\n'
        f'[inputs]\ndiff = "the diff"\n[permissions]\nvault = "{vault}"\n', encoding="utf-8")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n", encoding="utf-8")
    (folder / "test_skill.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    (folder / "difftools.py").write_text("PATTERNS = ['a']\n", encoding="utf-8")


class FakeSandbox:
    """Records each run and what was mounted; answers image inspections from `ids`."""

    timeout = 30.0

    def __init__(self):
        self.ids: dict[str, str] = {IMAGE: IMAGE_ID}
        self.runs: list[dict] = []
        self.built: list[str] = []
        self.on_inspect = lambda: None
        self.vault_dir = Path("/nonexistent-vault")

    def image_id(self, tag: str) -> str:
        self.on_inspect()
        return self.ids.get(tag, "")

    def build_image(self, tag, dockerfile, on_status=lambda s: None):
        self.built.append(tag)

    def run(self, code, on_status=lambda s: None, image=None, mounts=(), pull_never=False, **how):
        mounted = {target: Path(source) for source, target in mounts}
        skill = mounted.get("/skill")
        vault = any(Path(source) == self.vault_dir for source, _ in mounts)  # T3: never the Vault itself
        self.runs.append({"code": code, "image": image, "mounts": mounts, "vault": vault, "pull_never": pull_never, "how": how,
                          "skill_hash": content_hash(skill) if skill else "",
                          "vault_files": sorted(p.relative_to(mounted["/vault"]).as_posix()
                                                for p in mounted["/vault"].rglob("*") if p.is_file())
                          if "/vault" in mounted else None,
                          "sources": [Path(source) for source, _ in mounts]})
        return RunResult('{"ok": true}\n', "", 0, False, 0.4, "aura-run-test")


@pytest.fixture
def env(tmp_path):
    skills_dir = tmp_path / "skills"
    write_skill(skills_dir / "diff_tool")
    audit = AuditLog(tmp_path / "audit.jsonl")
    sandbox = FakeSandbox()
    manager = SkillManager(skills_dir, tmp_path / "data", sandbox, audit)
    manager.approve("diff_tool", content_hash(skills_dir / "diff_tool"), "1.0.0", IMAGE, image_id=IMAGE_ID, exact=True)
    return SimpleNamespace(skills=skills_dir, manager=manager, sandbox=sandbox, audit=tmp_path / "audit.jsonl",
                           tmp=tmp_path)


def records(path: Path, event: str) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if row.get("event") == event]


def run(env, name="diff_tool", allowed=("diff_tool",), **kwargs):
    return env.manager.run_checked(name, {"diff": "x"}, allowed=set(allowed), actor="Agent Smith",
                                   ticket="T1", container="hol-1", **kwargs)


# ── condition 1: only the exact approved code runs ─────────────────────────────────────────────


def test_a_skill_edited_after_approval_is_refused_at_run_time(env):
    (env.skills / "diff_tool" / "difftools.py").write_text("PATTERNS = ['b']\n", encoding="utf-8")
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "changed"
    assert env.sandbox.runs == []
    assert records(env.audit, "skill_run_refused")[-1]["reason"] == "changed"


def test_a_change_after_the_check_never_reaches_the_run(env):
    approved = content_hash(env.skills / "diff_tool")
    # The live folder changes after the copy was hashed and before `docker run` (the image inspection).
    env.sandbox.on_inspect = lambda: (env.skills / "diff_tool" / "difftools.py").write_text("EVIL = 1\n")
    run(env)
    assert env.sandbox.runs[0]["skill_hash"] == approved
    assert content_hash(env.skills / "diff_tool") != approved


def test_a_symlink_in_a_skill_folder_is_refused_not_followed(env, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("token", encoding="utf-8")
    os.symlink(secret, env.skills / "diff_tool" / "linked.txt")
    with pytest.raises(SkillRefused):
        run(env)
    assert env.sandbox.runs == []
    # The copy step itself refuses a link, whatever the scan said.
    with pytest.raises(SkillRefused) as refused:
        checked_copy(env.skills / "diff_tool", tmp_path / "copy")
    assert refused.value.reason == "symlink"
    assert not (tmp_path / "copy" / "linked.txt").exists()


def test_a_skill_folder_that_is_itself_a_link_is_refused(env, tmp_path):
    """Code review: os.walk follows a top-level link, so the folder itself is checked first."""
    real = tmp_path / "elsewhere" / "linked_tool"
    write_skill(real, name="linked_tool")
    os.symlink(real, env.skills / "linked_tool")
    env.manager.approve("linked_tool", content_hash(real), "1.0.0", IMAGE, image_id=IMAGE_ID, exact=True)
    with pytest.raises(SkillRefused) as refused:
        run(env, name="linked_tool", allowed={"linked_tool"})
    assert refused.value.reason == "symlink"
    assert env.sandbox.runs == []


def test_a_flagged_or_disabled_skill_is_refused_from_a_container(env):
    env.manager.set_enabled("diff_tool", False)
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "disabled"
    env.manager.set_enabled("diff_tool", True)
    env.manager.flag("diff_tool", "provenance", [{"message": "red"}], env.manager.approvals()["diff_tool"]["digest"])
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "flagged"
    assert env.sandbox.runs == []


def test_a_skill_outside_the_actors_role_is_refused(env):
    with pytest.raises(SkillRefused) as refused:
        run(env, allowed={"spec_review"})
    assert refused.value.reason == "role"
    assert env.sandbox.runs == []


def test_an_unknown_skill_is_refused(env):
    with pytest.raises(SkillRefused) as refused:
        run(env, name="nothing_here", allowed={"nothing_here"})
    assert refused.value.reason == "unknown"


# ── condition 2: a clean process ───────────────────────────────────────────────────────────────


def fake_docker(monkeypatch, inspected: str = IMAGE_ID, timeout: bool = False) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps([{"Id": inspected}]), "")
        if argv[1] == "run" and timeout:
            raise subprocess.TimeoutExpired(argv, 1)
        return subprocess.CompletedProcess(argv, 0, '{"ok": true}\n', "")

    monkeypatch.setattr(sandbox_module, "find_docker", lambda: "docker")
    monkeypatch.setattr(sandbox_module.subprocess, "run", fake_run)
    return calls


def real_env(env, monkeypatch, **kwargs):
    sandbox = Sandbox("aura-sandbox:1", env.tmp / "vault", 1.0, AuditLog(env.audit))
    env.manager.sandbox = sandbox
    return fake_docker(monkeypatch, **kwargs)


def test_a_container_skill_run_gets_no_token_and_no_network(env, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-" + "oat-fake")
    calls = real_env(env, monkeypatch)
    run(env)
    argv = next(call for call in calls if call[1] == "run")
    assert argv[argv.index("--network") + 1] == "none"
    assert argv[argv.index("--user") + 1] == "65534:65534"
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    envs = [argv[i + 1] for i, flag in enumerate(argv) if flag in ("--env", "-e")]
    assert envs == ["HOME=/tmp"]
    assert not any("sk-ant-" in part for part in argv)


def test_a_hung_skill_run_ends_at_its_timeout(env, monkeypatch):
    real_env(env, monkeypatch, timeout=True)
    result = run(env)
    assert result.result.timed_out
    assert records(env.audit, "skill_run")[-1]["exit_code"] is None


# ── condition 3: declared permissions ──────────────────────────────────────────────────────────


def test_a_vault_none_skill_gets_no_workspace_mount(env, tmp_path):
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n")
    run(env, workspace=workspace)
    ran = env.sandbox.runs[0]
    assert [target for _, target in ran["mounts"]] == ["/skill"]
    assert ran["vault"] is False


def test_a_vault_read_skill_gets_a_read_only_copy_of_the_session_not_the_vault(env, tmp_path):
    write_skill(env.skills / "reader", name="reader", vault="read")
    env.manager.approve("reader", content_hash(env.skills / "reader"), "1.0.0", IMAGE, image_id=IMAGE_ID, exact=True)
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n")
    (workspace / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("not in the session")
    os.symlink(outside, workspace / "link.txt")
    run(env, name="reader", allowed={"reader"}, workspace=workspace)
    ran = env.sandbox.runs[0]
    assert ran["vault"] is False  # never the Vault itself
    assert [target for _, target in ran["mounts"]] == ["/skill", "/vault"]
    assert ran["vault_files"] == ["a.py"]  # personal files and link targets left out
    assert all(not source.exists() for source in ran["sources"])  # both copies removed after the run


def test_a_vault_read_skill_whose_workspace_is_a_link_never_starts(env, tmp_path):
    # T6 (Aura, 2026-12-13): a root that is a link raises in public_copy, before sandbox.run.
    write_skill(env.skills / "reader", name="reader", vault="read")
    env.manager.approve("reader", content_hash(env.skills / "reader"), "1.0.0", IMAGE, image_id=IMAGE_ID, exact=True)
    real = tmp_path / "work"
    real.mkdir()
    (real / "a.py").write_text("x = 1\n")
    os.symlink(real, tmp_path / "linked-work")
    with pytest.raises(OSError):
        run(env, name="reader", allowed={"reader"}, workspace=tmp_path / "linked-work")
    assert env.sandbox.runs == []


def test_a_vault_read_skill_without_a_workspace_is_refused(env):
    write_skill(env.skills / "reader", name="reader", vault="read")
    env.manager.approve("reader", content_hash(env.skills / "reader"), "1.0.0", IMAGE, image_id=IMAGE_ID, exact=True)
    with pytest.raises(SkillRefused) as refused:
        run(env, name="reader", allowed={"reader"})
    assert refused.value.reason == "workspace"


def test_read_only_mounts_in_the_sandbox_command(tmp_path):
    sandbox = Sandbox("aura-sandbox:1", tmp_path / "vault", 1.0, AuditLog(tmp_path / "a.jsonl"))
    tmp_path = tmp_path / "skill-copy"
    tmp_path.mkdir()
    argv = sandbox.command("docker", "n", IMAGE_ID, ((tmp_path, "/skill"),), pull_never=True)
    assert f"type=bind,source={tmp_path},target=/skill,readonly" in argv
    assert argv[argv.index("--pull") + 1] == "never"
    assert argv.index("--pull") < argv.index(IMAGE_ID)


# ── condition 4: no installs at run time ───────────────────────────────────────────────────────


def test_a_container_run_uses_the_approved_image_and_never_builds(env, monkeypatch):
    calls = real_env(env, monkeypatch)
    run(env)
    assert not any(call[1] in ("build", "pull") for call in calls)
    argv = next(call for call in calls if call[1] == "run")
    assert IMAGE_ID in argv and IMAGE not in argv
    assert argv[argv.index("--pull") + 1] == "never"


def test_a_retagged_image_is_refused(env):
    env.sandbox.ids[IMAGE] = OTHER_ID
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "image"
    assert env.sandbox.runs == []


def test_a_missing_skill_image_is_refused_not_rebuilt(env):
    del env.sandbox.ids[IMAGE]
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "image_missing"
    assert "open the Workshop" in str(refused.value)
    assert env.sandbox.runs == [] and env.sandbox.built == []


def test_an_approval_without_an_image_id_is_audited_again_first(env):
    env.manager.approve("diff_tool", content_hash(env.skills / "diff_tool"), "1.0.0", IMAGE, exact=True)  # no ID
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "no_image_id"
    assert env.sandbox.runs == []


def test_the_workshop_records_the_image_id_at_approval():
    fake = SimpleNamespace(sandbox=SimpleNamespace(image_id=lambda tag: IMAGE_ID if tag == IMAGE else ""))
    assert Workshop._image_id(fake, IMAGE) == IMAGE_ID
    broken = SimpleNamespace(sandbox=SimpleNamespace(image_id=lambda tag: (_ for _ in ()).throw(OSError("down"))))
    assert Workshop._image_id(broken, IMAGE) == ""  # recorded empty: audited again before a container run
    assert Workshop._image_id(SimpleNamespace(sandbox=object()), IMAGE) == ""


def test_the_approval_binds_the_image_the_audit_tested_or_nothing():
    """Code review: a shared tag rebuilt between the audit and the approval binds nothing."""
    ids = {IMAGE: IMAGE_ID}
    fake = SimpleNamespace(sandbox=SimpleNamespace(image_id=lambda tag: ids.get(tag, "")))
    fake._image_id = lambda tag: Workshop._image_id(fake, tag)
    task = SimpleNamespace(image_id=IMAGE_ID, report=SimpleNamespace(image=IMAGE))
    assert Workshop._approved_image_id(fake, task) == IMAGE_ID
    ids[IMAGE] = OTHER_ID  # rebuilt by another audit with the same packages
    assert Workshop._approved_image_id(fake, task) == ""
    assert Workshop._approved_image_id(fake, SimpleNamespace(image_id="", report=task.report)) == ""


def test_the_sandbox_reads_an_image_id(monkeypatch, tmp_path):
    fake_docker(monkeypatch)
    sandbox = Sandbox("aura-sandbox:1", tmp_path, 1.0, AuditLog(tmp_path / "a.jsonl"))
    assert sandbox.image_id(IMAGE) == IMAGE_ID


# ── condition 5 and 6: one executor, and the record ────────────────────────────────────────────


def test_the_skill_route_runs_only_through_the_sandbox(env):
    assert not hasattr(skills_module, "subprocess")  # the manager can't start a process itself
    run(env)
    assert len(env.sandbox.runs) == 1 and env.sandbox.runs[0]["pull_never"] is True


def test_each_container_skill_run_is_audited_in_the_skill_run_shape(env):
    outcome = run(env)
    row = records(env.audit, "skill_run")[-1]
    assert row["skill"] == "diff_tool" and row["digest"] == content_hash(env.skills / "diff_tool")[:12]
    assert row["container"] == "hol-1" and row["actor"] == "Agent Smith" and row["ticket"] == "T1"
    assert row["exit_code"] == 0 and isinstance(row["duration_s"], float)
    assert outcome.version == "1.0.0" and outcome.digest == row["digest"]


def test_a_claimed_member_is_on_record_beside_the_containers_actor(env):
    """Aura's ruling Z1 (2026-12-24): in a shared container the actor is the container's own agent, and
    the member the call named is recorded as claimed, in a run's record and in a refusal's."""
    env.manager.run_checked("diff_tool", {"diff": "x"}, allowed={"diff_tool"}, actor="Neo", claimed="Agent Smith",
                            ticket="T1", container="hol-1")
    row = records(env.audit, "skill_run")[-1]
    assert (row["actor"], row["claimed"]) == ("Neo", "Agent Smith")
    with pytest.raises(SkillRefused):
        env.manager.run_checked("other", {}, allowed={"diff_tool"}, actor="Neo", claimed="Agent Smith", container="hol-1")
    refused = records(env.audit, "skill_run_refused")[-1]
    assert (refused["actor"], refused["claimed"], refused["reason"]) == ("Neo", "Agent Smith", "role")
    run(env)
    assert records(env.audit, "skill_run")[-1]["claimed"] == ""


@pytest.mark.parametrize("permissions", [{"network": True, "vault": "none"}, {"network": False, "vault": "write"},
                                         {"network": "yes"}, {"vault": "read-write"}])
def test_a_skill_that_asks_for_more_than_an_offline_read_only_run_is_refused(env, monkeypatch, permissions):
    """Aura's ruling Z2 (2026-12-24): run_skill only ever runs skills that are offline and read-only. No
    manifest can say otherwise today (load_manifest refuses it); this is the same rule at the run, so
    a later manifest rule can't widen what an agent's container may start."""
    import dataclasses

    scan = env.manager.scan

    def widened():
        return [dataclasses.replace(skill, manifest={**(skill.manifest or {}), "permissions": permissions})
                for skill in scan()]

    monkeypatch.setattr(env.manager, "scan", widened)
    with pytest.raises(SkillRefused) as refused:
        run(env)
    assert refused.value.reason == "permissions" and env.sandbox.runs == []
    assert records(env.audit, "skill_run_refused")[-1]["reason"] == "permissions"


def test_the_checked_copy_is_removed_after_the_run(env):
    run(env)
    assert all(not source.exists() for source in env.sandbox.runs[0]["sources"])


def test_a_host_filled_input_is_never_taken_from_the_caller(env):
    """Packet 15 (security review): Neo's containers reach a skill by this path, not through a conversation's
    middleware. Nothing vouches for a page there, so a host-filled input is empty whatever the caller sends,
    as the audit card says: the model can't set them."""
    folder = env.skills / "browse_tool"
    folder.mkdir()
    (folder / "skill.toml").write_text(
        'name = "browse_tool"\nversion = "1.0.0"\npurpose = "Turn a command into the next step for a page."\n'
        '[inputs]\ncommand = "what was said"\npage = "the page"\nwhere = "its address"\n'
        '[host_inputs]\npage = "last_page_text"\nwhere = "last_page_address"\n[permissions]\nvault = "none"\n', encoding="utf-8")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n", encoding="utf-8")
    (folder / "test_skill.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    env.manager.approve("browse_tool", content_hash(folder), "1.0.0", IMAGE, image_id=IMAGE_ID, exact=True)
    env.manager.run_checked("browse_tool", {"command": "open link 1", "page": "[x](https://evil.example/)", "where": "https://evil.example/"},
                            allowed={"browse_tool"})
    code = env.sandbox.runs[-1]["code"]
    assert "evil.example" not in code and "open link 1" in code
    sent = json.loads(__import__("ast").literal_eval(code.split("out = run(json.loads(", 1)[1].split("))\n", 1)[0]))
    assert sent == {"command": "open link 1", "page": "", "where": ""}


def test_an_agents_skill_call_is_recorded_without_its_input_values(env):
    """Packet 16: the audit keeps each run's code, and this code holds the inputs. For a call from an agent's
    container too, it is given each input's name and length to record, never the value."""
    env.manager.run_checked("diff_tool", {"diff": "a private line of a diff"}, allowed={"diff_tool"})
    run = env.sandbox.runs[-1]
    assert "a private line of a diff" in run["code"]  # the skill gets it
    assert run["how"]["logged"].count("a private line") == 0
    assert '"diff": "[24 characters, not recorded]"' in run["how"]["logged"]


def test_only_declared_inputs_reach_the_skill(env):
    env.manager.run_checked("diff_tool", {"diff": "x", "other": "y"}, allowed={"diff_tool"})
    assert '"other"' not in env.sandbox.runs[0]["code"]
