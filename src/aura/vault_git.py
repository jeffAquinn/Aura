"""Git history for Aura's project copy in the Vault (Aura_Vault/Aura), neo-team-v2 H4.

The copy becomes a small local repository: maximum zlib compression, build output ignored, and a
commit for each set of Neo Protocol changes the user allows, with a short message naming the
session, engine, files and review verdicts. Savepoint and Restore Original commits keep the
history across a restore. Nothing is ever pushed, and `.git` is never copied into a Developer
workspace or a savepoint. A git failure is audited and never blocks the user's decision.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from aura.audit import AuditLog
from aura.tools.vault import BUILD_OUTPUT

AUTHOR = ("Aura Neo Protocol", "neo-protocol@aura.invalid")
IGNORE = sorted(f"{name}/" for name in BUILD_OUTPUT) + [".DS_Store", "_scratch/"]
TIMEOUT = 60
LOCAL_ONLY = "Vault history stays on this Mac. Use the standalone aura-synthesis checkout for GitHub."


def literal(paths: list[str]) -> list[str]:
    """Pathspecs git reads as names, not patterns (`*`, `?`, `[` and `:` are taken as they are)."""
    return [":(literal)" + path for path in paths]


class VaultRepo:
    def __init__(self, root: Path, audit: AuditLog):
        self.root = root
        self.audit = audit
        self.git = shutil.which("git")

    def _run(self, *args: str, timeout: int = TIMEOUT) -> subprocess.CompletedProcess[str]:
        # Ignore inherited repository selection and prevent even implicit lazy fetches.
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")
        return subprocess.run([self.git or "git", "-C", str(self.root), "-c", "core.hooksPath=/dev/null",
                               "-c", "commit.gpgsign=false", *args],
                              capture_output=True, text=True, timeout=timeout, env=env, check=False)

    def _project_folder(self) -> bool:
        return (self.git is not None and self.root.is_dir() and not self.root.is_symlink()
                and self.root.resolve().name.casefold() != "aura_vault")

    def _standalone(self) -> bool:
        """Require the project's own worktree and history, even inside another repository."""
        metadata = self.root / ".git"
        if not self._project_folder() or metadata.is_symlink() or not metadata.is_dir():
            return False
        try:
            result = self._run("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir")
            return result.returncode == 0 and result.stdout.splitlines() == [
                str(self.root.resolve()), str(metadata.resolve())
            ]
        except (OSError, subprocess.SubprocessError):
            return False

    def ensure(self) -> bool:
        """Make the folder a repository with a baseline commit, once. True when it is one."""
        if not self._project_folder():
            return False
        metadata = self.root / ".git"
        if metadata.exists() or metadata.is_symlink():
            return self._standalone()
        try:
            for args in (("init", "-q", "-b", "main"), ("config", "user.name", AUTHOR[0]),
                         ("config", "user.email", AUTHOR[1]), ("config", "core.compression", "9"),
                         ("config", "pack.compression", "9"), ("config", "core.autocrlf", "false")):
                self._run(*args).check_returncode()
            if not self._standalone():
                return False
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

    def status(self) -> dict:
        """Local history. Keep the legacy response fields for older clients."""
        if not self._standalone():
            return {"initialized": False, "commits": [], "count": 0, "remote": None, "unpushed": 0}
        log = self._run("log", "-10", "--format=%h%x1f%s%x1f%cI").stdout.splitlines()
        commits = [dict(zip(("sha", "subject", "date"), line.split("\x1f"))) for line in log if line.count("\x1f") == 2]
        count = int(self._run("rev-list", "--count", "HEAD").stdout.strip() or 0)
        return {"initialized": True, "commits": commits, "count": count, "remote": None, "unpushed": 0}

    def unpushed(self) -> list[tuple[str, str]]:
        """(full hash, subject) of each commit GitHub doesn't have yet, oldest first (W8b)."""
        if not self._standalone():
            return []
        rows = self._run("log", "--reverse", "--format=%H%x1f%s", self._unpushed_range())
        return [tuple(line.split("\x1f", 1)) for line in rows.stdout.splitlines() if "\x1f" in line]

    def _unpushed_range(self) -> str:
        """What GitHub doesn't have yet: after origin/main, or everything before the first push."""
        pushed = self._run("rev-parse", "--verify", "-q", "refs/remotes/origin/main").returncode == 0
        return "origin/main..HEAD" if pushed else "HEAD"
