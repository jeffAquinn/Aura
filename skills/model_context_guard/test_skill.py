from skill import run


def test_context_guard_reports_a_conservative_budget():
    result = run({"model": "llamacpp:Ternary-Bonsai", "context_budget": 32_768, "task": "review one feature"})
    assert "**Evidence budget:** about 11,468 tokens" in result
    assert "Choose one bounded target" in result


def test_context_guard_never_grants_tools():
    result = run({"context_budget": 8_192})
    assert "does not grant filesystem, network, or execution access" in result
