"""Immutable masked revisions. Unanchored files never become a source of authority."""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from aura.audit import AuditLog
from aura.integrity import intent_anchors


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_identity(path: Path) -> str:
    """Match the approved Vault input without opening it during route selection."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return "absent"
    return digest([stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])


class IntentRevised(ValueError):
    """An intact, formerly current reference now has a newer revision."""


class IntentStore:
    def __init__(self, data: Path, project: str, audit: AuditLog):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", project):
            raise ValueError("Invalid project")
        self.root = data / "intent" / project
        self.project = project
        self.audit = audit

    @contextmanager
    def _locked(self, trace):
        if not isinstance(trace, str) or str(UUID(trace)) != trace:
            raise ValueError("Invalid trace")
        folder = self.root / trace
        for part in (self.root.parent, self.root, folder):
            if part.is_symlink():
                raise ValueError("Linked intent folder")
            part.mkdir(exist_ok=True, parents=True, mode=0o700)
        with open(os.open(folder / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            hashes = intent_anchors(self.audit, self.project, trace)
            if len(list(folder.glob("*.json"))) != len(hashes):
                raise ValueError("Missing or unanchored intent revision")
            last = None
            previous = ""
            for number, expected in enumerate(hashes, 1):
                path = folder / f"{number}.json"
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Invalid intent revision")
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError("Changed intent revision")
                last = json.loads(data)
                if last["previous"] != previous:
                    raise ValueError("Broken intent chain")
                previous = expected
            yield folder, hashes, last

    def save(self, record: dict, previous: str = "", parent: dict | None = None) -> dict:
        result = record["resolution"]
        trace, revision = result["Trace_ID"], result["revision"]
        if type(revision) is not int or revision < 1:
            raise ValueError("Invalid revision")
        if parent is not None:
            if revision != 1 or trace == parent["trace"]:
                raise ValueError("A fork needs a new trace")
            self.current(parent)
        payload = {"previous": previous, "parent": parent, "record": self.audit.masker.mask_value(record)}
        ref = {"trace": trace, "project": self.project, "revision": revision, "digest": digest(payload)}
        with self._locked(trace) as (folder, hashes, _):
            if revision == len(hashes) and hashes[-1] == ref["digest"]:
                return ref
            if revision != len(hashes) + 1 or previous != (hashes[-1] if hashes else ""):
                raise ValueError("Stale intent decision")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                tmp.write(canonical(payload))
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, folder / f"{revision}.json")
            self.audit.anchor_intent(ref)
            if intent_anchors(self.audit, self.project, trace) != [*hashes, ref["digest"]]:
                raise ValueError("Intent anchor missing")
        return ref

    def current(self, ref: dict) -> dict:
        if ref["project"] != self.project:
            raise ValueError("Foreign intent")
        with self._locked(ref["trace"]) as (_, hashes, last):
            number = ref["revision"]
            if type(number) is int and 0 < number < len(hashes) and hashes[number - 1] == ref["digest"]:
                raise IntentRevised("Intent has changed")
            if not last or type(number) is not int or number != len(hashes) or hashes[-1] != ref["digest"]:
                raise ValueError("Intent has changed")
            return last["record"]
