"""Code packets for specs (ticket F3 of sop-md-audit.md).

Aura reviews from the Vault, and the repository is outside it. A code packet is the code a spec
cites, copied out for her. On 2026-12-09 the packets were built by hand from a scratch script; this
makes them repeatable. `docs/spec-packets.toml` says which lines each packet quotes, `render` copies
them from one commit and stamps each quote with that commit, its line numbers and a hash, and `check`
compares every quote in a packet with the content at the commit it names.

Aura's ruling on F3: provenance is checked against the quoted content at the pinned commit, never by
a file's age. So `check` answers "is this what the repository held at that commit?", and `stale`
answers the separate question "has the code moved on since?".
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from aura.spec_index import ONE_READ

NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
QUOTE = re.compile(r"^`([^`]+)`, lines (\d+) to (\d+) at `([0-9a-f]{7,40})`, sha256 `([0-9a-f]{12})`$")


class PacketError(ValueError):
    pass


@dataclass(frozen=True)
class Cite:
    path: str
    start: str = ""  # text of the first quoted line; "" quotes the whole file
    lines: int = 0
    about: str = ""


@dataclass(frozen=True)
class Packet:
    name: str
    title: str
    spec: str
    note: str
    cites: tuple[Cite, ...]

    @property
    def file(self) -> str:
        return f"{self.name}-code.md"


def load(manifest: str) -> list[Packet]:
    """The packets a manifest describes. Anything that can't be followed exactly is an error."""
    try:
        tables = tomllib.loads(manifest)
    except tomllib.TOMLDecodeError as error:
        raise PacketError(f"The packet manifest isn't valid TOML: {error}") from error
    packets = []
    for name, table in tables.items():
        if not NAME.fullmatch(name):
            raise PacketError(f"'{name}' isn't a packet name: lower-case words joined by hyphens.")
        if not isinstance(table, dict) or not table.get("title") or not table.get("spec"):
            raise PacketError(f"The packet '{name}' needs a title and the spec it belongs to.")
        cites = []
        for row in table.get("cite", []):
            path = str(row.get("path", ""))
            parts = PurePosixPath(path).parts
            if not path or path.startswith("/") or ".." in parts:
                raise PacketError(f"'{path}' in '{name}' must be a path inside the repository.")
            start, count = str(row.get("start", "")), int(row.get("lines", 0))
            if start and count < 1:
                raise PacketError(f"The quote of '{path}' in '{name}' names a start, so it needs `lines` too.")
            cites.append(Cite(path, start, count, str(row.get("about", ""))))
        if not cites:
            raise PacketError(f"The packet '{name}' cites nothing.")
        packets.append(Packet(name, str(table["title"]), str(table["spec"]), str(table.get("note", "")), tuple(cites)))
    return packets


def _excerpt(source: str, cite: Cite) -> tuple[int, int, str]:
    """(first line, last line, text) of what the citation quotes. A start that matches no line, or
    more than one, is an error: the manifest must say exactly which lines."""
    lines = source.splitlines()
    if not cite.start:
        return 1, len(lines), source if source.endswith("\n") else source + "\n"
    hits = [number for number, line in enumerate(lines, 1) if cite.start in line]
    if not hits:
        raise PacketError(f"'{cite.start}' was not found in {cite.path}.")
    if len(hits) > 1:
        raise PacketError(f"'{cite.start}' is on more than one line of {cite.path}; name a line that is there once.")
    first = hits[0]
    last = min(first + cite.lines - 1, len(lines))
    while last > first and not lines[last - 1].strip():
        last -= 1  # a quote ends on its last written line: render drops trailing blank lines (7a7975e)
    return first, last, "\n".join(lines[first - 1:last]) + "\n"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def render(packet: Packet, read: Callable[[str], str], commit: str) -> str:
    """The packet as Markdown, every quote read through `read(path)` (the content at `commit`)."""
    status = (f"Status: generated packet for `{packet.spec}`, at commit `{commit}`. Made by `scripts/spec-packets.py` "
              "from `docs/spec-packets.toml`; do not edit it by hand.")
    how = ("Each quote below names its file, its lines, the commit and a hash of the quoted text. "
           "`scripts/spec-packets.py --check` compares each one with the repository at that commit.")
    out = [f"# {packet.title}", "", status, "", how]
    if packet.note:
        out += ["", packet.note]
    for cite in packet.cites:
        first, last, text = _excerpt(read(cite.path), cite)
        fence = _fence(text)
        out += ["", f"## `{cite.path}`", ""]
        if cite.about:
            out += [cite.about, ""]
        out += [f"`{cite.path}`, lines {first} to {last} at `{commit}`, sha256 `{_digest(text)}`", "",
                f"{fence}python", text.rstrip("\n"), fence]
    rendered = "\n".join(out) + "\n"
    if len(rendered) > ONE_READ:
        raise PacketError(f"The packet '{packet.name}' is {len(rendered):,} characters, more than one read "
                          f"({ONE_READ:,}). Quote less, or make two packets.")
    return rendered


def _quotes(text: str) -> list[tuple[str, int, int, str, str, str]]:
    """(path, first, last, commit, hash, quoted text) of every quote in a packet."""
    lines = text.splitlines()
    found, index = [], 0
    while index < len(lines):
        match = QUOTE.match(lines[index])
        index += 1
        if not match:
            continue
        while index < len(lines) and not lines[index].startswith("```"):
            index += 1
        if index >= len(lines):
            break
        fence = re.match(r"`+", lines[index]).group(0)  # type: ignore[union-attr]
        body_start = index + 1
        index = body_start
        while index < len(lines) and lines[index] != fence:
            index += 1
        body = "\n".join(lines[body_start:index]) + "\n"
        found.append((match.group(1), int(match.group(2)), int(match.group(3)), match.group(4), match.group(5), body))
        index += 1
    return found


def check(text: str, read_at: Callable[[str, str], str]) -> list[str]:
    """What is wrong with a packet's quotes, read against `read_at(commit, path)`: empty when every
    quote is exactly what the repository held at the commit the quote names."""
    quotes = _quotes(text)
    if not quotes:
        return ["The packet quotes no code."]
    problems = []
    for path, first, last, commit, digest, body in quotes:
        try:
            source = read_at(commit, path).splitlines()
        except (OSError, KeyError, ValueError) as error:
            problems.append(f"{path} couldn't be read at {commit} ({type(error).__name__}).")
            continue
        held = "\n".join(source[first - 1:last]) + "\n"
        if body != held or _digest(body) != digest:
            problems.append(f"The quote of {path}, lines {first} to {last}, differs from the repository at {commit}.")
    return problems


def keeps(packet: Packet, text: str, read_at: Callable[[str, str], str], head: str,
          landed: Callable[[str], bool]) -> bool:
    """Whether a written packet can stay as it is: exactly what the manifest renders at the commit it
    names, that commit in `head`'s history (`landed`), and no quoted line changed at `head`. Writing it again would only move its commit, and a
    review of one commit would then name a later one (Aura's HOLD on ff58cdd, 2026-12-16)."""
    named = re.search(r"at commit `([0-9a-f]+)`", text)
    if named is None or not landed(named[1]):
        return False
    try:
        same = render(packet, lambda path: read_at(named[1], path), named[1]) == text
    except (PacketError, OSError, KeyError):
        return False
    return same and not stale(packet, text, lambda path: read_at(head, path))


def stale(packet: Packet, text: str, read: Callable[[str], str]) -> list[str]:
    """The files whose quoted lines read differently now (`read(path)`, the current content) than in
    the packet. Not an error: the packet is still true of its commit. It says the packet is behind."""
    # Quote by quote, in the manifest's order: one file may be quoted more than once.
    quotes = _quotes(text)
    behind = []
    for number, cite in enumerate(packet.cites):
        quoted = quotes[number] if number < len(quotes) else None
        try:
            now = _excerpt(read(cite.path), cite)[2]
        except (PacketError, OSError, KeyError):
            now = None
        differs = quoted is None or quoted[0] != cite.path or quoted[5] != now
        if differs and cite.path not in behind:
            behind.append(cite.path)
    return behind
