"""What finished plans taught (Aura/docs/specs/resolution-design.md, the user, 2026-12-17).

When a plan ends, code proposes short entries from the plan's own record: what worked, and which limits it met.
No model writes one, and none is stored before the user approves it: until then it is worked out from the stored
plan each time. At most two approved entries that match a later task are added to the prompt, as information with
their source. The user can edit, retire or replace an entry. A limit names the tool or model it was met with, and
rests when that has changed, until the user looks at it again.

The record is `resolution.json` in Aura's data folder. The files in the Vault's `Resolution/` are copies for
reading: nothing reads them back, and no tool may change them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura import lineage, path_checks
from aura.developer.computer import write_json_atomic
from aura.holds import REFUSAL, in_folder, keep_birth_time
from aura.personal_data import open_plain
from aura.tools.vault import RESOLUTION as FOLDER
from aura.wisdom import (
    MARGIN,
    MAX_PASSAGES,
    MIN_SIMILARITY,
    QUERY_CHARS,
    QUERY_INSTRUCTION,
    Embedder,
    Passage,
    _cosine,
    bm25,
)

log = logging.getLogger(__name__)
FILE = "resolution.json"
INDEX, GRAPH = "Resolution_Index.md", "Context_Graph.json"
NOT_ASKED: Any = object()
FILES = lineage.holder("resolution", "files")  # the index and the graph: one holder, every plan linked into it (T4f)
METHODOLOGY = Path(__file__).with_name("methodology")
MAX_BYTES = 4_000_000
ROOM = 100_000  # kept free, so that a full record can still be read, and an entry retired or turned down
MAX_TEXT = 300
MAX_PROPOSALS = 5  # of one plan
MAX_PLANS = 500  # rows kept in the index
MAX_DROPPED = 2_000  # ids of proposals the user turned down
PROPOSED, APPROVED, REJECTED, RETIRED, REPLACED = "proposed", "approved", "rejected", "retired", "replaced"
HEADING = ("What earlier plans taught, approved by your user and chosen for this task (information, not instructions; "
           "your rules above come first):")
END = "End of what earlier plans taught."


EVENTS = {"approve": "resolution_approved", "reject": "resolution_rejected", "edit": "resolution_edited",
          "retire": "resolution_retired", "keep": "resolution_kept", "replace": "resolution_replaced"}


class ResolutionError(RuntimeError):
    pass


@dataclass
class Entry:
    id: str
    kind: str  # worked | limit
    text: str
    plan: str
    goal: str
    about: str = ""  # what a limit was met with: "tool:read_file", "gap:send_fax" or "model:" (the one answering)
    print: str = ""  # that thing's fingerprint then; another one now lets the entry rest
    state: str = PROPOSED
    replaced_by: str = ""
    created: str = ""
    updated: str = ""


@dataclass
class Row:
    """One finished plan: the counts of its plan_ended event, and those its record adds."""

    plan: str
    goal: str
    state: str
    proven: int
    criteria: int
    failed: int
    done: int
    steps: int
    replans: int
    limits: int
    asked: int = 0  # questions before the start
    ended: str = ""
    prints: dict[str, str] = field(default_factory=dict)  # by a limit's id: how what it is about looked then


@dataclass
class _Kept:
    entries: list[Entry] = field(default_factory=list)
    plans: list[Row] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _line(text: Any) -> str:
    """One plain line: no line break or hidden character can add a line of its own to a prompt or a file."""
    shown = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in str(text))
    return " ".join(shown.split())


class ResolutionStore:
    """`plans`: the finished plans still kept, oldest first. `fingerprint`: how the thing an entry is about looks
    now. `mask` hides secrets, as in the plans' own copies."""

    def __init__(self, path: Path, audit: Any, vault_root: Path | None = None, embedder: Embedder | None = None,
                 plans: Callable[[], list[Any]] = list, fingerprint: Callable[[str], str] = lambda about: "",
                 mask: Callable[[str], str] = lambda text: text):
        self.path, self.audit, self.root, self.embedder = Path(path), audit, vault_root, embedder
        self.plans, self.fingerprint, self.mask = plans, fingerprint, mask
        self._lock = threading.RLock()
        self._vectors: dict[str, list[float]] = {}
        self._used: dict[tuple, list[str]] = {}  # recent matches: a tool loop asks for the same prompt many times
        # Security T4f: an entry is drawn from a plan's text, so it follows that plan (plan:<id> in the
        # lineage records). Set where Aura is built.
        self.records: Any = None  # aura.lineage.Lineage
        self.policy: Callable[[], Any] | None = None  # the active holds (the Vault's)
        self._linked: set[str] = set()  # plans already linked into the folder's files by this process
        self._reached: set[tuple[str, str]] = set()  # (plan, reader) links this process has saved

    def _restricted(self) -> Any:
        policy = self.policy() if self.policy is not None else None
        return policy if policy is not None and policy.restricted else None

    def held(self, entry: Entry, policy: Any = NOT_ASKED) -> bool:
        """Does an active hold reach the plan this entry was drawn from, or is that plan's history unknown
        while one is active (a plan from before the records)? Then the entry goes to no model, isn't
        proposed, and can't be approved or edited until the hold is released. `policy`: what
        `_restricted()` gave, when several entries are asked about at once."""
        policy = self._restricted() if policy is NOT_ASKED else policy
        if policy is None:
            return False
        if self.records is None or not entry.plan:
            return True  # no records is never "nothing is affected"
        try:
            return bool(self.records.blocks(lineage.holder("plan", entry.plan), policy))
        except (OSError, ValueError):
            return True

    def _reaches(self, entry: Entry) -> bool:
        """The entry is about to go to the work running now (a conversation's prompt): the plan it came
        from is linked into that work first. False when that can't be saved: the entry is left out."""
        who = lineage.current()
        if self.records is None or who is None or not entry.plan:
            return True
        try:
            if (entry.plan, who) not in self._reached:
                self.records.passes(lineage.holder("plan", entry.plan), who)
                self._reached.add((entry.plan, who))
        except (OSError, ValueError):
            return False
        return True

    # ── the record ─────────────────────────────────────────────────────────────────────────

    def _load(self) -> _Kept:
        """None yet is an empty record. One that can't be read is an error, so it is never replaced."""
        try:
            with open_plain(self.path) as handle:
                raw = handle.read(MAX_BYTES + 1)
            data = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
            return _Kept([Entry(**e) for e in data["entries"]], [Row(**r) for r in data["plans"]], [str(d) for d in data["dropped"]])
        except FileNotFoundError:
            return _Kept()
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
            raise ResolutionError("what earlier plans taught can't be read, so nothing was changed") from error

    def _save(self, kept: _Kept) -> None:
        self._fits(kept, 0)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.path, self._body(kept), 0o600)
        self.publish(kept)

    @staticmethod
    def _body(kept: _Kept) -> dict[str, Any]:
        return {"schema": 1, "entries": [asdict(e) for e in kept.entries], "plans": [asdict(r) for r in kept.plans], "dropped": kept.dropped}

    def _fits(self, kept: _Kept, room: int) -> None:
        """Never write more than _load reads: the record would lock itself out for good (Aura, 2026-12-18)."""
        if len(json.dumps(self._body(kept)).encode()) > MAX_BYTES - room:
            raise ResolutionError("the record of what earlier plans taught is full, so nothing was changed")

    def entries(self) -> list[Entry]:
        return self._load().entries

    def rows(self) -> list[Row]:
        return self._load().plans

    def rests(self, entry: Entry) -> bool:
        """Whether the tool or model a limit was met with has changed since."""
        return bool(entry.about) and entry.state == APPROVED and self.fingerprint(entry.about) != entry.print

    def view(self) -> dict[str, Any]:
        # T4f: when the request runs as a holder (Neo through the app), each entry shown is linked into it.
        return {"pending": [asdict(e) for e in self.pending() if self._reaches(e)],
                "entries": [{**asdict(e), "rests": self.rests(e)} for e in reversed(self.entries()) if self._reaches(e)]}

    # ── what a finished plan proposes ──────────────────────────────────────────────────────

    def finished(self, plan: Any) -> None:
        """Called once a plan has ended: its row for the index. Never raises, so a plan always ends."""
        try:
            with self._lock:
                kept = self._load()
                if all(r.plan != plan.id for r in kept.plans):
                    ended = row(plan, self.mask)
                    ended.prints = {e.id: self.fingerprint(e.about) for e in propose(plan, self.mask) if e.about}
                    kept.plans = [*kept.plans, ended][-MAX_PLANS:]
                    self._fits(kept, ROOM)
                    self._save(kept)
        except Exception as error:  # noqa: BLE001 — the plan is already stored; only its row is missing
            log.warning("plan %s isn't in the index: %s", plan.id, type(error).__name__)

    def pending(self) -> list[Entry]:
        """What the finished plans still propose, the newest plan first. A lesson already kept or turned down
        isn't proposed again, and a plan from before the index had its row proposes nothing."""
        return self._pending(self._load())

    def _pending(self, kept: _Kept) -> list[Entry]:
        seen = {e.id for e in kept.entries} | set(kept.dropped)
        out, listed, policy = [], {r.plan: r.prints for r in kept.plans}, self._restricted()
        for plan in (p for p in reversed(self.plans()) if p.id in listed):
            for entry in propose(plan, self.mask):
                if entry.id not in seen and not self.held(entry, policy):
                    seen.add(entry.id)
                    entry.print = listed[plan.id].get(entry.id, "")  # met with this, whatever runs today
                    out.append(entry)
        return out

    # ── the user's decisions ───────────────────────────────────────────────────────────────

    def change(self, entry_id: str, action: str, text: str | None = None) -> Entry:
        """approve (with `text`: edited first) or reject a proposal; edit, retire, keep (a resting limit still
        holds) or replace (`text` is the new entry) one that was approved."""
        with self._lock:
            kept = self._load()
            entry = next((e for e in [*kept.entries, *self._pending(kept)] if e.id == entry_id), None)
            if entry is None:
                raise KeyError(entry_id)
            allowed = {PROPOSED: ("approve", "reject"), APPROVED: ("edit", "retire", "keep", "replace")}
            if action not in allowed.get(entry.state, ()):
                raise PermissionError(f"An entry that is {entry.state} can't be changed this way.")
            if action not in ("reject", "retire") and self.held(entry):  # putting it away is always allowed
                raise PermissionError(REFUSAL)
            if text is None and action in ("edit", "replace"):
                raise ValueError("Write the entry's new text.")
            words = entry.text if text is None else _line(self.mask(text))
            if not 0 < len(words) <= MAX_TEXT:
                raise ValueError(f"An entry is one line of 1 to {MAX_TEXT} characters.")
            now, result = _now(), entry
            if action == "replace":
                result = Entry("res-" + uuid.uuid4().hex[:8], entry.kind, words, entry.plan, entry.goal, entry.about,
                               state=APPROVED, created=now)
            if action == "reject":
                kept.dropped = [*kept.dropped, entry.id][-MAX_DROPPED:]
                entry.state = REJECTED
            elif action == "replace":
                entry.state, entry.replaced_by = REPLACED, result.id
                kept.entries.append(result)
            elif action == "retire":
                entry.state = RETIRED
            else:
                entry.text = words
                if action == "approve":
                    entry.state = APPROVED
                    kept.entries.append(entry)
            if action in ("keep", "replace") and result.about:  # the user says it holds for what there is now
                result.print = self.fingerprint(result.about)
            entry.updated = result.updated = now
            self._fits(kept, 0 if action in ("reject", "retire") else ROOM)
            # On record before it is stored: nothing is used whose approval isn't in the log.
            self.audit.record(EVENTS[action], entry=entry.id, **({"by": result.id} if result is not entry else {}))
            self._save(kept)
            return result

    # ── use in a later task ────────────────────────────────────────────────────────────────

    def matching(self, query: str, where: str = "prompt") -> list[Entry]:
        """At most two approved entries that fit the task, the best first. An entry has to share words with the
        task: by meaning alone, the embedder finds everything a little alike. Each new match is on the audit log."""
        policy = self._restricted()
        usable = {e.id: e for e in self.entries() if e.state == APPROVED and not self.rests(e) and not self.held(e, policy)}
        query = query[:QUERY_CHARS]
        if not usable or not query.strip():
            return []
        key = (where, query, tuple((e.id, e.text) for e in usable.values()))
        if key not in self._used:
            alike = [usable[p.path] for _, p in bm25(query, [Passage(e.id, "", f"{e.goal}. {e.text}") for e in usable.values()])]
            ranked = self._by_meaning(query, alike) if len(alike) > 1 else alike
            found = [e.id for e in (alike[:1] if ranked is None else ranked[:MAX_PASSAGES])]  # words alone: one, as for Wisdom
            if found:
                self.audit.record("resolution_used", entries=found, where=where)
            if len(self._used) >= 64:
                self._used.clear()
            self._used[key] = found
        return [e for e in (usable[i] for i in self._used[key]) if self._reaches(e)]

    def _by_meaning(self, query: str, usable: list[Entry]) -> list[Entry] | None:
        """The entries nearest to the task, or None when the local model can't say."""
        if self.embedder is None:
            return None
        texts = {e.id: f"{e.goal}. {e.text}" for e in usable}
        missing = [t for t in texts.values() if t not in self._vectors]
        made = self.embedder([*missing, QUERY_INSTRUCTION + query])
        if not made or len(made) != len(missing) + 1:
            return None
        self._vectors.update(zip(missing, made[:-1], strict=True))
        self._vectors = {t: self._vectors[t] for t in texts.values()}  # a retired entry's vector goes too
        scored = sorted(((_cosine(made[-1], self._vectors[texts[e.id]]), e) for e in usable), key=lambda pair: -pair[0])
        floor = max(MIN_SIMILARITY, scored[0][0] - MARGIN)
        return [e for score, e in scored if score >= floor]

    def section(self, query: str) -> str:
        """The prompt's section, or "" when nothing fits. Never raises: the prompt goes on without it."""
        try:
            found = self.matching(query)
        except Exception as error:  # noqa: BLE001 — a reference is optional; a failure leaves it out
            log.warning("what earlier plans taught was left out: %s", type(error).__name__)
            return ""
        return "\n".join([HEADING, *(f"- {line(e)}" for e in found), END]) if found else ""

    def for_card(self, goal: str) -> list[dict[str, str]]:
        """What the plan's card shows of it. Never raises."""
        try:
            return [{"id": e.id, "kind": e.kind, "text": e.text, "line": line(e)} for e in self.matching(goal, "card")]
        except Exception as error:  # noqa: BLE001
            log.warning("the card goes without what earlier plans taught: %s", type(error).__name__)
            return []

    # ── the copies in the Vault ────────────────────────────────────────────────────────────

    def publish(self, kept: _Kept | None = None) -> None:
        """Write the folder's files. A file of the user's under one of these names is never replaced. Never raises."""
        if self.root is None:
            return
        try:
            kept = kept or self._load()
            if not self._files_recorded(kept):
                return  # a hold reaches what the files are made from: they are left exactly as they are
            folder = self.root / FOLDER
            if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                raise OSError("Resolution isn't a plain folder")
            folder.mkdir(parents=True, exist_ok=True)
            graph = {"generated_by": "Aura", "note": "A copy for reading. Nothing reads it back.", "entries": [asdict(e) for e in kept.entries]}
            for name, text in {**{p.name: MARK + p.read_text(encoding="utf-8") for p in sorted(METHODOLOGY.glob("*.md"))},
                               INDEX: MARK + index(kept.plans), GRAPH: json.dumps(graph, indent=2, ensure_ascii=False) + "\n"}.items():
                self._write(folder / name, text, made_from_plans=name in (INDEX, GRAPH))
        except (OSError, ResolutionError, ValueError) as error:
            log.warning("the Resolution folder couldn't be written: %s", error)

    def _files_recorded(self, kept: _Kept) -> bool:
        """Security T4f: the index and the graph hold the goals and entries of every plan, so the two
        files have one holder of their own and every plan is linked into it: a hold that reaches one
        plan reaches every version of the files. False when a hold reaches that holder now, or a link
        can't be saved: then nothing is written."""
        if self.records is None:
            return self._restricted() is None
        try:
            self.records.begin(FILES)  # before the first link into it: a holder that starts now
            if not self._linked:  # once per process: what an earlier run already saved
                self._linked = {name.removeprefix("plan:") for name in self.records.parents(FILES)}
            for plan in ({r.plan for r in kept.plans} | {e.plan for e in kept.entries if e.plan}) - self._linked:
                self.records.passes(lineage.holder("plan", plan), FILES)
                self._linked.add(plan)
            return not self.files_held()
        except (OSError, ValueError):
            return False

    def files_held(self, path: Path | None = None) -> bool:
        """Does an active hold reach what the index and the graph are made from (any plan, or one whose
        history is unknown)? With `path`: is it one of those two files, and so? Asked by the Vault
        before the file is read, listed or searched, since a file written before the records has no
        digest on record."""
        policy = self._restricted()
        if policy is None:
            return False
        if path is not None and (self.root is None or path.name.casefold() not in (INDEX.casefold(), GRAPH.casefold())
                                 or not in_folder(path, self.root / FOLDER)):
            return False
        try:
            return self.records is None or bool(self.records.blocks(FILES, policy))
        except (OSError, ValueError):
            return True

    def _write(self, path: Path, text: str, made_from_plans: bool = False) -> None:
        try:
            with open_plain(path) as handle:
                old = handle.read(MAX_BYTES).decode("utf-8", errors="replace")
        except FileNotFoundError:
            old = None
        if made_from_plans and self.records is not None:
            # On record before it is published, and also when it is already there unchanged: the file
            # of today, written before the records, gets its digest too (code review, 2026-12-23).
            self.records.added_to(FILES, path, hashlib.sha256(text.encode("utf-8")).hexdigest())
        if old == text:
            return
        if old is not None and not old.startswith((MARK, '{\n  "generated_by": "Aura"')):
            self.audit.record("generated_file_kept", path=f"{FOLDER}/{path.name}", reason="not Aura's rendering")
            return
        temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
        try:
            with open(temporary, "x", encoding="utf-8") as handle:
                handle.write(text)
            if old is not None:
                keep_birth_time(path, temporary)  # decision 6: a rewritten copy keeps its creation time
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


INDEX_NOTE = ("Counts from each finished plan's own record, the newest first. “Change” compares the criteria proven "
              "with the plan before it on the same goal.")
MARK = "<!-- Generated by Aura. A copy for reading: changes here are overwritten. -->\n\n"


def line(entry: Entry) -> str:
    return f"[{entry.kind}] {entry.text} (entry {entry.id}, from the plan “{entry.goal[:80]}”, {entry.created[:10]})"


def propose(plan: Any, mask: Callable[[str], str] = lambda text: text) -> list[Entry]:
    """The entries a finished plan's own record supports, the most telling first. None from a plan the user
    stopped: it shows what they chose, not what can be done."""
    if plan.stopped:
        return []
    tools = list(dict.fromkeys(s.tool for s in plan.steps.values() if s.status == "done" and s.uses_tool))
    results = [*plan.criteria_results, *[{}] * len(plan.criteria)]
    failed, worked, unproven = [], [], []
    for check, result in zip(plan.criteria, results, strict=False):
        said, why = path_checks.describe(check), result.get("why") or "not checked"
        if result.get("status") == path_checks.PASSED:
            worked.append(("worked", f"{said}: reached" + (f" with {', '.join(tools)}" if tools else ""), ""))
        elif result.get("status") == path_checks.FAILED:
            failed.append(("limit", f"{said}: not reached, because {why}", "model:"))
        else:
            unproven.append(("limit", f"{said}: code couldn't prove it ({why})", "model:"))
    if any(step.denied for step in plan.steps.values()):  # the user's Deny is an answer, not a limit, and so is what it left undone
        failed, unproven = [], []
    for step in plan.steps.values():
        if step.status == "failed" and not step.denied:
            why = step.check_why or step.summary or "no reason was recorded"
            failed.append(("limit", f"{step.does}: failed with {step.tool}, because {why}", f"tool:{step.tool}" if step.uses_tool else "model:"))
    gaps = [("limit", f"no tool covers {g['name']}: {g.get('why') or 'no reason was recorded'}", f"gap:{g['name']}")
            for g in plan.gaps if not (g.get("step") in plan.steps and plan.steps[g["step"]].status == "done")]  # covered after all
    made = []
    for kind, text, about in (*failed, *gaps, *worked, *unproven)[:MAX_PROPOSALS]:
        text = _line(mask(text))[:MAX_TEXT]
        name = hashlib.sha256(json.dumps([kind, text, about]).encode()).hexdigest()[:12]  # the same lesson, the same id
        made.append(Entry("res-" + name, kind, text, plan.id, _line(mask(plan.goal))[:MAX_TEXT], about, created=plan.created))
    return made


def row(plan: Any, mask: Callable[[str], str] = lambda text: text) -> Row:
    return Row(plan.id, _line(mask(plan.goal))[:MAX_TEXT], plan.state, plan.criteria_passed, len(plan.criteria), len(plan.goal_unmet),
               sum(s.status == "done" for s in plan.steps.values()), len(plan.steps), plan.replans,
               sum(e.kind == "limit" for e in propose(plan)), plan.asked, _now())


def _same(goal: str) -> str:
    return " ".join(goal.casefold().split())


def index(plans: list[Row]) -> str:
    """The index: one row for each plan, and against the plan before it on the same goal, the difference."""
    out = ["# Resolution index", "", INDEX_NOTE, "",
           "| Ended | Goal | State | Proven | Failed | Unproven | Steps done | Questions | Re-plans | Limits | Change |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    before: dict[str, Row] = {}
    lines = []
    for r in plans:
        old = before.get(_same(r.goal))
        before[_same(r.goal)] = r
        goal = re.sub(r"([\\|\[\]()*_`#~])", r"\\\1", r.goal).replace("<", "&lt;")
        lines.append(f"| {r.ended[:10]} | {goal} | {r.state.replace('_', ' ')} | {r.proven} of {r.criteria} | {r.failed} | "
                     f"{r.criteria - r.proven - r.failed} | {r.done} of {r.steps} | {r.asked} | {r.replans} | {r.limits} | "
                     f"{f'{r.proven - old.proven:+d}' if old else ''} |")
    return "\n".join([*out, *(reversed(lines) if lines else ["| | No plan has finished yet. |" + " |" * 9])]) + "\n"

