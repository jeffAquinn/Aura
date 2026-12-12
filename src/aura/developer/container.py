"""The Developer container: where Claude Code and Codex work, isolated from this Mac.

- Files: the build's workspace (mounted at /work), plus an explicitly selected read-only Neo intake
  source when a turn needs one. Nothing else of the host is mounted: no Vault, home folder, or
  Aura repository. The rest of the filesystem is the image's, read-only.
- Network: an internal Docker network with no route out. The engine's vendor hostnames resolve to
  the egress allowlist proxy (egress.py), which passes only those, still encrypted. Nothing else
  even resolves.
- Limits: no Linux capabilities, no privilege escalation, memory, CPU and process caps, a time
  limit, and a Stop that kills the container at once.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from aura.audit import AuditLog
from aura.developer.engines import CLAUDE_VERSION, CODEX_VERSION, Engine, EngineEvent
from aura.secrets import Secrets
from aura.tools.sandbox import (
    DEFAULT_IMAGE,
    Sandbox,
    SandboxUnavailable,
    _daemon_down,
    container_limits,
    find_docker,
    retire_old_images,
)
from aura.tools.vault import BUILD_OUTPUT

# "-tools1": the image's own revision. Change it when DOCKERFILE changes, so the image is built again.
IMAGE = f"aura-dev:codex-{CODEX_VERSION}-claude-{CLAUDE_VERSION}-tools1"
# The Python libraries every session has (the user's decision, 2026-12-09, after a plan's
# `python -m pytest` check found neither name in the image). The whole set is listed, each at one
# version, with what each needs: pip installs these wheels and resolves nothing itself. Resolved for
# the image's Python 3.11 with `uv pip compile --python-version 3.11 --only-binary :all:`.
PYTHON_PACKAGES = (
    ("pytest", "9.2.0"), ("iniconfig", "2.3.1"), ("packaging", "26.4"), ("pluggy", "1.7.0"), ("pygments", "2.21.0"),
    ("ruff", "0.17.6"),
    ("pyyaml", "6.0.4"),
    ("requests", "2.34.2"), ("certifi", "2026.11.20"), ("charset-normalizer", "3.5.3"), ("idna", "3.21"),
    ("urllib3", "2.8.0"),
    ("numpy", "2.4.6"),
    ("pandas", "3.1.2"), ("python-dateutil", "4.0.0"), ("tzdata", "2026.6"),
)
DOCKERFILE = f"""\
FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 python-is-python3 \\
    python3-pip make jq zip unzip sqlite3 \\
 && rm -rf /var/lib/apt/lists/*
RUN npm install -g @openai/codex@{CODEX_VERSION} @anthropic-ai/claude-code@{CLAUDE_VERSION} \\
 && npm cache clean --force
RUN pip install --no-cache-dir --break-system-packages --only-binary=:all: --no-deps \\
    {" ".join(f"{name}=={version}" for name, version in PYTHON_PACKAGES)}
# No .pytest_cache or .ruff_cache in the workspace: a reviewer reading /work takes a cache for a new folder.
ENV PYTEST_ADDOPTS="-p no:cacheprovider" RUFF_NO_CACHE=true
# No __pycache__ from any Python run in this image. `python3 -I` ignores PYTHONDONTWRITEBYTECODE, but site
# still reads .pth files, so the switch lives there (fpb runs at The ONE, 2026-12-07).
RUN python3 -c "import pathlib, site; d = pathlib.Path(site.getsitepackages()[0]); d.mkdir(parents=True, exist_ok=True); (d / 'aura-no-bytecode.pth').write_text('import sys; sys.dont_write_bytecode = True\\n')"
USER 1000
WORKDIR /work
"""
NETWORK, PROXY = "aura-dev", "aura-dev-egress"
# Each Developer run gets its own egress allowlist (Neo and Trinity run at the same time): a name and
# an address of its own, taken from the top of the network's /24, away from Docker's own addresses,
# which it hands out from the bottom. Process-wide, so every DevContainer shares the one record; a
# proxy another Aura process runs is skipped, never removed. This keeps runs from replacing each
# other's allowlist; it doesn't isolate them (all proxies share the internal network).
PROXY_SLOTS = 32
_proxy_lock = threading.Lock()
_proxy_slots: set[int] = set()


@dataclass(frozen=True)
class EgressProxy:
    name: str
    ip: str
    slot: int
CHECK_TIMEOUT = 300.0  # seconds for one run of an agreed check (W4a)
CHECK_OUTPUT = 4_000  # characters of a check's output kept: the end, where failures are reported
SUBNETS = ("172.30.99.0/24", "172.31.199.0/24", "10.213.47.0/24", "192.168.213.0/24")  # first free one
EGRESS = Path(__file__).with_name("egress.py")
PROBLEM_TTL = 5.0  # seconds


@dataclass
class CheckOutcome:
    """One run of an agreed check (W4a): `status` is a neo_workflow.CHECK_STATUSES value."""
    status: str  # "passed", "failed", "unrunnable", "timed_out" or "interrupted"
    exit_code: int | None
    output: str
    seconds: float = 0.0
    problem: str = ""  # for "unrunnable": why the command never ran (could_not_run)


# The check's own shell: copy the read-only workspace into the container's memory, take out the
# generated folders, then run the agreed command there. The command arrives as "$1", so nothing in it
# is spliced into this script. Generated folders (caches, build output) are left out of the workspace
# snapshot and of the change list, so the check must not see them either: a __pycache__ from Neo's own
# run once failed a check that pinned the file list, and removing it changed nothing the server
# compares, so the check never ran again (third fpb run at The ONE, 2026-12-07).
_GENERATED = " -o ".join(f"-name {name}" for name in sorted(BUILD_OUTPUT))  # fixed names from Aura's own list
COPY_FAILED = "Aura could not copy the workspace for the check"
CHECK_SCRIPT = ('cp -a /src/. /work/ 2>/tmp/aura-copy.err || { echo "' + COPY_FAILED + ': '
                '$(head -c 300 /tmp/aura-copy.err)"; exit 125; }; '
                f'find /work -type d \\( {_GENERATED} \\) -prune -exec rm -rf {{}} + 2>/dev/null; '
                'exec sh -c "$1"')


def check_argv(docker: str, name: str, workspace: Path, command: str) -> list[str]:
    """The container an agreed check runs in: Neo's image, but no engine, no credentials and no
    network at all. The workspace is mounted read-only at /src, so the check can't change what it
    measures; it runs in /work, a copy held in the container's memory and gone with the container,
    so a check may write files (third live run, 2026-12-07: one that wrote beside its script
    could never pass on a read-only /work)."""
    return [docker, "run", "--rm", "--name", name, "--network", "none",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "2g", "--cpus", "2", "--pids-limit", "256",
            "--read-only", "--tmpfs", "/tmp:rw,size=256m", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{workspace}:/src:ro", "--tmpfs", "/work:rw,exec,size=768m,uid=1000,gid=1000", "-w", "/work",
            IMAGE, "sh", "-c", CHECK_SCRIPT, "aura-check", command]  # fmt: skip


def execute_check(argv: list[str], timeout: float, stop: threading.Event, kill: Callable[[], None]) -> CheckOutcome:
    """Run `argv`, keeping the end of its combined output; `kill` ends it on a timeout or Stop."""
    started = time.monotonic()
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "")})
    tail: list[str] = []
    size = 0

    def read() -> None:
        nonlocal size
        for line in proc.stdout:  # type: ignore[union-attr]
            tail.append(line)
            size += len(line)
            while size > CHECK_OUTPUT * 2 and len(tail) > 1:
                size -= len(tail.pop(0))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    deadline = started + timeout
    status = ""
    while proc.poll() is None:
        if stop.is_set() or time.monotonic() > deadline:
            status = "interrupted" if stop.is_set() else "timed_out"
            kill()
            proc.kill()
            break
        time.sleep(0.05)
    code = proc.wait()
    reader.join(timeout=2)
    output = "".join(tail)[-CHECK_OUTPUT:]
    problem = ""
    if not status:
        problem = could_not_run(code, output, argv[-1] if argv else "")
        status = "unrunnable" if problem else "passed" if code == 0 else "failed"
    return CheckOutcome(status, None if status in ("timed_out", "interrupted") else code, output,
                        round(time.monotonic() - started, 2), problem)


# What a shell prints when a command it was asked for isn't there or can't be executed, what a
# wrapper such as `timeout` or `env` prints for the same, and what Python prints when `-m` names a
# module it doesn't have.
_SHELL = r"^(?:/bin/|/usr/bin/)?(?:sh|bash|dash|zsh)(?:: (?:line )?\d+)?: (.{1,120}?): "
_NOT_FOUND = re.compile(_SHELL + r"(?:command )?not found\s*$", re.MULTILINE)
_NOT_EXECUTABLE = re.compile(_SHELL + r"Permission denied\s*$", re.MULTILINE)
_WRAPPED = re.compile(r"^(?:timeout|env|xargs|nice|nohup|time): (?:failed to run command )?"
                      r"[\u2018'\"]?([^\u2019'\"\s:]{1,120})[\u2019'\"]?: No such file or directory\s*$", re.MULTILINE)
_NO_MODULE = re.compile(r"^\S*python[\d.]*: No module named (\S+?)\s*$", re.MULTILINE)
_WORD = re.compile(r"[A-Za-z0-9_.+-]+")
# Tools a check runs with `python -m` that belong to the sandbox and are never a ticket's own module.
RUNNERS = frozenset({"pytest", "ruff", "pip", "mypy", "coverage", "tox", "nose2", "black", "flake8", "pylint"})


def could_not_run(code: int | None, output: str, command: str = "") -> str:
    """Why a check's command never ran as written, or "" when it ran (ticket N7; Aura's ruling,
    2026-12-09). In live run h-88f2d0d5 `sh: 1: python: not found` was taken for the failing check a
    ticket starts from, and the ticket could never pass Verify.

    Only a tool the check itself calls counts: a word of `command`, named without a path, that the
    shell or a wrapper reports missing, or a known runner the command starts with `python -m`. A
    "not found" printed by anything the check runs (a test's own subprocess) is the work's, and so
    is something named by its path or a module of the ticket's own, which may be exactly what the
    ticket builds. A check that exits 0 ran: a miss it tolerates (`ruff --version || true`) is its
    own business, and one it hides makes it pass before the change, which Check first refuses."""
    if code == 125 and COPY_FAILED in output:
        return "Aura couldn't copy the workspace into the check's container"
    if code in (0, None):
        return ""
    words = set(_WORD.findall(command))
    for pattern, said in ((_NOT_FOUND, "isn't installed"), (_WRAPPED, "isn't installed"),
                          (_NOT_EXECUTABLE, "can't be executed")):
        if pattern is _NOT_EXECUTABLE and code != 126:
            continue  # a redirect that can't open its file prints the same line
        for match in pattern.finditer(output):
            name = match.group(1).strip()
            if "/" not in name and name in words:
                return f"`{name}` {said} where checks run"
    for match in _NO_MODULE.finditer(output):
        module = match.group(1).strip("'\"")
        if module.split(".")[0] in RUNNERS and re.search(rf"-m\s+{re.escape(module)}(?![\w.])", command):
            return f"Python has no `{module}` where checks run"
    if code in (126, 127) and not output.strip():
        return f"its command couldn't be started (exit status {code})"
    return ""


@dataclass
class RunOutcome:
    exit_code: int | None = None
    cost_usd: float = 0.0
    ok: bool = False  # the engine reported success
    result: str = ""
    timed_out: bool = False
    stopped: bool = False
    error: str | None = None  # couldn't run at all (Docker down, image build failed, ...)
    egress: list[str] = field(default_factory=list)  # the proxy's ALLOW/DENY lines


def _feed(pipe: IO[str], text: str) -> None:
    """Write a prompt to a container's stdin and close it, so the engine sees its end. A container
    that exits or is killed before reading it all just ends the write. The caller has already
    checked that the prompt encodes, so a closed pipe is the only error left here."""
    with contextlib.suppress(OSError):
        pipe.write(text)
    with contextlib.suppress(OSError):
        pipe.close()


class DevContainer:
    def __init__(self, sandbox: Sandbox, secrets: Secrets, audit: AuditLog):
        self.sandbox = sandbox
        self.secrets = secrets
        self.audit = audit
        self.proxy_ip = ""  # the allowlist's address on the Developer network (set by ensure)
        self._checked: tuple[float, str | None] = (-PROBLEM_TTL, None)  # (when, problem())

    # ── one-time setup ──────────────────────────────────────────────────────────────────────

    def problem(self) -> str | None:
        """Why no build can run right now (None: Docker is ready). Cached for a few seconds: the
        Workshop polls while a build runs."""
        if time.monotonic() - self._checked[0] < PROBLEM_TTL:
            return self._checked[1]
        try:
            docker = find_docker()
            probe = subprocess.run([docker, "info"], capture_output=True, text=True, timeout=15)
            problem = "Start Docker Desktop." if probe.returncode != 0 else None
        except SandboxUnavailable as e:
            problem = str(e)
        except (OSError, subprocess.SubprocessError):
            problem = "Docker isn't responding. Restart Docker Desktop."
        self._checked = (time.monotonic(), problem)
        return problem

    def ensure(self, on_status: Callable[[str], None]) -> str:
        docker = find_docker()
        self.sandbox.ensure_image(docker, on_status)  # the proxy runs on the base sandbox image
        probe = subprocess.run([docker, "image", "inspect", IMAGE], capture_output=True, text=True)
        if _daemon_down(probe.stderr):
            raise SandboxUnavailable("Docker isn't running. Start Docker Desktop and try again.")
        if probe.returncode != 0:
            on_status("Preparing the Developer container (one-time, a minute or two)…")
            build = subprocess.run([docker, "build", "-t", IMAGE, "-"], input=DOCKERFILE,
                                   capture_output=True, text=True, timeout=1200)  # fmt: skip
            if build.returncode != 0:
                raise SandboxUnavailable(f"couldn't build the Developer container: {build.stderr[-500:]}")
            self.audit.record("developer_image_built", image=IMAGE)
            retire_old_images(docker, IMAGE, self.audit)
        self.proxy_ip = self._network(docker)
        return docker

    def _network(self, docker: str) -> str:
        """The internal Developer network (created once, on the first free subnet); returns the
        address the egress allowlist takes on it."""
        subnet = subprocess.run([docker, "network", "inspect", NETWORK, "--format", "{{(index .IPAM.Config 0).Subnet}}"],
                                capture_output=True, text=True).stdout.strip()  # fmt: skip
        if not subnet:
            errors = []
            for candidate in SUBNETS:
                made = subprocess.run([docker, "network", "create", "--internal", "--subnet", candidate, NETWORK],
                                      capture_output=True, text=True)  # fmt: skip
                if made.returncode == 0:
                    subnet = candidate
                    break
                errors.append(made.stderr.strip()[-120:])
            else:
                raise SandboxUnavailable(f"couldn't create the Developer network: {errors[-1]}")
        base = subnet.split("/")[0].rsplit(".", 1)[0]
        return f"{base}.2"

    # ── a run ───────────────────────────────────────────────────────────────────────────────

    def run(self, engine: Engine, workspace: Path, run_dir: Path, prompt: str, budget_usd: float,
            timeout: float, on_event: Callable[[EngineEvent], None], stop: threading.Event,
            workspace_read_only: bool = False,
            extra_read_only_mount: tuple[Path, str] | None = None) -> RunOutcome:  # fmt: skip
        outcome = RunOutcome()
        try:
            docker = self.ensure(lambda s: on_event(EngineEvent("status", s)))
        except (SandboxUnavailable, OSError, subprocess.SubprocessError) as e:
            outcome.error = str(e)
            return outcome
        name = f"aura-dev-{uuid.uuid4().hex[:8]}"
        engine.prepare(run_dir)
        started: float | None = None  # set once the container is really about to run
        proxy: EgressProxy | None = None
        ended = False  # the run returned an outcome (or a known failure), rather than raising
        try:
            proxy = self._start_proxy(docker, engine.hosts)
            limits = container_limits(self.argv(docker, name, engine, workspace, run_dir, [], workspace_read_only,
                                                extra_read_only_mount, proxy_ip=proxy.ip))
            self.audit.record("container_started", container=name, kind="developer", engine=engine.name,
                              allowed_hosts=list(engine.hosts),
                              workspace="read-only" if workspace_read_only else "read-write", **limits)  # fmt: skip
            started = time.monotonic()
            outcome = self._run_engine(docker, name, engine, workspace, run_dir, prompt, budget_usd,
                                       timeout, on_event, stop, workspace_read_only,
                                       extra_read_only_mount, proxy_ip=proxy.ip)  # fmt: skip
            ended = True
        except (SandboxUnavailable, OSError, subprocess.SubprocessError) as e:
            outcome.error = str(e)
            ended = True
        finally:
            try:
                try:
                    subprocess.run([docker, "rm", "-f", name], capture_output=True)
                finally:
                    if proxy is not None:  # its address is freed whatever the removal did
                        outcome.egress = self._stop_proxy(docker, proxy)
                engine.finish(run_dir)
            finally:
                # Every container that started ends in the log, even when an error escapes.
                if started is not None:
                    self.audit.record("container_finished", container=name, kind="developer",
                                      exit_code=outcome.exit_code, timed_out=outcome.timed_out,
                                      stopped=outcome.stopped, interrupted=not ended,
                                      seconds=round(time.monotonic() - started, 2))  # fmt: skip
        denied = [line for line in outcome.egress if line.startswith("DENY")]
        self.audit.record("developer_run", engine=engine.name, exit_code=outcome.exit_code,
                          cost_usd=round(outcome.cost_usd, 4), timed_out=outcome.timed_out,
                          stopped=outcome.stopped, egress_denied=denied[:20])  # fmt: skip
        return outcome

    def start_proxy(self, docker: str, hosts: tuple[str, ...], public_only: bool = False) -> EgressProxy:
        """For the Web Reader: the Developer network, then a proxy of its own (see `_start_proxy`)."""
        self.sandbox.ensure_image(docker, lambda _status: None)  # the proxy runs on the base image
        self.proxy_ip = self._network(docker)
        return self._start_proxy(docker, hosts, public_only)

    def stop_proxy(self, docker: str, proxy: EgressProxy) -> list[str]:
        return self._stop_proxy(docker, proxy)

    def _start_proxy(self, docker: str, hosts: tuple[str, ...], public_only: bool = False) -> EgressProxy:
        """Start this run's own allowlist. Another run's is never replaced or removed. With
        `public_only`, it refuses any host that resolves to a private address (egress.py)."""
        with _proxy_lock:
            slot = None
            for n in range(PROXY_SLOTS):
                if n in _proxy_slots or self._proxy_running(docker, f"{PROXY}-{n}"):
                    continue
                slot = n
                break
            if slot is None:
                raise SandboxUnavailable("too many Developer runs at once; wait for one to finish")
            _proxy_slots.add(slot)
        proxy = EgressProxy(f"{PROXY}-{slot}", f"{self.proxy_ip.rsplit('.', 1)[0]}.{250 - slot}", slot)
        try:
            self._launch_proxy(docker, proxy, hosts, public_only)
        except BaseException:
            self._stop_proxy(docker, proxy)
            raise
        return proxy

    @staticmethod
    def _proxy_running(docker: str, name: str) -> bool:
        """Whether a proxy of that name is running (another Aura process's run): never take it over."""
        state = subprocess.run([docker, "inspect", "-f", "{{.State.Running}}", name], capture_output=True, text=True,
                               check=False)
        return state.stdout.strip() == "true"

    def _launch_proxy(self, docker: str, proxy: EgressProxy, hosts: tuple[str, ...], public_only: bool = False) -> None:
        subprocess.run([docker, "rm", "-f", proxy.name], capture_output=True)  # a crashed run's leftover
        started = subprocess.run(
            [docker, "run", "-d", "--name", proxy.name, "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
             "--memory", "128m", "--pids-limit", "128", "--read-only",
             "-e", f"ALLOW_HOSTS={','.join(hosts)}", *(["-e", "PUBLIC_ONLY=1"] if public_only else []),
             "-v", f"{EGRESS}:/egress.py:ro",
             DEFAULT_IMAGE, "python", "/egress.py"],
            capture_output=True, text=True,
        )  # fmt: skip
        if started.returncode != 0:
            raise SandboxUnavailable(f"couldn't start the egress allowlist: {started.stderr[-300:]}")
        joined = subprocess.run([docker, "network", "connect", "--ip", proxy.ip, NETWORK, proxy.name],
                                capture_output=True, text=True)  # fmt: skip
        if joined.returncode != 0:
            raise SandboxUnavailable(f"couldn't connect the egress allowlist: {joined.stderr[-300:]}")
        for _ in range(50):
            logs = subprocess.run([docker, "logs", proxy.name], capture_output=True, text=True).stdout
            if "READY" in logs:
                return
            time.sleep(0.1)
        raise SandboxUnavailable("the egress allowlist didn't start")

    def _stop_proxy(self, docker: str, proxy: EgressProxy) -> list[str]:
        """This run's allowlist log, then remove it and free its address."""
        logs = ""
        try:
            logs = subprocess.run([docker, "logs", proxy.name], capture_output=True, text=True).stdout
            subprocess.run([docker, "rm", "-f", proxy.name], capture_output=True)
        finally:
            with _proxy_lock:
                _proxy_slots.discard(proxy.slot)
        return [line for line in logs.splitlines() if line.startswith(("ALLOW", "DENY"))]

    def run_check(self, workspace: Path, command: str, timeout: float, stop: threading.Event) -> CheckOutcome:
        """Run an agreed check against `workspace` in its own container (W4a). Only this run's
        result becomes Verify evidence: Neo can't write it, and the check can't change the files
        (it runs in a throwaway copy; the workspace itself is mounted read-only)."""
        try:
            docker = self.ensure(lambda _status: None)
        except (SandboxUnavailable, OSError, subprocess.SubprocessError) as e:
            return CheckOutcome("interrupted", None, str(e))
        name = f"aura-check-{uuid.uuid4().hex[:8]}"
        self.audit.record("container_started", container=name, kind="check", network="none", workspace="throwaway copy")
        try:
            outcome = execute_check(check_argv(docker, name, workspace, command), timeout, stop,
                                    kill=lambda: subprocess.run([docker, "kill", name], capture_output=True, check=False))
        except (OSError, subprocess.SubprocessError) as e:
            outcome = CheckOutcome("interrupted", None, str(e))
        finally:
            subprocess.run([docker, "rm", "-f", name], capture_output=True, check=False)
        self.audit.record("container_finished", container=name, kind="check", status=outcome.status,
                          exit_code=outcome.exit_code, seconds=outcome.seconds)
        return outcome

    def argv(self, docker: str, name: str, engine: Engine, workspace: Path, run_dir: Path,
             command: list[str], workspace_read_only: bool = False,
             extra_read_only_mount: tuple[Path, str] | None = None, proxy_ip: str = "",
             stdin: bool = False) -> list[str]:  # fmt: skip
        """The isolated `docker run` for an engine (the leak test runs plain commands in it too).
        `proxy_ip` is this run's own allowlist; without one the vendor hosts reach nothing. `stdin`
        adds `-i`, for the prompt (Engine.command)."""
        if engine.hosts and not proxy_ip:
            raise SandboxUnavailable("a Developer run needs its own egress allowlist")
        intake_mount = [] if extra_read_only_mount is None else [
            "-v", f"{extra_read_only_mount[0]}:{extra_read_only_mount[1]}:ro"
        ]
        return [docker, "run", *(["-i"] if stdin else []), "--rm", "--name", name, "--network", NETWORK,
                *[a for h in engine.hosts for a in ("--add-host", f"{h}:{proxy_ip}")],
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--memory", "4g", "--cpus", "4", "--pids-limit", "512",
                "--read-only", "--tmpfs", "/tmp:rw,size=512m", "--tmpfs", "/home/node:rw,size=512m,uid=1000,gid=1000",
                "-v", f"{workspace}:/work" + (":ro" if workspace_read_only else ""),
                *intake_mount,
                *[a for host, inside in engine.mounts(run_dir) for a in ("-v", f"{host}:{inside}")],
                *[a for n in engine.env_names() for a in ("-e", n)],  # values come from the environment
                # No bytecode cache in the workspace: a __pycache__ never ships, but a reviewer reading
                # /work took it for a new folder and blocked the ticket (fourth fpb run, 2026-12-07).
                "-e", "PYTHONDONTWRITEBYTECODE=1",
                IMAGE, *command]  # fmt: skip

    def _run_engine(self, docker: str, name: str, engine: Engine, workspace: Path, run_dir: Path, prompt: str,
                    budget_usd: float, timeout: float, on_event: Callable[[EngineEvent], None],
                    stop: threading.Event, workspace_read_only: bool = False,
                    extra_read_only_mount: tuple[Path, str] | None = None, proxy_ip: str = "") -> RunOutcome:  # fmt: skip
        outcome = RunOutcome()
        argv = self.argv(docker, name, engine, workspace, run_dir, engine.command(budget_usd),
                         workspace_read_only, extra_read_only_mount, proxy_ip=proxy_ip, stdin=True)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", ""),
               **engine.env_values(self.secrets)}  # fmt: skip
        # UTF-8 whatever the server's locale, as a prompt in argv always was. A prompt that can't be
        # encoded fails here, in the caller, as it did in argv, not unseen in the feeding thread.
        prompt.encode("utf-8")
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", env=env)  # fmt: skip
        stderr: list[str] = []
        drain = threading.Thread(target=lambda: stderr.extend(proc.stderr), daemon=True)  # type: ignore[arg-type]
        drain.start()
        # From its own thread: a prompt larger than the pipe's buffer would block until the engine
        # reads it, while nothing reads the engine's output.
        threading.Thread(target=_feed, args=(proc.stdin, prompt), daemon=True).start()
        deadline = time.monotonic() + timeout

        def watchdog() -> None:
            while proc.poll() is None:
                if stop.is_set() or time.monotonic() > deadline:
                    outcome.stopped, outcome.timed_out = stop.is_set(), not stop.is_set()
                    subprocess.run([docker, "kill", name], capture_output=True)
                    return
                time.sleep(0.25)

        threading.Thread(target=watchdog, daemon=True).start()
        for line in proc.stdout:  # type: ignore[union-attr]
            for event in engine.parse(line):
                if event.kind == "result":
                    outcome.ok, outcome.result = event.ok, event.text
                    outcome.cost_usd = event.cost_usd or outcome.cost_usd
                on_event(event)
        outcome.exit_code = proc.wait()
        drain.join(timeout=2)
        if outcome.exit_code not in (0, None) and not (outcome.stopped or outcome.timed_out) and not outcome.result:
            outcome.error = ("".join(stderr).strip()[-400:] or f"the engine exited with code {outcome.exit_code}")
        return outcome
