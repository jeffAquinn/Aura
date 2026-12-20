import unittest

from commerce import Period
from reconciliation import Receipt


class AuditTests(unittest.TestCase):
    def test_unknown_cost_prevents_reservation(self):
        for field in ("review", "retry", "invoice"):
            order = Period().order(**{field: None})
            self.assertTrue(order.post(Receipt()))
            self.assertFalse(order.reserve())
            self.assertFalse(order.fulfill())

    def test_cancel_after_reservation(self):
        from prototype import deliver

        order = Period().order()
        self.assertTrue(order.post(Receipt()) and order.reserve())
        order.cancel()
        self.assertIsNone(deliver(order))
        self.assertFalse(order.delivered)

    def test_independent_review(self):
        from prototype import deliver

        for findings in ((), ("Setup",), ("Recovery", "Recovery")):
            order = Period().order()
            self.assertTrue(order.post(Receipt()) and order.reserve())
            self.assertIsNone(
                deliver(order, audit=lambda _, findings=findings: findings)
            )
            self.assertFalse(order.delivered)
            self.assertEqual(order.obligation, 3000)
            self.assertFalse(order.budget.held)
            self.assertEqual(order.budget.available, 0)

    def test_full_service(self):
        from prototype import example

        self.assertEqual(example()["missing_sections"], ("Recovery",))


if __name__ == "__main__":
    unittest.main()
