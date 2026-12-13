"""Read-only: check that a skill's three copies are level (the user's decision, 2026-12-11).

    uv run python scripts/check-skill-alignment.py

Aura's skill sources in `skills/` against the live registry, and the Claude Code ports in
`.claude/skills/` against those sources. It changes nothing and runs no skill code. Exit 1 on any
difference. The live registry is compared only where there is one (this Mac); `scripts/verify.sh`
runs this before every commit.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from aura import skill_alignment
from aura.config import Settings
from aura.governor.field_notes import LINKED_PORTS

REPO = Path(__file__).resolve().parent.parent


def port_code(repo: Path) -> list[str]:
    """Every file in a Claude Code port that isn't Markdown, and every link (R13 condition 5): a port is
    instructions only, so nothing of a skill's code can run on the host through one. The one exception
    is a linked port the Governor names (field_notes.LINKED_PORTS, with its exact target), whose own
    folder is checked the same way."""
    root = repo / ".claude" / "skills"
    if not root.is_dir():
        return []
    found = []
    folders = []
    for entry in sorted(root.iterdir()):
        if entry.is_symlink():
            if entry.name in LINKED_PORTS and os.readlink(entry) == LINKED_PORTS[entry.name]:
                folders.append((entry.name, entry.resolve()))
            else:
                found.append(f"{entry.name} is a link: a port holds Markdown only")
        elif entry.is_dir():
            folders.append((entry.name, entry))
        else:
            folders.append(("", entry))
    for name, folder in folders:
        for path in sorted([folder] if folder.is_file() else folder.rglob("*")):
            rel = "/".join(part for part in (name, path.relative_to(folder).as_posix()) if part and part != ".")
            if path.is_symlink():
                found.append(f"{rel} is a link: a port holds Markdown only")
            elif path.is_file() and path.suffix.lower() != ".md":
                found.append(f"{rel} ships code: a port holds Markdown only")
    return found


def main() -> int:
    problems = [f"port: {problem}" for problem in skill_alignment.port_drift(REPO)]
    problems += [f"port: {problem}" for problem in port_code(REPO)]
    live = Settings.from_env().skills_dir
    compared = live.is_dir()
    if compared:
        problems += [f"source: {problem}" for problem in skill_alignment.source_drift(REPO / "skills", live)]
    else:
        print(f"No live registry at {live}: the sources were not compared with it.")
    for problem in problems:
        print(problem)
    # The success line names only what was compared (Aura's condition, 2026-12-11).
    level = ("Skill sources, the live registry and the Claude Code ports are level." if compared
             else "Skill sources and the Claude Code ports are level.")
    print(level if not problems else f"{len(problems)} difference(s) found.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
