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
from typing import Any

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
# Run as a plain run right after setup, to prove the setup held. It always exits 0 and prints sudo's
# own status and message, so "sudo refused" is something sudo said in the guest: not a failure to
# reach the guest, and not a shell that couldn't find sudo.
SUDO_PROBE = 'said=$(sudo -n true 2>&1); echo "aura-sudo:$?:$said"'
SUDO_REFUSAL = "a password is required"  # what `sudo -n` printed, with status 1, once the rule file was gone (measured)
# $1 is the workspace's host path and $2 the agent's command: arguments, never text of this script.
# The call's mark arrives on standard input, so it is in no argument and no environment variable the
# command could read; the command itself gets an empty standard input. The wrapper prints three kinds
# of line on standard error, each starting with the mark: a failed copy, the command's start, and the
# command's end with its exit status. It stays alive to print the last one (no `exec`): the start
# line alone only proves the wrapper reached the command (Aura's second review).
RUN_SCRIPT = (
    "IFS= read -r mark || exit 125\n"
    'rm -rf /tmp/aura-work && mkdir -p /tmp/aura-work && cp -R "$1"/. /tmp/aura-work/ && cd /work '
    '|| { echo "$mark:setup-failed" >&2; exit 125; }\n'
    'echo "$mark:started" >&2\n'
    'sh -c "$2" </dev/null\n'
    "code=$?\n"
    'echo "$mark:exit:$code" >&2\n'
    "exit $code"
)
# The whole policy of an offline namespace, as `sbx policy ls --json` printed it on 2026-12-09 under the
# deny-all preset: these three rules, each active and global, and nothing else. A sandbox with no rule
# of its own prints the same three. Any other rule, a scoped one included, means something this
# module hasn't read has a say in what the sandbox can reach (Aura's fifth review: an exact match).
OFFLINE_RULES = frozenset({
    ("filesystem:read", "allow", ("**",)),
    ("filesystem:write", "allow", ("**",)),
    ("network", "deny", ("**",)),
})
# `sbx secret ls --json` with nothing stored, as measured: exactly these fields, of these types.
SECRET_FIELDS = {"secrets": list, "custom_secrets": list, "shadowed_services": list, "env_only_count": int}


class MicroVMError(ValueError):
    pass


@dataclass(frozen=True)
class Outcome:
    """What one run came to. `kind` is "completed" (the command ran to its end; `exit_code` is its
    own), "setup_failed" (the workspace couldn't be copied in), "launch_failed" (`sbx` never started
    the command), "interrupted" (it started and its end never arrived: the sandbox stopped, the
    connection broke), "timed_out" or "cancelled". Only "completed" says anything about the command."""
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
    """The whole environment of every `sbx` call: a home, a fixed PATH, and Docker's usage telemetry
    off (the user's decision, 2026-12-09). Never the server's own, which holds its tokens and
    whatever the user's shell had.

    `home` decides the namespace. `sbx` keeps its daemon socket, sandboxes and policy under HOME
    (measured: another HOME gives a stopped daemon of its own). Its Docker sign-in is in the macOS
    Keychain, which macOS also finds through HOME (measured 2026-12-11: see `microvm_call.KEYCHAIN_LINK`).
    The server passes a folder of Aura's own, so no other `sbx` client lists, replaces or
    re-policies Aura's sandboxes (ticket S2)."""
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


def exec_argv(sbx: str, name: str, workspace: Path, command: str, elevated: bool = False) -> list[str]:
    """Run one command in a fresh copy of the workspace, at /work as in the agents' own containers.
    Without root and without Docker, unless `elevated`: the profile the user approved by name, which
    keeps the kit's docker group. Give the run stdin_for(mark) and read it with outcome(..., mark)."""
    if not command.strip():
        raise MicroVMError("There is no command to run.")
    user = [] if elevated else ["-u", PLAIN_USER]
    return [sbx, "--no-input", "exec", "-i", *user, _ours(name), "--", "sh", "-c", RUN_SCRIPT, "aura-microvm",
            str(workspace), command]  # fmt: skip


def stdin_for(mark: str) -> str:
    """The run's standard input: its mark and nothing else."""
    if not MARK.fullmatch(mark):
        raise MicroVMError("A run needs a mark from new_mark().")
    return mark + "\n"


def outcome(code: int | None, stdout: str, stderr: str, mark: str, timed_out: bool = False,
            cancelled: bool = False) -> Outcome:
    """What a finished (or killed) run came to. An exit status alone says nothing: the command,
    `sbx` and the workspace copy can each produce 125, and `sbx` returns its own when the sandbox
    stops mid-run (143, measured). The wrapper's lines decide. Completed needs both its start line
    and its end line, with the status `sbx` itself returned; a start with no end, or one that
    disagrees, is interrupted. The wrapper's lines are taken out of what is returned."""
    lines = stderr.splitlines(keepends=True)
    mine = [line.strip() for line in lines if line.startswith(mark + ":")]
    shown = "".join(line for line in lines if not line.startswith(mark + ":"))
    if cancelled:
        return Outcome("cancelled", None, stdout, shown)
    if timed_out:
        return Outcome("timed_out", None, stdout, shown)
    if not mine:
        return Outcome("launch_failed", None, stdout, shown)
    if mine[0] == f"{mark}:setup-failed":
        return Outcome("setup_failed", None, stdout, shown)
    if mine[0] != f"{mark}:started":
        return Outcome("launch_failed", None, stdout, shown)
    ended = mine[-1].removeprefix(f"{mark}:exit:") if len(mine) == 2 and mine[-1].startswith(f"{mark}:exit:") else ""
    if ended.isdigit() and code is not None and int(ended) == code:
        return Outcome("completed", code, stdout, shown)
    return Outcome("interrupted", None, stdout, shown)


def sudo_denied(result: Outcome) -> bool:
    """Whether a run of SUDO_PROBE proves the plain profile can't become root: the run completed in
    the guest with exit 0, and sudo itself answered status 1 with its refusal to authorise. Anything
    else proves nothing and the sandbox is not ready: a probe that never reached the guest, and also
    a guest where sudo couldn't be invoked at all (status 127), which says nothing about what sudo
    would allow (Aura's sixth and seventh reviews)."""
    if result.kind != "completed" or result.exit_code != 0:
        return False
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) != 1 or not lines[0].startswith("aura-sudo:"):
        return False
    status, _, said = lines[0].removeprefix("aura-sudo:").partition(":")
    return status == "1" and SUDO_REFUSAL in said


def stop_argv(sbx: str, name: str) -> list[str]:
    """Stop it and keep its images and containers: the next exec starts it again in under a second."""
    return [sbx, "--no-input", "stop", _ours(name)]


def remove_argv(sbx: str, name: str) -> list[str]:
    return [sbx, "--no-input", "rm", "--force", _ours(name)]


def list_argv(sbx: str) -> list[str]:
    return [sbx, "--no-input", "ls", "--json"]


def policy_argv(sbx: str, name: str | None = None) -> list[str]:
    """The rules that apply to one sandbox, or the machine's own when no name is given, as JSON."""
    return [sbx, "--no-input", "policy", "ls", *([_ours(name)] if name is not None else []), "--json"]


def secrets_argv(sbx: str) -> list[str]:
    return [sbx, "--no-input", "secret", "ls", "--json"]


def not_signed_in(stdout: str, stderr: str) -> bool:
    """Whether `sbx` refused because its home isn't signed in. Measured 2026-12-11 on v0.55.0: `ls` and
    the policy commands say "not signed in to Docker" under a home whose keychain holds no sign-in;
    `secret ls` answers all the same."""
    return "not signed in" in (stdout + stderr).casefold()


def init_policy_argv(sbx: str) -> list[str]:
    """Set the namespace's preset to deny-all. Run once in Aura's own home (ticket S2): `sbx create`
    refuses until a preset is chosen (measured), and the user's own home is never touched."""
    return [sbx, "--no-input", "policy", "init", "deny-all"]


def daemon_restart_argv(sbx: str) -> list[str]:
    """Restart the daemon of the home it runs in. In Aura's home it serves nothing else, and it ends a
    create the daemon may still be working on (ticket S2; to be shown by the live release gate)."""
    return [sbx, "--no-input", "daemon", "restart"]


def _rows(listing: str) -> list[dict[str, str]]:
    try:
        rows = json.loads(listing)
    except ValueError as error:
        raise MicroVMError("The list of sandboxes couldn't be read.") from error
    if not isinstance(rows, list):
        raise MicroVMError("The list of sandboxes couldn't be read.")
    # Every row must be readable, the user's own sandboxes included: a row this can't read might be
    # one of Aura's, and dropping it would make "couldn't tell" look like "not there" (Aura's third review).
    if any(not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"] for row in rows):
        raise MicroVMError("The list of sandboxes holds a row that couldn't be read.")
    found = [row for row in rows if is_ours(row["name"])]
    for row in found:
        if not isinstance(row.get("id"), str) or not row["id"]:
            raise MicroVMError(f"The sandbox {row['name']} is listed without an id, so it can't be told from another.")
    return found


def ours(listing: str) -> dict[str, dict[str, str]]:
    """{name: {"id", "status"}} of the sandboxes with Aura's name shape in `sbx ls --json` output.
    An empty listing is `[]`. Anything else that isn't a list is an error: "none left" and "couldn't
    tell" must never look alike to the code that removes leftovers. So are two rows of one name and
    a row with no id: a stop or a removal needs one unambiguous sandbox (Aura's second review)."""
    rows = _rows(listing)
    names = [row["name"] for row in rows]
    if len(set(names)) != len(names):
        raise MicroVMError("Two sandboxes are listed under one name, so neither can be acted on by name.")
    return {row["name"]: {"id": row["id"], "status": str(row.get("status", ""))} for row in rows}


def owned(listing: str, name: str, sandbox_id: str) -> str | None:
    """The status of the sandbox Aura recorded as `name` with `sandbox_id`, or None when no sandbox
    of that name is listed (after a removal, that confirms it). A sandbox of that name with another
    id is not Aura's: someone made it, or made it again, and it is never stopped or removed."""
    if not sandbox_id:
        raise MicroVMError(f"No id is recorded for {name}, so it can't be acted on.")
    row = ours(listing).get(_ours(name))
    if row is None:
        return None
    if row["id"] != sandbox_id:
        raise MicroVMError(f"The sandbox {name} is listed with another id than the one Aura recorded.")
    return row["status"]


def require_offline(policy: str) -> None:
    """Raise unless the rules `sbx policy ls [NAME] --json` printed are exactly OFFLINE_RULES: the
    three defaults of the deny-all preset, each once, active and global, and no other rule of any
    type, scope or status. The same check serves the namespace and one sandbox's read-back: a
    sandbox with nothing scoped to it prints the same three. An answer that can't be read refuses.
    A scoped allow outlives a restart (measured), so the server asks before setup, before every run
    and while a sandbox runs."""
    unreadable = MicroVMError("The sandbox's network policy couldn't be read, so nothing runs in it.")
    try:
        answer = json.loads(policy)
    except ValueError as error:
        raise unreadable from error
    rules = answer.get("rules") if isinstance(answer, dict) else None
    if not isinstance(rules, list) or not rules:
        raise unreadable
    seen = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise unreadable
        kind, decision, resources = rule.get("resource_type"), rule.get("decision"), rule.get("resources")
        if (not isinstance(kind, str) or not isinstance(decision, str) or not isinstance(resources, list)
                or not all(isinstance(resource, str) for resource in resources)):
            raise unreadable
        form = (kind, decision, tuple(resources))
        if form not in OFFLINE_RULES or rule.get("status") != "active" or rule.get("scope") != "global":
            what = f"{decision} {kind} {', '.join(resources[:5])}".strip()
            where = rule.get("scope") if isinstance(rule.get("scope"), str) else "an unknown scope"
            raise MicroVMError(f"The policy holds a rule beyond the three offline defaults ({what}, {where}, "
                               f"{rule.get('status')}), so the sandbox isn't known to be offline.")
        seen.append(form)
    if sorted(seen) != sorted(OFFLINE_RULES):
        raise MicroVMError("The policy isn't exactly the three offline defaults (one is missing or repeated), so "
                           "the sandbox isn't known to be offline.")


def require_no_secrets(inventory: str) -> None:
    """Raise unless `sbx secret ls --json` shows nothing stored. `sbx` injects a stored secret into
    outbound requests of the sandboxes it applies to, and Aura's get none. Every field must be there
    and empty, of the type measured, and no other field may be there: nothing is taken for empty
    that isn't an empty list or a zero (Aura's third review)."""
    unreadable = MicroVMError("sbx's stored secrets couldn't be listed, so no sandbox is started.")
    try:
        answer = json.loads(inventory)
    except ValueError as error:
        raise unreadable from error
    if not isinstance(answer, dict) or set(answer) != set(SECRET_FIELDS):
        raise unreadable  # a missing field, or one this doesn't know, which may be a new kind of secret
    if any(type(answer[field]) is not kind for field, kind in SECRET_FIELDS.items()):
        raise unreadable  # null, a string, true: not the empty list or the zero that was measured
    if any(answer.values()):
        raise MicroVMError("sbx has a stored secret, which it would add to a sandbox's requests. Remove it with "
                           "`sbx secret rm`, or Aura starts no sandbox.")


def denies_by_default(policy: str) -> bool:
    """Whether the plain `sbx policy ls` table shows the machine's preset as default deny. A summary
    for a status line only: require_offline() is the check the server acts on."""
    return any("network:" in line and "deny when no rule decides" in line for line in policy.splitlines())


# ── S5: the pull window (docker-sandboxes-s5.md, ticket T1) ──────────────────────────────────────
# Measured on 2026-12-15 with sbx v0.55.0 (M1 to M6 in the spec). A Docker Hub pull needs exactly these
# three hosts (S0). The allow adds one sandbox-scoped rule per host, each with its own id, and the
# namespace's own listing shows them too (M1). Removing one under --no-input needs --force, or it exits 1
# and the rule stays (M2). The policy log is kept per sandbox name and outlives the sandbox (M4).
PULL_HOSTS = ("registry-1.docker.io", "auth.docker.io", "production.cloudfront.docker.com")
REGISTRY = "docker.io"
MAX_REFERENCE = 255
DIGEST = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
RULE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII)
_COMPONENT = re.compile(r"[a-z0-9]+(?:(?:\.|_|__|-+)[a-z0-9]+)*", re.ASCII)  # Docker's path component
_REFERENCE = re.compile(r"(?:docker\.io/)?(?P<path>[a-z0-9._/-]+?)"
                        r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})|@(?P<digest>sha256:[0-9a-f]{64}))", re.ASCII)
WINDOW_ACTIONS = ["net:connect:tcp"]  # what each measured rule allowed: TCP connections, nothing else


@dataclass(frozen=True)
class ImageRef:
    """One Docker Hub image: `repository` with its namespace (`library/` for a one-part name), and
    either the `tag` Neo asked by or the `digest` he gave. Only a digest is ever pulled."""
    repository: str
    tag: str | None
    digest: str | None

    @property
    def shown(self) -> str:
        """What the card shows, and what reads back as the same reference."""
        return f"{REGISTRY}/{self.repository}" + (f":{self.tag}" if self.tag is not None else f"@{self.digest}")

    @property
    def tagged(self) -> str | None:
        """The name Neo asked by, which the pulled image is given so his command can run it by that
        name; None for a request by digest."""
        return f"{REGISTRY}/{self.repository}:{self.tag}" if self.tag is not None else None

    def pinned(self, digest: str | None = None) -> str:
        """The reference the server pulls: by digest, never by tag. A request that named a digest is
        pulled at that digest alone; a tag needs the digest the user allowed."""
        if self.digest is not None:
            if digest is not None and digest != self.digest:
                raise MicroVMError("The digest isn't the one the request named, so nothing is pulled.")
            return f"{REGISTRY}/{self.repository}@{self.digest}"
        if digest is None or not DIGEST.fullmatch(digest):
            raise MicroVMError("An image is pulled only by a sha256 digest.")
        return f"{REGISTRY}/{self.repository}@{digest}"


def image_reference(text: str) -> ImageRef:
    """Read a Docker Hub reference: an optional `docker.io/`, a repository in Docker's grammar, then
    `:tag` or `@sha256:` and 64 hex digits, all ASCII and at most 255 characters. Another registry's host
    (a first part with a dot or a colon, or `localhost`), a name with neither tag nor digest, and anything
    with a character the card couldn't show plainly is refused before any card (the Egress Gatekeeper's rule)."""
    refused = MicroVMError("The image must be a Docker Hub reference with a tag or a sha256 digest, such as "
                           "postgres:16, in plain ASCII.")
    if not isinstance(text, str) or not text or len(text) > MAX_REFERENCE:
        raise refused
    match = _REFERENCE.fullmatch(text)
    if match is None:
        raise refused
    parts = match["path"].split("/")
    if not all(_COMPONENT.fullmatch(part) for part in parts):
        raise refused
    if len(parts) > 1 and ("." in parts[0] or parts[0] == "localhost"):
        raise MicroVMError(f"Only Docker Hub ({REGISTRY}) images can be pulled.")  # none of his text: unmasked here
    repository = "/".join(parts if len(parts) > 1 else ["library", *parts])
    return ImageRef(repository, match["tag"], match["digest"])


def pull_window_argv(sbx: str, name: str) -> list[str]:
    """Open the window: one allow for the three hosts, scoped to this sandbox (three rules, M1)."""
    return [sbx, "--no-input", "policy", "allow", "network", "--sandbox", _ours(name), ",".join(PULL_HOSTS)]


def close_window_argv(sbx: str, name: str, rule_id: str) -> list[str]:
    """Remove one of the window's rules by the id the read-back proved. --force: under --no-input the
    removal otherwise asks, fails and leaves the rule (M2)."""
    if not isinstance(rule_id, str) or not RULE_ID.fullmatch(rule_id):
        raise MicroVMError("A window rule is removed only by the id its read-back showed.")
    return [sbx, "--no-input", "policy", "rm", "network", "--sandbox", _ours(name), "--id", rule_id, "--force"]


def policy_log_argv(sbx: str, name: str) -> list[str]:
    return [sbx, "--no-input", "policy", "log", _ours(name), "--json", "--limit", "0"]


def pull_argv(sbx: str, name: str, ref: ImageRef, digest: str | None) -> list[str]:
    """The server's own pull, never an agent's text: on the elevated profile (no -u, so the kit's docker
    group stays), by digest. Docker checks what it pulls against the digest."""
    return [sbx, "--no-input", "exec", _ours(name), "--", "docker", "pull", ref.pinned(digest)]


def tag_argv(sbx: str, name: str, ref: ImageRef, digest: str | None) -> list[str]:
    """After the window is closed: the pulled image also gets the name Neo asked by (`ref.tagged`),
    local to the sandbox's own Docker, so `docker run postgres:16` finds it without the network."""
    if ref.tagged is None:
        raise MicroVMError("An image requested by digest has no tag to give it.")
    return [sbx, "--no-input", "exec", _ours(name), "--", "docker", "tag", ref.pinned(digest), ref.tagged]


def require_pull_window(policy: str, name: str) -> dict[str, str]:
    """The window's three rule ids by host, or raise. The rules `sbx policy ls [NAME] --json` printed must
    be exactly the three offline defaults (each once, active, global) and exactly three more: allow,
    network, TCP, active, scoped to this sandbox alone, one Docker Hub host each, together the three, each
    with its own id. Both reads during the window take this check: the namespace's listing shows a
    sandbox's scoped rules too (M1). Anything else, or an answer that can't be read, isn't a window."""
    sandbox = _ours(name)
    unreadable = MicroVMError("The sandbox's network policy couldn't be read, so no window is proved.")
    try:
        answer = json.loads(policy)
    except ValueError as error:
        raise unreadable from error
    rules = answer.get("rules") if isinstance(answer, dict) else None
    if not isinstance(rules, list) or not rules:
        raise unreadable
    defaults, window = [], {}
    for rule in rules:
        if not isinstance(rule, dict):
            raise unreadable
        kind, decision, resources = rule.get("resource_type"), rule.get("decision"), rule.get("resources")
        if (not isinstance(kind, str) or not isinstance(decision, str) or not isinstance(resources, list)
                or not all(isinstance(resource, str) for resource in resources)):
            raise unreadable
        form = (kind, decision, tuple(resources))
        if form in OFFLINE_RULES and rule.get("status") == "active" and rule.get("scope") == "global":
            defaults.append(form)
            continue
        host = resources[0] if len(resources) == 1 else None
        rule_id = rule.get("id")
        if (kind != "network" or decision != "allow" or rule.get("status") != "active" or host not in PULL_HOSTS
                or rule.get("scope") != f"sandbox:{sandbox}" or rule.get("applies_to") != f"sandbox:{sandbox}"
                or rule.get("sandbox_id") != sandbox or rule.get("actions") != WINDOW_ACTIONS
                or not isinstance(rule_id, str) or not RULE_ID.fullmatch(rule_id)):
            what = f"{decision} {kind} {', '.join(resources[:5])}".strip()
            raise MicroVMError(f"The policy holds a rule that isn't the pull window's ({what}, {rule.get('scope')}, "
                               f"{rule.get('status')}), so the window isn't proved.")
        if host in window:
            raise MicroVMError(f"The window holds two rules for {host}, so it isn't proved.")
        window[host] = rule_id
    if sorted(defaults) != sorted(OFFLINE_RULES):
        raise MicroVMError("The policy isn't the three offline defaults beside the window (one is missing or "
                           "repeated), so the window isn't proved.")
    if set(window) != set(PULL_HOSTS) or len(set(window.values())) != len(PULL_HOSTS):
        raise MicroVMError("The window isn't exactly three rules, one per Docker Hub host, each with its own id.")
    return {host: window[host] for host in PULL_HOSTS}


def policy_log_counts(log: str, name: str) -> dict[tuple[str, str], int]:
    """`sbx policy log NAME --json --limit 0` as counts per (allowed or blocked, host with port). An
    empty or absent list counts nothing; an entry of another sandbox, or one that can't be read, refuses."""
    sandbox = _ours(name)
    unreadable = MicroVMError("The sandbox's policy log couldn't be read.")
    try:
        answer = json.loads(log)
    except ValueError as error:
        raise unreadable from error
    if not isinstance(answer, dict):
        raise unreadable
    counts: dict[tuple[str, str], int] = {}
    for kind in ("allowed", "blocked"):
        entries = answer.get(kind)
        if entries is None:
            continue
        if not isinstance(entries, list):
            raise unreadable
        for entry in entries:
            if not isinstance(entry, dict):
                raise unreadable
            host, count = entry.get("host"), entry.get("count")
            if (not isinstance(host, str) or not host or type(count) is not int or count < 0
                    or entry.get("sandbox_id") != sandbox):
                raise unreadable
            counts[(kind, host)] = counts.get((kind, host), 0) + count
    return counts


def policy_log_difference(before: dict[tuple[str, str], int] | None,
                          after: dict[tuple[str, str], int]) -> dict[str, Any]:
    """What one window added to the log (Aura's condition 2 on S5): the counts gained since the baseline,
    per host. With no baseline, or a log that went backwards, the record is the whole log, labelled
    cumulative, since the log is kept per sandbox name and outlives the sandbox (M4)."""
    gained = None
    if before is not None and all(after.get(key, -1) >= count for key, count in before.items()):
        gained = {key: count - before.get(key, 0) for key, count in after.items()}
    shown = gained if gained is not None else after
    record: dict[str, Any] = {"cumulative": gained is None, "allowed": {}, "blocked": {}}
    for (kind, host), count in sorted(shown.items()):
        if count > 0:
            record[kind][host] = count
    return record
