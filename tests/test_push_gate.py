"""The push gate (the user, 2026-12-15): a push to main needs a stamp that scripts/verify.sh passed on
that exact commit in a clean tree, and scripts/ship-from-clone.sh pushes only after verify passes.

Each test runs the real scripts in a throwaway repository with a local bare origin. Only verify is a
stand-in: it writes the stamp the way scripts/verify.sh does, or fails when told to."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FAKE_VERIFY = """#!/bin/zsh
set -eu
cd "${0:A:h}/.."
[[ -n "${AURA_TEST_MOVE_REPO:-}" ]] && git -C "$AURA_TEST_MOVE_REPO" commit -q --allow-empty -m "someone else"
if [[ -n "${AURA_TEST_PUSH_FROM_CLONE:-}" ]]; then
  git push -q origin HEAD:refs/heads/main 2>/dev/null && echo pushed > "$AURA_TEST_PUSH_FROM_CLONE" || echo refused > "$AURA_TEST_PUSH_FROM_CLONE"
fi
[[ -n "${AURA_TEST_VERIFY_FAILS:-}" ]] && { echo "a test failed"; exit 1 }
head="$(git rev-parse HEAD)"
scripts/verify-stamp.sh clean && scripts/verify-stamp.sh write "$head"
echo "verify: all checks passed"
"""


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=check)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (tmp_path / "t").mkdir()
    home.mkdir()
    for key, value in {
        "HOME": str(home), "TMPDIR": str(tmp_path / "t"), "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "AURA_VERIFY_STAMPS": str(tmp_path / "stamps"), "AURA_SHIP_LOGS": str(tmp_path / "logs"),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AURA_TEST_VERIFY_FAILS", raising=False)
    for key in ("AURA_TEST_MOVE_REPO", "AURA_TEST_PUSH_FROM_CLONE", "AURA_SHIP_CLONE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AURA_TEST_LEVEL", str(tmp_path / "level"))
    return tmp_path


@pytest.fixture
def repo(env):
    origin = env / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    root = env / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / "scripts").mkdir()
    for name in ("verify-stamp.sh", "pre-push.sh", "ship-from-clone.sh"):
        shutil.copy2(SCRIPTS / name, root / "scripts" / name)
    (root / "scripts" / "verify.sh").write_text(FAKE_VERIFY)
    # Records the commit the Vault was last brought level with, the way scripts/after-commit.sh writes it.
    (root / "scripts" / "after-commit.sh").write_text(
        '#!/bin/zsh\ncd "${0:A:h}/.."\n[[ -n "${AURA_TEST_LEVEL:-}" ]] && git rev-parse HEAD > "$AURA_TEST_LEVEL"\nexit 0\n')
    for script in (root / "scripts").iterdir():
        script.chmod(0o755)
    (root / "a.txt").write_text("one\n")
    (root / "other.txt").write_text("theirs\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    git(root, "remote", "add", "origin", str(origin))
    git(root, "push", "-q", "origin", "main")
    (root / ".git" / "hooks" / "pre-push").symlink_to("../../scripts/pre-push.sh")
    return root


def origin_main(env) -> str:
    return git(env / "origin.git", "rev-parse", "main").stdout.strip()


def head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").stdout.strip()


def stamp(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["scripts/verify-stamp.sh", "write", head(root)], cwd=root, capture_output=True, text=True, check=False)


def ship(root: Path, *paths: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["scripts/ship-from-clone.sh", "-m", "the change", "--", *paths],
                          cwd=root, capture_output=True, text=True, check=False)


# --- the stamp ---

def test_a_stamp_is_written_only_from_a_tree_that_holds_exactly_head(repo, env):
    (repo / "other.txt").write_text("someone's work in progress\n")
    refused = stamp(repo)
    assert refused.returncode == 1 and "differs" in refused.stderr
    assert not (env / "stamps" / head(repo)).exists()

    git(repo, "checkout", "-q", "--", "other.txt")
    (repo / "new.txt").write_text("an untracked file counts too\n")
    assert stamp(repo).returncode == 1

    (repo / "new.txt").unlink()
    assert stamp(repo).returncode == 0 and (env / "stamps" / head(repo)).is_file()


def test_a_stamp_names_a_full_commit_and_only_head(repo):
    run = subprocess.run(["scripts/verify-stamp.sh", "write", head(repo)[:7]], cwd=repo, capture_output=True, text=True, check=False)
    assert run.returncode == 2
    run = subprocess.run(["scripts/verify-stamp.sh", "write", "0" * 40], cwd=repo, capture_output=True, text=True, check=False)
    assert run.returncode == 1 and "HEAD is not" in run.stderr


# --- the pre-push hook ---

def test_a_push_to_main_without_a_stamp_is_refused(repo, env):
    before = origin_main(env)
    (repo / "a.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "unverified")

    push = git(repo, "push", "-q", "origin", "main", check=False)

    assert push.returncode != 0 and "push refused" in push.stderr
    assert origin_main(env) == before


def test_a_push_to_main_with_a_stamp_goes_through(repo, env):
    (repo / "a.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "verified")
    assert stamp(repo).returncode == 0

    assert git(repo, "push", "-q", "origin", "main", check=False).returncode == 0
    assert origin_main(env) == head(repo)


def test_other_branches_and_tags_pass_unchecked(repo, env):
    (repo / "a.txt").write_text("staging\n")
    git(repo, "commit", "-q", "-am", "a staging branch")
    git(repo, "tag", "-a", "t1", "-m", "a tag")

    assert git(repo, "push", "-q", "origin", "HEAD:refs/heads/aura/skill-x", check=False).returncode == 0
    assert git(repo, "push", "-q", "origin", "t1", check=False).returncode == 0


# --- the ship script ---

def test_ship_commits_only_the_named_paths_and_pushes_after_verify_passes(repo, env):
    (repo / "a.txt").write_text("two\n")
    (repo / "b.txt").write_text("new\n")
    (repo / "other.txt").write_text("someone's work in progress\n")

    run = ship(repo, "a.txt", "b.txt")

    assert run.returncode == 0, run.stderr
    assert origin_main(env) == head(repo)
    assert git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split() == ["a.txt", "b.txt"]
    assert (repo / "other.txt").read_text() == "someone's work in progress\n"  # left as it was, uncommitted
    assert git(repo, "status", "--porcelain").stdout.strip() == "M other.txt"
    assert (env / "logs" / f"{head(repo)}.log").is_file()
    assert not list((env / "t").iterdir())  # the clone is removed


def test_ship_pushes_nothing_when_verify_fails(repo, env, monkeypatch):
    before, start = origin_main(env), head(repo)
    (repo / "a.txt").write_text("two\n")
    monkeypatch.setenv("AURA_TEST_VERIFY_FAILS", "1")

    run = ship(repo, "a.txt")

    assert run.returncode == 1 and "verify FAILED" in run.stderr and "nothing was pushed" in run.stderr
    assert origin_main(env) == before and head(repo) == start
    assert (repo / "a.txt").read_text() == "two\n"  # the change is still here to fix
    assert not list((env / "t").iterdir())


def test_ship_pushes_nothing_when_the_branch_moved_during_verify(repo, env, monkeypatch):
    before = origin_main(env)
    (repo / "a.txt").write_text("two\n")
    monkeypatch.setenv("AURA_TEST_MOVE_REPO", str(repo))

    run = ship(repo, "a.txt")

    assert run.returncode == 1 and "moved during verify" in run.stderr
    assert origin_main(env) == before


def test_ship_takes_a_patch_for_a_file_that_also_holds_someone_elses_change(repo, env):
    start = "".join(f"line {n}\n" for n in range(20))
    (repo / "a.txt").write_text(start)
    git(repo, "commit", "-q", "-am", "long")
    assert stamp(repo).returncode == 0
    git(repo, "push", "-q", "origin", "main")
    mine = start.replace("line 18", "MINE")
    (repo / "a.txt").write_text(mine)
    patch = env / "mine.patch"
    patch.write_text(git(repo, "diff", "--", "a.txt").stdout)
    both = mine.replace("line 1\n", "THEIRS\n")
    (repo / "a.txt").write_text(both)
    (repo / "b.txt").write_text("new\n")

    def with_patch(*paths):
        return subprocess.run(["scripts/ship-from-clone.sh", "-m", "mine", "-p", str(patch), "--", *paths],
                              cwd=repo, capture_output=True, text=True, check=False)

    run = with_patch("b.txt")
    assert run.returncode == 0, run.stderr
    assert origin_main(env) == head(repo) and git(repo, "show", "HEAD:a.txt").stdout == mine
    assert (repo / "a.txt").read_text() == both  # theirs is still here, uncommitted
    assert git(repo, "status", "--porcelain").stdout.strip() == "M a.txt"
    assert "+THEIRS" in git(repo, "diff").stdout and "MINE" not in git(repo, "diff", "-U0").stdout

    # A patch that isn't in this tree would leave the tree undoing what was just shipped.
    before = head(repo)
    patch.write_text(patch.read_text().replace("MINE", "SOMETHING ELSE"))
    run = with_patch()
    assert run.returncode == 1 and "isn't in this tree" in run.stderr and head(repo) == before


def test_ship_with_nothing_changed_ships_nothing(repo, env):
    run = ship(repo, "a.txt")
    assert run.returncode == 1 and "nothing to ship" in run.stderr


def test_the_real_verify_writes_a_stamp_only_from_a_clean_tree():
    text = (SCRIPTS / "verify.sh").read_text()
    assert 'scripts/verify-stamp.sh clean' in text and 'scripts/verify-stamp.sh write "$head"' in text
    assert '"${AURA_SHIP_CLONE:-}" == "$(pwd -P)"' in text  # only in the clone ship-from-clone.sh made
    assert text.index("verify-stamp.sh clean") < text.index("== pytest")  # judged before the run, not after
    assert os.access(SCRIPTS / "pre-push.sh", os.X_OK) and os.access(SCRIPTS / "ship-from-clone.sh", os.X_OK)


# --- the code review (2026-12-15) ---

def test_a_failing_git_status_is_never_clean(env):
    outside = env / "not-a-repo"
    outside.mkdir()
    run = subprocess.run([str(SCRIPTS / "verify-stamp.sh"), "clean"], cwd=outside, capture_output=True, text=True, check=False)
    assert run.returncode != 0


def test_ship_leaves_others_staged_work_staged(repo, env):
    (repo / "other.txt").write_text("staged by someone else\n")
    (repo / "theirs.txt").write_text("a new file they staged\n")
    git(repo, "add", "other.txt", "theirs.txt")
    (repo / "a.txt").write_text("two\n")

    assert ship(repo, "a.txt").returncode == 0
    assert git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split() == ["a.txt"]
    assert sorted(git(repo, "diff", "--cached", "--name-only").stdout.split()) == ["other.txt", "theirs.txt"]
    assert git(repo, "diff", "--name-only").stdout.strip() == ""  # a.txt now matches the commit


def test_a_failed_ship_puts_the_vault_back_at_head(repo, env, monkeypatch):
    start = head(repo)
    (repo / "a.txt").write_text("two\n")
    monkeypatch.setenv("AURA_TEST_VERIFY_FAILS", "1")

    assert ship(repo, "a.txt").returncode == 1
    assert (env / "level").read_text().strip() == start  # not the clone's commit, which never shipped


def test_ship_refuses_without_the_push_gate_installed(repo, env):
    (repo / ".git" / "hooks" / "pre-push").unlink()
    (repo / "a.txt").write_text("two\n")
    run = ship(repo, "a.txt")
    assert run.returncode == 1 and "push gate isn't installed" in run.stderr


def test_the_ship_clone_cannot_push(repo, env, monkeypatch):
    before = origin_main(env)
    (repo / "a.txt").write_text("two\n")
    monkeypatch.setenv("AURA_TEST_PUSH_FROM_CLONE", str(env / "pushed"))
    monkeypatch.setenv("AURA_TEST_VERIFY_FAILS", "1")

    ship(repo, "a.txt")

    assert (env / "pushed").read_text().strip() == "refused" and origin_main(env) == before


def test_the_gate_doesnt_start_with_too_little_disk_and_says_how_much_it_wants():
    # Retro, 2026-12-31: a gate failed half an hour in with "No space left on device". It now looks
    # before it begins, and stops before any check has run.
    run = subprocess.run(["/bin/zsh", str(SCRIPTS / "verify.sh")], capture_output=True, text=True, timeout=60, check=False,
                         env={**os.environ, "AURA_VERIFY_MIN_FREE_GB": "99999999"})
    assert run.returncode == 1
    assert "GB free" in run.stderr and "the gate wants 99999999" in run.stderr and "AURA_VERIFY_MIN_FREE_GB" in run.stderr
    assert "==" not in run.stdout  # nothing was run


def test_the_gate_names_every_other_test_run_it_finds(tmp_path):
    # Code review, 2026-12-31: with two folders the warning named only the last. Run for real, with a
    # folder of its own to look in, and stopped by the disk check before any check runs.
    for name in ("aura-pytest-a", "aura-pytest-b"):
        (tmp_path / name).mkdir()
    (tmp_path / "aura-pytest-a-file").write_text("not a run's folder")
    run = subprocess.run(["/bin/zsh", str(SCRIPTS / "verify.sh")], capture_output=True, text=True, timeout=60, check=False,
                         env={**os.environ, "AURA_VERIFY_MIN_FREE_GB": "99999999", "AURA_VERIFY_TMP": str(tmp_path)})
    assert run.returncode == 1 and "==" not in run.stdout
    assert "(aura-pytest-a, aura-pytest-b)" in run.stderr


def test_the_gates_disk_check_comes_before_every_check():
    text = (SCRIPTS / "verify.sh").read_text()
    assert text.index("AURA_VERIFY_MIN_FREE_GB:-60") < text.index('echo "==')
