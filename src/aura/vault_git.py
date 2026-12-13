"""Git history for Aura's project copy in the Vault (Aura_Vault/Aura), neo-team-v2 H4.

The copy becomes a small local repository: maximum zlib compression, build output ignored, and a
commit for each set of Neo Protocol changes the user allows, with a short message naming the
session, engine, files and review verdicts. Savepoint and Restore Original commits keep the
history across a restore. Nothing is ever pushed, and `.git` is never copied into a Developer
workspace or a savepoint. A git failure is audited and never blocks the user's decision.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from aura.audit import AuditLog
from aura.tools.vault import BUILD_OUTPUT

AUTHOR = ("Aura Neo Protocol", "neo-protocol@aura.invalid")
IGNORE = sorted(f"{name}/" for name in BUILD_OUTPUT) + [".DS_Store", "_scratch/"]
TIMEOUT = 60
PUSH_TIMEOUT = 180
FROZEN_REPOSITORY = "jeffaquinn/aura-synthesis"
FREEZE_NOTICE = "Publishing to jeffAquinn/aura-synthesis is frozen in Aura."
# A repository the user created on GitHub: https://github.com/<owner>/<repo>(.git) or the SSH form.
GITHUB = re.compile(r"^(?:https://github\.com/|git@github\.com:)([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$")


class RepoError(ValueError):
    pass


def github_name(url: str) -> str | None:
    """'owner/repo' (lowercase) for a GitHub URL, or None if it isn't one."""
    match = GITHUB.match(url.strip())
    return f"{match.group(1)}/{match.group(2)}".lower() if match else None


def literal(paths: list[str]) -> list[str]:
    """Pathspecs git reads as names, not patterns (`*`, `?`, `[` and `:` are taken as they are)."""
    return [":(literal)" + path for path in paths]


class VaultRepo:
    def __init__(self, root: Path, audit: AuditLog):
        self.root = root
        self.audit = audit
        self.git = shutil.which("git")

    def _run(self, *args: str, sign_in: bool = False, timeout: int = TIMEOUT) -> subprocess.CompletedProcess[str]:
        # No hooks and no prompts: the Vault's own files can't make git run anything. A push
        # (`sign_in`) keeps the system config, where macOS keeps git's Keychain sign-in helper.
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        if not sign_in:
            env["GIT_CONFIG_NOSYSTEM"] = "1"
        return subprocess.run([self.git or "git", "-C", str(self.root), "-c", "core.hooksPath=/dev/null",
                               "-c", "commit.gpgsign=false", *args],
                              capture_output=True, text=True, timeout=timeout, env=env, check=False)

    def ensure(self) -> bool:
        """Make the folder a repository with a baseline commit, once. True when it is one."""
        if self.git is None or not self.root.is_dir():
            return False
        if (self.root / ".git").is_dir():
            return True
        try:
            for args in (("init", "-q", "-b", "main"), ("config", "user.name", AUTHOR[0]),
                         ("config", "user.email", AUTHOR[1]), ("config", "core.compression", "9"),
                         ("config", "pack.compression", "9"), ("config", "core.autocrlf", "false")):
                self._run(*args).check_returncode()
            ignore = self.root / ".gitignore"
            if not ignore.exists():
                ignore.write_text("# Aura Neo Protocol history: build output stays out\n" + "\n".join(IGNORE) + "\n",
                                  encoding="utf-8")
            self._run("add", "-A").check_returncode()
            self._run("commit", "-q", "--allow-empty", "-m", "Baseline: Aura_Vault/Aura before Neo Protocol history").check_returncode()
            self._run("gc", "-q", "--aggressive", "--prune=now")
        except (OSError, subprocess.SubprocessError) as error:
            self.audit.record("hol_git_failed", step="init", error=type(error).__name__)
            return False
        self.audit.record("hol_git_initialized", root=str(self.root))
        return True

    def commit(self, message: str, paths: list[str] | None = None) -> str | None:
        """Commit `paths` (relative to the repo; None: everything). Returns the commit's full hash
        (W8b keys its Ship records by it), or None."""
        if not self.ensure():
            return None
        try:
            if paths is not None:  # only what exists now or was tracked (a delete); others weren't applied
                # Literal pathspecs: a file named '*' is that file, never every file (security review).
                tracked = set(self._run("ls-files", "--", *literal(paths)).stdout.splitlines()) if paths else set()
                paths = [path for path in paths if (self.root / path).exists() or path in tracked]
                if not paths:
                    return None
            self._run("add", "-A", "--", *(literal(paths) if paths else ["."])).check_returncode()
            if self._run("diff", "--cached", "--quiet").returncode == 0:
                return None  # nothing changed
            self._run("commit", "-q", "-m", message).check_returncode()
            self._run("gc", "-q", "--auto")
            sha = self._run("rev-parse", "HEAD").stdout.strip()
        except (OSError, subprocess.SubprocessError) as error:
            self.audit.record("hol_git_failed", step="commit", error=type(error).__name__)
            return None
        self.audit.record("hol_git_committed", commit=sha[:7], files=len(paths or []))
        return sha

    # ── the user's own GitHub repository ───────────────────────────────────────────────────────

    def status(self) -> dict:
        """The history at a glance: recent commits, the user's GitHub repository, what's unpushed."""
        if self.git is None or not (self.root / ".git").is_dir():
            return {"initialized": False, "commits": [], "count": 0, "remote": None, "unpushed": 0}
        log = self._run("log", "-10", "--format=%h%x1f%s%x1f%cI").stdout.splitlines()
        commits = [dict(zip(("sha", "subject", "date"), line.split("\x1f"))) for line in log if line.count("\x1f") == 2]
        count = int(self._run("rev-list", "--count", "HEAD").stdout.strip() or 0)
        remote = self._run("remote", "get-url", "origin").stdout.strip() or None
        unpushed = int(self._run("rev-list", "--count", self._unpushed_range()).stdout.strip() or 0)
        return {"initialized": True, "commits": commits, "count": count, "remote": remote, "unpushed": unpushed}

    def set_remote(self, url: str, forbidden: set[str]) -> dict:
        """Connect the user's own GitHub repository. Never the repository Aura is developed in."""
        name = github_name(url)
        if name is None:
            raise RepoError("Use your GitHub repository's URL, like https://github.com/you/aura-vault.")
        if github_name(url.lower()) == FROZEN_REPOSITORY:
            raise RepoError(FREEZE_NOTICE)
        if name in forbidden:
            raise RepoError("That's the repository Aura itself is developed in. Create a new repository on "
                            "GitHub for your Aura_Vault history and use its URL.")
        if not self.ensure():
            raise RepoError("Aura_Vault/Aura's history isn't set up yet. Launch a Neo session first.")
        url = url.strip()
        current = self._run("remote", "get-url", "origin")
        if current.returncode == 0 and current.stdout.strip() == url:  # the same repository: nothing to forget
            return self.status()
        verb = "set-url" if current.returncode == 0 else "add"
        self._run("remote", verb, "origin", url).check_returncode()
        if verb == "set-url":  # a new repository: forget the old one's main, so Dozer's checks cover everything (W8b)
            self._run("update-ref", "-d", "refs/remotes/origin/main")
        self.audit.record("hol_git_remote_set", remote=url)
        return self.status()

    def unpushed(self) -> list[tuple[str, str]]:
        """(full hash, subject) of each commit GitHub doesn't have yet, oldest first (W8b)."""
        if self.git is None or not (self.root / ".git").is_dir():
            return []
        rows = self._run("log", "--reverse", "--format=%H%x1f%s", self._unpushed_range())
        return [tuple(line.split("\x1f", 1)) for line in rows.stdout.splitlines() if "\x1f" in line]

    def _unpushed_range(self) -> str:
        """What GitHub doesn't have yet: after origin/main, or everything before the first push."""
        pushed = self._run("rev-parse", "--verify", "-q", "refs/remotes/origin/main").returncode == 0
        return "origin/main..HEAD" if pushed else "HEAD"

    def push(self, head: str | None = None) -> dict:
        """Push main to the user's repository: no force, no hooks, the Mac's own git sign-in.
        With `head`, exactly that commit becomes main on GitHub (the one Dozer's checks covered),
        even if a newer commit lands while the push runs (W8b)."""
        status = self.status()
        if not status["remote"]:
            raise RepoError("Connect your GitHub repository first.")
        # Resolve pushurl and Git URL rewrites with the same configuration as the push.
        destinations = self._run("remote", "get-url", "--push", "--all", "origin", sign_in=True)
        urls = destinations.stdout.splitlines()
        if destinations.returncode or not urls:
            raise RepoError("Cannot verify the Git push destination.")
        for url in urls:
            normalized = url.lower().replace("ssh://git@github.com/", "git@github.com:", 1)
            name = github_name(normalized)
            if name == FROZEN_REPOSITORY:
                raise RepoError(FREEZE_NOTICE)
            if name is None and not Path(url).is_absolute():
                raise RepoError("Cannot verify the Git push destination.")
        target = ("origin", f"{head}:refs/heads/main") if head else ("-u", "origin", "main")
        try:
            result = self._run("push", "--porcelain", *target, sign_in=True, timeout=PUSH_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as error:
            self.audit.record("hol_git_push_failed", remote=status["remote"], error=type(error).__name__)
            raise RepoError("Git couldn't reach GitHub. Check the connection and try again.") from error
        if result.returncode != 0:
            text = (result.stderr + result.stdout).lower()
            if "could not read username" in text or "authentication" in text or "permission denied" in text:
                reason = ("Git couldn't sign in to GitHub. Sign in once in Terminal (for example with "
                          "`gh auth login`), then push again.")
            elif "not found" in text:
                reason = "GitHub can't find that repository, or this Mac's GitHub account can't reach it."
            elif "rejected" in text or "fetch first" in text or "non-fast-forward" in text:
                reason = ("GitHub's repository has commits this history doesn't. Use a new, empty repository; "
                          "Aura never force-pushes.")
            else:
                reason = "GitHub refused the push."
            self.audit.record("hol_git_push_failed", remote=status["remote"], reason=reason)
            raise RepoError(reason)
        self.audit.record("hol_git_pushed", remote=status["remote"], commits=status["unpushed"])
        return self.status()
