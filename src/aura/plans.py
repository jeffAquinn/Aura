"""Plans: multi-step work as a checked graph of steps (docs/orchestration.md, ticket T1).

A plan is a goal and up to 20 steps. Each step names one tool from the Capability Registry (or
`think`, work the model does itself, or `review`, a pause for the user), what it does, when it is
done, and the steps it waits for. Aura (the model) writes the steps; this module checks them,
assigns the IDs, and decides what can run next. A failure blocks every step that depends on it,
and only those.

The graph (`make`, `Plan`) is pure: no I/O, no clock. `PlanStore` keeps plans in Aura's data folder
(state.sqlite's records, kind "plan"), never in the vault, so no vault edit can change a plan's
progress (T2); every change is an audit event, so the Observer shows a plan as it runs. The tools
that use plans are T4. Nothing here grants permission for anything: every step's tool keeps its own
approval card.
"""

from __future__ import annotations

import difflib
import graphlib
import hashlib
import logging
import os
import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aura import lineage, path_checks
from aura.holds import in_folder, keep_birth_time

if TYPE_CHECKING:
    from aura.audit import AuditLog
    from aura.state import StateStore

log = logging.getLogger(__name__)

MAX_STEPS = 20
MAX_TEXT = 300  # a step's `does` and `done_when`: one line each
MAX_GOAL = 500
MAX_ATTEMPTS = 2  # a failed step may be retried once, with a ruling
# Self-correction (the Creative Process, T4; D13 and D14): after the retry, the rest of the path may
# be re-planned without asking, twice at most; a step a re-plan repeats gets one more attempt.
MAX_REPLANS = 2
STEP_ERRORS = 3  # a step whose tool errors this often fails, instead of being called again and again
# Calls of other tools while a step is up are allowed (the model may need to look something up), but
# not without end: after this many the step fails with "no progress", and T4's rules take over.
STEP_DETOURS = 4
TOTAL_ATTEMPTS = 3
RETRY, REPLAN, ESCALATE = "retry", "replan", "escalate"
# A gap's choices (T7, D11), and the step "python" and "workshop" add: (tool, does, done_when).
GAP_CHOICES = ("python", "workshop", "skip")
GAP_STEPS = {"python": ("run_python", "Cover '{name}' with Python: {why}", "the code ran without an error"),
             "workshop": ("develop_skill", "Draft the '{name}' skill in the Workshop: {why}", "the Workshop took the build")}
MAX_GAPS = 5
PROVABLE = ("file_exists", "contains")  # criteria kinds code proves: what fixes "done" across a re-plan
THINK, REVIEW = "think", "review"  # steps with no tool call
BUILT_IN = (THINK, REVIEW)
# Never a step of a plan: the plan tools themselves (a review step is "review"), and loading tools.
PLAN_TOOLS = frozenset({"make_plan", "plan_status", "finish_step", "review_step", "replan", "find_capabilities"})

PENDING, RUNNING, WAITING, DONE, FAILED, BLOCKED, SKIPPED = (
    "pending", "running", "waiting", "done", "failed", "blocked", "skipped")
OPEN = frozenset({PENDING, RUNNING, WAITING})
# How a step can end (superpowers' implementer statuses, docs/orchestration.md §10).
OUTCOMES = ("done", "done_with_concerns", "needs_input", "failed")


class PlanError(ValueError):
    """A plan or a transition was refused. `reasons` lists every problem found, so the model can
    correct them all in one try."""

    def __init__(self, reasons: Iterable[str]):
        self.reasons = list(reasons)
        super().__init__("; ".join(self.reasons))


@dataclass
class Step:
    id: str
    does: str
    tool: str
    done_when: str
    after: tuple[str, ...] = ()
    status: str = PENDING
    outcome: str | None = None
    summary: str = ""
    attempts: int = 0
    evidence: str = ""  # the tool call whose result showed this step done (or its last failed attempt)
    claims: tuple[str, ...] = ()  # every tool call this step ever counted: never counted again by any step
    # The Creative Process (T2): what proves the step, run by code (path_checks.py), and its last result.
    check: dict = field(default_factory=lambda: {"kind": "tool_ok"})
    check_status: str = ""  # "", passed, failed or unproven
    check_why: str = ""
    denied: bool = False  # the user pressed Deny on its tool's card: an answer, never retried (T4)
    errors: int = 0  # times its tool returned an error while it ran: at STEP_ERRORS the step fails
    detours: int = 0  # calls made while this step was up that weren't its tool: at STEP_DETOURS the step fails
    failures: tuple[str, ...] = ()  # why each attempt failed, numbers folded: the same reason twice escalates
    # What the audit log may keep of why this step failed, where that isn't its summary: set for a step whose tool
    # is a skill, when it fails, by whoever finishes it and has the check and the result at hand (packet 18). The
    # summary holds the start of the tool's result, for the user to read; a skill's result can quote private
    # inputs, so a record takes this instead. "" on any other step, and on a plan saved before this field.
    recorded: str = ""

    @property
    def uses_tool(self) -> bool:
        return self.tool not in BUILT_IN


@dataclass
class Ruling:
    """A departure from the plan: "Ruling: what — why — what it costs if wrong"."""

    step: str
    what: str
    why: str
    cost: str

    def line(self) -> str:
        return f"Ruling ({self.step}): {self.what} — {self.why} — {self.cost}"


@dataclass
class Plan:
    id: str
    goal: str
    steps: dict[str, Step]
    rulings: list[Ruling] = field(default_factory=list)
    version: int = 0  # the stored version this copy was read at (PlanStore's compare-and-set)
    stopped: bool = False  # the user pressed Stop: nothing more runs, not even a retry
    created: str = ""  # when PlanStore stored it (UTC, ISO 8601)
    tainted_by: str = ""  # R2 (T8): the first private read this plan made; from then on, sends ask
    # The Creative Process (T10, D12): the goal's success criteria, checked after every finished step.
    criteria: list[dict] = field(default_factory=list)
    criteria_results: list[dict] = field(default_factory=list)  # {status, why}, one per criterion: the latest
    progress: list[int] = field(default_factory=list)  # how many criteria passed after each finished step
    # Self-correction (T4): re-plans used, the criteria passing at the last one (a re-plan must
    # bring the goal closer before another is allowed), and why the path stopped itself, if it did.
    replans: int = 0
    replan_baseline: int = -1
    escalated: str = ""
    # Gaps (T7, D11): what the request needs that no approved tool covers, each {name, why, choice}.
    # The user chooses on the plan's card: "python", "workshop" or "skip". Nothing is installed for one.
    gaps: list[dict] = field(default_factory=list)
    intent: dict | None = None
    intent_mode: str = "off"
    # What complex work agreed on before it started: {includes, excludes} (resolution-design.md, S3).
    agreement: dict = field(default_factory=dict)
    asked: int = 0  # questions Aura asked about the aim before this plan

    def _require_new_card(self):
        if self.intent and self.intent["mode"] == "enforce":
            raise PlanError(["Changing this intent-bound plan requires a new approval."])

    # -- reading ------------------------------------------------------------------------------

    def step(self, step_id: str) -> Step:
        if step_id not in self.steps:
            raise PlanError([f"no step {step_id!r} in this plan (its steps: {', '.join(self.steps)})"])
        return self.steps[step_id]

    def ready(self) -> list[Step]:
        """The steps that can start now: pending, with everything they wait for done, and not behind
        a review step that is up (`held_back`)."""
        return [s for s in self.steps.values() if self._clear(s) and self.held_back(s) is None]

    def _clear(self, step: Step) -> bool:
        """Pending, with everything the step waits for done."""
        return step.status == PENDING and all(self.steps[a].status == DONE for a in step.after)

    def held_back(self, step: Step) -> Step | None:
        """The review step that keeps `step` from starting, if one does (Aura's ruling, 2026-12-26).
        A review that is up holds back every step after it in the plan's own order, whatever they
        name in `after`: Stop on its card ends the whole plan, so a step that started meanwhile did
        work the person might have stopped. Up: ready to be raised, waiting on its card, or running
        again after its card was dropped with a stopped turn. Only a start is held back, a retry's
        too: a step that was running or waiting before the review came up goes on as it was."""
        for s in self.steps.values():
            if s.id == step.id:
                return None
            if self._up(s):
                return s
        return None

    def _up(self, step: Step) -> bool:
        """Is `step` a review that is up: ready to be raised, waiting on its card, or running again
        after its card was dropped with a stopped turn?"""
        return step.tool == REVIEW and (step.status in (RUNNING, WAITING) or self._clear(step))

    @property
    def claimed(self) -> set[str]:
        """The tool calls already counted as some step's evidence."""
        return {c for s in self.steps.values() for c in s.claims}

    def ancestors(self, step_id: str) -> set[str]:
        seen: set[str] = set()
        todo = list(self.steps[step_id].after)
        while todo:
            current = todo.pop()
            if current not in seen:
                seen.add(current)
                todo.extend(self.steps[current].after)
        return seen

    @property
    def steps_done(self) -> bool:
        return all(s.status == DONE for s in self.steps.values())

    @property
    def complete(self) -> bool:
        """Every step is done, and code proved every goal criterion (T10: the goal is checked, not
        assumed). A criterion code can't prove (judged, python before its card) never completes a plan:
        the user judges it."""
        return self.steps_done and self.criteria_passed == len(self.criteria) and not self.open_gaps

    @property
    def open_gaps(self) -> list[dict]:
        """The gaps the user hasn't chosen for yet."""
        return [g for g in self.gaps if not g.get("choice")]

    @property
    def state(self) -> str:
        """stopped, complete, goal_unmet (every step done, a criterion fails), goal_unproven (every step
        done, nothing fails, but code couldn't prove a criterion), ended or running."""
        if self.stopped:
            return "stopped"
        if self.escalated:
            return "escalated"
        if self.complete:
            return "complete"
        if self.steps_done and not self.open_gaps:  # with a gap unanswered, the plan is still running (T7)
            return "goal_unmet" if self.goal_unmet else "goal_unproven"
        return "ended" if self.ended else "running"

    @property
    def criteria_passed(self) -> int:
        return sum(r.get("status") == path_checks.PASSED for r in self.criteria_results)

    @property
    def goal_unmet(self) -> list[str]:
        """The goal criteria that fail now, each with why."""
        return [f"{path_checks.describe(c)}: {r.get('why', '')}"
                for c, r in zip(self.criteria, self.criteria_results, strict=False) if r.get("status") == path_checks.FAILED]

    @property
    def goal_unproven(self) -> list[str]:
        """The goal criteria code couldn't prove (or hasn't checked yet), each with why."""
        results = self.criteria_results + [{}] * (len(self.criteria) - len(self.criteria_results))
        return [f"{path_checks.describe(c)}: {r.get('why') or 'not checked yet'}"
                for c, r in zip(self.criteria, results, strict=False)
                if r.get("status") not in (path_checks.PASSED, path_checks.FAILED)]

    @property
    def criteria_line(self) -> str:
        if not self.criteria:
            return ""
        return f"Goal criteria: {self.criteria_passed} of {len(self.criteria)} pass"

    @property
    def ended(self) -> bool:
        """Nothing is left that can run, wait, be retried or be re-planned around. A path that
        stopped itself (escalated) has ended: the user decides what happens next."""
        if self.stopped or self.escalated:
            return True
        if self.open_gaps:  # the user's choice may still add a step (T7)
            return False
        return not any(s.status in OPEN or (s.status == FAILED and self.verdict(s)[0] != ESCALATE)
                       for s in self.steps.values())

    @property
    def provable(self) -> bool:
        """Does code prove at least one goal criterion? Only then is "done" fixed across a re-plan."""
        return any(c.get("kind") in PROVABLE for c in self.criteria)

    def verdict(self, step: Step) -> tuple[str, str]:
        """What a failed step leads to (D13, D14): retry, replan, or escalate with the reason."""
        if step.denied:
            return ESCALATE, f"you denied {step.tool} for step {step.id}"
        if step.attempts < MAX_ATTEMPTS:
            return RETRY, ""
        if len(step.failures) >= 2 and step.failures[-1] == step.failures[-2]:
            return ESCALATE, f"step {step.id} failed twice for the same reason"
        if step.attempts >= TOTAL_ATTEMPTS:
            return ESCALATE, f"step {step.id} failed {step.attempts} times"
        if not self.provable:
            return ESCALATE, (f"step {step.id} failed twice, and no goal criterion is one code can check, so nothing "
                              "fixed says what a re-planned path must reach")
        if self.replans >= MAX_REPLANS:
            return ESCALATE, f"step {step.id} failed after {self.replans} re-plans"
        if self.replans and self.criteria_passed <= self.replan_baseline:
            return ESCALATE, f"step {step.id} failed, and the last re-plan didn't bring the goal closer"
        return REPLAN, ""

    def failed_step(self) -> Step | None:
        """The failed step awaiting a retry or a re-plan, if any."""
        return next((s for s in self.steps.values() if s.status == FAILED), None)

    # -- transitions ----------------------------------------------------------------------------

    def start(self, step_id: str) -> Step:
        if self.stopped:
            raise PlanError([f"plan {self.id} was stopped: make a new plan to go on"])
        if self.escalated:
            raise PlanError([f"plan {self.id} stopped itself ({self.escalated}): the user decides what happens next"])
        step = self.step(step_id)
        if step not in self.ready():
            waiting = [a for a in step.after if self.steps[a].status != DONE]
            review = self.held_back(step) if step.status == PENDING and not waiting else None
            why = (f"it waits for {', '.join(waiting)}" if waiting and step.status == PENDING
                   else f"it comes after the review step {review.id}, which the user hasn't passed yet" if review is not None
                   else f"it is {step.status}")
            raise PlanError([f"step {step_id} can't start: {why}"])
        step.status = RUNNING
        step.attempts += 1
        return step

    def wait(self, step_id: str) -> Step:
        """The running step is waiting on the user (an approval card, a review, a question)."""
        step = self._expect(step_id, RUNNING)
        step.status = WAITING
        return step

    def resume(self, step_id: str) -> Step:
        step = self._expect(step_id, WAITING)
        step.status = RUNNING
        return step

    def finish(self, step_id: str, outcome: str, summary: str, evidence: str | bool = False,
               check: path_checks.CheckResult | None = None,
               criteria: list[path_checks.CheckResult] | None = None,
               recorded: str = "", recorded_check: str = "") -> Step:
        """End a step. A tool step counts as done only with `evidence`: its tool returned a result
        in this plan (the caller checks that and passes the tool call's ID). A model's claim alone
        never makes a step done. `check`: the step's check, run by the caller on that result (the
        Creative Process, T3); a failed check fails the step, with its reason. `criteria`: the goal's
        criteria, checked by the caller after the step (T10); one that passed before this step and fails
        now means the step undid progress, so the step fails. `recorded` and `recorded_check`: for a skill's
        step, what the audit log may keep of the failure in place of `summary` and of the check's reason
        (Step.recorded); neither holds the result's text."""
        step = self._expect(step_id, RUNNING, WAITING)
        if outcome not in OUTCOMES:
            raise PlanError([f"outcome must be one of {', '.join(OUTCOMES)}, not {outcome!r}"])
        if outcome in ("done", "done_with_concerns") and step.uses_tool and not evidence:
            raise PlanError([f"step {step_id} isn't done: {step.tool} hasn't returned a result in this plan"])
        step.check_status, step.check_why = (check.status, check.why) if check is not None else ("", "")
        if check is not None and check.status == path_checks.FAILED and outcome in ("done", "done_with_concerns"):
            outcome, summary = "failed", f"check failed: {check.why}"
            recorded = f"check failed: {recorded_check or check.plain}"
        if criteria is not None and outcome in ("done", "done_with_concerns"):
            before = self.criteria_results + [{}] * (len(criteria) - len(self.criteria_results))
            undone = []
            for check_, now, then in zip(self.criteria, criteria, before, strict=False):
                if now.status == path_checks.FAILED and then.get("status") == path_checks.PASSED:
                    undone.append(f"{path_checks.describe(check_)}: {now.why}")
            if undone:  # the baseline stays: a retry that undoes the same progress fails again
                outcome, summary = "failed", "a goal criterion passed before this step and fails now: " + "; ".join(undone)
                recorded = "a goal criterion passed before this step and fails now"
            else:
                self.criteria_results = [{"status": r.status, "why": _clip(r.why, MAX_TEXT)} for r in criteria]
                self.progress.append(self.criteria_passed)
        step.outcome, step.summary = outcome, _clip(summary, MAX_TEXT * 2)
        step.recorded = _clip(recorded, MAX_TEXT * 2) if outcome == "failed" and step.tool.startswith("skill_") else ""
        if isinstance(evidence, str) and evidence:
            step.evidence, step.claims = evidence, (*step.claims, evidence)
        step.status = {"needs_input": WAITING, "failed": FAILED}.get(outcome, DONE)
        if step.status == FAILED:
            step.failures = (*step.failures, _reason(step.summary))
            move, why = self.verdict(step)
            if move == ESCALATE:  # self-correction has run out, or a safety boundary was reached (T4)
                self.escalate(why)
                return step
        self._settle()
        return step

    def deny(self, step_id: str, summary: str) -> Step:
        """The user pressed Deny on the step's tool card. A Deny is an answer: the step fails and is
        never retried or re-planned around; the path stops and asks (T4)."""
        step = self._expect(step_id, RUNNING, WAITING, FAILED)
        step.denied = True
        if step.status == FAILED:  # denied on the card its retry raised: no further attempt
            self.escalate(self.verdict(step)[1])
            return step
        return self.finish(step_id, "failed", summary, recorded="the user denied its tool")

    def fail_held(self, step_id: str, note: str) -> Step:
        """A security hold voided the card the step waited at. The step fails with the hold's note
        and, like a denied one, is never retried or re-planned around: the path stops and asks
        (Aura's ruling, 2026-12-26). Left waiting, it waited for a card that was gone. Running again,
        it would be taken up at the next turn with nobody asking, after a security event. A failed
        step too, whose retry raised the card (the card leaves it failed, as for `deny`): left as
        it was, its retry would be offered again with nobody asking."""
        step = self._expect(step_id, RUNNING, WAITING, FAILED)
        step.outcome, step.summary = "failed", _clip(note, MAX_TEXT * 2)
        step.recorded = "a security hold stopped the step" if step.tool.startswith("skill_") else ""
        step.status = FAILED
        step.failures = (*step.failures, _reason(step.summary))
        self.escalate(f"a security hold stopped step {step.id}")
        return step

    def escalate(self, why: str) -> list[str]:
        """The path stops itself and hands the decision to the user: every unfinished step is skipped."""
        skipped = [s.id for s in self.steps.values() if s.status in OPEN | {BLOCKED}]
        for step_id in skipped:
            self.steps[step_id].status = SKIPPED
        self.escalated = _clip(why, MAX_TEXT)
        return skipped

    def resolve_gap(self, name: str, choice: str, available: Iterable[str]) -> Step | None:
        """The user's choice for a gap (T7, D11). "python": a step that covers it with run_python.
        "workshop": a step that drafts the skill with develop_skill. Either tool keeps its own card,
        and nothing is installed here. "skip": it is left out, with a ruling. Returns the step added."""
        if self.stopped or self.escalated:
            raise PlanError([f"plan {self.id} has ended: make a new plan to go on"])
        self._require_new_card()
        gap = next((g for g in self.gaps if g.get("name") == name), None)
        if gap is None:
            raise PlanError([f"no gap {name!r} in this plan (its gaps: {', '.join(g['name'] for g in self.gaps) or 'none'})"])
        if gap.get("choice"):
            raise PlanError([f"the gap {name} was already answered: {gap['choice']}"])
        if choice not in GAP_CHOICES:
            raise PlanError([f"choice must be one of {', '.join(GAP_CHOICES)}, not {choice!r}"])
        added = None
        if choice != "skip":
            tool, does, done = GAP_STEPS[choice]
            if tool not in set(available):
                raise PlanError([f"{tool} isn't available now, so this gap can't be covered that way"])
            if len(self.steps) >= MAX_STEPS:
                raise PlanError([f"the plan already has {MAX_STEPS} steps"])
            number = max((int(i[1:]) for i in self.steps if i[1:].isdigit()), default=0) + 1
            added = Step(id=f"s{number}", does=_clip(does.format(name=name, why=gap.get("why", "")), MAX_TEXT),
                         tool=tool, done_when=done, check={"kind": "tool_ok"})
            self.steps[added.id] = added
        else:
            self.rulings.append(Ruling(name, "skipped this gap", "the user chose to", "the goal may be reached without it, or not"))
        gap["choice"] = choice
        if added:
            gap["step"] = added.id
        return added

    def replan(self, new: Plan, ruling: Ruling) -> list[str]:
        """Replace every unfinished step with `new`'s steps (already checked by `make`), keeping the
        goal, the criteria and the finished steps with their evidence. Allowed only when a failed
        step's verdict is a re-plan. A review the user hasn't given yet must still be there, and a
        step repeated from before keeps its attempts. Returns the new steps' IDs.

        While a review is up (`held_back`), the new steps start with a review that waits for
        nothing, or the re-plan is refused (Aura's ruling on packet 11, 2026-12-26): the person's
        review was next, and counting the reviews owed let new work be put before it. That first
        review stands for the one that is up, which is kept as it is, id and all (her rulings on
        packets 13 and 26): the question the person was about to be asked can't be swapped for
        another by re-planning around it, and a card already shown for it still names its step, so
        their Continue passes the review they saw. With no
        review up the model's order is taken: `held_back` holds the plan's order once one is."""
        if self.stopped or self.escalated:
            raise PlanError([f"plan {self.id} has ended: make a new plan to go on"])
        self._require_new_card()
        failed = self.failed_step()
        if failed is None or self.verdict(failed)[0] != REPLAN:
            raise PlanError(["a re-plan is only for a step that failed its retry: "
                             + (f"step {failed.id} can still be retried" if failed else "no step has failed")])
        kept = {s.id: s for s in self.steps.values() if s.status == DONE}
        dropped = [s for s in self.steps.values() if s.status != DONE]
        reasons = []
        owed = sum(s.tool == REVIEW for s in dropped)
        if sum(s.tool == REVIEW for s in new.steps.values()) < owed:
            reasons.append(f"the plan still owes the user {owed} review step(s): keep them in the new steps")
        up = next((s for s in dropped if self._up(s)), None)
        leading = next(iter(new.steps.values()), None)
        if up is not None and (leading is None or leading.tool != REVIEW or leading.after):
            reasons.append(f"the review step {up.id} is up and the user hasn't passed it yet: put a review step first "
                           "in the new steps, waiting for nothing (no 'after'), and the other steps after it")
        if len(kept) + len(new.steps) > MAX_STEPS:
            reasons.append(f"{len(kept)} finished and {len(new.steps)} new steps pass {MAX_STEPS}: use fewer steps")
        if reasons:
            raise PlanError(reasons)
        first = max((int(i[1:]) for i in self.steps if i[1:].isdigit()), default=0) + 1
        order = list(new.steps)
        stands_in = order[0] if up is not None else None  # the model's leading review: the one that is up, kept
        fresh = [old for old in order if old != stands_in]
        names = {**({stands_in: up.id} if up is not None else {}), **{old: f"s{first + n}" for n, old in enumerate(fresh)}}
        added: dict[str, Step] = {}
        repeated: set[str] = set()  # a failed step is repeated by one new step at most: the first like it
        for old, step in new.steps.items():
            if old == stands_in:
                continue
            before = next((d for d in dropped if d.status == FAILED and d.id not in repeated
                           and (d.tool, d.check) == (step.tool, step.check)), None)
            if before is not None:
                repeated.add(before.id)
            added[names[old]] = Step(id=names[old], does=step.does, tool=step.tool, done_when=step.done_when,
                                     after=tuple(names[a] for a in step.after), check=step.check,
                                     attempts=before.attempts if before else 0,
                                     failures=before.failures if before else ())
        self.steps = {**kept, **({up.id: up} if up is not None else {}), **added}  # the review before the new work
        self.replans += 1
        self.replan_baseline = self.criteria_passed
        self.rulings.append(ruling)
        self._settle()
        return [names[old] for old in order]

    def retry(self, step_id: str, ruling: Ruling) -> Step:
        """Try a failed step again, once, with a changed approach recorded as a ruling."""
        step = self._expect(step_id, FAILED)
        if self.intent and "routing" in self.intent:
            self._require_new_card()
        if step.denied:
            raise PlanError([f"step {step_id} was denied by the user: it isn't retried"])
        if step.attempts >= MAX_ATTEMPTS:
            raise PlanError([f"step {step_id} has failed {step.attempts} times: re-plan the rest (replan) instead"])
        self.rulings.append(ruling)
        step.status, step.outcome, step.summary = PENDING, None, ""
        step.check_status, step.check_why = "", ""
        self._settle()
        return step

    def skip(self, step_id: str, ruling: Ruling) -> Step:
        """Leave out a step that hasn't finished (the user removed it); what depends on it is blocked."""
        self._require_new_card()
        step = self._expect(step_id, PENDING, BLOCKED, WAITING, FAILED)
        self.rulings.append(ruling)
        step.status = SKIPPED
        self._settle()
        return step

    def stop(self) -> list[str]:
        """The user pressed Stop: every unfinished step is skipped. Returns the steps skipped."""
        skipped = [s.id for s in self.steps.values() if s.status in OPEN | {BLOCKED}]
        for step_id in skipped:
            self.steps[step_id].status = SKIPPED
        self.stopped = True
        return skipped

    def _expect(self, step_id: str, *statuses: str) -> Step:
        if self.stopped:
            raise PlanError([f"plan {self.id} was stopped: make a new plan to go on"])
        if self.escalated:
            raise PlanError([f"plan {self.id} stopped itself ({self.escalated}): the user decides what happens next"])
        step = self.step(step_id)
        if step.status not in statuses:
            raise PlanError([f"step {step_id} is {step.status}, not {' or '.join(statuses)}"])
        return step

    def _settle(self) -> None:
        """A pending step behind a failed or skipped one is blocked; a blocked step whose way is
        clear again (after a retry) is pending."""
        for step in self.steps.values():
            if step.status not in (PENDING, BLOCKED):
                continue
            stuck = any(self.steps[a].status in (FAILED, SKIPPED) for a in self.ancestors(step.id))
            step.status = BLOCKED if stuck else PENDING

    # -- storage shape (kept by state.py in T2) -------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "goal": self.goal, "steps": [asdict(s) for s in self.steps.values()],
                "rulings": [asdict(r) for r in self.rulings], "version": self.version, "stopped": self.stopped, "created": self.created,
                "tainted_by": self.tainted_by, "criteria": self.criteria, "criteria_results": self.criteria_results,
                "progress": self.progress, "replans": self.replans, "replan_baseline": self.replan_baseline,
                "escalated": self.escalated, "gaps": self.gaps, "intent": self.intent, "intent_mode": self.intent_mode,
                "agreement": self.agreement, "asked": self.asked}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Plan:
        steps = {s["id"]: Step(**{**s, "after": tuple(s.get("after", ())), "claims": tuple(s.get("claims", ())),
                                  "failures": tuple(s.get("failures", ())),
                                  "check": s.get("check") or {"kind": default_check(s.get("tool", ""))}})
                 for s in data["steps"]}
        return cls(id=data["id"], goal=data["goal"], steps=steps, intent=data.get("intent"),
                   intent_mode=data.get("intent_mode", "enforce" if data.get("intent") else "off"),
                   rulings=[Ruling(**r) for r in data.get("rulings", [])],
                   version=int(data.get("version", 0)), stopped=bool(data.get("stopped", False)), created=str(data.get("created", "")),
                   tainted_by=str(data.get("tainted_by", "")), criteria=list(data.get("criteria", [])),
                   criteria_results=list(data.get("criteria_results", [])), progress=list(data.get("progress", [])),
                   replans=int(data.get("replans", 0)), replan_baseline=int(data.get("replan_baseline", -1)),
                   escalated=str(data.get("escalated", "")), agreement=dict(data.get("agreement") or {}),
                   asked=int(data.get("asked", 0)), gaps=[dict(g) for g in data.get("gaps", []) if isinstance(g, dict)])


KIND = "plan"  # state.sqlite's record kind
COPIES = "Plans"  # the copies' folder, inside the vault's temporary folder


def copy_folder(vault_root: Path) -> Path:
    """Where the plans' Markdown copies go: `_scratch/Plans/`, swept like any temporary file."""
    from aura.tools.vault import SCRATCH

    return vault_root / SCRATCH / COPIES
ACTIVE, ENDED = "active", "ended"


class PlanStore:
    """Plans in state.sqlite. Every save is compare-and-set: a copy read before another change is
    refused, so two writers can never interleave. Each step whose status changes is one audit
    event (`plan_step`), with `plan_created` and `plan_ended` around them.

    `copy_dir` (the vault's `_scratch/Plans/`): after every change, a Markdown copy of the plan for
    the user to read (T3). It is only ever written, never read: editing or deleting it changes
    nothing, and the next change rewrites it. `mask` hides secrets in it, as in saved chats."""

    def __init__(self, state: StateStore, audit: AuditLog, copy_dir: Path | None = None,
                 mask: Callable[[str], str] = lambda text: text):
        self.state = state
        self.audit = audit
        self.copy_dir = copy_dir
        self.mask = mask
        self.intent_policy = None
        self.carded: set[str] | None = None  # make_plan calls that had a card (brain.py); None: nothing shows cards here
        self.on_transition: Callable[[Plan, Plan], None] | None = None
        self.on_ended: Callable[[Plan], None] | None = None  # what the plan taught (resolution.py); never raises
        # Security T4f: a plan has its own name in the lineage records, plan:<id>. Set where Aura is built.
        self.records: Any = None  # aura.lineage.Lineage
        self.policy: Callable[[], Any] | None = None  # the active holds (the Vault's)
        self._linked: set[tuple[str, str]] = set()  # (parent, child) links this process has saved: asked once each
        self._own: set[tuple[str, str]] = set()  # (plan, reader) where the reader was the plan's only writer when asked

    def _link(self, parent: str, child: str) -> None:
        if (parent, child) not in self._linked:
            self.records.passes(parent, child)
            self._linked.add((parent, child))

    @staticmethod
    def holder_of(plan_id: str) -> str:
        return lineage.holder("plan", plan_id)

    def _takes(self, plan: Plan, begin: bool = False) -> None:
        """The work running now is about to put its words into the plan (its steps, a tool's result, a
        check's reason): on record before the plan is stored, so a hold that reaches that work reaches
        the plan. The user's own change names no holder. PlanError when it can't be saved."""
        if self.records is None:
            return
        try:
            if begin:
                self.records.begin(self.holder_of(plan.id))
            if (who := lineage.current()) is not None:
                self._link(who, self.holder_of(plan.id))
                self._own = {pair for pair in self._own if pair[0] != plan.id or pair[1] == who}  # another writer now
        except OSError as error:
            raise PlanError(["The plan couldn't be recorded, so it wasn't saved."]) from error

    def held(self, plan_id: str) -> bool:
        """Does an active hold reach this plan, or is its history unknown while one is active (a plan
        from before the records)? Then its text goes to no model and its copy is left as it is."""
        policy = self.policy() if self.policy is not None else None
        if policy is None or not policy.restricted:
            return False
        if self.records is None:  # no records is never "nothing is affected"
            return True
        try:
            return bool(self.records.blocks(self.holder_of(plan_id), policy))
        except (OSError, ValueError):
            return True

    def copy_held(self, path: Path) -> bool:
        """Is `path` the Vault copy of a plan that may not be reused under the active holds? Asked by the
        Vault before the file is read, listed or searched."""
        if self.copy_dir is None or (self.policy is not None and not self.policy().restricted):
            return False
        named = re.search(r"-(p-[0-9a-z]+)\.md$", path.name, re.IGNORECASE)
        return named is not None and in_folder(path, self.copy_dir) and self.held(named.group(1).lower())

    def shown(self, plan_id: str) -> bool:
        """The plan's text is about to go to the work running now (a model's tool result). False when a
        hold reaches the plan or the link can't be saved: then it isn't shown. Otherwise the plan is
        linked into whoever reads it, which may be another conversation than the one that made it."""
        if self.held(plan_id):
            return False
        who = lineage.current()
        if self.records is None or who is None:
            return True
        try:
            # A plan only this conversation has written holds nothing but its own words: no link back,
            # or everything it wrote before it read anything held would count as made from it too.
            if (plan_id, who) not in self._own:
                if self.records.parents(self.holder_of(plan_id)) == {who}:
                    self._own.add((plan_id, who))
                    return True
                self._link(self.holder_of(plan_id), who)
        except OSError:
            return False
        return True

    def create(self, plan: Plan) -> Plan:
        from aura.state import now

        plan.version, plan.created = 1, plan.created or now()
        plan.intent_mode = self.intent_policy.mode if self.intent_policy else "off"
        if (plan.intent_mode == "enforce") != bool(plan.intent):
            raise PlanError(["This plan needs a current intent approval."])
        if plan.intent:
            self.intent_policy.verify(plan)
            self.state.set_meta("bound-plan:" + plan.id, plan.intent["ticket"])
        self._takes(plan, begin=True)
        self.state.put_record(KIND, plan.id, ACTIVE, plan.to_dict())
        self._write_copy(plan)
        self.audit.record("plan_created", plan=plan.id, goal=_clip(plan.goal, 200), steps=len(plan.steps))
        self.state.prune_records(KIND, keep_states=[ACTIVE])
        return plan

    def get(self, plan_id: str) -> Plan:
        found = self.state.record(KIND, plan_id)
        if found is None:
            raise PlanError([f"no plan {plan_id!r}"])
        return Plan.from_dict(found[1])

    def active(self) -> list[Plan]:
        return [Plan.from_dict(data) for _, _, data in self.state.records(KIND, [ACTIVE])]

    def finished(self) -> list[Plan]:
        """The ended plans still kept, oldest first."""
        return [Plan.from_dict(data) for _, _, data in self.state.records(KIND, [ENDED])]

    def all(self) -> list[Plan]:
        return [Plan.from_dict(data) for _, _, data in self.state.records(KIND)]

    def newest(self) -> Plan | None:
        """The plan changed most recently, running or ended; None when there is none."""
        found = self.state.records(KIND)
        return Plan.from_dict(found[-1][2]) if found else None

    def save(self, plan: Plan, words: bool = True) -> Plan:
        """Store a changed copy, if nothing changed the stored plan since this copy was read. `words`:
        False for a change that puts nothing of the caller's into the plan (a Stop): nobody is linked
        into the plan for it, and it never waits on the lineage records."""
        before = self.get(plan.id)
        if plan.intent_mode != before.intent_mode:
            raise PlanError(["A running plan cannot change its intent mode."])
        if not plan.stopped and not plan.escalated:
            if plan.intent != before.intent or (before.intent and not self.intent_policy):
                raise PlanError(["Intent binding missing."])
            if self.intent_policy:
                self.intent_policy.check_active(plan)
                if plan.intent:
                    finished = {s.id for s in plan.steps.values() if s.status == DONE and before.steps[s.id].status != DONE}
                    if finished and finished & self.intent_policy.stale(plan):
                        raise PlanError(["Input changed while this step was running. Request a new plan."])
        if words:
            self._takes(plan)
        if not self.state.replace_record(KIND, plan.id, ENDED if plan.ended else ACTIVE, plan.to_dict(), plan.version):
            raise PlanError([f"plan {plan.id} changed since it was read: read it again"])
        plan.version += 1
        if self.on_transition:
            try:
                self.on_transition(before, plan)
            except Exception as error:  # noqa: BLE001 — optional observation cannot undo a committed step
                log.warning("Skipped Moment plan observation (%s)", type(error).__name__)
        self._write_copy(plan)
        for step in plan.steps.values():
            old = before.steps.get(step.id)
            if old is None or old.status != step.status:
                self.audit.record("plan_step", plan=plan.id, step=step.id, tool=step.tool, status=step.status,
                                  outcome=step.outcome)
        if plan.ended and not before.ended:
            from aura.intent_store import digest
            from aura.synthesis import Synthesis, recipe_evidence

            recipe = recipe_evidence(plan) if plan.intent and self.intent_policy else None
            self.audit.record("plan_ended", plan=plan.id, complete=plan.complete, state=plan.state,
                              **({"recipe": digest(recipe)} if recipe else {}),
                              criteria_passed=plan.criteria_passed, criteria=len(plan.criteria),
                              done=sum(s.status == DONE for s in plan.steps.values()), steps=len(plan.steps))
            if recipe:
                try:
                    policy = self.intent_policy
                    Synthesis(policy.records, policy.vault).completed_plan(policy, plan, recipe)
                except Exception as error:  # noqa: BLE001 - optional indexing after completion
                    log.warning("Could not save private read recipe (%s)", type(error).__name__)
            if self.on_ended is not None:
                self.on_ended(plan)
        return plan

    def copy_path(self, plan: Plan) -> Path | None:
        if self.copy_dir is None:
            return None
        slug = re.sub(r"[^a-z0-9]+", "-", plan.goal.lower())[:32].strip("-") or "plan"
        return self.copy_dir / f"{plan.created[:10]}-{slug}-{plan.id}.md"

    def _write_copy(self, plan: Plan) -> None:
        """Write the copy atomically. A copy that can't be written is logged, never raised: it is
        for reading, and the plan itself is already stored."""
        path = self.copy_path(plan)
        if path is None or self.held(plan.id):  # a plan on hold: its copy is left exactly as it is
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            text = render(plan, self.mask).encode("utf-8")
            if self.records is not None:  # T4f: the copy is the plan's output, whoever's change wrote it
                self.records.wrote(self.holder_of(plan.id), path, hashlib.sha256(text).hexdigest())
            tmp.write_bytes(text)
            try:
                keep_birth_time(path, tmp)  # decision 6: a rewritten copy keeps where it began, a new one begins
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)  # never left behind half-published, with a time that isn't its own
        except OSError:
            log.warning("couldn't write the copy of plan %s to %s", plan.id, path, exc_info=True)

    def change(self, plan_id: str, apply: Callable[[Plan], Any], words: bool = True) -> Plan:
        """Read the plan, apply a change, save it. A refused transition (PlanError) saves nothing."""
        plan = self.get(plan_id)
        apply(plan)
        return self.save(plan, words)


def render(plan: Plan, mask: Callable[[str], str] = lambda text: text) -> str:
    """The plan as Markdown, for the copy in `_scratch/Plans/`."""
    def cell(text: str) -> str:
        return " ".join(mask(str(text)).split()).replace("|", "\\|")

    state = plan.state.replace("_", " ") + (f" ({plan.escalated})" if plan.escalated else "")
    state += f" · re-planned {plan.replans} time(s)" if plan.replans else ""
    lines = [f"# Plan: {cell(plan.goal)}", "",
             f"`{plan.id}` · started {plan.created[:16].replace('T', ' ')} UTC · {state}", "",
             "> A copy for reading. Aura never reads it back: the plan itself is kept in Aura's data",
             "> folder, so editing or deleting this file changes nothing. It is rewritten after every change.", "",
             "| Step | Does | Status | Tool | Waits for | Done when | Check | Result |",
             "|---|---|---|---|---|---|---|---|"]
    for s in plan.steps.values():
        result = f"{s.outcome.replace('_', ' ')}: {s.summary}" if s.outcome else ""
        proof = path_checks.describe(s.check) + (f" ({s.check_status}{': ' + s.check_why if s.check_why else ''})"
                                                 if s.check_status else "")
        lines.append(f"| {s.id} | {cell(s.does)} | {s.status} | {s.tool} | {', '.join(s.after)} | "
                     f"{cell(s.done_when)} | {cell(proof)} | {cell(result)} |")
    if plan.tainted_by:
        lines += ["", (f"This plan read your private data ({plan.tainted_by}): from then on, anything it sends "
                       "off this Mac asks you first (R2).")]
    if plan.agreement:
        lines += ["", "## Agreement", "", *(f"- Includes: {cell(x)}" for x in plan.agreement["includes"]),
                  *(f"- Leaves alone: {cell(x)}" for x in plan.agreement["excludes"])]
    if plan.criteria:
        lines += ["", "## Goal criteria", "", plan.criteria_line + ".", ""]
        for i, c in enumerate(plan.criteria):
            r = plan.criteria_results[i] if i < len(plan.criteria_results) else {}
            status = r.get("status", "not checked yet")
            lines.append(f"- {cell(path_checks.describe(c))}: {status}" + (f" ({cell(r['why'])})" if r.get("why") else ""))
    if plan.gaps:
        lines += ["", "## Not covered by any tool", "",
                  *(f"- {cell(g['name'])}: {cell(g.get('why', ''))} ({g.get('choice') or 'waiting for your choice'})" for g in plan.gaps)]
    if plan.rulings:
        lines += ["", "## Rulings", "", *(f"- {cell(r.line())}" for r in plan.rulings)]
    return "\n".join(lines) + "\n"


def close_tools(tool: str, tools: Iterable[str]) -> list[str]:
    """The tools a guessed name probably meant. A local model often guesses a short name ("write" for
    write_file): the tools with the same verb ("list_files": list_vault, list_voices…), else the
    closest spellings."""
    if not tool:
        return []
    verb, known = tool.split("_")[0], sorted(tools)
    return [t for t in known if t.split("_")[0] == verb][:4] or difflib.get_close_matches(tool, known, n=3, cutoff=0.5)


def default_check(tool: str) -> str:
    """A step's check when none was given: think and review have no tool result to check."""
    return "judged" if tool in BUILT_IN else "tool_ok"


def make(goal: Any, steps: Any, available: Iterable[str], plan_id: str | None = None,
         criteria: Any = None, gaps: Any = None) -> Plan:
    """Check a plan the model wrote and build it, or raise PlanError with every reason.

    `steps`: a list of {"does", "tool", "done_when", "after"?, "id"?}. A step's own `id` is only a
    name for `after` to refer to (its position, "1", "2"…, also works); the code assigns the real
    IDs, s1, s2…, in the order given. `available`: the Registry tools Aura can use now.
    """
    tools = set(available) - PLAN_TOOLS
    reasons: list[str] = []
    goal_text = goal.strip() if isinstance(goal, str) else ""
    if not goal_text:
        reasons.append("the plan needs a goal")
    elif len(goal_text) > MAX_GOAL:
        reasons.append(f"the goal is {len(goal_text)} characters; keep it under {MAX_GOAL}")
    if not isinstance(steps, list) or not steps:
        raise PlanError([*reasons, "the plan needs a list of steps"])
    if len(steps) > MAX_STEPS:
        reasons.append(f"the plan has {len(steps)} steps; at most {MAX_STEPS}: split it into smaller plans")

    unknown_tool = False  # a step named a tool Aura doesn't have: the reasons then list the ones it has
    names: dict[str, str] = {}  # the model's name for a step -> its real ID; then positions
    for i, raw in enumerate(steps, 1):
        own = str(raw.get("id", "")).strip() if isinstance(raw, dict) else ""
        if own in names:
            reasons.append(f"step {i}: the name {own!r} is already used by step {names[own][1:]}")
        elif own:
            names[own] = f"s{i}"
    for i in range(1, len(steps) + 1):
        names.setdefault(str(i), f"s{i}")  # a position works too, unless a name took it

    built: dict[str, Step] = {}
    for i, raw in enumerate(steps, 1):
        where = f"step {i}"
        if not isinstance(raw, dict):
            reasons.append(f"{where} isn't an object with does, tool and done_when")
            continue
        texts = {}
        for key in ("does", "done_when"):
            value = raw.get(key)
            text = value.strip() if isinstance(value, str) else ""
            if not text:
                reasons.append(f"{where} needs {key!r}" + (": one checkable result" if key == "done_when" else ""))
            elif len(text) > MAX_TEXT:
                reasons.append(f"{where}: {key!r} is {len(text)} characters; keep it to one line (under {MAX_TEXT})")
            texts[key] = text
        tool = str(raw.get("tool", "")).strip()
        if tool in PLAN_TOOLS:
            unknown_tool = True
            reasons.append(f"{where}: {tool} can't be a step of a plan (name the tool the step itself uses)")
        elif tool not in tools and tool not in BUILT_IN:
            close = close_tools(tool, tools)
            unknown_tool = True
            reasons.append(f"{where}: no tool {tool!r} is available"
                           + (f" (did you mean {' or '.join(close)}?)" if close else "") if tool else f"{where} needs a 'tool'")
        after_raw = raw.get("after", [])
        if isinstance(after_raw, str | int):
            after_raw = [after_raw]
        after: list[str] = []
        for ref in after_raw if isinstance(after_raw, list) else []:
            target = names.get(str(ref).strip())
            if target is None:
                reasons.append(f"{where} waits for {ref!r}, which isn't a step of this plan")
            elif target == f"s{i}":
                reasons.append(f"{where} can't wait for itself")
            elif target not in after:
                after.append(target)
        # A step's check (D9): a tool step defaults to tool_ok; think and review have nothing to check.
        # make_plan sends None for a step the model gave no check.
        check, problems = path_checks.validate(raw.get("check"), default_check(tool))
        if check and tool in BUILT_IN and check["kind"] in path_checks.ON_RESULT:
            problems.append(f"a {tool} step has no tool result for a {check['kind']} check: use a file check or judged")
        reasons += [f"{where}: {problem}" for problem in problems]
        built[f"s{i}"] = Step(id=f"s{i}", does=texts.get("does", ""), tool=tool,
                              done_when=texts.get("done_when", ""), after=tuple(after), check=check or {})

    try:
        graphlib.TopologicalSorter({s.id: s.after for s in built.values()}).prepare()
    except graphlib.CycleError as error:
        cycle = error.args[1]
        reasons.append("steps wait for each other in a circle: " + " -> ".join(f"step {c[1:]}" for c in cycle))
    if unknown_tool:
        reasons.append("the tools a step can use: " + ", ".join([*sorted(tools), *BUILT_IN]))
    goal_checks = _criteria(criteria, reasons)
    if reasons:
        raise PlanError(reasons)
    return Plan(id=plan_id or f"p-{secrets.token_hex(4)}", goal=goal_text, steps=built, criteria=goal_checks,
                gaps=_gaps(gaps, tools))


def _gaps(raw: Any, tools: set[str]) -> list[dict]:
    """What the planner said no approved tool covers (T7): a short name and one sentence each. A gap
    is information for the user, so a malformed one is left out; so is one named after a tool Aura has."""
    kept: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        name = re.sub(r"[^a-z0-9_]+", "_", str(item.get("name", "")).strip().lower()).strip("_")[:40] if isinstance(item, dict) else ""
        if name and name not in tools and all(g["name"] != name for g in kept) and len(kept) < MAX_GAPS:
            kept.append({"name": name, "why": _clip(" ".join(str(item.get("why", "")).split()), 200), "choice": ""})
    return kept


def _criteria(raw: Any, reasons: list[str]) -> list[dict]:
    """The goal's success criteria (T10, D12): checks of a state, never of one step's tool result."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        reasons.append("criteria must be a list of checks")
        return []
    kept = []
    for i, item in enumerate(raw, 1):
        check, problems = path_checks.goal_check(item)
        reasons += [f"criteria {i}: {p}" for p in problems]
        if check is not None and not problems and check not in kept:
            kept.append(check)
    if len(kept) > path_checks.MAX_CRITERIA:
        reasons.append(f"the plan has {len(kept)} criteria; at most {path_checks.MAX_CRITERIA}")
    return kept


def _reason(text: str) -> str:
    """A failure's reason with its numbers and spacing folded, so "found 2, needed 5" and "found 3,
    needed 5" count as the same reason (D14)."""
    return " ".join(re.sub(r"\d+", "#", str(text).casefold()).split())[:MAX_TEXT]


def _clip(text: str, limit: int) -> str:
    text = str(text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
