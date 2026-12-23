"""The transition and evidence contract for the development loop (workflow-loop plan, W1b / A2).

One workflow per Neo session moves through Intake, Explore and Plan, then runs its tickets, then
Ship and Learn. Each ticket moves through Check first, Implement, Verify and Review (the per-slice
stages of WORKFLOW_STAGES). Only the moves in TICKET_MOVES and WORKFLOW_MOVES are allowed, and every
move is saved with the evidence that justified it. The HOL Terminal reads this same record.

Evidence is tied to its ticket, the agreed check, and the exact workspace snapshot (a hash of every
file, unreviewed changes included). It records the command, working folder, status, and trimmed,
masked output. A pass goes stale when the workspace changes after it. After a restart the record
reloads from disk; an identical result is recorded once; a retry adds a new record.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura.masking import PATTERNS_ONLY, Masker
from aura.neo_agents import REVIEW_CHAIN, STAGE_BY_KEY, USER

MAX_OUTPUT = 4_000  # characters of a command's output kept as evidence
MAX_CHECK = 4_000  # a handoff's own limit (NeoHandoff.maximum): a check is never cut, which would change the command
# "unrunnable": the command never ran as written (developer/container.could_not_run; ticket N7).
CHECK_STATUSES = frozenset({"passed", "failed", "unrunnable", "timed_out", "interrupted", "missing"})
VERDICTS = frozenset({"PASS", "BLOCK"})
CHECK_ACTOR = "Aura"  # only the server records checks: it ran them itself
GOALS_ACTOR = "Goals review"  # The ONE's second model, on the revision Neo asked to allow

# Workflow-level stages (not per slice): intake → explore → plan → tickets → ship → learn → closed.
WORKFLOW_MOVES: dict[str, set[str]] = {
    "intake": {"explore"},
    "explore": {"plan"},
    "plan": {"tickets", "explore"},
    "tickets": {"ship", "plan"},
    "ship": {"learn", "tickets"},  # a declined Ship goes back to the tickets
    "learn": {"closed"},
    "closed": set(),
}
# Ticket stages: the per-slice stages, plus where a ticket can end.
TICKET_MOVES: dict[str, set[str]] = {
    "check_first": {"implement", "blocked", "cancelled"},
    "implement": {"verify", "blocked", "cancelled"},
    "verify": {"review", "implement", "blocked", "cancelled"},  # a failed check goes back to Implement
    "review": {"passed", "implement", "blocked", "cancelled"},  # a BLOCK goes back to Implement
    "blocked": {"check_first", "implement", "cancelled"},
    # only the server: on a failed Final Integrity Check at Ship (H5), or the goals review's BLOCK (The ONE)
    "passed": {"implement"},
    "cancelled": set(),
}
TERMINAL = {"passed", "cancelled"}
RAN = frozenset({"passed", "failed"})  # a check that ran to its end, whatever it said
DECIDED = frozenset({"declined", "denied", "shipped", "unreviewed", "abandoned"})  # the waiting files are gone


class WorkflowError(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def workspace_snapshot(work: Path) -> str:
    """One hash of the workspace (unreviewed changes included): each file's content and mode, each
    link and its target, and each folder, empty ones included (Aura's W4 review, finding 3).

    Left out, and so outside what an agreed check may depend on: top-level dot-folders, .git, and
    generated folders (vault_tasks' "hol" copy profile), which never reach the Vault either."""
    import os
    import stat

    from aura.developer import vault_tasks as vt

    files, folders = vt._walk(work, "hol")
    rows = [f"f\0{p.relative_to(work).as_posix()}\0{stat.S_IMODE(p.lstat().st_mode):o}\0{vt._sha(p)}" for p in files]
    rows += [f"d\0{p.relative_to(work).as_posix()}" for p in folders]
    for folder in (work, *folders):  # links are never followed, only named with their target
        for entry in os.scandir(folder):
            if entry.is_symlink() and (folder != work or not entry.name.startswith(".")):
                rows.append(f"l\0{Path(entry.path).relative_to(work).as_posix()}\0{os.readlink(entry.path)}")
    return hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


@dataclass
class Evidence:
    id: str
    ticket: str
    stage: str
    kind: str  # "check" (a command run), "verdict" (a reviewer), "decision" (the user), "note"
    status: str  # a CHECK_STATUSES value, a verdict ("PASS"/"BLOCK"), or "recorded"
    snapshot: str
    check: str = ""  # the agreed check this evidence answers
    command: str = ""
    cwd: str = ""
    output: str = ""
    actor: str = ""
    at: str = ""
    key: str = ""  # identical results share a key and are recorded once
    intent: dict | None = None


@dataclass
class Move:
    subject: str  # the workflow id or a ticket id
    from_stage: str
    to_stage: str
    reason: str
    actor: str
    evidence: list[str] = field(default_factory=list)
    at: str = ""
    after: int = 0  # how many evidence items existed when the move was made (orders moves and evidence)
    intent: dict | None = None


@dataclass
class Ticket:
    id: str
    title: str
    check: str  # the agreed acceptance check (a command or a described check)
    scope: list[str] = field(default_factory=list)
    stage: str = "check_first"
    override: str = ""  # a recorded user override of a BLOCK
    spec: str = ""  # the forwarded handoff the reviewers judge the change against (W6, A3)
    intent: dict | None = None
    # Review findings (review-findings-memory-design.md). `findings`: the user's own choice of approved
    # findings for this ticket, at most three; None means the best-ranked ones. `answers`: Neo's answer
    # to each finding he was given, by entry id: ["addressed" | "n/a" | "unanswered", where or why].
    findings: list[str] | None = None
    answers: dict[str, list[str]] = field(default_factory=dict)


ARCHITECT_FLAG = "flagged"  # a skill's evidence status: security_controls asks for Aura's architect review


@dataclass
class Revision:
    """reviewed_revision()'s answer: the snapshot, and either why it isn't reviewed, or the passed
    tickets (in the order they passed) and the check the reviewed revision passed."""

    snapshot: str
    why: str = ""
    passed: list[Ticket] = field(default_factory=list)
    check: Evidence | None = None

    @property
    def reviewed(self) -> bool:
        return not self.why


class WorkflowLedger:
    """The saved record of one workflow: its stage, its tickets, every move and every piece of evidence."""

    def __init__(self, path: Path, workflow_id: str, masker: Masker | None = None,
                 listener: Callable[[str, dict[str, Any]], None] | None = None,
                 snapshot: Callable[[], str] | None = None, anchor: Callable[[str], None] | None = None):
        """`listener(event, row)` hears each saved ticket, move and piece of evidence (W3: Neo_Logs),
        after it is saved; a failing listener never stops the record. `anchor(sha256)` is given the
        saved file's hash each time (Trust Ledger T4: it goes into the audit chain)."""
        self.path, self.id = path, workflow_id
        self.masker = masker or PATTERNS_ONLY
        self.listener = listener
        self.anchor = anchor
        # With a workspace, the ledger computes every snapshot itself, so a caller can't hand it a
        # stale or invented one (Aura's W4 review, finding 4). Without one (tests), callers pass them.
        self.snapshot = snapshot
        self.intent: dict | None = None
        self.stage = "intake"
        self.tickets: dict[str, Ticket] = {}
        self.moves: list[Move] = []
        self.evidence: list[Evidence] = []
        self._lock = threading.RLock()
        self._load()

    # ── persistence ───────────────────────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if raw.get("id") != self.id:
            raise WorkflowError("That record belongs to another workflow.")
        self.intent = raw.get("intent")
        self.stage = raw["stage"]
        self.tickets = {row["id"]: Ticket(**row) for row in raw.get("tickets", [])}
        self.moves = [Move(**row) for row in raw.get("moves", [])]
        self.evidence = [Evidence(**row) for row in raw.get("evidence", [])]

    def event_link(self, subject: str = "") -> dict | None:
        if not self.intent:
            return None
        ticket = self.tickets.get(subject)
        if ticket and ticket.intent:
            return ticket.intent
        return {k: self.intent[k] for k in ("version", "plan", "reference", "resolution", "mapping")}

    def ticket_link(self, assignment: dict) -> dict:
        return {**self.event_link(), **assignment}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = json.dumps(self.state(), indent=1).encode("utf-8")
        tmp.write_bytes(data)
        tmp.replace(self.path)
        if self.anchor is not None:
            self.anchor(hashlib.sha256(data).hexdigest())

    def _announce(self, *rows: tuple[str, Any]) -> None:
        if self.listener is None:
            return
        for event, row in rows:
            with contextlib.suppress(Exception):  # the log is a copy; the saved record is what counts
                self.listener(event, asdict(row))

    def state(self) -> dict[str, Any]:
        """What the HOL Terminal and the logs read: this is the same record that is saved."""
        with self._lock:
            return {**({"intent": self.intent} if self.intent else {}),
                    "id": self.id, "stage": self.stage, "tickets": [asdict(t) for t in self.tickets.values()],
                    "moves": [asdict(m) for m in self.moves], "evidence": [asdict(e) for e in self.evidence]}

    # ── the workflow ──────────────────────────────────────────────────────────────────────────

    def advance(self, to_stage: str, reason: str, actor: str, delegated: bool = False) -> None:
        """`delegated`: only ship() passes it, for a Ship Neo approved within the user's belief level."""
        with self._lock:
            if to_stage not in WORKFLOW_MOVES.get(self.stage, set()):
                raise WorkflowError(f"The workflow can't move from {self.stage} to {to_stage}.")
            if to_stage == "tickets" and not self.tickets:
                raise WorkflowError("Plan at least one ticket before starting the tickets.")
            if to_stage == "ship":
                open_ = [t.id for t in self.tickets.values() if t.stage not in TERMINAL]
                if open_ or not any(t.stage == "passed" for t in self.tickets.values()):
                    raise WorkflowError("Ship needs every ticket passed or cancelled, and at least one passed.")
            if to_stage == "learn" and actor != USER and not delegated:
                raise WorkflowError("Only the user's Ship decision moves the workflow on to Learn.")
            move = Move(self.id, self.stage, to_stage, reason, actor, at=_now())
            move.intent = self.event_link(move.subject)
            self.moves.append(move)
            self.stage = to_stage
            self._save()
            self._announce(("workflow_move", move))

    # ── tickets ───────────────────────────────────────────────────────────────────────────────

    def open_ticket(self, title: str, check: str, scope: list[str] | None = None, spec: str = "") -> Ticket:
        with self._lock:
            if self.stage not in ("plan", "tickets"):
                raise WorkflowError("Tickets are planned in the Plan stage.")
            if not title.strip():
                raise WorkflowError("A ticket needs a title.")
            # A ticket may open without an agreed check (a handoff with no Check: line). Its check is
            # then recorded as "missing", and Verify can never complete (A1).
            ticket = Ticket(f"T-{uuid.uuid4().hex[:6]}", title.strip()[:200], check.strip()[:MAX_CHECK], list(scope or []),
                            spec=spec.strip()[:8_000])
            if self.intent:
                number = len(self.tickets)
                if number >= len(self.intent["tickets"]):
                    raise WorkflowError("Request a new approval for another ticket.")
                row = self.intent["tickets"][number]
                from aura.intent_store import digest
                if ticket.scope != row["scope"] or ticket.check != row["check"] or digest(ticket.spec) != row["handoff"]:
                    raise WorkflowError("The handoff changed after approval.")
                ticket.intent = self.ticket_link(row)
            self.tickets[ticket.id] = ticket
            move = Move(ticket.id, "", "check_first", "ticket planned", "Trinity", at=_now())
            move.intent = self.event_link(move.subject)
            self.moves.append(move)
            self._save()
            self._announce(("workflow_ticket", ticket), ("workflow_move", move))
            return ticket

    def accept_handoff(self, title: str, check: str, scope: list[str], spec: str = "") -> Ticket:
        """The user forwarded Trinity's handoff (W4b): open its ticket. The Forward is the recorded
        reason for Intake, Explore and Plan (the handoff names the goal, scope, non-goals and
        acceptance, and the user pressed Forward), so the workflow moves to its tickets."""
        reason = "the user forwarded Trinity's handoff (goal, scope, non-goals and acceptance)"
        with self._lock:
            for blocked in [t for t in self.tickets.values() if t.stage == "blocked"]:
                self.move(blocked.id, "cancelled", "replaced by the user's next handoff", USER)
            for frm, to in (("intake", "explore"), ("explore", "plan")):
                if self.stage == frm:
                    self.advance(to, reason, USER)
            if self.stage not in ("plan", "tickets"):
                raise WorkflowError("This workflow is past its tickets; start a new session for new work.")
            ticket = self.open_ticket(title, check, scope, spec)
            if self.stage == "plan":
                self.advance("tickets", reason, USER)
            return ticket

    @staticmethod
    def stage_label(key: str) -> str:
        return stage_labels().get(key, key)

    def _current(self, given: str | None) -> str:
        if self.snapshot is not None:
            return self.snapshot()
        if not given:
            raise WorkflowError("A workspace snapshot is needed.")
        return given

    def record(self, ticket_id: str, kind: str, status: str, snapshot: str | None = None, *, command: str = "",
               cwd: str = "", output: str = "", actor: str = "") -> Evidence:
        """Save one piece of evidence for a ticket's current stage. An identical result is kept once."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            snapshot = self._current(snapshot)
            if kind == "check" and status not in CHECK_STATUSES:
                raise WorkflowError(f"Unknown check status: {status}.")
            if kind == "check" and actor != CHECK_ACTOR:
                raise WorkflowError("Only Aura's server records a check: it runs the check itself (W4a).")
            if kind == "verdict" and (status not in VERDICTS or actor not in REVIEW_CHAIN):
                raise WorkflowError("A verdict is PASS or BLOCK from Agent Smith, Agent Jones or Agent Brown.")
            output = self.masker.mask(output)[:MAX_OUTPUT]
            key = hashlib.sha256(json.dumps([ticket.id, ticket.stage, kind, status, snapshot, ticket.check,
                                             command, cwd, output, actor]).encode()).hexdigest()
            latest = next((e for e in reversed(self.evidence) if e.ticket == ticket.id and e.stage == ticket.stage
                           and e.kind == kind and e.actor == actor), None)
            if latest is not None and latest.key == key:
                return latest  # the same result again (a duplicate delivery): recorded once
            return self._append(Evidence(f"E-{len(self.evidence) + 1:04d}", ticket.id, ticket.stage, kind, status,
                                         snapshot, ticket.check, command[:MAX_CHECK if self.intent else 1_000], cwd[:500], output, actor, _now(),
                                         key))  # a retry with a different result appends

    def recheck(self, ticket_id: str, status: str, snapshot: str | None = None, *, command: str = "",
                cwd: str = "", output: str = "") -> Evidence:
        """Save the server's Final Integrity Check of a passed ticket at Ship (H5): its agreed check,
        run again on the revision about to ship. Recorded at the workflow's Ship stage."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            if status not in CHECK_STATUSES:
                raise WorkflowError(f"Unknown check status: {status}.")
            if ticket.stage != "passed":
                raise WorkflowError("Only a passed ticket is re-checked at Ship.")
            return self._append(Evidence(f"E-{len(self.evidence) + 1:04d}", ticket.id, "ship", "check", status,
                                         self._current(snapshot), ticket.check, command[:MAX_CHECK if self.intent else 1_000], cwd[:500],
                                         self.masker.mask(output)[:MAX_OUTPUT], CHECK_ACTOR, _now()))

    def _checks_waiting(self) -> tuple[list[Evidence], set[str]]:
        """The checks since the files now waiting began to wait, and the tickets whose recheck at Ship couldn't run."""
        checks = [e for e in self._since_decided() if e.kind == "check" and e.ticket in self.tickets]
        return checks, {e.ticket for e in checks if e.stage == "ship" and e.status not in RAN}

    def _since_decided(self) -> list[Evidence]:
        decided = max((i for i, e in enumerate(self.evidence) if e.kind == "decision" and e.status in DECIDED), default=-1)
        return self.evidence[decided + 1:]

    def goal_check_owed(self) -> bool:
        """Whether the plan's whole-goal check ran at Ship for the waiting files and didn't pass (P7). From then on no
        file ships before it passes, whatever stage its tickets are in: no written reason stands in for it."""
        with self._lock:
            return any(e.kind == "goal_check" and e.status != "passed" for e in self._since_decided())

    def goal_failed_at_ship(self) -> tuple[Ticket, Evidence] | None:
        """(the ticket the user's Hold sends back, that check), or None (P7). It is the ticket that passed last, as
        for a timeout (N12). Only a check that says something about the files: with Docker down Create has nothing to fix."""
        with self._lock:
            found = next((e for e in reversed(self._since_decided()) if e.kind == "goal_check"), None)
            if found is None or found.status not in ("failed", "timed_out", "unrunnable"):
                return None  # the usual case: the workspace isn't hashed for it
            # not only the reviewed revision: the user may have sent a file back since, and the goal then needs it again
            passed = self._passed_in_order()
            if (self.stage != "tickets" or not passed or any(t.stage not in TERMINAL for t in self.tickets.values())
                    or (self.snapshot is not None and found.snapshot != self.snapshot())):
                return None
            last = passed[-1]
            return (last, found) if self.evidence.index(found) >= self._passed_at(last) else None

    def unrun_rechecks(self) -> list[Ticket]:
        """The tickets whose check couldn't run at Ship and hasn't run since on the files as they are now: no
        written reason stands in for such a check (Aura, N9 and N12). A decision that takes the files out of the
        workspace, or ships them, ends it."""
        with self._lock:
            checks, owed = self._checks_waiting()
            if not owed:
                return []  # the usual case: the workspace isn't hashed for it
            current, waiting = self._current(None), dict.fromkeys(e.ticket for e in checks if e.ticket in owed)
            for e in checks:  # in order: a later one that couldn't run puts the ticket back
                if e.ticket in owed and e.status in RAN and e.snapshot == current:
                    waiting.pop(e.ticket, None)
                elif e.ticket in owed and e.stage == "ship" and e.status not in RAN:
                    waiting[e.ticket] = None
            return [self.tickets[name] for name in waiting]

    def hung_now(self, head: Ticket) -> bool:
        """Whether a check that is still owed, or the open ticket's, timed out on the files as they are now. Only
        after a recheck at Ship that couldn't run, and also once that one has finished: the open ticket may still
        hang (Aura's HOLD on N12)."""
        with self._lock:
            if not self._checks_waiting()[1]:
                return False
            unrun = self.unrun_rechecks()
            current = self._current(None)
            last = [next((e for e in reversed(self.evidence) if e.ticket == t.id and e.kind == "check"), None)
                    for t in (*unrun, head)]
            return any(e is not None and e.status == "timed_out" and e.snapshot == current for e in last)

    def timed_out_at_ship(self) -> tuple[Ticket, list[str]] | None:
        """(the ticket the user's Hold sends back, the tickets whose recheck timed out), or None (N12). It is the
        ticket that passed last, as after a goals review's BLOCK: an earlier check passed on its own ticket's work,
        so what makes it hang came later, and only a later ticket's scope can fix it."""
        with self._lock:
            hung = [t.id for t in self.unrun_rechecks() if t.stage == "passed"
                    and self._latest(t, "ship", "check").status == "timed_out"]
            revision = self.reviewed_revision() if hung else None  # it hashes the workspace: only when needed
            if revision is None or not revision.reviewed:
                return None
            last = revision.passed[-1]  # a timeout from before it passed was this Hold's cause once already
            found = {name: self._latest(self.tickets[name], "ship", "check") for name in hung}
            hung = [name for name, e in found.items() if self.evidence.index(e) >= self._passed_at(last)
                    and e.snapshot == revision.snapshot]
            return (last, hung) if hung else None

    def _passed_in_order(self) -> list[Ticket]:
        order = {m.subject: i for i, m in enumerate(self.moves) if m.to_stage == "passed"}
        return sorted((t for t in self.tickets.values() if t.stage == "passed"), key=lambda t: order.get(t.id, -1))

    def _passed_at(self, ticket: Ticket) -> int:
        """How much evidence there was when the ticket last passed."""
        return next(m.after for m in reversed(self.moves) if m.subject == ticket.id and m.to_stage == "passed")

    def deny_acceptance(self, ticket_id: str, note: str) -> None:
        """The user denied the acceptance test on its card (P6): the passed ticket that wrote it goes back to
        Implement, with the user's note as the reason on record."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            if ticket.stage != "passed":
                raise WorkflowError("Only a passed ticket's acceptance test can be denied.")
            self._append(Evidence(f"E-{len(self.evidence) + 1:04d}", ticket.id, "ship", "acceptance", "denied",
                                  self._current(None), ticket.check, "", "", self.masker.mask(note)[:MAX_OUTPUT], USER, _now()))
            self.move(ticket.id, "implement", "the user denied the acceptance test", CHECK_ACTOR)

    def goals(self, ticket_id: str, status: str, snapshot: str | None = None, *, output: str = "") -> Evidence:
        """Save The ONE's goals review of a passed ticket's revision: the second model's verdict on
        the change Neo asked to allow. Recorded at the workflow's Ship stage, like the Final Integrity
        Check; a BLOCK is what lets the server reopen the ticket (first live run, 2026-12-07)."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            if status not in VERDICTS:
                raise WorkflowError("A goals review is PASS or BLOCK.")
            if ticket.stage != "passed":
                raise WorkflowError("Only a passed ticket has a goals review.")
            return self._append(Evidence(f"E-{len(self.evidence) + 1:04d}", ticket.id, "ship", "goals", status,
                                         self._current(snapshot), ticket.check,
                                         output=self.masker.mask(output)[:MAX_OUTPUT], actor=GOALS_ACTOR, at=_now()))

    def move(self, ticket_id: str, to_stage: str, reason: str, actor: str, *, snapshot: str | None = None) -> Move:
        """Move a ticket, if the move is allowed and its gate evidence exists for `snapshot`."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            if to_stage not in TICKET_MOVES.get(ticket.stage, set()):
                raise WorkflowError(f"Ticket {ticket.id} can't move from {ticket.stage} to {to_stage}.")
            current = self.snapshot() if self.snapshot is not None else (snapshot or "")
            used = self._gate(ticket, to_stage, current, actor)
            move = Move(ticket.id, ticket.stage, to_stage, reason.strip()[:500] or to_stage, actor, used, _now(),
                        len(self.evidence))
            move.intent = self.event_link(move.subject)
            self.moves.append(move)
            ticket.stage = to_stage
            try:
                self._save()
            except OSError:  # not saved, so not moved: memory never says more than the record
                self.moves.remove(move)
                ticket.stage = move.from_stage
                raise
            self._announce(("workflow_move", move))
            return move

    def abandon(self, reason: str, note: str, actor: str, kept: Path) -> list[str]:
        """The user abandons the goal (P8): every open ticket is cancelled, the note is recorded, and the
        record moves to `kept`, all of it or nothing: a failure at any step leaves the goal as it was
        (Aura's P8 review, finding 3). It moves first, so there is never a second record with this id.
        Returns the cancelled tickets."""
        with self._lock:
            snapshot = self.snapshot() if self.snapshot is not None else ""
            stages = {t.id: t.stage for t in self.tickets.values() if t.stage not in TERMINAL}
            moves = [Move(ticket, stage, "cancelled", reason, actor, [], _now(), len(self.evidence), self.event_link(ticket))
                     for ticket, stage in stages.items()]
            item = Evidence(f"E-{len(self.evidence) + 1:04d}", self.id, self.stage, "decision", "abandoned", snapshot,
                            output=self.masker.mask(note)[:MAX_OUTPUT], actor=actor, at=_now(), intent=self.event_link(self.id))
            live, count = self.path, len(self.moves)
            before = live.with_suffix(".before")  # a second name for the old record, so undoing writes nothing
            try:
                self.moves += moves
                self.evidence.append(item)
                for ticket in stages:
                    self.tickets[ticket].stage = "cancelled"
                if not live.exists():
                    before.replace(live)  # an earlier undo couldn't
                before.unlink(missing_ok=True)
                os.link(live, before)
                live.replace(kept)
                self.path = kept
                self._save()  # its anchor comes last, so after a failure the last one is still the live record's
            except OSError:
                del self.moves[count:]
                self.evidence.remove(item)
                for ticket, stage in stages.items():
                    self.tickets[ticket].stage = stage
                if self.path == kept:
                    self.path = live
                    for undo in (lambda: before.replace(live), kept.unlink, kept.with_suffix(".tmp").unlink):
                        with contextlib.suppress(OSError):
                            undo()
                raise
            finally:
                if self.path.exists():  # else `before` is the only copy left (Aura's P8 review, round 3)
                    with contextlib.suppress(OSError):
                        before.unlink(missing_ok=True)
            self._announce(*(("workflow_move", move) for move in moves), ("workflow_evidence", item))
            return list(stages)

    def choose_findings(self, ticket_id: str, entries: list[str] | None) -> Ticket:
        """The user's choice of review findings for a ticket; None goes back to the best-ranked ones."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            ticket.findings = None if entries is None else list(dict.fromkeys(entries))
            self._save()
            return ticket

    def answer_findings(self, ticket_id: str, answers: dict[str, tuple[str, str]]) -> Ticket:
        """Neo's answers to the findings he was given this turn. An answer from an earlier turn stands
        until he gives another: a turn in which he says nothing about an entry doesn't unsay it."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            merged = {entry: list(answer) for entry, answer in ticket.answers.items()}
            for entry, (how, detail) in answers.items():
                if how != "unanswered" or entry not in merged:
                    merged[entry] = [how, detail]
            if merged != ticket.answers:
                ticket.answers = merged
                self._save()
            return ticket

    def review_rounds(self, ticket_id: str) -> int:
        """How often the ticket went into Review: 1 is a first-round PASS."""
        with self._lock:
            return sum(move.subject == ticket_id and move.to_stage == "review" for move in self.moves)

    def override_block(self, ticket_id: str, reason: str, actor: str) -> Move:
        """Only the user can pass a ticket over a BLOCK; the override is recorded."""
        with self._lock:
            ticket = self._ticket(ticket_id)
            if actor != USER:
                raise WorkflowError("Only the user can override a BLOCK.")
            if ticket.stage != "review" or not reason.strip():
                raise WorkflowError("An override needs a ticket in Review and the user's reason.")
            if self.revision_changed(ticket):
                raise WorkflowError("The workspace changed after Verify: the override would pass a different "
                                    "revision. Send the ticket back to Implement.")
            ticket.override = reason.strip()[:500]
            move = Move(ticket.id, "review", "passed", f"user override: {ticket.override}", USER, at=_now(),
                        after=len(self.evidence))
            move.intent = self.event_link(move.subject)
            self.moves.append(move)
            ticket.stage = "passed"
            self._save()
            self._announce(("workflow_move", move))
            return move

    # ── Ship (W8b): the user's Allow commits only the reviewed revision ─────────────────────────

    def reviewed_revision(self) -> Revision:
        """Whether the workspace is the revision a reviewed Ship may commit (W8b), and if not, why.

        Every ticket must be passed or cancelled, at least one passed (the Ship rule), and the
        workspace must still be the revision the last passed ticket was verified and reviewed on.
        The workspace is hashed once here; callers reuse `current`."""
        with self._lock:
            current = self.snapshot() if self.snapshot is not None else ""
            if self.stage in ("ship", "learn", "closed"):
                return Revision(current, "This workflow has already shipped; forward new work to start the next one.")
            if self.stage != "tickets" or not self.tickets:
                return Revision(current, "No ticket was planned in this session, so nothing was reviewed.")
            if head := next((t for t in self.tickets.values() if t.stage not in TERMINAL), None):
                return Revision(current, f"Ticket {head.id} ({head.title}) is in {self.stage_label(head.stage)}: "
                                         "Review hasn't passed.")
            passed = self._passed_in_order()
            if not passed:
                return Revision(current, "Every ticket was cancelled, so nothing was reviewed.")
            check = self._latest(passed[-1], "verify", "check")
            if check is None:
                return Revision(current, "The last passed ticket has no passing check on record.")
            if self.snapshot is not None and check.snapshot != current:
                return Revision(current, "The workspace changed after Review, so these files aren't the revision "
                                         "that was reviewed.")
            return Revision(check.snapshot, "", passed, check)

    def ship(self, revision: Revision, commit: str, files: list[str], by: str = USER) -> None:
        """Record the reviewed Ship of `revision`, then move on to Learn. `by` is the user, or Neo
        within the user's belief level (hol_agent.py checks that before calling); nothing else moves
        the workflow to Learn. advance() re-checks the Ship rule itself."""
        with self._lock:
            if not revision.reviewed:
                raise WorkflowError(revision.why or "That isn't the reviewed revision.")
            who = "the user" if by == USER else by
            self.advance("ship", f"{who} allowed every file of the reviewed revision", by, delegated=by != USER)
            self.note("ship", "decision", "shipped", revision.snapshot,
                      f"commit {commit or '(no files under Aura/)'}; " + ", ".join(files[:20]))
            self.advance("learn", "shipped", by, delegated=by != USER)

    def architect_review_required(self, tickets: list[str]) -> bool:
        """Whether Review's security_controls run flagged any of these tickets (W8b §3)."""
        return any(e.kind == "skill" and e.status == ARCHITECT_FLAG and e.ticket in tickets for e in self.evidence)

    def security_checked(self, tickets: list[str]) -> bool:
        """Whether security_controls answered (ok or flagged) for every one of these tickets. A run
        that failed, wasn't installed or rejected its input checked nothing, so Push lists the commit."""
        answered = {e.ticket for e in self.evidence
                    if e.kind == "skill" and e.command == "security_controls" and e.status in ("ok", ARCHITECT_FLAG)}
        return bool(tickets) and all(t in answered for t in tickets)

    def note(self, stage: str, kind: str, status: str, snapshot: str, output: str, actor: str = USER) -> None:
        """Workflow-level evidence (the ticket field holds the workflow id)."""
        with self._lock:
            self._append(Evidence(f"E-{len(self.evidence) + 1:04d}", self.id, stage, kind, status, snapshot,
                                  output=self.masker.mask(output)[:MAX_OUTPUT], actor=actor, at=_now()))

    def _append(self, item: Evidence) -> Evidence:
        item.intent = self.event_link(item.ticket)
        self.evidence.append(item)
        self._save()
        self._announce(("workflow_evidence", item))
        return item

    def revision_changed(self, ticket: Ticket) -> bool:
        """Whether the workspace differs from the revision whose check passed Verify (W4 review, R-e):
        for example, after the user denied some of its files. Needs the snapshot provider."""
        passed = self._latest(ticket, "verify", "check")
        return self.snapshot is not None and (passed is None or passed.snapshot != self.snapshot())

    def blocking(self, ticket: Ticket) -> list[Evidence]:
        """The BLOCK verdicts given on the revision that passed Verify (older rounds don't count)."""
        passed = self._latest(ticket, "verify", "check")
        verdicts = [self._latest(ticket, "review", "verdict", name) for name in REVIEW_CHAIN]
        return [v for v in verdicts if v is not None and v.status == "BLOCK" and passed is not None
                and v.snapshot == passed.snapshot]

    def verdicts(self, ticket: Ticket) -> dict[str, Evidence]:
        """Each reviewer's verdict on the revision that passed Verify, in chain order."""
        passed = self._latest(ticket, "verify", "check")
        latest = {name: self._latest(ticket, "review", "verdict", name) for name in REVIEW_CHAIN}
        return {name: v for name, v in latest.items() if v is not None and passed is not None
                and v.snapshot == passed.snapshot}

    def _ticket(self, ticket_id: str) -> Ticket:
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            raise WorkflowError(f"Unknown ticket: {ticket_id}.")
        return ticket

    def _latest(self, ticket: Ticket, stage: str, kind: str, actor: str | None = None) -> Evidence | None:
        return next((e for e in reversed(self.evidence) if e.ticket == ticket.id and e.stage == stage
                     and e.kind == kind and (actor is None or e.actor == actor)), None)

    def _gate(self, ticket: Ticket, to_stage: str, snapshot: str, actor: str) -> list[str]:
        """The evidence that allows this move, or WorkflowError. Returns the evidence ids used."""
        if to_stage in ("blocked", "cancelled") or (ticket.stage == "blocked"):
            return []
        if ticket.stage == "passed":  # H5 (Aura's ruling, Q2), and The ONE's goals review: the two ways out
            passed_at = self._passed_at(ticket)
            found = [self._latest(ticket, "ship", kind) for kind in ("check", "goals", "acceptance")]
            causes = [e for e in found if e is not None and (e.kind, e.status) in (
                ("check", "failed"), ("goals", "BLOCK"), ("acceptance", "denied"))]
            if (not any(self.evidence.index(e) >= passed_at for e in causes)  # an older BLOCK was answered already
                    and (goal := self.goal_failed_at_ship()) and goal[0] is ticket):  # the user's Hold (P7)
                causes = [goal[1]]  # before a timeout: it runs first, so a failed one is the newest result
            elif (not any(self.evidence.index(e) >= passed_at for e in causes)
                    and (timed_out := self.timed_out_at_ship()) and timed_out[0] is ticket):  # the user's Hold (N12)
                causes = [self._latest(self.tickets[name], "ship", "check") for name in timed_out[1]]
            if not causes:
                raise WorkflowError("A passed ticket reopens only on a failed Final Integrity Check at Ship, on the "
                                    "goals review's BLOCK, on the user's Deny of the acceptance test, or on the "
                                    "user's Hold after that check timed out or the whole-goal check failed.")
            cause = max(causes, key=self.evidence.index)
            if self.evidence.index(cause) < passed_at or (snapshot and cause.snapshot != snapshot):
                raise WorkflowError(("That Final Integrity Check" if cause.kind == "check" else "That goals review")
                                    + " isn't on this revision since the ticket passed: run it again.")
            if actor != CHECK_ACTOR:
                raise WorkflowError("Only the server reopens a passed ticket: it ran the Final Integrity Check or "
                                    "the goals review.")
            return [cause.id]
        if ticket.stage == "check_first" and to_stage == "implement":
            check = self._latest(ticket, "check_first", "check")
            if check is None or check.status != "failed":
                raise WorkflowError("Check first needs the agreed check to have run and failed before the change.")
            return [check.id]
        if ticket.stage == "implement" and to_stage == "verify":
            return []
        if ticket.stage == "verify":
            check = self._latest(ticket, "verify", "check")
            if to_stage == "review":
                if check is None or check.status != "passed":
                    raise WorkflowError("Verify needs the agreed check to pass before Review.")
                if not snapshot or check.snapshot != snapshot:
                    raise WorkflowError("The workspace changed after the check passed: run it again.")
                return [check.id]
            return [check.id] if check is not None else []  # back to Implement after a failed check
        if ticket.stage == "review":
            passed = self._latest(ticket, "verify", "check")
            verdicts = [self._latest(ticket, "review", "verdict", name) for name in REVIEW_CHAIN]
            if to_stage == "implement":
                blocks = self.blocking(ticket)
                if snapshot and passed is not None and passed.snapshot != snapshot:
                    # the revision changed after Verify (R-e): it is checked again. A BLOCK on the
                    # revision that passed is still cited (W10 F4: the user denied the blocked files).
                    return [passed.id, *(v.id for v in blocks)]
                if not blocks:
                    raise WorkflowError("A ticket goes back from Review only on a reviewer's BLOCK.")
                return [v.id for v in blocks]
            if passed is not None and snapshot and passed.snapshot != snapshot:
                raise WorkflowError("The workspace changed after Verify: this isn't the revision that passed.")
            if passed is None or any(v is None or v.status != "PASS" or v.snapshot != passed.snapshot
                                     for v in verdicts):
                raise WorkflowError("Review needs PASS from Agent Smith, Agent Jones and Agent Brown on the "
                                    "revision that passed Verify.")
            return [v.id for v in verdicts if v is not None]
        raise WorkflowError(f"No gate is defined from {ticket.stage} to {to_stage}.")


def stage_labels() -> dict[str, str]:
    """Display names for every stage the record uses: WORKFLOW_STAGES' names, plus where tickets end."""
    return {**{key: stage.name for key, stage in STAGE_BY_KEY.items()},
            **{key: key.replace("_", " ").capitalize() for key in ("tickets", "closed", *TICKET_MOVES)
               if key not in STAGE_BY_KEY}}


def per_slice_stages() -> list[str]:
    """The WORKFLOW_STAGES keys a ticket moves through, in order (kept in step with W1)."""
    return [key for key, stage in STAGE_BY_KEY.items() if stage.per_slice]
