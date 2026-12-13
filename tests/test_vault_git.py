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


# ── J3: the user's own GitHub repository ───────────────────────────────────────────────────────

def test_only_the_users_own_github_repository_can_be_connected(tmp_path):
    from aura.vault_git import RepoError

    (tmp_path / "a.txt").write_text("a")
    repo = VaultRepo(tmp_path, AuditLog(tmp_path.parent / "audit.jsonl"))
    repo.ensure()
    forbidden = {"jeffaquinn/aura"}

    for url in ("https://gitlab.com/me/vault", "file:///tmp/x", "https://github.com/me/vault/../aura"):
        with pytest.raises(RepoError, match="GitHub repository's URL"):
            repo.set_remote(url, forbidden)
    for url in ("https://github.com/jeffAquinn/Aura.git", "git@github.com:jeffaquinn/aura"):
        with pytest.raises(RepoError, match="Aura itself is developed in"):
            repo.set_remote(url, forbidden)

    status = repo.set_remote("https://github.com/me/aura-vault.git", forbidden)
    assert status["remote"] == "https://github.com/me/aura-vault.git" and status["unpushed"] == 1


def test_synthesis_freeze_checks_effective_push_targets(tmp_path, monkeypatch):
    from aura.vault_git import RepoError

    repo = VaultRepo(tmp_path, AuditLog(tmp_path / "audit.jsonl"))
    assert repo.ensure()
    with pytest.raises(RepoError, match="frozen"):
        repo.set_remote("https://github.com/JeffAquinn/Aura-Synthesis.git", set())
    repo.set_remote("https://github.com/another/aura-synthesis.git", set())
    git(tmp_path, "remote", "set-url", "--add", "--push", "origin", "git@github.com:another/example.git")
    git(tmp_path, "remote", "set-url", "--add", "--push", "origin", "ssh://git@github.com/jeffAquinn/aura-synthesis.git")
    run = VaultRepo._run

    def local_only(self, *args, **kwargs):
        assert "push" not in args
        return run(self, *args, **kwargs)

    monkeypatch.setattr(VaultRepo, "_run", local_only)
    for head in (None, git(tmp_path, "rev-parse", "HEAD")):
        with pytest.raises(RepoError, match="frozen"):
            VaultRepo(tmp_path, repo.audit).push(head)


def test_push_sends_main_to_the_users_repository_without_force(tmp_path):
    from aura.vault_git import RepoError

    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.txt").write_text("a")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    repo = VaultRepo(tmp_path / "work", AuditLog(tmp_path / "audit.jsonl"))
    repo.ensure()
    with pytest.raises(RepoError, match="Connect your GitHub repository first"):
        repo.push()
    # A local bare repository stands in for GitHub (set directly: set_remote accepts only GitHub).
    git(tmp_path / "work", "remote", "add", "origin", str(remote))

    status = repo.push()
    assert status["unpushed"] == 0
    assert git(remote, "log", "--format=%s") == "Baseline: Aura_Vault/Aura before Neo Protocol history"

    # A diverged remote is refused, never overwritten.
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    (other / "b.txt").write_text("b")
    subprocess.run(["git", "-C", str(other), "-c", "user.name=x", "-c", "user.email=x@x", "add", "b.txt"], check=True)
    subprocess.run(["git", "-C", str(other), "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "theirs"],
                   check=True)
    subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "main"], check=True)
    (tmp_path / "work" / "a.txt").write_text("changed")
    repo.commit("neo: change a", ["a.txt"])
    with pytest.raises(RepoError, match="never force-pushes"):
        repo.push()
    assert git(remote, "log", "-1", "--format=%s") == "theirs"


def test_the_server_refuses_auras_own_repository_as_the_push_target(settings):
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

    # The checkout this test runs in is Aura's own repository: its GitHub remote is never a target.
    own = git(settings.project_dir, "remote", "get-url", "origin")
    refused = client.post("/v1/hol/history/remote", json={"url": own}, headers=auth)
    assert refused.status_code == 409 and "developed in" in refused.json()["error"]

    connected = client.post("/v1/hol/history/remote", json={"url": "https://github.com/someone/aura-vault"},
                            headers=auth)
    assert connected.status_code == 200, connected.text
    assert connected.json()["remote"] == "https://github.com/someone/aura-vault"
    shutil.rmtree(settings.project_sandbox_dir / ".git")


def test_connecting_the_same_repository_again_keeps_what_was_pushed(tmp_path):
    """W8b (code review): forgetting origin/main is for a new repository, not the same URL again,
    which would list the whole history for confirmation once more."""
    (tmp_path / "a.txt").write_text("a")
    repo = VaultRepo(tmp_path, AuditLog(tmp_path.parent / "audit.jsonl"))
    repo.ensure()
    url = "https://github.com/me/aura-vault.git"
    repo.set_remote(url, set())
    subprocess.run(["git", "-C", str(tmp_path), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)

    assert repo.set_remote(url, set())["unpushed"] == 0
    assert repo.set_remote("https://github.com/me/other.git", set())["unpushed"] == 1
