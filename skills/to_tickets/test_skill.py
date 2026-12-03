from skill import run


def test_tickets_are_small_and_explicit_about_dependencies():
    out = run({"plan": "Add settings\nAdd tests", "scope": "Aura"})
    assert "T1" in out and "T2" in out and "Blocking edge" in out


def test_empty_plan_stays_a_draft():
    assert "not an authoritative work graph" in run({"plan": ""})


def test_digits_that_belong_to_an_item_are_kept():
    """W7, Aura's reproduction: "404 response" became "response"."""
    out = run({"plan": "404 response for a missing note\n3 retries before giving up\n2FA prompt", "scope": "api"})
    assert "T1 — 404 response for a missing note" in out
    assert "T2 — 3 retries before giving up" in out and "T3 — 2FA prompt" in out


def test_list_markers_are_still_removed():
    out = run({"plan": "1. Parse the input\n2) Save it\n- Show it\n• Log it", "scope": "x"})
    assert "T1 — Parse the input" in out and "T2 — Save it" in out
    assert "T3 — Show it" in out and "T4 — Log it" in out
