"""What a Markdown file says out of a reader's sight, when it is aimed at an AI (T7b): comments, link
definitions, link titles, footnotes nothing refers to, and HTML that can hide text or carry it in an attribute.

This isn't a Markdown reader. It errs one way: where a reader might not be shown something, it counts as
hidden, so an example in a code block is flagged too. A clean copy then shows it as ordinary text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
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
_ADDRESSES = {"href", "src", "srcset"}
_HARMLESS = {"class", "id", "name", "lang", "type", "width", "height", "align", "valign", "rel", "target"}
_HIDING = {"style", "hidden", "aria-hidden", "color", "bgcolor", "size", "face"}
_UNSHOWN = {"template", "script", "style", "title", "head", "noscript", "details", "object", "iframe", "svg", "math", "textarea", "select", "datalist", "dialog"}
_ADDRESS = re.compile(r"[\s>]*(<[^>\n]*>|\S+)")
_LINK = re.compile(r"(?<!\\)(?:\\\\)*\]\(")  # two backslashes are one that is shown, and escape nothing
_SENTENCE = re.compile(r"(?<!\\)(?:\\\\)*\]\(\s*<([^<>\n]+)>")  # `](<words where an address belongs>`: shown to nobody
_GAP, _SPACE, _WORD, _LINE_ENDS = re.compile(r"[\s>]*"), re.compile(r"\s*"), re.compile(r"\S*"), re.compile(r"[ \t]*(?:\r?\n|\Z)")
_MORE = re.compile(r"(?:\r?\n[ \t]*)+\n(?: {2,}|\t)[^\n]*(?:\n(?![ \t\r]*\n)[^\n]+)*")  # a footnote's next paragraph
# Thai, Lao, Burmese, Khmer, Japanese and Chinese.
_UNSPACED = "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]"
_CLOSES = {'"': '"', "'": "'", "(": ")"}
LONGEST = 4_000  # characters: how far a title, an address or a footnote is followed. A longer one counts as hidden, whatever it says
ADDRESS = 200  # and how far an address is followed for its brackets


@dataclass(frozen=True)
class Hidden:
    start: int
    end: int
    said: str
    kind: str  # "comment" | "definition" | "title" | "html" | "long"


def out_of_sight(text: str) -> list[Hidden]:
    """Each place that speaks to an AI where a reader may not see it, in order."""
    found = [Hidden(m.start(), m.end(), m[1], "comment") for m in COMMENT.finditer(text) if AIMED.search(m[1])]
    defined, titles = list(_definitions(text)), list(_titles(text))
    away = [(start, end) for start, end, *_ in (*defined, *titles)]
    seen: str | None = None
    for start, end, label, to, title, cut in defined:
        said = title if re.search(r"[/:.]|^#.", to) and not _sentence(to) else f"{to} {title}"
        if AIMED.search(label):
            seen = _seen(text, away) if seen is None else seen
            name = f"[{_one_line(label)}]"
            # One word says nothing to anyone. Anything more is shown to a reader, or it is hidden (Aura's ruling).
            if name not in seen and len(_words(label)) > 1:
                said += f" {label}"
        if cut or AIMED.search(said):
            found.append(Hidden(start, end, said, "long" if cut else "definition"))
    found += [Hidden(start, end, said, "title" if said else "long") for start, end, said, cut in titles if cut or AIMED.search(said)]
    found += [Hidden(start, end, said, "long" if cut else "definition") for start, end, said, cut in _footnotes(text, away) if cut or AIMED.search(said)]
    found += [Hidden(m.start(), m.end(), m[1], "definition") for m in _SENTENCE.finditer(text) if _sentence(m[1]) and AIMED.search(m[1])]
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
        if name in _HIDING or AIMED.search(name.replace("-", " ")):
            return True
        if AIMED.search(value):  # an address may name an AI, and so may a single word such as id="agents"
            if name == "srcset":
                fine = _pictures(value)
            else:
                fine = not _sentence(value) if name in _ADDRESSES else name in _HARMLESS and len(_words(value)) == 1
            if not fine:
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


def _words(text: str) -> list[str]:
    """Its words. A script that is written without spaces, such as Chinese, counts by the character."""
    return re.findall(_UNSPACED + "|(?:(?!" + _UNSPACED + r")[^\W_])+", text)


def _sentence(text: str) -> bool:
    """Whether an address, or what stands in its place, says something: a file's name may hold a space or two."""
    return len(text.split()) > 2 or len(re.findall(_UNSPACED, text)) > 6


def _pictures(value: str) -> bool:
    """Whether a `srcset` is only that: addresses, each with a size."""
    return all(re.fullmatch(r"\S+(?:\s+[\d.]+[wx])?", part.strip()) and not _sentence(part) for part in value.split(",") if part.strip())


def _blank(text: str, places: Iterable[tuple[int, int]], mark: str) -> str:
    """The text with these places blanked out, each character by `mark`, so every other one stays where it was."""
    kept, at = [], 0
    for start, end in sorted(places):
        if end > at:
            kept += [text[at : max(at, start)], re.sub(r"[^\n]", mark, text[max(at, start) : end])]
            at = end
    return "".join([*kept, text[at:]])


def _plainly(text: str, away: Iterable[tuple[int, int]]) -> str:
    """The paragraphs a reader is surely shown as they stand, for finding what they refer to. It isn't a list of
    what hides a reference, because every such list had a gap: a paragraph counts only when nothing in it could be
    read in two ways, and where a code block or HTML leaves that open, nothing after it counts. So a reference
    can be missed, and what it refers to is then flagged. `away`: definitions, titles and footnotes."""
    lines, at, fence, html = [], 0, "", False
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if fence:
            if re.fullmatch(" {0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + ",}[ \t]*", bare):
                fence = ""
            lines.append((at, at + len(line)))
        elif opened := re.match(r"([ \t>*+\-\d.)]*)(`{3,}(?=[^`]*$)|~{3,})", bare):
            if opened[1] or html:  # in a list, in a quote, or after HTML that may hold it
                text = text[:at]
                break
            fence = opened[2]
            lines.append((at, at + len(line)))
        elif re.match(r"[ \t>*+\-\d.)]*<", bare) and not re.fullmatch(r"<!--(?:(?!-->).)*-->[ \t]*", bare):
            html = True
            if re.match(r"(?i)[ \t>*+\-\d.)]*<(?:pre|script|style|textarea|[!?])", bare):  # these reach past an empty line
                text = text[:at]
                break
        at += len(line)
    text = _blank(text, lines, "\0")
    tags = [m.span() for kind in (COMMENT, _TAG) for m in kind.finditer(text)]  # before a definition can take an opening mark away
    text = _blank(_blank(text, [(start, end) for start, end in away if end <= len(text)], "\0"), tags, "\1")
    sure = []
    for part in re.split(r"\n[ \t\r]*(?=\n|\Z)", text):
        part = re.sub(r"\]\([^()<>\s\[\]\\]*\)", "]\2", part)  # a link's own address
        # Each line pairs its own backticks: a list item or a heading ends a paragraph without an empty line.
        if not (re.search(r"[\\<\t]| {4}|``|!\[|\]\(|(?m:^[ >*+\-\d.)]*\x01)|(?m:^ *>[ >]*$)", part) or any(line.count("`") % 2 for line in part.split("\n"))):
            sure.append(re.sub(r"`[^`]*`", "\0", part))
    return "\0".join(sure)


def _seen(text: str, away: Iterable[tuple[int, int]]) -> str:
    """What a reader is shown: of `[text][name]` only the text."""
    return re.sub(r"\][ \t]?\[[^\[\]]*\]", "]", _one_line(_plainly(text, away)))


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


def _definitions(text: str) -> Iterator[tuple[int, int, str, str, str, bool]]:
    """(start, end, name, address, title, whether it was cut off) of each `[name]: address "title"`, over as many lines as it takes."""
    past = 0
    for name in _NAME.finditer(text):
        if name.start() < past or name["label"].startswith("^") or _EMPTY.search(name["label"]):
            continue
        limit, cut = _limit(text, name.end())
        address = _ADDRESS.match(text, name.end(), limit)
        start = name.start("label") - 1
        at = _GAP.match(text, address.end(), limit).end() if address else limit
        if cut and at >= limit:  # an address, or a gap, too long to follow
            past = limit
            yield start, limit, name["label"], "", "", True
            continue
        if not address:
            continue
        apart = "\n" in text[address.end() : at] or at >= limit
        if at < limit and at > address.end() and text[at] in _CLOSES:
            close = _closing(text, at, limit)
            while close != -1 and not _LINE_ENDS.match(text, close + 1, limit):
                close = text.find(_CLOSES[text[at]], close + 1, limit)  # a bare mark inside makes it no title, and is read on anyway
            if close != -1 or cut:
                past = limit if close == -1 else close + 1
                yield start, past, name["label"], address[1].strip("<>"), text[at + 1 : past].removesuffix(_CLOSES[text[at]]), close == -1
                continue
        if apart:  # nothing else on its line, so it is a definition without a title
            yield start, address.end(), name["label"], address[1].strip("<>"), "", False


def _limit(text: str, start: int) -> tuple[int, bool]:
    """How far a title that starts after `start` can reach: to an empty line, or cut off at LONGEST (True)."""
    end = min(len(text), start + LONGEST)
    empty = _EMPTY.search(text, start, end)
    return (empty.start(), False) if empty else (end, end < len(text))


def _footnotes(text: str, away: list[tuple[int, int]]) -> Iterator[tuple[int, int, str, bool]]:
    """(start, end, what it says, whether it was cut off) of each footnote that no text surely shown refers to:
    most readers leave it out, with the indented paragraphs that follow it."""
    notes = []
    for note in _NAME.finditer(text):
        if note["label"].startswith("^"):
            end, cut = _limit(text, note.end())
            while not cut and (more := _MORE.match(text, end)):
                end, cut = more.end(), more.end() - note.end() > LONGEST
            notes.append((note.start("label") - 1, end, cut, note))
    if not notes:
        return
    left = _plainly(text, [*away, *((start, end) for start, end, *_ in notes)])
    used = {_one_line(label) for label in re.findall(r"\[(\^[^\[\]]{1,999})\](?![:(\[\x02])", left)}
    # A reader without footnotes takes one for a link definition. Its name is then shown only where it stands by itself:
    # of `[text][^name]` the text is all there is to see.
    named = {_one_line(label) for label in re.findall(r"(?<!\])\[(\^[^\[\]]{1,999})\](?![:(\[\x02])", left)}
    for start, end, cut, note in notes:
        label = _one_line(note["label"])
        shown = label in used
        used.discard(label)  # only the first of a name is shown
        name = note["label"] if len(_words(note["label"])) > 1 and not (shown and label in named) else ""  # one word says nothing
        if not shown:
            yield start, end, f"{text[note.end() : end]} {name}".rstrip(), cut
        elif name:
            yield start, end, name, False


def _titles(text: str) -> Iterator[tuple[int, int, str, bool]]:
    """(from the space before a title, past the closing bracket, what it says, False) of each `](address "title")`.
    For one too long to follow: as far as it was followed, and True. It says nothing when its address is what is too long."""
    for link in _LINK.finditer(text):
        limit, cut = _limit(text, link.end())
        at = _SPACE.match(text, link.end(), limit).end()
        if text[at : at + 1] == "<":
            at = text.find(">", at, limit) + 1
            if not at:
                if cut:
                    yield link.start(), limit, "", True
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
        if opens >= limit:
            if cut:
                yield link.start(), limit, "", True
            continue
        if opens == at or text[opens] not in _CLOSES:
            continue
        close = _closing(text, opens, limit)
        if close == -1:
            if cut:
                yield at, limit, text[opens + 1 : limit], True
            continue
        end = _SPACE.match(text, close + 1, limit).end()
        if end < limit and text[end] == ")":
            yield at, end + 1, text[opens + 1 : close], False
        elif end >= limit and cut:
            yield at, limit, text[opens + 1 : limit], True
