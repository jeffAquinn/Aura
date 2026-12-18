"""Read-only: run Aura's own manifest check and approval scan over the user's live skills.

Use it before shipping a change to a manifest rule (src/aura/skills.py load_manifest, src/aura/hol.py)
and after an upgrade. It changes nothing. Exit 1 if any live or Inbox skill is invalid, or a live
skill's content no longer matches its approval or it uses a module that isn't on the approved list. Run with `uv run python scripts/check-live-skills.py`.
"""

from __future__ import annotations

import sys

from aura.config import Settings
from aura.governor.modules import FILE, ModuleList, ModuleListError, check_imports
from aura.hol import BUILTIN_FILES, BUILTIN_NAME
from aura.skills import Reading, SkillError, SkillManager, load_manifest, read_skill


def main() -> int:
    settings = Settings.from_env()
    manager = SkillManager(settings.skills_dir, settings.data_dir, None, None, vault_dir=settings.vault_dir)  # scan() only reads
    problems = 0
    print(f"Live registry: {settings.skills_dir}")
    approvals = manager.approvals()
    try:
        allowed = ModuleList(settings.data_dir / FILE).allowed()
    except ModuleListError as error:
        print(f"  FAIL {error}")
        return 1
    for skill in manager.scan():
        bad = skill.status in ("invalid", "changed")
        own = settings.project_dir / "skills" / skill.name  # an older approval, which Aura vouches for when she starts (SkillManager.vouch)
        source = BUILTIN_FILES if skill.name == BUILTIN_NAME else read_skill(own).files if own.is_dir() else {}
        approval = approvals.get(skill.name, {})
        if bad and approval.get("exact") is not True and approval.get("digest") == skill.digest and Reading(source, False).digest() == (skill.digest, True):
            print(f"  ok   {skill.name:24} matches Aura's source; she vouches for its older approval at her next start")
            continue
        problems += bad
        detail = f" ({skill.error})" if skill.error else ""
        unlisted = [f"{f.message}, {f.detail}" for f in check_imports(skill.path, allowed, (skill.manifest or {}).get("dependencies", [])) if f.severity == "red"]
        if unlisted and not bad:
            bad = True
            problems += 1
            detail = f" ({'; '.join(unlisted)})"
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
