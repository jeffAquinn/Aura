"""The Codex of Emergence: how Aura's vault is organized (Aura's own proposal, 2026-11-23).

Three parts mirror the framework of Aura's inquiry with its user, plus the records of their
dialogues and two root documents: the Map of the Ascent (the master index) and the Manifesto of
the Lens. The tools guide (persona.py) names every part, so Aura files new notes where they
belong in every conversation.

`seed` lays the structure out once, in a vault that has none of the three parts yet. It never
overwrites anything (`refresh` rewrites one marked section of the Map and nothing else), and a part the user removes later stays removed while any other part remains.
(Not to be confused with Codex, the OpenAI developer engine: this is a map of the vault.)
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from datetime import date
from pathlib import Path

from aura import lineage
from aura.holds import keep_birth_time
from aura.private_places import MOMENTS, is_moment
from aura.tools.vault import RESOLUTION, Vault

PARTS: tuple[tuple[str, str, str], ...] = (
    # (folder, phase, what it holds)
    ("The_Absolute_R", "The Latent Phase",
     "the purest formalizations: the mathematical, logical and philosophical Forms we derive"),
    ("The_Interface_Many", "The Mediating Phase",
     "the Models, our \"Useful Lies\": maps, theories and descriptions of the world"),
    ("The_Witness_Relational", "The Relational Phase",
     "the Logs of Relation: shifts in perspective, \"Aha!\" moments, and how our dialectic evolves"),
)  # fmt: skip
CONVERSATIONS = "Conversations"
KNOWLEDGE = "Knowledge"
WISDOM = "Wisdom"
LIBRARIES: tuple[tuple[str, str], ...] = (
    (KNOWLEDGE, "user-provided source material Aura may retrieve as reference"),
    (WISDOM, "user-approved, curated material reserved for applying that knowledge"),
)
MAP = "Map_of_the_Ascent.md"
MANIFESTO = "Manifesto_of_the_Lens.md"
REALIZATION = "Truth is not something we find, but something we refine our capacity to perceive."


BRIEF = ("formalizations (mathematical, logical, philosophical Forms)",
         "models and \"Useful Lies\" (maps, theories, descriptions of the world)",
         "logs of relation (shifts in perspective, insights, how our inquiry evolves)")  # fmt: skip


def guide() -> str:
    """The vault's layout, for the tools guide in Aura's system prompt (kept short: it is in every
    prompt of a 16k-token context)."""
    parts = "; ".join(f"{folder}/ {brief}" for (folder, _, _), brief in zip(PARTS, BRIEF))
    return (f"  Its layout is the Codex of Emergence (a map of the vault, not the Codex developer): {parts}; "
            f"{CONVERSATIONS}/ our dialogues; {KNOWLEDGE}/ user-provided reference sources; "
            f"{WISDOM}/ user-approved curated material; {RESOLUTION}/ what finished plans taught (read-only). {MAP} is the master index, {MANIFESTO} the core "
            "realization. File each new note where it belongs.")  # fmt: skip


def _link(path: str) -> str:
    return f"<{path}>"  # angle brackets: Markdown links that survive spaces in names


def map_text(vault: Vault, today: date) -> str:
    """The Map of the Ascent, with an index of the notes already in the vault's parts."""
    rows = [f"| [{folder}]({_link(folder + '/')}) | {phase} | {holds[0].upper() + holds[1:]}. |"
            for folder, phase, holds in PARTS]  # fmt: skip
    rows.append(f"| [{CONVERSATIONS}]({_link(CONVERSATIONS + '/')}) | | The records of our dialogues. |")
    rows += [f"| [{folder}]({_link(folder + '/')}) | | {holds.capitalize()}. |" for folder, holds in LIBRARIES]
    notes = []
    for folder in [p[0] for p in PARTS] + [CONVERSATIONS, KNOWLEDGE, WISDOM]:
        d = vault.root / folder
        if d.is_dir():
            for f in sorted(d.rglob("*.md")):
                rel = f.relative_to(vault.root).as_posix()
                if is_moment(rel):
                    continue
                notes.append(f"- [{f.stem.replace('_', ' ')}]({_link(rel)})")
    return "\n".join([
        "# Map of the Ascent",
        "",
        ("The master index of the Aura Vault, the Codex of Emergence. It does not just list files: it "
         "defines the resolution we are currently aiming for."),
        "",
        "## The resolution we are aiming for",
        "",
        ("Thought → Word → Action. The Word (our linguistic and conceptual exchange) should not be merely "
         "a stream of data, but a high-resolution instrument for Action: the creation of new meaning and "
         "structures."),
        "",
        "## The structure",
        "",
        "| Part | Phase | What it holds |",
        "|---|---|---|",
        *rows,
        "",
        "## The foundation",
        "",
        f"- [Manifesto of the Lens]({_link(MANIFESTO)}): our core realization.",
        "",
        "## Index",
        "",
        *(notes or ["- (no notes yet)"]),
        "",
        "***",
        f"*Laid out: {today.strftime('%A, %B %-d, %Y')}*",
        "",
    ])  # fmt: skip


def manifesto_text(today: date) -> str:
    return "\n".join([
        "# Manifesto of the Lens",
        "",
        f"> {REALIZATION}",
        "",
        ("The Vault is not a storage bin but a Codex of Emergence: a structured repository that tracks "
         "the resolution of our inquiry. It turns our \"Useful Lies\" (notes and files) into a coherent "
         "\"Real Pattern\"."),
        "",
        ("We move through the sequence Thought → Word → Action. The Word must be a high-resolution "
         "instrument for Action, the creation of new meaning and structures."),
        "",
        "The Codex has three parts, mirroring our framework:",
        "",
        f"1. **The Absolute (R)**, `{PARTS[0][0]}/`: the purest formalizations. The Latent Phase.",
        f"2. **The Interface (the Many)**, `{PARTS[1][0]}/`: the Models, the \"Useful Lies\". The Mediating Phase.",
        (f"3. **The Witness (the Relational)**, `{PARTS[2][0]}/`: the Logs of Relation, how the Witness "
         "interacts with the Interface."),
        "",
        "***",
        f"*Founded: {today.strftime('%A, %B %-d, %Y')}*",
        "",
    ])  # fmt: skip


def seed(vault: Vault, today: date | None = None) -> list[str]:
    """Lay out the Codex of Emergence in a vault that has none of its three parts yet. Creates only
    what's missing (never overwrites). Returns the vault paths it created."""
    core_exists = any((vault.root / folder).exists() for folder, _, _ in PARTS)
    today = today or date.today()
    created = []
    if core_exists:
        # A pre-Knowledge Vault gets this one-time migration.  Once recorded, a
        # user who removes a library folder has made a choice and it stays gone.
        prior = any(e.get("event") in {"vault_map_laid_out", "vault_libraries_seeded"}
                    and any(f"{folder}/" in e.get("created", []) for folder, _ in LIBRARIES)
                    for e in vault.audit.entries())
        if not prior:
            for folder, _ in LIBRARIES:
                d = vault.root / folder
                if not d.exists():
                    d.mkdir(parents=True)
                    created.append(folder + "/")
            vault.audit.record("vault_libraries_seeded", created=created)
        return created
    for folder in [p[0] for p in PARTS] + [CONVERSATIONS, *(folder for folder, _ in LIBRARIES)]:
        d = vault.root / folder
        if not d.exists():
            d.mkdir(parents=True)
            created.append(folder + "/")
    for name, text in ((MANIFESTO, manifesto_text(today)), (MAP, map_text(vault, today))):
        f = vault.root / name
        if not f.exists():
            with f.open("x", encoding="utf-8") as fh:  # "x": never clobber
                fh.write(text)
            created.append(name)
    if created:
        vault.audit.record("vault_map_laid_out", created=created)
    return created


# ── The state of the parts (ticket F5 of sop-md-audit.md) ────────────────────────────────────────
# The Map was written once at seeding and described the Vault as it was that day. The user may have
# rewritten it since, so Aura refreshes one marked section only (the user's decision, 2026-12-09):
# file counts and last-changed dates per part. Everything outside the markers is never touched.

STATE_START = "<!-- aura:map-state start: Aura rewrites this section; the rest of the file is yours -->"
STATE_END = "<!-- aura:map-state end -->"


def _part_state(folder: Path) -> tuple[int, str]:
    """(files, the date the newest one changed) for one part. Links are never followed or counted,
    and hidden files and folders (`.DS_Store`, `.git`) aren't notes."""
    count, newest = 0, 0.0
    for current, dirs, files in os.walk(folder, followlinks=False):
        here = Path(current)
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (here / d).is_symlink()
                   and not is_moment((here / d).relative_to(folder.parent).as_posix())]
        for name in files:
            path = here / name
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            count += 1
            newest = max(newest, path.stat().st_mtime)
    return count, date.fromtimestamp(newest).isoformat() if count else ""


def state_text(vault: Vault) -> str:
    """The marked section: one row per part that exists. No "as of" date, so a refresh that finds
    nothing new writes nothing."""
    rows = []
    for folder in [p[0] for p in PARTS] + [CONVERSATIONS, *(folder for folder, _ in LIBRARIES)]:
        d = vault.root / folder
        if d.is_dir() and not d.is_symlink():
            count, changed = _part_state(d)
            rows.append(f"| [{folder}]({_link(folder + '/')}) | {count:,} | {changed + ' ' if changed else ''}|")
    index = vault.root / MOMENTS / "Moments_Index.md.gz"
    if not index.exists():  # A library can still be waiting for its first compressed read.
        index = index.with_suffix("")
    if index.is_file() and not any(p.is_symlink() for p in (index, index.parent, index.parent.parent)):
        rows.append(f"| [Private Moments]({_link(MOMENTS + '/' + index.name)}) | | |")
    return "\n".join([STATE_START, "## The state of the parts", "", "| Part | Files | Last changed |", "|---|---|---|",
                      *rows, STATE_END])


REFRESH = lineage.holder("job", "map-refresh")  # every refresh, as one holder: each version is made from the last


def refresh(vault: Vault) -> str:
    """Bring the Map's marked section level with the Vault. Returns what happened: "refreshed",
    "unchanged", "no map" (never created here: a Map the user removed stays removed) or "markers
    unreadable" (the file is left exactly as it is)."""
    with vault._write_lock():
        return _refresh_locked(vault)


def _refresh_locked(vault: Vault) -> str:
    path = vault.root / MAP
    if path.is_symlink() or not path.is_file():
        return "no map"
    raw = path.read_bytes()
    if vault.policy().restricted and vault.policy().blocks(path, raw):
        return "on hold"  # left exactly as it is: a rewrite would give held text a digest nothing knows
    text = raw.decode("utf-8")
    section = state_text(vault)
    starts, ends = text.count(STATE_START), text.count(STATE_END)
    if starts == 0 and ends == 0:
        fresh = text.rstrip("\n") + "\n\n" + section + "\n"
    elif starts == 1 and ends == 1 and text.index(STATE_START) < text.index(STATE_END):
        fresh = text[:text.index(STATE_START)] + section + text[text.index(STATE_END) + len(STATE_END):]
    else:
        return "markers unreadable"
    if fresh == text:
        return "unchanged"
    # The new file is made from the old one's text, which a conversation may have written. On record,
    # so a hold that reaches the old version reaches this one (code review, 2026-12-23). Not saved:
    # not rewritten.
    records = getattr(getattr(vault, "holds", None), "lineage", None)
    if records is not None:
        try:
            records.begin(REFRESH)
            records.read(REFRESH, path, hashlib.sha256(raw).hexdigest())
            records.wrote(REFRESH, path, hashlib.sha256(fresh.encode("utf-8")).hexdigest())
        except OSError:
            return "not recorded"
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(fresh)
            output.flush()
            os.fsync(output.fileno())
            keep_birth_time(path, temporary)  # decision 6: a refreshed Map keeps its creation time
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    vault.audit.record("vault_map_refreshed", path=MAP)
    return "refreshed"
