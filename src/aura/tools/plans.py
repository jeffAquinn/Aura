"""The plan tools (docs/orchestration.md, tickets T4 and T7): make_plan, plan_status, finish_step, review_step.

Aura writes a plan's steps; `aura.plans` checks them. A valid plan waits for the user's plan card
(make_plan's approval, default Deny); an invalid one comes straight back with every reason, and no
card. Approving a plan approves its direction only: each step's own tool keeps its own card.

A step is done only with evidence: its tool returned a result in this plan, in the conversation,
that no other step has counted. The model's word alone never finishes a tool step.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Annotated, Any

from langchain.tools import InjectedState
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from aura import path_checks
from aura.plans import (
    DONE,
    ESCALATE,
    FAILED,
    MAX_REPLANS,
    OPEN,
    REPLAN,
    RETRY,
    REVIEW,
    RUNNING,
    STEP_DETOURS,
    STEP_ERRORS,
    THINK,
    WAITING,
    Plan,
    PlanError,
    PlanStore,
    Ruling,
    Step,
    _clip,
    make,
)
from aura.resolution import propose

log = logging.getLogger(__name__)

REVIEW_TOOL = "review_step"  # a review step's card: Continue or Stop (T7)
WRITERS = frozenset({"finish_step", "review_step", "replan"})  # plan tools whose words are kept in the plan
# calls that never move a step themselves; keep_journey (stage J) keeps the project's record beside any plan
STEPLESS = frozenset({"make_plan", "plan_status", "finish_step", "replan", "keep_journey"})
INVALID = "Plan not valid"
STARTED = "Approved by the user and started."
CONTINUED = "The user pressed Continue on the review card."
# A Stop on a review card that couldn't be saved (Aura's answer 4 on packet 28). The plan is still open and its
# review still up, so nothing after it starts; but the person pressed Stop, and silence left them believing it
# took. The first is the turn's reply, in place of the denial line (the model isn't asked after a denial). The
# second is the call's recorded result, which a later turn's model reads: a fact with its moment, not an order,
# since by then the plan may have been stopped. The reply names the app: only the Mac app has that Stop, and a
# person who answered in Slack reads the reply too. The note doesn't say the person was told: on a card that
# also held an allowed call the model is asked, and no such reply is sent (Aura's review of packet 29).
STOP_NOT_SAVED = ("You pressed Stop, and I couldn't save it: the plan is still open and its review is still waiting. "
                  "Nothing after the review will run. To end it, press Stop on the plan's progress line in the Aura app.")
STOP_NOT_SAVED_NOTE = ("The user pressed Stop on this review card. Aura could not save the Stop at that moment. "
                       "The plan may have been stopped since: read plan_status before saying anything about it, and "
                       "do not go on with it unless the user asks.")
MAX_INVALID = 2  # invalid plans per turn; the third attempt is refused


class StepIn(BaseModel):
    """One step of the plan."""  # typed so the model sees every field; aura.plans.make checks the values

    does: str = Field(description="what the step does, in one line")
    tool: str = Field(description='one of your tools, or "think" (your own drafting or deciding), or "review" '
                                  "(the user checks the results so far)")
    done_when: str = Field(description="one checkable result that shows the step is done")
    check: dict | None = Field(default=None, description=(
        'how code proves the step, one of: {"kind": "file_exists", "path"}, {"kind": "contains", "path", "text"}, '
        '{"kind": "count_at_least", "pattern", "n"} (matches in the tool result), {"kind": "tool_ok"} (the default), '
        '{"kind": "python", "code"} (proved by calling run_python with exactly that code before finish_step; '
        "run_python asks the user), "
        'or {"kind": "judged"} when nothing can prove it'))
    after: list[int | str] = Field(default_factory=list, description="the steps it needs, by number, e.g. [1, 2]")


@dataclass(frozen=True)
class Scope:
    """What the plan says it covers and leaves alone. Given, the plan needs a whole agreement (S3)."""

    includes: Any
    excludes: Any
    vault: Any = None


def from_recipe(store: Any, ticket: Any) -> bool:
    """Whether an intent ticket is for a verified read recipe (synthesis.py): its criteria were proven by its first
    run and the user accepted it then, so it needs no second agreement, and they are met already."""
    try:
        return isinstance(ticket, str) and "recipe" in store.intent_policy.lookup(ticket)
    except Exception:  # noqa: BLE001 — an unknown or changed ticket is no recipe, and bind() refuses it
        return False


def checked(goal: Any, steps: Any, available: Iterable[str], criteria: Any = None, gaps: Any = None,
            scope: Scope | None = None) -> Plan:
    """The plan, checked (PlanError with every reason, the agreement's too)."""
    plan, reasons = None, []
    try:
        plan = make(goal, steps, available, criteria=criteria, gaps=gaps)
    except PlanError as error:
        if scope is None:
            raise
        reasons = list(error.reasons)
    if scope is not None:
        found = plan.criteria if plan else [c for c, _ in map(path_checks.goal_check, criteria if isinstance(criteria, list) else []) if c]
        agreed, lacking = path_checks.agreement(str(goal), scope.includes, scope.excludes, found, scope.vault)
        if reasons or lacking:
            raise PlanError([*reasons, *lacking])
        plan.agreement = agreed
    return plan


def card(goal: Any, steps: Any, available: Iterable[str], running: Plan | None, criteria: Any = None,
         gaps: Any = None, scope: Scope | None = None, learned: Iterable[dict] = ()) -> str:
    """The plan card's text (shown only for a plan that passed its checks; on resume it is built again,
    and a plan that no longer passes says so rather than raising)."""
    try:
        plan = checked(goal, steps, available, criteria, gaps, scope)
    except PlanError as e:
        return "This plan no longer passes its checks: " + "; ".join(e.reasons)
    lines = [f"Start this plan? {plan.goal}", ""]
    if plan.agreement:
        lines += ["Includes: " + "; ".join(plan.agreement["includes"]), "Leaves alone: " + "; ".join(plan.agreement["excludes"]), ""]
    for s in plan.steps.values():
        waits = f" (after {', '.join(s.after)})" if s.after else ""
        lines.append(f"{s.id}. {s.does} [{s.tool}]{waits}. Done when: {s.done_when}")
    if plan.criteria:
        lines += ["", "Goal reached when: " + "; ".join(path_checks.describe(c) for c in plan.criteria)]
    if learned := list(learned):
        lines += ["", "What earlier plans taught, approved by you:", *(f"- {e['line']}" for e in learned)]
    if plan.gaps:  # T7: shown, never filled in silently
        lines += ["", "Not covered by any of Aura's tools:", *(f"- {g['name']}: {g['why']}" for g in plan.gaps),
                  ("Once the plan runs, choose for each: cover it with Python, draft a skill in the Workshop, or "
                   "skip it. Python and the Workshop each ask you again before anything runs or is built.")]
    lines += ["", ("Approving starts the plan. It doesn't approve its actions: every step that writes, runs "
                   "code, searches the web, hands work to the Developer or sends a message still asks you "
                   "first, and once this conversation holds your private data, anything else that leaves "
                   "this Mac asks too.")]
    if running is not None:
        lines.append(f"It replaces the plan still running, \"{running.goal}\" ({running.id}).")
    return "\n".join(lines)


def preview(goal: Any, steps: Any, available: Iterable[str], running: Plan | None,
            criteria: Any = None, gaps: Any = None, scope: Scope | None = None,
            learned: Iterable[dict] = ()) -> dict[str, Any] | None:
    """The plan card's content for the app (T5): the checked plan with its real step IDs, and the plan
    it replaces. None for a plan that doesn't pass its checks (it gets no card)."""
    try:
        plan = checked(goal, steps, available, criteria, gaps, scope)
    except PlanError:
        return None
    return {"goal": plan.goal, "gaps": [{"name": g["name"], "why": g["why"]} for g in plan.gaps],
            "steps": [{"id": s.id, "does": s.does, "tool": s.tool, "after": list(s.after), "done_when": s.done_when,
                       "check": s.check, "check_line": path_checks.describe(s.check)}
                      for s in plan.steps.values()],
            "criteria": [{"check": c, "line": path_checks.describe(c)} for c in plan.criteria],
            **({"agreement": plan.agreement} if plan.agreement else {}), **({"learned": kept} if (kept := list(learned)) else {}),
            "replaces": {"id": running.id, "goal": running.goal} if running is not None else None}


def summary(plan: Plan) -> dict[str, Any]:
    """A running plan for the app's progress line (T5)."""
    return {"id": plan.id, "goal": plan.goal, "done": sum(s.status == DONE for s in plan.steps.values()),
            "total": len(plan.steps), "criteria_passed": plan.criteria_passed, "criteria_total": len(plan.criteria),
            "state": plan.state, "escalated": plan.escalated, "replans": plan.replans,
            "gaps": [{"name": g["name"], "why": g.get("why", ""), "choice": g.get("choice", "")} for g in plan.gaps],
            "steps": [{"id": s.id, "does": s.does, "status": s.status, "check": s.check_status}
                      for s in plan.steps.values()]}


def is_valid(goal: Any, steps: Any, available: Iterable[str], criteria: Any = None, gaps: Any = None,
             scope: Scope | None = None) -> bool:
    try:
        checked(goal, steps, available, criteria, gaps, scope)
    except PlanError:
        return False
    return True


def _this_turn(messages: list[BaseMessage]) -> list[BaseMessage]:
    start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
    return messages[start + 1:]


def _aims_asked(messages: list[BaseMessage]) -> bool:
    """Whether Aura asked what the work is for just before this turn (S4)."""
    before = messages[: len(messages) - len(_this_turn(messages)) - 1]
    return bool(before) and isinstance(before[-1], AIMessage) and "aims" in before[-1].additional_kwargs


def _rejected(m: ToolMessage) -> bool:
    data = m.additional_kwargs
    return data.get("lc_source") == "hitl_interrupt_decision" and data.get("lc_data", {}).get("decision") == "reject"


def _recorded(m: BaseMessage, plan: Plan) -> bool:
    """A plan tool's own result that recorded a change to `plan`: its start, or a finished step."""
    if not isinstance(m, ToolMessage) or m.status == "error":
        return False
    text = str(m.content)
    return ((m.name == "make_plan" and text.startswith(f"{STARTED}\nPlan {plan.id}:"))
            or (m.name == "finish_step" and text.startswith(f"Plan {plan.id}:")))


def evidence(plan: Plan, tool_name: str, messages: list[BaseMessage]) -> str | None:
    """The newest result of `tool_name` for the step being finished: a ToolMessage after the plan's
    last recorded change (so a call made for an earlier step never counts), not an error, not a denied
    card, and not counted by any step before. If that point was summarised away, only this turn's
    results count."""
    start = next((i for i in range(len(messages) - 1, -1, -1) if _recorded(messages[i], plan)), None)
    window = messages[start + 1:] if start is not None else _this_turn(messages)
    claimed = plan.claimed
    for m in reversed(window):
        if (isinstance(m, ToolMessage) and m.name == tool_name and m.status != "error" and not _rejected(m)
                and m.tool_call_id not in claimed):
            return m.tool_call_id
    return None


PYTHON_TOOL = "run_python"  # the only way a `python` check's code runs: its own card, in the sandbox (T11)
# What a passing run counts as when its code reads /vault and the call named no files (unproven, never passed).
EMPTY_VAULT_RUN = ("Not proved: the run named no files, so /vault was empty. Call run_python again with exactly "
                   "this code and files naming what it reads.")


def python_runs(plan: Plan, messages: list[BaseMessage]) -> dict[str, str]:
    """What run_python returned since the plan's last recorded change, by the exact code it ran (the
    newest run of each). A denied card and an error count for nothing. A run from before that point
    proves nothing about the state now, so it isn't here."""
    start = next((i for i in range(len(messages) - 1, -1, -1) if _recorded(messages[i], plan)), None)
    window = messages[start + 1:] if start is not None else _this_turn(messages)
    calls = {c["id"]: c["args"] for m in window if isinstance(m, AIMessage)
             for c in m.tool_calls if c["name"] == PYTHON_TOOL}
    code = {call: str(args.get("code", "")) for call, args in calls.items()}

    def result(call: str) -> str:
        # T3: /vault holds only the files a call names. Code that reads /vault with none named saw an empty
        # folder: if it passed, that proves nothing about the Vault (an "is nothing there?" check would
        # always pass). A failure is still a failure.
        text = _result(window, call)
        if ("/vault" in code[call] and not calls[call].get("files")
                and path_checks.execution_status(str(text).lstrip()) == path_checks.PASSED):
            return EMPTY_VAULT_RUN
        return text

    return {code[m.tool_call_id]: result(m.tool_call_id) for m in window
            if isinstance(m, ToolMessage) and m.name == PYTHON_TOOL and m.status != "error" and not _rejected(m)
            and m.tool_call_id in code}


def goal_results(plan: Plan, vault: Any, runs: dict[str, str]) -> list[path_checks.CheckResult]:
    """The goal's criteria, checked now. A `python` criterion is proved by a run of its code, and a
    run only counts until the plan's next change; so one that passed stays passed until a later run
    of its code says otherwise, instead of falling back to unproven at the next step."""
    results = [path_checks.evaluate(c, "", vault, runs) for c in plan.criteria]
    for i, (check, result) in enumerate(zip(plan.criteria, results, strict=False)):
        before = plan.criteria_results[i] if i < len(plan.criteria_results) else {}
        if (check.get("kind") == "python" and result.status == path_checks.UNPROVEN
                and before.get("status") == path_checks.PASSED and check.get("code") not in runs):
            results[i] = path_checks.CheckResult(path_checks.PASSED)
    return results


def _unproved_python(plan: Plan) -> list[str]:
    """The code of each `python` goal criterion that hasn't passed yet."""
    results = plan.criteria_results + [{}] * (len(plan.criteria) - len(plan.criteria_results))
    return [str(c.get("code", "")) for c, r in zip(plan.criteria, results, strict=False)
            if c.get("kind") == "python" and r.get("status") != path_checks.PASSED]


def _needs_python(plan: Plan) -> bool:
    """Is a `python` check still to be proved? Then run_python stays in view while the plan runs."""
    def live(s: Step) -> bool:
        return s.status in OPEN or (s.status == FAILED and plan.verdict(s)[0] == RETRY)

    return (any(live(s) and s.check.get("kind") == "python" for s in plan.steps.values())
            or (not plan.ended and bool(_unproved_python(plan))))


def _ruling(step: str, text: str) -> Ruling:
    parts = [p.strip() for p in re.split(r"\s*[—–]\s*", text.strip(), maxsplit=2)]
    parts += [""] * (3 - len(parts))
    return Ruling(step, parts[0], parts[1], parts[2])


PLAN_HELD = "This plan is unavailable: a security hold reaches it. Tell the user; don't go on with it."


def progress(plan: Plan, store: PlanStore | None = None) -> str:
    """What the model reads after each change: the steps, then exactly what to do next. `store`: the
    plan's text is about to go to the work running now, so the store is asked first (Security T4f):
    a plan a hold reaches is shown to no model, and the plan is linked into whoever reads it."""
    if store is not None and not store.shown(plan.id):
        return PLAN_HELD
    lines = [f"Plan {plan.id}: {plan.goal}"]
    if plan.agreement:
        lines.append(f"Includes: {'; '.join(plan.agreement['includes'])}. Leave alone: {'; '.join(plan.agreement['excludes'])}.")
    for s in plan.steps.values():
        result = f" — {s.outcome.replace('_', ' ')}: {s.summary}" if s.outcome else ""
        if s.check_status == path_checks.UNPROVEN and s.outcome:
            result += f" (check unproven: {s.check_why})"
        waits = f", after {', '.join(s.after)}" if s.after else ""
        lines.append(f"- {s.id} [{s.status}] {s.does} ({s.tool}{waits}){result}")
    lines += [f"- {r.line()}" for r in plan.rulings]
    if plan.criteria_line:
        lines.append(plan.criteria_line + ".")
    if plan.stopped:
        lines.append("The user stopped this plan. Don't continue it.")
    elif plan.escalated:
        lines.append(f"This plan stopped itself: {plan.escalated}. Don't continue it and don't make a new plan "
                     "yourself. Tell the user which step failed, what was tried and why the plan stopped; they "
                     "can ask for a new plan, change the request, or leave it.")
    elif plan.intent and "routing" in plan.intent and plan.failed_step():
        lines.append("Route failed. Pause here. Ask the user to request a new plan for fresh approval.")
    elif plan.complete:
        lines.append("Every step is done. Tell the user what the plan produced, citing each step's result.")
    elif plan.state == "goal_unmet":
        lines.append("Every step is done, but the goal isn't reached: " + "; ".join(plan.goal_unmet)
                     + ". Tell the user which criteria fail and why, and ask how they want to proceed.")
    elif plan.state == "goal_unproven":
        lines.append("Every step is done, but code couldn't prove the goal: " + "; ".join(plan.goal_unproven)
                     + ". Tell the user what the plan produced and ask them to judge these criteria.")
    elif plan.ended:
        lines.append("Nothing more can run: tell the user which steps were done, which failed and why, and ask "
                     "what they want to do.")
    else:
        if (failed := plan.failed_step()) is not None:  # self-correction (T4): no need to ask the user
            move, _ = plan.verdict(failed)
            if move == RETRY and plan.held_back(failed) is not None:
                pass  # a retry is a start: it waits for the review that is up, and that review's line is below
            elif move == RETRY:
                again = "work it out again" if failed.tool == THINK else f"call {failed.tool} again"
                proof = (f", then {PYTHON_TOOL} with exactly the step's check code" if failed.check.get("kind") == "python" else "")
                lines.append(f"Step {failed.id} failed. Retry it now, without asking the user: {again} "
                             f"with a changed approach{proof}, then finish_step(step=\"{failed.id}\", ruling=\"what changed — "
                             "why — what it costs if wrong\").")
            elif move == REPLAN:
                left = MAX_REPLANS - plan.replans
                lines.append(f"Step {failed.id} failed its retry. Re-plan the rest now, without asking the user: call "
                             "replan(steps=[...], ruling=\"what changed — why — what it costs if wrong\") with new steps "
                             "from the current state to the same goal. Finished steps and the goal's criteria stay; "
                             f"keep every review step not yet given. {left} re-plan(s) left.")
        # The model is told what the goal still needs, not only how many: it wrote a file without the text the
        # agreement named, because nothing repeated it (live, 2026-12-18).
        # In eight replays of the write that missed it, a line of its own got the text in 3 times, the step's own 7.
        results = plan.criteria_results + [{}] * (len(plan.criteria) - len(plan.criteria_results))
        still = [c for c, r in zip(plan.criteria, results, strict=False)
                 if c.get("kind") in ("file_exists", "contains") and r.get("status") != path_checks.PASSED]
        texts = ", ".join(f"with this line in {c['path']}, word for word: “{c['text']}”" for c in still if c["kind"] == "contains")
        writes = bool(texts and (ready := plan.ready()) and ready[0].tool == "write_file")
        if still and not writes:
            lines.append("Still open: " + "; ".join(path_checks.describe(c) for c in still) + ".")
        for code in _unproved_python(plan):  # T11: a goal criterion only its own run can prove
            lines.append(f"A goal criterion needs proof: before the last step is finished, call {PYTHON_TOOL} with "
                         f"exactly this code: {_clip(code, 300)}")
        if plan.open_gaps:  # T7: the user's choice, on the plan's card
            lines.append("Not covered by any tool, waiting for the user's choice on the plan's card: "
                         + "; ".join(f"{g['name']} ({g['why']})" for g in plan.open_gaps)
                         + ". Don't improvise these. Go on with the other steps; when those are done, tell the user "
                           "the plan is waiting for their choice.")
        waiting = [s for s in plan.steps.values() if s.status == "waiting"]
        ready = plan.ready()
        for s in (s for s in plan.steps.values() if s.status == RUNNING and s.uses_tool):
            # e.g. after a Developer step, whose result ended the turn before finish_step (T7)
            lines.append(f"In progress: {s.id}. Once {s.tool} has returned its result, in this turn or an earlier "
                         f"one, call finish_step(step=\"{s.id}\") before going on.")
        for s in (s for s in plan.steps.values() if s.status == RUNNING and s.tool == REVIEW):
            # A review step is running only between its card being dropped with a stopped turn
            # (PlanSteps.dropped) and that card being raised again: a card takes it from pending to
            # waiting in one change, and nothing else starts it. So its status is what remembers the
            # drop, stored with the step, and this line goes when the card is raised or answered.
            lines.append(f"{s.id}: This review step's card was dropped when the turn was stopped. Raise it again "
                         f"before going on: call {REVIEW_TOOL}(step=\"{s.id}\", note=what the user should look at).")
        if waiting:
            lines.append(f"Waiting for the user on {', '.join(s.id for s in waiting)}: ask them, then finish it.")
        if ready and ready[0].tool == REVIEW:
            nxt = ready[0]
            lines.append(f"Next: {nxt.id}, {nxt.does}: a review. Call {REVIEW_TOOL}(step=\"{nxt.id}\", note=what the "
                         "user should look at). Its card shows the results so far, and the user presses Continue "
                         "or Stop. Don't call finish_step for it.")
        elif ready:
            nxt = ready[0]
            how = "work it out yourself" if nxt.tool == "think" else f"call {nxt.tool}" + (f", {texts}" if writes else "")
            if nxt.check.get("kind") == "python":  # T11: the check's code runs only through run_python's own card
                how += f"; then call {PYTHON_TOOL} with exactly the step's check code, so its check can be proved"
            lines.append(f"Next: {nxt.id}, {nxt.does} ({how}; done when: {nxt.done_when}), then "
                         f"finish_step(step=\"{nxt.id}\"). Go on through the steps without asking the user; "
                         "stop only when a card waits for them or a step needs their input.")
    if plan.ended and propose(plan):
        lines.append("What this plan taught waits for the user's approval in the Observer, under Changes. Say so in one line.")
    return "\n".join(lines)


def _result(messages: list[BaseMessage], call_id: str) -> str:
    """The text of the tool result with this call ID."""
    for m in reversed(messages):
        if isinstance(m, ToolMessage) and m.tool_call_id == call_id:
            if isinstance(m.content, str):
                return m.content
            return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in m.content)
    return ""


def plan_tools(store: PlanStore, available: Callable[[], set[str]], vault: Any = None, agreement: bool = False) -> list[BaseTool]:
    """`available`: the tool names Aura has registered now (a step must use one of them). `agreement`: a plan
    needs a whole agreement on success before its card (resolution-design.md, S3)."""

    def running() -> Plan | None:
        active = store.active()
        return active[-1] if active else None

    def none_running() -> str:
        """What a plan tool says with no plan running: if the newest plan stopped itself (T4), why,
        so the model tells the user instead of carrying on."""
        newest = store.newest()
        return progress(newest, store) if newest is not None and newest.escalated else "No plan is running."

    @tool
    def make_plan(goal: str, steps: list[StepIn], state: Annotated[dict, InjectedState],
                  criteria: list[dict] | None = None, gaps: list[dict] | None = None,
                  intent_ticket: str | None = None, includes: list[str] | None = None,
                  excludes: list[str] | None = None) -> str:
        """Plan a large job as steps, when it needs several tool calls that depend on each other (a research
        note from vault notes and web sources; reorganising a folder). Every step needs does, tool and
        done_when. At most 20 steps. The user sees the plan and approves it; each step's tool still asks
        the user as usual. criteria: up to 5 checks that show the goal is reached (file_exists, contains,
        python or judged), checked after every step; the plan is complete only when they hold.
        Each must be false now; a judged one is {"kind": "judged", "says": what the user will look at}.
        includes, excludes: what the work covers and what it leaves alone, at least one short line each.
        gaps: what the goal needs that none of your tools covers, each {"name", "why"}: the user chooses
        what to do about each on the card. Never fill a gap with a step that pretends to cover it."""
        steps = [s.model_dump() if isinstance(s, BaseModel) else s for s in steps]
        messages = state.get("messages", [])
        asked = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
        if asked is not None and sum(c["name"] == "make_plan" for c in asked.tool_calls) > 1:
            return f"{INVALID}: one plan at a time. Send a single make_plan."
        turn = _this_turn(messages)
        invalid = sum(isinstance(m, ToolMessage) and m.name == "make_plan" and str(m.content).startswith(INVALID)
                      for m in turn)
        try:
            plan = checked(goal, steps, available(), criteria, gaps, Scope(includes, excludes, vault) if agreement and not from_recipe(store, intent_ticket) else None)
            plan.asked = int(_aims_asked(messages))
            if store.intent_policy:
                store.intent_policy.bind(plan, intent_ticket)
            if (old := running()) and old.intent and not plan.intent:
                raise PlanError(["Stop the intent-bound plan before replacing it."])
            if store.carded is not None:  # a check that turned true after the cards were drawn starts nothing
                call_id = next((c["id"] for c in asked.tool_calls if c["name"] == "make_plan"), "") if asked else ""
                if call_id not in store.carded:
                    raise PlanError(["the user hasn't seen this plan's card: send the plan again, by itself"])
                store.carded.discard(call_id)
        except PlanError as e:
            if invalid >= MAX_INVALID:  # only invalid plans are counted: a valid one always goes ahead
                return (f"{INVALID}: {invalid} plans were refused this turn, so no more are checked. Tell the "
                        "user what you are trying to do and ask how they want to proceed.")
            left = MAX_INVALID - invalid - 1
            return f"{INVALID}: " + "; ".join(e.reasons) + (f". Correct it and try again ({left} more try this turn)."
                                                            if left else ". Tell the user what you were trying to do.")
        previous = running()
        try:
            created = store.create(plan)  # first: a failure leaves the running plan as it was
        except Exception as e:  # a storage error is reported, never crashes the turn
            log.warning("couldn't start the plan", exc_info=True)
            return f"Not started: Aura couldn't save the plan ({type(e).__name__}). Tell the user."
        if previous is not None:  # the card said this plan replaces it, and the user approved
            try:
                store.change(previous.id, lambda p: p.stop(), words=False)
            except Exception:
                log.warning("couldn't stop the replaced plan %s", previous.id, exc_info=True)
        return f"{STARTED}\n" + progress(created, store)

    @tool
    def plan_status() -> str:
        """The running plan: each step, its status and result, and what to do next."""
        plan = running()
        if plan and plan.intent:
            try:
                store.intent_policy.check_active(plan)
                stale = store.intent_policy.stale(plan)
            except Exception:  # noqa: BLE001 - keep status readable even if the trace or Vault is unavailable
                return "Could not verify this plan. Stop and request a new approval."
            if stale:
                return f"Input changed. Stale steps: {', '.join(sorted(stale))}. Request a new plan.\n" + progress(plan, store)
        return progress(plan, store) if plan is not None else none_running()

    @tool
    def finish_step(step: str, outcome: str, summary: str, state: Annotated[dict, InjectedState],
                    ruling: str = "") -> str:
        """End a step of the running plan. outcome: "done", "done_with_concerns" (say what in summary),
        "needs_input" (summary: the question for the user) or "failed" (summary: why). A tool step is done
        only after its tool returned a result. To retry a failed step once, first call its tool again with a
        changed approach, then finish it with ruling: "what changed — why — what it costs if wrong"."""
        plan = running()
        if plan is None:
            return none_running()
        messages = state.get("messages", [])
        finished = outcome in ("done", "done_with_concerns")

        def proof_in(p: Plan) -> str | None:  # a failed attempt claims its result too, so a retry needs a new one
            s = p.step(step)
            return evidence(p, s.tool, messages) if s.uses_tool and outcome != "needs_input" else None

        def apply(p: Plan) -> None:
            s = p.step(step)
            if s.tool == REVIEW:  # only the user ends a review: Continue passes it, Stop ends the plan
                raise PlanError([f"step {step} is a review: only the user ends it, with Continue on its card (call {REVIEW_TOOL})"])
            if s.status == "failed":  # a retry: allowed once, with a ruling
                if not ruling.strip():
                    raise PlanError([f"step {step} failed; to retry it, pass ruling: \"what changed — why — cost\""])
                p.retry(step, _ruling(step, ruling))
            if s.status == "pending":
                p.start(step)
            if (finished and s.failures and s.check.get("kind") == "python" and result is not None
                    and result.status == path_checks.UNPROVEN):
                raise PlanError([(f"step {step}'s Python check failed before: call {PYTHON_TOOL} with exactly the "
                                  "check's code after the retry, then finish_step again")])
            proof = proof_in(p)
            if proof != proved or (goal is not None and p.criteria_results != plan.criteria_results):
                raise PlanError([f"plan {plan.id} changed while step {step}'s check ran: call finish_step again"])
            p.finish(step, outcome, summary, evidence=proof or False, check=result, criteria=goal,
                     recorded=f"finished as {outcome} by the model",  # for a skill's step: not the model's own words
                     recorded_check=recorded_reason(target.tool, result, returned) if result is not None else "")

        try:
            # The Creative Process (T3): evidence alone isn't proof. The step's check runs in code on
            # its tool's result, before the plan is read for the change, so a slow check never holds it.
            target = plan.step(step)
            proved = proof_in(plan)
            ran = python_runs(plan, messages)  # T11: a python check is proved only by its own run_python call
            returned = _result(messages, proved) if proved else None  # what the step's tool returned, if it did
            result = (path_checks.evaluate(target.check, returned or "", vault, ran)
                      if finished and (proved or not target.uses_tool) else None)
            # T10: after a step that passed its own check, the goal's criteria are checked again.
            goal = (goal_results(plan, vault, ran)
                    if plan.criteria and result is not None and result.status != path_checks.FAILED else None)
            saved = store.change(plan.id, apply)
        except PlanError as e:
            return "Not recorded: " + "; ".join(e.reasons) + "\n" + progress(store.get(plan.id), store)
        except Exception as e:  # a storage error is reported, never crashes the turn
            log.warning("couldn't save step %s of plan %s", step, plan.id, exc_info=True)
            return f"Not recorded: Aura couldn't save the plan ({type(e).__name__}). Tell the user."
        if result is not None:  # recorded once the plan is saved; a failed audit write never unsays the save
            try:
                store.audit.record("path_step_checked", plan=plan.id, step=step, kind=target.check.get("kind"),
                                   status=result.status, why=_clip(recorded_reason(target.tool, result, returned), 300))
                if goal is not None:
                    store.audit.record("path_criteria_checked", plan=plan.id, step=step, total=len(saved.criteria),
                                       passed=saved.criteria_passed, failed=[_clip(u, 160) for u in saved.goal_unmet])
            except Exception:
                log.warning("couldn't audit the check of step %s of plan %s", step, plan.id, exc_info=True)
        _note_self_correction(store, saved, step)
        return progress(saved, store)

    @tool
    def replan(steps: list[StepIn], ruling: str) -> str:
        """Replace the unfinished steps of the running plan, after a step failed its retry. steps: the
        new steps from the current state to the same goal (does, tool, done_when, check, after). ruling:
        "what changed — why — what it costs if wrong". The goal, its criteria and the finished steps
        stay; keep every review step the user hasn't given yet, and put a review that is waiting for
        the user now first in the new steps. The user isn't asked: each step's tool
        still asks as usual. At most two re-plans per plan."""
        plan = running()
        if plan is None:
            return none_running()
        if not ruling.strip():
            return "Not re-planned: pass ruling: \"what changed — why — cost\".\n" + progress(plan, store)
        new = [s.model_dump() if isinstance(s, BaseModel) else s for s in steps]
        try:
            checked_steps = checked(plan.goal, new, available())  # the same checks as make_plan
            saved = store.change(plan.id, lambda p: p.replan(checked_steps, _ruling("re-plan", ruling)))
        except PlanError as e:
            return "Not re-planned: " + "; ".join(e.reasons) + "\n" + progress(store.get(plan.id), store)
        except Exception as e:  # a storage error is reported, never crashes the turn
            log.warning("couldn't save the re-plan of %s", plan.id, exc_info=True)
            return f"Not re-planned: Aura couldn't save the plan ({type(e).__name__}). Tell the user."
        try:
            store.audit.record("path_self_corrected", plan=plan.id, kind=REPLAN, number=saved.replans,
                               steps=len(checked_steps.steps), criteria_passed=saved.criteria_passed)
        except Exception:
            log.warning("couldn't audit the re-plan of %s", plan.id, exc_info=True)
        return f"Re-planned ({saved.replans} of {MAX_REPLANS}).\n" + progress(saved, store)

    @tool
    def review_step(step: str, note: str) -> str:
        """Pause the running plan at a review step: the user sees the results so far and your note (what to
        look at, in one or two lines), then presses Continue or Stop. Only for a step whose tool is "review"."""
        plan = running()
        if plan is None:
            return "No plan is running: the user may have stopped it. Don't continue it."
        s = _review_step(plan, step)
        if s is None:
            return f"Not a review step: {step!r}.\n" + progress(plan, store)
        if s.status == DONE and s.summary == CONTINUED:  # recorded only by the card's answer (PlanSteps.answered)
            return f"{CONTINUED} Go on with the plan.\n" + progress(plan, store)
        return f"Not reviewed: step {step} is {s.status}; only Continue on its card ends a review.\n" + progress(plan, store)

    return [make_plan, plan_status, finish_step, review_step, replan]


# What the audit log keeps of a skill step's result (packet 18: Aura's ruling on packet 17, with the user's
# word). A plan's own status keeps what a step returned, for the user to read. The rows it writes to the audit
# log don't: a skill's result can quote its inputs, which may be private, so a row says what happened in fixed
# words and how long the result was, as the halt record does (middleware.RecursionCircuitBreaker).

def recorded_reason(tool: str | None, checked: path_checks.CheckResult, result: str | None) -> str:
    """A step's check as `path_step_checked` keeps it. For a skill's step: the check's reason without the result
    it quotes, then what became of the call and the result's length. `result` is None where no result is at
    hand. For any other step: the check's reason, as before."""
    if not (tool or "").startswith("skill_"):
        return checked.why
    from aura.skills import outcome_of  # here: aura.skills imports from this package

    kept = f"{outcome_of(result)}, {len(result):,} characters" if result is not None else ""
    return ": ".join(part for part in (checked.plain, kept) if part)


def recorded_summary(step: Step) -> str:
    """A failed step's summary as `path_self_corrected` keeps it. For a skill's step: what was decided when it
    failed (Step.recorded), which never holds the result's text; a step saved before that was kept is recorded
    in fixed words. For any other step: its summary, as before."""
    if not (step.tool or "").startswith("skill_"):
        return step.summary
    return step.recorded or "the step failed"


def _note_self_correction(store: PlanStore, plan: Plan, step_id: str) -> None:
    """One audit entry when a step's failure leads to a retry, a re-plan or the path stopping itself."""
    step = plan.steps.get(step_id)
    if step is None or (step.status != FAILED and not (plan.escalated and step.outcome == "failed")):
        return
    kind, why = (ESCALATE, plan.escalated) if plan.escalated else plan.verdict(step)
    try:
        store.audit.record("path_self_corrected", plan=plan.id, step=step_id, kind=kind, why=_clip(why or recorded_summary(step), 300),
                           attempts=step.attempts, criteria_passed=plan.criteria_passed)
    except Exception:
        log.warning("couldn't audit the self-correction of step %s of plan %s", step_id, plan.id, exc_info=True)


def review_ready(store: PlanStore | None, step: Any) -> bool:
    """Does a review_step call get its card? Only for a review step of the running plan that can be
    reviewed now (ready, already waiting on its card, or running again after its card was dropped with
    a stopped turn). Any other call runs at once and is refused."""
    try:
        if store is None or not (active := store.active()):
            return False
    except Exception:  # if in doubt, the card shows: only its answer can pass a review
        log.warning("couldn't read the running plan for a review card", exc_info=True)
        return True
    plan = active[-1]
    s = _review_step(plan, step)
    return s is not None and (s.status in (RUNNING, WAITING) or s in plan.ready())


def _review_step(plan: Plan, step: Any) -> Step | None:
    """The plan's step named `step`, if it is a review step."""
    s = plan.steps.get(str(step))
    return s if s is not None and s.tool == REVIEW else None


def review_card(store: PlanStore | None, step: Any, note: Any) -> str:
    """The review card's text: every result recorded so far (never the model's claims about steps it
    didn't finish), Aura's note, and what Continue and Stop do. Which step and plan it is shows above
    the card (the step line, as on every card raised during a plan)."""
    try:
        active = store.active() if store is not None else []
    except Exception:  # the card still shows (fail closed): only its answer can pass the review
        log.warning("couldn't read the running plan for a review card", exc_info=True)
        return "Review the plan so far: Aura couldn't read its results. Stop ends the plan."
    if not active:
        return "Review: no plan is running."
    plan = active[-1]
    if store.held(plan.id):  # T4f: a card's text also goes to Slack and to Neo's view of the conversation
        return "Review: this plan is on hold, so its results aren't shown. Stop ends the plan."
    note = str(note or "").strip()
    finished = [x for x in plan.steps.values() if x.outcome and x.id != str(step)]
    lines = ["Results so far:",
             *([f"{x.id}. {x.does}: {x.outcome.replace('_', ' ')}: {x.summary}" for x in finished] or ["(none yet)"])]
    if note:
        lines += ["", f"Aura's note: {note}"]
    lines += ["", ("Continue: Aura goes on with the next steps, and each one still asks you as usual. "
                   "Stop: the plan ends, and the steps left are skipped.")]
    return "\n".join(lines)


def replaced(store: PlanStore | None) -> Plan | None:
    """The running plan, for the card of the plan that would replace it. A plan a hold reaches is named
    by its id only: the card's text goes to Slack and to Neo's view of the conversation as well."""
    active = store.active() if store is not None else []
    if not active:
        return None
    running = active[-1]
    if store.held(running.id):
        running = Plan.from_dict(running.to_dict())
        running.goal = "a plan on hold"
    return running


def stop_plan(store: PlanStore | None, plan_id: str) -> bool:
    """Stop the plan with this id if it is still running (Security T5-3). True if it was."""
    if store is None or not any(plan.id == plan_id for plan in store.active()):
        return False
    for _ in range(3):  # a turn may save the plan at the same moment: read it again and retry
        try:
            store.change(plan_id, lambda p: p.stop(), words=False)
            return True
        except PlanError:
            if not any(plan.id == plan_id for plan in store.active()):
                return False
    raise PlanError([f"plan {plan_id} kept changing and couldn't be stopped"])  # still running: the stop stays uncertain


def stop_running(store: PlanStore | None) -> Plan | None:
    """The user's Stop: the running plan ends and every unfinished step is skipped. None if none runs."""
    def once() -> Plan | None:
        active = store.active() if store is not None else []
        return store.change(active[-1].id, lambda p: p.stop(), words=False) if active else None  # a stop adds no words

    for _ in range(2):  # a turn may save the plan at the same moment: read it again and retry
        try:
            return once()
        except PlanError:
            pass
    return once()


def step_for(plan: Plan, tool_name: str) -> Step | None:
    """The step a call of `tool_name` serves: the step already running or waiting with that tool, or
    else the first ready step that uses it. None: the call isn't part of the plan."""
    for s in plan.steps.values():
        if s.tool == tool_name and s.status in (RUNNING, WAITING):
            return s
    for s in plan.steps.values():  # T4: the call that retries a failed step
        if s.tool == tool_name and _retry_up(plan, s):
            return s
    return next((s for s in plan.ready() if s.tool == tool_name), None)


def _retry_up(plan: Plan, step: Step) -> bool:
    """Can this failed step be retried now? A retry is a start, so one behind a review step that is
    up waits for that review like every later step (`Plan.held_back`)."""
    return step.status == FAILED and plan.verdict(step)[0] == RETRY and plan.held_back(step) is None


class PlanSteps:
    """Links Aura's tool calls and cards to the running plan's steps (docs/orchestration.md T6).

    A step's tool running marks it running; a card for it marks it waiting, and the card carries
    "Step 3 of 5 of the plan …"; Allow sets it running again; Deny fails it, which blocks every step
    that depends on it. Bookkeeping only: it grants nothing, and a refused transition is logged, never
    raised, so a plan can never break a turn or a card.
    """

    def __init__(self, store: PlanStore | None, vault: Any = None):
        self.store = store
        self.vault = vault  # T10: a review's Continue checks the goal's criteria again

    def _running(self, strict: bool = False) -> Plan | None:
        """The running plan. `strict`: an error is raised (security checks fail closed); otherwise it
        is logged and means no plan (bookkeeping only)."""
        try:
            active = self.store.active() if self.store is not None else []
        except Exception:
            if strict:
                raise
            log.warning("couldn't read the running plan", exc_info=True)
            return None
        # T4f: a plan a hold reaches isn't followed. Its steps go on no card and gate no tool, and no
        # tool result is put into it, until the hold is released.
        return active[-1] if active and not self.store.held(active[-1].id) else None

    def intent_problem(self, name: str, args: dict) -> str | None:
        """Last check after HITL, including resumes when Guided Path is disabled."""
        if name in {"plan_status", "make_plan"}:
            return None
        try:
            plan = self._running(strict=True)
            if not plan:
                return None
            if self.store.intent_policy:
                self.store.intent_policy.check_active(plan)
            if not plan.intent:
                return None
            if not self.store.intent_policy:
                return "The intent validator is unavailable."
            if "routing" in plan.intent and plan.failed_step():
                return "Route failed. Request a new plan to compare alternatives."
            if name in {"finish_step", REVIEW_TOOL}:
                step = plan.step(args.get("step"))
            else:
                step = step_for(plan, name)
            if not step or name == "replan":
                return "This action is outside the approved intent. Request a new plan."
            stale = self.store.intent_policy.stale(plan)
            if step.id in stale:
                return f"Input changed. Stale steps: {', '.join(sorted(stale))}. Request a new plan."
            if name not in {"finish_step", REVIEW_TOOL} and plan.intent["files"][step.id] != [args.get("path")]:
                return "The file differs from the approved plan."
            for key in step.after:
                parent = plan.steps[key]
                if parent.status != DONE or (parent.uses_tool and (
                        not parent.evidence or parent.check_status != path_checks.PASSED)):
                    return "A prerequisite still needs evidence."
        except Exception:  # noqa: BLE001 - refuse dispatch on verification or storage failure
            return "Could not verify the approved intent. Stop and request a new plan."
        return None

    def line(self, tool_name: str, args: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """What a card raised for `tool_name` says about the plan, or None outside a plan."""
        if tool_name in STEPLESS or (plan := self._running()) is None:
            return None
        if (step := self._step(plan, tool_name, args)) is None:
            return None
        ids = list(plan.steps)
        return {"plan": plan.id, "goal": plan.goal, "step": step.id, "index": ids.index(step.id) + 1,
                "total": len(ids), "does": step.does}

    @staticmethod
    def _step(plan: Plan, tool_name: str, args: dict[str, Any] | None) -> Step | None:
        """The step a call serves. A review_step call names its step; any other call is matched by tool."""
        if tool_name == REVIEW_TOOL:
            return _review_step(plan, (args or {}).get("step", ""))
        return step_for(plan, tool_name)

    def _apply(self, tool_name: str, change: Callable[[Plan, Step], Any], args: dict[str, Any] | None = None) -> None:
        if tool_name in STEPLESS or (plan := self._running()) is None:
            return
        if (step := self._step(plan, tool_name, args)) is None:
            return
        try:
            self.store.change(plan.id, lambda p: change(p, p.steps[step.id]))
        except Exception:  # bookkeeping never breaks a tool call or a card
            log.warning("plan %s: couldn't record %s for step %s", plan.id, tool_name, step.id, exc_info=True)

    def running(self) -> bool:
        """Is a plan running? Fails closed for R2: if the plans can't be read, the answer is yes."""
        try:
            return self._running(strict=True) is not None
        except Exception:
            log.warning("couldn't read the running plan: treating one as running", exc_info=True)
            return True

    def tainted_by(self) -> str | None:
        """The private read the running plan made, in any conversation, or None. Fails closed."""
        try:
            plan = self._running(strict=True)
            return self._private_by(plan) if plan is not None else None
        except Exception:
            log.warning("couldn't read the running plan: treating it as tainted", exc_info=True)
            return "an unreadable plan"

    PRIVATE = "plan_mark"  # state.sqlite record kind: the private read behind a plan, by plan id

    def _private_by(self, plan: Plan) -> str | None:
        found = self.store.state.record(self.PRIVATE, plan.id)
        return str(found[1].get("by", "private data")) if found else plan.tainted_by or None

    def private_source(self, text: str | None = None) -> str | None:
        """The private read behind a plan whose progress `text` shows (it names the plan; None: the plan up
        now), or None. A step's summary can quote what was read. Raises if the plans can't be read."""
        if self.store is None:
            return None
        up, newest = self._running(strict=True), self.store.newest()  # a plan that stopped itself is shown too
        shown = [up or newest] if text is None else [p for p in (up, newest) if p is not None and p.id in text]
        return next((by for p in shown if p is not None and (by := self._private_by(p))), None)

    def copied_from(self, name: str) -> str | None:
        """The private read behind the plan whose Markdown copy is the file `name`, or None. A copy of a plan
        that is no longer kept counts as private. Raises if the plans can't be read."""
        for plan in self.store.all() if self.store is not None else []:
            path = self.store.copy_path(plan)
            if path is not None and path.name.casefold() == name.casefold():
                return self._private_by(plan)
        return "a plan with no record"

    def writes(self, tool_name: str, result: str | None = None) -> bool:
        """Can this call write what the conversation knows into the running plan? make_plan is asked about
        its `result`, which names the plan it made. Raises if the plans can't be read."""
        plan = self._running(strict=True)
        if plan is None:
            return False
        if tool_name == "make_plan":
            return result is not None and plan.id in result
        return tool_name in WRITERS or step_for(plan, tool_name) is not None

    def mark_private(self, by: str) -> None:
        """The running plan now holds private data, so any conversation shown it takes on this mark
        (private_source). Raises if that can't be saved. A record of its own: saving the plan can be
        refused (another save came first, an approval expired), and the mark must not be."""
        plan = self._running(strict=True)
        if plan is None or self._private_by(plan):
            return
        self.store.state.put_record(self.PRIVATE, plan.id, "private", {"by": by})

        def change(p: Plan) -> None:
            p.tainted_by = p.tainted_by or by
        try:
            self.store.change(plan.id, change)  # for the plan's copy, which the user can read
        except Exception:
            log.warning("couldn't note the private read %s in the plan's copy", by, exc_info=True)

    def advance(self, tool_name: str, call_id: str, result: str, errored: bool = False) -> str | None:
        """A tool returned while a plan runs: code moves the plan on, so no step waits for the model
        to remember finish_step (guided-path-design.md). The step this call serves is checked on the
        result at once: passed (or unproven), it is done; failed, it fails and the retry, re-plan and
        stop rules apply (T4). Calling a failed step's tool again is its retry. A tool that errors
        STEP_ERRORS times fails its step. Returns what to add to the tool's result (what happened and
        what comes next), or None when the call isn't a step's. Never raises."""
        try:
            if tool_name in STEPLESS or tool_name == REVIEW_TOOL or (plan := self._running()) is None:
                return None
            step = step_for(plan, tool_name)
            if step is None:
                return None
            if step.check.get("kind") == "python" and not errored:  # only its own run_python call proves it (T11)
                return reminder(f"{tool_name} returned for step {step.id}. Its check is Python: call {PYTHON_TOOL} with exactly "
                                f"the step's check code, then finish_step(step=\"{step.id}\", outcome=\"done\", summary=...).")
            # The step's summary is quoted in Aura's own notes later: a marker in the tool's output is defused here too.
            head = _clip(" ".join(guard_reminders(str(result)).split()), 200)
            checked = None if errored else path_checks.evaluate(step.check, str(result), self.vault, {})
            goal = (goal_results(plan, self.vault, {}) if checked is not None and plan.criteria
                    and checked.status != path_checks.FAILED else None)

            def change(p: Plan) -> None:
                s = p.steps[step.id]
                if s.status == FAILED:  # the call is the retry (T4): no ruling to ask the model for
                    p.retry(s.id, Ruling(s.id, f"called {tool_name} again", "the attempt before failed", "one more call"))
                if s.status == "pending":
                    p.start(s.id)
                if s.status == WAITING:
                    p.resume(s.id)
                if errored:
                    s.errors += 1
                    if s.errors >= STEP_ERRORS:
                        p.finish(s.id, "failed", f"{tool_name} failed {s.errors} times: {head}",
                                 recorded=f"{tool_name} failed {s.errors} times: error")
                    return
                p.finish(s.id, "done", head, evidence=call_id, check=checked, criteria=goal,
                         recorded_check=recorded_reason(tool_name, checked, str(result)) if checked is not None else "")

            saved = self.store.change(plan.id, change)
            after = saved.steps.get(step.id)
            if checked is not None:
                self.store.audit.record("path_step_checked", plan=plan.id, step=step.id, kind=step.check.get("kind"),
                                        status=checked.status, why=_clip(recorded_reason(tool_name, checked, str(result)), 300),
                                        by="code")
                if goal is not None:
                    self.store.audit.record("path_criteria_checked", plan=plan.id, step=step.id, total=len(saved.criteria),
                                            passed=saved.criteria_passed, failed=[_clip(u, 160) for u in saved.goal_unmet])
            _note_self_correction(self.store, saved, step.id)
            if after is not None and after.status == DONE:
                said = f"Step {step.id} is done" + (f" (its check: {checked.status})" if checked is not None else "")
            elif after is not None and after.status == FAILED or saved.escalated:
                said = f"Step {step.id} failed its check: {after.summary if after is not None else ''}"
            else:
                said = f"{tool_name} returned an error for step {step.id} ({after.errors if after else 0} of {STEP_ERRORS} before the step fails)"
            return reminder(f"{said}. finish_step isn't needed for it.\n" + progress(saved, self.store))
        except Exception:  # the plan's bookkeeping never breaks a tool call
            log.warning("couldn't advance the plan after %s", tool_name, exc_info=True)
            return None

    def started(self, tool_name: str) -> None:
        """The tool is about to run: its step is running. A review step never starts this way: only
        its card's answer moves it."""
        if tool_name == REVIEW_TOOL:
            return
        self._apply(tool_name, lambda p, s: p.start(s.id) if s.status == "pending" else None)

    def carded(self, tool_name: str, args: dict[str, Any] | None = None) -> None:
        """A card waits for the user: its step is waiting."""
        def change(p: Plan, s: Step) -> None:
            if s.status == "pending":
                p.start(s.id)
            if s.status == RUNNING:
                p.wait(s.id)
        self._apply(tool_name, change, args)

    def dropped(self, tool_name: str, args: dict[str, Any] | None = None) -> None:
        """The card went with its stopped turn, unanswered: its step no longer waits for anybody. It
        is running again, as a step is whose tool a stop cut short, so the next turn takes it up. A
        review step is running only this way, and the progress text then says to raise its card
        again (`progress`): it still ends done only through that card's Continue (`answered`)."""
        self._apply(tool_name, lambda p, s: p.resume(s.id) if s.status == WAITING else None, args)

    @staticmethod
    def _at_card(plan: Plan, tool_name: str, args: dict[str, Any] | None, running: bool) -> Step | None:
        """The step that was at a card raised for `tool_name`, or None. The one waiting with that
        tool, before any other: `step_for` takes the first that is running or waiting, which can be
        an earlier step a stop cut short. `running`: the tool raised the card itself as it ran, so
        its step is the running one. Failing those, the failed step the call would have retried: a
        card leaves such a step failed (`carded`), as `answered` knows for a Deny."""
        if tool_name == REVIEW_TOOL:
            s = _review_step(plan, (args or {}).get("step", ""))
            return s if s is not None and s.status == WAITING else None
        at = RUNNING if running else WAITING
        here = next((s for s in plan.steps.values() if s.tool == tool_name and s.status == at), None)
        if here is not None:
            return here
        s = step_for(plan, tool_name)
        return s if s is not None and s.status == FAILED else None

    def voided(self, tool_name: str, note: str, args: dict[str, Any] | None = None, running: bool = False) -> None:
        """A security hold voided the card the step waited at: the step ends failed with the hold's
        `note`, and the plan stops itself and asks (`Plan.fail_held`; Aura's ruling, 2026-12-26). A
        review step too: nothing but its card's Continue ends one, and that card is gone. A failed
        step whose retry raised the card as well: it would be offered its retry again. `running`:
        the card was raised by the step's own tool as it ran (a Developer's changes), so the step
        is running and not waiting (`_at_card`).

        Unlike the other changes here, this one is made to a plan a hold reaches as well: such a
        plan is the one this is most often for, and it would be found still waiting once the hold
        was lifted. Like a Stop, it puts none of the conversation's words into the plan (the note
        is Aura's own), so nobody is linked into the plan for it. Never raises."""
        if tool_name in STEPLESS or self.store is None:
            return
        try:
            active = self.store.active()
            step = self._at_card(active[-1], tool_name, args, running) if active else None
            if step is None:
                return
            was = step.status  # read again inside the change: only the step found at the card is failed
            self.store.change(active[-1].id, lambda p: p.fail_held(step.id, note) if p.steps[step.id].status == was else None,
                              words=False)
        except Exception:  # bookkeeping never breaks the closing of a card
            log.warning("couldn't fail the plan's step for %s, whose card a hold voided", tool_name, exc_info=True)

    def _stop_for_review(self, args: dict[str, Any] | None) -> bool:
        """Stop on a review card: the plan that holds the review the card names ends (packet 26).

        The newest active plan, on hold or not: a held plan's card says "Stop ends the plan", and a held plan is
        not the running one, so its Stop did nothing (Aura, and the code review). Only if that plan has the
        review step the card names: with no step to tie the card to a plan, a Stop would end whichever plan was
        running. By id, with `stop_plan`: a Stop adds no words to the plan, so it links nobody into it, and it
        is tried again if a turn saves the plan at the same moment. Never raises: a card is being answered.
        False: the Stop couldn't be saved, or the plans couldn't be read to find the card's, so a plan may still
        be open that the person stopped. `answered` passes that on, to be said."""
        plan = None
        try:
            active = self.store.active() if self.store is not None else []
            plan = active[-1] if active else None
            if plan is not None and _review_step(plan, (args or {}).get("step", "")) is not None:
                stop_plan(self.store, plan.id)
            return True
        except Exception:
            log.warning("couldn't record the Stop on a review card", exc_info=True)
        # A save writes the stopped plan first and its audit rows after: where those failed the Stop is in.
        # So the plans are read again, and "not saved" is said only of a plan still open, or one that can't be read.
        try:
            return plan is not None and all(p.id != plan.id for p in self.store.active())
        except Exception:  # noqa: BLE001
            return False  # whatever kept the plans from being read: the Stop isn't known to be in

    def answered(self, tool_name: str, allowed: bool, args: dict[str, Any] | None = None) -> str | None:
        """The user answered the card: Allow, the step runs; Deny, the step fails. On a review card,
        Continue (Allow) ends the review step done, and Stop (Deny) stops the whole plan. Returns what the
        person has to be told about their answer, or None: today only that a Stop couldn't be saved."""
        review = tool_name == REVIEW_TOOL
        running = self._running() if review and allowed else None
        goal = (goal_results(running, self.vault, {})
                if running is not None and running.criteria and self.vault is not None else None)

        if review and not allowed:  # Stop wins, whatever else the card held or answered first
            return None if self._stop_for_review(args) else STOP_NOT_SAVED

        def change(p: Plan, s: Step) -> None:
            if s.status == FAILED and not allowed:  # Deny on the card a retry raised: an answer too (T4)
                p.deny(s.id, f"You denied {tool_name} on its card.")
                return
            if s.status != WAITING:
                return
            if review:
                p.finish(s.id, "done", CONTINUED, criteria=goal)
            elif allowed:
                p.resume(s.id)
            else:  # a Deny is an answer: the step isn't retried, and the path stops and asks (T4)
                p.deny(s.id, f"You denied {tool_name} on its card.")
        self._apply(tool_name, change, args)


REMINDER = "system-reminder"  # how Aura's own text is marked when it follows a tool's output


def reminder(text: str) -> str:
    """Aura's own note to the model, marked as such. It follows a tool's output, which is untrusted:
    the marker says which part is Aura speaking (`guard_reminders` keeps tool output from faking it)."""
    return f"<{REMINDER}>\n{text}\n</{REMINDER}>"


def guard_reminders(tool_output: str) -> str:
    """Tool output with any reminder marker of its own defused, so a file or a page can't pass text
    off as Aura's (R5)."""
    return re.sub(rf"(?i)<(/?){REMINDER}", r"<\1" + REMINDER.replace("-", "_") + "-in-tool-output", tool_output)


def _current(plan: Plan) -> list[Step]:
    """The steps that can run now: running, waiting, ready, or failed with a retry left. A step
    behind a review step that is up isn't among them until the review is passed (`Plan.held_back`)."""
    return [s for s in plan.steps.values() if s.status in (RUNNING, WAITING) or _retry_up(plan, s)] + plan.ready()


def focus(store: PlanStore | None) -> set[str] | None:
    """The tools of the running plan's current steps, with the plan's own. None: no plan runs.
    Nothing is hidden by it (the tool list stays as the turn chose it, so the model's prompt prefix
    stays the same from step to step); `off_path` uses it to tell a step's call from a detour."""
    try:
        active = store.active() if store is not None else []
    except Exception:
        log.warning("couldn't read the running plan for its tools", exc_info=True)
        return None
    if not active or not isinstance(active[-1], Plan) or store.held(active[-1].id):  # T4f: a held plan gates nothing
        return None
    plan = active[-1]
    tools = {REVIEW_TOOL if s.tool == REVIEW else s.tool for s in _current(plan)} - {THINK}
    correcting = {"replan"} if any(s.status == FAILED and plan.verdict(s)[0] == REPLAN for s in plan.steps.values()) else set()
    proving = {PYTHON_TOOL} if _needs_python(plan) else set()
    return {"plan_status", "finish_step"} | tools | correcting | proving


def off_path(store: PlanStore | None, tool_name: str) -> str | None:
    """Why a call is refused while a plan runs, or None to let it through (guided-path-design.md, as
    revised after Anthropic's agent guidance: the tool list is never swapped, and code gates only what
    it can name).

    - The plan waits on the user (a review, a gap, a question) or nothing can run: no gate at all.
    - The tool of a step whose turn hasn't come: refused, with the step that is up. Order is what the
      user approved on the plan card.
    - Any other tool: let through, and counted against the step that is up. After STEP_DETOURS such
      calls the step fails with "no progress", so curiosity is allowed but a loop is not.
    - Never against a review step: only its card's answer ends one. A review failed this way was no
      longer up, so every later step it held back could start with the review never passed
      (`Plan.held_back`). The call is counted against the first other step that is up, if there is one."""
    current = focus(store)
    if current is None or tool_name in current or tool_name in STEPLESS:
        return None
    try:
        plan = store.active()[-1]
        up = _current(plan)
        if not up:  # waiting on the user: Aura is free to help with anything else meanwhile
            return None
        now = up[0]
        # A step whose turn hasn't come: one not started yet, or a failed one whose retry waits for a review.
        later = next((s for s in plan.steps.values() if s.tool == tool_name and (
            s.status in ("pending", "blocked") or (s.status == FAILED and plan.held_back(s) is not None))), None)
        if later is not None and not store.shown(plan.id):  # T4f: the step's words go to no one the plan can't be shown to
            return "The running plan has another step up now. Call plan_status."
        if later is not None:
            call = REVIEW_TOOL if now.tool == REVIEW else now.tool  # a review step's own call is review_step
            return (f"{tool_name} belongs to step {later.id} of the plan, which comes after {now.id}. The step up now is "
                    f"{now.id}: {now.does}" + ("" if now.tool == THINK else f" (call {call})") + ".")

        counted = next((s for s in up if s.tool != REVIEW), None)
        if counted is None:  # only a review is up: the plan waits for the person, and nothing is counted
            return None
        now = counted

        def detour(p: Plan) -> None:
            s = p.steps[now.id]
            if s.tool == REVIEW:  # the plan changed meanwhile: a review is never counted against
                return
            s.detours += 1
            if s.detours > STEP_DETOURS and s.status in (RUNNING, WAITING, "pending"):
                if s.status == "pending":
                    p.start(s.id)
                stuck = f"no progress: {s.detours} calls that weren't {s.tool}"  # Aura's own words: no result in them
                p.finish(s.id, "failed", stuck, recorded=stuck)
            elif s.detours > 2 * STEP_DETOURS and s.status == FAILED:  # its retry was offered and not taken
                p.escalate(f"step {s.id} made no progress: {s.detours} calls that weren't {s.tool}")

        saved = store.change(plan.id, detour)
        if saved.steps[now.id].status == FAILED or saved.escalated:
            _note_self_correction(store, saved, now.id)
            return (f"Step {now.id} made no progress: {STEP_DETOURS} calls went to other tools. "
                    + progress(saved, store))
    except Exception:  # the plan's bookkeeping never breaks a tool call
        log.warning("couldn't place %s against the running plan", tool_name, exc_info=True)
    return None


def steps_in_use(store: PlanStore | None) -> set[str]:
    """The running plan's own tools and its steps' tools: shown to the model every turn it runs."""
    if store is None or not (active := store.active()):
        return set()
    plan = active[-1]
    # PlanStore normally returns only Plan instances. Keep tool admission resilient when a
    # caller supplies a transitional or test double while the task is still considered active.
    if not isinstance(plan, Plan):
        return {"plan_status", "finish_step"}
    can_run = {s.tool for s in plan.steps.values()
               if s.status in OPEN or (s.status == FAILED and plan.verdict(s)[0] == RETRY)}
    correcting = {"replan"} if any(s.status == FAILED and plan.verdict(s)[0] == REPLAN for s in plan.steps.values()) else set()
    proving = {PYTHON_TOOL} if _needs_python(plan) else set()
    return {"plan_status", "finish_step"} | correcting | proving | {REVIEW_TOOL if t == REVIEW else t for t in can_run} - {THINK}
