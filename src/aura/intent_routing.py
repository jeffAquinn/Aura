"""Deterministic route comparison. Only the host assesses plans and supplies estimates."""

from dataclasses import asdict, dataclass

MAX_ROUTES = 4


@dataclass(frozen=True)
class Route:
    id: str
    calls: int | None = None
    priorities: int = 0
    proof: int = 0
    risk: int = 0
    runtime_ms: int | None = None
    blockers: tuple[str, ...] = ()


def rank(routes: list[Route]) -> dict:
    """Runtime is usable only for a comparable cohort with complete verified timings."""
    if len(routes) > MAX_ROUTES or len({r.id for r in routes}) != len(routes):
        raise ValueError("Expected distinct bounded routes")
    eligible = [r for r in routes if not r.blockers]
    timed = bool(eligible) and all(r.runtime_ms is not None for r in eligible)

    def key(r):
        return (
            -r.priorities,
            -r.proof,
            r.risk,
            r.calls is None,
            r.calls,
            r.runtime_ms if timed else None,
            r.id,
        )

    eligible.sort(key=key)
    reason = "no eligible route"
    if len(eligible) == 1:
        reason = "only eligible route"
    elif eligible:
        labels = (
            "more confirmed preferences",
            "stronger checks",
            "lower risk",
            "known work",
            "fewer tool calls",
            "shorter verified runtime",
            "stable route ID",
        )
        reason = next(
            label
            for label, a, b in zip(
                labels, key(eligible[0]), key(eligible[1]), strict=True
            )
            if a != b
        )
    return {
        "winner": eligible[0].id if eligible else None,
        "reason": reason,
        "estimates": "planned tool calls" + (" and verified runtime" if timed else ""),
        "candidates": [
            {**asdict(r), "blockers": list(r.blockers)}
            for r in sorted(routes, key=lambda r: r.id)
        ],
    }


def comparison(routing: dict) -> str:
    """A local counterfactual for the approval card, never an automatic fallback."""
    winner = routing["winner"]
    remaining = [Route(**item) for item in routing["candidates"] if item["id"] != winner]
    other = rank(remaining)["winner"]
    if not other:
        return "No other eligible route was found."
    if routing["reason"] == "stable route ID":
        return f"Route {other[:10]} tied on all measured factors. The ID settled the tie."
    return f"Without this route, {other[:10]} ranks first. Switching requires a new plan."


def assess(route_id, plan, coverage, rows):
    """Use the best check for each obligation, then compare the weakest obligation."""
    proof = {}
    risk = calls = 0
    for step in plan.steps.values():
        calls += int(step.uses_tool)
        risk += {"delete_path": 3, "write_file": 2, "create_folder": 1}.get(
            step.tool, 0
        )
        quality = {"judged": 0, "tool_ok": 1}.get(step.check["kind"], 2)
        for constraint in coverage[step.id]:
            proof[constraint] = max(proof.get(constraint, 0), quality)
    preferences = sum(
        row["strength"] == "preference" and row["constraint"] in proof for row in rows
    )
    return Route(route_id, calls, preferences, min(proof.values(), default=0), risk)
