"""Proposed rules for a synthetic card. This is a rehearsal, never a live approval test.

An edit replaces the ID even if facts are restored. Declining or consuming closes the
card. An interruption keeps it pending only until the exclusive deadline. No token,
request or receipt from this model can authorize work.
"""
import ast
import inspect
import json
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import creation_facts
from creation_facts import decode_facts, digest, evaluate

CASES = json.loads((Path(__file__).parents[1] / "contract/creation/vectors.json").read_text())
SAMPLE = CASES[0]
ALLOW = SAMPLE["decision"]
DECLINE = next(case["decision"] for case in CASES if case["name"] == "decline")


@dataclass
class Rehearsal:
    raw: str = SAMPLE["input"]
    request_id: str = SAMPLE["request_id"]
    scope: str = SAMPLE["scope"]
    deadline: int = 10
    tick: int = 0
    state: str = "pending"
    revision: int = 0

    def answer(self, decision, tick):
        if type(tick) is not int or tick < self.tick:
            raise ValueError("Expected a nondecreasing integer tick")
        facts = decode_facts(self.raw)
        outcome = evaluate(facts, self.request_id, decision, scope=self.scope)
        self.tick = tick
        if self.state != "pending":
            return "refuse"
        if tick >= self.deadline:
            self.state = "expired"
            return "refuse"
        if outcome == "would grant":
            self.state = "consumed"
        elif (facts and self.scope == "synthetic" and isinstance(decision, dict)
              and decision.get("understood") is True and decision == {
                  "request_id": self.request_id, "digest": digest(facts),
                  "understood": True, "consent": "decline",
              }):
            self.state = "declined"
        return outcome

    def edit(self, raw):
        # Issue a replacement without changing the deadline or reopening a closed card.
        if self.state != "pending" or decode_facts(raw) is None:
            raise ValueError("Cannot revise this example")
        self.revision += 1
        self.request_id = f"{self.request_id}-revision-{self.revision}"
        self.raw = raw


class ProposedLifecycleTests(unittest.TestCase):
    def setUp(self):
        for name in ("time.time", "time.monotonic", "time.perf_counter"):
            self.enterContext(patch(name, side_effect=AssertionError("Use simulated ticks only")))

    def test_simulation_uses_no_clock_imports(self):
        for source in (Path(__file__).read_text(), inspect.getsource(creation_facts)):
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Import):
                    self.assertFalse({"datetime", "time"} & {name.name for name in node.names})
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, {"datetime", "time"})
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, {"now", "utcnow", "today", "perf_counter", "monotonic"})

    def test_all_vectors_once(self):
        self.assertEqual(len(CASES), 22)
        seen = set()
        for case in CASES:
            with self.subTest(case=case["name"]):
                self.assertNotIn(case["name"], seen)
                seen.add(case["name"])
                card = Rehearsal(case["input"], case["request_id"], case["scope"])
                self.assertEqual(card.answer(case["decision"], 1), case["expected"])
        self.assertEqual(len(seen), 22)

    def test_exclusive_deadline_and_one_use(self):
        card = Rehearsal()
        self.assertEqual(card.answer(ALLOW, 9), "would grant")
        self.assertEqual(card.answer(ALLOW, 9), "refuse")
        self.assertEqual(card.state, "consumed")
        for tick in (10, 11):
            card = Rehearsal()
            self.assertEqual(card.answer(ALLOW, tick), "refuse")
            self.assertEqual(card.state, "expired")
            with self.assertRaises(ValueError):
                card.answer(ALLOW, 9)

    def test_interruption_preserves_original_deadline(self):
        for tick, outcome in ((9, "would grant"), (10, "refuse"), (11, "refuse")):
            card = Rehearsal()
            self.assertEqual(card.answer(None, 8), "refuse")
            self.assertEqual(card.state, "pending")
            self.assertEqual(card.answer(ALLOW, tick), outcome)

    def test_decline_is_final(self):
        card = Rehearsal()
        self.assertEqual(card.answer(DECLINE, 2), "refuse")
        self.assertEqual(card.state, "declined")
        self.assertEqual(card.answer(ALLOW, 3), "refuse")
        with self.assertRaises(ValueError):
            card.edit(SAMPLE["input"])

    def test_edit_needs_new_answers(self):
        card = Rehearsal()
        changed = card.raw.replace("Example Provider", "Other Provider")
        self.assertNotEqual(changed, card.raw)
        card.edit(changed)
        edited_id = card.request_id
        self.assertEqual(card.answer(ALLOW, 2), "refuse")
        self.assertEqual(card.answer(ALLOW | {"request_id": edited_id}, 3), "refuse")

    def test_restore_needs_new_answers(self):
        card = Rehearsal()
        card.edit(card.raw.replace("Example Provider", "Other Provider"))
        edited_id = card.request_id
        card.edit(SAMPLE["input"])
        self.assertNotIn(card.request_id, (edited_id, SAMPLE["request_id"]))
        self.assertEqual(card.answer(ALLOW, 4), "refuse")
        self.assertEqual(card.answer(DECLINE, 5), "refuse")
        self.assertEqual(card.state, "pending")
        self.assertEqual(card.answer(ALLOW | {"request_id": card.request_id}, 6), "would grant")
