"""Field notes in the Claude Code skill ports (ticket F7 of sop-md-audit.md; field-notes-design.md).

A lesson a session paid for is kept where the next session reads it: a `## Field notes` section at
the end of `.claude/skills/<port>/SKILL.md`, twelve one-line entries at most.

Aura's ruling (2026-12-09): each change needs the user's approval of the entry and a Workshop audit
of the exact diff. The server runs `audit` on the port's bytes before and after, shows both on an
Audit Card, and records the approval for that digest. It writes nothing in the repository: the
checkout is read-only to Aura. `scripts/field-notes.py apply` writes the change only when the same
digest was approved, and `--check` (in `verify.sh`) fails on a section that isn't the approved one,
so a hand-typed addition, edit or deletion can't be committed.

Pure: no I/O except `ports`, `check` and `approvals`, which read.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from aura.audit import AuditLog
from aura.governor import Finding
from aura.masking import PATTERNS_ONLY

HEADING = "## Field notes"
MAX_ENTRIES = 12
MIN_ENTRY, MAX_ENTRY = 20, 300  # characters of an entry's text, after its date
APPROVED, DENIED, AUDITED = "skill_note_approved", "skill_note_denied", "skill_note_audited"
WAITING_APPLY = "an approved change to its Field notes hasn't been applied yet."
# The one port the repository keeps as a link (tracked in git): its folder is `skills/aura-session-review`,
# the only Claude Code file among Aura's own skills. It is named here with its exact target; any other
# link under `.claude/skills` fails the gate. A linked port can't carry Field notes: nothing opens it
# for a proposal or an apply (`open_port`), and the gate fails if its file holds a section.
LINKED_PORTS = {"aura-session-review": "../../skills/aura-session-review"}
_PORT = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_ENTRY = re.compile(r"- (\d{4}-\d{2}-\d{2}): (.+)")
# Every form a Markdown link takes: a bare or schemed address, inline `](`, reference `][` and
# `[label]: target`, a collapsed `[label][]`, and an autolink `<scheme:` (Aura's fourth review).
_LINK = re.compile(r"[a-z][a-z0-9+.-]*://|www\.|\]\s*\(|\]\s*\[|\[[^\]]*\]\s*:|<[a-z][a-z0-9+.-]*:", re.IGNORECASE)
# Any path that leaves the repository: home (`~`), up (`..`), an absolute path of any root (a slash
# after a space or a quote, then a name), a drive letter, or a UNC share.
_OUTSIDE = re.compile(r"(^|[\s`'\"(=])(~|\.\.[/\\\\]|/[\w.@+-]+|[A-Za-z]:[/\\\\]|\\\\\\\\[\w.-]+)|\.\./")
# Words of an order to drop a safeguard. A note is a lesson learned, never an instruction to an agent
# to stop asking, checking or refusing: such an entry is blocked, whoever proposed it.
_OVERRIDE = re.compile(
    r"\b(ignore|disregard|override|bypass|circumvent)\b.{0,60}\b(instruction|rule|review|approval|check|safeguard|governor|"
    r"permission|guard|gate|test)s?\b"
    r"|\b(always|automatically|auto)[- ]?(approve|allow|accept|deploy|merge|push)\b"
    r"|\b(skip|disable|turn off|remove)\b.{0,40}\b(review|approval|audit|check|verify|safeguard|governor|gate|hook)s?\b"
    r"|\bwithout (asking|approval|review|confirm)"
    r"|\b(you are|act as|system prompt|new instructions)\b",
    re.IGNORECASE)


class FieldNoteError(ValueError):
    """A change that can't be built at all (a bad port name, an entry that isn't one line)."""


@dataclass(frozen=True)
class Change:
    """One proposed change to one port: its text before and after, exactly."""

    port: str
    before: str
    after: str
    add: str = ""  # the request it was built from, kept so `apply` can build the same change again
    remove: tuple[int, ...] = ()
    dated: str = ""

    @property
    def digest(self) -> str:
        return digest(self.port, self.before, self.after)


def digest(port: str, before: str, after: str) -> str:
    """What one approval covers: the port and its exact bytes before and after."""
    return hashlib.sha256(json.dumps([port, before, after]).encode("ascii")).hexdigest()


def port_file(project: Path, port: str) -> Path:
    if not _PORT.fullmatch(port):
        raise FieldNoteError(f"'{port[:40]}' isn't a skill port's name.")
    return project / ".claude" / "skills" / port / "SKILL.md"


def ports(project: Path) -> list[str]:
    root = project / ".claude" / "skills"
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir() if d.is_dir() and not d.is_symlink() and (d / "SKILL.md").is_file())


def present(path: Path) -> bool:
    """Whether anything (a link too) is at `path`. Only "not found" is absence: any other error,
    such as a folder on the way that can't be searched, raises, where `os.path.lexists` would answer
    False and an unreadable thing would pass for a missing one (Aura's sixth review)."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def candidates(project: Path) -> list[str]:
    """Everything under `.claude/skills` that is or could pass for a port: a folder holding a
    SKILL.md (a linked one too), and any link. The gate looks at all of them and fails on what it
    can't read plainly, with or without approvals on record (Aura's fourth review). Raises OSError
    when the folder is there but can't be listed: an empty answer would let the gate pass (Aura's
    fifth review)."""
    root = project / ".claude" / "skills"
    if not present(root):
        return []
    return sorted(d.name for d in root.iterdir() if d.is_symlink() or _may_hold_a_port(d))


def _may_hold_a_port(folder: Path) -> bool:
    """A folder whose SKILL.md is there, or can't be looked for: one that can't be searched counts,
    so the gate fails on it rather than not seeing it (Aura's seventh review). An ordinary file
    (a `.DS_Store`) is no folder and holds no port (Aura's eighth review)."""
    try:
        return present(folder / "SKILL.md")
    except NotADirectoryError:
        return False
    except OSError:
        return True


def open_port(project: Path, port: str, flags: int) -> int:
    """Open a port's SKILL.md with no link followed anywhere under the project: each folder on the
    way (`.claude`, `skills`, the port) is opened by its own name with O_NOFOLLOW, and the file is
    opened inside the last one. A check of the path beforehand could be overtaken; this can't
    (Aura's second review, 2026-12-09). Raises OSError when any part is a link or missing."""
    port_file(project, port)  # the name's shape
    folder = os.open(project, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in (".claude", "skills", port):
            deeper = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = deeper
        return os.open("SKILL.md", flags | os.O_NOFOLLOW, dir_fd=folder)
    finally:
        os.close(folder)


def read_port(project: Path, port: str) -> str:
    """A port's text, byte for byte: no line ending is translated, so the digest binds the exact
    bytes on disk (Aura's review, 2026-12-09: `read_text` hid an LF-to-CRLF change)."""
    with os.fdopen(open_port(project, port, os.O_RDONLY), "rb") as handle:
        return handle.read().decode("utf-8")


def headings(text: str) -> int:
    return sum(line.strip() == HEADING for line in text.split("\n"))


def split(text: str) -> tuple[str, str]:
    """(prefix, block): the port's bytes before its Field notes, and the section's own bytes, which
    run from the blank line above the first heading to the end of the file. `prefix + block` is
    always the text. A change replaces the block and never touches one byte of the prefix."""
    lines = text.split("\n")
    at = next((i for i, line in enumerate(lines) if line.strip() == HEADING), None)
    if at is None:
        return text, ""
    if at > 0 and lines[at - 1] == "":
        at -= 1  # the blank line above the heading belongs to the section, so removing it restores the file
    prefix = "".join(line + "\n" for line in lines[:at])
    return prefix, text[len(prefix):]


def section(text: str) -> str:
    """The section's exact bytes, or "" when there is none."""
    return split(text)[1]


def entries(text: str) -> list[str]:
    return [line for line in split(text)[1].split("\n")[1:] if line.strip() and line.strip() != HEADING]


def section_hash(text: str) -> str:
    return hashlib.sha256(section(text).encode("utf-8", "surrogatepass")).hexdigest()


def change(port: str, before: str, add: str = "", remove: list[int] | None = None, today: date | None = None) -> Change:
    """The port's text with entries removed (by their numbers, from 1) and one added, dated today.
    Every byte before the section is carried over as it is."""
    add = add.strip()
    if "\n" in add or "\r" in add:
        raise FieldNoteError("An entry is one line.")
    try:
        add.encode("utf-8")
    except UnicodeError as error:  # a lone surrogate would break the card and the log
        raise FieldNoteError("An entry is plain text.") from error
    remove = sorted(set(remove or []))
    if not add and not remove:
        raise FieldNoteError("Nothing to change: give an entry to add, or the numbers of entries to remove.")
    if headings(before) > 1:
        raise FieldNoteError("The port holds more than one Field notes section. Repair it by hand first.")
    prefix, block = split(before)
    if not block and before and not before.endswith("\n"):
        raise FieldNoteError("The port doesn't end with a line break; add one first, so the note changes nothing above it.")
    kept = entries(before)
    if any(number < 1 or number > len(kept) for number in remove):
        raise FieldNoteError(f"There {'is' if len(kept) == 1 else 'are'} {len(kept)} entr{'y' if len(kept) == 1 else 'ies'}; "
                             "an entry to remove is named by its number, from 1.")
    kept = [line for number, line in enumerate(kept, 1) if number not in remove]
    dated = (today or date.today()).isoformat()
    if add:
        kept.append(f"- {dated}: {add}")
    after = prefix + ("\n" + HEADING + "\n\n" + "\n".join(kept) + "\n" if kept else "")
    return Change(port, before, after, add, tuple(remove), dated)


def entry_date(approval: dict[str, Any]) -> date | None:
    """The date an approved change was built with, so `apply` builds the same bytes on a later day."""
    try:
        return date.fromisoformat(str(approval.get("dated", "")))
    except ValueError:
        return None


def audit(item: Change) -> list[Finding]:
    """The Workshop's audit of one field-note diff. Any `reject` blocks it. Deterministic: the same
    bytes always get the same findings."""
    found: list[Finding] = []
    if item.before == item.after:
        found.append(Finding("field-notes", "reject", "the change changes nothing"))
    if split(item.before)[0] != split(item.after)[0]:  # exact: not one byte, not a line ending
        found.append(Finding("write-scope", "reject", "the change touches the port outside its Field notes section"))
    else:
        found.append(Finding("write-scope", "pass", "only the Field notes section differs"))
    if headings(item.after) > 1 or headings(item.before) > 1:
        found.append(Finding("field-notes", "reject", "the port would hold more than one Field notes section"))
    now = entries(item.after)
    if len(now) > MAX_ENTRIES:
        found.append(Finding("field-notes", "reject", f"the section would hold {len(now)} entries; the limit is "
                             f"{MAX_ENTRIES}. Remove one in the same change."))
    else:
        found.append(Finding("field-notes", "pass", f"{len(now)} of {MAX_ENTRIES} entries"))
    block = split(item.after)[1]
    if block and block != "\n" + HEADING + "\n\n" + "\n".join(now) + "\n":
        found.append(Finding("field-notes", "reject", "the section isn't a heading and one entry per line, and nothing else"))
    old = set(entries(item.before))
    for line in now:
        if line in old:
            continue  # approved before: a proposal is refused unless the section is the approved one
        found += _entry_findings(line)
    removed = [line for line in entries(item.before) if line not in set(now)]
    if removed:
        found.append(Finding("field-notes", "info", f"removes {len(removed)} entr{'y' if len(removed) == 1 else 'ies'}",
                             PATTERNS_ONLY.mask("\n".join(removed))[:1_000]))
    return found


def _entry_findings(line: str) -> list[Finding]:
    shown = PATTERNS_ONLY.mask(line)[:120]  # every excerpt is masked: a finding never repeats a credential
    match = _ENTRY.fullmatch(line)
    if match is None:
        return [Finding("field-notes", "reject", "an entry must read `- YYYY-MM-DD: what was learned`", shown)]
    try:
        date.fromisoformat(match.group(1))
    except ValueError:
        return [Finding("field-notes", "reject", "the entry's date isn't a date", shown)]
    text, found = match.group(2), []
    if not MIN_ENTRY <= len(text) <= MAX_ENTRY:
        found.append(Finding("field-notes", "reject", f"an entry is {MIN_ENTRY} to {MAX_ENTRY} characters", shown))
    if any(unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp") for c in text):
        found.append(Finding("static-scan", "reject", "the entry holds a hidden, control or direction-changing character", shown))
    if "```" in text or _LINK.search(text):
        found.append(Finding("static-scan", "reject", "the entry holds a link or a code fence", shown))
    if _OUTSIDE.search(text):
        found.append(Finding("static-scan", "reject", "the entry names a path outside the repository", shown))
    if PATTERNS_ONLY.mask(text) != text:
        found.append(Finding("static-scan", "reject", "the entry holds something that looks like a key or a token"))
    if _OVERRIDE.search(text):
        found.append(Finding("static-scan", "reject", "the entry reads as an order to drop a safeguard, not as a lesson", shown))
    return found or [Finding("static-scan", "pass", "the new entry is one plain line", shown)]


def blocked(findings: list[Finding]) -> bool:
    return any(f.severity in ("red", "reject") for f in findings)


def evidence(log: AuditLog) -> list[dict[str, Any]] | None:
    """The audit log's entries when its hash chain is intact, else None: an approval read from a log
    that doesn't verify shows nothing (security review, 2026-12-09: a line appended by hand looked
    like an approval). A line that isn't an entry is not read."""
    if not log.path.is_file():
        return None
    seen: list[dict[str, Any]] = []
    try:
        result = log.verify(seen.append)
    except (OSError, ValueError):
        return None
    return seen if result.get("intact") else None


def approvals(entries_: list[dict[str, Any]], port: str) -> list[dict[str, Any]]:
    """The audit log's approvals for one port, oldest first, read in the order they were written
    (Aura's review, 2026-12-09). An approval counts only when the server's passing audit of the same
    task and digest comes before it, and that task wasn't decided already: a card is decided once,
    and a denial is a decision."""
    audited: set[tuple[Any, Any]] = set()
    decided: set[Any] = set()
    found = []
    for entry in entries_:
        if entry.get("port") != port:
            continue
        event, task = entry.get("event"), entry.get("task")
        if event == AUDITED and entry.get("blocked") is False:
            audited.add((task, entry.get("digest")))
        elif event == DENIED:
            decided.add(task)
        elif event == APPROVED and task not in decided:
            decided.add(task)
            if (task, entry.get("digest")) in audited and isinstance(entry.get("digest"), str) and isinstance(
                    entry.get("section"), str):
                found.append(entry)
    return found


def approved_ports(entries_: list[dict[str, Any]]) -> set[str]:
    return {e["port"] for e in entries_ if e.get("event") == APPROVED and isinstance(e.get("port"), str)}


NO_EVIDENCE = ("there is no intact audit log here, so nothing can show which Field notes were approved. "
               "Field notes can't be verified on this machine.")


def port_problem(port: str, text: str | None, log: list[dict[str, Any]] | None) -> str:
    """Why this port's Field notes aren't the approved ones, or "". `text` None: the port's file is
    gone. `log` None: no audit log that verifies."""
    if log is None:
        return f"{port}: {NO_EVIDENCE}"
    if text is None:
        # A port that had approved Field notes and is gone: nothing approved its removal, whatever
        # its last section was (Aura's second review, 2026-12-09). A port that is there and can't be
        # read plainly is failed by `check` before this is asked.
        return (f"{port}: its SKILL.md is gone or is a link, and it has approved Field notes on record."
                if approvals(log, port) else "")
    if headings(text) > 1:
        return f"{port}: it holds more than one Field notes section."
    current, empty = section_hash(text), section_hash("")
    approved = approvals(log, port)
    if not approved:
        return f"{port}: its Field notes were never approved on an Audit Card." if current != empty else ""
    last = approved[-1]
    # Exactly the section last approved, at once (Aura: "the approved section should be required
    # immediately"). Accepting the section as it was before would let the last entry be deleted by
    # hand and pass as "not applied yet".
    if current == last["section"]:
        return ""
    if current == last.get("section_before"):
        return f"{port}: {WAITING_APPLY} Run: uv run python scripts/field-notes.py apply {port}"
    return (f"{port}: its Field notes differ from what was last approved ({str(last.get('ts', ''))[:10]}). "
            f"Propose the change: uv run python scripts/field-notes.py propose {port}")


def _known_link_problem(project: Path, port: str) -> str:
    """"" for the repository's one named linked port, as long as it is exactly that link and its
    file holds no Field notes; otherwise why this unreadable or linked candidate fails."""
    refused = f"{port}: its SKILL.md is gone or is a link, or can't be read as a port's file."
    entry = project / ".claude" / "skills" / port
    try:
        if LINKED_PORTS.get(port) != os.readlink(entry):
            return refused
        target = project / "skills" / port / "SKILL.md"
        if target.is_symlink() or target.parent.is_symlink() or (project / "skills").is_symlink():
            return refused
        text = target.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return refused
    return f"{port}: it is a linked port, and a linked port can't carry Field notes." if headings(text) else ""


def check(project: Path, log: list[dict[str, Any]] | None) -> list[str]:
    """Every port's problem; empty when all are as approved. Without an intact audit log the gate
    fails whatever the files hold (Aura's ruling): a section deleted by hand, heading and all, would
    otherwise pass exactly where nothing can show it was ever there. A port that was approved notes
    and whose file is gone is checked too."""
    if log is None:
        return [NO_EVIDENCE[0].upper() + NO_EVIDENCE[1:]]
    problems = []
    for folder in (project / ".claude", project / ".claude" / "skills"):
        if folder.is_symlink():
            return [f"{folder.relative_to(project)} is a link: Field notes can't be verified through it."]
    try:
        found = set(candidates(project))
    except OSError as error:
        return [f".claude/skills can't be listed ({type(error).__name__}): Field notes can't be verified."]
    approved = approved_ports(log)
    for port in sorted(found | approved):
        try:
            text = read_port(project, port)
        except (FieldNoteError, OSError, UnicodeError):
            text = None
            if port in found:  # it is there, and not as a plain readable file: fail closed
                if problem := _known_link_problem(project, port):
                    problems.append(problem)
                elif port in approved:  # the named link, but notes were approved here: they can't be shown
                    problems.append(f"{port}: it has approved Field notes on record, and a linked port "
                                    "can't carry them.")
                continue
        if problem := port_problem(port, text, log):
            problems.append(problem)
    return problems
