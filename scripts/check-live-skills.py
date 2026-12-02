"""Read-only: run Aura's own manifest check and approval scan over the user's live skills.

Use it before shipping a change to a manifest rule (src/aura/skills.py load_manifest, src/aura/hol.py)
and after an upgrade. It changes nothing. Exit 1 if any live or Inbox skill is invalid, or a live
skill's content no longer matches its approval. Run with `uv run python scripts/check-live-skills.py`.
"""

from __future__ import annotations

import sys
import threading

from aura.config import Settings
from aura.skills import SkillError, SkillManager, load_manifest


def main() -> int:
    settings = Settings.from_env()
    manager = SkillManager.__new__(SkillManager)  # scan() reads only the folders and the approvals file
    manager.dir, manager.approvals_path, manager._lock = settings.skills_dir, settings.data_dir / "skills.json", threading.RLock()
    problems = 0
    print(f"Live registry: {settings.skills_dir}")
    for skill in manager.scan():
        bad = skill.status in ("invalid", "changed")
        problems += bad
        detail = f" ({skill.error})" if skill.error else ""
        print(f"  {'FAIL' if bad else 'ok  '} {skill.name:24} {skill.status:10} enabled={skill.enabled}{detail}")
    inbox = settings.skills_inbox
    folders = sorted(p for p in inbox.iterdir() if p.is_dir() and not p.name.startswith(".")) if inbox.is_dir() else []
    print(f"Skills Inbox: {inbox} ({len(folders)} waiting)")
    for folder in folders:
        try:
            load_manifest(folder)
            print(f"  ok   {folder.name}")
        except (SkillError, OSError, SyntaxError) as error:
            problems += 1
            print(f"  FAIL {folder.name}: {error}")
    print("All live and Inbox skills pass." if not problems else f"{problems} problem(s) found.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
