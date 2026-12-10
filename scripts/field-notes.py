"""Field notes in the Claude Code skill ports (ticket F7; docs: field-notes-design.md in the Vault).

    uv run python scripts/field-notes.py propose <port> "what was learned" [--remove N ...]
    uv run python scripts/field-notes.py apply <port>
    uv run python scripts/field-notes.py --check

`propose` leaves a request for Aura's server. The server reads the port itself, audits the exact
change and shows it on an Audit Card in Aura.app (open the Workshop). Approve or Deny there.
`apply` writes the change only when the audit log holds an approval for exactly the change it would
make to the file as it now is. `--check` (run by verify.sh) fails when a port's Field notes aren't
the approved ones: an entry typed, edited or deleted by hand can't be committed.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import uuid
from pathlib import Path

from aura.audit import AuditLog
from aura.config import Settings
from aura.governor import field_notes

REPO = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("command", nargs="?", choices=("propose", "apply"))
    parser.add_argument("port", nargs="?")
    parser.add_argument("entry", nargs="?", default="")
    parser.add_argument("--remove", type=int, nargs="*", default=[])
    args = parser.parse_args()
    settings = Settings.from_env()
    log = field_notes.evidence(AuditLog(settings.audit_log))  # None unless the log's hash chain is intact
    if args.check:
        problems = field_notes.check(REPO, log)
        for problem in problems:
            print(f"FIELD NOTES {problem}")
        print("ok: field notes are the approved ones" if not problems else "field notes: not approved as they stand")
        return 1 if problems else 0
    if not args.command or not args.port:
        parser.error("give a command and a port, or --check")
    path = field_notes.port_file(REPO, args.port)
    try:  # opened with no link followed at any folder on the way (field_notes.open_port)
        descriptor = field_notes.open_port(REPO, args.port, os.O_RDWR if args.command == "apply" else os.O_RDONLY)
    except OSError:
        print(f"There is no port called {args.port} (or it is reached through a link).", file=sys.stderr)
        return 2
    if args.command == "propose":
        with os.fdopen(descriptor, "rb") as handle:
            text = handle.read().decode("utf-8")
        item = field_notes.change(args.port, text, args.entry, args.remove)  # refuses a malformed request
        findings = field_notes.audit(item)
        for finding in findings:
            if finding.severity not in ("pass", "info"):
                print(f"{finding.severity}: {finding.message}")
        folder = settings.data_dir / "field-notes" / "proposals"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{uuid.uuid4().hex[:12]}.json").write_text(
            json.dumps({"port": args.port, "add": args.entry, "remove": args.remove}), encoding="utf-8")
        print("Left for Aura's server. Open the Workshop in Aura.app: the Audit Card shows the change"
              + (" (it will be blocked: see above)." if field_notes.blocked(findings) else ". Approve or Deny it there."))
        return 0
    # apply. The file is opened once, never through a link at any level, and locked: what is checked
    # against the approval and what is written are the same open file, so nothing can change it, or swap
    # the path, between the check and the write (Aura's reviews, 2026-12-09).
    with os.fdopen(descriptor, "r+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        before = handle.read().decode("utf-8")
        # Only the newest approval for this port, and only if it is exactly the change it would make
        # (an older approval is never replayed: code review, 2026-12-09).
        for approval in field_notes.approvals(log or [], args.port)[-1:]:
            add, remove = approval.get("add"), approval.get("remove")
            if not isinstance(add, str) or not isinstance(remove, list):
                continue
            try:
                item = field_notes.change(args.port, before, add, remove, today=field_notes.entry_date(approval))
            except field_notes.FieldNoteError:
                continue
            if item.digest == approval["digest"] and not field_notes.blocked(field_notes.audit(item)):
                handle.seek(0)
                handle.write(item.after.encode("utf-8"))
                handle.truncate()
                handle.flush()
                os.fsync(handle.fileno())
                print(f"wrote {path.relative_to(REPO)}: {len(field_notes.entries(item.after))} of "
                      f"{field_notes.MAX_ENTRIES} entries")
                return 0
    print(f"Nothing written: no approval in the audit log covers a change to {args.port} as the file now is. "
          "Propose it and approve it on the Audit Card first.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except field_notes.FieldNoteError as error:
        print(f"field-notes: {error}", file=sys.stderr)
        raise SystemExit(2) from error
