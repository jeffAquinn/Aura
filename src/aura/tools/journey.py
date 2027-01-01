"""keep_journey: Aura's one tool for the record of what the user is making (stage J, ticket J2).

It writes only that record (aura.creations), in state.sqlite. It reads no file's contents and
reaches nothing outside the data folder, so it asks on no card (Aura's ruling B), on these
conditions: the text is masked and cut; what is written in a turn or a conversation that read
private data is marked to stay on this Mac; and a "works" entry is only ever marked by what the
records show, never by what the call says.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from langchain.tools import InjectedState
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from aura import lineage
from aura.creations import FILE, MODES, SAID, CreationError, CreationStore, Keep
from aura.goal_chain import AUTOMATIC

NO_CONVERSATION = "There is no conversation to keep a project for here."
NONE_YET = ("This conversation has no project yet. Give `begin` a name to begin one, or `project` the name of one "
            "you were told of to pick it up.")


class WorksIn(BaseModel):
    """One thing that now exists."""

    text: str = Field(description="one sentence, in the user's terms: what now exists and what they can do with it")
    file: str = Field(default="", description="the Vault path of the file that shows it, if you wrote one in this "
                                              "conversation; leave empty otherwise")


def _chat(saved: Callable[[], str | None] | None = None) -> str | None:
    """The chat this call runs in, or None outside a conversation. `saved`: the open chat's id as it is
    saved, where there is one: a saved chat opened again is a new conversation under its old id, and
    it is still about its project. Otherwise the conversation's own id, from the lineage records' name
    for this work."""
    who = lineage.current()
    if not who or not who.startswith("thread:"):
        return None
    return (saved() if saved is not None else None) or who.split(":", 1)[1]


def written(vault_root: Path, records: Any, path: str) -> dict[str, str]:
    """What shows a works entry that names a file: `file` when the lineage records show this
    conversation wrote that file and it holds those bytes now, else `said`. The file's bytes are
    hashed and never read into anything."""
    who = lineage.current()
    try:
        target = (vault_root / path).resolve()
        if records is None or who is None or not path or not target.is_relative_to(vault_root.resolve()) or not target.is_file():
            return {"kind": SAID}
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest in records.wrote_digests(who, target):
            return {"kind": FILE, "ref": target.relative_to(vault_root.resolve()).as_posix(), "digest": digest}
    except (OSError, ValueError):
        pass
    return {"kind": SAID}


def journey_text(creation: Any, shown: dict[str, Any] | None) -> str:
    """What the tool answers with: the project as the model may see it, with the numbers a correction uses."""
    if shown is None:  # a hold landed, or the link to this reader couldn't be saved: nothing of it is said, its name included
        return "Kept. This project can't be shown here."
    name = shown["name"] or "(its name stays on this Mac)"
    lines = [f"Kept for the project {name!r}. Mode: {shown['mode'] or 'not chosen yet'}."]
    if shown["decided"]:
        hidden = shown["decided_total"] - len(shown["decided"])
        lines.append("Decided" + (f" (the latest; {hidden} more are on record)" if hidden > 0 else "") + ":")
        lines += [f"  {number}. {text}" for number, text in shown["decided"]]
    if shown["next"]:
        lines.append(f"Next: {shown['next']}")
    return "\n".join(lines)


_WORD = re.compile(r"\w+")
CHOSEN = "\n\n[I chose "  # what a card's choice appends to the user's message (brain.Aura._shown cuts the same)


def typed_by_user(name: str, messages: list[Any]) -> bool:
    """Did the user type this name? Its words, in their order and as one run, are in a single message
    of the user's in this conversation; the letter case and the punctuation may differ. Words typed
    here and there don't make a name typed: the model could put them together into something the user
    never wrote (Aura on packet 41). Only the user's typing counts: not Aura's replies, a tool's
    result or a summary, not a request the server made itself (goal_chain.AUTOMATIC), and not the
    choice a card appends to a message ("[I chose …", as brain.Aura._shown cuts it). No word: no."""
    from langchain_core.messages import HumanMessage

    words = [word.casefold() for word in _WORD.findall(name or "")]
    if not words:
        return False
    for message in messages:
        if not isinstance(message, HumanMessage) or message.additional_kwargs.get("lc_source") == "summarization":
            continue
        content = message.content
        text = content if isinstance(content, str) else "\n".join(
            part if isinstance(part, str) else str(part.get("text", "")) if isinstance(part, dict) and part.get("type") == "text" else ""
            for part in content)
        text = text.split(CHOSEN, 1)[0]
        if text.startswith(AUTOMATIC):
            continue
        typed = [word.casefold() for word in _WORD.findall(text)]
        if any(typed[start:start + len(words)] == words for start in range(len(typed) - len(words) + 1)):
            return True
    return False


def journey_tools(store: CreationStore, vault_root: Path, records: Any, private: Callable[[list[Any]], bool],
                  cloud: Callable[[], bool], saved_chat: Callable[[], str | None] | None = None,
                  wisdom_only: Callable[[list[Any]], bool] | None = None) -> list[BaseTool]:  # fmt: skip
    """`private(messages)`: has this turn, or this conversation, read private data? `cloud()`: is the
    answering model one that doesn't run on this Mac? `saved_chat()`: the open chat's saved id.
    `wisdom_only(messages)`: is Wisdom's passages the only private data this conversation holds? Each
    is asked at each call."""

    @tool
    def keep_journey(state: Annotated[dict, InjectedState], project: str = "", begin: str = "", rename: str = "",
                     mode: str = "", decided: list[str] | None = None, replace: dict[str, str] | None = None,
                     take_back: list[int] | None = None, works: list[WorksIn] | None = None,
                     next: str | None = None, switch: bool = False) -> str:  # fmt: skip
        """Keep the record of what the user is making with you (a game, a book, anything): its name,
        whether they want to just make it or learn as you go, what they have decided, what now exists,
        and the one decision waiting. Call it when they answer the first question, when they decide
        something, when a decision changes, and when a part is done. It is their record: write each
        entry as one plain sentence in their terms, never how it is built.

        begin: the name of a NEW project, to begin one for this conversation.
        project: the exact name of a project you were told of, to pick it up in this conversation.
            Leave both empty to add to this conversation's project.
        rename: a new name for this conversation's project.
        mode: "make" or "learn", when they have answered; leave empty otherwise.
        decided: sentences to add.
        replace: a decision that changed, by its number, e.g. {"2": "the new sentence"}. A decision
            keeps its number for good, so use the number shown beside it.
        take_back: numbers of decisions they took back.
        works: what now exists. Give `file` only for a file you wrote in this conversation.
        next: the one decision now waiting; "" when none is.
        switch: true only when this conversation should leave its project for the one you begin or name.
        """
        chat = _chat(saved_chat)
        if chat is None:
            return NO_CONVERSATION
        if mode and mode not in MODES:
            return f'mode is "{MODES[0]}" or "{MODES[1]}".'
        try:
            numbers = {int(number): text for number, text in (replace or {}).items()}
        except (TypeError, ValueError):
            return 'replace takes decision numbers, e.g. {"2": "the new sentence"}.'
        mine = store.of_chat(chat)

        def taken(found, typed: str) -> str:
            """The answer when a new project's name is an existing project's and this conversation is
            neither on it nor was told its name. It never sends the model straight on to pick the
            project up: that joined this chat to an old project one call later (Aura on packet 40, Q1)."""
            if found.name_local or store.held(found.id):
                # A held project, or one whose name stays on this Mac, is never said back and never
                # offered (creations._free's rule; code review, 2026-12-31): the name as typed, no more.
                return f"The name {typed!r} can't be used for a new project here. Nothing was kept. Ask the user for another name."
            # The user decides first. The way on is named for after their answer, so a model that
            # repeats itself isn't refused for ever (code review, 2026-12-31; Aura accepted it).
            return (f"There is already a project called {found.name!r}, and this conversation wasn't told of it. "
                    "Nothing was kept. Ask the user now whether they mean that earlier project or want a new one "
                    "under another name. Call again only after they answer: for the earlier project give its name "
                    "in `project` alone; for a new one give a different name in `begin` alone.")

        # Marked to stay on this Mac: this turn or this conversation read private data, or this (local)
        # model was shown entries that stay here and may be rewording one.
        messages = list(state.get("messages") or [])
        shown = mine is not None and not cloud() and mine.has_local()
        read = bool(private(messages))
        local = read or shown
        # The name's own mark (the user's ruling, 2026-12-31, on Aura's recommendation, packet 40): where
        # the only private data the conversation holds is Wisdom's passages, a project's name does not
        # stay on this Mac. On Aura's own model nearly every chat takes that mark at its first turn, and
        # a project nobody else is told of can't be picked up. The name stays local after any other
        # private read, and when this model was shown entries that stay here. Not established: local.
        try:
            only_wisdom = bool(read and wisdom_only is not None and wisdom_only(messages))
        except Exception:  # noqa: BLE001 - fail closed: the name stays on this Mac
            only_wisdom = False
        # And then only a name the user typed (the user's ruling on Aura's change 1, packet 41): the model
        # writes the name itself, with Wisdom's passages in its prompt, so a name could carry one to every
        # chat. The name must be a phrase the user typed, in one message of this conversation.
        name_local = shown or (read and not (only_wisdom and typed_by_user(rename or begin, messages)))
        if begin and project and " ".join(begin.split()).casefold() == " ".join(project.split()).casefold():
            # A small model gives a new project's name in both places (Gemma's first call in the real run of
            # 2026-12-31, which was refused, and she told the user the record was made). One name means begin.
            # It means pick up only where this conversation already is about that project or was told its
            # name: otherwise an old project of the same name, set aside or never told of here, would take
            # this chat and its entries (code review, 2026-12-31). Then `begin` answers that the name is taken.
            found = store.named(project)
            # "Told its name" is the names a chat is really told (store.names(), NAMES of them), not a wider
            # list (Aura on packet 40, Q2).
            known = found is not None and ((mine is not None and mine.id == found.id) or found.name in store.names())
            if found is not None and not known:
                return taken(found, begin)
            begin, project = ("", project) if known else (begin, "")
        if begin and project:
            return "Give `begin` for a new project or `project` for one you were told of, not both."
        try:  # a model's call arrives as WorksIn; a direct call may hand plain dicts
            given = [item if isinstance(item, WorksIn) else WorksIn(**item) for item in works or ()]
        except (TypeError, ValueError):
            return 'works takes entries like {"text": "one sentence", "file": ""}.'
        keep = Keep(name=rename or None, mode=mode or None, decided=tuple(decided or ()), replace=numbers,
                    take_back=tuple(take_back or ()),
                    works=tuple((item.text, written(vault_root, records, item.file)) for item in given),
                    next=next, chat=chat, local=local, name_local=name_local)  # fmt: skip
        try:
            if begin:
                found = store.named(begin)
                if found is not None:
                    # `begin` alone meets the same two cases as the double name (Aura on packet 40's fix
                    # round): only a chat that is on the project or was told its name gets the plain answer.
                    if not ((mine is not None and mine.id == found.id) or found.name in store.names()):
                        return taken(found, begin)
                    return f"There is already a project called {begin!r}: pick it up with `project`, or begin one by another name."
                if mine is not None and not switch:
                    # A second project in one chat was written over the first: its name, its mode and its
                    # decisions (code review, 2026-12-31).
                    return ("This conversation already has a project. To begin another here, say so with `switch`; "
                            "the first is kept and can be picked up again by its name.")
                keep.name = None
                creation = store.begin(begin, keep, switch=switch)
            elif project:
                named = store.named(project)
                if named is None:
                    # Never a new project by a near miss: the record the user meant would be left behind.
                    # Never a name that stays on this Mac: this answer stays in the history. The same list a
                    # chat is told, so a name given here counts as told above (code review, 2026-12-31).
                    known = store.names()
                    told = ("The projects going are: " + "; ".join(f'"{name}"' for name in known) + ". ") if known else ""
                    return f"No project is called {project!r}. {told}Use a name exactly, or `begin` for a new one."
                creation = store.keep(named.id, keep, switch=switch)  # picked up, or already this one
            elif mine is not None:
                creation = store.keep(mine.id, keep)
            else:
                return NONE_YET
        except CreationError as error:
            return str(error)
        # The answer stays in the conversation's history, which may later go to another model: it never
        # carries what stays on this Mac, whatever the model now. The prompt's own block does, on a local
        # model, and marks the conversation when it does (brain.Aura._journey; security review, 2026-12-31).
        return journey_text(creation, store.for_prompt(creation.id, cloud=True))

    return [keep_journey]
