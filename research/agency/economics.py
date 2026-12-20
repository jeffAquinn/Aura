"""All amounts in synthetic USD cents. Quotes never substitute for actual costs."""

from decimal import ROUND_HALF_UP, Decimal


def cents(value):
    return type(value) is int and value >= 0


def inference(categories):
    """Each category is an exclusive token count and cents per million, rounded once."""
    if not categories or any(not cents(n) or not cents(rate) for n, rate in categories):
        return None
    return int(
        (Decimal(sum(n * rate for n, rate in categories)) / 1_000_000).quantize(
            1, ROUND_HALF_UP
        )
    )


def cost(review=100, retry=50, invoice=600):
    parts = (
        inference([(500_000, 200), (100_000, 50), (100_000, 450)]),
        review,
        retry,
        50,
        25,
        150,
        75,
    )  # local compute, storage, support, fees
    if all(cents(v) for v in (*parts, invoice)) and sum(parts) == invoice:
        return invoice
    return None


def break_even(variable, price=3000, fixed=12000):
    contribution = price - variable
    return (fixed + contribution - 1) // contribution if contribution > 0 else None


def period(jobs, variable=600, fixed=12000, failed=0):
    if not all(cents(v) for v in (jobs, variable, fixed, failed)):
        raise ValueError("unknown or invalid period")
    earned = jobs * 3000
    delivery = variable * jobs + failed
    total = delivery + fixed
    return {
        "earned": earned,
        "variable": delivery,
        "fixed": fixed,
        "contribution": earned - delivery,
        "surplus": earned - total,
        "coverage": earned / total if total else None,
        "per_accepted": delivery / jobs if jobs else None,
    }
