"""Decisions and accounting for one supervised fixed-price engagement at a time."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from aura.agency.qualification import qualified

# Reference channels are educational only. The ordering is a preference, never authority.
CHANNELS = {
    "HackerOne": "reference",
    "Bugcrowd": "reference",
    "Upwork": "first pilot",
    "Direct": "first pilot",
    "Fiverr": "secondary",
    "Algora": "secondary",
    "Gitpay": "secondary",
    "Opire": "selective",
    "Toptal": "later",
    "Testlio": "optional",
    "Test IO": "optional",
    "BetaTesting": "optional",
}
PRINCIPLES = {
    "integrity": "Validate the full input before persisting changes. Test that rejected input leaves storage unchanged.",
    "ownership": "Check ownership and least privilege at the operation. Test both a permitted and a denied request.",
    "retry": "Make retries idempotent. Verify that a repeated event produces one committed outcome.",
    "concurrency": "Reserve shared capacity atomically. Verify that simultaneous requests cannot exceed it.",
    "bounds": "State the valid interval explicitly. Test the boundary and the nearest excluded value.",
}
LIMITS = (
    "Authorized nonproduction work only. No discovery, production access, secrets, "
    "external dispatch, submission or payment. Operator reviews every commitment."
)
Money = Annotated[int, Field(ge=0, le=10**10)]
Minutes = Annotated[int, Field(ge=0, le=525600)]
Evidence = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Costs(Record):
    fees: Money
    compute: Money
    overhead: Money
    other: Money
    engineering: Minutes
    review: Minutes
    unsuccessful: Minutes
    maintenance: Minutes
    oversight: Minutes

    def metrics(self, received, refunds=0):
        cost = self.fees + self.compute + self.overhead + self.other
        minutes = (
            self.engineering
            + self.review
            + self.unsuccessful
            + self.maintenance
            + self.oversight
        )
        if not minutes or not self.oversight:
            raise ValueError("Account for human oversight and all effort")
        profit = received - refunds - cost
        return {
            "net_cents": profit,
            "cost_cents": cost,
            "minutes": minutes,
            "hourly_cents": profit * 60 // minutes,
            "oversight_minutes": self.oversight,
            "maintenance_minutes": self.maintenance,
        }


class Offer(Record):
    channel: str
    environment: Literal["owned", "synthetic", "authorized-sandbox"]
    work: Literal["known-fix", "regression-test", "defensive-review"]
    domain: Literal[
        "inventory", "scheduling", "documents", "accounting", "messaging", "education"
    ]
    principle: Literal["integrity", "ownership", "retry", "concurrency", "bounds"]
    authorized: bool
    retention_allowed: bool
    funded_fixed_price: bool
    price: Money
    estimated: Costs
    scope_sha256: Evidence
    # Direct work has no marketplace holding the money or the terms, so the operator attests to both.
    written_agreement: bool = False
    funds_held: bool = False

    def card(self):
        if self.channel not in CHANNELS or CHANNELS[self.channel] == "reference":
            raise ValueError("Incompatible channel for paid work")
        if (
            not self.authorized
            or not self.retention_allowed
            or not self.funded_fixed_price
            or not self.price
        ):
            raise ValueError("Incompatible scope, funding or retention permissions")
        if self.channel == "Direct" and not (self.written_agreement and self.funds_held):
            raise ValueError(
                "Direct work needs a written agreement and the full price set aside first"
            )
        metrics = self.estimated.metrics(self.price)
        return {
            "boundary_limits": LIMITS,
            "channel_priority": CHANNELS[self.channel],
            "scope": self.model_dump(),
            "defensive_analysis": PRINCIPLES[self.principle],
            "estimated": metrics,
            "eligible_margin": metrics["net_cents"] > 0,
        }


class Review(Record):
    integrity_checked: bool
    authorization_checked: bool
    resilience_checked: bool
    evidence_sha256: Evidence
    change: Literal[
        "validate-before-write",
        "check-owner",
        "deduplicate",
        "atomic-reservation",
        "enforce-boundary",
    ]


CHANGES = {
    "integrity": "validate-before-write",
    "ownership": "check-owner",
    "retry": "deduplicate",
    "concurrency": "atomic-reservation",
    "bounds": "enforce-boundary",
}


class Fit(Record):
    """That a job's tests can run in Aura's sandbox at all. Digests and counts, never test names."""

    tree_sha256: Evidence
    report_sha256: Evidence
    command_sha256: Evidence
    tests: int
    failing: int


def fit(report, tree, command_sha256, clean=True):
    """`clean`: the command exited with 0. Refuses here what `prove` would refuse after the commitment."""
    digest, tests = report
    # A project that can't load (a missing package) still reports an error, which reads as a failed test.
    if not any(tests.values()):
        raise ValueError(
            "No test passed: the project may need a package the sandbox doesn't have"
        )
    if None in tests.values():
        raise ValueError(
            "Some tests are skipped, and prove needs every test to pass: leave them out in the command"
        )
    if not clean and False not in tests.values():
        raise ValueError(
            "The command failed though no test did: prove needs it to exit cleanly"
        )
    return Fit(
        tree_sha256=tree,
        report_sha256=digest,
        command_sha256=command_sha256,
        tests=len(tests),
        failing=sum(passed is False for passed in tests.values()),
    )


class Proof(Record):
    """Derived from two test reports. Holds digests and counts, never test names."""

    before_sha256: Evidence
    after_sha256: Evidence
    before_tree_sha256: Evidence
    after_tree_sha256: Evidence
    command_sha256: Evidence
    tests: int
    fixed: int
    added: int


def prove(before, after, trees, command_sha256):
    """Each side is (report digest, {test id: True, False or None for skipped}). Nobody types the verdict."""
    (old_digest, old), (new_digest, new) = before, after
    if trees[0] == trees[1]:
        raise ValueError("Both runs used the same code")
    if not old or not new or old_digest == new_digest:
        raise ValueError("Two different, non-empty test reports are required")
    if any(passed is not True for passed in new.values()):
        raise ValueError("The after report has a test that did not pass")
    if set(old) - set(new):
        raise ValueError("A test in the before report is missing afterwards")
    # A test skipped before proves nothing: only one that ran and failed counts as fixed.
    fixed = sum(passed is False for passed in old.values())
    if not fixed:
        raise ValueError("No test failed before the change: no demonstrated fix")
    return Proof(
        before_sha256=old_digest,
        after_sha256=new_digest,
        before_tree_sha256=trees[0],
        after_tree_sha256=trees[1],
        command_sha256=command_sha256,
        tests=len(new),
        fixed=fixed,
        added=len(new) - len(old),
    )


class Outcome(Record):
    result: Literal["accepted", "failed", "cancelled"]
    received: Money
    refunds: Money
    actual: Costs
    evidence_sha256: Evidence
    allow_reuse: bool


def start(state, offer, route, approval):
    card = offer.card()
    if (
        state["active"]
        or not card["eligible_margin"]
        or not qualified(state["runs"], route)
    ):
        raise ValueError("Hold: active pilot, nonpositive margin or incomplete Phase A")
    if offer.environment == "synthetic":
        raise ValueError("Synthetic exercises cannot enter Revenue")
    if any(r["scope_sha256"] == offer.scope_sha256 for r in state["Resolution"]):
        raise ValueError("Scope already closed")
    checked = state.get("fits", {}).get(offer.scope_sha256)
    if not checked:
        raise ValueError("No sandbox check recorded for this scope: run check first")
    card["sandbox_check"] = Fit.model_validate(checked).model_dump()
    card["phase_a_attempts"] = {
        role: next(r["id"] for r in reversed(state["runs"]) if r["role"] == role)
        for role in ("Aura", "Neo", "Trinity")
    }
    card["approved_lesson"] = state["Knowledge"].get(offer.principle)
    if not approval(card):
        raise ValueError("Scope and commitment require human approval")
    state["fit"] = state["fits"].pop(offer.scope_sha256)  # kept with the job, into its Resolution
    state["active"] = offer.model_dump()
    state["attempts"] = card["phase_a_attempts"]
    state["review"] = None
    state["proof"] = None
    return {"status": "Revenue", "card": card}


def review(state, scope, checks, route, approval):
    active = state["active"]
    if (
        not active
        or active["scope_sha256"] != scope
        or not qualified(state["runs"], route)
    ):
        raise ValueError("Inactive scope or qualification expired")
    if not (
        checks.integrity_checked
        and checks.authorization_checked
        and checks.resilience_checked
        and checks.change == CHANGES[active["principle"]]
    ):
        raise ValueError("Missing or unrelated defensive evidence")
    recorded = state.get("proof")
    if not recorded or recorded["scope_sha256"] != scope:
        raise ValueError("No sandbox runs recorded for this scope: run prove first")
    proof = Proof.model_validate(
        {k: v for k, v in recorded.items() if k != "scope_sha256"}
    )
    if any(
        r["evidence_sha256"] == checks.evidence_sha256
        or (tests := (r["checks"] or {}).get("tests", {})).get("after_sha256")
        == proof.after_sha256
        or tests.get("after_tree_sha256") == proof.after_tree_sha256
        for r in state["Resolution"]
    ):
        raise ValueError("Evidence already used")
    card = {
        "scope": active,
        "checks": checks.model_dump(),
        "tests": proof.model_dump(),
        "decision": "Review this exact deliverable for manual submission",
    }
    if not approval(card):
        raise ValueError("Submission review denied")
    state["review"] = checks.model_dump() | {"tests": proof.model_dump()}
    return {"status": "Reviewed", "submitted": False, "tests": proof.model_dump()}


def finish(state, scope, outcome, approval):
    if not state["active"] or state["active"]["scope_sha256"] != scope:
        raise ValueError("Wrong or inactive scope")
    offer = Offer.model_validate(state["active"])
    if outcome.received > offer.price or outcome.refunds > outcome.received:
        raise ValueError("Invalid cash reconciliation")
    accepted = outcome.result == "accepted"
    if accepted and (
        not state["review"]
        or state["review"]["evidence_sha256"] != outcome.evidence_sha256
    ):
        raise ValueError("No matching human-reviewed evidence")
    if not accepted and outcome.received != outcome.refunds:
        raise ValueError("Resolve outstanding prepayment before closing")
    metrics = outcome.actual.metrics(outcome.received, outcome.refunds)
    if any(
        r["evidence_sha256"] == outcome.evidence_sha256 for r in state["Resolution"]
    ):
        raise ValueError("Evidence already used")
    if not approval(
        {"scope": scope, "outcome": outcome.model_dump(), "actual": metrics}
    ):
        raise ValueError("Human review required")
    resolution = {
        "scope_sha256": scope,
        "domain": offer.domain,
        "decision": offer.work,
        "checks": state.pop("review"),
        "qualification": state.pop("attempts"),
        "sandbox_check": state.pop("fit", None),  # None: a job started before the check existed
        "principle": offer.principle,
        **outcome.model_dump(exclude={"actual", "received", "refunds"}),
    }
    state["Resolution"].append(resolution)
    state["Work_Logs"].append(
        {
            "scope_sha256": scope,
            "channel": offer.channel,
            "closed": date.today().isoformat(),
            "received": outcome.received,
            "refunds": outcome.refunds,
            "actual": outcome.actual.model_dump(),
            **metrics,
        }
    )
    state["active"] = None
    state.pop("proof", None)
    return {
        "status": outcome.result,
        "actual": metrics,
        "lesson": offer.principle,
        "reuse_eligible": accepted and outcome.allow_reuse,
    }


def promote(state, principle, approval):
    if principle not in PRINCIPLES or principle in state["Knowledge"]:
        raise ValueError("Unknown or already promoted principle")
    domains = {
        r["domain"]
        for r in state["Resolution"]
        if r["principle"] == principle
        and r["result"] == "accepted"
        and r["allow_reuse"]
    }
    if len(domains) < 2:
        raise ValueError("Require verified reuse in an unrelated domain")
    lesson = {"rule": PRINCIPLES[principle], "verified_domains": len(domains)}
    if not approval(lesson):
        raise ValueError("Lesson release denied")
    state["Knowledge"][principle] = lesson
    return lesson


def summary(state, reserve, required, today=None):
    today = today or date.today()
    end = today.year * 12 + today.month - 1
    rows = state["Work_Logs"]
    history = []
    for index in range(end - 3, end):
        year, month = divmod(index, 12)
        label = f"{year:04}-{month + 1:02}"
        group = [r for r in rows if r["closed"][:7] == label]
        cost = sum(r["cost_cents"] for r in group)
        net = sum(r["net_cents"] for r in group)
        history.append(
            {
                "month": label,
                "net_cents": net,
                "cost_cents": cost,
                "covered": cost > 0 and net * 5 >= cost,
            }
        )
    net = sum(r["net_cents"] for r in rows)
    total = sum(r["minutes"] for r in rows)
    return {
        "completed_months": history,
        "net_cents": net,
        "hourly_cents": net * 60 // total if total else None,
        "oversight_minutes": sum(r["oversight_minutes"] for r in rows),
        "maintenance_minutes": sum(r["maintenance_minutes"] for r in rows),
        "approved_lessons": state["Knowledge"],
        "active": state["active"],
        "expansion_review_only": required > 0
        and reserve >= required
        and all(m["covered"] for m in history),
    }
