"""Proof of Integrity over everything Aura keeps (Trust Ledger B4 and T4, Aura's ruling 5, 2026-12-04).

- The audit log is the hash chain (`AuditLog.verify`).
- Each Neo_Logs session file is chained the same way (`NeoLog.verify`).
- A session's `workflow.json` is rewritten on every save, so it can't be chained: each save puts its
  hash in the audit chain (`ledger_anchor`), and the file must still match the newest one.
- The change store is content-addressed: each kept content must match its name, and every change
  record (`agent_change`) is an audit entry, so it is in the chain.

It shows tampering; it doesn't prevent it. Nothing here writes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from aura.audit import AuditLog
from aura.changes import ChangeStore
from aura.neo_log import NeoLog

ANCHOR = "ledger_anchor"


def check(audit: AuditLog, neo_log: NeoLog | None, ledgers: Iterable[Path],
          changes: ChangeStore | None = None) -> dict[str, Any]:
    """The audit log's own report (its keys at the top level), plus `neo_logs`, `ledgers` and
    `changes`. `intact` is true only when all of them are. A workflow record is named by its session
    folder."""
    anchors: dict[str, str] = {}
    report = audit.verify(seen=lambda e: anchors.__setitem__(str(e.get("session")), str(e.get("sha256")))
                          if e.get("event") == ANCHOR else None)
    neo = neo_log.verify() if neo_log is not None else {"files": 0, "chained": 0, "broken": []}
    anchored, broken = 0, []
    for path in ledgers:
        session = path.parent.name
        if session not in anchors:
            continue  # saved before anchors began
        anchored += 1
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue  # removed since it was listed
        if digest != anchors[session]:
            broken.append({"session": session, "why": "the workflow record changed after its last save"})
    ledger = {"anchored": anchored, "broken": broken}
    kept = changes.verify() if changes is not None else {"kept": 0, "broken": []}
    return {**report, "intact": bool(report["intact"]) and not neo["broken"] and not broken and not kept["broken"],
            "neo_logs": neo, "ledgers": ledger, "changes": kept}
