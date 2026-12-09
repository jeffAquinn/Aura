"""The `sbx` command lines for a session's microVM (docker-sandboxes-design.md, ticket S1).

Docker Sandboxes run each sandbox as a microVM with its own kernel and its own Docker daemon. Aura's
server, on the host, starts one per Create session when an agent first asks for it, and runs each
command the agents send with `sbx exec`. This module only builds and reads command lines: which
session gets one, when, and who may ask is hol_agent.py's (ticket S2).

What the lines rely on was measured on 2026-12-09 with sbx v0.55.0 (S0 in the spec):
- the first mount can't be read-only, so it is an empty folder of the session's and the workspace
  copy is the second, read-only;
- a mount appears at its host path, so each run copies the workspace inside and links /work to it;
- memory defaults to half the Mac's, so the caps are always given;
- with the user's deny-all preset a sandbox has no network unless a rule names a host.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping
from pathlib import Path

PREFIX = "aura-"
SESSION = re.compile(r"h-[0-9a-f]{8}")  # a session folder's name (hol_agent.start)
MEMORY, CPUS = "4g", 2
CANDIDATES = ("/opt/homebrew/bin/sbx", "/usr/local/bin/sbx")
SETUP_FAILED = 125  # the run's own exit status when the workspace couldn't be copied in; sbx uses it the same way
# $1 is the workspace's host path and $2 the agent's command: arguments, never text of this script.
RUN_SCRIPT = (
    'rm -rf /tmp/aura-work && mkdir -p /tmp/aura-work && cp -R "$1"/. /tmp/aura-work/ '
    f"&& sudo ln -sfn /tmp/aura-work /work && cd /work || exit {SETUP_FAILED}\n"
    'exec sh -c "$2"'
)


class MicroVMError(ValueError):
    pass


def find_sbx() -> str | None:
    """The `sbx` binary, or None when Docker Sandboxes isn't installed."""
    for candidate in (shutil.which("sbx"), *CANDIDATES):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def environment(base: Mapping[str, str]) -> dict[str, str]:
    """The environment of every `sbx` call: the caller's, with Docker's usage telemetry off (the
    user's decision, 2026-12-09)."""
    return {**base, "SBX_NO_TELEMETRY": "1"}


def name_for(session: str) -> str:
    """The one sandbox a session may have. The name is rebuilt from the session's own id, so no
    other text ever becomes part of an `sbx` line."""
    if not SESSION.fullmatch(session):
        raise MicroVMError(f"'{session[:40]}' isn't a session id, so it gets no sandbox.")
    return PREFIX + session


def is_ours(name: str) -> bool:
    """Whether Aura made this sandbox. Aura stops and removes only these, never the user's own."""
    return name.startswith(PREFIX) and SESSION.fullmatch(name[len(PREFIX):]) is not None


def _ours(name: str) -> str:
    if not is_ours(name):
        raise MicroVMError(f"'{name[:40]}' isn't one of Aura's sandboxes.")
    return name


def create_argv(sbx: str, name: str, scratch: Path, workspace: Path) -> list[str]:
    """Create the session's microVM: capped, no coding agent inside, none of the user's skills, the
    session's empty folder writable (sbx requires the first mount to be) and its workspace read-only."""
    for path in (scratch, workspace):
        if not path.is_absolute() or ":" in str(path):
            raise MicroVMError(f"'{path}' can't be mounted: a mount is an absolute path with no colon.")
    return [sbx, "--no-input", "create", "--name", _ours(name), "--memory", MEMORY, "--cpus", str(CPUS),
            "--skills", "off", "--no-progress", "shell", str(scratch), f"{workspace}:ro"]  # fmt: skip


def exec_argv(sbx: str, name: str, workspace: Path, command: str) -> list[str]:
    """Run one command in a fresh copy of the workspace, at /work as in the agents' own containers.
    Its exit status is the run's; SETUP_FAILED means the copy couldn't be made."""
    if not command.strip():
        raise MicroVMError("There is no command to run.")
    return [sbx, "--no-input", "exec", _ours(name), "--", "sh", "-c", RUN_SCRIPT, "aura-microvm", str(workspace), command]


def stop_argv(sbx: str, name: str) -> list[str]:
    """Stop it and keep its images and containers: the next exec starts it again in under a second."""
    return [sbx, "--no-input", "stop", _ours(name)]


def remove_argv(sbx: str, name: str) -> list[str]:
    return [sbx, "--no-input", "rm", "--force", _ours(name)]


def list_argv(sbx: str) -> list[str]:
    return [sbx, "--no-input", "ls", "--json"]


def policy_argv(sbx: str) -> list[str]:
    return [sbx, "--no-input", "policy", "ls"]


def ours(listing: str) -> dict[str, str]:
    """{name: status} of Aura's sandboxes in `sbx ls --json` output. Anything unreadable is none."""
    try:
        rows = json.loads(listing)
    except ValueError:
        return {}
    if not isinstance(rows, list):
        return {}
    return {row["name"]: str(row.get("status", "")) for row in rows
            if isinstance(row, dict) and isinstance(row.get("name"), str) and is_ours(row["name"])}


def denies_by_default(policy: str) -> bool:
    """Whether `sbx policy ls` shows the machine's preset as default deny: a sandbox then has no
    network unless a rule names a host. Any other answer, an error included, is a no."""
    return any("network:" in line and "deny when no rule decides" in line for line in policy.splitlines())
