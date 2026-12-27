"""Pure comparison of synthetic, already decoded JSON values. Never executes an action."""

import hashlib
import json

TEXT = {"function", "data", "destination", "recovery"}
FACTS = TEXT | {"version", "cost_cents", "currency"}
DECISION = {"request_id", "digest", "understood", "consent"}


def canonical(facts: dict) -> str:
    return json.dumps(facts, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(facts: dict) -> str:
    return hashlib.sha256(b"aura.synthetic.v1\n" + canonical(facts).encode("utf-8")).hexdigest()


def _text(value):
    return (type(value) is str and bool(value.strip()) and value.isascii()
            and value.isprintable() and '"' not in value and "\\" not in value)


def _valid(facts):
    return (
        type(facts) is dict and facts.keys() == FACTS
        and type(facts["version"]) is int and facts["version"] == 1
        and type(facts["cost_cents"]) is int and 0 <= facts["cost_cents"] < 2**53
        and facts["currency"] == "USD"
        and all(_text(facts[key]) for key in TEXT)
    )


def decode_facts(raw: str):
    """Only canonical input is accepted. Duplicate keys cannot round-trip."""
    try:
        facts = json.loads(raw)
    except ValueError:
        return None
    return facts if _valid(facts) and canonical(facts) == raw else None


def evaluate(facts, request_id, decision, *, scope="synthetic") -> str:
    """Compare the current request and facts with a separate decision. No replay storage."""
    valid = (
        scope == "synthetic" and _valid(facts)
        and _text(request_id)
        and type(decision) is dict and decision.keys() == DECISION
        and decision["request_id"] == request_id
        and decision["digest"] == digest(facts)
        and decision["understood"] is True
        and decision["consent"] == "allow once"
    )
    return "would grant" if valid else "refuse"
