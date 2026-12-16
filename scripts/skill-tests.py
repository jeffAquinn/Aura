"""Run one skill's own tests in its sandbox image, the way the Workshop's audit does, never on the host.

    uv run python scripts/skill-tests.py skills/best_practices
    uv run python scripts/skill-tests.py skills/best_practices --require test_note_
    uv run python scripts/skill-tests.py --probe

For writing a skill in skills/ (ticket T1 of best-practices-plan.md): skill code and its tests never
run on the host (CLAUDE.md). This hands test_skill.py to Aura's Sandbox: no network, a read-only
root, the skill folder mounted read-only at /skill, no Vault, a small /tmp, user nobody. A skill's
tests build any vault they need in /tmp. It approves, installs and deploys nothing: the Skills Inbox
and the Workshop's audit remain the only way a skill reaches Aura.

A skill with dependencies needs the image the Workshop builds for it, so it is left to the audit.
It accepts only a real folder directly inside this checkout's skills/. `--require` also fails unless a
test with that prefix ran, so a ticket's check can't pass before its tests exist. `--probe` runs a
built-in probe the same way, and passes only when the container proves isolated from inside.
Exit 0 when every test passed, 1 when any failed or no result came back, 2 when the skill was refused
or Docker isn't available: nothing is ever run on the host instead.

A run is read by skills.read_test_results, the audit's own rule: a timeout, a crash, a second
result line or no tests at all is never a pass.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

from aura.audit import AuditLog
from aura.skills import TESTS, SkillError, load_manifest, read_test_results
from aura.tools.sandbox import Sandbox, SandboxUnavailable, find_docker

SKILLS = Path(__file__).resolve().parent.parent / "skills"
IMAGE = "aura-sandbox:1"  # the base image: Python and nothing else, as a skill without dependencies runs
TIMEOUT = 120.0
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # what reaches the terminal: no escape sequences
_INVISIBLE = {"Cf", "Cs", "Zl", "Zp"}  # bidi overrides, zero-width, line-separator and lone surrogate characters


# What a skill's tests must find from inside the container. Each assertion fails if the run had more access.
PROBE_TESTS = '''
import os, pathlib, socket

def test_there_is_no_network():
    net = pathlib.Path("/sys/class/net")  # the kernel's tunnel stubs are listed in every container, always down
    up = [p.name for p in net.iterdir() if p.is_dir() and int((p / "flags").read_text(), 16) & 1]
    assert up == ["lo"], up
    assert len(open("/proc/net/route").read().splitlines()) <= 1, "there is a route out"
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=3).close()
    except OSError:
        return
    raise AssertionError("a connection left the container")

def test_the_host_is_not_visible():
    for path in ("/Users", "/host", "/host_mnt", "/var/run/docker.sock", "/run/docker.sock"):
        assert not os.path.exists(path), path
    allowed = {"/", "/proc", "/dev", "/sys", "/tmp", "/skill", "/etc/hosts", "/etc/hostname", "/etc/resolv.conf"}
    mounts = {line.split()[4] for line in open("/proc/self/mountinfo")}
    others = [m for m in mounts if m not in allowed and not m.startswith(("/proc/", "/dev/", "/sys/"))]
    assert not others, others
    kinds = {line.split()[4]: line.split(" - ")[1].split()[0] for line in open("/proc/self/mountinfo")}
    assert kinds.get("/tmp", "tmpfs") == "tmpfs", "/tmp is " + kinds["/tmp"]

def test_it_runs_unprivileged():
    status = dict(line.split(":", 1) for line in open("/proc/self/status") if ":" in line)
    assert os.getuid() != 0 and os.geteuid() != 0
    assert int(status["CapEff"], 16) == 0 and int(status["CapBnd"], 16) == 0
    assert status["NoNewPrivs"].strip() == "1"

def test_the_skill_folder_is_read_only():
    assert os.statvfs("/skill").f_flag & os.ST_RDONLY, "/skill isn't mounted read-only"  # not just another owner's
    for path in ("/skill/new.txt", "/skill/skill.py"):
        try:
            open(path, "a").close()
        except OSError:
            continue
        raise AssertionError(path + " could be written")

def test_the_root_is_read_only():
    assert os.statvfs("/").f_flag & os.ST_RDONLY, "the root isn't mounted read-only"
    for path in ("/new.txt", "/usr/new.txt", "/etc/new.txt"):
        try:
            open(path, "w").close()
        except OSError:
            continue
        raise AssertionError(path + " could be written")
'''
PROBES = ("test_there_is_no_network", "test_the_host_is_not_visible", "test_it_runs_unprivileged",
          "test_the_skill_folder_is_read_only", "test_the_root_is_read_only")


def shown(text: object) -> str:
    """Text from inside the container, safe to print: control characters (bar newline and tab) and
    invisible formatting characters escaped, so nothing hides, reorders or rewrites what is shown."""
    text = _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", str(text))
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in _INVISIBLE else c for c in text)


def docker_answers() -> None:
    """SandboxUnavailable unless Docker's server answers: by its exit code, since its wording changes."""
    try:
        asked = subprocess.run([find_docker(), "version", "--format", "{{.Server.Version}}"], capture_output=True,
                               text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        raise SandboxUnavailable("Docker didn't answer.") from error
    if asked.returncode != 0 or not asked.stdout.strip():
        raise SandboxUnavailable("Docker isn't running.")


def skill_folder(given: Path) -> Path:
    """The skill folder a path names. SkillError unless it is a real folder directly inside skills/."""
    path = Path(os.path.abspath(given))  # `..` is taken out before anything is followed
    if SKILLS.is_symlink() or not path.parent.exists() or path.parent.resolve() != SKILLS.resolve():
        raise SkillError(f"it must be a folder directly inside {SKILLS}")
    if path.is_symlink():
        raise SkillError("it is a link, not a folder")
    return SKILLS.resolve() / path.name


def probe_skill(root: Path) -> Path:
    folder = root / "probe"
    folder.mkdir()
    (folder / "skill.toml").write_text('name = "probe"\nversion = "1.0.0"\npurpose = "Shows what a skill test can reach."\n')
    (folder / "skill.py").write_text("def run(args):\n    return None\n")
    (folder / "test_skill.py").write_text(PROBE_TESTS)
    return folder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, nargs="?", help="a skill folder, such as skills/best_practices")
    parser.add_argument("--require", metavar="PREFIX", help="fail unless a test whose name starts with this ran")
    parser.add_argument("--probe", action="store_true", help="check the container's isolation from inside it")
    args = parser.parse_args(argv)
    if args.probe == (args.folder is not None) or (args.probe and args.require is not None):
        parser.error("name a skill folder, or --probe on its own")
    if args.require is not None and not args.require.strip():
        parser.error("--require needs a prefix")  # an empty one would match every test
    with tempfile.TemporaryDirectory(prefix="aura-skill-tests-") as scratch:
        name = "probe" if args.probe else args.folder.name
        try:
            folder = probe_skill(Path(scratch)) if args.probe else skill_folder(args.folder)
            name, manifest = folder.name, load_manifest(folder)
        except (SkillError, OSError, SyntaxError, ValueError, RecursionError, MemoryError) as error:
            print(f"skill-tests: {shown(name)} refused: {shown(error)}", file=sys.stderr)
            return 2
        if manifest["dependencies"]:
            print(f"skill-tests: {name} has dependencies ({', '.join(manifest['dependencies'])}); its image "
                  "is built by the Workshop's audit, so run its tests there.", file=sys.stderr)
            return 2
        audit = AuditLog(Path(scratch) / "audit.jsonl")  # a developer run: kept out of Aura's own log
        sandbox = Sandbox(IMAGE, Path(scratch), TIMEOUT, audit)
        try:
            docker_answers()
            # The Workshop's own test harness, in the base image, which is local and never fetched.
            run = sandbox.run(TESTS, image=IMAGE, mounts=((folder, "/skill"),), vault=False, pull_never=True)
        except SandboxUnavailable as error:
            print(f"skill-tests: {error} The tests need it, so nothing was run.", file=sys.stderr)
            return 2
    results = read_test_results(run)
    names = [r["name"] for r in results]
    failed = [r for r in results if r["status"] != "passed"]
    missing = [f"{probe} did not run" for probe in PROBES if args.probe and probe not in names]
    if args.require is not None and not any(n.startswith(args.require) for n in names):
        missing.append(f"no test named {args.require}* ran")
    for result in results:
        print(f"{'ok' if result['status'] == 'passed' else 'FAILED'} {shown(result['name'])}")
    for result in failed:
        print(f"\n--- {shown(result['name'])}\n{shown(result.get('detail', ''))}")
    for line in missing:
        print(f"FAILED {shown(line)}")
    print(f"\n{name}: {len(results) - len(failed)} passed, {len(failed) + len(missing)} failed (in {IMAGE}, no network)")
    return 1 if failed or missing else 0


if __name__ == "__main__":
    sys.exit(main())
