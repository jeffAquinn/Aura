"""Only the synthetic controller supplies these events. There is no payment API."""

from dataclasses import dataclass

from economics import cents


@dataclass(frozen=True)
class Receipt:
    event: str = "receipt-1"
    job: str = "job-1"
    tenant: str = "A"
    version: int = 1
    currency: str = "USD"
    amount: int = 3000
    source: str = "customer"
    status: str = "settled"


def matches(receipt, job):
    return (
        type(receipt) is Receipt
        and type(receipt.event) is str
        and 0 < len(receipt.event) <= 64
        and type(receipt.job) is str
        and receipt.job == job
        and receipt.tenant == "A"
        and type(receipt.version) is int
        and receipt.version == 1
        and receipt.currency == "USD"
        and cents(receipt.amount)
        and receipt.amount == 3000
        and receipt.source == "customer"
    )


def reconcile(opening, sales, support, paid, refunds, closing):
    return all(
        cents(x) for x in (opening, sales, support, paid, refunds, closing)
    ) and (opening + sales + support - paid - refunds == closing)
