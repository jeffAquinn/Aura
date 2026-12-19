"""N4: the image a plan's approved packages are installed in (create-full-cycle-2026-12-09.md)."""

import hashlib
import io
import json
import subprocess
import threading
import zipfile
from datetime import UTC, datetime

import httpx
import pytest

from aura.developer import needs_image as ni
from aura.developer.container import SandboxUnavailable

BASE = "sha256:" + "a" * 64
MADE = "sha256:" + "b" * 64


def packed(*names):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name in names:
            archive.writestr(name, "x = 1\n")
    return out.getvalue()


WHEEL = packed("openpyxl/cell.py", "py.typed", "openpyxl-3.1.5.dist-info/METADATA", "openpyxl-3.1.5.data/purelib/extra/a.py")
PACKAGE = {"name": "openpyxl", "version": "3.1.5", "file": "openpyxl-3.1.5-py2.py3-none-any.whl", "url": "https://files.pythonhosted.org/x/openpyxl.whl",
           "sha256": hashlib.sha256(WHEEL).hexdigest(), "licence": "MIT", "findings": []}
SITE = "/usr/local/lib/python3.11/dist-packages"
INFO = f"{SITE}/openpyxl-3.1.5.dist-info"
CLEAN = f"C /usr\nC /usr/local\nC /usr/local/lib\nC /usr/local/lib/python3.11\nC {SITE}\nA {SITE}/openpyxl\nA {SITE}/openpyxl/cell.py\nA /wheels\n" \
        f"A {SITE}/py.typed\nA {SITE}/extra\nA {SITE}/extra/a.py\nA {INFO}\nA {INFO}/METADATA\nA {INFO}/RECORD\nA {INFO}/INSTALLER\nA {INFO}/REQUESTED\n"


class Docker:
    """Stands for the docker command: what each call is answered, and every call it got."""

    def __init__(self, changed=CLEAN, install=0, base=BASE, label=None, slow=()):
        self.slow = slow
        self.calls, self.changed, self.install, self.base, self.label = [], changed, install, base, label
        self.staged = {}

    def __call__(self, *args, timeout=60):
        self.calls.append(args)
        if args[0] in self.slow:
            raise SandboxUnavailable("Docker didn't answer in time.")
        code, out, err = 0, "", ""
        if args[:2] == ("image", "inspect"):
            if args[2].startswith(ni.REPOSITORY):
                code, out = (0, f"{MADE} {self.label}") if self.label else (1, "")
                err = "" if self.label else "No such image"
            else:
                out = f"{self.base} linux/arm64"
        elif args[0] == "run":
            folder = next(a for a in args if a.endswith(":/wheels:ro")).removesuffix(":/wheels:ro")
            from pathlib import Path

            self.staged = {p.name: p.read_bytes() for p in Path(folder).iterdir()}
            code, err = self.install, "no matching distribution" if self.install else ""
        elif args[0] == "diff":
            out = self.changed
        elif args[0] == "commit":
            out = MADE + "\n"
        return subprocess.CompletedProcess(args, code, out, err)

    def named(self, verb):
        return [c for c in self.calls if c[0] == verb]


def build(docker, tmp_path, recipe=None, fetch=lambda package: WHEEL):
    return ni.build(recipe or ni.recipe([PACKAGE], BASE, "linux/arm64"), docker, fetch, tmp_path)


def test_the_digest_covers_the_base_the_platform_and_every_file():
    first = ni.recipe([PACKAGE], BASE, "linux/arm64")
    digests = {ni.digest(r) for r in (
        first, ni.recipe([PACKAGE], MADE, "linux/arm64"), ni.recipe([PACKAGE], BASE, "linux/amd64"),
        ni.recipe([PACKAGE | {"sha256": "0" * 64}], BASE, "linux/arm64"),
        ni.recipe([PACKAGE | {"version": "3.1.6"}], BASE, "linux/arm64"))}
    assert len(digests) == 5
    other = PACKAGE | {"name": "et-xmlfile"}
    assert ni.digest(ni.recipe([PACKAGE, other], BASE, "x")) == ni.digest(ni.recipe([other, PACKAGE], BASE, "x"))
    assert ni.tag(first) == f"{ni.REPOSITORY}:{ni.digest(first)[:32]}"
    assert json.loads(json.dumps(first)) == first  # it is stored in plan.json


def test_it_is_built_offline_from_the_approved_files_alone(tmp_path):
    docker = Docker()
    assert build(docker, tmp_path) == (MADE, True)
    run = docker.named("run")[0]
    assert run[run.index("--network") + 1] == "none" and BASE in run and "--rm" not in run
    for flag in ("--no-index", "--no-deps", "--require-hashes", "--only-binary=:all:", "--no-compile"):
        assert flag in run
    assert docker.staged == {PACKAGE["file"]: WHEEL, "pins.txt": f"openpyxl==3.1.5 --hash=sha256:{PACKAGE['sha256']}\n".encode()}
    commit = " ".join(docker.named("commit")[0])
    assert "USER 1000" in commit and ni.digest(ni.recipe([PACKAGE], BASE, "linux/arm64")) in commit
    assert docker.named("rm") and not list(tmp_path.iterdir())  # no container and no staged file is left


def test_a_file_that_isnt_the_approved_one_is_never_installed(tmp_path):
    docker = Docker()
    with pytest.raises(SandboxUnavailable, match="isn't the one you approved"):
        build(docker, tmp_path, fetch=lambda package: b"another file")
    assert not docker.named("run") and not list(tmp_path.iterdir())


@pytest.mark.parametrize("line", [
    f"C {SITE}/requests/api.py", f"D {SITE}/requests/api.py", "C /usr/local/bin/pytest", "A /usr/local/bin/make",
    "A /usr/local/bin/MAKE", "A /etc/ld.so.preload", "A /work/conftest.py", f"A {SITE}/late.pth", "C /usr/bin", "?",
    f"A {SITE}/sitecustomize.py", f"A {SITE}/../../../../etc/x",
    f"A {SITE}/setuptools/__init__.py", f"A {SITE}/PIP/x.py", f"A {SITE}/yaml.py",
    f"A {SITE}/openpyxl/unread.py", f"A {INFO}/entry_points.txt", f"A {SITE}/other-1.0.dist-info/RECORD"])
def test_an_install_that_touches_the_base_image_saves_no_image(tmp_path, line):
    docker = Docker(changed=CLEAN + line + "\n")
    with pytest.raises(SandboxUnavailable, match="changed more than it may"):
        build(docker, tmp_path)
    assert not docker.named("commit") and docker.named("rm")


def test_only_a_command_the_package_declares_is_allowed(tmp_path):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("openpyxl/cell.py", "x = 1\n")
        archive.writestr("openpyxl-3.1.5.dist-info/entry_points.txt", "[console_scripts]\nsheet-tool = openpyxl:main\n[a.plugin]\nother-tool = x:y\n")
        # Another package's description, carried inside: pip makes no command from it (code review).
        archive.writestr("openpyxl/_vendor/wheel-0.46.3.dist-info/entry_points.txt", "[console_scripts]\nvendored-tool = wheel:main\n")
    wheel = out.getvalue()
    recipe = ni.recipe([PACKAGE | {"sha256": hashlib.sha256(wheel).hexdigest()}], BASE, "linux/arm64")
    files = f"C {SITE}\nA {SITE}/openpyxl\nA {SITE}/openpyxl/cell.py\nA {INFO}\nA {INFO}/entry_points.txt\nA {INFO}/RECORD\nC /usr/local/bin\n"
    inside = f"{SITE}/openpyxl/_vendor"
    files += f"A {inside}\nA {inside}/wheel-0.46.3.dist-info\nA {inside}/wheel-0.46.3.dist-info/entry_points.txt\n"
    declared = files + "A /usr/local/bin/sheet-tool\n"
    assert build(Docker(changed=declared), tmp_path, recipe, lambda _p: wheel) == (MADE, True)
    for undeclared in ("unheard-of-tool", "other-tool", "Sheet-Tool", "vendored-tool"):
        with pytest.raises(SandboxUnavailable, match=f"changed more than it may.*{undeclared}"):
            build(Docker(changed=declared + f"A /usr/local/bin/{undeclared}\n"), tmp_path, recipe, lambda _p: wheel)
    with pytest.raises(SandboxUnavailable, match="left out.*sheet-tool"):
        build(Docker(changed=files), tmp_path, recipe, lambda _p: wheel)


@pytest.mark.parametrize("changed", ["", "A /wheels\n", CLEAN.replace(f"A {SITE}/openpyxl/cell.py\n", ""), CLEAN.replace(f"A {INFO}/METADATA\n", "")])
def test_an_install_that_leaves_something_out_saves_no_image(tmp_path, changed):
    """pip can end well and have installed nothing (Aura's review of N4, 2026-12-18)."""
    docker = Docker(changed=changed)
    with pytest.raises(SandboxUnavailable, match="left out"):
        build(docker, tmp_path)
    assert not docker.named("commit") and docker.named("rm")


def test_a_failed_install_saves_no_image(tmp_path):
    docker = Docker(install=1)
    with pytest.raises(SandboxUnavailable, match="no matching distribution"):
        build(docker, tmp_path)
    assert not docker.named("commit") and docker.named("rm") and not list(tmp_path.iterdir())


def test_a_slow_cleanup_costs_neither_the_image_nor_the_real_reason(tmp_path):
    assert build(Docker(slow=("rm",)), tmp_path) == (MADE, True) and not list(tmp_path.iterdir())
    with pytest.raises(SandboxUnavailable, match="no matching distribution"):
        build(Docker(install=1, slow=("rm",)), tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_build_cut_off_is_swept_like_every_other_container(tmp_path):
    from aura.tools.sandbox import AURA_CONTAINER_PREFIXES

    docker = Docker()
    build(docker, tmp_path)
    run = docker.named("run")[0]
    assert run[run.index("--name") + 1].startswith(AURA_CONTAINER_PREFIXES)


def test_another_base_than_the_approved_one_is_refused(tmp_path):
    docker = Docker(base=MADE)
    with pytest.raises(SandboxUnavailable, match="Create's own image changed"):
        build(docker, tmp_path)
    assert not docker.named("run")


def test_the_image_is_built_once_and_known_by_its_digest(tmp_path):
    recipe = ni.recipe([PACKAGE], BASE, "linux/arm64")
    docker = Docker(label=ni.digest(recipe))
    assert build(docker, tmp_path, recipe) == (MADE, False) and not docker.named("run")
    docker = Docker(label="f" * 64)  # the tag is there, and the image under it is another
    assert build(docker, tmp_path, recipe) == (MADE, True) and docker.named("run")


def test_only_the_index_s_own_file_host_is_asked(monkeypatch):
    for url in ("http://files.pythonhosted.org/x.whl", "https://example.com/x.whl"):
        with pytest.raises(SandboxUnavailable, match="couldn't be fetched"):
            ni.fetch(PACKAGE | {"url": url})
    asked = []
    monkeypatch.setattr(httpx, "Client", lambda **_: _Client(asked))
    assert ni.fetch(PACKAGE) == WHEEL and asked == [PACKAGE["url"]]


REAL = httpx.Client


class _Client:
    def __init__(self, asked): self.asked = asked
    def __enter__(self): return self
    def __exit__(self, *_): return False

    def stream(self, _method, url, **_):
        self.asked.append(url)
        return REAL(transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=WHEEL))).stream("GET", url)


def test_old_images_of_other_goals_are_removed_and_no_others():
    keep, old, young = (f"{ni.REPOSITORY}:{c * 32}" for c in "abc")
    rows = f"{keep}\t2026-01-01 10:00:00 +0000 UTC\n{old}\t2026-10-01 10:00:00 +0000 UTC\n{young}\t2026-12-17 10:00:00 +0000 UTC\n" \
           f"{ni.REPOSITORY}:mine\t2026-01-01 10:00:00 +0000 UTC\n{old}\tno date\n"
    removed = []

    def docker(*args, timeout=60):
        if args[:2] == ("image", "rm"):
            removed.append(args[2])
        return subprocess.CompletedProcess(args, 0, rows, "")

    now = datetime(2026, 12, 18, tzinfo=UTC)
    ni.retire(docker, {keep, old}, now=now)  # a kept session's goal still names it
    assert not removed
    ni.retire(docker, {keep}, now=now)
    assert removed == [old]

    def slow(*args, timeout=60): raise SandboxUnavailable("Docker didn't answer in time.")
    ni.retire(slow, {keep}, now=now)  # it can wait for the next approval


def _box(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from aura.audit import AuditLog
    from aura.developer import container as dc

    box = dc.DevContainer(SimpleNamespace(), SimpleNamespace(), AuditLog(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(box, "ensure_image", lambda _status: "docker")
    monkeypatch.setattr(dc.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    return dc, box


def test_a_check_runs_on_the_goals_image_or_not_at_all(monkeypatch, tmp_path):
    dc, box = _box(monkeypatch, tmp_path)
    ran = []
    monkeypatch.setattr(dc, "execute_check", lambda argv, *_a, **_k: ran.append(argv) or dc.CheckOutcome("passed", 0, ""))
    wanted = ni.recipe([PACKAGE], BASE, "linux/arm64")
    monkeypatch.setattr(box, "needs_image", lambda recipe, on_status=None: MADE if recipe == wanted else pytest.fail("another recipe"))
    box.run_check(tmp_path, "true", 5, threading.Event(), needs=wanted)
    box.run_check(tmp_path, "true", 5, threading.Event())
    assert MADE in ran[0] and dc.IMAGE not in ran[0] and dc.IMAGE in ran[1]
    log = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [e.get("needs_image") for e in log if e["event"] == "container_started"] == [MADE, None]

    def broken(*_a, **_k): raise SandboxUnavailable("no image was made")
    monkeypatch.setattr(box, "needs_image", broken)
    outcome = box.run_check(tmp_path, "true", 5, threading.Event(), needs=wanted)
    assert outcome.status == "interrupted" and "no image was made" in outcome.output and len(ran) == 2


def test_no_engine_run_can_be_given_the_packages():
    """Aura's ruling 1 on N4: an engine's container holds its sign-in and what the user allowed it."""
    import inspect

    from aura.developer.container import DevContainer

    for method in (DevContainer.run, DevContainer._run_engine, DevContainer.argv):
        assert not {"needs", "image"} & set(inspect.signature(method).parameters)

