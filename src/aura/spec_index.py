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
ONE_READ = READ_LIMIT - 500  # room for read_file's own note
KINDS = (("-code", "code packet"), ("-design", "design"), ("-review", "review"), ("-audit", "audit"),
         ("-after-build", "after build"))
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
QUESTIONS = re.compile(r"question", re.IGNORECASE)
NUMBERED = re.compile(r"^\d+\.\s+\S")
STATUS = re.compile(r"^\**status\**\s*:\s*(.+)$", re.IGNORECASE)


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
                           packet if packet in names and packet != path.name else "", _questions(lines)))
    return sorted(found, key=lambda entry: (entry.changed, entry.name), reverse=True)


def over_one_read(folder: Path) -> list[tuple[str, int]]:
    """(name, characters) of the files a reader can't take in one call: candidates for splitting (F2)."""
    return [(entry.name, entry.characters) for entry in entries(folder) if entry.characters > ONE_READ]


def _cell(text: str, limit: int) -> str:
    text = " ".join(text.split()).replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def render(folder: Path, today: date, commit: str) -> str:
    """The index as Markdown: how to use it, then one row per file."""
    rows = entries(folder)
    long = sum(1 for entry in rows if entry.reads > 1)
    made = (f"Generated on {today.isoformat()} from the repository at `{commit}` by `scripts/spec-index.py`; do not "
            "edit it by hand. Read this file first, then the file you need with `read_file`.")
    reads = (f"- **Reads** is how many `read_file` calls a file takes ({READ_LIMIT:,} characters each). For the second "
             f"part of a longer file use `read_file(path, offset={READ_LIMIT})`, then `offset={READ_LIMIT * 2}`, and "
             "so on." + (f" {long} file{'s take' if long != 1 else ' takes'} more than one read." if long else ""))
    packet = ("- **Code packet** holds the code a spec cites, copied from the repository, since the repository is "
              "outside the Vault.")
    out = [
        "# Index of the specs in this folder",
        "",
        made,
        "",
        reads,
        "- **Status** is the file's own `Status:` line. \"not recorded\" means it has none, not that it is current.",
        packet,
        "- **Open questions** counts the numbered items under the file's \"Questions\" headings.",
        "",
        "| File | Title | Kind | Status | Changed | Reads | Code packet | Open questions |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for entry in rows:
        out.append(f"| `{entry.name}` | {_cell(entry.title, 90) or '(no title)'} | {entry.kind} | "
                   f"{_cell(entry.status, 110) or 'not recorded'} | {entry.changed.isoformat()} | {entry.reads} | "
                   f"{f'`{entry.packet}`' if entry.packet else ''} | {entry.questions or ''} |")
    return "\n".join(out) + "\n"
