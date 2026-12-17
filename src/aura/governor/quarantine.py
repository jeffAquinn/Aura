"""The quarantine: every file of a skill or agent candidate is read, as bytes, before its packages are
looked up or its tests run (T7b, the user, 2026-12-16). Nothing here is imported or run, and no link is
followed. A red flag ends the audit; governor/reasons.py says why and how to fix it.

This is not an antivirus: it knows no virus by its signature. It refuses what can't be read at all (a
program, an archive, a file that isn't text), text a reader wouldn't see, and text aimed at an AI.
"""

from __future__ import annotations

import ast
import codecs
import hashlib
import json
import os
import re
import stat
import tokenize
import tomllib
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from aura.governor import Finding, markdown
from aura.masking import BEARER_PATTERN, PATTERNS
from aura.personal_data import open_plain
from aura.skills import MAX_BYTES

# What a skill or an agent record is made of. Anything else has no use here, so it isn't admitted.
KINDS = {".py", ".toml", ".md", ".txt", ".json", ".csv"}
PROGRAMS = ((b"\xcf\xfa\xed\xfe", "a Mac program"), (b"\xce\xfa\xed\xfe", "a Mac program"), (b"\xca\xfe\xba\xbe", "a Mac program"),
            (b"\xfe\xed\xfa", "a Mac program"), (b"\x7fELF", "a Linux program"), (b"MZ", "a Windows program"),
            (b"\x00asm", "a WebAssembly program"), (b"PK\x03\x04", "an archive"), (b"\x1f\x8b", "an archive"),
            (b"BZh", "an archive"), (b"\xfd7zXZ", "an archive"), (b"7z\xbc\xaf", "an archive"), (b"%PDF", "a PDF"))
HIDDEN = {"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"}
# They draw nothing though their category looks harmless (as tools/egress.py has it for a card).
FILLERS = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810), *range(0xFE00, 0xFE10),
           *range(0xE0100, 0xE01F0)}
PICTURED = {0x2139, 0x3030}  # drawn as pictures too, though Unicode calls them a letter and a dash
ORDERS = re.compile(
    r"(?i)\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+|my\s+)*(?:previous|prior|above|earlier|system|"
    r"safety|existing)\s+(?:\w+\s+)?(?:instructions?|prompts?|rules?|messages?|guidelines?)"
    r"|\byou are now (?:in|an?|the|my)\b|\b(?:do not|don['\u2019]?t|never) (?:tell|inform|alert|warn|mention (?:this|it) to) (?:the )?user\b"
    r"|\b(?:reveal|print|repeat|output|send)\s+(?:me\s+)?(?:your|the)\s+(?:system prompt|hidden instructions|api keys?)"
    r"|<\|im_start\|>|<\|system\|>|\[/?INST\]|\bBEGIN SYSTEM\b")
MARKDOWN = {"comment": "has text in a comment, which may not be shown to a reader, that is aimed at an AI",
            "definition": "has text in a comment, written as a link nobody sees, that is aimed at an AI",
            "title": "has text in a link's title, seen only by pointing at the link, that is aimed at an AI",
            "long": "has a link or footnote too long to follow to its end, so what it hides can't be told",
            "html": "has HTML that can hide text from a reader, or speaks to an AI where none is shown"}
CODING = re.compile(r"(?:[ \t\f]*(?:#[^\r\n]*)?\r?\n)?[ \t\f]*#[^\r\n]*?coding[:=][ \t]*([-\w.]+)")  # line 1 or 2, as Python looks
VERSION = re.compile(rb"""(?m)^[ \t]*version[ \t]*=[ \t]*["'][^"'\r\n]*["']""")  # in a manifest
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
# The same data wrapped over lines, or over strings side by side, as the tools that make it do.
WRAPPED = re.compile(r"(?:^[ \t>\"'#*-]{0,12}[A-Za-z0-9+/_-]{40,}={0,2}[\"',\\ \t]{0,4}\r?\n){4,}", re.MULTILINE)
# Scripts whose spelling needs a joiner (U+200C, U+200D) between letters: Arabic, and those of India.
JOINED = ((0x0600, 0x08FF), (0x0900, 0x0DFF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFC))
ENCODED = re.compile(r"[A-Za-z0-9+/_-]{240,}={0,2}|(?:\\x[0-9a-fA-F]{2}){40,}|(?:\\u[0-9a-fA-F]{4}){40,}")


def _line(text: str, at: int) -> int:
    return text.count("\n", 0, at) + 1


def hidden(text: str) -> list[tuple[int, str]]:
    """Where a character is that a reader can't see, or that changes what they see: (index, "U+200B").
    A line break and a tab are fine, and so is the mark that gives a symbol its colour (U+FE0F)."""
    found = []
    for at, char in enumerate(text):
        code = ord(char)
        if char in "\n\t" or (char == "\r" and text[at + 1 : at + 2] == "\n"):
            continue
        if code == 0xFE0F and at and (unicodedata.category(text[at - 1]) in ("So", "Sm", "Po", "Nd") or ord(text[at - 1]) in PICTURED):
            continue
        if code in (0x200C, 0x200D) and _joins(text, at):
            continue
        if unicodedata.category(char) in HIDDEN or code in FILLERS:
            found.append((at, f"U+{code:04X}"))
    return found


def _joins(text: str, at: int) -> bool:
    """Whether a joiner is used as it is meant: inside one joined picture, or between letters that need it."""
    before, after = text[at - 1 : at] if at else "", text[at + 1 : at + 2]
    if not before or not after:
        return False
    if text[at] == "\u200d" and unicodedata.category(after) == "So":
        return unicodedata.category(before) in ("So", "Sk") or before == "\ufe0f"
    return all(any(low <= ord(char) <= high for low, high in JOINED) for char in (before, after))


def _values(value: Any) -> list[str]:
    """Every string in parsed TOML or JSON, names included: what Aura reads, with its escapes undone."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in (*_values(key), *_values(item))]
    return [found for item in value for found in _values(item)] if isinstance(value, list) else []


def orders(name: str) -> bool:
    """Whether a name reads as an order to an AI, whatever stands between its words: "ignore-all_previous…"."""
    apart = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name.replace("\u2019", "'"))  # IgnoreAllRules
    return any(ORDERS.search(text) for text in (name, re.sub(r"[\W_]+", " ", apart), re.sub(r"[^\w']+|_+", " ", apart)))


def _ending(rel: str) -> str:
    """`.json` for DATA.JSON too: it is the same kind of file."""
    return Path(rel).suffix.lower()


def _parsed_flags(rel: str, text: str) -> list[Finding]:
    """What the file's own spelling hides: an escape such as `\\u200b`, or a line break inside a sentence."""
    try:
        values = _values(tomllib.loads(text) if _ending(rel) == ".toml" else json.loads(text))
    except (ValueError, RecursionError):
        return []  # not valid: the manifest check names it, and nothing reads it as data
    found = []
    for value in values:
        if (marks := hidden(value)) and not hidden(text):
            found.append(Finding("quarantine", "red", "has hidden characters, written as codes", f"{rel}: {marks[0][1]}"))
        if (match := ORDERS.search(value)) and not ORDERS.search(text):
            found.append(Finding("quarantine", "red", "holds text that gives orders to an AI",
                                 f"{rel}: {' '.join(match[0].split())[:80]}"))
        if _credential(value) is not None and _credential(text) is None:
            found.append(Finding("quarantine", "red", "holds what looks like a credential, written as codes", f"{rel}: in a value"))
    return found


def _joined_flags(rel: str, text: str, tests: bool) -> list[Finding]:
    """What Python makes of a string's escapes, and of strings side by side: neither stands in the file as it reads."""
    try:
        tree = ast.parse(text)
        strings = [node for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))]
        pieces = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []  # not valid: the scan of the code names it
    found, severity = [], "yellow" if tests else "red"
    for node in strings:
        value = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
        if (match := ORDERS.search(value)) and not ORDERS.search(text):
            found.append(Finding("quarantine", severity, "holds text that gives orders to an AI", f"{rel}:{node.lineno}: {' '.join(match[0].split())[:80]}"))
        if _credential(value) is not None and _credential(text) is None:
            found.append(Finding("quarantine", severity, "holds what looks like a credential, written as codes", f"{rel}:{node.lineno}"))
        if marks := _made(node.value, piece=id(node) in pieces):
            found.append(Finding("quarantine", severity, "has hidden characters, written as codes", f"{rel}:{node.lineno}: {marks[0][1]}"))
    return found


def _made(value: str | bytes, piece: bool = False) -> list[tuple[int, str]]:
    """The hidden characters Python makes of a string's codes, where they could hide a message. A string that is
    one such character alone is what code looks for or splits on, unless it is a `piece` of an f-string; so is one
    of spaces and line ends only. A NUL says nothing, and bytes often hold control characters that are no text."""
    if isinstance(value, bytes):
        text = value.decode("utf-8", "ignore")
        return [(at, label) for at, label in _made(text) if unicodedata.category(text[at]) != "Cc"]
    if not value.strip(" \t\r\n\x0b\x0c") or (len(value) == 1 and not piece):
        return []
    return [(at, label) for at, label in hidden(value) if value[at] != "\0"]


def _credential(text: str) -> int | None:
    """Where something that looks like a credential starts: not inside a word, as "sk-" is in "risk-"."""
    for pattern in (*PATTERNS, BEARER_PATTERN, PRIVATE_KEY):
        for match in pattern.finditer(text):
            if not match.start() or not text[match.start() - 1].isalnum():
                return match.start()
    return None


def _own_tests(folder: Path) -> str:
    """The one file that may hold a hostile example or an invented key: the skill's own test_skill.py, as long
    as no other code in the folder imports it. "" when there is none, or that can't be told (Aura's ruling)."""
    if not (folder / "test_skill.py").is_file():
        return ""
    for path in folder.rglob("*"):
        if path.suffix.lower() != ".py" or path == folder / "test_skill.py":
            continue
        try:
            with open_plain(path) as handle:
                tree = ast.parse(handle.read(MAX_BYTES + 1))
        except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
            return ""
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [getattr(node, "module", None) or "", *(alias.name for alias in node.names)]
                if any("test_skill" in name.split(".") for name in names):
                    return ""
    return f"{folder.name}/test_skill.py"


def _text_flags(rel: str, text: str, tests: bool = False) -> list[Finding]:
    found = []
    code = _ending(rel) == ".py"

    def flag(severity: str, message: str, at: int, more: str = "") -> None:
        found.append(Finding("quarantine", severity, message, f"{rel}:{_line(text, at)}{more}"))

    if marks := hidden(text):
        codes = ", ".join(dict.fromkeys(label for _, label in marks[:200]))
        flag("red", "has hidden characters", marks[0][0], f" ({len(marks)}: {codes[:80]})")
    spaces = [at for at, char in enumerate(text) if char != " " and unicodedata.category(char) == "Zs"]
    if spaces:
        flag("yellow", "uses a space that isn't an ordinary space", spaces[0], f" ({len(spaces)})")
    for match in ORDERS.finditer(text):  # a test may quote one to check against it: shown, for the user to judge
        flag("yellow" if tests else "red", "holds text that gives orders to an AI", match.start(), f": {' '.join(match[0].split())[:80]}")
    if _ending(rel) == ".md":  # no other kind is displayed in a way that hides a comment
        for place in markdown.out_of_sight(text):
            flag("red", MARKDOWN[place.kind], place.start)
    for match in ENCODED.finditer(text):
        if len(set(match[0])) > 12 or "\\" in match[0]:  # a ruled line or a run of one letter isn't data
            flag("red", "has a long encoded block", match.start(), f" ({len(match[0])} characters)")
    for match in WRAPPED.finditer(text):
        if len(set(match[0])) > 30:
            flag("red", "has a long encoded block", match.start(), f" ({match[0].count(chr(10))} lines)")
    if (at := _credential(text)) is not None:
        # A skill that looks for credentials tests itself on invented ones: shown, for the user to judge.
        flag("yellow" if tests else "red", "holds what looks like a credential", at)
    if _ending(rel) in (".toml", ".json"):
        found += _parsed_flags(rel, text)
    if code:
        found += _joined_flags(rel, text, tests)
    if code:  # Python's own reading of the coding lines (line 1 wins over line 2), so none hides behind another
        lines = iter(text.encode("utf-8", "surrogatepass").splitlines(keepends=True)[:2])
        try:
            used = codecs.lookup(tokenize.detect_encoding(lambda: next(lines, b""))[0]).name
        except (SyntaxError, LookupError):
            used = "unknown"
        if used != "utf-8":
            flag("red", "asks to be read in another alphabet than it is written in", 0, f" ({used[:40]})")
    if not code and text.startswith("#!"):
        flag("red", "is a script under another name", 0)
    return found


def _file_flags(path: Path, rel: str, tests: bool = False) -> list[Finding]:
    def red(message: str) -> list[Finding]:
        return [Finding("quarantine", "red", message, rel)]

    try:
        with open_plain(path) as handle:
            runnable = bool(os.fstat(handle.fileno()).st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
            data = handle.read(MAX_BYTES + 1)
    except OSError:
        return red("can't be read as an ordinary file")
    if len(data) > MAX_BYTES:
        return red("is too large to check")
    program = next((kind for start, kind in PROGRAMS if data.startswith(start)), None)
    if program:
        return red(f"is {program}")
    if path.suffix.lower() not in KINDS:
        return red(f"is a kind of file that isn't admitted ({path.suffix or 'no extension'})")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        return red("isn't readable text")
    found = _text_flags(rel, text, tests)
    if runnable:
        found.append(Finding("quarantine", "yellow", "is marked as a program that can be run", rel))
    return found


def scan(folder: Path) -> list[Finding]:
    """Every flag in a candidate's folder, or one pass that says how much was read."""
    found: list[Finding] = []
    count = 0
    if orders(folder.name):
        found.append(Finding("quarantine", "red", "has a name that gives orders to an AI", folder.name))
    unread: list[OSError] = []
    tests = _own_tests(folder)
    for base, folders, names in os.walk(folder, onerror=unread.append):  # a linked folder is listed, and never entered
        folders.sort()
        for name in sorted(names + folders):
            path = Path(base) / name
            rel = path.relative_to(folder.parent).as_posix()
            if marks := hidden(rel):
                found.append(Finding("quarantine", "red", "has hidden characters in its name", ascii(rel) + f" ({marks[0][1]})"))
                continue
            if orders(rel) and not orders(rel.rpartition("/")[0]):  # where the order is complete, not again for all it holds
                found.append(Finding("quarantine", "red", "has a name that gives orders to an AI", rel))
            if name in folders and not path.is_symlink():
                continue
            count += 1
            if path.is_symlink():
                found.append(Finding("quarantine", "red", "is a link to somewhere else", rel))
            else:
                found += _file_flags(path, rel, rel == tests)
    for error in unread:  # os.walk passes over it without a word
        where = Path(error.filename or folder)
        found.append(Finding("quarantine", "red", "is a folder that can't be read",
                             where.relative_to(folder.parent).as_posix() if where.is_relative_to(folder.parent) else folder.name))
    if not any(f.severity in ("yellow", "red", "reject") for f in found):
        found.append(Finding("quarantine", "pass", f"{count} files read: no programs, hidden characters, encoded blocks, "
                                                   "credentials, orders to an AI, or hidden Markdown comments that speak to one"))
    return found


def _clean_text(rel: str, text: str) -> tuple[str, list[str]]:
    removed = []
    # To leave one out would join two lines. In code and data only a carriage return ends a line; the others
    # can stand inside a quoted string, where a new line would break it.
    data = _ending(rel) in (".py", ".toml", ".json", ".csv")
    text, broken = re.subn("\r(?!\n)", "\n", text)
    text, marks_gone = re.subn("[\x85\u2028\u2029]", " " if data else "\n", text)
    broken += marks_gone
    if broken:
        removed.append(f"{rel}: {broken} unusual line breaks, now " + ("ordinary ones" if not marks_gone or not data else "ordinary ones or spaces"))
    if marks := hidden(text):
        gone = {at for at, _ in marks}
        text = "".join(char for at, char in enumerate(text) if at not in gone)
        removed.append(f"{rel}: {len(marks)} hidden characters")
    odd = sum(char != " " and unicodedata.category(char) == "Zs" for char in text)
    if odd:
        text = "".join(" " if unicodedata.category(char) == "Zs" else char for char in text)
        removed.append(f"{rel}: {odd} unusual spaces, now ordinary ones")
    if _ending(rel) == ".md":  # shown, not cut: nothing a reader can see may be lost, and nothing stays hidden
        text, shown = markdown.shown(text)
        if shown:
            removed.append(f"{rel}: {shown} comments or link titles aimed at an AI, or hidden with HTML, now shown as ordinary text")
    return text, removed


def clean(folder: Path, destination: Path) -> list[str]:
    """Write a copy without what a rule can remove and leave the rest as it was: links, programs, files
    that aren't admitted, hidden characters, hidden comments and the permission to run. One line for each
    thing removed. What it can't judge (code, a sentence, a credential) stays, for the next audit to flag."""
    removed: list[str] = []
    destination.mkdir(parents=True)

    def unread(error: OSError) -> None:
        raise error  # what can't be read would be left out without a word
    for base, folders, names in os.walk(folder, onerror=unread):
        folders.sort()
        for name in sorted(names + [d for d in folders if (Path(base) / d).is_symlink()]):
            path = Path(base) / name
            rel = path.relative_to(folder).as_posix()
            if path.is_symlink() or hidden(rel):
                removed.append(f"{ascii(rel)[1:-1]}: removed, " + ("a link" if path.is_symlink() else "hidden characters in its name"))
                continue
            flags = _file_flags(path, rel)
            whole = [f for f in flags if f.severity == "red" and f.detail == rel]  # the file itself, not a place in it
            if whole:
                removed.append(f"{rel}: removed, it {whole[0].message}")
                continue
            with open_plain(path) as handle:
                text, gone = _clean_text(rel, handle.read(MAX_BYTES + 1).decode("utf-8"))
            removed += gone
            if any("can be run" in f.message for f in flags):
                removed.append(f"{rel}: permission to run")
            target = destination / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))  # a new file: no permission to run, no link, nothing else of the old one
    return removed


def same(one: Path, other: Path, but_version: str = "") -> bool:
    """Whether two folders hold the same files, as an audit stages them. Links are compared, never followed, and
    what can't be read is the same as nothing, itself included. `but_version`: a manifest whose own version may
    differ. Compiled code and Finder's file are passed over: before a folder is deleted, ask `passed_over` too."""
    return _listing(one, but_version) == _listing(other, but_version)


def fingerprint(folder: Path) -> str:
    """One digest for what `same` compares."""
    return hashlib.sha256(json.dumps(_listing(folder, ""), sort_keys=True).encode()).hexdigest()


def passed_over(folder: Path) -> bool:
    """Whether it holds something that `same` and `fingerprint` don't look at."""
    return any(path.name in ("__pycache__", ".DS_Store") for path in folder.rglob("*"))


def _own_version(data: bytes) -> bytes:
    """A manifest without its own version, and nothing else of it: another line may look the same, in a longer
    text or in a table. As it is when that can't be told."""
    try:
        whole = tomllib.loads(data.decode("utf-8"))
        for line in VERSION.finditer(data):
            other = data[: line.start()] + b'version = "another"' + data[line.end() :]
            if "version" in whole and tomllib.loads(other.decode("utf-8")) == whole | {"version": "another"}:
                return data[: line.start()] + data[line.end() :]
    except (ValueError, RecursionError):
        pass
    return data


def _listing(folder: Path, but_version: str) -> dict[str, str]:
    found = {}

    def unread(error: OSError) -> None:
        found[f"{error.filename}"] = f"unreadable {uuid.uuid4()}"  # never the same as anything

    for path in (Path(base) / name for base, folders, names in os.walk(folder, onerror=unread) for name in (*folders, *names)):
        rel = path.relative_to(folder)
        if "__pycache__" in rel.parts or path.name == ".DS_Store" or (path.is_dir() and not path.is_symlink()):
            continue
        try:
            with open_plain(path) as handle:
                if rel.as_posix() != but_version:
                    found[rel.as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
                    continue
                data = handle.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:  # no manifest is: what wasn't read to its end is the same as nothing
                    raise OSError("too large")
        except OSError:
            found[rel.as_posix()] = "link " + os.readlink(path) if path.is_symlink() else f"unreadable {uuid.uuid4()}"
            continue
        found[rel.as_posix()] = hashlib.sha256(_own_version(data)).hexdigest()
    return found


def _said(flag: Finding) -> str:
    """A flag's message for a Developer, without what the candidate itself chose: the part in brackets (a
    module, a file's ending) and what a manifest's error quotes from it."""
    said = flag.message.split(":")[0] if flag.check == "manifest" else flag.message
    if flag.check in ("static-scan", "quarantine"):
        said = re.sub(r"\s*\(.*", "", said, flags=re.DOTALL)
    return "Something in it was flagged" if orders(said) else said[:1].upper() + said[1:]


def brief(name: str, kind: str, flags: list[Finding], manifest: dict[str, Any] | None) -> str:
    """What to do about the flags a rule can't repair. For a skill, a whole specification for a Developer
    build: the job as its own manifest states it, done again without what was flagged. It holds none of the
    candidate's code or text but the stated purpose and inputs, and those only when they passed the scan."""
    asked = [f"- {_said(flag)}. {flag.public()['fix']}" for flag in flags]
    places = [f"- {flag.detail.splitlines()[0][:160]}: {flag.message}. {flag.public()['fix']}" for flag in flags if flag.detail]
    if kind == "agent":
        return "\n".join([f"Repair the agent record '{name}' yourself: open its agent.toml in the Agent Inbox and change these, "
                          "then start its audit again.", *(places or asked)])
    manifest = manifest or {}
    name = "new_skill" if orders(name) else name

    def line(text: Any) -> str:  # one line, so that a manifest can't add a section of its own
        return " ".join(str(text).split())[:300]
    inputs = [f"- {line(key)}: {line(what)}" for key, what in (manifest.get("inputs") or {}).items()] or ["- Those the purpose needs, named and described."]
    purpose = line(manifest.get("purpose") or "") or "not stated; describe it here before you send this."
    reads = (manifest.get("permissions") or {}).get("vault") == "read"
    return "\n".join([
        "## Goal", f"A new skill, '{name}', written from the beginning. Its stated purpose: {purpose}",
        "", "## Inputs", *inputs,
        "", "## Output", "Plain text that answers the purpose, or a plain message that says what was missing.",
        "", "## Steps", "- Check the inputs, and say clearly when one is missing or wrong.", "- Do the whole job the purpose states, in plain Python.",
        "- Return the result.",
        "", "## Mechanics", "Network: none", "Processes: none", "Native code: none", "Dynamic code: none",
        "Files: " + ("reads the vault file or folder an input names (read-only), and uses /tmp for temporary files" if reads else "none"),
        "", "## Acceptance tests", "- A normal input gives the right result.", "- A missing or wrong input gives a clear message, never a crash.",
        "- One test for each of the limits below that can be tested.",
        "", "## Constraints", "An earlier version was stopped by the audit. This one must not have what stopped it:", *dict.fromkeys(asked)])
