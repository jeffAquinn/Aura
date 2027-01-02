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
from langchain_core.messages import ToolMessage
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


# What a kept answer adds while the record lacks something (2027-01-01). Aura's own model began three
# projects in real turns and recorded nothing the user had decided and no waiting decision (packet 39,
# sections 9 and 10): the answer is the one text it reads while it can still add them. Fixed words only:
# the answer stays in the history, and nothing of the record is in these.
NOTHING_DECIDED = ("Nothing they decided is on record yet. If their messages already say what it should be or do, "
                   "call keep_journey once more now with `decided`: one sentence for each thing, only what they said. "
                   "If they have decided nothing yet, go on.")
NOTHING_WAITING = ("No decision is on record as waiting. If your reply is about to ask them to decide something about "
                   "the project, call keep_journey with that decision in `next` first.")


# A refusal, where the lines above are only added to a kept answer: in the real turn of 2027-01-01 the
# model began a project, was told nothing decided was on record, and went on to its reply with four
# things the user had said unrecorded. A new record starts with what was already said, or with the
# call's own word that nothing was: `decided=[]`. Asked once, so a model with nothing to give isn't held.
# It names `next` as well, so the second call carries both; a call that gives `decided` alone is taken.
BEGIN_WITH_DECIDED = ("Not kept yet. A new project's record starts with what they have already said about it and the "
                      "decision now waiting. Call keep_journey again with the same `begin`, with `decided` (one sentence "
                      "for each thing they said it should be or do, in any of their messages, only what they said; "
                      "decided=[] if they have said nothing about it yet) and with `next` (the decision about the project "
                      "your reply asks them to make; next=\"\" if it asks none, or only asks make-or-learn).")

def journey_text(creation: Any, shown: dict[str, Any] | None, lacks: tuple[bool, bool] = (False, False)) -> str:
    """What the tool answers with: the project as the model may see it, with the numbers a correction
    uses, then what the record still lacks. `lacks`: may this call be told that nothing is decided, and
    that nothing waits? The caller allows each once a call could have given it and didn't (keep_journey
    says when). Every kept answer begins with "Kept": the guidance tells the model to say the record is
    kept only then."""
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
    # By the record itself, not by what this reader may be shown of it: a record whose entries stay on
    # this Mac has them all the same.
    if lacks[0] and not creation.decided and not creation.taken_back:
        lines.append(NOTHING_DECIDED)
    if lacks[1] and not creation.next:
        lines.append(NOTHING_WAITING)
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
        text = _text(message).split(CHOSEN, 1)[0]
        if text.startswith(AUTOMATIC):
            continue
        typed = [word.casefold() for word in _WORD.findall(text)]
        if any(typed[start:start + len(words)] == words for start in range(len(typed) - len(words) + 1)):
            return True
    return False


# The first question is "just make it, or learn as we go?". A small model answers it for the user: in
# two of three real turns where the user hadn't said, Aura's own model set the mode in the call that began
# the project, and the prompt then read "Do not ask it again" (2026-12-31, 2027-01-01). Guidance didn't
# stop it, so the tool checks: a mode is kept only where the conversation shows an answer could exist.
# Whole phrases about the way of working, never a verb that could as well be about the thing. "I'd like
# to just make a small game", "a game to teach me Spanish verbs", "show me how to budget", "walk me
# through planning a garden app", "explain how tides work", "a chess app with no lessons" and "I want to
# learn how this app idea could work" answer nothing (code review, 2027-01-01; Aura on packet 42, finding
# 2, twice). So each entry carries its object or its "as we go": "just make it", "teach me as we go",
# "learn how it is made", "walk me through it".
_AS_WE_GO = r"as (?:we|i) (?:go|build|make|work|write)"
_ALONG = rf"(?:{_AS_WE_GO}|along the way)"
_HOW_ITS_MADE = r"how it(?:'s| is) (?:made|built|done|written|put together|structured)"
# Aura's third look: the speaker has to be the user. "An app where you learn as you go", "a game where
# players learn along the way", "a quilt pattern made for me" and "kids who don't want lessons" describe
# the thing, so "as you go" is out, "along the way" and the lessons count only beside "I", "we" or "me"
# (or at the very start), and "made for me" needs its "it".
_I = r"(?:I|we)(?:'d| would|'ll| will| can| could)?(?: like to| want to| love to| prefer to)?"
_ANSWERS = re.compile(
    rf"(?:\blearn(?:ing)? (?:it |this |that )?{_AS_WE_GO}|\blearn {_HOW_ITS_MADE}"
    rf"|(?:^|\b{_I} )learn(?:ing)? (?:it |this |that )?along the way"
    r"|\blearn how to (?:make|build|write|create|code) (?:it|this|that|one)\b"
    r"|\b(?:don'?t|do not) (?:need|want) to learn how\b(?! to\b)"
    rf"|\b(?:teach me|show me how|show me|explain (?:it|things|everything|each step)) {_ALONG}"
    rf"|\b(?:teach me|show me|explain) {_HOW_ITS_MADE}|\bwalk me through it\b"
    r"|(?:^|\bI )(?:don'?t|do not) (?:need|want) (?:the |any )?lessons?|\bskip the lessons?"
    r"|\bjust (?:make|build|write|create) it\b|\bjust want it (?:made|done|built|written)"
    r"|\b(?:it made|make it|build it|write it|create it) for me)\b", re.IGNORECASE)
# A miss here costs one question: the mode is dropped and Aura is told to ask (MODE_NOT_YET). A false
# match keeps a mode nobody chose, so the list errs toward missing: "no lessons, please" on a first
# message is a miss it accepts.
_LEARNING = re.compile(r"\b(?:learn\w*|teach\w*|explain\w*|walk (?:you|me) through|show (?:you )?how)\b", re.IGNORECASE)
_MAKING = re.compile(r"\b(?:make|making|made|creat\w*|build\w*|writ\w*)\b", re.IGNORECASE)
NEXT_NOT_KEPT = ("The `next` was not kept: it reads as the question whether to just make it or to learn as you go, "
                 "which is not a decision about the project. If it is one, call keep_journey again with `next` in "
                 "other words.")
MODE_NOT_YET = ("The mode was not kept: they haven't said yet whether to just make it or to learn as you go. "
                "Ask them that in your reply, and give `mode` only after they answer.")


def asked_first_question(reply: str) -> bool:
    """Does this text ask the first question? One sentence of it offers making or learning: a word
    for each with an "or" between them. "If you'd like to learn more about tenancy law, ask" is not
    one, nor is a long reply that speaks of learning in one place and of making in another (code
    review, 2027-01-01; read against every such question in two days of real chats)."""
    for sentence in re.split(r"[.?!\n]+", reply or ""):
        if re.search(r"\bor\b", sentence, re.IGNORECASE) and _LEARNING.search(sentence) and _MAKING.search(sentence):
            return True
    return False


# A wish to make a thing: a making verb and then its object ("make a game", "write my book"). "Make this
# sentence shorter" and "make it rhyme" name no thing to be made.
_WISH = re.compile(r"\b(?:mak(?:e|ing)|build(?:ing)?|writ(?:e|ing)|creat(?:e|ing)|design(?:ing)?)\s+"
                   r"(?:(?:just|us|me)\s+)?(?:a|an|my|our)\b", re.IGNORECASE)


def took_up_a_creation(wish: str, reply: str) -> bool:
    """Did the user wish to make a thing, and did Aura answer with a question? Then she has taken it up
    as a project without asking the first question, which her own model does in some chats: "I will move
    forward with a \"make\" approach... a matching game or a sequence game?" (real turn, 2027-01-01,
    20:21). The next turns are shown the record's tool all the same (brain._select_turn_tools). An
    email she drafted in one reply asked nothing, and is no project."""
    return _WISH.search(wish or "") is not None and "?" in (reply or "")


_ITS_OWN_WORDS = re.compile(
    r"\bas (?:we|you|i) (?:go|build|make|work|write)\b|\balong the way\b|\b(?:just|simply) (?:mak\w*|creat\w*|build\w*|writ\w*)"
    r"|\b(?:make|build|write|create) it for you\b|\blearn how it(?:'s| is) (?:made|built|written|structured|put together)\b",
    re.IGNORECASE)


def is_the_first_question(decision: str) -> bool:
    """Is this waiting decision really the first question? Told by the question's own phrasing ("as we
    go", "just make it"), not by word classes: "Should the game teach fractions, or make a sound when
    they win?" is a real decision about a learning game, and was dropped without a word (Aura on
    packet 42, finding 1)."""
    return asked_first_question(decision) and _ITS_OWN_WORDS.search(decision) is not None


def _text(message: Any) -> str:
    content = message.content
    return content if isinstance(content, str) else "\n".join(
        part if isinstance(part, str) else str(part.get("text", "")) if isinstance(part, dict) and part.get("type") == "text" else ""
        for part in content)


def could_have_answered(messages: list[Any]) -> bool:
    """Could the user have answered the first question? Either a message they typed speaks of learning
    as we go or of just making it, or a reply of Aura's before a message of theirs asked it.
    It judges no answer, only whether one can exist: which mode it is stays the model's reading. Only
    the user's typing counts, as in typed_by_user."""
    from langchain_core.messages import AIMessage, HumanMessage

    asked = False
    for message in messages:
        if isinstance(message, AIMessage):
            asked = asked or asked_first_question(_text(message))
        elif isinstance(message, HumanMessage) and message.additional_kwargs.get("lc_source") != "summarization":
            text = _text(message).split(CHOSEN, 1)[0]
            if text.startswith(AUTOMATIC):
                continue
            if asked or _ANSWERS.search(text) is not None:
                return True
    return False


def rejoined(sentences: list[str] | None) -> list[str] | None:
    """A list of sentences as the model meant it. The local model's server cuts a quoted sentence at
    each comma when the model writes plain quotes: "The app tracks the plants, showing the last day."
    arrived as two entries, the first opening a quote and the second closing it (the real turn of
    2027-01-01). Such a run is one sentence again, without the quotes. Anything else is left as it is."""
    if not sentences:
        return sentences
    out: list[str] = []
    run: list[str] | None = None
    for item in sentences:
        text = item if isinstance(item, str) else str(item)
        open_quote = text.count('"') % 2 == 1  # a quote this entry doesn't close, or closes for an earlier one
        if run is not None:
            run.append(text)
            if open_quote and text.rstrip().endswith('"'):
                out.append(", ".join(part.strip() for part in run).strip()[1:-1].strip())
                run = None
        elif open_quote and text.lstrip().startswith('"'):
            run = [text]
        else:
            out.append(text)
    return out + run if run is not None else out  # a quote that never closes: the entries as they came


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
        """Keep the user's record of what they are making with you (a game, a book, anything): its name,
        make or learn, what they decided, what now exists, and the one decision waiting. It is shown
        beside the chat. Call it whenever their message names the project, answers
        make-or-learn, decides something or changes a decision, and when a part is done. One call
        carries all their message gave. A first message that names it and says what it should do:
          keep_journey(begin="Garden birds", decided=["It notes the bird, the date and the weather."],
          next="")
        (`begin` always comes with `decided` and `next`: [] and "" when there is nothing yet.)
        A later one that answers make-or-learn and decides something more:
          keep_journey(mode="make", decided=["A table, with the time of day too."], next="Sorted
          by date or by bird?")
        One plain sentence an entry, in their terms, never how it is built. Record only what they said.
        The record is kept only if the answer begins with "Kept"; otherwise do what the answer says.

        begin: the name of a NEW project, to begin one for this conversation.
        project: the exact name of a project you were told of, to pick it up in this conversation.
            Leave both empty to add to this conversation's project.
        rename: a new name for this conversation's project.
        mode: "make" or "learn", only once they have said which; leave empty until then.
        decided: a sentence for each thing they decided that the record doesn't hold yet.
        replace: a decision that changed, by its number, e.g. {"2": "the new sentence"}. A decision
            keeps its number for good, so use the number shown beside it.
        take_back: numbers of decisions they took back.
        works: what now exists. Give `file` only for a file you wrote in this conversation.
        next: the decision about the project your reply asks them to make; "" when they settled the
            one waiting and you ask no other. Leave it out when your reply asks none. Never the
            make-or-learn question.
        switch: true only when this conversation should leave its project for the one you begin or name.
        """
        chat = _chat(saved_chat)
        if chat is None:
            return NO_CONVERSATION
        decided = rejoined(decided)
        if mode and mode not in MODES:
            return f'mode is "{MODES[0]}" or "{MODES[1]}".'
        try:
            numbers = {int(number): text for number, text in (replace or {}).items()}
            began = bool(begin)  # as the call gave it: the double name below may move it to `project`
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
        # The mode is the user's answer, never the model's guess. Only while the project has no mode: one
        # that has it was answered, in this conversation or another, and the question may since have been
        # summarised away (code review, 2027-01-01). Asked once `begin` and `project` are told apart, so a
        # project picked up by the same name in both is read as the pickup it is (Aura on packet 42).
        target = store.named(project) if project else None if begin else mine
        early = bool(mode) and not (target is not None and target.mode) and not could_have_answered(messages)
        if early:
            mode = ""  # the rest of the call is kept
        # "Just make it, or learn as we go?" is the mode's question, never the decision waiting: in the
        # panel it would sit over the real one. Only while the project has no mode and this call gives none:
        # once the user has answered, nobody asks it, and a `next` with such words is a real decision
        # ("Should the app teach new words as you go, or make a list at the end?"). A call that begins a
        # project has then said what waits (nothing); any other leaves the waiting decision as it is. The
        # answer says so either way: a decision is never dropped without a word (Aura on packet 42,
        # finding 1; code review of its fix, 2027-01-01).
        unasked = bool(next) and not mode and not (target is not None and target.mode) and is_the_first_question(next)
        if unasked:
            next = "" if begin else None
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
                # Only `decided` is required. A begin that gave it and no `next` was refused too, and in the
                # real turn of 2027-01-01 (19:03) the model didn't call again, so a right name, mode and
                # decision were lost. The kept answer asks for the waiting decision (NOTHING_WAITING).
                if decided is None and not any(
                        isinstance(m, ToolMessage) and BEGIN_WITH_DECIDED in _text(m) for m in messages):
                    return BEGIN_WITH_DECIDED  # once in a conversation: a model that repeats itself isn't refused for ever
                if next is None:
                    keep.next = ""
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
        # What the record lacks is said once, not at every call: nothing decided, only to the call that
        # picked the project up without a word on it (a begin says, or is refused above); nothing waiting, only to such a call or one that added a
        # decision, and never to a call that said what waits. A call made to answer either line carries
        # neither, so a model that has nothing to add isn't asked again (code review, 2027-01-01).
        first = bool(began or project)
        said = journey_text(creation, store.for_prompt(creation.id, cloud=True),
                            lacks=(first and decided is None, next is None and (first or bool(decided))))
        return "\n".join([said, *([MODE_NOT_YET] if early else []), *([NEXT_NOT_KEPT] if unasked else [])])

    return [keep_journey]
