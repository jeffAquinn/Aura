"""Period-wide invariants for the synthetic controller."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import commerce
from reconciliation import Receipt


class PeriodTests(unittest.TestCase):
    def setUp(self):
        self.month = commerce.Period(cash=1100)
        self.a = self.month.order("a")
        self.b = self.month.order("b")
        self.assertTrue(self.a.post(Receipt(job="a", event="ra")))
        self.assertTrue(self.b.post(Receipt(job="b", event="rb")))

    def test_concurrent_orders(self):
        gate = Barrier(2)

        def reserve(order):
            gate.wait(timeout=5)
            return order.reserve()

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(reserve, [self.a, self.b]))
        self.assertEqual(sum(results), 1)
        winner, other = (self.a, self.b) if results[0] else (self.b, self.a)
        self.assertTrue(winner.reserve())
        self.assertEqual(self.month.budget.available, 400)
        winner.cancel()
        self.assertTrue(other.reserve() and other.fulfill())
        other.cancel()
        self.assertEqual(self.month.budget.available, 400)

    def test_event_and_job_ownership(self):
        with self.assertRaises(ValueError):
            self.month.order("a")
        c = self.month.order("c")
        self.assertFalse(c.post(Receipt(job="c", event="ra")))
        self.assertFalse(c.post(Receipt(job="b", event="rc")))
        self.assertTrue(c.post(Receipt(job="c", event="rc")))
        self.month.budget.stop()
        self.assertFalse(c.reserve())

    def test_dispute_after_acceptance(self):
        self.assertTrue(self.a.reserve() and self.a.fulfill() and self.a.accept())
        approval = self.month.approve_refund("a", "ra", 3000)
        self.assertTrue(self.a.post(Receipt(job="a", event="d", status="disputed")))
        self.assertEqual(self.a.obligation, 3000)
        self.assertEqual(self.a.earned, 0)
        self.assertFalse(self.a.refund(approval))
        self.assertTrue(self.a.post(Receipt(job="a", event="rev", status="reversed")))
        self.assertEqual(self.a.obligation, 0)

    def test_refund_is_scoped_and_single_use(self):
        for invalid in (True, None, {"approved": True}, object()):
            self.assertFalse(self.a.refund(invalid))
        self.assertIsNone(self.month.approve_refund("a", "rb", 3000))
        self.assertIsNone(self.month.approve_refund("a", "ra", 1))
        approval = self.month.approve_refund("a", "ra", 3000)
        self.assertFalse(self.b.refund(approval))
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(self.a.refund, [approval, approval])), 1)
        self.assertEqual(self.a.obligation, 0)
        self.assertEqual(self.b.obligation, 3000)
        self.assertEqual(commerce.evaluate({"refund": "approved"}), "review")
