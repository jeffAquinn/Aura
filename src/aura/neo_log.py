"""The Neo Protocol's conversation and event history, kept in the Vault (neo-team-v2, H2).

Each Neo session appends masked events to `Aura_Vault/Neo_Logs/<YYYY-MM>/<session>.jsonl.gz` (one
gzip member per event, so appending never rewrites the file) and keeps a one-page summary,
`<session>.md`, beside it. Events cover Neo's turns, crew delegations and reports, Trinity's turns,
forwarded handoffs, and the user's decisions. `Neo_Logs` is left out of Neo's snapshot, so writing
here never looks like an outside Vault change.
"""

from __future__ import annotations

import gzip
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura.masking import PATTERNS_ONLY, Masker
from aura.neo_workflow import stage_labels

FOLDER = "Neo_Logs"
MAX_TEXT = 8_000  # characters of one message kept in the log
ENGINES = {"claude": "Claude Code", "codex": "Codex"}


class NeoLog:
    def __init__(self, vault_root: Path, masker: Masker | None = None):
        self.root = vault_root / FOLDER
        self.masker = masker or PATTERNS_ONLY
        self._lock = threading.Lock()

    def _base(self, session_id: str, created: str) -> Path:
        month = created[:7] if len(created) >= 7 else datetime.now(UTC).strftime("%Y-%m")
        return self.root / month / session_id

    def path(self, session_id: str, created: str) -> Path:
        return self._base(session_id, created).with_suffix(".jsonl.gz")

    def _clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.masker.mask(value)[:MAX_TEXT]
        if isinstance(value, list):
            return [self._clean(item) for item in value]
        if isinstance(value, dict):
            return {str(key): self._clean(item) for key, item in value.items()}
        return value

    def record(self, session_id: str, created: str, event: str, **fields: Any) -> None:
        """Append one masked event. A failure to log never stops the session."""
        entry = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "event": event,
                 **self._clean(fields)}
        try:
            with self._lock:
                path = self.path(session_id, created)
                path.parent.mkdir(parents=True, exist_ok=True)
                with gzip.open(path, "at", encoding="utf-8", compresslevel=9) as out:
                    out.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def events(self, session_id: str, created: str) -> list[dict[str, Any]]:
        path = self.path(session_id, created)
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except (OSError, ValueError):
            return []

    @staticmethod
    def _workflow(events: list[dict[str, Any]]) -> list[str]:
        """The workflow record's stage, tickets and each ticket's latest evidence (W3)."""
        label = stage_labels()
        tickets: dict[str, dict[str, Any]] = {}
        stage, latest = "", {}
        for e in events:
            if e["event"] == "workflow_ticket":
                tickets[e.get("id", "")] = dict(e)
            elif e["event"] == "workflow_move":
                if e.get("subject") in tickets:
                    tickets[e["subject"]]["stage"] = e.get("to_stage", "")
                else:
                    stage = e.get("to_stage", stage)
            elif e["event"] == "workflow_evidence":
                latest[e.get("ticket", "")] = e
        if not stage and not tickets:
            return []
        lines = ["", "## Workflow", "", f"- Stage: {label.get(stage, stage) or 'Intake'}."]
        for ticket_id, ticket in tickets.items():
            lines.append(f"- {ticket_id} {ticket.get('title', '')}: {label.get(ticket.get('stage', ''), '?')} "
                         f"(check: `{ticket.get('check', '')}`).")
            if (e := latest.get(ticket_id)) is not None:
                what = f" (`{e['command']}`)" if e.get("command") else f" from {e['actor']}" if e.get("actor") else ""
                lines.append(f"  Latest evidence: {e.get('id', '')}, {label.get(e.get('stage', ''), '')} "
                             f"{e.get('kind', '')} {e.get('status', '')}{what}.")
        return lines

    def summarize(self, session_id: str, created: str) -> Path | None:
        """Write the one-page summary from the events; returns its path."""
        events = self.events(session_id, created)
        if not events:
            return None
        start = next((e for e in events if e["event"] == "session_started"), events[0])
        engine = ENGINES.get(str(start.get("engine", "")), str(start.get("engine", "")) or "unknown")
        def count(name: str) -> int:
            return sum(e["event"] == name for e in events)

        verdicts: dict[str, str] = {}
        for e in events:
            for name, verdict in (e.get("verdicts") or {}).items():
                verdicts[name] = verdict
        applied = [line for e in events if e["event"] in ("decision", "kept_decision") for line in e.get("lines", [])]
        handoffs = [e.get("handoff", "") for e in events if e["event"] == "neo_turn" and e.get("handoff")]
        lines = [
            f"# Neo session {session_id}",
            "",
            f"- Started {start.get('at', '?')} on {engine}; last event {events[-1].get('at', '?')}.",
            (f"- Neo turns: {count('neo_turn')}. Trinity turns: {count('trinity_turn')}. "
             f"Handoffs forwarded: {len(handoffs)}."),
            f"- Review chain: {', '.join(f'{k} {v}' for k, v in verdicts.items()) or 'no verdicts recorded'}.",
        ]
        if any(e["event"] == "session_stopped" for e in events):
            kept = next(e for e in reversed(events) if e["event"] == "session_stopped").get("kept", False)
            lines.append("- Stopped" + (" with changes kept for review." if kept else "."))
        lines += ["", "## Decisions", "", *(f"- {line}" for line in applied)] if applied else []
        lines += self._workflow(events)
        if handoffs:
            lines += ["", "## Last forwarded handoff", "", handoffs[-1]]
        lines += ["", f"Full log: `{self.path(session_id, created).name}` (gzip, one JSON event per line)."]
        summary = self._base(session_id, created).with_suffix(".md")
        try:
            with self._lock:
                summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            return None
        return summary
