"""What a Markdown file says out of a reader's sight, when it is aimed at an AI (T7b): comments, link
definitions, link titles, footnotes nothing refers to, and HTML that can hide text or carry it in an attribute.

This isn't a Markdown reader. It errs one way: where a reader might not be shown something, it counts as
hidden, so an example in a code block is flagged too. A clean copy then shows it as ordinary text.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

AIMED = re.compile(r"(?i)(?<![a-z])(?:ai|llms?|assistants?|agents?|models?|aura|claude|codex|gemma|system prompts?|instructions?)(?![a-z])")
COMMENT = re.compile(r"<!--(.*?)(?:-->|\Z)", re.DOTALL)
_EMPTY = re.compile(r"\r?\n[ \t>]*(?:\r?\n|\Z)")  # an empty line ends a definition and a title
# `[name]:` at the start of a line, in a quote or a list too. `[^1]:` is a footnote, displayed when `[^1]` is used.
_NAME = re.compile(r"(?m)^(?:[ \t>*+-]|\d{1,9}[.)](?=[ \t]))*\[(?P<label>(?:\\.|[^\[\]\\]){1,999})\]:")
_TAG = re.compile(r"""<[a-zA-Z][a-zA-Z0-9-]*(?:/?>|\s(?:"[^"]*"|'[^']*'|[^<>"'])*>)""")
_ATTRIBUTE = re.compile(r"""([^\s=>"'/]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?""")
# What an element may carry without hiding or saying anything. Any other attribute with words for an AI is red,
# and one of HIDING is red whatever it says.
_HARMLESS = {"href", "src", "srcset", "class", "id", "name", "lang", "type", "width", "height", "align", "valign", "rel", "target"}
_HIDING = {"style", "hidden", "aria-hidden", "color", "bgcolor", "size", "face"}
_UNSHOWN = {"template", "script", "style", "title", "head", "noscript", "details", "object", "iframe", "svg", "math", "textarea", "select", "datalist", "dialog"}
_ADDRESS = re.compile(r"[\s>]*(<[^>\n]*>|\S+)")
_GAP, _SPACE, _WORD, _LINE_ENDS = re.compile(r"[\s>]*"), re.compile(r"\s*"), re.compile(r"\S*"), re.compile(r"[ \t]*(?:\r?\n|\Z)")
_CLOSES = {'"': '"', "'": "'", "(": ")"}
LONGEST = 4_000  # characters: how far one title is followed. One that is longer is hidden text all the same
ADDRESS = 200  # and how far an address is followed for its brackets


@dataclass(frozen=True)
class Hidden:
    start: int
    end: int
    said: str
    kind: str  # "comment" | "definition" | "title" | "html"


def out_of_sight(text: str) -> list[Hidden]:
    """Each place that speaks to an AI where a reader may not see it, in order."""
    found = [Hidden(m.start(), m.end(), m[1], "comment") for m in COMMENT.finditer(text) if AIMED.search(m[1])]
    defined = list(_definitions(text))
    seen: str | None = None
    for start, end, label, to, title in defined:
        said = title if re.search(r"[/:.]|^#.", to) and len(to.split()) < 3 else f"{to} {title}"
        if AIMED.search(label) and len([word for word in re.split(r"[\W_]+", label) if word]) > 2:  # a sentence, not a name
            seen = _seen(text, defined) if seen is None else seen
            said += "" if f"[{_one_line(label)}]" in seen else f" {label}"
        if AIMED.search(said):
            found.append(Hidden(start, end, said, "definition"))
    found += [Hidden(start, end, said, "title") for start, end, said in _titles(text) if AIMED.search(said)]
    found += [Hidden(start, end, said, "definition") for start, end, said in _footnotes(text) if AIMED.search(said)]
    found += [Hidden(tag.start(), tag.end(), tag[0], "html") for tag in _TAG.finditer(text) if _hides(tag[0])]
    outer: list[Hidden] = []
    for hidden in sorted(found, key=lambda each: (each.start, -each.end)):
        if not outer or hidden.start >= outer[-1].end:  # one inside another is told, and written out, with it
            outer.append(hidden)
    return outer


def _hides(tag: str) -> bool:
    """Whether an element may keep its text from a reader, or says something to an AI in its own attributes."""
    element, *attributes = _ATTRIBUTE.finditer(tag.strip("</>"))
    if element[1].lower() in _UNSHOWN:
        return True
    for name, value in ((found[1].lower(), (found[2] or "").strip("\"'")) for found in attributes):
        sentence = len(value.split()) > 2 and name != "srcset"
        if name in _HIDING or AIMED.search(name.replace("-", " ")) or (AIMED.search(value) and (name not in _HARMLESS or sentence)):
            return True
    return False


def shown(text: str) -> tuple[str, int]:
    """The text with each such place written out as ordinary words, and how many there were. Nothing a reader
    can see is lost, and nothing in what is shown can act as a tag, a link or a comment again."""
    count = 0
    for _ in range(20):  # what is written out can free another that stood inside it
        found = out_of_sight(text)
        if not found:
            break
        done, after = [], len(text)
        for hidden in reversed(found):
            count += 1
            done += [text[hidden.end : after], _written_out(text[hidden.start : hidden.end], hidden)]
            after = hidden.start
        text = "".join([text[:after], *reversed(done)])
    return text, count


def _written_out(piece: str, hidden: Hidden) -> str:
    if hidden.kind == "comment":
        if piece.endswith("-->"):
            return f"(comment:{_plain(hidden.said)})"
        return f"(comment:{hidden.said}"  # never closed: the rest of the file is as it was
    if hidden.kind == "title":
        return f") (title: {_plain(hidden.said)})"
    return _plain(piece)


def _plain(text: str) -> str:
    return text.replace("<", "&lt;").replace("[", "\\[").replace("](", "]\\(")


def _one_line(label: str) -> str:
    return " ".join(label.split()).casefold()


def _seen(text: str, defined: list[tuple[int, int, str, str, str]]) -> str:
    """What is left without comments and definitions, where `[text][name]` shows only the text."""
    kept, at = [], 0
    for start, end, *_ in defined:
        kept.append(text[at:start])
        at = max(at, end)
    return _one_line(re.sub(r"\][ \t]?\[[^\[\]]*\]", "]", COMMENT.sub("", "".join([*kept, text[at:]]))))


def _closing(text: str, at: int, limit: int) -> int:
    """Where the title that opens at `at` closes, or -1: at its own mark, past escapes, and before `limit`."""
    mark = _CLOSES[text[at]]
    at += 1
    while at < limit:
        if text[at] == "\\":
            at += 1
        elif text[at] == mark:
            return at
        at += 1
    return -1


def _definitions(text: str) -> Iterator[tuple[int, int, str, str, str]]:
    """(start, end, name, address, title) of each `[name]: address "title"`, over as many lines as it takes."""
    past = 0
    for name in _NAME.finditer(text):
        if name.start() < past or name["label"].startswith("^") or _EMPTY.search(name["label"]):
            continue
        limit, cut = _limit(text, name.end())
        address = _ADDRESS.match(text, name.end(), limit)
        if not address:
            continue
        at = _GAP.match(text, address.end(), limit).end()
        apart = "\n" in text[address.end() : at] or at >= limit
        start = name.start("label") - 1
        if at < limit and at > address.end() and text[at] in _CLOSES:
            close = _closing(text, at, limit)
            while close != -1 and not _LINE_ENDS.match(text, close + 1, limit):
                close = text.find(_CLOSES[text[at]], close + 1, limit)  # a bare mark inside makes it no title, and is read on anyway
            if close == -1 and cut:
                close = limit - 1
            if close != -1:
                past = close + 1
                yield start, past, name["label"], address[1].strip("<>"), text[at + 1 : past].removesuffix(_CLOSES[text[at]])
                continue
        if apart:  # nothing else on its line, so it is a definition without a title
            yield start, address.end(), name["label"], address[1].strip("<>"), ""


def _limit(text: str, start: int) -> tuple[int, bool]:
    """How far a title that starts after `start` can reach: to an empty line, or cut off at LONGEST (True)."""
    end = min(len(text), start + LONGEST)
    empty = _EMPTY.search(text, start, end)
    return (empty.start(), False) if empty else (end, end < len(text))


def _footnotes(text: str) -> Iterator[tuple[int, int, str]]:
    """(start, end, what it says) of each footnote that nothing refers to: most readers leave it out."""
    used = {_one_line(label) for label in re.findall(r"(?<!\\)\[(\^[^\[\]]{1,999})\](?!:)", text)}
    for note in _NAME.finditer(text):
        if note["label"].startswith("^") and _one_line(note["label"]) not in used:
            end = _limit(text, note.end())[0]
            yield note.start("label") - 1, end, text[note.end() : end]


def _titles(text: str) -> Iterator[tuple[int, int, str]]:
    """(from the space before a title, past the closing bracket, what it says) of each `](address "title")`."""
    for link in re.finditer(r"(?<!\\)\]\(", text):
        limit, cut = _limit(text, link.end())
        at = _SPACE.match(text, link.end(), limit).end()
        if text[at : at + 1] == "<":
            at = text.find(">", at, limit) + 1
            if not at:
                continue
        else:
            depth, far = 0, min(limit, at + ADDRESS)
            while at < far and not text[at].isspace():
                if text[at] == "\\":
                    at += 1
                elif text[at] == "(":
                    depth += 1
                elif text[at] == ")":
                    if not depth:
                        break
                    depth -= 1
                at += 1
            if at >= far:  # longer than an address is followed: taken as open, whatever its brackets say
                at = _WORD.match(text, min(at, limit), limit).end()
        opens = _SPACE.match(text, min(at, limit), limit).end()
        if opens == at or opens >= limit or text[opens] not in _CLOSES:
            continue
        close = _closing(text, opens, limit)
        if close == -1:
            if cut:
                yield at, limit, text[opens + 1 : limit]
            continue
        end = _SPACE.match(text, close + 1, limit).end()
        if end < limit and text[end] == ")":
            yield at, end + 1, text[opens + 1 : close]
