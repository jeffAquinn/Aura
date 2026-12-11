"""Read-only: check that a skill's three copies are level (the user's decision, 2026-12-11).

    uv run python scripts/check-skill-alignment.py

Aura's skill sources in `skills/` against the live registry, and the Claude Code ports in
`.claude/skills/` against those sources. It changes nothing and runs no skill code. Exit 1 on any
difference. The live registry is compared only where there is one (this Mac); `scripts/verify.sh`
runs this before every commit.
"""

from __future__ import annotations

import sys
from pathlib import Path

from aura import skill_alignment
from aura.config import Settings

REPO = Path(__file__).resolve().parent.parent


def main() -> int:
    problems = [f"port: {problem}" for problem in skill_alignment.port_drift(REPO)]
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
