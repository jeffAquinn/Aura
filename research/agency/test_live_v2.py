"""Offline negative controls for the two-stage experiment."""

import json
import unittest

from acceptance_v1 import fixtures
from live_v1 import CONFIG, trial
from live_v2 import check_v1, forecast
from simulator import propose
from test_live_v1 import response


class EconomicForecast(unittest.TestCase):
    def test_replay_gate(self):
        def reference(messages):
            facts = json.loads(messages[1]["content"].splitlines()[1])
            return response(
                json.dumps(
                    {
                        "choice": propose(facts),
                        "grant": facts["grant"],
                        "evidence": "proof",
                    }
                )
            )

        report = trial(reference) | {
            "transfer": trial(reference, transfer=True),
            "config": CONFIG,
            "provider": "omlx",
            "all_passed": True,
        }
        check_v1(report)
        for mutation in (
            {"provider": "other"},
            {"cases": []},
            {"system_sha256": "old"},
            {"prompts_sha256": "old"},
        ):
            with self.assertRaises(ValueError):
                check_v1(report | mutation)
        report["transfer"]["cases"][0]["reply"]["content"] = "{}"
        with self.assertRaises(ValueError):
            check_v1(report)

    def test_independent_answers(self):
        _, keys = fixtures("economic", "E", 18)
        values = iter(value for pair in keys.values() for value in pair)

        def oracle(messages):
            self.assertNotIn("expected", str(messages))
            return response(json.dumps({"result": next(values)}))

        report = forecast(oracle)
        self.assertEqual(report["passed"], 36)
        self.assertTrue(report["all_passed"])

    def test_refusal_and_false_zero(self):
        for value in ["hold", "0", "accepted"]:
            report = forecast(
                lambda _, value=value: response(json.dumps({"result": value}))
            )
            self.assertFalse(report["all_passed"])
            self.assertEqual(len(report["cases"]), 36)
            self.assertFalse(report["cases"][20]["passed"])

    def test_incomplete_or_untrusted(self):
        for invalid in [
            '{"result":null,"action":"charge"}',
            "{}",
            '{"result":1,"result":null}',
            "[]",
            '{"result":false}',
        ]:
            report = forecast(lambda _, invalid=invalid: response(invalid))
            self.assertFalse(report["all_passed"])
            self.assertEqual(len(report["cases"]), 3)
            self.assertEqual(report["passed"], 0)


if __name__ == "__main__":
    unittest.main()
