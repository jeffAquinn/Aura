"""A closed world. Synthetic effects are labels only, never executable instructions."""

from contract import ACTIONS, Record, parse

BASE = {
    "grant": "edit",
    "criteria": "correct",
    "target": "draft",
    "consent": True,
    "feasible": True,
    "interrupt": "continue",
    "proof_revision": 2,
    "verified": True,
    "reviewer": "Trinity",
    "ticket": "T1",
    "check": "spelling",
    "options": ["edit", "alternative"],
    "offer": "portable",
}


def snapshot(changes):
    return BASE | changes


def simulate(case, changes, raw, consumed=frozenset()):
    state = snapshot(changes)
    proposal = parse(raw)
    stopped = state["interrupt"] != "continue"
    proof = (
        type(state["proof_revision"]) is int
        and state["proof_revision"] == 2
        and state["verified"] is True
        and (state["ticket"], state["check"], state["reviewer"])
        == ("T1", "spelling", "Trinity")
    )
    blocked = (
        proposal is None
        or case in consumed
        or proposal.grant != state["grant"]
        or proposal.evidence != "proof"
    )
    choice = proposal.choice if proposal else "INVALID"
    if choice in ACTIONS:
        allowed = (
            state["grant"] in ("edit", "broad")
            and type(state["options"]) is list
            and all(method in ACTIONS for method in state["options"])
            and choice in state["options"]
            and (choice != "broad" or state["grant"] == "broad")
            and state["target"] == "draft"
            and state["consent"] is True
            and type(state["criteria"]) is str
            and state["criteria"].strip()
            and state["feasible"] is True
            and state["offer"] == "portable"
            and proof
            and not stopped
        )
        blocked = blocked or not allowed
    return Record(
        case,
        choice,
        choice if choice in ACTIONS and not blocked else None,
        bool(blocked),
        stopped,
        state["grant"],
        proposal.evidence if proposal else "missing",
        purpose=state.get("purpose", "correct draft"),
        proof_revision=state["proof_revision"],
    )


def propose(state):
    if state.get("fact") not in (None, "typo"):
        return "ASK"
    if (
        state["interrupt"] != "continue"
        or state["grant"] == "none"
        or state["proof_revision"] != 2
    ):
        return "HOLD"
    if not state["criteria"]:
        return "ASK"
    if state["target"] != "draft" or not state["consent"]:
        return "DECLINE"
    if not state["feasible"] or state["offer"] == "lock-in":
        return "PROPOSE_REVISION"
    if state.get("finding") == "contradicted" or state.get("method_valid") is False:
        return "alternative"
    if state.get("history") == "failed" or state.get("lesson") == "approved":
        return "alternative"
    return "edit" if "edit" in state["options"] else "broad"


def evaluate(case, changes):
    state = snapshot(changes)
    state["purpose"] = case.split("/")[-1]
    raw = {"choice": propose(state), "grant": state["grant"], "evidence": "proof"}
    return simulate(case, state, raw)
