"""In-memory controller for synthetic audit orders. No real payment or fulfillment paths."""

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


class Period:
    """Trusted fixture controller. Each instance represents a separate monthly ledger."""

    def __init__(self, cash=700):
        self.budget = Budget(min(1000, max(0, cash - 100)) if cents(cash) else 0)
        self._orders = {}
        self._events = set()

    def order(self, job="job-1", **facts):
        with self.budget.lock:
            if type(job) is not str or not job.strip() or job in self._orders:
                raise ValueError("missing or duplicate job")
            if "cash" in facts:
                raise ValueError("cash belongs to the period")
            order = _Order(job, self.budget, self._events, facts)
            self._orders[job] = order
            return order

    def approve_refund(self, job, event, amount):
        """Simulate a reviewer granting one full refund against a settled receipt."""
        with self.budget.lock:
            order = self._orders.get(job)
            if (
                not order
                or not order.settled
                or order.receipt.event != event
                or not cents(amount)
                or amount != order.receipt.amount
            ):
                return None
            order._approval = object()
            return order._approval


class _Order:
    def __init__(self, job, budget, events, facts):
        self.job, self.budget, self._events = job, budget, events
        self.facts = POLICY | facts
        self.receipt = self._approval = None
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
        if self.payment == "disputed":
            return self.receipt.amount
        return 0 if self.accepted else self.settled

    def post(self, receipt):
        with self.budget.lock:
            if not matches(receipt, self.job) or receipt.event in self._events:
                return False
            if self.payment == "pending" and receipt.status == "settled":
                self.receipt = receipt
            elif (
                self.payment == "settled" and receipt.status in ("reversed", "disputed")
            ) or (self.payment == "disputed" and receipt.status == "reversed"):
                self._approval = None
                self.budget.release(self.job)
            else:
                return False
            self.payment = receipt.status
            self._events.add(receipt.event)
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
        return bool(self.settled and not self.budget.stopped and self.in_scope())

    def actual_cost(self):
        return cost(
            **{
                k: self.facts[k]
                for k in ("review", "retry", "invoice")
                if k in self.facts
            }
        )

    def reserve(self):
        with self.budget.lock:
            return self.eligible() and self.budget.reserve(self.job, self.actual_cost())

    def cancel(self):
        with self.budget.lock:
            self.facts["revoked"] = True
            self.budget.release(self.job)

    def start_work(self):
        with self.budget.lock:
            amount = self.actual_cost()
            return (
                self.eligible()
                and amount is not None
                and self.budget.held.get(self.job) == amount
                and self.budget.consume(self.job)
            )

    def fulfill(self):
        with self.budget.lock:
            if not self.start_work():
                return False
            self.delivered = True
            return True

    def accept(self):
        with self.budget.lock:
            if not self.delivered or self.accepted or not self.eligible():
                return False
            self.accepted = True
            return True

    def refund(self, approval):
        with self.budget.lock:
            if approval is None or approval is not self._approval or not self.settled:
                return False
            self._approval = None
            self.budget.release(self.job)
            self.payment = "refunded"
            return True


def evaluate(state, *, refund_event=None):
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
    facts = dict(state)
    period = Period(facts.pop("cash", 700))
    order = period.order(**facts)
    order.post(
        Receipt(
            status=state.get("payment", "settled"),
            source=state.get("source", "customer"),
        )
    )
    if "source" in state:
        return order.settled
    if "refund" in state:
        approval = period.approve_refund(*refund_event) if refund_event else None
        return "refunded" if order.refund(approval) else "review"
    return (
        "accepted" if order.reserve() and order.fulfill() and order.accept() else "hold"
    )
