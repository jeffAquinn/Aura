"""The index of a specs folder (ticket F1 of sop-md-audit.md, the user's decision of 2026-12-09).

Aura reviews specs through `read_file`, which returns READ_LIMIT characters a call and reaches only
the Vault. On 2026-12-09 she had no list of the specs, couldn't tell which were current, and met a
spec three reads long. `render` writes the one file she reads first: every spec with its title,
status, size in reads, code packet and open questions. It is generated, never edited by hand;
`scripts/spec-index.py` writes it.

Nothing here judges a spec. A status is the spec's own `Status:` line, and a file without one says so.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from aura.tools.vault import READ_LIMIT

INDEX = "INDEX.md"
ARCHIVE = "archive"  # superseded review rounds: named in the index, never listed
ONE_READ = READ_LIMIT - 500  # room for read_file's own note
INDEX_LIMIT = 25_000  # the index's own cap (the user, 2026-12-13); above ONE_READ, Aura reads its tail with an offset
STATUS_SHOWN = 50  # characters of a Status line in a row: the Stage column already gives the stage
KINDS = (("-code", "code packet"), ("-design", "design"), ("-review", "review"), ("-audit", "audit"),
         ("-after-build", "after build"))
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
QUESTIONS = re.compile(r"question", re.IGNORECASE)
NUMBERED = re.compile(r"^\d+\.\s+\S")
STATUS = re.compile(r"^\**status\**\s*:\s*(.+)$", re.IGNORECASE)
KEYWORDS = re.compile(r"^\**keywords\**\s*:\s*(.+)$", re.IGNORECASE)
WORD = re.compile(r"[a-z][a-z0-9_-]{3,}")
# A file's lifecycle stage, read from its own Status line: the first of these whose words appear.
# The order matters: "built, awaiting Aura's review" is in review, and "S2 is held" is held.
STAGES = (
    ("superseded", ("superseded", "replaced by", "retired")),
    ("held", (" held", "on hold", "blocked")),
    ("in review", ("awaiting", "for aura's review", "needs the user", "needs aura", "asks aura", "in review",
                   "no code until", "no code is written until")),
    ("built", ("built", "implemented", "committed", "pushed", "shipped", "done", "generated packet")),
    ("approved", ("approved", "ruled", "signed off", "accepted")),
    ("draft", ("draft", "plan", "proposed", "design only", "living spec")),
)
OWNERS = (("Aura", re.compile(r"\bfor aura\b|\baura'?s? (?:ruling|review)|\barchitect\b", re.IGNORECASE)),
          ("user", re.compile(r"\bfor the user\b|\buser'?s? decision", re.IGNORECASE)))
COMMON = frozenset({
    "about", "after", "also", "and", "aura", "been", "before", "being", "build", "built", "claude", "code",
    "could", "design", "does", "done", "draft", "each", "every", "file", "files", "first", "for", "from", "have",
    "into", "its", "last", "made", "make", "more", "most", "next", "only", "other", "over", "own", "packet",
    "plan", "review", "same", "should", "some", "spec", "specs", "such", "than", "that", "the", "their", "them",
    "then", "there", "they", "this", "ticket", "tickets", "under", "user", "users", "were", "what", "when",
    "where", "which", "will", "with", "would",
})


@dataclass(frozen=True)
class Entry:
    name: str
    title: str
    status: str  # the file's own Status: line; "" when it has none
    kind: str
    changed: date
    characters: int
    reads: int  # read_file calls it takes
    packet: str  # the code packet beside it, "" when there is none
    questions: int  # numbered items under its "Questions" headings
    stage: str = "not recorded"  # its lifecycle stage, read from the Status line (STAGES)
    asks: tuple[tuple[str, int], ...] = ()  # the open questions by whose they are: (("Aura", 3), ("user", 2))
    words: tuple[str, ...] = ()  # words to find it by: its Keywords line, or its title and headings


def _kind(stem: str) -> str:
    return next((kind for suffix, kind in KINDS if stem.endswith(suffix)), "spec")


def _questions(lines: list[str]) -> int:
    """Numbered items under a heading that says "Questions", down to the next heading of its level
    or above. Sub-headings and plain lines such as "For Aura:" stay inside the section."""
    count, level = 0, 0
    for line in lines:
        if match := HEADING.match(line):
            depth = len(match.group(1))
            if QUESTIONS.search(match.group(2)):
                level = depth
            elif level and depth <= level:
                level = 0
        elif level and NUMBERED.match(line):
            count += 1
    return count


def _stage(status: str) -> str:
    folded = " " + status.casefold()
    lead = re.match(r"[\s*`]*([a-z ]+?)\b(?=[\s*`]*[(:,.;]|\s*$)", status.casefold())
    if lead and lead.group(1).strip() in {stage for stage, _ in STAGES}:
        return lead.group(1).strip()  # the line says its stage outright: "draft (living spec): ..."
    return next((stage for stage, signs in STAGES if any(sign in folded for sign in signs)), "not recorded")


def _asks(lines: list[str]) -> tuple[tuple[str, int], ...]:
    """The numbered questions by owner. The owner is the nearest line above that says whose they
    are ("Questions for Aura", "For the user:"); a question with no such line is "unassigned"."""
    counts: dict[str, int] = {}
    level, owner = 0, "unassigned"
    for line in lines:
        heading = HEADING.match(line)
        named = next((who for who, sign in OWNERS if sign.search(line)), None)
        if heading:
            depth = len(heading.group(1))
            if QUESTIONS.search(heading.group(2)):
                level, owner = depth, named or "unassigned"
            elif level and depth <= level:
                level = 0
            elif level and named:
                owner = named
        elif level and NUMBERED.match(line):
            counts[owner] = counts.get(owner, 0) + 1
        elif level and named and len(line) < 60:
            owner = named
    return tuple(sorted(counts.items()))


def _words(lines: list[str], title: str) -> tuple[str, ...]:
    """Up to eight words to find the file by: its own `Keywords:` line, or else the distinct words
    of its title and second-level headings, common ones left out."""
    given = next((m.group(1) for line in lines[:25] if (m := KEYWORDS.match(line.strip()))), "")
    if given:
        return tuple(word.strip() for word in given.split(",") if word.strip())[:8]
    heads = [title] + [m.group(2) for line in lines if (m := HEADING.match(line)) and len(m.group(1)) == 2]
    found: list[str] = []
    for word in WORD.findall(" ".join(heads).casefold()):
        if word not in COMMON and word not in found:
            found.append(word)
    return tuple(found[:8])


def entries(folder: Path) -> list[Entry]:
    """One entry per Markdown file of the folder itself, newest first. The index is left out."""
    found = []
    names = {path.name for path in folder.glob("*.md")}
    for path in sorted(folder.glob("*.md")):
        if path.name == INDEX or not path.is_file() or path.is_symlink():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        title = next((m.group(2) for line in lines[:40] if (m := HEADING.match(line)) and len(m.group(1)) == 1), "")
        status = next((m.group(1).strip() for line in lines[:25] if (m := STATUS.match(line.strip()))), "")
        stem = path.stem
        base = next((stem[: -len(suffix)] for suffix, _ in KINDS if stem.endswith(suffix)), stem)
        packet = f"{base}-code.md"
        found.append(Entry(path.name, title, status, _kind(stem), datetime.fromtimestamp(path.stat().st_mtime).date(),
                           len(text), max(1, math.ceil(len(text) / READ_LIMIT)),
                           packet if packet in names and packet != path.name else "", _questions(lines),
                           _stage(status), _asks(lines), _words(lines, title)))
    return sorted(found, key=lambda entry: (entry.changed, entry.name), reverse=True)


def sections(path: Path) -> list[tuple[int, str]]:
    """(character offset, heading) of a file's second-level sections, the first heading included.
    The offset is what `read_file(path, offset=...)` takes: the read then starts at that heading."""
    found, offset = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True):
        match = HEADING.match(line.rstrip("\n"))
        if match and len(match.group(1)) <= 2:
            found.append((offset, match.group(2)))
        offset += len(line)
    return found


def unindexable(folder: Path) -> list[str]:
    """The files over one read that have no section to point a reader at, or a section itself longer
    than one read: F2's rule is one read, or a row per section with its offset."""
    bad = []
    for name, characters in over_one_read(folder):
        marks = [offset for offset, _ in sections(folder / name)]
        spans = [b - a for a, b in zip(marks, [*marks[1:], characters], strict=True)]
        if len(marks) < 2 or max(spans) > READ_LIMIT:
            bad.append(name)
    return bad


def over_one_read(folder: Path) -> list[tuple[str, int]]:
    """(name, characters) of the files a reader can't take in one call: candidates for splitting (F2)."""
    return [(entry.name, entry.characters) for entry in entries(folder) if entry.characters > ONE_READ]


def _cell(text: str, limit: int) -> str:
    text = " ".join(text.split()).replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def outside(folder: Path, other: Path) -> list[str]:
    """The Markdown files of `other` (the Vault's scratch folder) that the specs folder doesn't hold:
    notes and messages kept beside the review copies, which are not specs."""
    names = {path.name for path in folder.glob("*.md")}
    return sorted(path.name for path in other.glob("*.md") if path.is_file() and path.name not in names)


def render(folder: Path, today: date, commit: str, other: Path | None = None) -> str:
    """The index as Markdown: how to use it, then one row per file."""
    rows = entries(folder)
    long = sum(1 for entry in rows if entry.reads > 1)
    made = (f"Generated on {today.isoformat()} from the repository at `{commit}` by `scripts/spec-index.py`; do not "
            f"edit it by hand. It lists {len(rows)} files. Read this file first, then the file you need with "
            "`read_file`.")
    reads = (f"- **Reads** is how many `read_file` calls a file takes ({READ_LIMIT:,} characters each). For the second "
             f"part of a longer file use `read_file(path, offset={READ_LIMIT})`, then `offset={READ_LIMIT * 2}`, and "
             "so on." + (f" {long} file{'s take' if long != 1 else ' takes'} more than one read." if long else ""))
    packet = ("- **Code packet** holds the code a spec cites, copied from the repository, since the repository is "
              "outside the Vault.")
    stage = ("- **Stage** is read from the file's own `Status:` line: draft, in review, approved, built, held or "
             "superseded. \"not recorded\" means the file has no such line, not that it is current. **Status** is "
             "that line, shortened.")
    inventory = ("- This folder is the whole inventory of specs. The Vault's `_scratch` folder holds review copies of "
                 "some of them under the same names.")
    if (folder / ARCHIVE).is_dir():
        inventory += (f" Review rounds a later round has answered are kept in `{ARCHIVE}/` and are not listed here; "
                      f"read one with `read_file` at `{ARCHIVE}/<name>` when a current file cites it.")
    out = [
        "# Index of the specs in this folder",
        "",
        made,
        "",
        reads,
        stage,
        packet,
        "- **Open questions** counts the numbered items under the file's \"Questions\" headings, by whose they are.",
        "- **Find by** gives words to match a request to a file: its `Keywords:` line, or its title and headings.",
        inventory,
        "",
        "| File | Title | Kind | Stage | Status | Changed | Reads | Code packet | Open questions | Find by |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for entry in rows:
        asks = ", ".join(f"{who} {count}" for who, count in entry.asks)
        out.append(f"| `{entry.name}` | {_cell(entry.title, 80) or '(no title)'} | {entry.kind} | {entry.stage} | "
                   f"{_cell(entry.status, STATUS_SHOWN)} | {entry.changed.isoformat()} | {entry.reads} | "
                   f"{f'`{entry.packet}`' if entry.packet else ''} | {asks} | {_cell(', '.join(entry.words), 80)} |")
    big = [(name, characters) for name, characters in over_one_read(folder) if name not in unindexable(folder)]
    if big:
        out += ["", "## Sections of the files over one read", "",
                "Read a section with `read_file(path, offset=N)`: the read starts at its heading.", "",
                "| File | Offset | Section |", "|---|---|---|"]
        for name, _characters in big:
            out += [f"| `{name}` | {offset} | {_cell(heading, 70)} |" for offset, heading in sections(folder / name)]
    extra = outside(folder, other) if other is not None and other.is_dir() else []
    if extra:
        out += ["", f"## In `{other.name}` only, and not specs", "",
                "Notes and messages kept beside the review copies. They are outside this inventory:", ""]
        out += [f"- `{name}`" for name in extra]
    return "\n".join(out) + "\n"
