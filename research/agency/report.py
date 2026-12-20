"""Deterministic example period. No actual customer or provider data."""

from commerce import Order
from economics import cost, period
from reconciliation import Receipt, reconcile


def summary():
    order = Order()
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
    }
