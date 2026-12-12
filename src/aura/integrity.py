"""Proof of Integrity over everything Aura keeps (Trust Ledger B4 and T4, Aura's ruling 5, 2026-12-04).

- The audit log is the hash chain (`AuditLog.verify`).
- Each Neo_Logs session file is chained the same way (`NeoLog.verify`).
- A session's `workflow.json` is rewritten on every save, so it can't be chained: each save puts its
  hash in the audit chain (`ledger_anchor`, with the session and workflow id), and the file must still
  match the newest one. That holds for a shipped workflow's record (`workflow-N.json`) and a removed
  session's kept copy too, and an anchored record that is gone is a break.
- The change store is content-addressed: each kept content must match its name, and every change
  record (`agent_change`) is an audit entry, so it is in the chain.

It shows tampering; it doesn't prevent it. Nothing here writes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from aura.audit import AuditLog
from aura.changes import ChangeStore
from aura.neo_log import NeoLog

ANCHOR = "ledger_anchor"


def approved_intent(entries, binding, plan):
    """One chained user approval per workflow, never a replacement or a replay."""
    if len(entries) != 1:
        return False
    entry = entries[0]
    return ("prev" in entry and entry.get("by") == "user" and entry.get("actor") in ("aura", "user")
            and entry.get("binding") == binding and entry.get("plan") == plan)


def intent_anchors(audit: AuditLog, project: str, trace: str) -> list[str]:
    """Read a trace's ordered anchors only from an intact chain."""
    hashes = []

    def collect(entry):
        if (entry.get("event") == "plan_intent_anchor" and entry.get("project") == project
                and entry.get("trace") == trace):
            if entry.get("revision") != len(hashes) + 1:
                raise ValueError("Out-of-order intent revision")
            hashes.append(entry["digest"])

    if not audit.verify(seen=collect)["intact"]:
        raise ValueError("Audit chain broken")
    return hashes


def check(audit: AuditLog, neo_log: NeoLog | None, ledgers: Iterable[Path],
          changes: ChangeStore | None = None) -> dict[str, Any]:
    """The audit log's own report (its keys at the top level), plus `neo_logs`, `ledgers` and
    `changes`. `intact` is true only when all of them are. A workflow record is named by its session
    folder and its workflow id."""
    anchors: dict[tuple[str, str], str] = {}
    not_kept: set[str] = set()  # sessions whose records couldn't be kept when they ended (audited)

    def seen(e: dict[str, Any]) -> None:
        if e.get("event") == ANCHOR:
            anchors[(str(e.get("session")), str(e.get("workflow")))] = str(e.get("sha256"))
        elif e.get("event") == "hol_workflow_record_not_kept":
            not_kept.add(str(e.get("session")))

    report = audit.verify(seen=seen)
    neo = neo_log.verify() if neo_log is not None else {"files": 0, "chained": 0, "broken": []}
    found: set[tuple[str, str]] = set()
    broken: list[dict[str, Any]] = []
    for path in ledgers:
        try:
            data = path.read_bytes()
            key = (path.parent.name, str(json.loads(data).get("id")))
        except (OSError, ValueError, AttributeError):
            continue  # removed since it was listed, or not a record
        if key not in anchors:
            continue  # saved before anchors began
        found.add(key)
        if hashlib.sha256(data).hexdigest() != anchors[key]:
            broken.append({"session": key[0], "file": path.name, "why": "the workflow record changed after its last save"})
    broken += [{"session": session, "workflow": workflow, "why": "the workflow record is missing"}
               for session, workflow in anchors if (session, workflow) not in found and session not in not_kept]
    ledger = {"anchored": len(found), "broken": broken}
    kept = changes.verify() if changes is not None else {"kept": 0, "broken": []}
    return {**report, "intact": bool(report["intact"]) and not neo["broken"] and not broken and not kept["broken"],
            "neo_logs": neo, "ledgers": ledger, "changes": kept}
