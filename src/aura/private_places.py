"""The Vault folders that hold conversations: saved chats, and the copies of plans (R2).

What they hold can quote private data, so a conversation shown a file from them takes on its mark
(brain._carried). Code in the sandbox prints what it likes, with no word of where it came from: the
folders are hidden from it unless the call names one, and naming one marks the conversation."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

CHATS, PLANS = "Chats", "_scratch/Plans"
PLACES = (CHATS, PLANS)
# Unlike saved chats, naming this path never grants access.
MOMENTS = "The_Witness_Relational/Moments"
MOMENT_PARTS = tuple(MOMENTS.casefold().split("/"))


def is_moment(path: str) -> bool:
    parts = [part for part in _folded(path).split("/") if part and part != "."]
    return tuple(parts[:2]) == MOMENT_PARTS


NAMED = "saved chats or plans"  # the reason recorded when a call names a folder

_WORD = r"(?<![a-z]){}(?![a-z])"
_CHATS, _PLANS = re.compile(_WORD.format("chats")), re.compile(_WORD.format("plans"))


def _folded(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()  # the Mac's disk ignores case and composition


PARTS = tuple(tuple(_folded(place).split("/")) for place in PLACES)  # as tools/vault.within compares folders


def place_of(path: str) -> str | None:
    """CHATS or PLANS when the vault-relative `path` is inside that folder, else None."""
    folded = _folded(path)
    return next((place for place in PLACES if folded.startswith(_folded(place) + "/")), None)


def named(args: dict[str, Any]) -> bool:
    """Does a call's text name one of the folders? Asked of the same arguments by the mark and the mount."""
    for value in args.values():
        if isinstance(value, list | tuple):  # run_python's files (T3): the paths themselves name the folder
            value = "\n".join(item for item in value if isinstance(item, str))
        text = _folded(value) if isinstance(value, str) else ""
        if _CHATS.search(text) or ("_scratch" in text and _PLANS.search(text)):
            return True
    return False
