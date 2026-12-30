"""Code_Interpreter_Tool: Python in a fresh, locked-down Docker container for every run.

No network, read-only root filesystem, unprivileged user, CPU/memory/process limits, the vault
mounted read-only at /vault, and a hard wall-clock timeout. The container is force-removed in a
`finally` block, so a timeout, crash or Ctrl-C can never leave one running.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import posixpath
import re
import shutil
import subprocess
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool, tool

from aura import lineage, personal_data, private_places, sandbox_inputs
from aura.audit import AuditLog
from aura.holds import EMPTY, REFUSAL, HoldStore
from aura.sandbox_inputs import InputRefused, Staged
from aura.tools.vault import BUILD_OUTPUT, SOURCE_MIRROR

log = logging.getLogger(__name__)

DEFAULT_IMAGE = "aura-sandbox:1"
# Built from stdin (no build context), so the image can be built from wherever Aura runs.
DOCKERFILE = """\
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.5.5 pandas==3.1.1
"""
OUTPUT_LIMIT = 8_000
DOCKER_CANDIDATES = ("~/.docker/bin/docker", "/usr/local/bin/docker", "/opt/homebrew/bin/docker")
AURA_CONTAINER_PREFIXES = ("aura-run-", "aura-dev-", "aura-hol-")
AURA_NETWORK = "aura-dev"


INSPECT_TIMEOUT = 60  # seconds for `docker image inspect`
BUILD_TIMEOUT = 900  # seconds for one `docker build`

class SandboxUnavailable(Exception):
    """Docker is missing, not running, or the image can't be prepared."""


# The images Aura builds for itself: each repository, and the shape of the tags Aura gives it, with the
# part that carries the version (`v`). Skill test images (aura-deps:) are the Workshop's. A tag of
# another shape (one the user made) is never removed.
AURA_BUILT_IMAGES = {
    "aura-sandbox": re.compile(r"(?P<v>\d+)"),
    "aura-dev": re.compile(r"codex-(?P<v>\d+(?:\.\d+)*-claude-\d+(?:\.\d+)*)(?:-[\w.]+)?"),
    "aura-web": re.compile(r"firecrawl-local-(?P<v>\d+(?:\.\d+)*)(?:-[\w.]+)?"),
}
RETIRE_AFTER = timedelta(days=7)  # a same-version tag younger than this may belong to another Aura build


def _version(match: re.Match[str]) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", match["v"]))


def inspect_image(docker: str, tag: str) -> subprocess.CompletedProcess[str]:
    """`docker image inspect`, bounded: a hung Docker must not hold a test image's lock for every Aura
    process, nor block each use of an image that is checked on every use."""
    try:
        return subprocess.run([docker, "image", "inspect", tag], capture_output=True, text=True,
                              timeout=INSPECT_TIMEOUT, check=False)  # fmt: skip
    except subprocess.TimeoutExpired as e:
        raise SandboxUnavailable("Docker didn't answer within a minute. Restart Docker Desktop and try again.") from e


def retire_old_images(docker: str, keep: str, audit: AuditLog | None = None, now: datetime | None = None) -> list[str]:
    """After Aura builds `keep`, remove that image's older versions (the user, 2026-12-12: the drive is
    nearly full): other tags of the same repository, in Aura's own tag shape, whose version is lower
    than `keep`'s; one with the same version (another revision) only once it is over a week old. A
    newer version is never removed, so an older checkout can't delete the image a newer one uses.
    Never `keep`, never another image, and Docker's global prune is never run. Best effort: an image
    in use, or Docker being down, leaves it for the next build. Returns the tags removed."""
    repository, _, tag = keep.partition(":")
    shape = AURA_BUILT_IMAGES.get(repository)
    kept = shape.fullmatch(tag) if shape is not None else None
    if kept is None:
        return []
    cutoff = (now or datetime.now(UTC)) - RETIRE_AFTER
    removed: list[str] = []
    try:
        listed = subprocess.run([docker, "image", "ls", repository, "--format", "{{.Tag}}\t{{.CreatedAt}}"],
                                capture_output=True, text=True, timeout=30, check=False)  # fmt: skip
        for line in listed.stdout.splitlines():
            old, _, created = line.partition("\t")
            match = shape.fullmatch(old)
            if old == tag or match is None or _version(match) > _version(kept):
                continue
            if _version(match) == _version(kept):
                try:
                    made = datetime.strptime(" ".join(created.split()[:3]), "%Y-%m-%d %H:%M:%S %z")
                except ValueError:
                    continue  # an age it can't read: kept
                if made > cutoff:
                    continue
            gone = subprocess.run([docker, "image", "rm", f"{repository}:{old}"], capture_output=True, timeout=60,
                                  check=False)  # fmt: skip
            if gone.returncode == 0:
                removed.append(f"{repository}:{old}")
    except (OSError, subprocess.SubprocessError):
        return removed
    if removed and audit is not None:
        audit.record("docker_images_retired", kept=keep, removed=removed)
    return removed


def cleanup_aura_docker(audit: AuditLog | None = None) -> bool:
    """Stop only Docker resources that Aura owns when its server exits. True when none is left: every
    one was removed, or there is no Docker to have run any. (Security T5-6 asks this at start, before
    a stop from before a crash is called confirmed.)

    This is namespace-scoped: it never runs Docker's global prune commands and never stops
    containers belonging to another app. Images remain cached because they are inert and needed
    for the next approved sandbox run; Aura's short-lived containers and internal network go away.
    """
    try:
        docker = find_docker()
        listed = subprocess.run([docker, "ps", "-a", "--format", "{{.ID}} {{.Names}}"],
                                capture_output=True, text=True, timeout=15)
        if listed.returncode != 0:
            return False
        owned = []
        for line in listed.stdout.splitlines():
            parts = line.split(maxsplit=1)
            if len(parts) == 2 and parts[1].startswith(AURA_CONTAINER_PREFIXES):
                owned.append(parts[0])
        removed = [subprocess.run([docker, "rm", "-f", container], capture_output=True, timeout=30).returncode == 0
                   for container in owned]
        # The Developer's internal network has no user data or volumes and is recreated on demand.
        subprocess.run([docker, "network", "rm", AURA_NETWORK], capture_output=True, timeout=30)
        if audit is not None:
            audit.record("docker_cleanup", containers=len(owned), network=AURA_NETWORK)
        return all(removed)
    except SandboxUnavailable:
        return True  # no Docker here: nothing of Aura's can be running in it
    except (OSError, subprocess.SubprocessError):
        # Shutdown must never block Aura from quitting. The next server exit retries this cleanup.
        return False


@dataclass(frozen=True)
class RunResult:
    stdout: str
    stderr: str
    exit_code: int | None  # None when timed out
    timed_out: bool
    seconds: float
    container: str


def rootless(docker: str, env: dict[str, str] | None = None) -> bool:
    """Whether the Docker daemon this `docker` reaches now runs without root (rootless Docker, as on
    the Windows PC's distro).

    There the container's root is the user the daemon runs as, and every other id in a container is
    one of that user's spare ids, which owns nothing on the host: a container started as the server's
    own uid can't write a folder the server owns. Asked of the daemon before each container, never
    remembered: the CLI chooses its daemon at every call (its context can change under a running
    server), and a daemon run by root must never be handed a container to run as root (security
    review, 2026-12-30). `env` is the environment the container itself is started with (none: the
    server's own): the CLI picks its daemon from DOCKER_HOST and DOCKER_CONTEXT, so a question asked
    with another environment could be answered by another daemon than the one that runs the container
    (code review, 2026-12-30). Anything but the daemon's own list naming it is a no."""
    try:
        info = subprocess.run([docker, "info", "--format", "{{json .SecurityOptions}}"], capture_output=True, text=True,
                              timeout=15, check=False, env=env)
        if getattr(info, "returncode", 1) != 0:
            return False
        options = json.loads(info.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return False
    return isinstance(options, list) and any(
        isinstance(option, str) and (option == "name=rootless" or option.startswith("name=rootless,")) for option in options)


def find_docker() -> str:
    for c in (shutil.which("docker"), *DOCKER_CANDIDATES):
        if c and Path(c).expanduser().exists():
            return str(Path(c).expanduser())
    raise SandboxUnavailable("Docker isn't installed.")


# Docker 29 says "failed to connect to the docker API" when its socket is missing (Docker Desktop is closed).
DAEMON_DOWN = ("cannot connect to the docker daemon", "failed to connect to the docker api", "error during connect")


def _daemon_down(stderr: str) -> bool:
    said = stderr.lower()
    return any(words in said for words in DAEMON_DOWN)


class Sandbox:
    def __init__(self, image: str, vault_dir: Path, timeout: float, audit: AuditLog):
        self.image = image
        self.vault_dir = vault_dir.expanduser().resolve()
        self.holds: HoldStore | None = None
        self.timeout = timeout
        self.audit = audit
        # T3: what each run_python approval card showed, by the call (its code and its files list): the
        # digest of the files' manifest. Used once; lost at a restart, which voids the approval.
        self.shown: dict[str, str] = {}

    def command(
        self, docker: str, name: str, image: str | None = None,
        mounts: tuple[tuple[Path, str], ...] = (), pull_never: bool = False, private: bool = False,
        staged: bool = False,
    ) -> list[str]:
        """The Vault itself is never mounted (T3). A /vault mount is a copy: `staged` says it came from
        sandbox_inputs, which applied the holds file by file; any other copy is refused while a hold is active."""
        extra: list[str] = []
        # Aura's F2 (2026-12-22): the rule is kept here, not by each caller. The Vault, a folder in it or
        # a folder that holds it is never a mount source, at any target, hold or no hold. `staged` counts
        # only for a folder this process's staging made.
        def folded(path: Path) -> str:  # as holds._key reads a path: the Mac's disk ignores case and composition
            return unicodedata.normalize("NFD", str(Path(path).resolve())).casefold().rstrip("/") + "/"

        def holds_folder(outer: Path, inner: Path) -> bool:
            """Is `inner` the folder `outer` or inside it, going by the folders themselves? A second name
            for the same folder (a macOS firmlink such as /System/Volumes/Data/Users) has another spelling
            that resolve() doesn't undo (Aura's review 2)."""
            try:
                target = os.stat(outer)
            except OSError:
                return False
            for step in (inner, *inner.parents):
                try:
                    if os.path.samestat(os.stat(step), target):
                        return True
                except OSError:
                    continue
            return False

        vault = folded(self.vault_dir)
        for source, _ in mounts:
            real = folded(Path(source))
            resolved = Path(source).resolve()
            if (real.startswith(vault) or vault.startswith(real)
                    or holds_folder(self.vault_dir, resolved) or holds_folder(resolved, self.vault_dir)):
                raise SandboxUnavailable("The Vault itself is never mounted into a sandbox.")
        # The target as the container will see it: "/vault/" and "//vault" are /vault too.
        mounts = self._targets(mounts)
        at_vault = [source for source, dest in mounts if dest == "/vault" or dest.startswith("/vault/")]
        if staged and not all(sandbox_inputs.is_staged(Path(source)) for source in at_vault):
            raise SandboxUnavailable("That /vault folder didn't come from the staging of named inputs.")
        if not staged and at_vault and (self.holds is None or self.holds.snapshot().restricted):
            raise SandboxUnavailable(REFUSAL)  # F3: no hold store is never "no holds"
        for source, target in mounts:  # always read-only
            extra += ["--mount", f"type=bind,source={source},target={target},readonly"]
        shown = next((source for source, target in mounts if target == "/vault"), None)
        if shown is not None and (Path(shown) / private_places.MOMENTS).is_dir():
            extra += ["--tmpfs", f"/vault/{private_places.MOMENTS}:ro,size=4k"]
        if shown is not None and not private:  # saved chats and plan copies: an empty folder in their place (private_places)
            for place in private_places.PLACES:
                if (Path(shown) / place).is_dir():
                    extra += ["--tmpfs", f"/vault/{place}:ro,size=4k"]
        return [
            docker, "run", "--rm", "-i", "--name", name,
            "--network", "none",                              # no internet, no LAN
            "--read-only", "--tmpfs", "/tmp:rw,size=64m,mode=1777",  # scratch space only
            "--memory", "512m", "--memory-swap", "512m",      # no swap beyond the cap
            "--cpus", "1", "--pids-limit", "64",
            "--ulimit", "nofile=256:256",                        # prevent descriptor exhaustion
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", "65534:65534",                          # nobody
            "--workdir", "/tmp", "--env", "HOME=/tmp",
            *extra,
            *(["--pull", "never"] if pull_never else []),     # an image named by ID is never fetched (R13)
            image or self.image, "python", "-I", "-",         # code arrives on stdin
        ]  # fmt: skip

    @staticmethod
    def _targets(mounts: tuple[tuple[Path, str], ...]) -> tuple[tuple[Path, str], ...]:
        """Each mount with its target as the container will see it ("/vault/" and "//vault" are /vault).
        A comma in a source or target would add a mount option of the caller's choosing: refused."""
        if any("," in str(source) or "," in str(dest) for source, dest in mounts):
            raise SandboxUnavailable("A mount path can't hold a comma.")
        return tuple((source, posixpath.normpath("/" + str(dest).lstrip("/"))) for source, dest in mounts)

    def ensure_image(self, docker: str, on_status: Callable[[str], None] = lambda _: None) -> None:
        # Checked on every call, never remembered (Aura's condition, 2026-12-12): another checkout's
        # build can retire this image while Aura runs, and the next run must rebuild it, not fail.
        probe = self._inspect(docker, self.image)
        if _daemon_down(probe.stderr):
            raise SandboxUnavailable("Docker isn't running. Start Docker Desktop and try again.")
        if probe.returncode != 0:
            if self.image != DEFAULT_IMAGE:
                raise SandboxUnavailable(f"Sandbox image '{self.image}' not found.")
            on_status("Preparing the sandbox image (one-time, about a minute)...")
            build = subprocess.run(
                [docker, "build", "-t", self.image, "-"],
                input=DOCKERFILE, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
            )
            if build.returncode != 0:
                raise SandboxUnavailable(f"Couldn't build the sandbox image: {build.stderr[-500:]}")
            self.audit.record("sandbox_image_built", image=self.image)
            retire_old_images(docker, self.image, self.audit)

    @staticmethod
    def _inspect(docker: str, tag: str) -> subprocess.CompletedProcess[str]:
        return inspect_image(docker, tag)

    def _never_started(self, docker: str, result: RunResult) -> bool:
        """Was Docker down, so that `docker run` started nothing? It exits 125 then, and 1 since Docker 29. A
        program's own failure is 1 too, and it may print the same words, so then Docker is asked as well."""
        if result.exit_code not in (1, 125) or not _daemon_down(result.stderr):
            return False
        if result.exit_code == 125:
            return True
        try:
            return _daemon_down(self._inspect(docker, self.image).stderr)
        except (OSError, SandboxUnavailable):
            return True  # it doesn't answer at all

    def image_id(self, tag: str) -> str:
        """The image's immutable ID (sha256:...), or "" when there is no such image (R13: an approval
        binds the image by ID, and each container run compares the tag's ID with it)."""
        probe = self._inspect(find_docker(), tag)
        if _daemon_down(probe.stderr):
            raise SandboxUnavailable("Docker isn't running. Start Docker Desktop and try again.")
        if probe.returncode != 0:
            return ""
        try:
            found = json.loads(probe.stdout)[0]["Id"]
        except (ValueError, IndexError, KeyError, TypeError):
            return ""
        return found if isinstance(found, str) and found.startswith("sha256:") else ""

    def image_exists(self, tag: str) -> bool:
        probe = self._inspect(find_docker(), tag)
        if _daemon_down(probe.stderr):
            raise SandboxUnavailable("Docker isn't running. Start Docker Desktop and try again.")
        return probe.returncode == 0

    def build_image(self, tag: str, dockerfile: str, on_status: Callable[[str], None] = lambda _: None) -> None:
        """Build an image from a Dockerfile given as text (no build context)."""
        docker = find_docker()
        self.ensure_image(docker, on_status)  # skill images build on top of the base sandbox
        on_status(f"Building {tag}...")
        build = subprocess.run([docker, "build", "-t", tag, "-"], input=dockerfile,
                               capture_output=True, text=True, timeout=BUILD_TIMEOUT)  # fmt: skip
        if build.returncode != 0:
            raise SandboxUnavailable(f"couldn't build {tag}: {build.stderr[-600:]}")

    def remove_image(self, tag: str) -> bool:
        """Best effort: delete one orphaned Aura-owned image, never a user image. True when it is gone
        (or was never there); False when Docker couldn't remove it, so the caller can try again later.

        Docker Desktop itself remains under the user's control.  The Workshop calls this only
        after checking that no approved skill still references the image.
        """
        if not (tag.startswith("aura-skill-") or tag.startswith("aura-deps:")):
            return True  # not Aura's: nothing to do
        try:
            done = subprocess.run([find_docker(), "image", "rm", tag], capture_output=True, text=True, timeout=60,
                                  check=False)  # fmt: skip
        except (OSError, subprocess.SubprocessError, SandboxUnavailable):
            return False  # Docker is down: the image is unused and harmless; the next start tries again
        return done.returncode == 0 or "No such image" in done.stderr

    def run(
        self, code: str, on_status: Callable[[str], None] = lambda _: None, image: str | None = None,
        mounts: tuple[tuple[Path, str], ...] = (), pull_never: bool = False, private: bool = False,
        staged: bool = False, logged: str | None = None,
    ) -> RunResult:
        # `logged`: what the audit keeps in place of the code, for a run whose code holds what must not be
        # recorded (a skill's host-filled inputs: packet 15). The container is handed `code` either way.
        docker = find_docker()
        if image is None:
            self.ensure_image(docker, on_status)
        name = f"aura-run-{uuid.uuid4().hex[:12]}"
        command = self.command(docker, name, image, mounts, pull_never, private, staged)
        self.audit.record("container_started", container=name, kind="sandbox", image=image or self.image,
                          vault="read-only" if any(t == "/vault" or t.startswith("/vault/")
                                                   for _, t in self._targets(mounts)) else "none",
                          **container_limits(command))  # fmt: skip
        start = time.monotonic()
        result: RunResult | None = None
        try:
            proc = subprocess.run(
                command,
                input=code, capture_output=True, text=True, errors="replace",
                timeout=self.timeout,
            )
            result = RunResult(
                proc.stdout, proc.stderr, proc.returncode, False, time.monotonic() - start, name
            )
        except subprocess.TimeoutExpired as e:
            result = RunResult(
                _text(e.stdout), _text(e.stderr), None, True, time.monotonic() - start, name
            )
        finally:
            # Always force-remove: kills the container if it is still running (timeout, Ctrl-C,
            # crash) and is a harmless no-op when --rm already cleaned it up.
            try:
                subprocess.run([docker, "rm", "-f", name], capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError) as e:
                self.audit.record("sandbox_cleanup_failed", container=name, error=str(e))
            # Every run ends in the log, even one interrupted or crashed (result is None then).
            # With Docker down no container ever ran: say so.
            never_started = result is not None and self._never_started(docker, result)
            self.audit.record("container_finished", container=name, kind="sandbox",
                              exit_code=result.exit_code if result else None,
                              timed_out=bool(result and result.timed_out), interrupted=result is None,
                              never_started=never_started,
                              seconds=round(result.seconds if result else time.monotonic() - start, 2))  # fmt: skip
        if never_started:
            raise SandboxUnavailable("Docker isn't running. Start Docker Desktop and try again.")
        self.audit.record(
            "code_run", container=name, exit_code=result.exit_code, timed_out=result.timed_out,
            seconds=round(result.seconds, 2), code=(code if logged is None else logged)[:2000],
        )
        return result


def container_limits(argv: list[str]) -> dict[str, str]:
    """What a `docker run` allows, read from the command itself (so the Observer's record can't
    disagree with what ran): network, memory, CPUs, processes."""
    flags = {"--network": "network", "--memory": "memory", "--cpus": "cpus", "--pids-limit": "processes"}
    return {key: argv[argv.index(flag) + 1] for flag, key in flags.items() if flag in argv[:-1]}


def call_key(code: str, files: list[str]) -> str:
    return hashlib.sha256(json.dumps([code, files]).encode()).hexdigest()


def named_files(files: object) -> list[str]:
    """run_python's `files` argument as a list of strings (a model may send one string, or nothing)."""
    if files is None:
        return []
    if isinstance(files, str):
        return [files] if files.strip() else []
    return [item if isinstance(item, str) else str(item) for item in files] if isinstance(files, list | tuple) else [str(files)]


def describe_run(code: str, timeout: float, preview_lines: int = 8, files: object = None,
                 sandbox: Sandbox | None = None, bind: bool = True) -> str:
    """Approval-card text for a code run: the sandbox it runs in, the Vault files it is given, and the
    code. The files come first, so a card cut short (Slack) still names them. With `sandbox` and `bind`,
    the files are resolved now and the approval is bound to that manifest: run_python refuses if the
    list, a file's version or a folder's members differ when it runs (T3). `bind` is False when the
    card is described again as it is answered: the approval stays bound to what the card showed."""
    lines = code.strip().splitlines() or ["(empty)"]
    shown = [f"    │ {line[:100]}" for line in lines[:preview_lines]]
    if len(lines) > preview_lines:
        shown.append(f"    │ ... ({len(lines) - preview_lines} more lines)")
    head = f"run Python in the sandbox (no internet, only the files listed, {timeout:.0f}-second limit):"
    wanted = named_files(files)
    if not wanted:
        return "\n".join([head, "no Vault files: /vault is empty for this run", *shown])
    listed = [f"    · {entry[:100]!r}" for entry in wanted[:sandbox_inputs.MAX_ENTRIES]]  # repr: no line of its own
    if sandbox is not None and bind:
        sandbox.shown.pop(call_key(code, wanted), None)
        try:
            with vault_mount(sandbox, wanted, private=private_places.named({"code": code, "files": wanted})) as staged:
                pass
        except (InputRefused, OSError) as e:
            why = str(e) if isinstance(e, InputRefused) else "the files couldn't be made ready"
            return "\n".join([head, "Vault files asked for (read-only, at /vault):", *listed,
                              f"These can't be supplied, so the run will be refused: {why}", *shown])
        while len(sandbox.shown) >= 64:  # cards never answered
            sandbox.shown.pop(next(iter(sandbox.shown)))
        sandbox.shown[call_key(code, wanted)] = staged.digest
        listed = []
        for entry in wanted:  # every entry (stage refuses more than MAX_ENTRIES)
            rel = "/".join(sandbox_inputs._parts(entry))
            inside = sum(1 for path in staged.manifest if path.startswith(rel + "/"))
            listed.append(f"    · {rel}" if rel in staged.manifest else f"    · {rel}/ ({inside} file{'' if inside == 1 else 's'})")
        if staged.left_out:
            listed.append(f"    ({staged.left_out} item{'' if staged.left_out == 1 else 's'} in these folders can't be supplied and are left out)")
    return "\n".join([head, "Vault files it can read (read-only copies, at /vault):", *listed, *shown])


def _text(b: bytes | str | None) -> str:
    if b is None:
        return ""
    return b if isinstance(b, str) else b.decode("utf-8", errors="replace")


def format_result(r: RunResult, timeout: float) -> str:
    out, err = r.stdout.strip(), r.stderr.strip()
    if r.timed_out:
        head = f"Timed out after {timeout:.0f}s; the sandbox was stopped."
    else:
        head = f"Exit code {r.exit_code} ({r.seconds:.1f}s)."
        if r.exit_code == 137:
            head += " The process was killed, most likely for exceeding the 512 MB memory limit."
    body = ""
    if out:
        body += f"\nstdout:\n{out}"
    if err:
        body += f"\nstderr:\n{err}"
    if not body and not r.timed_out:
        body = "\n(no output; use print() to show results)"
    text = head + body
    if len(text) > OUTPUT_LIMIT:
        text = text[:OUTPUT_LIMIT] + f"\n[output truncated at {OUTPUT_LIMIT} characters]"
    return text


@contextmanager
def vault_mount(sandbox: Any, files: Any = (), *, private: bool = False, missing_ok: bool = False,
                shallow: Any = ()) -> Iterator[Staged]:
    """The /vault of one run (T3): a fresh private folder holding copies of the named Vault files and
    folders only, removed after the run. Nothing named gives an empty folder; the Vault itself is never
    mounted. The active holds apply to every file, and for work Neo asked for its personal files are
    left out (2026-12-04), as are build output and the source mirror (F4). Raises InputRefused when a
    named input can't be supplied: the run then never starts."""
    holds = getattr(sandbox, "holds", None)
    files, shallow = list(files), list(shallow)
    if holds is None and (files or shallow):  # Aura's F3: no hold store is never "no holds"
        raise SandboxUnavailable("Holds aren't connected to this sandbox, so no Vault file can be supplied.")
    neo = personal_data.for_neo()
    try:
        staged = sandbox_inputs.stage(
            sandbox.vault_dir, files, policy=holds.snapshot() if holds else EMPTY, screen=neo, private=private,
            missing_ok=missing_ok, shallow=shallow, skip_dirs=BUILD_OUTPUT | {SOURCE_MIRROR} if neo else frozenset())
    except OSError as e:  # before the yield: the run never starts (Aura, 2026-12-13)
        # The Vault folder itself can't be opened as a plain folder, for example it was replaced by a link
        # after Aura started (T6). That may be tampering: on the record, without the paths.
        reason = f"the Vault couldn't be copied safely ({e.strerror or type(e).__name__})"
        if sandbox.audit is not None:
            try:
                sandbox.audit.record("vault_copy_refused", reason=reason, actor="neo" if neo else "aura")
            except OSError as failed:  # a full drive: the same refusal, never an error out of the tool (Aura)
                # No traceback: it would name the paths the audit entry leaves out (code review).
                log.warning("couldn't record the refused Vault copy (%s): %s", failed.strerror or "error", reason)
        raise OSError(e.errno, reason) from None
    except InputRefused as refused:
        if neo and sandbox.audit is not None and "personal data" in str(refused):
            try:
                sandbox.audit.record("personal_data_refused", path="a file named for /vault",
                                     reason="refused to the sandbox", actor="neo")
            except OSError as failed:  # a full drive: the same refusal, never an error out of the tool (Aura)
                log.warning("couldn't record the refused input (%s)", failed.strerror or "error")
        raise
    try:
        # T4: what this run is given, on record for the conversation or job it belongs to, before it starts.
        records, who = getattr(holds, "lineage", None), lineage.current()
        if records is not None and who is not None and staged.manifest:
            records.read_many(who, [(sandbox.vault_dir / rel, digest) for rel, digest in staged.manifest.items()])
        elif records is not None and staged.manifest:
            lineage.attribute("staged input")  # raises for nobody's work during a run: nothing is mounted
        if neo and staged.left_out and sandbox.audit is not None:
            sandbox.audit.record("personal_data_refused", path=f"{staged.left_out} item(s) in /vault",
                                 reason="left out of the sandbox copy", actor="neo")
        yield staged
    finally:
        staged.remove()


READ_HINT = ("\nA file is at /vault only when this call names it: pass files=[...] with Vault-relative files or "
             "folders (for example files=['notes/plan.md'], then open('/vault/notes/plan.md')).")


def sandbox_tools(sandbox: Sandbox, emit_status: Callable[[str], None]) -> list[BaseTool]:
    @tool
    def run_python(code: str, files: list[str] | None = None) -> str:
        """Run Python 3.12 code in an isolated sandbox and return its output; use print() to show
        results. numpy and pandas are installed. The code sees only the Vault files this call names in
        `files`: Vault-relative files or folders, copied read-only to the same path under /vault
        (e.g. files=['budget.csv'], then pd.read_csv('/vault/budget.csv')). With no `files`, /vault
        is empty. The whole Vault can't be named. No internet; nothing persists between runs;
        30-second limit. Saved chats and plan copies are supplied only when `files` names their
        folder (Chats, _scratch/Plans)."""
        wanted = named_files(files)
        try:
            with vault_mount(sandbox, wanted, private=private_places.named({"code": code, "files": wanted})) as staged:
                # The user's OK was for the files the card showed: this list, these versions (T3).
                if wanted and sandbox.shown.pop(call_key(code, wanted), None) != staged.digest:
                    return ("Couldn't run the code: the named files aren't the ones an approval card showed (the "
                            "list, a file or a folder changed, or the approval was used already); nothing was run. "
                            "Call run_python again for a new card.")
                result = sandbox.run(code, on_status=emit_status, mounts=((staged.folder, "/vault"),), staged=True,
                                     private=private_places.named({"code": code, "files": wanted}))
                text = format_result(result, sandbox.timeout)
                if staged.left_out:
                    text += f"\n[{staged.left_out} item(s) in the named folders couldn't be supplied and were left out]"
                if result.exit_code not in (0, None) and "/vault" in result.stderr and (
                        "No such file or directory" in result.stderr or "FileNotFoundError" in result.stderr):
                    text += ("\n/vault is empty for this run." if not wanted else "") + READ_HINT
                return text
        except InputRefused as e:
            return f"Couldn't run the code: {e} So nothing was run.{READ_HINT}"  # a failure to a step's check
        except SandboxUnavailable as e:
            return f"Couldn't run the code: the sandbox is unavailable. {e}"  # a failure to a step's check
        except OSError as e:
            return f"Couldn't run the code: {e.strerror or 'its files could not be made ready'}; nothing was run."  # a failure to a step's check

    return [run_python]
