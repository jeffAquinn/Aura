"""The custom servers the user approved, and the pins of their tools (Sprint 7 phase 2a; mcp-host-design.md
section 4; R3).

One store, in Aura's data folder and not in the Vault (a Vault file could be changed by one approved
write): the list of connections and, for each, the tool definitions that were approved, each object whole
with its digest. It is the one thing `McpHost` loads tools from, so nothing is a tool of Aura's that wasn't
approved word for word.

It fails closed (Aura's answer 5). A file that is missing loads no connection, and so does one that can't be
read: there is no guess about a new install to get wrong. A record whose definitions no longer match their
digests isn't loaded either. Only the app's routes write here; no tool reads or writes it, and the token of a
server is never in it (that is the Keychain's)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura.audit import AuditLog
from aura.connections.mcp_host import (
    SERVER_ID,
    Server,
    canonical,
    changes,
    digest,
    pauses,
)
from aura.developer.computer import read_json_nofollow

log = logging.getLogger(__name__)

__all__ = ["PinStore", "Record", "changes", "pauses"]  # the last two are mcp_host's, kept under these names here

FILE, HISTORY = "custom-servers.json", "custom-servers-history"
KEEP = 50
MAX_FILE = 2 << 20
APPROVED, PAUSED = "approved", "paused"
MISMATCH = "its record no longer matches its pins"


@dataclass(frozen=True)
class Record:
    id: str
    name: str
    url: str
    state: str  # approved | paused
    tools: tuple[dict[str, Any], ...] = ()  # the approved definitions, each whole
    digests: tuple[str, ...] = ()  # one for each, in the same order
    approved_at: str = ""
    why: str = ""  # paused: the reason, in words
    listed: tuple[dict[str, Any], ...] = ()  # paused: what the server listed then, for the before and after

    def public(self) -> dict[str, Any]:
        """As the page is shown it: of each definition, its name and description as text, and nothing else."""
        found = changes(self.tools, self.listed) if self.state == PAUSED and self.listed else []
        return {"id": self.id, "name": self.name, "url": self.url, "state": self.state, "why": self.why,
                "approved_at": self.approved_at, "tools": [shown(tool) for tool in self.tools],
                "changes": [{"tool": str(c["tool"])[:120], "change": c["change"], "before": shown(c["before"]),
                             "after": shown(c["after"])} for c in found]}


def shown(definition: dict[str, Any] | None) -> dict[str, str] | None:
    """A definition as a page lists it: its name and its description, both text whatever the server sent."""
    if definition is None:
        return None
    described = definition.get("description")
    return {"name": str(definition.get("name"))[:120], "description": described[:2000] if isinstance(described, str) else ""}


MAX_KEPT = 16_384  # bytes of one listed definition kept with a pause, as canonical JSON
MAX_NEW = 20  # new tools named with a pause


def kept_for_the_page(pinned: tuple[dict[str, Any], ...], listed: list[dict[str, Any]] | None) -> tuple[dict[str, Any], ...]:
    """What is kept of a server's list when a connection is paused, for the before and after: the tools that
    were pinned, each whole if it is small enough, and the names of a few new ones. Never the whole list: a
    server could list more than the store reads back, and the store would then be unreadable."""
    names = {tool.get("name") for tool in pinned}
    theirs: dict[str, dict[str, Any]] = {}  # one entry for a pinned name, however often the server lists it: the last
    new: dict[str, dict[str, Any]] = {}
    for tool in listed or []:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            continue
        name = tool["name"][:120]
        if tool["name"] in names:
            try:
                small = len(canonical(tool).encode()) <= MAX_KEPT
            except (ValueError, TypeError, RecursionError):
                small = False
            theirs[tool["name"]] = tool if small else {"name": name, "description": "(changed; too large or too odd to keep here)"}
        elif len(new) < MAX_NEW:
            new.setdefault(name, {"name": name})
    return (*theirs.values(), *new.values())


class PinStore:
    def __init__(self, data_dir: Path, audit: AuditLog):
        self.path, self.history, self.audit = Path(data_dir) / FILE, Path(data_dir) / HISTORY, audit
        self._lock = threading.RLock()
        self._said_unreadable = False

    # ── reading ──────────────────────────────────────────────────────────────────────────────

    def state(self) -> str:
        """ok, or unreadable: there is a file and it isn't the store's. Then no connection is loaded."""
        with self._lock:
            return "ok" if self._read() is not None else "unreadable"

    def records(self) -> list[Record]:
        with self._lock:
            return self._read() or []

    def get(self, server_id: str) -> Record | None:
        return next((record for record in self.records() if record.id == server_id), None)

    def servers(self) -> list[Server]:
        """What McpHost loads: the approved connections whose definitions still match their pins."""
        return [Server(id=r.id, name=r.name, url=r.url, tools=r.tools) for r in self.records() if r.state == APPROVED]

    def _read(self) -> list[Record] | None:
        """The records, [] when there is no file, None when the file can't be read as the store's."""
        if not self.path.exists() and not self.path.is_symlink():
            return []
        found = read_json_nofollow(self.path, MAX_FILE)
        records = self._valid(found)
        if records is None and not self._said_unreadable:
            self._said_unreadable = True
            self.audit.record("mcp_store_unreadable", file=FILE)
        return records

    @staticmethod
    def _valid(found: Any) -> list[Record] | None:
        if not isinstance(found, dict) or found.get("version") != 1 or not isinstance(found.get("servers"), list):
            return None
        records: list[Record] = []
        for entry in found["servers"]:
            try:
                record = Record(
                    id=str(entry["id"]), name=str(entry["name"]), url=str(entry["url"]), state=str(entry["state"]),
                    tools=tuple(entry["tools"]), digests=tuple(entry["digests"]), approved_at=str(entry.get("approved_at", "")),
                    why=str(entry.get("why", "")), listed=tuple(entry.get("listed", ())))
            except (KeyError, TypeError):
                return None
            if (not SERVER_ID.fullmatch(record.id) or record.state not in (APPROVED, PAUSED) or any(r.id == record.id for r in records)
                    or not all(isinstance(t, dict) for t in (*record.tools, *record.listed))):
                return None
            if record.state == APPROVED and (len(record.tools) != len(record.digests) or any(
                    digest(tool) != pinned for tool, pinned in zip(record.tools, record.digests, strict=True))):
                record = replace(record, state=PAUSED, why=MISMATCH)  # never loaded: what is there isn't what was approved
            records.append(record)
        return records

    # ── writing (the app's routes only) ────────────────────────────────────────────────────────

    def approve(self, server_id: str, name: str, url: str, definitions: list[dict[str, Any]]) -> Record:
        """Pin these definitions and load the connection from the next turn. Replaces a record of the same id
        (a re-approval). Raises ValueError for an id that isn't one, OSError if it can't be saved."""
        if not SERVER_ID.fullmatch(server_id) or not definitions:
            raise ValueError("not a connection that can be approved")
        record = Record(id=server_id, name=name, url=url, state=APPROVED, tools=tuple(definitions),
                        digests=tuple(digest(d) for d in definitions), approved_at=datetime.now(UTC).isoformat(timespec="seconds"))
        with self._lock:
            records = [*(r for r in self._writable() if r.id != server_id), record]
            # On record first: no connection ever loads without its approval in the log. If the save then
            # fails, that is on record too and nothing changed.
            self.audit.record("mcp_approved", connection=server_id, tools=[str(d.get("name"))[:80] for d in definitions],
                              digests=[d[:16] for d in record.digests])
            try:
                self._save(records)
            except Exception as error:
                try:
                    self.audit.record("mcp_not_saved", connection=server_id, error=type(error).__name__)
                except OSError:
                    log.warning("an approval wasn't saved (%s) and that couldn't be audited", type(error).__name__)
                raise
        return record

    def pause(self, server_id: str, why: str, listed: list[dict[str, Any]] | None = None) -> Record | None:
        """Stop loading a connection: a pinned definition changed or is gone. Its tools unload at the next
        turn. Only a re-approval, through the audit again, brings it back."""
        with self._lock:
            records = self._writable()
            found = next((r for r in records if r.id == server_id), None)
            if found is None:
                return None
            paused = replace(found, state=PAUSED, why=why[:300], listed=kept_for_the_page(found.tools, listed))
            try:
                self._save([paused if r.id == server_id else r for r in records])
            except OSError:  # the pause matters more than its before and after: saved without what the server listed
                paused = replace(paused, listed=())
                self._save([paused if r.id == server_id else r for r in records])
        self.audit.record("mcp_paused", connection=server_id, why=why[:300])
        return paused

    def remove(self, server_id: str) -> bool:
        with self._lock:
            records = self._writable()
            if not any(r.id == server_id for r in records):
                return False
            self._save([r for r in records if r.id != server_id])
        self.audit.record("mcp_removed", connection=server_id)
        return True

    def _writable(self) -> list[Record]:
        """The records a change starts from. An unreadable file is put aside first, never written over."""
        records = self._read()
        if records is None:
            aside = self.path.with_name(f"{FILE}.unreadable-{_stamp()}")
            os.replace(self.path, aside)
            self._said_unreadable = False
            return []
        return records

    def _save(self, records: list[Record]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.history.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": 1, "changed": datetime.now(UTC).isoformat(timespec="seconds"),
                           "servers": [asdict(r) for r in sorted(records, key=lambda r: r.id)]}, indent=2) + "\n"
        if len(text.encode()) > MAX_FILE:  # more than is read back: saving it would make the store unreadable
            raise OSError("the custom servers' store would be larger than Aura reads")
        kept = self.history / f"{_stamp()}-{uuid.uuid4().hex[:8]}.json"
        temporary = self.path.with_name(f".{FILE}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(text, encoding="utf-8")
            os.chmod(temporary, 0o600)
            shutil.copyfile(temporary, kept)
            os.chmod(kept, 0o600)
            try:
                os.replace(temporary, self.path)
            except BaseException:
                kept.unlink(missing_ok=True)
                raise
        finally:
            temporary.unlink(missing_ok=True)
        try:
            for old in sorted(self.history.glob("*.json"), reverse=True)[KEEP:]:
                old.unlink(missing_ok=True)
        except OSError:
            log.warning("an older version of the custom servers' store couldn't be removed")


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
