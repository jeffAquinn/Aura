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

CHANGES_FOLDER = "changes"  # in data_dir
MAX_AGE_DAYS = 90
MAX_BYTES = 2 * 1024**3
KINDS = {"create": "created", "modify": "changed", "delete": "deleted"}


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
            descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
