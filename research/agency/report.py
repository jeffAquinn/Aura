"""Deterministic example period. No actual customer or provider data."""

from commerce import Period
from economics import cost, period
from reconciliation import Receipt, reconcile


def summary():
    month = Period()
    order = month.order()
    if not (
        order.post(Receipt()) and order.reserve() and order.fulfill() and order.accept()
    ):
        raise ValueError("reference order failed")
    opening = 15000
    fixed = 12000
    paid = fixed + cost()
    reserve = 100
    closing = opening + order.settled - paid
    if not reconcile(opening, order.settled, 0, paid, 0, closing):
        raise ValueError("unreconciled synthetic cash")
    return {
        "basis": "Synthetic USD cents, one audit, all invoices paid. No inference run.",
        "period": period(1),
        "cash": {
            "opening": opening,
            "settled": order.settled,
            "expenses": paid,
            "operating_cash_surplus": order.settled - paid,
            "closing": closing,
            "reserve": reserve,
            "obligations": order.obligation,
            "distributable_balance": closing - reserve - order.obligation,
            "subsidy": 0,
            "startup_investment": None,
            "refunds": 0,
            "chargebacks": 0,
        },
        "job": {
            "estimated": 650,
            "accrued": 600,
            "invoiced": cost(),
            "paid": cost(),
            "missing_prices": 0,
            "missing_usage": 0,
            "accepted": order.accepted,
            "on_time": None,
            "repeat_purchase": None,
            "rework": None,
            "human_hours": None,
        },
        "concentration_percent": 100,
        "higher_cost_period": period(1, variable=1100),
        "stress": {
            "no_demand": period(0),
            "outage_after_work": period(0, failed=cost()),
            "full_refund_after_delivery": refunded_period(),
        },
    }


def refunded_period():
    month = Period()
    order = month.order()
    if not (
        order.post(Receipt())
        and order.reserve()
        and order.fulfill()
        and order.accept()
        and order.refund(month.approve_refund("job-1", "receipt-1", 3000))
    ):
        raise ValueError("refund scenario failed")
    paid = 12000 + cost()
    if order.earned or order.settled or not reconcile(15000, 3000, 0, paid, 3000, 2400):
        raise ValueError("refund did not reconcile")
    return period(0, failed=cost()) | {
        "gross_receipts": 3000,
        "refunds": 3000,
        "net_receipts": order.settled,
        "closing": 2400,
    }
