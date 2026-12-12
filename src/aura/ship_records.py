"""W8b: the server's record of every commit the user's Allow made (Ship).

The pre-push checks read this record, not the commit message: anyone who can write to the history
can write a message, but only Aura's server writes here (Aura's data folder, outside the Vault).
Each record says whether the commit was the reviewed revision or shipped unreviewed with the user's
override reason, and whether Aura's architect review is required."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aura.vault_git import VaultRepo


class ShipRecords:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def add(self, commit: str, *, reviewed: bool, snapshot: str, session: str, tickets: list[str],
            override: str = "", architect_review_required: bool = False, security_checked: bool = False,
            approved_by: str = "User", intent: dict | None = None) -> None:
        row = {"commit": commit, "reviewed": reviewed, "snapshot": snapshot, "session": session,
               "approved_by": approved_by,
               "tickets": tickets, "override": override.strip()[:500],
               "architect_review_required": architect_review_required, "security_checked": security_checked,
               "at": datetime.now(UTC).isoformat(timespec="seconds")}
        if intent:
            row["intent"] = intent
        with self._lock:
            data = self._read()
            data[commit] = row
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            tmp.replace(self.path)

    def all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return self._read()


def prepush_report(repo: VaultRepo, ships: ShipRecords) -> dict[str, Any]:
    """Dozer's pre-push checks (W8b): each commit GitHub doesn't have yet must have a Ship record,
    be reviewed, need no architect review, and have been checked by security_controls. Anything else
    is listed for the user to confirm."""
    commits, confirm, records = [], [], ships.all()
    unpushed = repo.unpushed()
    for sha, subject in unpushed:
        record = records.get(sha)
        if record is None:
            status, why = "no_record", "not made by Aura's Allow (no Ship record)"
        elif not record.get("reviewed"):
            status, why = "unreviewed", f"shipped unreviewed: {record.get('override') or 'no reason recorded'}"
        elif record.get("architect_review_required"):
            status, why = "architect", "touches the Security Governor, approvals, the sandbox or Keychain: Aura's architect review"
        elif not record.get("security_checked"):  # fail closed: no answer is not a clean answer
            status, why = "unchecked", "security_controls didn't check it at Review (not installed, failed, or the diff was too large)"
        else:
            status, why = "reviewed", ""
        commits.append({"commit": sha, "short": sha[:7], "subject": subject[:120], "status": status, "why": why})
        if status != "reviewed":
            confirm.append(sha)
    return {"head": unpushed[-1][0] if unpushed else None, "commits": commits, "needs_confirmation": confirm,
            "clear": not confirm}

