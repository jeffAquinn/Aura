"""A record for each thing the user is making with Aura: a game, a book, anything (stage J of
docs/conversational-creation-plan.md; the design is journey-view-design.md, revision 5).

In the app and in conversation it is a project. Here it is a creation, because "project" already
names two other things in this code (the Vault's copy of Aura's source, and a hash of the Vault's
path). A creation holds the project's name, the user's answer to "just make it, or learn as we go",
what is decided, what works now with what shows it, and the one decision waiting. It outlives a
chat and a Create session, and links to every one that is about it.

It is kept in state.sqlite and nowhere else: not in the Vault, in Drive or in a backup of the Vault.

Every change is one transaction (StateStore.change_record), so two chats, or a chat and a Create
session, can't erase each other's entries. A change that is refused writes nothing: not the record,
not a link in the lineage records, not an audit row. Text is flattened, masked and cut before the
transaction begins, so nothing is read from a file or the Keychain while the store is locked.

A decision keeps its number for good. Taking one back leaves a gap, so a number a model or a
person saw a moment ago still means the same decision.

It follows the holds as a plan does (Aura's ruling E): its name in the lineage records is
creation:<id>; whatever writes to it is linked into it, and whoever is shown it is linked from it,
so a hold reaches it and everything written after reading it. While a hold reaches it, it is shown
to no model and nothing is written to it.
"""

from __future__ import annotations

import secrets as random
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from aura import lineage
from aura.audit import AuditLog
from aura.state import StateStore, now

KIND = "creation"
ACTIVE, SET_ASIDE, DONE = "active", "set aside", "done"
STATES = (ACTIVE, SET_ASIDE, DONE)
MODES = ("make", "learn")  # the answer to the first question; None until it is given
MAX_ENTRIES = 40  # decided entries: a further one is refused, never an old one dropped (the user's ruling)
MAX_WORKS = 40  # works entries shown: the oldest beyond it move to `works_before`, kept on file
REF_CHARS = 200
ENTRY_CHARS = 300
NAME_CHARS = 80
SHOWN_DECIDED = 8  # the latest decided entries a prompt carries
NAMES = 5  # the active creations a new chat is told of

# What shows that something works, and so how the panel may mark it.
CHECK = "check"  # a shipped cycle whose whole-goal check passed: "Works"
SHIPPED = "shipped"  # a shipped cycle with no goal check: "Shipped, not checked"
FILE = "file"  # a file the lineage records show the conversation wrote: "Written"
SAID = "said"  # neither: "Aura says"
EVIDENCE = (CHECK, SHIPPED, FILE, SAID)

HELD = "This project is on hold, so it isn't shown and nothing is added to it."
FULL = ("This project already has {count} decided entries, the most it keeps. Replace or take back one that no "
        "longer stands, then add this.")
OTHER_PROJECT = "This conversation is already about another project."


class CreationError(ValueError):
    """A change that can't be made, in words for whoever asked. Nothing was written."""


class CreationHeld(CreationError):
    """A hold reaches the creation."""


def _stamp() -> str:
    """When a creation last changed, to the microsecond: `now()` is to the second, and "most recently
    changed first" must hold for two changes in one second."""
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _text(value: Any, mask: Callable[[str], str], limit: int = ENTRY_CHARS) -> str:
    """One line, masked, cut. Flattened first: a stored secret broken across a line would otherwise
    pass the mask and be joined up again afterwards (code review, 2026-12-31)."""
    return mask(" ".join(str(value or "").split()))[:limit]


def _evidence(given: dict[str, Any], mask: Callable[[str], str]) -> dict[str, str]:
    """What shows a works entry, as it is stored: its kind, a short masked reference, and a file's
    digest. Nothing else a caller hands in is kept."""
    kind = given.get("kind")
    if kind not in EVIDENCE:
        raise CreationError("What works is shown by a passed check, a shipped cycle, a written file, or nothing.")
    kept = {"kind": str(kind)}
    if ref := _text(given.get("ref"), mask, REF_CHARS):
        kept["ref"] = ref
    digest = str(given.get("digest") or "")
    if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
        kept["digest"] = digest
    return kept


@dataclass
class Entry:
    """One sentence. `local`: written in a turn that read private data, so it stays on this Mac and
    never goes into a cloud engine's prompt. `was`: its earlier wordings, kept on file when the user
    changed the decision (his ruling, 2026-12-31). `evidence`: for a works entry, what shows it."""

    text: str
    at: str
    local: bool = False
    was: list[dict[str, str]] = field(default_factory=list)
    evidence: dict[str, str] = field(default_factory=dict)
    number: int = 0  # a decided entry's own number, never given to another

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "at": self.at, "local": self.local, "was": self.was, "evidence": self.evidence,
                "number": self.number}  # fmt: skip

    @classmethod
    def of(cls, data: dict[str, Any]) -> Entry:
        return cls(str(data.get("text", "")), str(data.get("at", "")), bool(data.get("local")),
                   list(data.get("was") or []), dict(data.get("evidence") or {}), int(data.get("number") or 0))  # fmt: skip


@dataclass
class Creation:
    id: str
    name: str
    state: str = ACTIVE
    mode: str | None = None
    name_local: bool = False
    decided: list[Entry] = field(default_factory=list)
    taken_back: list[Entry] = field(default_factory=list)  # decisions the user took back, kept on file
    works: list[Entry] = field(default_factory=list)
    works_before: list[Entry] = field(default_factory=list)  # works entries older than the MAX_WORKS shown, kept on file
    numbered: int = 0  # the last decision number given
    next: str = ""
    next_local: bool = False
    chats: list[str] = field(default_factory=list)
    sessions: list[str] = field(default_factory=list)
    created: str = ""
    updated: str = ""

    def has_local(self) -> bool:
        """Does anything of it stay on this Mac? A local engine is shown that in its prompt, so what it
        writes next is marked too (keep_journey asks): a private sentence could come back out reworded."""
        return self.name_local or self.next_local or any(entry.local for entry in self.decided)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "mode": self.mode, "name_local": self.name_local,
                "decided": [e.to_dict() for e in self.decided], "taken_back": [e.to_dict() for e in self.taken_back],
                "works": [e.to_dict() for e in self.works], "works_before": [e.to_dict() for e in self.works_before],
                "numbered": self.numbered, "next": self.next, "next_local": self.next_local,
                "chats": self.chats, "sessions": self.sessions, "created": self.created, "updated": self.updated}  # fmt: skip

    @classmethod
    def of(cls, state: str, data: dict[str, Any]) -> Creation:
        mode = data.get("mode")
        return cls(id=str(data["id"]), name=str(data.get("name", "")), state=state, mode=mode if mode in MODES else None,
                   name_local=bool(data.get("name_local")),
                   decided=[Entry.of(e) for e in data.get("decided") or []],
                   taken_back=[Entry.of(e) for e in data.get("taken_back") or []],
                   works=[Entry.of(e) for e in data.get("works") or []],
                   works_before=[Entry.of(e) for e in data.get("works_before") or []],
                   numbered=int(data.get("numbered") or 0),
                   next=str(data.get("next", "")), next_local=bool(data.get("next_local")),
                   chats=list(data.get("chats") or []), sessions=list(data.get("sessions") or []),
                   created=str(data.get("created", "")), updated=str(data.get("updated", "")))  # fmt: skip


@dataclass
class Keep:
    """One change to a creation, applied whole or not at all. A number is a decided entry's own, as
    the panel and the prompt show it."""

    name: str | None = None
    mode: str | None = None
    decided: tuple[str, ...] = ()
    replace: dict[int, str] = field(default_factory=dict)
    take_back: tuple[int, ...] = ()
    works: tuple[tuple[str, dict[str, str]], ...] = ()  # (sentence, evidence)
    next: str | None = None
    state: str | None = None
    chat: str | None = None
    session: str | None = None
    local: bool = False  # the turn read private data: what this writes stays on this Mac
    # The name's own mark, when it differs from `local`: False where the conversation's only private data is
    # Wisdom's passages (the user's ruling, 2026-12-31). None: as `local`.
    name_local: bool | None = None

    def words(self) -> bool:
        """Does this put any of the caller's words into the record? A change that only links a chat or
        a session, or sets the state or the mode, does not, and so links nobody into the creation."""
        return bool(self.name is not None or self.decided or self.replace or self.works or self.next)

    def cleaned(self, mask: Callable[[str], str]) -> Keep:
        """This change with its text flattened, masked and cut: made before the transaction, so the
        mask reads the Keychain outside it. CreationError for evidence that isn't one of the kinds."""
        return Keep(name=None if self.name is None else _text(self.name, mask, NAME_CHARS), mode=self.mode,
                    decided=tuple(text for text in (_text(sentence, mask) for sentence in self.decided) if text),
                    replace={number: _text(sentence, mask) for number, sentence in self.replace.items()},
                    take_back=tuple(self.take_back),
                    works=tuple((text, _evidence(evidence, mask)) for text, evidence in
                                ((_text(sentence, mask), evidence) for sentence, evidence in self.works) if text),
                    next=None if self.next is None else _text(self.next, mask), state=self.state, chat=self.chat,
                    session=self.session, local=self.local, name_local=self.name_local)  # fmt: skip

    def changed(self) -> list[str]:
        """Which parts this touches, for the audit row: names only, never their text."""
        parts = {"name": self.name is not None, "mode": self.mode is not None, "decided": bool(self.decided),
                 "replace": bool(self.replace), "take_back": bool(self.take_back), "works": bool(self.works),
                 "next": self.next is not None, "state": self.state is not None,
                 "chat": self.chat is not None, "session": self.session is not None}  # fmt: skip
        return [part for part, touched in parts.items() if touched]


def _apply(creation: Creation, keep: Keep) -> None:
    """Change `creation` in place, or raise CreationError. `keep` is already cleaned: nothing here
    reads a file, the Keychain or the lineage records, so it may run inside the store's transaction."""
    at = now()
    if keep.mode is not None and keep.mode not in MODES:
        raise CreationError(f"The mode is {MODES[0]} or {MODES[1]}.")
    if keep.state is not None and keep.state not in STATES:
        raise CreationError("A project is active, set aside or done.")
    numbers = [*keep.replace, *keep.take_back]
    if len(set(numbers)) != len(numbers):
        raise CreationError("A decision is replaced or taken back once in a change, not both and not twice.")
    by_number = {entry.number: entry for entry in creation.decided}
    for number in numbers:
        if not isinstance(number, int) or isinstance(number, bool) or number not in by_number:
            raise CreationError(f"There is no decision number {number} in this project now.")
    for number, text in keep.replace.items():
        if not text:
            raise CreationError(f"Decision {number} can't be replaced with nothing: take it back.")
    fresh = {text.casefold() for text in keep.decided} - {entry.text.casefold() for entry in creation.decided}
    if len(creation.decided) - len(keep.take_back) + len(fresh) > MAX_ENTRIES:
        raise CreationError(FULL.format(count=len(creation.decided)))
    if keep.name is not None and not keep.name:
        raise CreationError("A project needs a name.")

    if keep.name is not None:
        # Once a name stays on this Mac, so does the next one: a model that was shown it may carry it over.
        creation.name, creation.name_local = keep.name, creation.name_local or (keep.local if keep.name_local is None else keep.name_local)
    if keep.mode is not None:
        creation.mode = keep.mode
    for number, text in keep.replace.items():
        entry = by_number[number]
        entry.was.append({"text": entry.text, "until": at})  # the earlier wording stays on file
        entry.text, entry.at, entry.local = text, at, entry.local or keep.local
    for number in keep.take_back:
        gone = by_number[number]
        creation.decided.remove(gone)
        gone.was.append({"text": gone.text, "until": at})
        creation.taken_back.append(gone)
    standing = {entry.text.casefold() for entry in creation.decided}
    for text in keep.decided:
        if text.casefold() in standing:
            continue  # said again in the same words: it is kept once (Trinity repeats her block's lines)
        standing.add(text.casefold())
        creation.numbered += 1
        creation.decided.append(Entry(text, at, keep.local, number=creation.numbered))
    creation.works += [Entry(text, at, keep.local, evidence=dict(evidence)) for text, evidence in keep.works]
    if len(creation.works) > MAX_WORKS:  # the oldest go on file: nothing a check showed is ever thrown away
        creation.works_before += creation.works[:-MAX_WORKS]
        creation.works = creation.works[-MAX_WORKS:]
    if keep.next is not None:
        creation.next, creation.next_local = keep.next, bool(keep.next) and (keep.local or creation.next_local)
    if keep.state is not None:
        creation.state = keep.state
    elif creation.state == SET_ASIDE and (keep.chat or keep.session):
        creation.state = ACTIVE  # picked up again
    if keep.chat and keep.chat not in creation.chats:
        creation.chats.append(keep.chat)
    if keep.session and keep.session not in creation.sessions:
        creation.sessions.append(keep.session)
    creation.updated = _stamp()


class CreationStore:
    """Creations in state.sqlite. `records` and `policy` are set where Aura is built (the lineage
    records and the Vault's active holds), as for plans; without them nothing is ever held."""

    def __init__(self, state: StateStore, audit: AuditLog, mask: Callable[[str], str] = lambda text: text):
        self.state = state
        self.audit = audit
        self.mask = mask
        self.records: Any = None  # aura.lineage.Lineage
        self.policy: Callable[[], Any] | None = None
        self._links = threading.Lock()  # one conversation is given to one creation at a time
        self._linked: set[tuple[str, str]] = set()  # (parent, child) lineage links this process has saved

    # ── holds and lineage ───────────────────────────────────────────────────────────────────

    @staticmethod
    def holder_of(creation_id: str) -> str:
        return lineage.holder(KIND, creation_id)

    def _link(self, parent: str, child: str) -> None:
        if (parent, child) not in self._linked:
            self.records.passes(parent, child)
            self._linked.add((parent, child))

    def held(self, creation_id: str) -> bool:
        """Does an active hold reach this creation, or is its history unknown while one is active?"""
        policy = self.policy() if self.policy is not None else None
        if policy is None or not policy.restricted:
            return False
        if self.records is None:  # no records is never "nothing is affected"
            return True
        try:
            return bool(self.records.blocks(self.holder_of(creation_id), policy))
        except (OSError, ValueError):
            return True

    def _takes(self, creation_id: str, begin: bool = False) -> None:
        """The work running now is about to put its words into the creation: on record before it is
        stored, so a hold that reaches that work reaches the creation. The user's own action and the
        server's own name no holder. CreationError when it can't be recorded."""
        if self.records is None:
            return
        try:
            if begin:
                self.records.begin(self.holder_of(creation_id))
            if (who := lineage.current()) is not None:
                self._link(who, self.holder_of(creation_id))
        except OSError as error:
            raise CreationError("The project couldn't be recorded, so nothing was saved.") from error

    def shown(self, creation_id: str) -> bool:
        """The creation's text is about to go to the work running now (a prompt, a tool's result).
        False when a hold reaches it or the link can't be saved: then it isn't shown. Otherwise the
        creation is linked into whoever reads it, so a hold on it reaches what they write next."""
        if self.held(creation_id):
            return False
        who = lineage.current()
        if self.records is None or who is None:
            return True
        try:
            # A creation only this conversation has written holds nothing but its own words: no link back,
            # or everything it wrote before it read anything held would count as made from it too (as plans).
            # Asked of the records each time, never remembered: a project is written by several chats and
            # sessions, and by the terminal's Aura as another process (code review, 2026-12-31).
            if self.records.parents(self.holder_of(creation_id)) == {who}:
                return True
            self._link(self.holder_of(creation_id), who)
        except OSError:
            return False
        return True

    # ── reading ─────────────────────────────────────────────────────────────────────────────

    def get(self, creation_id: str) -> Creation | None:
        found = self.state.record(KIND, creation_id)
        return Creation.of(*found) if found else None

    def all(self, states: Iterable[str] | None = None) -> list[Creation]:
        """Most recently changed first."""
        found = [Creation.of(state, data) for _, state, data in self.state.records(KIND, states)]
        return sorted(found, key=lambda c: c.updated, reverse=True)

    def of_chat(self, chat: str) -> Creation | None:
        return next((c for c in self.all() if chat in c.chats), None) if chat else None

    def of_session(self, session: str) -> Creation | None:
        return next((c for c in self.all() if session in c.sessions), None) if session else None

    def named(self, name: str) -> Creation | None:
        """An active or set-aside creation by its name, whatever the letter case."""
        wanted = " ".join(str(name or "").split())[:NAME_CHARS].casefold()
        return next((c for c in self.all((ACTIVE, SET_ASIDE)) if c.name.casefold() == wanted), None) if wanted else None

    def names(self, limit: int = NAMES) -> list[str]:
        """The active creations a chat is told of: names only, most recently changed first, never a
        held one, and never one whose name stays on this Mac, on any engine. A chat that is told a
        name is not linked to the project and takes no mark, so a name that is private data goes to
        none of them; the user can still pick such a project up by saying its name (Aura's ruling on
        packet 39, findings 1 and 2)."""
        found = [c for c in self.all((ACTIVE,)) if not c.name_local and not self.held(c.id)]
        return [c.name for c in found[:limit]]

    # ── writing ─────────────────────────────────────────────────────────────────────────────

    def begin(self, name: str, keep: Keep | None = None, switch: bool = False) -> Creation:
        """A new creation, with whatever `keep` adds to it. `switch`: its conversation leaves the
        project it was about, once this one is stored."""
        change = keep or Keep()
        change.name = name if change.name is None else change.name
        change = change.cleaned(self.mask)
        creation = Creation(id="c-" + random.token_hex(6), name="", created=now())
        _apply(creation, change)  # refused here, nothing is stored or recorded
        with self._links:
            self._free(change.chat, change.session, creation.id, switch)
            self._takes(creation.id, begin=True)
            self.state.put_record(KIND, creation.id, creation.state, creation.to_dict())
            if switch and change.chat:
                self._unlink(change.chat, but=creation.id)
        self.audit.record("creation_begun", creation=creation.id, changed=change.changed(), local=change.local,
                          name_local=creation.name_local)  # the name has its own mark: it may be told while the rest stays
        return creation

    def _free(self, chat: str | None, session: str | None, creation_id: str, switch: bool = False) -> None:
        """CreationError when the chat or session is another creation's. The other's name is said only
        when it may be: never a held one's, and never one that stays on this Mac (the words go back to
        whoever asked, which may be a cloud engine)."""
        other = self.of_chat(chat) if chat and not switch else None
        if other is not None and other.id != creation_id:
            if other.name_local or self.held(other.id):
                raise CreationError(OTHER_PROJECT)
            raise CreationError(f"This conversation is already about the project {other.name!r}.")
        other = self.of_session(session) if session else None
        if other is not None and other.id != creation_id:
            raise CreationError("This Create session already belongs to another project.")

    def keep(self, creation_id: str, keep: Keep, switch: bool = False) -> Creation:
        """Apply one change in one transaction. CreationHeld under a hold; CreationError when the
        change is refused (a number that isn't there, a 41st decision, a conversation that is about
        another project unless `switch`). Nothing is written then: the change is tried on a copy
        first, so a refusal leaves no link in the lineage records either."""
        if self.held(creation_id):
            raise CreationHeld(HELD)
        keep = keep.cleaned(self.mask)  # before the transaction: the mask may read the Keychain
        with self._links:
            trial = self.get(creation_id)
            if trial is None:
                raise CreationError("That project isn't on record.")
            self._free(keep.chat, keep.session, creation_id, switch)
            _apply(trial, keep)  # refused here, nothing has been recorded
            if keep.words():
                self._takes(creation_id)  # the caller's words go in: on record first, outside the transaction
            box: list[Creation] = []

            def change(state: str, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
                creation = Creation.of(state, data)
                _apply(creation, keep)
                box.append(creation)
                return creation.state, creation.to_dict()

            try:
                self.state.change_record(KIND, creation_id, change)
            except KeyError:
                raise CreationError("That project isn't on record.") from None
            if switch and keep.chat:
                self._unlink(keep.chat, but=creation_id)  # only once the change has been stored
        creation = box[0]
        self.audit.record("creation_kept", creation=creation.id, changed=keep.changed(), decided=len(creation.decided),
                          works=len(creation.works), local=keep.local, name_local=creation.name_local)  # fmt: skip
        return creation

    def _unlink(self, chat: str, but: str = "") -> None:
        for creation in self.all():
            if chat in creation.chats and creation.id != but:
                def change(state: str, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
                    found = Creation.of(state, data)
                    found.chats = [c for c in found.chats if c != chat]
                    found.state = SET_ASIDE if found.state == ACTIVE and not found.chats and not found.sessions else found.state
                    return found.state, found.to_dict()

                self.state.change_record(KIND, creation.id, change)

    def forget_session(self, session: str) -> None:
        """A Create session ended, or never started: its link in the record goes, as a deleted chat's
        does. A creation that nothing is about any more is set aside; one that holds nothing at all,
        made for a session that never ran, is removed."""
        with self._links:
            for creation in self.all():
                if session not in creation.sessions:
                    continue
                empty: list[bool] = []

                def change(state: str, data: dict[str, Any], empty: list[bool] = empty) -> tuple[str, dict[str, Any]]:
                    found = Creation.of(state, data)
                    found.sessions = [s for s in found.sessions if s != session]
                    lone = not found.chats and not found.sessions
                    empty.append(lone and not (found.decided or found.works or found.taken_back or found.mode or found.next))
                    found.state = SET_ASIDE if found.state == ACTIVE and lone else found.state
                    return found.state, found.to_dict()

                self.state.change_record(KIND, creation.id, change)
                if empty and empty[0]:
                    self.state.delete_record(KIND, creation.id)

    def forget_chat(self, chat: str) -> None:
        """A chat was deleted: its link in the record goes. Its entries stay, they are the project's,
        and its lineage links stay, so holds still travel. A creation with no links left is set aside."""
        with self._links:
            self._unlink(chat)

    # ── what others are shown ───────────────────────────────────────────────────────────────

    def for_prompt(self, creation_id: str, cloud: bool) -> dict[str, Any] | None:
        """What a prompt may carry of a creation, or None: under a hold, when the link to the reader
        can't be saved, or when there is nothing. `cloud`: the engine isn't a local one, so what was
        written in a turn that read private data is left out (ruling D)."""
        creation = self.get(creation_id)
        if creation is None or not self.shown(creation_id):
            return None
        def may(local: bool) -> bool:
            return not (cloud and local)

        decided = [(e.number, e.text) for e in creation.decided if may(e.local)]
        return {"name": creation.name if may(creation.name_local) else "", "mode": creation.mode,
                "decided": decided[-SHOWN_DECIDED:], "decided_total": len(creation.decided),
                "next": creation.next if may(creation.next_local) else "",
                # a decision waits and this reader isn't shown it: never "none is waiting" to them
                "next_hidden": bool(creation.next) and not may(creation.next_local)}  # fmt: skip

    def view(self, creation_id: str) -> dict[str, Any] | None:
        """What the panel shows: the user's own view, so entries that stay on this Mac are in it. A held
        creation answers on hold with no entries, as a held plan does."""
        creation = self.get(creation_id)
        if creation is None:
            return None
        if self.held(creation_id):
            return {"id": creation.id, "held": True, "name": "", "mode": None, "state": creation.state,
                    "decided": [], "works": [], "works_before": 0, "next": ""}  # fmt: skip
        return {"id": creation.id, "held": False, "name": creation.name, "mode": creation.mode, "state": creation.state,
                "decided": [{"number": e.number, "text": e.text, "at": e.at, "local": e.local, "changed": bool(e.was)}
                            for e in creation.decided],
                "works": [{"text": e.text, "at": e.at, "local": e.local, "evidence": e.evidence.get("kind", SAID),
                           "ref": e.evidence.get("ref", ""), "digest": e.evidence.get("digest", "")} for e in creation.works],
                "works_before": len(creation.works_before), "next": creation.next}  # fmt: skip
