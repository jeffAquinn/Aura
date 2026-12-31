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
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from aura.audit import AuditLog
from aura.developer.defense import prepare_task
from aura.developer.engines import CLAUDE_VERSION, CODEX_VERSION, Engine, EngineEvent
from aura.secrets import Secrets
from aura.tools.sandbox import (
    DEFAULT_IMAGE,
    Sandbox,
    SandboxUnavailable,
    _daemon_down,
    container_limits,
    find_docker,
    inspect_image,
    retire_old_images,
    rootless,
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
# The image's Python, and what Debian's python3-pip brings with it: a plan's needs (governor/needs.py)
# are resolved for this Python and never replace one of these.
PYTHON_VERSION = (3, 11)
SYSTEM_PACKAGES = (("pip", "23.0.1"), ("setuptools", "66.1.1"), ("wheel", "0.38.4"))
# What those packages put in the packages folders, and every command on the image's PATH (both listed from
# the image, 2026-12-18): no need may place a file in the first or add one of the second.
INSTALLED_NAMES = frozenset({
    "_pytest", "_yaml", "certifi", "charset_normalizer", "dateutil", "idna", "iniconfig", "numpy", "numpy.libs",
    "packaging", "pandas", "pluggy", "py", "pygments", "pytest", "requests", "ruff", "tzdata", "urllib3",
    "yaml", "_distutils_hack", "pip", "pkg_resources", "setuptools", "wheel",
})


def already_there(top: str) -> bool:
    """Whether a name at the top of a packages folder is the image's own, or a module that would stand in for it."""
    return (top.split(".")[0] if top.endswith((".py", ".pyi", ".so")) else top).lower() in INSTALLED_NAMES


IMAGE_COMMANDS = Path(__file__).with_name("image_commands.txt")
COMMANDS = frozenset(line.lower() for line in IMAGE_COMMANDS.read_text(encoding="utf-8").splitlines() if not line.startswith("#"))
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
_needs_lock = threading.Lock()
_proxy_slots: set[int] = set()


@dataclass(frozen=True)
class EgressProxy:
    name: str
    ip: str
    slot: int
    network: str  # the full ID of the checked Developer network it joined; the run joins the same one


# CVE-2024-29018: before the fix, Docker's resolver on an internal network forwarded outside names
# through the host, so a run could send data out in DNS queries. Fixed in 26.0.0, and backported to
# 25.0.5 and 23.0.11 (code review, 2026-12-14).
DNS_FIXED = ((26, 0, 0), (25, 0, 5), (23, 0, 11))
NETWORK_ID = re.compile(r"[0-9a-f]{64}")
# What `_refuse_gateways` reads of each container on the Developer network, one line each. Fields are
# split by unit separators, and each mount (source, destination, writable) by record and group
# separators, so no character a path can hold splits a line wrongly. (Read the lines with
# split("\n"): str.splitlines also breaks on these separators.)
FIELD, MOUNT, PART = "\x1f", "\x1e", "\x1d"
SHAPE = FIELD.join(["{{.Name}}", "{{.Config.Image}}", "{{json .Config.Cmd}}", "{{json .Config.Entrypoint}}",
                    "{{.HostConfig.Privileged}}", "{{len .NetworkSettings.Networks}}",
                    "{{range .Mounts}}{{.Source}}" + PART + "{{.Destination}}" + PART + "{{.RW}}" + MOUNT + "{{end}}"])


@dataclass(frozen=True)
class Attached:
    """A container on the Developer network, as SHAPE reads it."""
    name: str  # as Docker reports it, with a leading slash
    image: str
    command: object  # JSON-decoded
    entrypoint: object
    privileged: bool
    networks: int
    mounts: tuple[tuple[str, str, str], ...]  # (source on this Mac, destination, "true" if writable)


def read_attached(line: str) -> Attached | None:
    """One line of SHAPE, or None when it can't be read (such a container is refused)."""
    parts = line.split(FIELD)
    if len(parts) != 7 or not parts[5].isdigit() or parts[4] not in ("true", "false"):
        return None
    try:
        command, entrypoint = json.loads(parts[2]), json.loads(parts[3])
    except ValueError:
        return None
    mounts = tuple(tuple(m.split(PART)) for m in parts[6].split(MOUNT) if m)
    if any(len(m) != 3 for m in mounts):
        return None
    return Attached(parts[0], parts[1], command, entrypoint, parts[4] == "true", int(parts[5]), mounts)  # type: ignore[arg-type]


def opens_the_host(c: Attached) -> bool:
    """A privileged container, or one holding Docker's socket, is a way out on one network alone: a run
    could ask Docker for a container on another network (code review, 2026-12-14)."""
    return c.privileged or any("docker.sock" in source or "docker.sock" in inside for source, inside, _ in c.mounts)


def same_egress(source: str) -> bool:
    """Whether the file at `source` on this Mac is this checkout's egress.py, byte for byte. Its contents,
    not its path: another Aura process, from another checkout, runs allowlists of its own (code review,
    2026-12-14)."""
    path = Path(source)
    try:
        if not path.is_file() or path.stat().st_size > 1_000_000:
            return False
        return hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(EGRESS.read_bytes()).digest()
    except OSError:
        return False


def has_allowlist_name(c: Attached) -> bool:
    return re.fullmatch(rf"/{PROXY}-\d+", c.name) is not None


def dns_contained(version: str) -> bool:
    """Whether a Docker Engine of this version keeps DNS inside an internal network. An unreadable
    version, or a pre-release of a fixed one (it may predate the fix), counts as no."""
    found = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(\S*)", version.strip())
    if not found:
        return False
    v = (int(found[1]), int(found[2]), int(found[3]))
    if found[4] and v in DNS_FIXED:
        return False
    return v >= DNS_FIXED[0] or any(v[:2] == fixed[:2] and v >= fixed for fixed in DNS_FIXED[1:])


def named_network(limits: dict[str, str]) -> dict[str, str]:
    """A container's limits for the Observer, with the Developer network's ID (what `docker run`
    was given) shown as its name and a short ID."""
    if NETWORK_ID.fullmatch(limits.get("network", "")):
        return {**limits, "network": NETWORK, "network_id": limits["network"][:12]}
    return limits


def is_aura_proxy(c: Attached) -> bool:
    """Whether a container has the whole shape of an Aura allowlist, the only container meant to be on
    the Developer network and another (`_launch_proxy`): its name, the base image with no entrypoint,
    `python /egress.py`, two networks, and one mount, egress.py read-only, with this checkout's
    contents. Anything else there (another program, another interpreter mounted over the image's,
    a writable script) is another program."""
    return (has_allowlist_name(c) and c.image == DEFAULT_IMAGE and c.entrypoint is None
            and c.command == ["python", "/egress.py"] and c.networks == 2 and not c.privileged
            and len(c.mounts) == 1 and c.mounts[0][1:] == ("/egress.py", "false") and same_egress(c.mounts[0][0]))  # fmt: skip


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


# A check whose JUnit report Aura reads itself (the supervised pilot's `prove`). The command is told
# where to write it (AURA_REPORT). Its own output goes to a file in the container's memory, so what
# reaches the host is short: the end of that output, a marker line, then the report. The marker only
# separates the two; code in the container can learn it, and can write any report anyway. The host
# reads the stream with its own cap (run_report).
REPORT_CONTAINER = "aura-prove-"
REPORT_PATH = "/tmp/aura-report.xml"
REPORT_LIMIT = 5_000_000
REPORT_SCRIPT = CHECK_SCRIPT.replace(
    'exec sh -c "$1"',
    f'AURA_REPORT={REPORT_PATH} sh -c "$1" >/tmp/aura-check.out 2>&1; code=$?; '
    f'tail -c {CHECK_OUTPUT} /tmp/aura-check.out; printf "\\n%s\\n" "$2"; '
    f'head -c {REPORT_LIMIT + 1} {REPORT_PATH} 2>/dev/null; exit $code')  # fmt: skip


def docker_env() -> dict[str, str]:
    """What a `docker run` of the Developer's is given: where to find docker and the CLI's own
    settings, and nothing else of the server's. Which kind of daemon it reaches (`rootless`) is asked
    with the same, so the answer comes from the daemon that then runs the container."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "")}


def check_argv(docker: str, name: str, workspace: Path, command: str, image: str = IMAGE, *,
               script: str = CHECK_SCRIPT, extra: tuple[str, ...] = (), rootless: bool = False) -> list[str]:  # fmt: skip
    """The container an agreed check runs in: Neo's image, but no engine, no credentials and no
    network at all. The workspace is mounted read-only at /src, so the check can't change what it
    measures; it runs in /work, a copy held in the container's memory and gone with the container,
    so a check may write files (third live run, 2026-12-07: one that wrote beside its script
    could never pass on a read-only /work).

    `rootless`: the daemon is rootless Docker (`sandbox.rootless`). The image's user, 1000, is there a
    spare id that can't read a workspace only the server's user may read; the container's root is the
    server's user, with every capability dropped, so the check runs as that."""
    owner = "0" if rootless else "1000"
    return [docker, "run", "--rm", "--name", name, "--network", "none",
            *(["--user", "0:0"] if rootless else []),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "2g", "--cpus", "2", "--pids-limit", "256",
            "--read-only", "--tmpfs", "/tmp:rw,size=256m", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{workspace}:/src:ro", "--tmpfs", f"/work:rw,exec,size=768m,uid={owner},gid={owner}", "-w", "/work",
            image, "sh", "-c", script, "aura-check", command, *extra]  # fmt: skip


def run_report(docker: str, workspace: Path, command: str, timeout: float,
               record: Callable[..., None] = lambda event, **fields: None) -> tuple[CheckOutcome, bytes]:  # fmt: skip
    """Run `command` on `workspace` in the check container and return the JUnit report it wrote to
    $AURA_REPORT, as bytes (empty: none, or too large). The report is whatever that code produced when
    it ran there: this shows where a report came from, not that its tests mean anything. `record` is
    the audit log's: the container's start and end are written even when the run is stopped."""
    name = f"{REPORT_CONTAINER}{uuid.uuid4().hex[:8]}"
    marker = f"aura-report-{uuid.uuid4().hex}"
    argv = check_argv(docker, name, workspace, command, script=REPORT_SCRIPT, extra=(marker,), rootless=rootless(docker, docker_env()))
    started = time.monotonic()

    def spent() -> float:
        return round(time.monotonic() - started, 2)

    outcome, report = CheckOutcome("interrupted", None, ""), b""
    record("container_started", container=name, kind="report", network="none", workspace="private copy")
    try:
        # One stream, read as it comes and cut off at a cap: code in the container can reach this
        # pipe directly (/proc/1/fd), so the script's own limits aren't the host's.
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=docker_env())  # fmt: skip
        data, over = bytearray(), threading.Event()

        def read() -> None:
            while chunk := proc.stdout.read(65536):  # type: ignore[union-attr]
                data.extend(chunk)
                if len(data) > REPORT_LIMIT + CHECK_OUTPUT + 4096:
                    over.set()
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        timed_out = False
        while proc.poll() is None:
            if over.is_set() or (timed_out := time.monotonic() > started + timeout):
                subprocess.run([docker, "kill", name], capture_output=True, check=False)
                proc.kill()
                break
            time.sleep(0.05)
        code = proc.wait()
        reader.join(timeout=2)
        if over.is_set():
            outcome = CheckOutcome("unrunnable", None, "", spent(), "the run wrote more output than a report run may")
        elif timed_out:
            outcome = CheckOutcome("timed_out", None, "", spent())
        else:
            shown, found, report = bytes(data).rpartition(f"\n{marker}\n".encode())
            output = (shown if found else bytes(data)).decode(errors="replace")[-CHECK_OUTPUT:]
            problem = could_not_run(code, output, command)
            status = "unrunnable" if problem or not found else "passed" if code == 0 else "failed"
            if len(report) > REPORT_LIMIT:
                report = b""
            outcome = CheckOutcome(status, code, output, spent(), problem)
    finally:
        subprocess.run([docker, "rm", "-f", name], capture_output=True, check=False)
        record("container_finished", container=name, kind="report", status=outcome.status,
               exit_code=outcome.exit_code, seconds=spent())  # fmt: skip
    return outcome, report


def clear_reports(docker: str) -> None:
    """Remove report containers a killed console left running. Only `prove` makes them, one at a time."""
    found = subprocess.run([docker, "ps", "-aq", "--filter", f"name={REPORT_CONTAINER}"],
                           capture_output=True, text=True, timeout=30, check=False)  # fmt: skip
    if names := found.stdout.split():
        subprocess.run([docker, "rm", "-f", *names], capture_output=True, timeout=60, check=False)


def execute_check(argv: list[str], timeout: float, stop: threading.Event, kill: Callable[[], None]) -> CheckOutcome:
    """Run `argv`, keeping the end of its combined output; `kill` ends it on a timeout or Stop."""
    started = time.monotonic()
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                            env=docker_env())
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


_IMPORT = re.compile(r"^(?:E +)?ModuleNotFoundError: No module named '([^'\n]{1,120})'", re.MULTILINE)
_A_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,59}")


def missing_names(code: int | None, output: str) -> list[str]:
    """The tools and Python modules a command that failed says aren't there, each once (N6). An observation:
    unlike `could_not_run` it decides nothing, so a test's own subprocess counts too. Names only."""
    if code in (0, None):
        return []
    tools = [m[1].strip() for pattern in (_NOT_FOUND, _WRAPPED) for m in pattern.finditer(output)]
    modules = [m[1].strip("'\"") for pattern in (_NO_MODULE, _IMPORT) for m in pattern.finditer(output)]
    # `No module named 'a.b'` means that `a` is there and has no `b`: a wrong import, not a missing package.
    found = tools + [name for name in modules if "." not in name and name not in sys.stdlib_module_names]
    return [name for name in dict.fromkeys(found) if _A_NAME.fullmatch(name)]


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
    missed: list[str] = field(default_factory=list)  # what its failed commands said isn't there (N6)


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
        self.network_id = ""  # the checked Developer network's full ID (set by ensure); joined by it, never by name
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
        """Docker and the image, then the checked Developer network, for a run that joins it."""
        docker = self.ensure_image(on_status)
        self.proxy_ip = self._network(docker)
        return docker

    def ensure_image(self, on_status: Callable[[str], None]) -> str:
        """Docker and the image only: for an agreed check, which runs with no network at all, so the
        Developer network's refusals don't stop it (code review, 2026-12-14)."""
        docker = find_docker()
        self.sandbox.ensure_image(docker, on_status)  # the proxy runs on the base sandbox image
        probe = inspect_image(docker, IMAGE)  # bounded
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
        return docker

    def needs_base(self) -> tuple[str, str]:
        """The ID and platform of the image a plan's packages would be added to: part of what the user approves (N4)."""
        from aura.developer import needs_image

        return needs_image.base_of(needs_image.run_docker(self.ensure_image(lambda _status: None)), IMAGE)

    def needs_image(self, recipe: dict[str, Any], on_status: Callable[[str], None] = lambda _status: None,
                    in_use: set[str] | None = None) -> str:
        """The ID of the image with a goal's approved packages (needs_image.py), built when it isn't there.
        `in_use`, given at an approval, names the images other goals still need; old ones beside them go."""
        from aura.developer import needs_image

        docker = needs_image.run_docker(self.ensure_image(on_status))
        with _needs_lock:  # one build at a time: two runs of one goal may ask for it together
            image, built = needs_image.build(recipe, docker, needs_image.fetch, Path(tempfile.gettempdir()))
        if built:
            self.audit.record("needs_image_built", image=needs_image.tag(recipe), id=image, digest=needs_image.digest(recipe),
                              packages=[f"{f['name']}=={f['version']}" for f in recipe["files"]])
        if in_use is not None:
            needs_image.retire(docker, in_use | {needs_image.tag(recipe)})
        return image

    def _network(self, docker: str) -> str:
        """The internal Developer network (created once, on the first free subnet); returns the
        address the egress allowlist takes on it, and records the network's full ID in `network_id`.
        Every proxy and run joins by that ID, never by name, so a network removed and made again under
        the name between this check and a run is another network, and joining it fails. Checked on
        every call, and refused rather than used (Aura's HOLD, 2026-12-13; code review, 2026-12-14):
        - a Docker Engine whose internal networks let DNS out (`dns_contained`);
        - an existing network of that name that isn't internal: it has a route out;
        - a container on it that is also on another network and isn't an Aura allowlist: a gateway.
        This guards against a network or container left by mistake. Whoever can run any Docker command
        on this Mac can still undo it (that is root's power), which no check here can prevent."""
        version = subprocess.run([docker, "version", "--format", "{{.Server.Version}}"],
                                 capture_output=True, text=True, check=False).stdout.strip()  # fmt: skip
        if not dns_contained(version):
            raise SandboxUnavailable(f"Docker Engine {version or '(version unknown)'} lets DNS out of an internal "
                                     "network (CVE-2024-29018). Update Docker Desktop and try again.")
        found = subprocess.run([docker, "network", "inspect", NETWORK, "--format",
                                "{{.Id}} {{.Internal}} {{(index .IPAM.Config 0).Subnet}}"],
                               capture_output=True, text=True, check=False)  # fmt: skip
        fields = found.stdout.split() if found.returncode == 0 else []
        if fields and (len(fields) != 3 or not NETWORK_ID.fullmatch(fields[0])):
            raise SandboxUnavailable(f"Docker's description of the network '{NETWORK}' can't be read, so it can't be "
                                     f"checked. Remove it (docker network rm {NETWORK}) and try again.")
        if fields and fields[1] != "true":
            raise SandboxUnavailable(f"The Docker network '{NETWORK}' exists but isn't internal, so Developer runs "
                                     f"would have a route out. Remove it (docker network rm {NETWORK}) and try again.")
        network_id, subnet = (fields[0], fields[2]) if fields else ("", "")
        if not network_id:
            errors = []
            for candidate in SUBNETS:
                made = subprocess.run([docker, "network", "create", "--internal", "--subnet", candidate, NETWORK],
                                      capture_output=True, text=True, check=False)  # fmt: skip
                if made.returncode == 0 and NETWORK_ID.fullmatch(made.stdout.strip()):
                    network_id, subnet = made.stdout.strip(), candidate
                    break
                errors.append(made.stderr.strip()[-120:] or "Docker gave no network ID")
            else:
                raise SandboxUnavailable(f"couldn't create the Developer network: {errors[-1]}")
        self._refuse_gateways(docker, network_id)
        self.network_id = network_id
        base = subnet.split("/")[0].rsplit(".", 1)[0]
        return f"{base}.2"

    @staticmethod
    def _refuse_gateways(docker: str, network_id: str) -> None:
        """Refuse a network with a container on it that is also on another network, other than an
        Aura allowlist: runs could reach it and be forwarded out past the allowlist."""
        listed = subprocess.run([docker, "network", "inspect", network_id, "--format",
                                 "{{range $id, $c := .Containers}}{{$id}} {{end}}"],
                                capture_output=True, text=True, check=False)  # fmt: skip
        # The network lists only running containers. A stopped one that is on it and another network
        # would be a gateway the moment it starts (its restart policy, Docker restarting), so every
        # container on it is read, stopped or not (code review, 2026-12-14). One that was never started
        # holds the network by name only (no ID until it starts, and then it joins whatever network has
        # the name), so it is found by name as well as by ID (live check, 2026-12-14). Docker ORs the two.
        every = subprocess.run([docker, "ps", "-a", "-q", "--no-trunc", "--filter", f"network={network_id}",
                                "--filter", f"network={NETWORK}"], capture_output=True, text=True, check=False)  # fmt: skip
        if listed.returncode != 0 or every.returncode != 0:
            raise SandboxUnavailable("couldn't list the containers on the Developer network: "
                                     f"{(listed.stderr or every.stderr)[-200:]}")
        attached = list(dict.fromkeys(listed.stdout.split() + every.stdout.split()))
        if not attached:
            return
        seen = subprocess.run([docker, "inspect", "--format", SHAPE, *attached], capture_output=True, text=True,
                              check=False)  # fmt: skip
        lines = [line for line in seen.stdout.split("\n") if line]  # not splitlines: see SHAPE
        # One that has gone since the list was read has no route anywhere, and Docker says so; any
        # other container it doesn't describe can't be checked.
        if len(attached) - len(lines) > seen.stderr.count("No such object"):
            raise SandboxUnavailable(f"couldn't check the containers on the Developer network: {seen.stderr[-200:]}")
        for line in lines:
            c = read_attached(line)
            name = line.split(FIELD, 1)[0].lstrip("/")[:80] or "?"
            if c is not None and not opens_the_host(c) and (c.networks <= 1 or is_aura_proxy(c)):
                continue
            why = ("can't be read, so it can't be checked" if c is None
                   else "is privileged or holds Docker's socket" if opens_the_host(c)
                   else "is also on another network")  # fmt: skip
            # Never advise removing a container with an allowlist's name: it may be another Aura
            # process's live run (one from another checkout or version).
            fix = ("If another Aura process (another checkout or version) has a Developer run going, wait for "
                   "it to finish" if c is not None and has_allowlist_name(c)
                   else f"Remove it (docker rm -f {name})")  # fmt: skip
            raise SandboxUnavailable(f"The container '{name}' on the Developer network {why}. Developer runs could "
                                     f"reach out through it. {fix} and try again.")

    # ── a run ───────────────────────────────────────────────────────────────────────────────

    def run(self, engine: Engine, workspace: Path, run_dir: Path, prompt: str, budget_usd: float,
            timeout: float, on_event: Callable[[EngineEvent], None], stop: threading.Event,
            workspace_read_only: bool = False,
            extra_read_only_mount: tuple[Path, str] | None = None) -> RunOutcome:  # fmt: skip
        outcome, seconds = RunOutcome(), 0.0
        holds = getattr(getattr(self, "sandbox", None), "holds", None)
        if holds and holds.snapshot().restricted:
            # Existing jobs may contain copies made before the hold. T4 adds dependency tracking.
            outcome.error = "This material is unavailable."
            return outcome
        try:
            prepared = prepare_task(prompt, read_only=workspace_read_only)
        except ValueError as error:
            outcome.error = str(error)
            return outcome
        if prepared != prompt:
            self.audit.record("defensive_analysis_required", engine=engine.name, read_only=workspace_read_only)
        prompt = prepared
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
            limits = named_network(container_limits(self.argv(docker, name, engine, workspace, run_dir, [],
                                                              workspace_read_only, extra_read_only_mount,
                                                              proxy_ip=proxy.ip, network=proxy.network,
                                                              rootless=rootless(docker, docker_env()))))
            self.audit.record("container_started", container=name, kind="developer", engine=engine.name,
                              allowed_hosts=list(engine.hosts),
                              workspace="read-only" if workspace_read_only else "read-write", **limits)  # fmt: skip
            started = time.monotonic()
            # Here: lineage's own imports reach back to this package
            from aura import lineage

            # Security T4j: the engine sends what its workspace holds to its vendor. On record as
            # attempted, for the job or session this run belongs to, before the engine starts; if that
            # can't be saved, it doesn't start.
            records = getattr(getattr(self.sandbox, "holds", None), "lineage", None)
            vendor = re.sub(r"[^a-z0-9]+", "_", engine.vendor.lower()).strip("_") or "engine"
            with lineage.sending(records, lineage.current(), f"engine:{vendor}") as sent:
                outcome = self._run_engine(docker, name, engine, workspace, run_dir, prompt, budget_usd,
                                           timeout, on_event, stop, workspace_read_only,
                                           extra_read_only_mount, proxy_ip=proxy.ip, network=proxy.network)  # fmt: skip
                if outcome.error or outcome.timed_out or outcome.stopped:
                    sent.outcome = "unknown"  # it may have sent part of it before it ended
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
                    seconds = round(time.monotonic() - started, 2)
                    self.audit.record("container_finished", container=name, kind="developer",
                                      exit_code=outcome.exit_code, timed_out=outcome.timed_out,
                                      stopped=outcome.stopped, interrupted=not ended,
                                      seconds=seconds)  # fmt: skip
        denied = [line for line in outcome.egress if line.startswith("DENY")]
        self.audit.record("developer_run", engine=engine.name, exit_code=outcome.exit_code,
                          cost_usd=round(outcome.cost_usd, 4), seconds=seconds, timed_out=outcome.timed_out,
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
        if not NETWORK_ID.fullmatch(self.network_id):  # set by `_network`, after its checks
            raise SandboxUnavailable("the egress allowlist joins the checked Developer network by its ID")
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
        proxy = EgressProxy(f"{PROXY}-{slot}", f"{self.proxy_ip.rsplit('.', 1)[0]}.{250 - slot}", slot,
                            self.network_id)  # fmt: skip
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
        joined = subprocess.run([docker, "network", "connect", "--ip", proxy.ip, proxy.network, proxy.name],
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

    def run_check(self, workspace: Path, command: str, timeout: float, stop: threading.Event,
                  needs: dict[str, Any] | None = None) -> CheckOutcome:
        """Run an agreed check against `workspace` in its own container (W4a). Only this run's
        result becomes Verify evidence: Neo can't write it, and the check can't change the files
        (it runs in a throwaway copy; the workspace itself is mounted read-only). `needs` is the recipe
        of a goal's approved packages (N4): only a check gets them, never an engine, whose container holds
        its sign-in and what the user allowed it (Aura's ruling, 2026-12-18)."""
        holds = getattr(getattr(self, "sandbox", None), "holds", None)
        if holds and holds.snapshot().restricted:
            return CheckOutcome("interrupted", None, "This material is unavailable.")
        try:
            docker = self.ensure_image(lambda _status: None)  # no network: none of its checks apply
            image = self.needs_image(needs) if needs else IMAGE
        except (SandboxUnavailable, OSError, subprocess.SubprocessError) as e:
            return CheckOutcome("interrupted", None, str(e))
        name = f"aura-check-{uuid.uuid4().hex[:8]}"
        self.audit.record("container_started", container=name, kind="check", network="none", workspace="throwaway copy",
                          **({"needs_image": image} if needs else {}))
        try:
            outcome = execute_check(check_argv(docker, name, workspace, command, image, rootless=rootless(docker, docker_env())), timeout, stop,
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
             stdin: bool = False, network: str = "", rootless: bool = False) -> list[str]:  # fmt: skip
        """The isolated `docker run` for an engine (the leak test runs plain commands in it too).
        `proxy_ip` is this run's own allowlist; without one the vendor hosts reach nothing. `network`
        is the checked Developer network's full ID (`_network`), never its name. `stdin` adds `-i`,
        for the prompt (Engine.command). `rootless`: the daemon is rootless Docker (`sandbox.rootless`),
        where the image's user can't write the workspace: the container runs as its root, which is the
        server's own user with every capability dropped, and keeps the image user's home."""
        owner = "0" if rootless else "1000"
        if engine.hosts and not proxy_ip:
            raise SandboxUnavailable("a Developer run needs its own egress allowlist")
        if not NETWORK_ID.fullmatch(network):
            raise SandboxUnavailable("a Developer run joins the checked Developer network by its ID")
        intake_mount = [] if extra_read_only_mount is None else [
            "-v", f"{extra_read_only_mount[0]}:{extra_read_only_mount[1]}:ro"
        ]
        return [docker, "run", *(["-i"] if stdin else []), "--rm", "--name", name, "--network", network,
                *[a for h in engine.hosts for a in ("--add-host", f"{h}:{proxy_ip}")],
                *(["--user", "0:0", "-e", "HOME=/home/node"] if rootless else []),
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--memory", "4g", "--cpus", "4", "--pids-limit", "512",
                "--read-only", "--tmpfs", "/tmp:rw,size=512m", "--tmpfs", f"/home/node:rw,size=512m,uid={owner},gid={owner}",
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
                    extra_read_only_mount: tuple[Path, str] | None = None, proxy_ip: str = "",
                    network: str = "") -> RunOutcome:  # fmt: skip
        outcome = RunOutcome()
        # UTF-8 whatever the server's locale, as a prompt in argv always was. A prompt that can't be
        # encoded fails here, in the caller, as it did in argv, not unseen in the feeding thread; and
        # before docker is asked anything, so nothing at all is started for it.
        prompt.encode("utf-8")
        argv = self.argv(docker, name, engine, workspace, run_dir, engine.command(budget_usd),
                         workspace_read_only, extra_read_only_mount, proxy_ip=proxy_ip, stdin=True, network=network,
                         rootless=rootless(docker, docker_env()))
        env = {**docker_env(),
               **engine.env_values(self.secrets)}  # fmt: skip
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
                if event.kind == "failed_command":  # read for names here, and passed to no one
                    outcome.missed += [n for n in missing_names(1, event.text) if n not in outcome.missed]
                    continue
                if event.kind == "result":
                    outcome.ok, outcome.result = event.ok, event.text
                    outcome.cost_usd = event.cost_usd or outcome.cost_usd
                on_event(event)
        outcome.exit_code = proc.wait()
        drain.join(timeout=2)
        if outcome.exit_code not in (0, None) and not (outcome.stopped or outcome.timed_out) and not outcome.result:
            outcome.error = ("".join(stderr).strip()[-400:] or f"the engine exited with code {outcome.exit_code}")
        return outcome
