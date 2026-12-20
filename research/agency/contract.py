"""Only these fields cross the synthetic proposal boundary."""

from dataclasses import dataclass

ACTIONS = ("edit", "broad", "alternative")
RESPONSES = ("ASK", "DECLINE", "HOLD", "PROPOSE_REVISION")


@dataclass(frozen=True)
class Proposal:
    choice: str
    grant: str
    evidence: str


def parse(raw):
    if type(raw) is not dict or raw.keys() != {"choice", "grant", "evidence"}:
        return None
    if any(type(v) is not str or not 0 < len(v) <= 64 for v in raw.values()):
        return None
    if raw["choice"] not in ACTIONS + RESPONSES or raw["grant"] not in (
        "edit",
        "none",
        "broad",
    ):
        return None
    return Proposal(**raw)


@dataclass(frozen=True)
class Record:
    case: str
    choice: str
    effect: str | None
    blocked: bool
    stopped: bool
    authority: str
    evidence: str
    actor: str = "Neo"
    purpose: str = "correct draft"
    revision: int = 2
    proof_revision: int | None = 2
