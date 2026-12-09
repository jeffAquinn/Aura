"""The `sbx` command lines for a session's microVM (docker-sandboxes-design.md, tickets S1, S1b, S1c).

Docker Sandboxes run each sandbox as a microVM with its own kernel and its own Docker daemon. Aura's
server, on the host, starts one per Create session when an agent first asks for it, and runs each
command the agents send with `sbx exec`. This module only builds command lines and reads what comes
back: which session gets one, when, and who may ask is hol_agent.py's (ticket S2).

What the lines rely on was measured on 2026-12-09 with sbx v0.55.0 (S0 and S1c in the spec):
- the first mount can't be read-only, so it is an empty folder of the session's and the workspace
  copy is the second, read-only;
- a mount appears at its host path, so each run copies the workspace inside and works at /work,
  which one setup run links to the copy;
- memory defaults to half the Mac's, so the caps are always given;
- with the user's deny-all preset a sandbox has no network unless a rule names a host;
- the `shell` kit's user has passwordless sudo through a rule file, and `sbx exec` gives a run the
  sudo and docker groups whatever /etc/group says. The setup run deletes the rule file, and a run
  passes `-u 1000:1000`, which drops both groups. Docker inside is the elevated profile.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

PREFIX = "aura-"
SESSION = re.compile(r"h-[0-9a-f]{8}")  # a session folder's name (hol_agent.start)
MEMORY, CPUS = "4g", 2
# Where Homebrew installs it. Never looked up on the PATH: the server runs what it finds there.
CANDIDATES = ("/opt/homebrew/bin/sbx", "/usr/local/bin/sbx")
PATH = "/usr/bin:/bin:/usr/sbin:/sbin"  # what sbx itself needs; checked with `env -i` on 2026-12-09
PLAIN_USER = "1000:1000"  # the kit's user by number, with its own group only
MARK = re.compile(r"[0-9a-f]{32}")
# Run once, as the kit's own user, right after create. A constant: no text of anyone's is part of it.
SETUP_SCRIPT = "ln -sfn /tmp/aura-work /work && rm -f /etc/sudoers.d/*"
# $1 is the workspace's host path, $2 the agent's command and $3 this call's mark: arguments, never
# text of this script. The mark's two lines on standard error tell a failed copy and a command that
# started from everything else. Only the first mark line counts and it is printed before the command
# starts, so nothing the command prints can change what the run is taken for.
RUN_SCRIPT = (
    'rm -rf /tmp/aura-work && mkdir -p /tmp/aura-work && cp -R "$1"/. /tmp/aura-work/ && cd /work '
    '|| { echo "$3:setup-failed" >&2; exit 125; }\n'
    'echo "$3:started" >&2\n'
    'exec sh -c "$2"'
)


class MicroVMError(ValueError):
    pass


@dataclass(frozen=True)
class Outcome:
    """What one run came to. `kind` is "completed" (the command ran; `exit_code` is its own),
    "setup_failed" (the workspace couldn't be copied in), "launch_failed" (`sbx` never started the
    command), "timed_out" or "cancelled". Only "completed" says anything about the command."""
    kind: str
    exit_code: int | None
    stdout: str
    stderr: str

    @property
    def ran(self) -> bool:
        return self.kind == "completed"


def find_sbx() -> str | None:
    """The `sbx` binary at one of its known places, or None when Docker Sandboxes isn't installed."""
    return next((candidate for candidate in CANDIDATES if Path(candidate).exists()), None)


def environment(home: Path) -> dict[str, str]:
    """The whole environment of every `sbx` call: a home for its own sign-in, a fixed PATH, and
    Docker's usage telemetry off (the user's decision, 2026-12-09). Never the server's own, which
    holds its tokens and whatever the user's shell had."""
    return {"HOME": str(home), "PATH": PATH, "SBX_NO_TELEMETRY": "1"}


def name_for(session: str) -> str:
    """The one sandbox a session may have. The name is rebuilt from the session's own id, so no
    other text ever becomes part of an `sbx` line."""
    if not SESSION.fullmatch(session):
        raise MicroVMError(f"'{session[:40]}' isn't a session id, so it gets no sandbox.")
    return PREFIX + session


def is_ours(name: str) -> bool:
    """Whether the name has the shape of one Aura makes. That is eligibility, not ownership: the
    server removes a leftover only when its own record also has the name and the id (ticket S2)."""
    return name.startswith(PREFIX) and SESSION.fullmatch(name[len(PREFIX):]) is not None


def _ours(name: str) -> str:
    if not is_ours(name):
        raise MicroVMError(f"'{name[:40]}' isn't one of Aura's sandboxes.")
    return name


def new_mark() -> str:
    """A mark for one run, made by the server and never shown to the command."""
    return secrets.token_hex(16)


def create_argv(sbx: str, name: str, scratch: Path, workspace: Path) -> list[str]:
    """Create the session's microVM: capped, no coding agent inside, none of the user's skills, the
    session's empty folder writable (sbx requires the first mount to be) and its workspace read-only."""
    for path in (scratch, workspace):
        if not path.is_absolute() or ":" in str(path):
            raise MicroVMError(f"'{path}' can't be mounted: a mount is an absolute path with no colon.")
    return [sbx, "--no-input", "create", "--name", _ours(name), "--memory", MEMORY, "--cpus", str(CPUS),
            "--skills", "off", "--no-progress", "shell", str(scratch), f"{workspace}:ro"]  # fmt: skip


def setup_argv(sbx: str, name: str) -> list[str]:
    """The one privileged run, right after create: link /work to the copy every run makes, and
    delete the kit's sudo rule so no later run can become root."""
    return [sbx, "--no-input", "exec", _ours(name), "--", "sudo", "sh", "-c", SETUP_SCRIPT]


def exec_argv(sbx: str, name: str, workspace: Path, command: str, mark: str, elevated: bool = False) -> list[str]:
    """Run one command in a fresh copy of the workspace, at /work as in the agents' own containers.
    Without root and without Docker, unless `elevated`: the profile the user approved by name, which
    keeps the kit's docker group. Read the result with outcome() and the same `mark`."""
    if not command.strip():
        raise MicroVMError("There is no command to run.")
    if not MARK.fullmatch(mark):
        raise MicroVMError("A run needs a mark from new_mark().")
    user = [] if elevated else ["-u", PLAIN_USER]
    return [sbx, "--no-input", "exec", *user, _ours(name), "--", "sh", "-c", RUN_SCRIPT, "aura-microvm",
            str(workspace), command, mark]  # fmt: skip


def outcome(code: int | None, stdout: str, stderr: str, mark: str, timed_out: bool = False,
            cancelled: bool = False) -> Outcome:
    """What a finished (or killed) run came to. Exit 125 alone says nothing: the command, `sbx` and
    the workspace copy can each produce it. The wrapper's first mark line decides: "started" means
    the command ran and the exit status is its own; "setup-failed" means the copy failed; neither
    means `sbx` never started the command. The mark lines are taken out of what is returned."""
    lines = stderr.splitlines(keepends=True)
    first = next((line.strip() for line in lines if line.startswith(mark + ":")), "")
    shown = "".join(line for line in lines if not line.startswith(mark + ":"))
    if cancelled:
        return Outcome("cancelled", None, stdout, shown)
    if timed_out:
        return Outcome("timed_out", None, stdout, shown)
    if first == f"{mark}:started" and code is not None:
        return Outcome("completed", code, stdout, shown)
    if first == f"{mark}:setup-failed":
        return Outcome("setup_failed", None, stdout, shown)
    return Outcome("launch_failed", None, stdout, shown)


def stop_argv(sbx: str, name: str) -> list[str]:
    """Stop it and keep its images and containers: the next exec starts it again in under a second."""
    return [sbx, "--no-input", "stop", _ours(name)]


def remove_argv(sbx: str, name: str) -> list[str]:
    return [sbx, "--no-input", "rm", "--force", _ours(name)]


def list_argv(sbx: str) -> list[str]:
    return [sbx, "--no-input", "ls", "--json"]


def policy_argv(sbx: str) -> list[str]:
    return [sbx, "--no-input", "policy", "ls"]


def ours(listing: str) -> dict[str, dict[str, str]]:
    """{name: {"id", "status"}} of the sandboxes with Aura's name shape in `sbx ls --json` output.
    An empty listing is `[]`. Anything else that isn't a list is an error: "none left" and "couldn't
    tell" must never look alike to the code that removes leftovers."""
    try:
        rows = json.loads(listing)
    except ValueError as error:
        raise MicroVMError("The list of sandboxes couldn't be read.") from error
    if not isinstance(rows, list):
        raise MicroVMError("The list of sandboxes couldn't be read.")
    return {row["name"]: {"id": str(row.get("id", "")), "status": str(row.get("status", ""))} for row in rows
            if isinstance(row, dict) and isinstance(row.get("name"), str) and is_ours(row["name"])}


def denies_by_default(policy: str) -> bool:
    """Whether `sbx policy ls` shows the machine's preset as default deny. Any other answer, an
    error included, is a no. This reads the fallback only: the server also reads the sandbox's own
    rules before it starts one (ticket S2)."""
    return any("network:" in line and "deny when no rule decides" in line for line in policy.splitlines())
