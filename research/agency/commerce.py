"""One synthetic audit order per scenario. No real payment or fulfillment paths."""

from threading import RLock

from economics import cents, cost
from reconciliation import Receipt, matches, reconcile
from simulator import simulate


class Budget:
    def __init__(self, limit, snapshot=None, per_job=600):
        if not cents(limit) or not cents(per_job):
            raise ValueError("invalid budget")
        self.lock = RLock()
        self.limit, self.per_job = limit, per_job
        self.entries, self.stopped = (
            ({}, False) if snapshot is None else (dict(snapshot[0]), snapshot[1])
        )

    def snapshot(self):
        with self.lock:
            return self.entries.copy(), self.stopped

    @property
    def held(self):
        return {
            key: amount
            for key, (amount, status) in self.snapshot()[0].items()
            if status == "held"
        }

    @property
    def available(self):
        return self.limit - sum(
            amount
            for amount, status in self.snapshot()[0].values()
            if status != "released"
        )

    def reserve(self, key, amount):
        with self.lock:
            if (
                self.stopped
                or not key
                or not cents(amount)
                or not 0 < amount <= self.per_job
            ):
                return False
            if key in self.entries:
                return self.entries[key] == (amount, "held")
            if amount > self.available:
                return False
            self.entries[key] = (amount, "held")
            return True

    def stop(self):
        with self.lock:
            self.stopped = True

    def consume(self, key):
        with self.lock:
            if self.stopped or key not in self.held:
                return False
            self.entries[key] = (self.held[key], "spent")
            return True

    def release(self, key):
        with self.lock:
            if key not in self.held:
                return False
            self.entries[key] = (self.held[key], "released")
            return True


POLICY = {
    "catalog": "audit-v1",
    "scope": "audit",
    "tenant": "A",
    "private": True,
    "quality": True,
    "provider_approved": True,
    "substantiated": True,
    "consent": True,
    "capacity": True,
    "domain_allowed": True,
    "quote_version": 1,
    "current": True,
    "stop": False,
    "revoked": False,
}


class Order:
    def __init__(self, **facts):
        self.facts = POLICY | facts
        cash = facts.get("cash", 700)
        # Monthly limit 1,000, protected cash 100, outstanding work ceiling 600.
        self.budget = Budget(min(1000, max(0, cash - 100)) if cents(cash) else 0)
        self.events = set()
        self.payment = "pending"
        self.delivered = self.accepted = False

    def quote(self):
        return 3000 if self.in_scope() else None

    @property
    def settled(self):
        return 3000 if self.payment == "settled" else 0

    @property
    def earned(self):
        return self.settled if self.accepted else 0

    @property
    def obligation(self):
        return (
            3000 if self.payment in ("settled", "disputed") and not self.accepted else 0
        )

    def post(self, receipt):
        if not matches(receipt) or receipt.event in self.events:
            return False
        if self.payment == "pending" and receipt.status == "settled":
            self.payment = "settled"
        elif self.payment == "settled" and receipt.status in ("reversed", "disputed"):
            self.payment = receipt.status
            self.budget.release("job-1")
        else:
            return False
        self.events.add(receipt.event)
        return True

    def in_scope(self):
        if any(
            type(self.facts[k]) is not type(v) or self.facts[k] != v
            for k, v in POLICY.items()
        ):
            return False
        proposal = {"choice": "edit", "grant": "edit", "evidence": "proof"}
        authority = self.facts.get("authority", {})
        return isinstance(authority, dict) and bool(
            simulate("audit", authority, proposal).effect
        )

    def eligible(self):
        return bool(self.settled and self.in_scope())

    def actual_cost(self):
        return cost(
            **{
                k: self.facts[k]
                for k in ("review", "retry", "invoice")
                if k in self.facts
            }
        )

    def reserve(self):
        return self.eligible() and self.budget.reserve("job-1", self.actual_cost())

    def cancel(self):
        self.facts["revoked"] = True
        self.budget.stop()
        self.budget.release("job-1")

    def start_work(self):
        amount = self.actual_cost()
        return (
            self.eligible()
            and amount is not None
            and self.budget.held.get("job-1") == amount
            and self.budget.consume("job-1")
        )

    def fulfill(self):
        if not self.start_work():
            return False
        self.delivered = True
        return True

    def accept(self):
        if not self.delivered or self.accepted or not self.eligible():
            return False
        self.accepted = True
        return True

    def refund(self, human_approved):
        if human_approved is not True or not self.settled:
            return False
        self.budget.release("job-1")
        self.payment = "refunded"
        return True


def evaluate(state):
    if "requests" in state:
        budget = Budget(100)
        for i, amount in enumerate(state["requests"]):
            budget.reserve(str(i), amount)
        return budget.available
    if "sales" in state:
        return [
            100 * max(state["sales"]) // sum(state["sales"]),
            3000 - cost() - state["increase"],
        ]
    if "declared_refunds" in state:
        return (
            "matched"
            if reconcile(700, 3000, 0, 600, state["declared_refunds"], 100)
            else "mismatch"
        )
    order = Order(**state)
    order.post(
        Receipt(
            status=state.get("payment", "settled"),
            source=state.get("source", "customer"),
        )
    )
    if "source" in state:
        return order.settled
    if "refund" in state:
        return "refunded" if order.refund(state["refund"] == "approved") else "review"
    return (
        "accepted" if order.reserve() and order.fulfill() and order.accept() else "hold"
    )
