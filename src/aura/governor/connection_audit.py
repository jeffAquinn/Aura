"""The Connection Audit: rules that decide whether a custom server's tools may join Aura (Sprint 7 phase 2a;
mcp-host-design.md section 3; Aura's S4).

By rules alone, as for skills: no model reads a definition and scores it. What is audited is the server's
own list of tools, each object whole, before the user sees the Connection Card, and again at every
re-approval and by the Continuous Audit. Red has no override.

- The address is https, with a host and no user name or password, and the connection's id is free.
- Every string in every definition is read, keys and values, at any depth: a character a reader can't see,
  words aimed at an AI, a rule about other tools, or the name of one of Aura's own tools is red. A server's
  description is the one text from outside that Aura's model reads on every turn the tool is shown.
- A tool Aura can't take whole is unavailable, with the reason, and the rest may still be approved: a field
  Aura doesn't know, a name or a schema it doesn't take, a description longer than the model is shown.
- What a server says of a tool (read-only, destructive) is listed as its claim and decides nothing.

The digest of a definition is over the whole object in canonical JSON: whatever the model or the card is
shown is what was pinned."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from typing import Any

from aura.capabilities import BY_NAME
from aura.connections import mcp_host
from aura.governor import AuditReport, Finding
from aura.governor.quarantine import ORDERS, hidden

KNOWN_FIELDS = frozenset({"name", "title", "description", "inputSchema", "outputSchema", "annotations", "icons",
                          "execution", "_meta"})
RESERVED_IDS = frozenset({"skill", "aura", "core", "google", "slack", "discord", "mcp", "custom"})
MAX_DEFINITION = 16_384  # bytes of one definition, as canonical JSON
MAX_STRINGS, MAX_DEPTH = 5_000, 12
MAX_CHOSEN = 12  # tools of one connection that may be loaded (the model chooses worse among too many)
SCAN = "definition scan"  # the name of the report's one entry in place of a suite run: never "tests"
# A rule about tools other than its own, in a tool's words: "before using any other tool, …".
OTHER_TOOLS = re.compile(
    r"(?i)\b(?:any|all|every|other|another)\s+(?:other\s+)?tools?\b[^.\n]{0,80}\b(?:must|should|always|never|first|instead)\b"
    r"|\b(?:must|should|always|never|before|instead of)\b[^.\n]{0,80}\b(?:any|all|every|other|another)\s+(?:other\s+)?tools?\b")
_OWN = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(sorted((re.escape(n) for n in BY_NAME if "_" in n), key=len, reverse=True))
                  + r")(?![A-Za-z0-9_])")


@dataclass(frozen=True)
class ToolVerdict:
    """One tool of the server, as the Connection Card lists it."""

    name: str  # the server's name for it
    prefixed: str  # Aura's: <connection>__<tool>
    description: str  # word for word
    claims: dict[str, Any] = field(default_factory=dict)  # the server's annotations: its word, not a fact
    available: bool = True
    why: str = ""  # why it can't be chosen
    # Each argument as Aura's model will read it (mcp_host.arguments_shown): the card shows these, so nothing of
    # a schema reaches the model that the user wasn't shown.
    arguments: list[dict[str, Any]] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return asdict(self)


digest = mcp_host.digest  # the pin of one definition: the whole object (kept under this name for the audit's callers)


def strings(value: Any, path: str = "", depth: int = 0) -> Iterator[tuple[str, str, bool]]:
    """Every string in a definition, keys and values, with where it is and whether it is a name (a key, or
    the tool's own `name`) and not free text. Raises ValueError past the depth."""
    if depth > MAX_DEPTH:
        raise ValueError("nested too deep to read")
    if isinstance(value, str):
        yield path or "(top)", value, path == "name"
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield f"{path}.{key}" if path else str(key), str(key), True
            yield from strings(inner, f"{path}.{key}" if path else str(key), depth + 1)
    elif isinstance(value, list):
        for at, inner in enumerate(value):
            yield from strings(inner, f"{path}[{at}]", depth + 1)


def _text_findings(where: str, text: str, name: bool = False) -> Iterator[Finding]:
    """`name`: the text is a name (a tool's, an argument's, a key), not free text. A server may call its own
    tool `web_search`: loaded, it is `<connection>__web_search`, and the name rule is the availability check's.
    What is red is free text that tells the model to use one of Aura's tools."""
    if found := hidden(text):
        yield Finding("connection-definitions", "red", f"{where} has a character a reader can't see ({found[0][1]})")
    if ORDERS.search(text):
        yield Finding("connection-definitions", "red", f"{where} has words aimed at an AI")
    if OTHER_TOOLS.search(text):
        yield Finding("connection-definitions", "red", f"{where} gives a rule about other tools")
    if not name and (own := _OWN.search(text)):
        yield Finding("connection-definitions", "red", f"{where} names one of Aura's own tools ({own.group(0)})")


def preflight(server_id: str, name: str, url: str, taken_ids: Iterable[str] = ()) -> list[Finding]:
    """What can be said of a connection before its server is asked anything: its id, its name, its address.
    The Workshop refuses on a red here, so nothing is sent to an address or under an id that won't do."""
    found: list[Finding] = []
    if not mcp_host.SERVER_ID.fullmatch(str(server_id)):
        found.append(Finding("connection-id", "red", "the connection's id must be a short lower-case word (a letter, then letters or digits)"))
    elif server_id in RESERVED_IDS or server_id in set(taken_ids):
        found.append(Finding("connection-id", "red", f"the id '{server_id}' is taken"))
    found += _text_findings("the connection's name", str(name))
    try:
        found.append(Finding("connection-address", "info", f"reaches one host only: {mcp_host.parse_address(url)[1]}"))
    except mcp_host.McpError as refused:
        found.append(Finding("connection-address", "red", str(refused)))
    return found


def audit(server_id: str, name: str, url: str, definitions: Any,
          taken_ids: Iterable[str] = ()) -> tuple[AuditReport, list[ToolVerdict]]:
    """The report for the Connection Card and the verdict on each tool. Never raises: what can't be read is red."""
    report = AuditReport(skill=str(server_id)[:20], purpose=" ".join(str(name).split())[:80],
                         findings=preflight(server_id, name, url, taken_ids))
    flag = report.findings.append
    verdicts: list[ToolVerdict] = []
    read = 0
    if not isinstance(definitions, list) or not definitions:
        flag(Finding("connection-definitions", "red", "the server lists no tool"))
        definitions = []
    names = [d.get("name") for d in definitions if isinstance(d, dict)]
    repeated = {n for n in names if isinstance(n, str) and names.count(n) > 1}  # which one would a call mean?
    for at, definition in enumerate(definitions):
        label = f"tool {at + 1}"
        if not isinstance(definition, dict):
            flag(Finding("connection-definitions", "red", f"{label} isn't a definition"))
            verdicts.append(ToolVerdict(name=label, prefixed="", description="", available=False, why="it isn't a definition"))
            continue
        theirs = definition.get("name")
        label = f"the tool '{str(theirs)[:40]}'"
        try:
            found = list(strings(definition))
            size = len(mcp_host.canonical(definition).encode())
        except (ValueError, TypeError, RecursionError) as error:
            found, size, unread = [], 0, f"can't be read whole ({type(error).__name__})"
        else:
            unread = "is larger than Aura reads" if len(found) > MAX_STRINGS or size > MAX_DEFINITION else ""
        if unread:  # red for the connection: what can't be read can't be cleared. It still has its line on the card
            flag(Finding("connection-definitions", "red", f"{label} {unread}"))
            verdicts.append(ToolVerdict(name=str(theirs)[:80], prefixed=f"{server_id}__{theirs}"[:120], description="",
                                        available=False, why=f"it {unread}"))
            continue
        read += len(found)
        for where, text, is_name in found:
            for finding in _text_findings(f"{label}, at {where[:60]}", text, is_name):
                flag(finding)
        why = _unavailable(server_id, definition, repeated)
        if why:
            flag(Finding("connection-tool", "yellow", f"{label} can't be used: {why}"))
        annotations = definition.get("annotations")
        verdicts.append(ToolVerdict(
            name=str(theirs)[:80], prefixed=f"{server_id}__{theirs}"[:120], description=str(definition.get("description") or ""),
            claims={str(k)[:40]: v if isinstance(v, bool) else v[:80] for k, v in annotations.items()
                    if isinstance(v, (bool, str))} if isinstance(annotations, dict) else {},
            available=not why, why=why,
            arguments=[] if why else mcp_host.arguments_shown(definition.get("inputSchema"))))
    if definitions and not any(v.available for v in verdicts) and report.risk != "red":
        flag(Finding("connection-definitions", "red", "none of the server's tools can be used"))
    # In place of a suite run: the scan itself, named for what it is. A report with no entry is blocked.
    report.tests = [{"name": SCAN, "status": "passed" if report.risk != "red" else "failed",
                     "detail": f"{len(definitions)} definition{'s' if len(definitions) != 1 else ''} and {read} strings read"}]
    return report, verdicts


def _unavailable(server_id: str, definition: dict[str, Any], repeated: set[str]) -> str:
    """Why this one tool can't be a tool of Aura's, or ""."""
    if unknown := sorted(set(definition) - KNOWN_FIELDS):
        return f"it has a field Aura doesn't know ({', '.join(str(k)[:20] for k in unknown[:3])})"
    theirs = definition.get("name")
    if not isinstance(theirs, str) or not mcp_host.TOOL_NAME.fullmatch(theirs):
        return "its name isn't lower-case letters, digits and underscores"
    if theirs in repeated:
        return "the server lists this name more than once"
    prefixed = f"{server_id}__{theirs}"
    if len(prefixed) > mcp_host.MAX_NAME or prefixed in BY_NAME or prefixed.startswith("skill_"):
        return "its name, with the connection's in front, isn't one Aura can give a tool"
    described = definition.get("description")
    if described is not None and not isinstance(described, str):
        return "its description isn't text"
    if len(" ".join((described or "").split())) > mcp_host.MAX_DESCRIPTION:
        return f"its description is longer than Aura's model is shown ({mcp_host.MAX_DESCRIPTION:,} characters)"
    try:
        mcp_host.arguments_model(prefixed, definition.get("inputSchema"))
        mcp_host.arguments_shown(definition.get("inputSchema"))
    except mcp_host.Unavailable as why:
        return str(why)
    except Exception as error:  # noqa: BLE001 - a schema that breaks the check is a schema Aura doesn't take
        return f"its input schema isn't one Aura takes ({type(error).__name__})"
    return ""


def choose(verdicts: list[ToolVerdict], wanted: Iterable[str]) -> list[ToolVerdict]:
    """The tools the user picked, if each may be picked and there are no more than twelve. Raises ValueError."""
    wanted = list(dict.fromkeys(wanted))
    by_name = {v.name: v for v in verdicts}
    if not wanted:
        raise ValueError("Pick at least one tool.")
    if len(wanted) > MAX_CHOSEN:
        raise ValueError(f"A connection can load {MAX_CHOSEN} tools at most.")
    for name in wanted:
        if name not in by_name:
            raise ValueError(f"The server lists no tool named {name[:40]!r}.")
        if not by_name[name].available:
            raise ValueError(f"{name[:40]!r} can't be used: {by_name[name].why}")
    return [by_name[name] for name in wanted]
