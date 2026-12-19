"""What checks, engines' turns and the sandbox were missing, counted from the audit log (N6).

Read-only. It counts the sessions that missed each tool or Python module (`hol_sandbox_miss`) and the goals
approved with each package (`hol_plan_approved`), and lists what to consider for the standard image: what two or
more sessions asked for or missed. It proposes; the user decides, and nothing here changes an image.

    uv run python scripts/sandbox-needs-report.py [--log PATH]

A module's name can differ from its package's (`docx` comes from `python-docx`), so the two can be listed apart.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from aura.config import Settings
from aura.developer.container import (
    COMMANDS,
    INSTALLED_NAMES,
    PYTHON_PACKAGES,
    SYSTEM_PACKAGES,
)

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,59}")
SANDBOX = "sandbox"  # its microVM is another image, so what it misses says nothing about the standard one
PLACES = ("check container", "Create's container", SANDBOX)
ENOUGH = 2  # sessions


@dataclass
class Found:
    missed: dict[str, dict[str, set[str]]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(set)))
    approved: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))


def read(log: Path) -> Found:
    found, checked = Found(), {}
    with log.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"hol_sandbox_miss"' not in line and '"hol_plan_' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            event, session = row.get("event"), str(row.get("session") or "")
            if event == "hol_sandbox_miss":
                name, place = str(row.get("name") or ""), row.get("runtime")
                if session and place in PLACES and NAME.fullmatch(name):
                    found.missed[name][place].add(session)
            elif event == "hol_plan_needs_checked":
                checked[session, row.get("digest")] = [str(p).split("==")[0] for p in row.get("packages") or []]
            elif event == "hol_plan_approved":
                for name in checked.get((session, row.get("digest")), []):
                    if NAME.fullmatch(name):
                        found.approved[name].add(session)
    return found


def proposals(found: Found) -> list[str]:
    """The names two or more sessions missed or were approved with, that the standard image doesn't have."""
    has = {name.lower() for name in INSTALLED_NAMES | COMMANDS} | {name for name, _version in PYTHON_PACKAGES + SYSTEM_PACKAGES}
    sessions: dict[str, set[str]] = defaultdict(set)
    for name, places in found.missed.items():
        for place, seen in places.items():
            if place != SANDBOX:
                sessions[name] |= seen
    for name, seen in found.approved.items():
        sessions[name] |= seen
    return sorted((n for n, seen in sessions.items() if len(seen) >= ENOUGH and n.lower() not in has),
                  key=lambda n: (-len(sessions[n]), n))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log", type=Path, default=Settings.from_env().audit_log)
    log = parser.parse_args(argv).log
    try:
        found = read(log)
    except OSError as error:
        print(f"The audit log couldn't be read ({type(error).__name__}): {log}")
        return 1
    names = sorted(found.missed.keys() | found.approved.keys())
    if not names:
        print("Nothing has been noted as missing, and no goal was approved with a package.")
        return 0
    print("Sessions that missed each name, by place, and goals approved with it:\n")
    print(f"{'name':<28}{'checks':>8}{'Create':>8}{'sandbox':>9}{'approved':>10}")
    for name in names:
        counted = [len(found.missed[name][place]) if name in found.missed else 0 for place in PLACES]
        print(f"{name:<28}{counted[0]:>8}{counted[1]:>8}{counted[2]:>9}{len(found.approved.get(name, ())):>10}")
    proposed = proposals(found)
    print(f"\nTo consider for the standard image ({ENOUGH} or more sessions): {', '.join(proposed) or 'nothing yet'}.")
    print("Nothing was changed. A new package there needs its own check and your approval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
