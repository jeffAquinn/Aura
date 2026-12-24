"""The Neo Protocol's conversation and event history, kept in the Vault (neo-team-v2, H2).

Each Neo session appends masked events to `Aura_Vault/Neo_Logs/<YYYY-MM>/<session>.jsonl.gz` (one
gzip member per event, so appending never rewrites the file) and keeps a one-page summary,
`<session>.md`, beside it. Events cover Neo's turns, crew delegations and reports, Trinity's turns,
forwarded handoffs, and the user's decisions. `Neo_Logs` is left out of Neo's snapshot, so writing
here never looks like an outside Vault change.

Proof of Integrity (Trust Ledger T4, Aura's ruling 5): each session file is a hash chain, like the
audit log: every event carries `prev`, and the session's head lives in `heads/` (the data folder,
which no agent reaches), so an edited, removed or cut-off event is found (`verify`).
"""

from __future__ import annotations

import gzip
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura.audit import GENESIS, check_chain, line_hash, read_head, write_head
from aura.masking import PATTERNS_ONLY, Masker
from aura.neo_workflow import stage_labels

FOLDER = "Neo_Logs"
MAX_TEXT = 8_000  # characters of one message kept in the log
ENGINES = {"claude": "Claude Code", "codex": "Codex"}


class NeoLog:
    def __init__(self, vault_root: Path, masker: Masker | None = None, heads: Path | None = None,
                 wrote: Callable[[str, Path, bytes, bytes], None] | None = None):
        # Security T4i-2: called with (session id, path, the file's bytes now, its bytes after) before
        # each write here, for the lineage records. If it raises OSError, nothing is written.
        self.wrote = wrote
        self.root = vault_root / FOLDER
        self.masker = masker or PATTERNS_ONLY
        self.heads = heads  # each session's newest hash; None: chained without heads (cut-offs not found)
        self._lock = threading.Lock()
        self._last: dict[Path, str] = {}  # each file's newest line's hash, read from the file on first use

    def _head(self, path: Path) -> Path | None:
        return self.heads / (path.name.removesuffix(".jsonl.gz") + ".head") if self.heads is not None else None

    @staticmethod
    def _rows(path: Path) -> list[str]:
        with gzip.open(path, "rt", encoding="utf-8", newline="\n") as handle:
            return [line.rstrip("\n") for line in handle if line.strip()]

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
        if fields.get("intent"):
            # The log needs only references to the private intent record.
            fields["intent"] = {k: fields["intent"][k] for k in
                                ("version", "plan", "reference", "resolution", "mapping", "number", "constraints", "roots")
                                if k in fields["intent"]}
        entry = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "event": event,
                 **self._clean(fields)}
        try:
            with self._lock:
                path = self.path(session_id, created)
                path.parent.mkdir(parents=True, exist_ok=True)
                if path not in self._last:
                    try:
                        rows = self._rows(path) if path.exists() else []
                        self._last[path] = line_hash(rows[-1]) if rows else GENESIS
                    except (OSError, EOFError, ValueError):  # cut short by a crash: keep logging, chained
                        head = self._head(path)  # from the head; verify reports the unreadable part
                        self._last[path] = (read_head(head) if head is not None else None) or GENESIS
                entry["prev"] = self._last[path]
                line = json.dumps(entry, ensure_ascii=False)
                member = gzip.compress((line + "\n").encode("utf-8"), compresslevel=9)  # one more gzip member
                if self.wrote is not None:
                    before = path.read_bytes() if path.exists() else b""
                    self.wrote(session_id, path, before, before + member)
                with open(path, "ab") as out:
                    out.write(member)
                self._last[path] = line_hash(line)
                if (head := self._head(path)) is not None:
                    write_head(head, self._last[path])
        except (OSError, EOFError, ValueError):
            pass

    def events(self, session_id: str, created: str) -> list[dict[str, Any]]:
        path = self.path(session_id, created)
        try:
            with self._lock, gzip.open(path, "rt", encoding="utf-8") as handle:  # never half of an append
                return [json.loads(line) for line in handle if line.strip()]
        except (OSError, EOFError, ValueError):
            return []

    def verify(self) -> dict[str, Any]:
        """Proof of Integrity for every session file: how many, how many chained events, and each
        broken one (the session, and the line and reason as `check_chain` gives them)."""
        with self._lock:  # a record landing between the rows and the head would look like a break
            return self._verify()

    def _verify(self) -> dict[str, Any]:
        files = chained = 0
        broken: list[dict[str, Any]] = []
        paths = sorted(self.root.glob("*/*.jsonl.gz")) if self.root.is_dir() else []
        if self.heads is not None and self.heads.is_dir():
            present = {path.name.removesuffix(".jsonl.gz") for path in paths}
            broken += [{"session": head.stem, "line": 0, "ts": "", "why": "its log file is missing"}
                       for head in sorted(self.heads.glob("*.head")) if head.stem not in present]
        for path in paths:
            files += 1
            head = self._head(path)
            session = path.name.removesuffix(".jsonl.gz")
            try:
                rows = [row.encode("utf-8") for row in self._rows(path)]
            except (OSError, EOFError, ValueError):
                broken.append({"session": session, "line": 0, "ts": "", "why": "the file can't be read to its end"})
                continue
            result = check_chain(rows, read_head(head) if head is not None else None)
            chained += result["chained"]
            if result["broken_at"]:
                broken.append({"session": session, **result["broken_at"]})
        return {"files": files, "chained": chained, "broken": broken}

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
            # What the crew said in Create's own turn, read from his engine's stream: advice, and words his
            # container could have written. The review that counts is in the workflow's evidence below.
            (f"- Crew in Create's turn (advisory): "
             f"{', '.join(f'{k} {v}' for k, v in verdicts.items()) or 'no verdicts recorded'}."),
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
                text = ("\n".join(lines) + "\n").encode("utf-8")
                if self.wrote is not None:  # made from the session's events
                    self.wrote(session_id, summary, self.path(session_id, created).read_bytes(), text)
                summary.write_bytes(text)
        except OSError:
            return None
        return summary
