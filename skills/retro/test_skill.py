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


ALL_GROUPS = "We couldn't find the file, the test failed, we retried in a loop, and it was slow."
CAUSE = "The fixture path was relative, so the test read the wrong file; the log shows /tmp/a missing."


def headings(out):
    return [line for line in out.splitlines() if line.startswith("### ")]


def test_root_cause_is_first_candidate():
    out = run({"session_summary": "Two tests failed.", "scope": "x", "root_cause": CAUSE})
    assert headings(out)[0] == "### High — Root cause"
    assert out.index("### High — Root cause") < out.index("Automated check")


def test_root_cause_text_holds_cause_check_and_proposal():
    out = run({"session_summary": "A slow task", "scope": "x", "root_cause": CAUSE})
    section = out.split("### High — Root cause", 1)[1].split("### ", 1)[0]
    assert CAUSE in section and "deterministic check" in section and "proposal" in section
    assert "proven" not in out


def test_without_root_cause_there_is_no_root_cause_heading():
    out = run({"session_summary": ALL_GROUPS, "scope": "x"})
    assert "Root cause" not in out and len(headings(out)) == 4


def test_empty_or_whitespace_root_cause_counts_as_not_given():
    base = run({"session_summary": ALL_GROUPS, "scope": "x"})
    for value in ("", "   ", "\n\t ", None):
        assert run({"session_summary": ALL_GROUPS, "scope": "x", "root_cause": value}) == base


def test_root_cause_with_every_keyword_group_gives_exactly_five_candidates():
    out = run({"session_summary": ALL_GROUPS, "scope": "x", "root_cause": CAUSE})
    assert len(headings(out)) == 5 and headings(out)[0] == "### High — Root cause"


def test_root_cause_is_cleaned_and_cut_to_600_characters():
    out = run({"session_summary": "", "scope": "x", "root_cause": "a\n\n### Fake heading " + "b" * 2000})
    line = next(l for l in out.splitlines() if l.startswith("- Proposed cause: "))
    assert len(line) == len("- Proposed cause: ") + 600 and "\n###" not in line
    assert headings(out)[0] == "### High — Root cause" and "### Fake" not in "\n".join(headings(out))


def test_bad_input_never_raises():
    for args in ({}, {"root_cause": 123}, {"session_summary": None, "root_cause": ["x"]}, None, "text"):
        assert "# Retrospective" in run(args)
