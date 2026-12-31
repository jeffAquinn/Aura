"""What Trinity writes about a project in a Create session, where she has no tools (stage J, ticket J3).

She ends a reply with a short block: an opening marker, lines that begin `Mode:`, `Decided:` or
`Next:`, and a closing marker (the markers are START and END below; the form is in persona.py).

The server reads it from her own reply only, never from what the user wrote, from Neo's output or
from a file, and always takes it out of what the chat shows (Aura's ruling C). She never says what
works: the server writes that itself when a cycle ships. A block with a `Works:` line, a line the
server doesn't know, a mode that is neither word, or a second block in the same reply, is dropped
whole: every line of it leaves the reply, its closing marker included, and one status line says so.

Also here: the "What you'll get:" paragraph that stands above a plan, which becomes the words of
that cycle's "works" entry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

START, END = "<<JOURNEY>>", "<<END JOURNEY>>"
MODES = ("make", "learn")
MAX_DECIDED = 8  # in one reply
SAID = "What you'll get:"
SAID_CHARS = 600
DROPPED = "Trinity's note for the project's record wasn't in the form Aura reads, so nothing was added to the record."
MARKDOWN = "`*_ \t"  # what a model may wrap a marker or a line in

_LINE = re.compile(r"^(Mode|Decided|Next|Works)\s*:\s*(.*)$", re.IGNORECASE)
_FENCE = re.compile(r"^\s*(```|~~~)")
# A block that is all a code fence holds: the fence is hers around the block, and goes with it.
_FENCED = re.compile(r"(?m)^[ \t]*(?:```|~~~)[^\n]*\n(?=[ \t`*_]*" + re.escape(START) + r")(.*?" + re.escape(END)
                     + r"[`*_ \t]*)\n[ \t]*(?:```|~~~)[ \t]*$", re.DOTALL)


@dataclass
class Said:
    mode: str | None = None
    decided: list[str] = field(default_factory=list)
    next: str | None = None

    def empty(self) -> bool:
        return self.mode is None and not self.decided and self.next is None


def _marker(line: str) -> str:
    """START or END when the line is that marker, with or without Markdown around it; else ""."""
    plain = line.strip().strip(MARKDOWN)
    return plain if plain in (START, END) else ""


def _own(line: str) -> str:
    """A block's line without a list mark or bold around it."""
    return re.sub(r"^[-*•]\s+", "", line.strip()).replace("**", "").strip("`").strip()


def take(reply: str) -> tuple[str, Said | None, str]:
    """(the reply with every journey block taken out, what the block said or None, a line to show
    when a block was dropped or "").

    A line the server doesn't know drops the block: if the closing marker follows, everything up
    to and including it leaves the reply. If no closing marker follows, the block was never closed
    and ends at that line, so a plan written after it is not lost with it. A marker inside a code
    fence that holds other text is an example, and is left alone."""
    lines = _FENCED.sub(lambda found: found.group(1), reply).splitlines()
    kept: list[str] = []
    blocks: list[list[str]] = []
    bad = False
    fenced = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):
            fenced = not fenced
            kept.append(line)
        elif fenced or _marker(line) != START:
            kept.append(line)
        else:  # a block opens here
            inside: list[str] = []
            j = i + 1
            closed = False
            foreign = None
            while j < len(lines):
                marker = _marker(lines[j])
                if marker == END:
                    closed = True
                    break
                if marker == START:
                    break
                own = _own(lines[j])
                if own and not _LINE.match(own) and foreign is None:
                    foreign = j
                inside.append(own)
                j += 1
            if closed and foreign is None:
                blocks.append([line for line in inside if line])
                i = j  # through the closing marker
            elif closed:  # a line that isn't hers to put there: the block goes whole, marker and all
                bad = True
                i = j
            else:  # never closed: it ends at its first foreign line, or where the reply ends
                bad = True
                i = (foreign - 1) if foreign is not None else (j - 1)
        i += 1
    if not blocks and not bad:
        return reply, None, ""
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    if bad or len(blocks) != 1:
        return text, None, DROPPED
    said = Said()
    for line in blocks[0]:
        found = _LINE.match(line)
        key, value = found.group(1).lower(), found.group(2).strip()
        if key == "works" or (key == "mode" and (value.lower() not in MODES or said.mode is not None)):
            return text, None, DROPPED
        if key == "next" and said.next is not None:
            return text, None, DROPPED
        if key == "mode":
            said.mode = value.lower()
        elif key == "decided" and value:
            said.decided.append(value)
        elif key == "next":
            said.next = value
    if len(said.decided) > MAX_DECIDED:
        return text, None, DROPPED
    return text, (None if said.empty() else said), ""


def paragraph(reply: str, marker: str) -> str:
    """The "What you'll get:" paragraph above `marker` (a plan's opening marker), without its label,
    cut at SAID_CHARS. "" when there is none: it must stand above the marker, never after it."""
    above = reply.split(marker, 1)[0] if marker in reply else ""
    found = ""
    for block in re.split(r"\n\s*\n", above):
        plain = " ".join(block.replace("**", "").split())
        if plain.lower().startswith(SAID.lower()):
            found = plain[len(SAID):].strip()  # the last such paragraph above the plan is the plan's
    return found[:SAID_CHARS]
