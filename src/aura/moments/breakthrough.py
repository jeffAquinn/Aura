"""Assess only the predicted criterion. No inference of causality or authority to save."""

from typing import Literal

from aura.moments.evidence import Check, Prediction

Verdict = Literal["verified", "disproven", "inconclusive"]


def evaluate(prediction: Prediction, before: tuple[Check, ...], after: tuple[Check, ...]) -> Verdict:
    # The observer must send complete consecutive observations for the same plan.
    # A report, a human judgment or a successful invocation is not a goal-state check.
    if prediction.previous_approach.strip() == prediction.next_approach.strip():
        return "inconclusive"
    if not prediction.pivot_ref.strip() or not prediction.target.strip():
        return "inconclusive"
    references = set()
    for checks, revision in ((before, prediction.revision), (after, prediction.revision + 1)):
        for check in checks:
            if (
                check.revision != revision
                or check.plan_id != prediction.plan_id
                or check.conditions != prediction.conditions
                or not check.reference.strip()
                or check.reference in references
                or check.kind not in {"file_exists", "contains", "python"}
            ):
                return "inconclusive"
            references.add(check.reference)
    old = {c.criterion: c for c in before}
    new = {c.criterion: c for c in after}
    if len(old) != len(before) or len(new) != len(after) or old.keys() != new.keys():
        return "inconclusive"
    if any(old[key].kind != new[key].kind for key in old):
        return "inconclusive"
    target = prediction.target
    if target not in old or old[target].status != "failed":
        return "inconclusive"
    required = prediction.essential | {target} | {key for key in old if old[key].status == "passed"}
    if not required <= new.keys() or any(new[key].status == "unproven" for key in required):
        return "inconclusive"
    return "verified" if all(new[key].status == "passed" for key in required) else "disproven"


class PlanObserver:
    """A replan changes the tool, keeps the failed check and predicts its success before execution."""

    def __init__(self, mask):
        self.mask = mask
        self.pending = {}

    def observe(self, old, new, now):
        from aura import path_checks
        from aura.moments.models import Moment
        from aura.plans import DONE, FAILED, PENDING, RUNNING, WAITING

        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        key = new.id
        if (
            old.id != key
            or old.version + 1 != new.version
            or new.stopped
            or new.escalated
            or new.tainted_by
            or old.criteria != new.criteria
            or old.goal != new.goal
            or old.intent != new.intent
        ):
            self.pending.pop(key, None)
            return
        if new.replans != old.replans:
            self.pending.pop(key, None)
            blocked = [
                s
                for s in old.steps.values()
                if s.status == FAILED
                and s.check_status == "failed"
                and s.evidence
                and s.check.get("kind") in ("contains", "file_exists", "python")
            ]
            if len(blocked) != 1 or not new.rulings or len(new.rulings) <= len(old.rulings):
                return
            prior = blocked[0]
            matches = [
                s
                for s in new.steps.values()
                if s.id not in old.steps
                and s.tool != prior.tool
                and s.uses_tool
                and s.check == prior.check
                and not s.evidence
            ]
            if len(matches) != 1 or not new.rulings[-1].what.strip():
                return
            step = matches[0]
            if len(self.pending) >= 32:
                del self.pending[next(iter(self.pending))]
            self.pending[key] = (
                now + 900,
                new.version,
                prior.tool,
                prior.id,
                prior.evidence,
                step.id,
                step.tool,
                step.check.copy(),
                new.rulings[-1].what,
                new.replans,
            )
            return
        if key not in self.pending:
            return
        _, version, tool, failed_id, evidence, target, replacement, check, pivot, replans = self.pending[key]
        step = new.steps.get(target)
        if not step or new.replans != replans or step.check != check or step.tool != replacement:
            self.pending.pop(key)
            return
        if step.status not in (FAILED, DONE):
            return
        self.pending.pop(key)
        if (
            old.steps[step.id].status not in (PENDING, RUNNING, WAITING)
            or step.status != DONE
            or step.check_status != "passed"
            or not step.evidence
            or step.evidence == evidence
            or step.evidence in old.claimed
            or len(new.criteria_results) != len(new.criteria)
            or (new.criteria and len(new.progress) != len(old.progress) + 1)
            or any(r.get("status") != "passed" for r in new.criteria_results)
        ):
            return

        def clean(text):
            return " ".join(self.mask(text).split())[:800]

        description = clean(path_checks.describe(step.check))
        return Moment(
            kind="breakthrough",
            source="plan",
            actor="aura",
            validation="verified",
            previous_state=clean(f"{tool} failed the check — {description}"),
            proposed_change=clean(
                f"{pivot} · {step.tool} passed the same check. {len(new.criteria)} goal criteria passed."
            ),
            evidence_refs=(
                f"Plan {key}",
                f"Before {failed_id} · {evidence}",
                f"Prediction at revision {version} · {description}",
                f"After {step.id} · {step.evidence} · revision {new.version}",
            ),
        )
