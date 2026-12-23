"""What the file-change review card says about one pending file (the user, 2026-12-07).

A plain summary, risk flags and notes, all written by the server from what it can see:
the path, the kind of change, the sizes, the ticket's scope and the file's own bytes. Nothing here
comes from Neo's report, which is the thing under review. The flags inform the user's decision and
change no default: every file still starts at Deny, and a file with no flag is not a checked-safe
file (the credential and personal-data checks are best-effort pattern matches).

Two tiers (fourth live run, 2026-12-07). A risk flag marks something the ticket didn't ask for or
the user can't see: outside the scope, a deletion, a path that leaves the folder or follows a link,
a credential or personal-data shape, a binary. A note says what kind of change it is: it overwrites
a file, it is code that can be run, it is large. Notes are shown and act on nothing. With one tier,
"Send flagged files back" returned a ticket's own in-scope script for being code.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from aura import personal_data
from aura.developer.vault_tasks import Change, human_size

OUT_OF_SCOPE = "outside the ticket's scope"
# Said when the card's own reading of the scope would have called the file inside, and the gate that
# decides at Ship does not (Aura's audit, 2026-12-23: the user approved on the card's word and then
# met a refusal nothing explained).
EXACT_SCOPE = ("the scope names it loosely: Ship takes a file by its exact path from the Vault's top folder, and a "
               "folder only when it is written with a / at its end")
RUNNABLE = frozenset({".py", ".sh", ".bash", ".zsh", ".command", ".js", ".mjs", ".ts", ".rb", ".pl", ".php", ".swift",
                      ".applescript", ".scpt", ".ps1", ".bat", ".cmd", ".lua", ".go", ".rs", ".c", ".cpp", ".java"})
LARGE_BYTES, LARGE_LINES = 100_000, 400
_PATHISH = re.compile(r"[\w.@~+\-/*]+")


def scope_paths(scope: list[str]) -> list[str]:
    """The paths a ticket's scope names. Scope lines are prose ("src/a.py and tests/ only."), so
    anything shaped like a path is taken: it holds a slash or a dot inside it."""
    found = []
    for entry in scope:
        for token in _PATHISH.findall(entry):
            token = token.strip(".").removeprefix("./")
            if "/" in token or "." in token:
                found.append(token.rstrip("/*").rstrip("/"))
    return [token for token in found if token]


def in_scope(path: str, scope: list[str]) -> bool | None:
    """Whether the path is one the scope names or lies under a folder it names; None when the scope
    names no path. A scope may be written from the project folder ("src/a.py" for "Aura/src/a.py")."""
    named = scope_paths(scope)
    if not named:
        return None
    padded = "/" + path + "/"
    return any("/" + token + "/" in padded for token in named)


def _lines(count: int, what: str) -> str:
    return f"{count} line{'' if count == 1 else 's'} {what}"


def _summary(change: Change, scoped: bool | None) -> str:
    size = human_size(change.size)
    if change.kind == "create_folder":
        said = "New folder."
    elif change.kind == "delete_folder":
        said = "Deletes a folder, only if it is empty."
    elif change.binary:
        said = {"create": f"New binary file, {size}.", "delete": f"Deletes a binary file, {size}."}.get(
            change.kind, f"Replaces a binary file; the new one is {size}.")
    elif change.kind == "create":
        said = f"New file, {size}, {_lines(change.added, 'added')}."
    elif change.kind == "delete":
        said = f"Deletes a file: {size}, {_lines(change.removed, 'removed')}."
    else:
        said = f"Changes an existing file: {_lines(change.added, 'added')}, {change.removed} removed."
    where = ("The ticket names no scope to compare with." if scoped is None else
             "Inside the ticket's scope." if scoped else "Outside the ticket's scope.")
    return f"{said} {where}"


def _path_flags(change: Change, work: Path) -> list[str]:
    parts = PurePosixPath(change.path).parts
    if change.path.startswith(("/", "~")) or ".." in parts:
        return ["path leaves the workspace folder"]
    here = work
    for part in parts:
        here = here / part
        if here.is_symlink():
            return ["path follows a symlink"]
    return []


def _runnable(change: Change, target: Path) -> bool:
    if PurePosixPath(change.path).suffix.lower() in RUNNABLE:
        return True
    try:
        if not target.is_file():
            return False
        with target.open("rb") as handle:
            return handle.read(2) == b"#!" or os.access(target, os.X_OK)
    except OSError:
        return False


def review(change: Change, scope: list[str], work: Path,
           gate: Callable[[str, list[str]], bool] | None = None) -> tuple[str, list[str], list[str]]:
    """(summary, risk flags, notes) for the card. `scope` is the one this file answers to: the open
    ticket's, or the passed tickets' for a file of theirs that still waits unchanged (empty: none);
    `work` is the session's workspace copy, where the new content lies. `gate`: the rule that holds
    this session's files to their scope at Ship, when one does (neo_intent.in_scope). Then the card
    says what that rule says, never its own looser reading, and names the difference when there is one."""
    loose = in_scope(change.path, scope)
    scoped = loose if gate is None else bool(gate(change.path, scope))
    flags = [OUT_OF_SCOPE] if scoped is False else []
    notes = [EXACT_SCOPE] if gate is not None and loose and not scoped else []
    if change.kind in ("delete", "delete_folder"):
        flags.append("deletes a file" if change.kind == "delete" else "deletes a folder")
    elif change.kind == "modify":
        notes.append("overwrites an existing file")
    escapes = _path_flags(change, work)
    flags += escapes
    target = work / change.path
    if change.kind in ("create", "modify") and not escapes:  # a path that leaves or links is never opened
        if _runnable(change, target):
            notes.append("code that can be run")
        if not change.binary and target.is_file() and (why := personal_data.personal_file(target, change.path)):
            flags.append("its path looks personal (best-effort check)" if why.startswith(("the folder '", "the name '"))
                         else f"may hold {why} (best-effort check)")
    if change.binary:
        flags.append("binary: the content can't be shown")
    if change.size > LARGE_BYTES or change.added + change.removed > LARGE_LINES:
        notes.append("large change")
    return _summary(change, scoped), flags, notes
