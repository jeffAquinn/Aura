"""Operator console for the supervised pilot. No agent has a tool for these commands."""

import argparse
import fcntl
import hashlib
import json
import os
import secrets
import sys
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

import httpx
from pydantic import ValidationError

from aura.agency import pilot
from aura.agency import qualification as qa
from aura.config import Settings


def decode(raw):
    def unique(items):
        obj = dict(items)
        if len(items) != len(obj):
            raise ValueError("Duplicate field")
        return obj

    return json.loads(raw, object_pairs_hook=unique)


def junit(path):
    """A JUnit XML report as (digest, {test id: True passed, False failed or errored, None skipped})."""
    raw = path.read_bytes()
    # No entity definitions, in any encoding: a NUL byte means a wide encoding hid them from this check.
    if len(raw) > 5_000_000 or any(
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
    from shutil import rmtree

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
    if action in ("assess", "start", "review", "finish"):
        data = decode(args.file.read_bytes())
        if action in ("assess", "start"):
            offer = pilot.Offer.model_validate(data)
            if action == "assess":
                return offer.card()
        if action == "review":
            proof = pilot.prove(junit(args.before), junit(args.after))
    with ledger(root) as state:
        if action == "start":
            return pilot.start(state, offer, qa.route_for(settings), confirm)
        if action == "review":
            return pilot.review(
                state,
                args.scope,
                pilot.Review.model_validate(data),
                proof,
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
        if action == "review":
            command.add_argument("--before", type=Path, required=True)
            command.add_argument("--after", type=Path, required=True)
    sub.add_parser("promote").add_argument("principle", choices=pilot.PRINCIPLES)
    sub.add_parser("snapshot")
    status = sub.add_parser("status")
    status.add_argument("--reserve", type=int, default=0)
    status.add_argument("--required", type=int, default=0)
    args = parser.parse_args()
    settings = Settings.from_env()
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
        httpx.HTTPError,
    ) as error:
        parser.exit(2, f"Hold: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
