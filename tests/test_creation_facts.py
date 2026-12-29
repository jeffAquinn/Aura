"""Portable synthetic examples, separate from live contract/v1."""
import json
from pathlib import Path

import pytest
from creation_facts import canonical, decode_facts, digest, evaluate

VECTORS = json.loads((Path(__file__).parents[1] / "contract/creation/vectors.json").read_text())
FACTS = json.loads(VECTORS[0]["input"])
ALLOW = VECTORS[0]["decision"]


def test_canonical_example():
    assert digest(dict(reversed(FACTS.items()))) == VECTORS[0]["digest"]


@pytest.mark.parametrize("case", VECTORS, ids=lambda c: c["name"])
def test_decisions(case):
    facts = decode_facts(case["input"])
    assert (canonical(facts) if facts else None) == case["canonical"]
    assert (digest(facts) if facts else None) == case["digest"]
    assert evaluate(facts, case["request_id"], case["decision"], scope=case["scope"]) == case["expected"]


@pytest.mark.parametrize("key", FACTS)
def test_every_fact_matters(key):
    facts = FACTS.copy()
    value = facts.pop(key)
    assert evaluate(facts, "sample-1", ALLOW) == "refuse"
    facts[key] = value + (1 if type(value) is int else " changed")
    old = digest(FACTS)
    assert digest(facts) != old
    assert evaluate(facts, "sample-1", ALLOW | {"digest": old}) == "refuse"


@pytest.mark.parametrize("changes", [
    {"version": 2}, {"version": True}, {"version": 1.0}, {"currency": "EUR"},
    {"cost_cents": -1}, {"cost_cents": 1.0}, {"cost_cents": True}, {"cost_cents": 2**53},
    {"data": ""}, {"data": " "}, {"data": "café"}, {"data": "sample\nother"}, {"extra": 1},
])
def test_invalid_even_with_matching_digest(changes):
    facts = FACTS | changes
    assert evaluate(facts, "sample-1", ALLOW | {"digest": digest(facts)}) == "refuse"


@pytest.mark.parametrize("key", ALLOW)
def test_incomplete_decision(key):
    assert evaluate(FACTS, "sample-1", {k: v for k, v in ALLOW.items() if k != key}) == "refuse"


def test_missing_and_malformed():
    for bad in (None, [], {}, False, 1):
        assert evaluate(bad, "sample-1", ALLOW) == "refuse"
        assert evaluate(FACTS, "sample-1", bad) == "refuse"
        assert evaluate(FACTS, bad, ALLOW | {"request_id": bad}) == "refuse"
