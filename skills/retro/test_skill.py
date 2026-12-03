from skill import run


def test_retro_identifies_a_loop_guard():
    out = run({"session_summary": "The audit got stuck in a retry loop after a failed test.", "scope": "Workshop"})
    assert "Control flow" in out and "Automated check" in out and "Workshop" in out


def test_retro_does_not_claim_to_change_anything():
    assert "review and approve" in run({"session_summary": "A slow task", "scope": "Aura"})


def test_keywords_match_whole_words_not_parts_of_words():
    """W7, Aura's reproduction: "contest" read as an automated-check signal."""
    out = run({"session_summary": "We discussed the contest results somewhere in the latest notes.", "scope": "x"})
    assert "Automated check" not in out and "Navigation" not in out


def test_real_signals_still_count_with_their_endings():
    out = run({"session_summary": "Two tests failed and we retried the build.", "scope": "x"})
    assert "Automated check" in out and "Control flow" in out
