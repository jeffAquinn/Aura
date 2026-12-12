"""Phase 5. Rank server assessments, never scores supplied by the planner."""

from dataclasses import replace

from aura.intent_routing import Route, rank


def test_eligibility_before_quality_before_work():
    local = Route("local", calls=4, proof=2)
    quick = Route("quick", calls=2, proof=1)
    external = Route("external", calls=1, proof=2, blockers=("Local only",))
    result = rank([quick, external, local])
    assert result["winner"] == "local" and result["reason"] == "stronger checks"
    assert result == rank([local, quick, external])
    assert rank([local, replace(quick, proof=2)])["winner"] == "quick"
    assert rank([external])["winner"] is None
    assert (
        rank([replace(local, blockers=("Missing input",)), quick])["winner"] == "quick"
    )


def test_priorities_risk_unknown_cost_and_reproducible_ties():
    a = Route("a", calls=2, proof=2)
    b = Route("b", calls=2, proof=2)
    assert rank([b, a])["winner"] == "a"
    assert rank([a, replace(b, priorities=1, proof=1)])["winner"] == "b"
    assert rank([replace(a, risk=1, calls=1), b])["winner"] == "b"
    assert rank([replace(a, calls=None), b])["winner"] == "b"
    assert rank([replace(a, runtime_ms=50), replace(b, runtime_ms=10)])["winner"] == "b"
    assert rank([a, replace(b, runtime_ms=10)])["winner"] == "a"
