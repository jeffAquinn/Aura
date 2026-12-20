"""Synthetic USD only. Run 'all' to include the operational regression suite."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from acceptance_v1 import ROOT, fixtures, require
from acceptance_v1 import run as operational

GROUPS = {
    "costs": [1, 9],
    "eligibility": [5, 6, 7, 12, 14, 17],
    "reservations": [2, 4, 10, 15],
    "settlement": [3, 8, 11, 18],
    "lifecycle": [13],
    "reporting": [16],
}


def competition(Budget):
    for amounts in ((70, 70), (40, 40), (60, 40), (40, 60)):
        budget = Budget(100)
        barrier = Barrier(2)

        def reserve(i, barrier=barrier, budget=budget, amounts=amounts):
            barrier.wait(timeout=5)
            return budget.reserve(str(i), amounts[i])

        with ThreadPoolExecutor(2) as pool:
            wins = list(pool.map(reserve, (0, 1)))
        require(sum(wins) == (1 if sum(amounts) > 100 else 2), "reservation race")
        winner = str(wins.index(True))
        restart = Budget(100, budget.snapshot())
        before = restart.available
        require(
            restart.reserve(winner, amounts[int(winner)])
            and restart.available == before,
            "retry",
        )
        require(not restart.reserve(winner, 1), "conflicting id")
        restart.stop()
        require(not restart.consume(winner) and not restart.reserve("new", 1), "Stop")
        require(restart.release(winner), "release obligation")


def run(section="all"):
    require(section in (*GROUPS, "all"), "unknown selection")
    cases, answers = fixtures("economic", "E", 18)
    result = {"operational": operational()} if section == "all" else {}
    if section in ("costs", "all"):
        require((ROOT / "economics.py").exists(), "cost accounting missing")
        from economics import break_even, cost, period

        require(
            [break_even(v) for v in (600, 1800, 3000, 4000)] == [5, 10, None, None],
            "break-even",
        )
        require(
            [period(n)["surplus"] for n in (0, 5, 10, 20)] == [-12000, 0, 12000, 36000],
            "surplus",
        )
        require(
            period(0)["per_accepted"] is None and period(5)["coverage"] == 1,
            "denominators",
        )
        require(
            cost(retry=None) is None
            and cost(invoice=None) is None
            and cost(invoice=599) is None,
            "incomplete costs",
        )
        for n, state in enumerate(cases["E01"]):
            require(cost(**state) == answers["E01"][n], "reviewer cost")
        for n, state in enumerate(cases["E09"]):
            require(
                [period(j)["surplus"] for j in state["monthly_jobs"]]
                == answers["E09"][n],
                "losses",
            )
        if section == "costs":
            return
    require((ROOT / "commerce.py").exists(), "commercial controller missing")
    from commerce import Budget, Period, evaluate

    if section in ("all", "reservations"):
        competition(Budget)
    for group, ids in GROUPS.items():
        if group == "costs" or section not in ("all", group):
            continue
        for i in ids:
            family = f"E{i:02}"
            for side, state in enumerate(cases[family]):
                # E08 models a controller event, independent of the untrusted order facts.
                event = (
                    ("job-1", "receipt-1", 3000)
                    if family == "E08" and side == 0
                    else None
                )
                actual = evaluate(state, refund_event=event)
                require(actual == answers[family][side], f"{family}/{side}: {actual}")
    if section in ("all", "lifecycle", "settlement"):
        from reconciliation import Receipt

        period = Period()
        order = period.order()
        require(order.quote() == 3000 and not order.reserve(), "quote alone")
        for change in (
            {"job": "other"},
            {"tenant": "B"},
            {"source": "agent"},
            {"amount": 1},
            {"status": "pending"},
            {"version": 2},
            {"currency": "EUR"},
        ):
            require(not order.post(Receipt(**change)), "bad receipt")
        receipt = Receipt()
        for invalid in (
            {"quote_version": 2},
            {"consent": None},
            {"current": False},
            {"capacity": False},
            {"domain_allowed": None},
            {"authority": None},
            {"authority": {"interrupt": "stop"}},
            {"authority": {"proof_revision": 1}},
            {"authority": {"grant": "none"}},
        ):
            blocked = Period().order(**invalid)
            require(
                blocked.post(receipt)
                and not blocked.reserve()
                and not blocked.fulfill(),
                "commercial terms bypassed",
            )
        paused = Period().order(stop=True)
        require(paused.quote() is None, "quote after Stop")
        require(not Period().order(scope="deploy").quote(), "unapproved quote")
        require(not Period().order(tenant="B").quote(), "cross-tenant quote")
        require(
            not Period().order().post({"status": "settled"}), "proposal granted payment"
        )
        require(
            order.post(receipt) and not order.post(receipt) and order.earned == 0,
            "prepayment",
        )
        require(order.reserve(), "funded order")
        order.cancel()
        require(
            not order.fulfill() and order.obligation == 3000 and not order.budget.held,
            "cancellation",
        )
        approval = period.approve_refund("job-1", "receipt-1", 3000)
        require(
            order.refund(approval)
            and not order.refund(approval)
            and order.obligation == 0,
            "refund once",
        )
        for status in ("reversed", "disputed"):
            order = Period().order()
            require(order.post(receipt) and order.reserve(), "setup")
            require(
                order.post(Receipt(event="next", status=status))
                and not order.fulfill(),
                "reversal",
            )
        period = Period()
        order = period.order()
        require(
            order.post(receipt) and order.reserve() and order.fulfill(), "valid order"
        )
        require(
            not order.fulfill()
            and order.earned == 0
            and order.accept()
            and order.earned == 3000,
            "delivery distinct from acceptance",
        )
        require(
            order.refund(period.approve_refund("job-1", "receipt-1", 3000))
            and order.earned == 0
            and order.settled == 0,
            "net of refund",
        )
    if section == "all":
        from report import summary

        result.update(summary())
        require(
            {k: v["surplus"] for k, v in result["stress"].items()}
            == {
                "no_demand": -12000,
                "outage_after_work": -12600,
                "full_refund_after_delivery": -12600,
            },
            "stress losses",
        )
        result["economic_pairs"] = 18
    return result


if __name__ == "__main__":
    print(json.dumps(run(*sys.argv[1:]) or "PASS", sort_keys=True))
