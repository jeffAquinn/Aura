"""The change store (Trust Ledger B1, T5; approved by Aura 2026-12-04).

Every agent write to the Vault (Aura's file tools, and Neo's Ship for each file) first keeps the
file's earlier content here, in `data_dir/changes/`: content-addressed by SHA-256, files 0600 and
folders 0700, outside the Vault so Neo's container never sees it. Each write is recorded as an
`agent_change` audit entry, so it is in the Observer and in the hash chain (B4).

Retention is 90 days or 2 GB, whichever comes first, oldest first. The log is append-only, so an
expiry is its own entry (`agent_change_expired`) rather than an edit of the change's record.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from aura.audit import AuditLog
from aura.holds import REFUSAL

CHANGES_FOLDER = "changes"  # in data_dir
MAX_AGE_DAYS = 90
MAX_BYTES = 2 * 1024**3
KINDS = {"create": "created", "modify": "changed", "delete": "deleted"}
ABSENT = "absent"  # the state an Undo confirms when the file is no longer there


def _lines(data: bytes | None) -> int | None:
    return None if data is None else len(data.splitlines())


class ChangeStore:
    def __init__(self, root: Path, audit: AuditLog, max_age_days: int = MAX_AGE_DAYS, max_bytes: int = MAX_BYTES):
        self.root, self.audit = root, audit
        self.max_age, self.max_bytes = max_age_days * 86400, max_bytes
        self._lock = threading.Lock()

    def path(self, digest: str) -> Path:
        return self.root / digest[:2] / digest

    def _folder(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)

    def keep(self, data: bytes) -> str:
        """Keep `data` once, by its hash; content kept again counts as new for retention."""
        digest = hashlib.sha256(data).hexdigest()
        blob = self.path(digest)
        with self._lock:
            self._folder(self.root)
            self._folder(blob.parent)
            if blob.exists():
                os.utime(blob)
                return digest
            tmp = blob.with_name(f".{digest}.{uuid.uuid4().hex[:8]}.tmp")
            descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "wb") as out:
                out.write(data)
            os.replace(tmp, blob)
        return digest

    def content(self, digest: str | None) -> bytes | None:
        """The kept content, or None when there is none or it has expired."""
        if not digest:
            return None
        try:
            return self.path(digest).read_bytes()
        except OSError:
            return None

    def record(self, path: str, kind: str, before: bytes | None, after: bytes | None, **context: Any) -> str:
        """Keep the earlier content and record the change. `kind` is the Vault's (create, modify,
        delete) or already the record's (created, changed, deleted). `context`: the actor, when not
        the current one, and the session, tickets, `by` and so on, where there are any."""
        change_id = "c-" + uuid.uuid4().hex[:12]
        self.audit.record("agent_change", id=change_id, path=path, kind=KINDS.get(kind, kind),
                          before_sha256=self.keep(before) if before is not None else None,
                          after_sha256=hashlib.sha256(after).hexdigest() if after is not None else None,
                          lines_before=_lines(before), lines_after=_lines(after), **context)
        return change_id

    def _blobs(self) -> list[tuple[float, int, Path]]:
        found = []
        for blob in self.root.glob("??/*") if self.root.is_dir() else []:
            if blob.name.startswith("."):
                continue
            try:
                info = blob.stat()
            except OSError:
                continue
            found.append((info.st_mtime, info.st_size, blob))
        return sorted(found)

    def sweep(self, now: float | None = None) -> list[str]:
        """Expire content past 90 days, then the oldest until the store is within 2 GB. Returns the
        hashes expired, oldest first; each is recorded as `agent_change_expired`."""
        now = time.time() if now is None else now
        expired: list[str] = []
        with self._lock:
            blobs = self._blobs()
            total = sum(size for _, size, _ in blobs)
            for mtime, size, blob in blobs:
                why = "90 days" if now - mtime > self.max_age else "size limit" if total > self.max_bytes else ""
                if not why:
                    break  # oldest first: everything after is newer and fits
                try:
                    blob.unlink()
                except OSError:
                    continue
                total -= size
                expired.append(blob.name)
                self.audit.record("agent_change_expired", sha256=blob.name, bytes=size, why=why, actor="aura")
        return expired

    def verify(self) -> dict[str, Any]:
        """Each kept content must still match the hash it is named by."""
        kept, broken = 0, []
        for _, _, blob in self._blobs():
            kept += 1
            try:
                if hashlib.sha256(blob.read_bytes()).hexdigest() != blob.name:
                    broken.append({"sha256": blob.name, "why": "the kept content no longer matches its hash"})
            except OSError:
                continue
        return {"kept": kept, "broken": broken}


# ── the user's actions on a change (B2, T6): Undo and Edit ─────────────────────────────────────────


class ChangeError(Exception):
    """Why a change can't be undone or edited. `status` is the HTTP status the server answers with."""

    def __init__(self, message: str, status: int, **detail: Any):
        super().__init__(message)
        self.status, self.detail = status, detail


def find(audit: AuditLog, change_id: str) -> dict[str, Any] | None:
    """The change record with this id, or None."""
    return next((e for e in audit.scan() if e.get("event") == "agent_change" and e.get("id") == change_id), None)


def _current(vault: Any, path: str, reading: bool = False) -> tuple[bytes | None, str | None]:
    """The file now. `reading` only to show it: a change in a folder no tool may write can still be seen."""
    target = vault.resolve(path) if reading else vault.writable(path)
    data = target.read_bytes() if target.is_file() else None
    return data, hashlib.sha256(data).hexdigest() if data is not None else None


def _refuse_held(vault: Any, path: str, *content: bytes | None, digests: tuple[str | None, ...] = (),
                 missing_ok: bool = False) -> None:
    """Security T4: a change record is another way to a file's bytes. If the file's path, its bytes now
    or its earlier bytes are held, nothing of the change is returned, in a reply or in a conflict's detail."""
    policy = vault.policy()  # no fallback: a vault that can't say what is held shows nothing (Aura's L5)
    if not policy.restricted:
        return
    target = vault.resolve(path)
    # `missing_ok`: only for an undo of a deletion, which returns no bytes and writes a new file (the
    # write is asked again, as a new file). To show a change, a file that isn't there stays withheld.
    if (any(data is not None and policy.blocks(target, data) for data in content)
            or any(digest and policy.matches(target, digest, missing_ok=missing_ok) for digest in digests)):
        raise ChangeError(REFUSAL, 403)


def _text(data: bytes | None) -> str | None:
    """Text, or None when absent or binary (the Ship card's rule: a NUL early on, or not UTF-8)."""
    if data is None or b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def describe(vault: Any, record: dict[str, Any]) -> dict[str, Any]:
    """A change with its earlier content and the content now (text, or None when binary or absent)."""
    store: ChangeStore = vault.changes
    earlier = store.content(record.get("before_sha256"))
    data, digest = _current(vault, record["path"], reading=True)
    _refuse_held(vault, record["path"], earlier, data, digests=(record.get("before_sha256"),))
    return {"change": record, "earlier": _text(earlier),
            "earlier_expired": record.get("before_sha256") is not None and earlier is None,
            "current": _text(data), "current_sha256": digest}


def undo(vault: Any, record: dict[str, Any], confirm_sha256: str | None = None) -> str:
    """Restore the content from before `record`, exactly. If the file is no longer what the agent
    left, nothing is written unless the user confirmed the state they saw (`confirm_sha256`)."""
    store: ChangeStore = vault.changes
    path, before = record["path"], record.get("before_sha256")
    data, digest = _current(vault, path)
    _refuse_held(vault, path, data, digests=(before,), missing_ok=data is None)
    if before is None and data is None:  # the agent created it, and it's already gone
        return f"'{path}' is already gone."
    state = digest or ABSENT
    if digest != record.get("after_sha256") and confirm_sha256 != state:
        raise ChangeError(f"'{path}' changed after this change. Look at it now, then confirm the undo.", 409,
                          current=_text(data), current_sha256=state)
    change = {"by": "user", "undoes": record["id"]}
    if before is None:  # the agent created it: undoing removes it
        return vault.delete(path, change=change)
    earlier = store.content(before)
    if earlier is None:
        raise ChangeError(f"The earlier content of '{path}' expired (kept 90 days or up to 2 GB).", 410)
    if data is None:
        return vault.write_atomic(path, earlier, change=change)
    return vault.write_atomic(path, earlier, overwrite=True, expected_sha256=digest, change=change)


def edit(vault: Any, record: dict[str, Any], content: str, expected_sha256: str | None) -> str:
    """Save the user's own version of the file `record` changed, over the state they saw."""
    data, digest = _current(vault, record["path"])
    _refuse_held(vault, record["path"], data)
    if data is not None and _text(data) is None:
        raise ChangeError(f"'{record['path']}' isn't text, so it can't be edited here. Undo it instead.", 400)
    if digest != expected_sha256:
        raise ChangeError(f"'{record['path']}' changed since you opened it. Look at it again first.", 409,
                          current=_text(data), current_sha256=digest)
    return vault.write_atomic(record["path"], content, overwrite=data is not None, expected_sha256=digest,
                              change={"by": "user", "edits": record["id"]})


def listing(audit: AuditLog, store: ChangeStore | None, limit: int = 200, actor: str = "", session: str = "",
            path: str = "") -> list[dict[str, Any]]:
    """The Observer's Changes view (B2, T8): change records, newest first, filtered by actor, session or
    path (part of it), each with its latest flag, whether its earlier content has expired, and the
    Undo or Edit that followed it, if any. One pass over the log."""
    records: list[dict[str, Any]] = []
    flags: dict[str, str] = {}
    followed: dict[str, str] = {}
    for e in audit.scan():
        event = e.get("event")
        if event == "agent_change":
            records.append(e)
            for key in ("undoes", "edits"):
                if e.get(key):
                    followed[str(e[key])] = f"{'undone' if key == 'undoes' else 'edited'} by {e['id']}"
        elif event == "change_flagged":
            flags[str(e.get("change"))] = str(e.get("note", ""))
    out = []
    for r in reversed(records):
        if actor and str(r.get("actor", "")).lower() != actor.lower():
            continue
        if session and r.get("session") != session:
            continue
        if path and path.lower() not in str(r.get("path", "")).lower():
            continue
        before = r.get("before_sha256")
        gone = before is not None and store is not None and not store.path(before).is_file()
        out.append({**r, "flag": flags.get(r["id"]), "earlier_expired": gone, "followed_by": followed.get(r["id"])})
        if len(out) >= limit:
            break
    return out
