"""Operator console for the supervised pilot. No agent has a tool for these commands."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import signal
import stat
import sys
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from shutil import rmtree
from xml.etree import ElementTree

import httpx
from pydantic import ValidationError

from aura.agency import pilot
from aura.agency import qualification as qa
from aura.audit import AuditLog
from aura.config import Settings
from aura.developer.container import IMAGE, REPORT_LIMIT, clear_reports, run_report
from aura.tools.sandbox import SandboxUnavailable, find_docker, inspect_image
from aura.tools.vault import BUILD_OUTPUT


def decode(raw):
    def unique(items):
        obj = dict(items)
        if len(items) != len(obj):
            raise ValueError("Duplicate field")
        return obj

    return json.loads(raw, object_pairs_hook=unique)


def parse_report(raw):
    """A JUnit XML report as (digest, {test id: True passed, False failed or errored, None skipped})."""
    # No entity definitions, in any encoding: a NUL byte means a wide encoding hid them from this check.
    if len(raw) > REPORT_LIMIT or any(
        x in raw for x in (b"<!DOCTYPE", b"<!ENTITY", b"\x00")
    ):
        raise ValueError("Unsupported test report")
    try:
        cases = list(ElementTree.fromstring(raw).iter("testcase"))
    except ElementTree.ParseError:
        raise ValueError("Unreadable test report") from None
    tests = {}
    for case in cases:
        name = f"{case.get('classname', '')}::{case.get('name') or ''}"
        if not case.get("name") or name in tests:
            raise ValueError("Unnamed or repeated test in report")
        kinds = {child.tag for child in case}
        tests[name] = (
            False
            if kinds & {"failure", "error"}
            else None
            if "skipped" in kinds
            else True
        )
    if not tests:
        raise ValueError("Empty test report")
    return hashlib.sha256(raw).hexdigest(), tests


SKIPPED = BUILD_OUTPUT | {
    ".git"
}  # never copied, never counted: the sandbox drops caches too


def snapshot_tree(source, target, limit=500_000_000):
    """Copy a job's code to a private folder and return the digest of exactly what was copied.
    Links are copied as links, never followed. Anything else that isn't a file or folder is refused."""
    if source.is_symlink() or not source.is_dir():
        raise ValueError("The code to test must be a real folder")
    digest, size = hashlib.sha256(), 0
    target.mkdir(mode=0o700)
    for folder, dirs, files in os.walk(source):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED)
        here = Path(folder)
        # A worktree's or submodule's .git is a file that names a path on this Mac: left out too.
        for name in sorted(dirs + [f for f in files if f not in SKIPPED]):
            path = here / name
            rel = path.relative_to(source)
            info = path.lstat()
            mode = info.st_mode
            if stat.S_ISLNK(mode):
                link = os.readlink(path)
                os.symlink(link, target / rel)
                entry = b"link\0" + link.encode()
                dirs[:] = [d for d in dirs if d != name]
            elif stat.S_ISDIR(mode):
                (target / rel).mkdir(mode=0o700)
                entry = b"dir"
            elif stat.S_ISREG(mode):
                if size + info.st_size > limit:  # by its size, before a byte is read
                    raise ValueError("The code to test is too large for the sandbox")
                content = hashlib.sha256()
                with path.open("rb") as read, (target / rel).open("xb") as write:
                    while chunk := read.read(1 << 20):
                        size += len(chunk)
                        if size > limit:  # it grew while it was copied
                            raise ValueError(
                                "The code to test is too large for the sandbox"
                            )
                        content.update(chunk)
                        write.write(chunk)
                (target / rel).chmod(0o700 if mode & 0o100 else 0o600)
                entry = (b"exec\0" if mode & 0o100 else b"file\0") + content.digest()
            else:
                raise ValueError(
                    "The code to test holds something that isn't a file, folder or link"
                )
            digest.update(str(rel).encode() + b"\0" + entry + b"\n")
    return digest.hexdigest()


def sandbox_ready():
    docker = find_docker()
    if inspect_image(docker, IMAGE).returncode != 0:
        raise ValueError(
            "The Developer container isn't prepared: start a build in Aura once, with Docker running"
        )
    return docker


def plain(text):
    """Job output for the operator's terminal: no control characters, which could redraw the screen."""
    return "".join(c if c in "\n\t" or c.isprintable() else "?" for c in text)


COPY = "prove-"  # a job's private copy in the Agency folder, while its run lasts


@contextmanager
def sandbox_runs(root):
    """Docker, for one `check` or `prove` at a time, with a killed run's leftovers removed first."""
    with os.fdopen(
        os.open(root / ".prove.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600),
        "r+",
    ) as lock:
        fcntl.flock(
            lock, fcntl.LOCK_EX | fcntl.LOCK_NB
        )  # one at a time, so what's left over is nobody's
        docker = sandbox_ready()
        clear_reports(docker)
        for left in root.glob(COPY + "*"):
            if left.is_dir() and not left.is_symlink():
                rmtree(left, ignore_errors=True)
        yield docker


def run_side(root, docker, side, source, scope, command, timeout, audit):
    """Run the job's tests on a private copy of one folder: (code digest, raw report, run outcome)."""
    work = Path(tempfile.mkdtemp(dir=root, prefix=COPY))
    try:
        tree = snapshot_tree(source, work / "src")
        outcome, raw = run_report(docker, work / "src", command, timeout, audit.record)
    finally:
        rmtree(work, ignore_errors=True)
    report = hashlib.sha256(raw).hexdigest() if raw else None
    # Digests and the run's status only: never the command, its output or a test name.
    audit.record("agency_report_run", actor="operator", side=side, scope_sha256=scope, tree_sha256=tree,
                 report_sha256=report, status=outcome.status, exit_code=outcome.exit_code, seconds=outcome.seconds)  # fmt: skip
    if outcome.status not in ("passed", "failed") or not raw:
        print(plain(outcome.output), file=sys.stderr)
        hint = outcome.problem
        if outcome.status == "timed_out":
            hint = "The sandbox has no network: a command that tries to download something waits until the timeout."
        elif outcome.status in ("passed", "failed"):
            hint = "The command must write a JUnit XML report to $AURA_REPORT."
        raise ValueError(
            f"The {side} run left no report ({outcome.status}). {hint}".strip()
        )
    return tree, raw, outcome


def check_job(root, scope, code, command, timeout, audit):
    """Before a job is accepted: can the client's tests run in the sandbox at all? `start` needs this."""
    if not re.fullmatch(r"[a-f0-9]{64}", scope):
        raise ValueError("The scope must be its SHA-256 digest")
    with ledger(root):
        pass  # makes the private folder that holds the lock
    # Cleared and saved while the sandbox is held, so an older check can't overwrite a newer one's result.
    with sandbox_runs(root) as docker:
        with ledger(root) as state:
            state.setdefault("fits", {}).pop(scope, None)
        tree, raw, outcome = run_side(
            root, docker, "check", code, scope, command, timeout, audit
        )
        if outcome.status != "passed":  # it names a missing package
            print(plain(outcome.output), file=sys.stderr)
        fit = pilot.fit(
            parse_report(raw),
            tree,
            hashlib.sha256(command.encode()).hexdigest(),
            clean=outcome.status == "passed",
        ).model_dump()
        with ledger(root) as state:
            state.setdefault("fits", {})[scope] = fit
    if fit["failing"]:
        print(
            "Read why those tests failed: every one must pass after your fix, or the job can't close.",
            file=sys.stderr,
        )
    return fit


def prove_job(root, scope, before, after, command, timeout, route, audit):
    """Run the job's tests on both revisions in the sandbox and record what came out. Only this
    writes a proof: `review` takes no report from anyone."""

    def held(state):
        active = state["active"]
        if (
            not active
            or active["scope_sha256"] != scope
            or not qa.qualified(state["runs"], route)
        ):
            raise ValueError("Inactive scope or qualification expired")

    # From here the job has no proof and no review until these runs succeed: a deliverable whose
    # new run fails can't be closed on an earlier one's.
    with ledger(root) as state:
        held(state)
        state["proof"] = state["review"] = None
    with sandbox_runs(root) as docker:
        runs = []
        for side, source in (("before", before), ("after", after)):
            tree, raw, outcome = run_side(
                root, docker, side, source, scope, command, timeout, audit
            )
            if side == "after" and outcome.status != "passed":
                print(plain(outcome.output), file=sys.stderr)
                raise ValueError("The after run did not exit cleanly")
            runs.append((tree, parse_report(raw)))
        (old_tree, old), (new_tree, new) = runs
        proof = pilot.prove(
            old, new, (old_tree, new_tree), hashlib.sha256(command.encode()).hexdigest()
        ).model_dump()
        with ledger(root) as state:
            held(state)
            state["proof"] = {"scope_sha256": scope} | proof
            state["review"] = None
    return proof


def show(value):
    print(json.dumps(value, indent=2, sort_keys=True))


def confirm(card):
    show(card)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    code = secrets.token_hex(3)
    return (
        input(
            f"After reviewing this exact card, type {code} to approve or Enter to deny: "
        )
        == code
    )


def write_json(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            json.dump(obj, tmp, sort_keys=True, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


@contextmanager
def ledger(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        root.is_symlink()
        or root.stat().st_uid != os.getuid()
        or root.stat().st_mode & 0o077
    ):
        raise ValueError("Agency storage requires a private owner-only directory")
    path = root / "ledger.json"
    with os.fdopen(
        os.open(root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_symlink():
            raise ValueError("Invalid ledger path")
        state = (
            decode(path.read_bytes())
            if path.exists()
            else {
                "runs": [],
                "active": None,
                "Resolution": [],
                "Knowledge": {},
                "Work_Logs": [],
            }
        )
        before = json.dumps(state)
        yield state
        if before != json.dumps(state):
            write_json(path, state)


def snapshot(root, state):
    # A single rename publishes all three views, with no arbitrary destination paths.
    staging = Path(tempfile.mkdtemp(dir=root))
    destination = root / ("records-" + secrets.token_hex(8))
    try:
        for name in ("Resolution", "Knowledge", "Work_Logs"):
            directory = staging / name
            directory.mkdir(mode=0o700)
            write_json(directory / "records.json", state[name])
        staging.rename(destination)
    finally:
        if staging.exists():
            rmtree(staging)
    return {"snapshot": str(destination)}


def qualify(root, role, route):
    run = {
        "id": secrets.token_hex(12),
        "created": datetime.now(UTC).isoformat(),
        "version": qa.VERSION,
        "role": role,
        "route": route,
        "cases": qa.challenge(),
    }
    request = qa.packet(run["cases"])
    if role != "Aura" and not sys.stdin.isatty():
        raise ValueError("Use a human-operated terminal for independent role evidence")
    # Commit an incomplete attempt first. A timeout or interruption invalidates a prior pass.
    with ledger(root) as state:
        state["runs"].append(run)
    if role == "Aura":
        raw = qa.local_reply(route, request)
    else:
        show({"role": role, "configured_engine": route["developer"], "packet": request})
        raw = input(
            f"Paste {role}'s first JSON reply from a separate tool-free review: "
        )
        if not confirm(
            {
                "attestation": f"I witnessed {role} on {route['developer']} answer this fresh packet "
                "without tools, answer keys, hints or retries.",
                "attempt": run["id"],
            }
        ):
            raise ValueError("Unconfirmed role evidence")
    reply = decode(raw)
    result = qa.grade(run["cases"], reply)
    with ledger(root) as state:
        current = next(r for r in reversed(state["runs"]) if r["role"] == role)
        if current["id"] != run["id"]:
            raise ValueError("Attempt superseded")
        if "error" not in result:
            current["reply"] = reply
        current["source"] = "local-model" if role == "Aura" else "operator-attested"
    return result


def execute(args, root, settings):
    action = args.action
    if action == "channels":
        return pilot.CHANNELS
    if action == "qualify":
        return qualify(root, args.role, qa.route_for(settings))
    if action == "check":
        return check_job(root, args.scope, args.code, args.command, args.timeout,
                         AuditLog(settings.audit_log))  # fmt: skip
    if action == "prove":
        return prove_job(root, args.scope, args.before, args.after, args.command, args.timeout,
                         qa.route_for(settings), AuditLog(settings.audit_log))  # fmt: skip
    if action in ("assess", "start", "review", "finish"):
        data = decode(args.file.read_bytes())
        if action in ("assess", "start"):
            offer = pilot.Offer.model_validate(data)
            if action == "assess":
                return offer.card()
    with ledger(root) as state:
        if action == "start":
            return pilot.start(state, offer, qa.route_for(settings), confirm)
        if action == "review":
            return pilot.review(
                state,
                args.scope,
                pilot.Review.model_validate(data),
                qa.route_for(settings),
                confirm,
            )
        if action == "finish":
            return pilot.finish(
                state, args.scope, pilot.Outcome.model_validate(data), confirm
            )
        if action == "promote":
            return pilot.promote(state, args.principle, confirm)
        if action == "snapshot":
            return snapshot(root, state)
        report = pilot.summary(state, args.reserve, args.required)
        try:
            report["qualified"] = qa.qualified(state["runs"], qa.route_for(settings))
        except ValueError:
            report["qualified"] = False
        report["trials"] = [
            {
                "role": r["role"],
                "created": r["created"],
                "route": r["route"],
                "source": r.get("source", "incomplete"),
                **qa.grade(r["cases"], r.get("reply")),
            }
            for r in state["runs"]
        ]
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("channels")
    sub.add_parser("qualify").add_argument("role", choices=qa.ROLES)
    for action in ("assess", "start", "review", "finish"):
        command = sub.add_parser(action)
        if action in ("review", "finish"):
            command.add_argument("scope")
        command.add_argument("file", type=Path)
    check = sub.add_parser("check")
    check.add_argument("scope")
    check.add_argument("--code", type=Path, required=True)
    check.add_argument("--command", required=True)
    check.add_argument("--timeout", type=float, default=600)
    prove = sub.add_parser("prove")
    prove.add_argument("scope")
    prove.add_argument("--before", type=Path, required=True)
    prove.add_argument("--after", type=Path, required=True)
    prove.add_argument("--command", required=True)
    prove.add_argument("--timeout", type=float, default=600)
    sub.add_parser("promote").add_argument("principle", choices=pilot.PRINCIPLES)
    sub.add_parser("snapshot")
    status = sub.add_parser("status")
    status.add_argument("--reserve", type=int, default=0)
    status.add_argument("--required", type=int, default=0)
    args = parser.parse_args()
    for ended in (
        signal.SIGTERM,
        signal.SIGHUP,
    ):  # a closed terminal still removes a job's copy and container
        signal.signal(ended, lambda number, _frame: sys.exit(128 + number))
    settings = Settings.from_env()
    if problem := settings.start_problem():  # off the Mac: the wrong disk, or no store for Aura's keys
        parser.error(problem)
    root = Path.home() / "Library/Application Support/Aura/Agency"
    try:
        if root.resolve().is_relative_to(settings.vault_dir.resolve()):
            raise ValueError("Agency storage must be outside the Vault")
        result = execute(args, root, settings)
        show(result)
        return 1 if result.get("passed") is False else 0
    except ValidationError as error:
        parser.exit(
            2,
            "Incompatible fields: "
            + ", ".join(str(e["loc"]) for e in error.errors(include_input=False))
            + "\n",
        )
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        EOFError,
        SandboxUnavailable,
        httpx.HTTPError,
    ) as error:
        parser.exit(2, f"Hold: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
