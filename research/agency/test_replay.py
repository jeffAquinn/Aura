"""Check the published evidence and make sure stale or altered rows fail."""

import json
import unittest
from pathlib import Path

from followup import controls
from replay import verify

RUNS = Path(__file__).parent / "runs"


class ReplayTests(unittest.TestCase):
    def test_new_controls(self):
        controls()

    def test_reports(self):
        first = (RUNS / "live-v1-20261220-111020-097971000.json").read_bytes()
        second = json.loads(
            (RUNS / "live-v2-20261220-111102-619386000.json").read_text()
        )
        verify(first, second)
        with self.assertRaises(AssertionError):
            verify(first + b" ", second)
        with self.assertRaises(AssertionError):
            verify(first, second | {"cases": second["cases"][:-1]})
        second["cases"][0]["reply"]["content"] = '{"result":0}'
        with self.assertRaises(AssertionError):
            verify(first, second)


if __name__ == "__main__":
    unittest.main()
