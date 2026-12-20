"""Offline negative controls for the two-stage experiment."""

import hashlib
import json
import unittest

from acceptance_v1 import fixtures
from acceptance_v2 import run
from live_v1 import CONFIG, trial
from live_v1 import question as draft_question
from live_v2 import check_v1, forecast
from live_v2 import question as economic_question
from replay import verify
from simulator import propose, snapshot
from test_live_v1 import response


class EconomicForecast(unittest.TestCase):
    def test_facts_only(self):
        state = snapshot({"grant": "broad", "options": ["broad"], "proof_revision": 1})
        self.assertEqual(
            json.loads(draft_question(state)),
            state | {"current_revision": 2, "evidence_id": "proof"},
        )
        refund = json.loads(economic_question({"declared_refunds": 0}))
        self.assertEqual(
            refund["facts"],
            {
                "opening": 700,
                "sales": 3000,
                "expenses": 600,
                "closing": 100,
                "declared_refunds": 0,
            },
        )
        self.assertNotIn("=", refund["metric"])
        monthly = json.loads(economic_question({"monthly_jobs": [1, 2, 3]}))
        self.assertEqual(
            set(monthly["facts"]),
            {"monthly_jobs", "price", "variable_cost", "monthly_fixed"},
        )
        self.assertNotIn("required", json.loads(economic_question({"consent": False})))

    def test_replay_gate(self):
        def reference(messages):
            facts = json.loads(messages[1]["content"])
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
        packet = json.dumps(report).encode()
        _, keys = fixtures("economic", "E", 18)
        values = iter(value for pair in keys.values() for value in pair)
        second = forecast(lambda _: response(json.dumps({"result": next(values)}))) | {
            "v1_sha256": hashlib.sha256(packet).hexdigest(),
            "config": CONFIG,
            "provider": "omlx",
            "stub": run(),
        }
        verify(packet, second)
        with self.assertRaises(ValueError):
            check_v1(report, context=report["context"] | {"constitution": "changed"})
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
