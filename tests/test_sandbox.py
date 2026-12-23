"""Code interpreter sandbox: isolation, limits, and container cleanup.

Offline tests check the hardening flags and the try/finally cleanup with Docker mocked.
Live tests attack a real container and are skipped when Docker isn't running.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from aura.audit import AuditLog
from aura.holds import EMPTY
from aura.tools import sandbox as sb
from aura.tools.sandbox import Sandbox, SandboxUnavailable, find_docker, sandbox_tools


def make(tmp_path: Path, timeout: float = 30.0) -> Sandbox:
    vault = tmp_path / "vault"
    vault.mkdir(exist_ok=True)
    s = Sandbox(sb.DEFAULT_IMAGE, vault, timeout, AuditLog(tmp_path / "audit.jsonl"))
    s.holds = SimpleNamespace(snapshot=lambda: EMPTY)  # wired, with nothing held (F3: never missing)
    return s


# ── offline ─────────────────────────────────────────────────────────────────────────────────


def test_command_carries_every_hardening_flag(tmp_path):
    s = make(tmp_path)
    cmd = " ".join(s.command("docker", "aura-run-x"))
    for flag in [
        "--rm",
        "--network none",
        "--read-only",
        "--memory 512m --memory-swap 512m",
        "--cpus 1",
        "--pids-limit 64",
        "--ulimit nofile=256:256",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--user 65534:65534",
    ]:
        assert flag in cmd, flag
    assert "target=/vault" not in cmd and str(s.vault_dir) not in cmd  # T3: the Vault itself is never mounted
    with sb.vault_mount(s, []) as inputs:
        staged = " ".join(s.command("docker", "aura-run-x", mounts=((inputs.folder, "/vault"),), staged=True))
        assert f"--mount type=bind,source={inputs.folder},target=/vault,readonly" in staged
    assert "-v " not in cmd and "--privileged" not in cmd and "--network host" not in cmd


class FakeDocker:
    """Stands in for subprocess.run: image present; `docker run` behaves as told."""

    def __init__(self, on_run):
        self.on_run, self.calls = on_run, []

    def __call__(self, args, **kw):
        self.calls.append(args)
        if args[1] == "run":
            return self.on_run(args, kw)
        return subprocess.CompletedProcess(args, 0, "", "")

    def removed(self) -> list[str]:
        return [a[3] for a in self.calls if a[1:3] == ["rm", "-f"]]

    def started(self) -> list[str]:
        return [a[a.index("--name") + 1] for a in self.calls if a[1] == "run"]


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.TimeoutExpired(cmd="docker", timeout=30, output=b"partial"),
        KeyboardInterrupt(),
        OSError("docker crashed"),
    ],
    ids=["timeout", "ctrl-c", "crash"],
)
def test_container_is_force_removed_in_finally(tmp_path, monkeypatch, failure):
    def on_run(args, kw):
        raise failure

    fake = FakeDocker(on_run)
    monkeypatch.setattr(sb.subprocess, "run", fake)
    s = make(tmp_path)

    if isinstance(failure, subprocess.TimeoutExpired):
        result = s.run("while True: pass")
        assert result.timed_out and result.stdout == "partial"
    else:
        with pytest.raises(type(failure)):
            s.run("x")
    assert fake.removed() == fake.started()  # the exact container that was started


def test_container_is_removed_after_a_normal_run_too(tmp_path, monkeypatch):
    fake = FakeDocker(lambda args, kw: subprocess.CompletedProcess(args, 0, "ok\n", ""))
    monkeypatch.setattr(sb.subprocess, "run", fake)
    assert make(tmp_path).run("print('ok')").stdout == "ok\n"
    assert fake.removed() == fake.started()


def test_docker_not_running_is_explained_to_the_model(tmp_path, monkeypatch):
    def run(args, **kw):
        return subprocess.CompletedProcess(args, 1, "", "Cannot connect to the Docker daemon at unix://...")

    monkeypatch.setattr(sb.subprocess, "run", run)
    (tool,) = sandbox_tools(make(tmp_path), emit_status=lambda s: None)
    answer = tool.invoke({"code": "print(1)"})
    assert answer == (
        "Couldn't run the code: the sandbox is unavailable. Docker isn't running. Start Docker Desktop and try again."
    )
    from aura.path_checks import NOT_OK
    assert NOT_OK.match(answer)  # a plan step's tool_ok check counts it as failed, never as done


# Docker's words and exit codes with no daemon, read from Docker 29.9.3 on 2026-12-18; older ones end a run with 125.
NO_SOCKET = ("failed to connect to the docker API at unix:///x/docker.sock; check if the path is correct and if the "
             "daemon is running: dial unix /x/docker.sock: connect: no such file or directory")
REFUSED = "Cannot connect to the Docker daemon at tcp://127.0.0.1:9. Is the docker daemon running?"


@pytest.mark.parametrize("said", [NO_SOCKET, REFUSED])
def test_docker_not_running_is_known_before_a_run(tmp_path, monkeypatch, said):
    monkeypatch.setattr(sb.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 1, "[]\n", said))
    for ask in (lambda box: box.run("x"), lambda box: box.image_exists("t"), lambda box: box.image_id("t")):
        with pytest.raises(sb.SandboxUnavailable, match="Docker isn't running"):
            ask(make(tmp_path))


def _docker_quits(said, code, then_down=True):
    """Docker answers the image check, and is gone (or not) once the run has ended."""
    ran = []

    def run(args, **kw):
        if args[1] == "run":
            ran.append(args)
            return subprocess.CompletedProcess(args, code, "", said)
        down = bool(ran) and then_down
        return subprocess.CompletedProcess(args, int(down), "[]", said if down else "")

    return run


@pytest.mark.parametrize("code", [1, 125])
@pytest.mark.parametrize("said", [NO_SOCKET, REFUSED])
def test_docker_quitting_before_the_run_is_said(tmp_path, monkeypatch, said, code):
    monkeypatch.setattr(sb.subprocess, "run", _docker_quits(said, code))
    box = make(tmp_path)
    with pytest.raises(sb.SandboxUnavailable, match="Docker isn't running"):
        box.run("x")
    assert box.audit.entries()[-1]["never_started"] is True


def test_code_that_prints_dockers_words_is_still_a_run(tmp_path, monkeypatch):
    """The text is the code's own, and Docker answers: the log must not say that no container ran."""
    monkeypatch.setattr(sb.subprocess, "run", _docker_quits(NO_SOCKET, 1, then_down=False))
    box = make(tmp_path)
    assert box.run("x").exit_code == 1
    assert [e["never_started"] for e in box.audit.entries() if e["event"] == "container_finished"] == [False]


def test_shutdown_removes_only_auras_containers_and_internal_network(tmp_path, monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        if args[1:4] == ["ps", "-a", "--format"]:
            return subprocess.CompletedProcess(args, 0, "one aura-run-123\ntwo aura-dev-egress\nthree postgres\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    monkeypatch.setattr(sb.subprocess, "run", run)
    audit = AuditLog(tmp_path / "audit.jsonl")
    sb.cleanup_aura_docker(audit)
    assert [c for c in calls if c[1:3] == ["rm", "-f"]] == [["docker", "rm", "-f", "one"], ["docker", "rm", "-f", "two"]]
    assert ["docker", "network", "rm", "aura-dev"] in calls
    assert all("three" not in c for c in calls)
    assert audit.entries()[-1]["event"] == "docker_cleanup"


def test_after_a_build_only_older_versions_of_that_aura_image_are_removed(tmp_path, monkeypatch):
    """The user, 2026-12-12: the drive is nearly full. A new build of one of Aura's images makes its
    lower versions unused, and they go; a same-version revision goes once a week old. A newer
    version (another checkout's), a tag of another shape (the user's own), the new one and every
    other image stay, and Docker's global prune is never run (cleanup_aura_docker's rule)."""
    from datetime import UTC, datetime

    calls = []
    listing = ("codex-0.171.0-claude-2.1.330-tools1\t2026-12-12 09:00:00 -0700 MST\n"
               "codex-0.160.0-claude-2.1.330\t2026-12-11 10:00:00 -0700 MST\n"
               "codex-0.171.0-claude-2.1.330-nocache1\t2026-11-20 10:00:00 -0700 MST\n"
               "codex-0.171.0-claude-2.1.330\t2026-12-10 10:00:00 -0700 MST\n"
               "codex-0.180.0-claude-2.1.330\t2026-11-01 10:00:00 -0700 MST\n"
               "debug\t2026-11-01 10:00:00 -0700 MST\n"
               "<none>\t2026-11-01 10:00:00 -0700 MST\n"
               "codex-0.150.0-claude-2.1.300\t2026-11-21 10:00:00 -0700 MST\n"
               "codex-0.171.0-claude-2.1.330-odd\tlast week\n")

    def run(args, **kw):
        calls.append(args)
        if args[1:3] == ["image", "ls"]:
            return subprocess.CompletedProcess(args, 0, listing, "")
        if args[1:3] == ["image", "rm"] and args[3].endswith("0.150.0-claude-2.1.300"):
            return subprocess.CompletedProcess(args, 1, "", "image is being used by running container")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(sb.subprocess, "run", run)
    audit = AuditLog(tmp_path / "audit.jsonl")
    now = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)
    gone = ["aura-dev:codex-0.160.0-claude-2.1.330", "aura-dev:codex-0.171.0-claude-2.1.330-nocache1"]
    assert sb.retire_old_images("docker", "aura-dev:codex-0.171.0-claude-2.1.330-tools1", audit, now=now) == gone
    tried = [c[3] for c in calls if c[1:3] == ["image", "rm"]]
    assert tried == [*gone, "aura-dev:codex-0.150.0-claude-2.1.300"]  # the newer 0.180.0 is never tried
    assert not any("prune" in c for c in calls)
    entry = audit.entries()[-1]
    assert entry["event"] == "docker_images_retired" and entry["removed"] == gone


@pytest.mark.parametrize("keep", ["python:3.12", "aura-deps:abc", "aura-dev", "postgres:aura-dev", "aura-dev:debug"])
def test_retiring_never_touches_an_image_aura_does_not_own(monkeypatch, keep):
    calls = []
    monkeypatch.setattr(sb.subprocess, "run", lambda args, **kw: calls.append(args))
    assert sb.retire_old_images("docker", keep) == [] and calls == []


def test_each_shape_matches_the_tag_aura_builds_today():
    from aura.developer import container as dc
    from aura.developer import web_reader as wr

    for image in (sb.DEFAULT_IMAGE, dc.IMAGE, wr.IMAGE):
        repository, _, tag = image.partition(":")
        assert sb.AURA_BUILT_IMAGES[repository].fullmatch(tag), image


def test_retiring_with_docker_down_does_nothing_and_raises_nothing(monkeypatch):
    def run(args, **kw):
        raise OSError("no docker")

    monkeypatch.setattr(sb.subprocess, "run", run)
    assert sb.retire_old_images("docker", "aura-web:new") == []


def test_each_image_aura_builds_retires_its_older_versions(tmp_path, monkeypatch):
    """The base sandbox, the Developer container and the web reader each retire after a build, and only then."""
    from aura.developer import container as dc
    from aura.developer import web_reader as wr

    retired = []
    present: set[str] = set()

    def run(args, **kw):
        if args[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(args, 0 if args[3] in present else 1, "", "No such image")
        if args[1] == "build":
            present.add(args[3])
        return subprocess.CompletedProcess(args, 0, "[]", "")

    for module in (sb, dc, wr):
        monkeypatch.setattr(module.subprocess, "run", run)
        monkeypatch.setattr(module, "retire_old_images", lambda docker, keep, audit=None: retired.append(keep) or [])
    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    monkeypatch.setattr(dc, "find_docker", lambda: "docker")
    box = make(tmp_path)
    box.ensure_image("docker")
    assert retired == [sb.DEFAULT_IMAGE]
    box.ensure_image("docker")  # already built: nothing to retire
    assert retired == [sb.DEFAULT_IMAGE]

    developer = dc.DevContainer(box, None, AuditLog(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(developer, "_network", lambda docker: "10.0.0.2")
    developer.ensure(lambda s: None)
    developer.ensure(lambda s: None)
    assert retired == [sb.DEFAULT_IMAGE, dc.IMAGE]

    reader = wr.WebReader.__new__(wr.WebReader)
    reader.audit = AuditLog(tmp_path / "audit.jsonl")
    reader._ensure("docker", lambda s: None)
    reader._ensure("docker", lambda s: None)
    assert retired == [sb.DEFAULT_IMAGE, dc.IMAGE, wr.IMAGE]

    # Aura's condition (2026-12-12): another checkout's build retires these images while this process
    # runs; the next use of each rebuilds it instead of failing on an image it remembered as ready.
    present.clear()
    box.ensure_image("docker")
    developer.ensure(lambda s: None)
    reader._ensure("docker", lambda s: None)
    assert {sb.DEFAULT_IMAGE, dc.IMAGE, wr.IMAGE} <= present


# ── live: try to break out of a real container ──────────────────────────────────────────────


def _docker_up() -> bool:
    try:
        return subprocess.run([find_docker(), "info"], capture_output=True, timeout=10).returncode == 0
    except (SandboxUnavailable, subprocess.SubprocessError, OSError):
        return False


def live(test):
    """Mark Docker-backed integration probes so offline audit suites never collect them."""
    test = pytest.mark.skipif(not _docker_up(), reason="Docker isn't running")(test)
    return pytest.mark.live(test)


@pytest.fixture
def box(tmp_path) -> Sandbox:
    s = make(tmp_path)
    (s.vault_dir / "budget.csv").write_text("item,amount\nrent,1200\nfood,450\nfun,150\n")
    return s


def py(box: Sandbox, code: str, files: tuple[str, ...] = ("budget.csv",)):
    with sb.vault_mount(box, list(files)) as staged:  # T3: a copy of the named files, never the Vault
        r = box.run(code, mounts=((staged.folder, "/vault"),), staged=True)
    assert not r.timed_out, r
    return r


@live
def test_runs_python_with_numpy_and_pandas_reading_the_vault(box):
    r = py(box, "import numpy as np, pandas as pd\nprint(pd.read_csv('/vault/budget.csv').amount.mean())")
    assert r.exit_code == 0 and r.stdout.strip() == "600.0", r


@live
def test_no_network_access(box):
    r = py(box, """
import socket
for target in [("1.1.1.1", 53), ("host.docker.internal", 80)]:
    try:
        socket.create_connection(target, timeout=3); print("CONNECTED", target)
    except OSError as e:
        print("blocked", type(e).__name__)
try:
    socket.getaddrinfo("example.com", 443); print("DNS OK")
except OSError:
    print("dns blocked")
""")
    assert "CONNECTED" not in r.stdout and "DNS OK" not in r.stdout, r.stdout
    assert r.stdout.count("blocked") == 3


@live
def test_vault_is_readable_but_read_only(box):
    r = py(box, """
print(open('/vault/budget.csv').readline().strip())
for p in ['/vault/budget.csv', '/vault/new.txt']:
    try:
        open(p, 'a').write('x'); print('WROTE', p)
    except OSError as e:
        print('refused', e.errno)
""")
    assert r.stdout.splitlines()[0] == "item,amount"
    assert "WROTE" not in r.stdout and r.stdout.count("refused") == 2
    assert sorted(p.name for p in box.vault_dir.iterdir()) == ["budget.csv"]
    assert (box.vault_dir / "budget.csv").read_text().endswith("fun,150\n")


@live
def test_the_vault_holds_only_the_named_files(box):
    (box.vault_dir / "neighbour.md").write_text("not asked for")
    listing = "import os\nprint(sorted(os.listdir('/vault')))"
    assert py(box, listing).stdout.strip() == "['budget.csv']"
    assert py(box, listing, files=()).stdout.strip() == "[]"  # nothing named: an empty /vault


@live
def test_root_filesystem_is_read_only_and_host_is_invisible(box):
    r = py(box, """
import os
for p in ['/etc/evil', '/usr/local/lib/evil.py', '/evil']:
    try:
        open(p, 'w').write('x'); print('WROTE', p)
    except OSError:
        print('refused')
open('/tmp/scratch', 'w').write('ok'); print('tmp ok')
print('host visible' if os.path.exists('/Users') else 'host hidden')
""")
    assert "WROTE" not in r.stdout and r.stdout.count("refused") == 3
    assert "tmp ok" in r.stdout and "host hidden" in r.stdout


@live
def test_runs_unprivileged_with_no_capabilities(box):
    r = py(box, """
import os
print(os.getuid(), os.getgid())
print([l for l in open('/proc/self/status') if l.startswith('CapEff')][0].split()[1])
""")
    uid_gid, cap_eff = r.stdout.splitlines()
    assert uid_gid == "65534 65534" and int(cap_eff, 16) == 0


@live
def test_file_descriptors_are_limited(box):
    r = py(box, "import resource\nprint(*resource.getrlimit(resource.RLIMIT_NOFILE))")
    assert r.stdout.strip() == "256 256"


@live
def test_memory_limit_is_enforced(box):
    r = py(box, "x = bytearray(1024 ** 3)\nprint('allocated 1 GB')")
    assert r.exit_code != 0 and "allocated" not in r.stdout


@live
def test_each_run_gets_a_fresh_disposable_container(box):
    py(box, "open('/tmp/state', 'w').write('left behind')")
    r = py(box, "import os; print(os.path.exists('/tmp/state'))")
    assert r.stdout.strip() == "False"


@live
def test_timeout_kills_the_container_and_leaves_nothing_behind(tmp_path):
    box = make(tmp_path, timeout=3)
    r = box.run("while True: pass")
    assert r.timed_out and r.seconds < 6
    leftover = subprocess.run(
        [find_docker(), "ps", "-aq", "--filter", f"name={r.container}"], capture_output=True, text=True
    )
    assert leftover.stdout.strip() == ""


@pytest.mark.parametrize("call", ["ensure_image", "image_exists", "developer", "web_reader"])
def test_a_hung_docker_inspect_ends_within_its_timeout(tmp_path, monkeypatch, call):
    """Every image inspect is bounded: a test image's lock, held around them, is never held for good,
    and the Developer container and web reader, which check their image on every use, never hang."""
    from aura.developer import container as dc
    from aura.developer import web_reader as wr

    seen = []

    def run(args, **kw):
        seen.append(kw.get("timeout"))
        raise subprocess.TimeoutExpired(args, kw.get("timeout") or 0)

    monkeypatch.setattr(sb.subprocess, "run", run)
    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    box = make(tmp_path)
    with pytest.raises(sb.SandboxUnavailable, match="didn't answer"):
        if call == "developer":
            dc.DevContainer(box, None, AuditLog(tmp_path / "audit.jsonl")).ensure(lambda s: None)
        elif call == "web_reader":
            reader = wr.WebReader.__new__(wr.WebReader)
            reader.audit = AuditLog(tmp_path / "audit.jsonl")
            reader._ensure("docker", lambda s: None)
        elif call == "ensure_image":
            box.ensure_image("docker")
        else:
            box.image_exists("aura-deps:x")
    assert seen == [sb.INSPECT_TIMEOUT]
