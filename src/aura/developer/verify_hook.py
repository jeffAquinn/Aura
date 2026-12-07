"""Aura's Verify reminder: a Claude Code Stop hook for Neo's turns (workflow-loop W4c, D8).

Copied into the Developer container, read-only, beside managed-settings.json in /etc/claude-code,
and run by Claude Code inside the container, never on the Mac. It runs the ticket's agreed check
(aura-check.json, next to this file) in Neo's working folder.

- The check fails and this stop is not already a hook continuation: block the stop once (exit 2).
  Claude Code passes stderr to Neo as the reason to keep working.
- Otherwise: let the turn end. After one reminder, Neo is asked to explain in its summary why the check
  can't pass (D8). The explanation is best-effort wording, not validated: what is enforced is the
  server's own run after the turn, which keeps a failing ticket out of Review.

The check runs the way the server runs it: in the folder the server wrote into aura-check.json
(/work), never the event's cwd, and with a bare environment (PATH, HOME=/tmp), so the command never
sees the Claude token in this container (Aura's W4 review, finding 6). Here the check writes into the
real /work; the server runs it in a throwaway copy, so a file a check leaves behind here becomes a
pending change. Agreed checks should clean up after themselves.

This hook is a reminder only. It records nothing. Aura's server runs the same check in its own
isolated container after the turn, and only that run is evidence (W4a).
Standard library only: the container image has python3 and nothing else of Aura's.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TIMEOUT = 240  # seconds; the hook's own limit in managed-settings.json is longer
OUTPUT = 1_500  # characters of the check's output Neo sees


def main() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        agreed = json.loads(Path(__file__).with_name("aura-check.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0  # no readable check: nothing to remind about
    check = str(agreed.get("check") or "").strip()
    if not check or event.get("stop_hook_active"):
        return 0
    try:
        env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp",
               "PYTHONDONTWRITEBYTECODE": "1"}
        run = subprocess.run(["sh", "-c", check], cwd=str(agreed.get("cwd") or "/work"), env=env,
                             capture_output=True, text=True, errors="replace", timeout=TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        result, output = f"did not finish within {TIMEOUT} seconds", ""
    except OSError as error:
        result, output = f"could not run ({error})", ""
    else:
        if run.returncode == 0:
            return 0
        result, output = f"fails (exit code {run.returncode})", (run.stdout + run.stderr)[-OUTPUT:]
    ticket = str(agreed.get("ticket") or "the ticket")
    sys.stderr.write(
        f"Aura's Verify gate: the agreed check for {ticket}, `{check}`, {result}. Fix the work so it passes "
        "before you finish. If it can't pass, say why in your summary. Aura's server runs this check itself "
        "after your turn, and only that run counts."
        + (f"\nCheck output (end):\n{output}" if output else "") + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
