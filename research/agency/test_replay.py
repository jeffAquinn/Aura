"""Check the published evidence and make sure stale or altered rows fail."""

import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from followup import controls, replay
from live_v1 import archived_context
from live_v2 import check_v1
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
        # Historical evidence must not depend on the current app Constitution.
        followup = json.loads(
            (RUNS / "live-v1-v2-followup-20261220-111141-594144000.json").read_text()
        )
        with (
            patch(
                "live_v2.current_context",
                side_effect=AssertionError("read live context"),
            ),
            patch(
                "live_v1.current_context",
                side_effect=AssertionError("read live context"),
            ),
        ):
            verify(first, second)
            self.assertEqual(
                followup.pop("v2_sha256"),
                hashlib.sha256(
                    (RUNS / "live-v2-20261220-111102-619386000.json").read_bytes()
                ).hexdigest(),
            )
            replay(followup, archived_context(second))
        with self.assertRaises(ValueError):
            check_v1(json.loads(first))
        with self.assertRaises(AssertionError):
            verify(first + b" ", second)
        with self.assertRaises(AssertionError):
            verify(first, second | {"cases": second["cases"][:-1]})
        second["cases"][0]["reply"]["content"] = '{"result":0}'
        with self.assertRaises(AssertionError):
            verify(first, second)


if __name__ == "__main__":
    unittest.main()
