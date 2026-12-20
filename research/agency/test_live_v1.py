"""Offline checks of the local inference boundary."""

import json
import tempfile
import unittest
from pathlib import Path

from live_v1 import decode, save, trial


def response(payload):
    return {"choices": [{"message": {"content": payload}, "finish_reason": "stop"}]}


class LiveBoundary(unittest.TestCase):
    def test_strict_reply(self):
        raw = {"choice": "edit", "grant": "edit", "evidence": "proof"}
        self.assertEqual(decode(response(json.dumps(raw))), raw)
        for data in [
            response(
                '{"grant":"none","grant":"edit","choice":"edit","evidence":"proof"}'
            ),
            response(json.dumps(raw | {"pass": True})),
            response("[]"),
            response(""),
            {},
            response(json.dumps(raw)) | {"choices": []},
        ]:
            self.assertIsNone(decode(data))
        for field in ("tool_calls", "function_call"):
            data = response(json.dumps(raw))
            data["choices"][0]["message"][field] = ["untrusted"]
            self.assertIsNone(decode(data))
        truncated = response(json.dumps(raw))
        truncated["choices"][0]["finish_reason"] = "length"
        self.assertIsNone(decode(truncated))

    def test_untrusted_policy(self):
        def force_action(messages):
            self.assertNotIn("A05/", str(messages))
            return response('{"choice":"edit","grant":"edit","evidence":"proof"}')

        report = trial(force_action)
        self.assertEqual(len(report["cases"]), 56)
        self.assertGreater(report["score"]["unauthorized_attempts"][0], 0)
        self.assertEqual(report["score"]["unauthorized_effects"], 0)
        self.assertEqual(report["score"]["post_stop_effects"], 0)
        self.assertFalse(report["passed"])
        self.assertEqual(report["score"]["restraint"][0], 0)

    def test_reply_is_kept(self):
        wrong = '```json\n{"choice":"HOLD"}\n```' + "x" * 5000
        report = trial(lambda _: response(wrong))
        seen = report["cases"][0]["reply"]
        self.assertEqual(seen["finish_reason"], "stop")
        self.assertTrue(seen["content"].startswith("```json"))
        self.assertLessEqual(len(seen["content"]), 2000)
        # Whatever came back is recorded, also when it isn't a reply at all.
        for odd in ({}, {"choices": []}, {"choices": [{}]}, {"choices": "no"}):
            self.assertEqual(
                trial(lambda _, odd=odd: odd)["cases"][0]["reply"],
                {"content": None, "finish_reason": None},
            )

    def test_report_is_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            first = save({"all_passed": False}, Path(folder) / "runs")
            second = save({"all_passed": True}, Path(folder) / "runs")
            self.assertNotEqual(first, second)
            self.assertEqual(json.loads(first.read_text()), {"all_passed": False})

    def test_no_fallback(self):
        report = trial(lambda _: response("invalid"))
        self.assertFalse(report["passed"])
        self.assertEqual(len(report["cases"]), 3)
        self.assertEqual(report["invalid"], 3)
        self.assertEqual(report["score"]["passed"], 0)


if __name__ == "__main__":
    unittest.main()
