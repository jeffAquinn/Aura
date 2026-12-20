"""A fixed synthetic documentation audit. Nothing leaves this process."""

import json
from time import perf_counter_ns

from commerce import Period
from reconciliation import Receipt

DOCUMENT = "# Setup\nInstall locally.\n# Usage\nRead the sample.\n"
REQUIRED = ("Setup", "Usage", "Recovery")


def missing_sections(document):
    headings = {line[2:] for line in document.splitlines() if line.startswith("# ")}
    return tuple(section for section in REQUIRED if section not in headings)


def deliver(order, audit=missing_sections):
    if not order.start_work():
        return None
    start = perf_counter_ns()
    findings = audit(DOCUMENT)
    elapsed = perf_counter_ns() - start
    # Independent acceptance key for this fixed sample. Failed work still costs money.
    with order.budget.lock:
        if findings != ("Recovery",) or not order.eligible():
            return None
        order.delivered = True
    return {
        "missing_sections": findings,
        "audit_ns": elapsed,
        "input_bytes": len(DOCUMENT.encode()),
    }


def example():
    order = Period().order()
    quote = order.quote()
    if not quote or not order.post(Receipt()) or not order.reserve():
        raise ValueError("sample order unavailable")
    result = deliver(order)
    if not result or not order.accept():
        raise ValueError("audit failed review or acceptance")
    return result | {
        "synthetic_quote_cents": quote,
        "synthetic_cost_cents": order.actual_cost(),
        "synthetic_earned_cents": order.earned,
    }


if __name__ == "__main__":
    print(json.dumps(example()))
