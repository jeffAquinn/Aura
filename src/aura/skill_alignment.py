"""Skill alignment (the user's decision, 2026-12-11): a skill's three copies must not drift apart.

- Aura's skill as it runs: the live registry (`Aura_Vault/Aura/skills`).
- Its source: the repository's `skills/` folder.
- Its Claude Code port: `.claude/skills/<slug>/SKILL.md`, which Claude Code reads and which Neo's
  crew is given in place of a description generated from the manifest (neo_agents.crew_skill_files).

A port is pinned to its skill's version, so the pin sees a change only when the version moves. The
rule that makes it enough (Aura's condition, 2026-12-11): a change to a skill's source that affects
the method its port describes (a step, a list, a limit, a verdict) comes with a version bump. The
check can't tell such a change from any other, so the Workshop's audit and the user's approval of
the deploy are where it is held to.

Read-only: it reads manifests and ports as text. Skill code is never imported or run.
`scripts/check-skill-alignment.py` prints what these find, and `scripts/verify.sh` runs it.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from pathlib import Path

from aura.neo_agents import TEAM_SKILLS, skill_slug

FILES = ("skill.toml", "skill.py", "test_skill.py")  # every skill has these; any other file is compared too


def _files(folder: Path) -> set[str]:
    """A skill folder's files, relative: a shared module's copy counts. Left out, as the Workshop's
    copies leave them out: caches, compiled files and dotfiles (.DS_Store)."""
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*")
            if p.is_file() and p.suffix != ".pyc" and "__pycache__" not in p.parts
            and not any(part.startswith(".") for part in p.relative_to(folder).parts)} if folder.is_dir() else set()
# The live skill the server writes itself (hol.py's built-in session): no source.
BUILTIN = frozenset({"neo_session_protocol"})
# Team skills left to the description generated from their manifest (the user's choice, 2026-12-11):
# no development stage's gate rests on them. A port written for one comes off this list.
# web_browsing (2026-12-27) is Aura's own, for spoken commands in her chat: its port waits for the
# user's approval of the skill in the Workshop, so the port can name the version that was approved.
UNPORTED = frozenset({"fullstack_implementer", "model_context_guard", "pdf_text", "web_browsing"})
STANDALONE: frozenset[str] = frozenset({"resolve_contradictions", "web_browsing"})
# A port says which skill it is the Claude Code version of, and the version it was checked against.
PORT_OF = re.compile(r"Claude Code version of Aura's `(\w+)` skill \(v(\d+(?:\.\d+)+)\)")


def _skills(root: Path) -> set[str]:
    """The Aura skills in a folder: each subfolder that holds a manifest."""
    if not root.is_dir():
        return set()
    return {folder.name for folder in root.iterdir() if (folder / "skill.toml").is_file()}


def source_drift(source: Path, live: Path) -> list[str]:
    """Where the repository's skill sources and the live registry differ: a file's bytes, a skill
    in one and not the other. The live registry changes only through the Skills Inbox, so the fix
    is to bring the source level with it, or to submit the source's change there."""
    ours, theirs = _skills(source), _skills(live)
    problems = []
    for name in sorted(ours & theirs):
        for file in sorted(set(FILES) | _files(source / name) | _files(live / name)):
            mine, running = source / name / file, live / name / file
            if not mine.is_file() or not running.is_file() or mine.read_bytes() != running.read_bytes():
                problems.append(f"{name}/{file} differs from the live registry.")
    problems += [f"{name} is in the repository's skills/ and not in the live registry." for name in sorted(ours - theirs)]
    problems += [f"{name} is in the live registry and has no source in the repository's skills/."
                 for name in sorted(theirs - ours - BUILTIN)]
    return problems


def port_drift(project: Path, team: Iterable[str] = TEAM_SKILLS | STANDALONE,
               unported: Iterable[str] = UNPORTED) -> list[str]:
    """Where the Claude Code ports are out of line with Aura's skill sources: a port that doesn't
    name its skill and version, one in the wrong folder, one whose skill has moved to another
    version since it was checked, and a team skill with no port. A linked port is the field-notes
    gate's business (governor/field_notes.py), not this one's."""
    team, unported = set(team), set(unported)
    ports, source = project / ".claude" / "skills", project / "skills"
    problems, ported = [], set()
    folders = sorted(p for p in ports.iterdir() if p.is_dir() and not p.is_symlink()) if ports.is_dir() else []
    for folder in folders:
        slug = folder.name
        try:
            text = (folder / "SKILL.md").read_text(encoding="utf-8")
        except OSError:
            continue
        except UnicodeError:
            problems.append(f"{slug}: its SKILL.md isn't UTF-8 text.")
            continue
        found = PORT_OF.search(text)
        if found is None:
            problems.append(f"{slug}: doesn't say which Aura skill and version it is the Claude Code version of "
                            "(\"Claude Code version of Aura's `name` skill (v1.2.3)\").")
            continue
        name, version = found.groups()
        ported.add(name)
        if skill_slug(name) != slug:
            problems.append(f"{slug}: is the port of `{name}`, so its folder must be {skill_slug(name)}.")
        if not re.search(rf"(?m)^name: {re.escape(slug)}$", text):
            problems.append(f"{slug}: its front matter must say `name: {slug}`.")
        try:
            live_version = str(tomllib.loads((source / name / "skill.toml").read_text(encoding="utf-8")).get("version", ""))
        except (OSError, ValueError):
            problems.append(f"{slug}: Aura has no skill `{name}` in the repository's skills/.")
            continue
        if live_version != version:
            problems.append(f"{slug}: written against `{name}` v{version}, and Aura's skill is now v{live_version}. "
                            "Check the port against the skill, then update the version it names.")
        if name in unported:
            problems.append(f"{slug}: has a port now; take `{name}` out of UNPORTED (skill_alignment.py).")
    problems += [f"{name}: a {'standalone' if name in STANDALONE else 'team'} skill with no Claude Code port "
                 f"({skill_slug(name)}), and not listed as UNPORTED."
                 for name in sorted(team - ported - unported)]
    return problems
