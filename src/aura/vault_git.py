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


class VaultRepo:
    def __init__(self, root: Path, audit: AuditLog):
        self.root = root
        self.audit = audit
        self.git = shutil.which("git")

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        # No hooks, no prompts, no system config: the Vault's own files can't make git run anything.
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run([self.git or "git", "-C", str(self.root), "-c", "core.hooksPath=/dev/null",
                               "-c", "commit.gpgsign=false", *args],
                              capture_output=True, text=True, timeout=TIMEOUT, env=env)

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
        """Commit `paths` (relative to the repo; None: everything). Returns the commit, or None."""
        if not self.ensure():
            return None
        try:
            if paths is not None:  # only what exists now or was tracked (a delete); others weren't applied
                tracked = set(self._run("ls-files", "--", *paths).stdout.splitlines()) if paths else set()
                paths = [path for path in paths if (self.root / path).exists() or path in tracked]
                if not paths:
                    return None
            self._run("add", "-A", "--", *(paths or ["."])).check_returncode()
            if self._run("diff", "--cached", "--quiet").returncode == 0:
                return None  # nothing changed
            self._run("commit", "-q", "-m", message).check_returncode()
            self._run("gc", "-q", "--auto")
            sha = self._run("rev-parse", "--short", "HEAD").stdout.strip()
        except (OSError, subprocess.SubprocessError) as error:
            self.audit.record("hol_git_failed", step="commit", error=type(error).__name__)
            return None
        self.audit.record("hol_git_committed", commit=sha, files=len(paths or []))
        return sha
