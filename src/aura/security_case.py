"""The user's private, read-only view of the active holds (Security T6).

One case per file the owner flagged: what matched, the work it reached, what was stopped and what
is still waiting to stop, the files written from it, what was sent, and what Aura can't see or
close. It is built for the Observer window alone. No tool returns it, it is never added to a
conversation, and the server refuses it to a request the app sends while Neo acts in the app.

Neither the hold records nor the lineage records keep a file's name, only hashes of its path and
content (holds._key). A name on the card is found by walking the Vault's file names here, for this
view, and is never written anywhere.

Three things the card never does:
- say that nothing left the Mac. An empty log is not proof (the plan's decision);
- give a name as anything but inert text: characters that hide, reorder or break a line are
  written out as their code;
- carry a hash, a whole case id or the id of a piece of work.
"""
from __future__ import annotations

import os
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura.display_names import names
from aura.holds import Policy, _key

NAME_LIMIT = 300  # characters of a name
FILES_LIMIT = 20  # names of blocked outputs listed; the count is always whole
WALK_LIMIT = 200_000  # file names looked at to find the names of a case

# On-screen words for a holder's kind. A session's agent is shown by its display name (names.json).
KINDS = {"thread": "Conversation", "chat": "Saved chat", "job": "Developer job", "build": "Build",
         "plan": "Plan", "concept": "Concept", "concept_copy": "Concept copy", "log": "Shared log", "resolution": "Resolution index"}
STOP_WORDS = {"confirmed": "confirmed", "requested": "pending", "uncertain": "uncertain"}
SEND_WORDS = {"confirmed": "confirmed", "attempted": "possible", "unknown": "possible", "failed": "failed"}

NO_PROOF = ("Every send the affected work made and Aura recorded is listed, whenever it was made: each may have carried the "
            "content. An empty list is not proof that the content stayed on this Mac: sends from before the records began, "
            "and anything another program did, are not on record.")
NOT_SHOWN = ("The records of what used this file were lost or can't be read, so the sends that carried it can't be shown. "
             "Treat every send made while the file was in the Vault as possible.")
EARLIER = ("Reads from before Aura kept records of file use are unknown. Work with no history on record is refused "
           "while this hold is active.")
REMAINING = [
    {"name": "HOL Terminal", "note": "Your own shell has the whole Vault mounted and writable. A hold can't block a file there."},
    {"name": "Sync programs", "note": "A sync program copies files by itself. A hold can't undo a copy that was already made."},
    {"name": "Other programs on this Mac", "note": "Anything running as you can still open the original. Aura leaves it where it is."},
]
SYNCED_PLACES = ("/Library/CloudStorage/", "/Library/Mobile Documents/", "/Google Drive", "/Dropbox", "/OneDrive", "/Documents/")


def inert(text: str, limit: int = NAME_LIMIT) -> str:
    """A name as text that can't act on its reader: every control, format (direction marks,
    zero-width), private-use and line-separator character is written out as its code."""
    shown = "".join(ch if unicodedata.category(ch)[0] != "C" and unicodedata.category(ch) not in ("Zl", "Zp")
                    else f"\\u{{{ord(ch):04x}}}" for ch in text)
    return shown if len(shown) <= limit else shown[:limit] + "…"


def _kind(name: str) -> str | None:
    kind, _, ident = name.partition(":")
    if kind == "unknown":
        return None  # not work: the mark of history that is not on record
    if kind == "job" and not ident.startswith("v-"):
        return "Background job"
    if kind == "neo":
        agent = names().agent("neo")
        return f"{agent}, through the app" if name == "neo:app" else f"{agent} session"
    return KINDS.get(kind, "Other work")


def _counted(names: list[str]) -> list[dict[str, Any]]:
    counts = Counter(kind for kind in map(_kind, names) if kind)
    return [{"kind": kind, "count": counts[kind]} for kind in sorted(counts)]


def _names(root: Path, keys: set[str]) -> tuple[dict[str, str], bool]:
    """Where in the Vault each path key is now, and whether every name was looked at. By name only:
    no file is opened. A link is never a name here: it would give the same key as what it points at
    (and a link to itself can't be resolved at all)."""
    found: dict[str, str] = {}
    looked = 0
    if not keys:
        return found, True
    for folder, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name != ".git"]
        for name in files:
            looked += 1
            path = Path(folder, name)
            try:
                if path.is_symlink():
                    continue
                key = _key(path)
            except (OSError, RuntimeError):
                continue
            if key in keys:
                found[key] = path.relative_to(root).as_posix()
        if len(found) == len(keys):
            return found, True
        if looked > WALK_LIMIT:
            return found, False  # too many names to look at them all: a missing name is not "gone"
    return found, True


def _sync(root: Path) -> dict[str, str]:
    place = str(root.resolve()) + "/"
    if any(mark in place for mark in SYNCED_PLACES):
        return {"state": "likely", "note": "The Vault is in a folder that sync programs usually copy. This file may already "
                                           "be on another machine or a server."}
    return {"state": "unknown", "note": "Aura can't tell whether a sync program copies this folder."}


def cases(toolbox: Any) -> dict[str, Any]:
    """Every active case, as the Observer shows it. {"state": "none" | "active" | "unavailable", "cases": […]},
    and with cases "other_stops": the stops on record that no case shown accounts for (an earlier case's, or
    work stopped for bytes it shares with something written from a held file)."""
    vault = toolbox.vault
    store = getattr(vault, "holds", None)
    rows = store.cases() if store is not None else []
    if rows is None:
        return {"state": "unavailable", "cases": []}  # the holds can't be read: everything is refused, and nothing is listed
    if not rows:
        return {"state": "none", "cases": []}
    records = getattr(toolbox, "lineage", None)
    stops = toolbox.state.stops()
    traced = []
    for row in rows:
        own = Policy(f"case-{row['id']}", frozenset([row["path"]]), frozenset([row["digest"]]))
        traced.append((row, records.report(own) if records is not None else None))
    wanted = {row["path"] for row, _ in traced} | {key for _, report in traced if report for key in report["outputs"]}
    names, complete = _names(vault.root, wanted)
    sync = _sync(vault.root)
    shown = [_case(row, report, stops, names, complete, sync) for row, report in traced]
    accounted = set() if all(report for _, report in traced) else {stop["holder"] for stop in stops}  # an unknown case lists them all
    for _, report in traced:
        accounted |= set(report["holders"]) if report else set()
    return {"state": "active", "cases": shown,
            "other_stops": _counted([stop["holder"] for stop in stops if stop["holder"] not in accounted])}


def _case(row: dict, report: dict | None, stops: list[dict], names: dict[str, str], complete: bool,
          sync: dict[str, str]) -> dict[str, Any]:
    name = names.get(row["path"])
    known = report is not None
    holders = set(report["holders"]) if known else set()
    mine = [stop for stop in stops if not known or stop["holder"] in holders]
    by_state: dict[str, list[dict]] = {"confirmed": [], "pending": [], "uncertain": []}
    for state, word in STOP_WORDS.items():
        by_state[word] = _counted([stop["holder"] for stop in mine if stop["state"] == state])
    written = (report["outputs"] - {row["path"]}) if known else set()  # the flagged file is the case, not an output of it
    outputs = sorted(names[key] for key in written if key in names)
    sends: dict[str, Any] = {"confirmed": [], "possible": [], "failed": [], "note": NO_PROOF if known else NOT_SHOWN}
    for destination, outcome, count in (report["sends"] if known else []):
        word, shown = SEND_WORDS.get(outcome, "possible"), inert(destination, 80)
        entry = next((e for e in sends[word] if e["destination"] == shown), None)
        if entry is None:
            sends[word].append({"destination": shown, "count": count})
        else:
            entry["count"] += count
    return {
        "id": str(row["id"])[:8],
        "file": inert(name) if name is not None else None,
        # Is a file at the place where it was flagged? None: there were too many names to look at them all.
        "present": True if name is not None else False if complete else None,
        "flagged": datetime.fromtimestamp(row["created"] / 1e9, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "You flagged this file. Aura holds its exact content, and whatever is at its place.",
        "affected": {"known": known, "work": _counted(sorted(holders))},
        "stops": by_state,
        "blocked_outputs": {"count": len(written) if known else None,
                            "files": [inert(path) for path in outputs[:FILES_LIMIT]]},
        "sends": sends,
        "sync": sync,
        "earlier_use": EARLIER,
        "remaining_access": REMAINING,
    }
