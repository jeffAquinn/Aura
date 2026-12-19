"""A goal's budget and its estimate (create-full-cycle-rulings.md, P7). Pure: no I/O.

The budget is part of the user's approval: the plan card shows it, the approval record keeps it, and the server
starts nothing more by itself once it is spent. The estimate is the server's own, from what its past runs took."""

from __future__ import annotations

from typing import Any

TURNS, MINUTES, DOLLARS = 5, 20, 1.0  # for each ticket of the plan (the user's decision, 2026-12-19)
REVIEWERS = ("Agent Smith", "Agent Jones", "Agent Brown")
MIN_RUNS = 5  # fewer past runs than this say nothing about the next one
RECENT = 50  # runs of a kind that count, the newest
SIZE_TURNS = {"small": (1, 2), "medium": (1, 3), "large": (2, 5)}  # Create's turns for a ticket: at best, and with retries


def goal_budget(tickets: int) -> dict[str, float]:
    return {"turns": TURNS * tickets, "minutes": MINUTES * tickets, "dollars": DOLLARS * tickets}


def nothing_spent() -> dict[str, float]:
    return {"turns": 0, "seconds": 0.0, "dollars": 0.0}


def used_up(budget: dict[str, float], spent: dict[str, float]) -> str:
    """Which limit is reached, in words, or "". A goal without a budget has none to reach."""
    if not budget:
        return ""
    if spent["turns"] >= budget["turns"]:
        return f"{int(spent['turns'])} of {int(budget['turns'])} Create turns"
    if spent["seconds"] >= budget["minutes"] * 60:
        return f"{int(spent['seconds'] // 60)} of {int(budget['minutes'])} minutes"
    if spent["dollars"] >= budget["dollars"]:
        return f"${spent['dollars']:.2f} of ${budget['dollars']:.2f}"
    return ""


def _middle_and_high(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2], ordered[int(0.9 * (len(ordered) - 1))]


def estimate(rows: list[dict[str, Any]], sizes: list[str], engine: str) -> dict[str, Any] | None:
    """What a plan of tickets of these sizes may take, as ranges, from the audit log's finished runs: Create's editing
    runs on this engine and the reviewers'. None with too little history. Low: each ticket at its best with the usual run. High:
    retries, a second review of each ticket, and slow runs."""
    create: list[tuple[float, float]] = []
    review: list[tuple[float, float]] = []
    seconds: float | None = None
    edits, building = set(), False  # Create also runs read-only: to plan, and for the second model's goals review
    for row in rows:
        if row.get("event") == "container_started" and row.get("workspace") == "read-write":
            edits.add(row.get("container"))
        elif row.get("event") == "container_finished" and row.get("kind") == "developer":
            seconds, building = row.get("seconds"), row.get("container") in edits
        elif row.get("event") == "developer_run":  # it follows its own container's row
            took, seconds = row.get("seconds", seconds), None
            if row.get("exit_code") != 0 or isinstance(took, bool) or not isinstance(took, (int, float)):
                continue
            cost = row.get("cost_usd")
            run = (float(took), float(cost) if isinstance(cost, (int, float)) else 0.0)
            if row.get("actor") == "neo" and row.get("engine") == engine and building:
                create.append(run)
            elif row.get("actor") in REVIEWERS:
                review.append(run)
    create, review = create[-RECENT:], review[-RECENT:]
    if not sizes or min(len(create), len(review)) < MIN_RUNS:
        return None
    turns = [SIZE_TURNS.get(size, SIZE_TURNS["medium"]) for size in sizes]
    low, high = sum(t[0] for t in turns), sum(t[1] for t in turns)
    reviews = len(REVIEWERS) * len(sizes)

    def span(which: int) -> list[float]:
        made, read = _middle_and_high([r[which] for r in create]), _middle_and_high([r[which] for r in review])
        return [low * made[0] + reviews * read[0], high * made[1] + 2 * reviews * read[1]]

    time, money = span(0), span(1)
    return {"minutes": [max(1, round(time[0] / 60)), max(1, -int(-time[1] // 60))],
            "dollars": [round(money[0], 2), round(money[1], 2)],
            "runs": len(create) + len(review), "priced": any(cost > 0 for _, cost in create)}
