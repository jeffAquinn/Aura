"""Aura_Vault/Aura's Neo Protocol git history (neo-team-v2, H4)."""

from __future__ import annotations

import shutil
import subprocess

import pytest
from test_hol import approve_builtin, hol
from test_hol_agent import DeveloperStub

from aura.audit import AuditLog
from aura.developer import vault_tasks as vt
from aura.hol_agent import HolAgent
from aura.tools.vault import Vault
from aura.vault_git import VaultRepo


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def test_the_project_copy_becomes_a_small_local_repo_once(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a = 1\n")
    (tmp_path / ".build").mkdir()
    (tmp_path / ".build" / "big.o").write_bytes(b"x" * 1000)
    repo = VaultRepo(tmp_path, AuditLog(tmp_path.parent / "audit.jsonl"))

    assert repo.ensure() and repo.ensure()
    assert git(tmp_path, "log", "--format=%s") == "Baseline: Aura_Vault/Aura before Neo Protocol history"
    assert git(tmp_path, "config", "core.compression") == "9"
    assert ".build/big.o" not in git(tmp_path, "ls-files")
    assert git(tmp_path, "remote") == ""  # nothing to push to

    (tmp_path / "src" / "a.py").write_text("a = 2\n")
    (tmp_path / "notes.md").write_text("not part of this commit")
    sha = repo.commit("neo: change a\n\nSession h-1 on Claude Code.", ["src/a.py", "src/missing.py"])
    assert sha and git(tmp_path, "log", "-1", "--format=%s") == "neo: change a"
    assert git(tmp_path, "show", "--name-only", "--format=", "HEAD") == "src/a.py"
    assert repo.commit("neo: nothing", ["src/a.py"]) is None


def test_git_history_is_never_copied_into_a_workspace(tmp_path):
    (tmp_path / "Aura" / ".git").mkdir(parents=True)
    (tmp_path / "Aura" / ".git" / "HEAD").write_text("ref: refs/heads/main")
    (tmp_path / "Aura" / "a.py").write_text("a")
    for profile in ("hol", "task"):
        files, folders = vt._walk(tmp_path, profile)
        assert not any(".git" in path.parts for path in [*files, *folders])


@pytest.mark.usefixtures("editing_turns")
def test_allowed_neo_changes_become_one_commit_and_denied_ones_dont(settings):
    project = settings.project_sandbox_dir
    project.mkdir(parents=True)
    (project / "answer.txt").write_text("original")
    (project / "other.txt").write_text("original")
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    original_run = developer.container.run

    def run(engine, workspace, *args, **kwargs):
        (workspace / "Aura" / "other.txt").write_text("changed too")
        return original_run(engine, workspace, *args, **kwargs)

    developer.container.run = run
    agent = HolAgent(developer, Vault(settings.vault_dir, audit), audit)
    agent.start("terminal", "neo_session_protocol", "Work.", "codex", project)
    assert (project / ".git").is_dir()  # set up at launch
    assert not any(path.startswith("Aura/.git/") for path in agent.sessions["terminal"].copy.files)

    result = agent.send("terminal", "Change answer.txt and other.txt.")
    order = [change["path"] for change in result["changes"]]
    agent.decide("terminal", [path == "Aura/answer.txt" for path in order], override="test: allowed before Review")

    subject, *_ = git(project, "log", "-1", "--format=%B").splitlines()
    assert subject == "neo: 1 change allowed"
    assert "on Codex" in git(project, "log", "-1", "--format=%B")
    assert git(project, "show", "--name-only", "--format=", "HEAD") == "answer.txt"
    assert git(project, "status", "--porcelain") == ""  # the denied edit never reached the Vault
    agent.stop("terminal")


def test_savepoints_leave_history_out_and_restores_keep_it(settings):
    manager, skills = hol(settings)
    approve_builtin(manager, skills, settings)
    project = settings.project_sandbox_dir
    VaultRepo(project, AuditLog(settings.audit_log)).ensure()
    point = manager.create_savepoint("Before")
    assert not (settings.vault_dir / ".aura-hol" / "savepoints" / point["id"] / ".git").exists()

    (project / "keep.txt").write_text("changed after the savepoint")
    VaultRepo(project, AuditLog(settings.audit_log)).commit("neo: change keep.txt", ["keep.txt"])
    manager.restore_savepoint(point["id"])

    assert (project / "keep.txt").read_text() == "original"
    log = git(project, "log", "--format=%s").splitlines()
    assert log[:2] == ["Restore savepoint: Before", "neo: change keep.txt"]
    shutil.rmtree(project / ".git")


def test_server_never_connects_vault_history(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "x" * 40
    auth = {"Authorization": f"Bearer {token}"}
    settings.project_sandbox_dir.mkdir(parents=True)
    (settings.project_sandbox_dir / "a.txt").write_text("a")
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    assert client.get("/v1/hol/history", headers=auth).json()["initialized"] is False

    for url in ("https://github.com/jeffAquinn/aura-synthesis", "https://github.com/someone/aura-vault"):
        refused = client.post("/v1/hol/history/remote", json={"url": url}, headers=auth)
        assert refused.status_code == 409 and "stays on this Mac" in refused.json()["error"]
    assert not (settings.project_sandbox_dir / ".git").exists()


def test_history_never_initializes_or_adopts_the_vault_root(tmp_path):
    vault = tmp_path / "Aura_Vault"
    vault.mkdir()
    repo = VaultRepo(vault, AuditLog(tmp_path / "audit.jsonl"))
    assert not repo.ensure()
    assert not (vault / ".git").exists()
    git(vault, "init", "-q", "-b", "main")
    assert not repo.ensure()
    assert not repo.status()["initialized"]


def test_history_ignores_inherited_vault_git_environment(tmp_path, monkeypatch):
    vault = tmp_path / "Aura_Vault"
    project = vault / "Aura"
    project.mkdir(parents=True)
    audit = AuditLog(tmp_path / "audit.jsonl")
    (vault / "private.md").write_text("private")
    git(vault, "init", "-q", "-b", "main")
    git(vault, "add", "private.md")
    git(vault, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "private")
    repo = VaultRepo(project, audit)
    assert repo.ensure()
    with monkeypatch.context() as env:
        env.setenv("GIT_DIR", str(vault / ".git"))
        env.setenv("GIT_WORK_TREE", str(vault))
        assert repo.status()["commits"][0]["subject"] != "private"
        assert repo.commit("local") is None
    assert "private.md" not in git(project, "rev-list", "--objects", "--all")


def test_history_refuses_redirected_worktree_and_shared_metadata(tmp_path):
    vault = tmp_path / "Aura_Vault"
    project = vault / "Aura"
    project.mkdir(parents=True)
    repo = VaultRepo(project, AuditLog(tmp_path / "audit.jsonl"))
    assert repo.ensure()
    git(project, "config", "core.worktree", str(vault))
    assert not repo.ensure()
    assert not repo.status()["initialized"]
    git(project, "config", "--unset", "core.worktree")
    git(vault, "init", "-q", "-b", "main")
    (project / ".git").rename(project / "original")
    (project / ".git").symlink_to(vault / ".git")
    assert not repo.ensure()
    assert not repo.status()["initialized"]
