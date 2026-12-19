"""Aura's Verify reminder: a Claude Code Stop hook for Neo's turns (workflow-loop W4c, D8).

Copied into the Developer container, read-only, beside managed-settings.json in /etc/claude-code,
and run by Claude Code inside the container, never on the Mac. It runs the ticket's agreed check
(aura-check.json, next to this file) in a throwaway copy of Neo's working folder, and then the check of
an earlier ticket, when that is what sent this one back (P13).

- The check fails and this stop is not already a hook continuation: block the stop once (exit 2).
  Claude Code passes stderr to Neo as the reason to keep working.
- Otherwise: let the turn end. After one reminder, Neo is asked to explain in its summary why the check
  can't pass (D8). The explanation is best-effort wording, not validated: what is enforced is the
  server's own run after the turn, which keeps a failing ticket out of Review.

The check runs the way the server runs it: in the folder the server wrote into aura-check.json
(/work), never the event's cwd, and with a bare environment (PATH, HOME=/tmp), so the command never
sees the Claude token in this container (Aura's W4 review, finding 6). Like the server's run, it works
on a throwaway copy of that folder: run in /work itself, a file the check wrote became part of Neo's
change as his turn ended, after he had cleaned up (fourth live run, 2026-12-07: stamp.txt, and a
reviewer's BLOCK for it). If the copy can't be made (no room in /tmp), there is no reminder.

This hook is a reminder only. It records nothing. Aura's server runs the same check in its own
isolated container after the turn, and only that run is evidence (W4a).
Standard library only: the container image has python3 and nothing else of Aura's.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TIMEOUT = 240  # seconds for both checks together; the hook's own limit in managed-settings.json is longer
OUTPUT = 1_500  # characters of the check's output Neo sees
# Caches and build output: left out of the copy, as the server's own check copy leaves them out, so a
# check sees what Aura's workspace snapshot sees. The same names as aura.tools.vault.BUILD_OUTPUT (a
# test keeps the two lists equal; this file is copied alone into the container).
GENERATED = (".build", ".swiftpm", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
             ".mypy_cache", "DerivedData")


def main() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        agreed = json.loads(Path(__file__).with_name("aura-check.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0  # no readable check: nothing to remind about
    check = str(agreed.get("check") or "").strip()
    if not check or event.get("stop_hook_active"):
        return 0
    deadline, cwd = time.monotonic() + TIMEOUT, str(agreed.get("cwd") or "/work")
    ticket = str(agreed.get("ticket") or "the ticket")
    if failed := fails(check, cwd, deadline):
        return remind(f"the agreed check for {ticket}, `{check}`, {failed[0]}. Fix the work so it passes before you finish.",
                      failed[1])
    earlier = agreed.get("earlier") if isinstance(agreed.get("earlier"), dict) else {}
    other = str(earlier.get("check") or "").strip()
    # It sent this ticket back, so his own check says nothing. Cut short by the time his own took, it says nothing either.
    if other and (failed := fails(other, cwd, deadline, cut_counts=False)):
        return remind(f"your own check passes, but the check of the earlier ticket {earlier.get('ticket') or ''}, `{other}`, "
                      f"{failed[0]}. Your change broke it: keep {ticket}'s work and make this one pass again.", failed[1])
    return 0


def fails(check: str, cwd: str, deadline: float, cut_counts: bool = True) -> tuple[str, str] | None:
    """How the check fails in a throwaway copy of `cwd`, with the end of its output; None when it
    passes, and when there is no copy or no time: the server's own run still decides. `cut_counts`:
    running out of time is a failure."""
    left = deadline - time.monotonic()
    if left < 1:
        return None
    try:
        scratch = tempfile.mkdtemp(prefix="aura-check-")
    except OSError:
        return None
    try:
        copy = Path(scratch) / "work"
        try:
            shutil.copytree(cwd, copy, symlinks=True,
                            ignore=shutil.ignore_patterns(*GENERATED))  # as the server's copy leaves them out
        except (OSError, shutil.Error):
            return None
        env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp",
               "PYTHONDONTWRITEBYTECODE": "1"}
        run = subprocess.run(["sh", "-c", check], cwd=str(copy), env=env,
                             capture_output=True, text=True, errors="replace", timeout=left, check=False)
    except subprocess.TimeoutExpired:
        return (f"did not finish within {round(left)} seconds", "") if cut_counts else None
    except OSError as error:
        return f"could not run ({error})", ""
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return None if run.returncode == 0 else (f"fails (exit code {run.returncode})", (run.stdout + run.stderr)[-OUTPUT:])


def remind(what: str, output: str) -> int:
    sys.stderr.write(
        f"Aura's Verify gate: {what} If it can't pass, say why in your summary. Aura's server runs this check itself "
        "after your turn, and only that run counts." + (f"\nCheck output (end):\n{output}" if output else "") + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
