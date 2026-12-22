"""Code_Interpreter_Tool: Python in a fresh, locked-down Docker container for every run.

No network, read-only root filesystem, unprivileged user, CPU/memory/process limits, the vault
mounted read-only at /vault, and a hard wall-clock timeout. The container is force-removed in a
`finally` block, so a timeout, crash or Ctrl-C can never leave one running.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool, tool

from aura import personal_data, private_places
from aura.audit import AuditLog
from aura.holds import REFUSAL, HoldStore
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

class VaultCopyRefused(OSError):
    """Neo's copy of the Vault couldn't be made safely, for example its folder was replaced by a link
    after Aura started (T6). Raised before any sandbox starts; run_python answers it with a refusal."""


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


def cleanup_aura_docker(audit: AuditLog | None = None) -> None:
    """Stop only Docker resources that Aura owns when its server exits.

    This is namespace-scoped: it never runs Docker's global prune commands and never stops
    containers belonging to another app. Images remain cached because they are inert and needed
    for the next approved sandbox run; Aura's short-lived containers and internal network go away.
    """
    try:
        docker = find_docker()
        listed = subprocess.run([docker, "ps", "-a", "--format", "{{.ID}} {{.Names}}"],
                                capture_output=True, text=True, timeout=15)
        if listed.returncode != 0:
            return
        owned = []
        for line in listed.stdout.splitlines():
            parts = line.split(maxsplit=1)
            if len(parts) == 2 and parts[1].startswith(AURA_CONTAINER_PREFIXES):
                owned.append(parts[0])
        for container in owned:
            subprocess.run([docker, "rm", "-f", container], capture_output=True, timeout=30)
        # The Developer's internal network has no user data or volumes and is recreated on demand.
        subprocess.run([docker, "network", "rm", AURA_NETWORK], capture_output=True, timeout=30)
        if audit is not None:
            audit.record("docker_cleanup", containers=len(owned), network=AURA_NETWORK)
    except (OSError, subprocess.SubprocessError, SandboxUnavailable):
        # Shutdown must never block Aura from quitting. The next server exit retries this cleanup.
        return


@dataclass(frozen=True)
class RunResult:
    stdout: str
    stderr: str
    exit_code: int | None  # None when timed out
    timed_out: bool
    seconds: float
    container: str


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

    def command(
        self, docker: str, name: str, image: str | None = None,
        mounts: tuple[tuple[Path, str], ...] = (), vault: bool = True, pull_never: bool = False, private: bool = False,
    ) -> list[str]:
        extra: list[str] = []
        if (vault or any(dest == "/vault" for _, dest in mounts)) and self.holds and self.holds.snapshot().restricted:
            raise SandboxUnavailable(REFUSAL)
        if vault:
            extra += ["--mount", f"type=bind,source={self.vault_dir},target=/vault,readonly"]
        for source, target in mounts:  # always read-only
            extra += ["--mount", f"type=bind,source={source},target={target},readonly"]
        shown = self.vault_dir if vault else next((source for source, target in mounts if target == "/vault"), None)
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
        mounts: tuple[tuple[Path, str], ...] = (), vault: bool = True, pull_never: bool = False, private: bool = False,
    ) -> RunResult:
        docker = find_docker()
        if image is None:
            self.ensure_image(docker, on_status)
        name = f"aura-run-{uuid.uuid4().hex[:12]}"
        command = self.command(docker, name, image, mounts, vault, pull_never, private)
        self.audit.record("container_started", container=name, kind="sandbox", image=image or self.image,
                          vault="read-only" if vault else "none", **container_limits(command))  # fmt: skip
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
            seconds=round(result.seconds, 2), code=code[:2000],
        )
        return result


def container_limits(argv: list[str]) -> dict[str, str]:
    """What a `docker run` allows, read from the command itself (so the Observer's record can't
    disagree with what ran): network, memory, CPUs, processes."""
    flags = {"--network": "network", "--memory": "memory", "--cpus": "cpus", "--pids-limit": "processes"}
    return {key: argv[argv.index(flag) + 1] for flag, key in flags.items() if flag in argv[:-1]}


def describe_run(code: str, timeout: float, preview_lines: int = 8) -> str:
    """Approval-card text for a code run: what will run, and the sandbox it runs in."""
    lines = code.strip().splitlines() or ["(empty)"]
    shown = [f"    │ {line[:100]}" for line in lines[:preview_lines]]
    if len(lines) > preview_lines:
        shown.append(f"    │ ... ({len(lines) - preview_lines} more lines)")
    head = f"run Python in the sandbox (no internet, vault read-only, {timeout:.0f}-second limit):"
    return "\n".join([head, *shown])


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
def vault_mount(sandbox: Any, wanted: bool = True) -> Iterator[tuple[bool, tuple[tuple[Path, str], ...]]]:
    """`vault` and `mounts` for a run: the vault itself, or, for work Neo asked for, a copy without
    its personal files (2026-12-04), removed after the run."""
    # Until T3 replaces these broad mounts, never hand a restricted Vault to a runner.
    holds = getattr(sandbox, "holds", None)
    if wanted and holds and holds.snapshot().restricted:
        raise SandboxUnavailable(REFUSAL)
    if not wanted or not personal_data.for_neo():
        yield wanted, ()
        return
    with tempfile.TemporaryDirectory(prefix="aura-neo-vault-") as copy:
        # The source mirror too: it is for Aura's reading and is in none of Neo's copies (F4).
        try:
            left_out = personal_data.public_copy(sandbox.vault_dir, Path(copy),
                                                 skip_dirs=BUILD_OUTPUT | {SOURCE_MIRROR})
        except OSError as e:  # before the yield: the run never starts (Aura, 2026-12-13)
            reason = f"the Vault couldn't be copied safely ({e.strerror or e})"
            if sandbox.audit is not None:  # a Vault folder replaced by a link may be tampering: on the record
                try:
                    sandbox.audit.record("vault_copy_refused", reason=reason, actor="neo")
                except OSError as failed:  # a full drive: the same refusal, never an error out of the tool (Aura)
                    # No traceback: it would name the paths the audit entry leaves out (code review).
                    log.warning("couldn't record the refused Vault copy (%s): %s", failed.strerror or "error", reason)
            raise VaultCopyRefused(e.errno, reason) from e
        if left_out:
            sandbox.audit.record("personal_data_refused", path=f"{len(left_out)} file(s) in /vault",
                                 reason="left out of the sandbox copy", actor="neo")
        yield False, ((Path(copy), "/vault"),)


def sandbox_tools(sandbox: Sandbox, emit_status: Callable[[str], None]) -> list[BaseTool]:
    @tool
    def run_python(code: str) -> str:
        """Run Python 3.12 code in an isolated sandbox and return its output; use print() to show
        results. numpy and pandas are installed. The user's vault is mounted read-only at /vault
        (e.g. pd.read_csv('/vault/budget.csv')). No internet; nothing persists between runs;
        30-second limit. Saved chats and plan copies look empty unless the code names their folder
        (/vault/Chats, /vault/_scratch/Plans)."""
        try:
            with vault_mount(sandbox) as (vault, mounts):
                how = {"vault": vault, "mounts": mounts} if mounts else {}  # the user's own run: the vault itself
                if private_places.named({"code": code}):  # the conversation was marked (brain._may_open)
                    how["private"] = True
                return format_result(sandbox.run(code, on_status=emit_status, **how), sandbox.timeout)
        except SandboxUnavailable as e:
            return f"Couldn't run the code: the sandbox is unavailable. {e}"  # a failure to a step's check
        except VaultCopyRefused as e:
            return f"Couldn't run the code: {e.strerror}; nothing was run."  # a failure to a step's check

    return [run_python]
