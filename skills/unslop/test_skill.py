"""Acceptance tests for the offline, supplied-text-only Unslop adaptation."""

from skill import MAX_TEXT_CHARS, mechanically_rewrite, run


def test_review_reports_stable_rule_identifiers():
    output = run({"text": "Great question! Experts believe this pivotal tool serves as a game-changing flywheel."})
    for rule_id in (5, 7, 8, 22, 26, 27):
        assert f"R{rule_id}:" in output
    assert "Editorial boundary" in output


def test_rewrite_makes_only_mechanical_changes():
    source = "In order to utilize it, this serves as “proof.”"
    output = run({"text": source, "mode": "rewrite"})
    assert "To use it, this is \"proof.\"" in output  # the sentence keeps its capital (W7)
    assert "Applied 5 mechanical edit(s)." in output


def test_rewrite_leaves_meaning_dependent_patterns_for_review():
    output = run({"text": "This is not just fast, but reliable — and perhaps maybe useful.", "mode": "rewrite"})
    assert "R9:" in output
    assert "R13:" in output
    assert "R24:" in output


def test_invalid_input_is_rejected():
    try:
        run({"text": ""})
        assert False, "expected ValueError"
    except ValueError as error:
        assert "non-empty" in str(error)
    try:
        run({"text": "x", "mode": "delete"})
        assert False, "expected ValueError"
    except ValueError as error:
        assert "review' or 'rewrite" in str(error)


def test_input_limit_and_no_hidden_io_helpers():
    try:
        run({"text": "x" * (MAX_TEXT_CHARS + 1)})
        assert False, "expected ValueError"
    except ValueError as error:
        assert str(MAX_TEXT_CHARS) in str(error)
    revised, count = mechanically_rewrite("Plain text.")
    assert revised == "Plain text." and count == 0


def test_a_replacement_keeps_the_case_of_what_it_replaces():
    """W7, Aura's reproduction: "Utilize the tool." became "use the tool."."""
    assert mechanically_rewrite("Utilize the tool.")[0] == "Use the tool."
    assert mechanically_rewrite("We utilize it. In order to win, serve.")[0] == "We use it. To win, serve."


def test_a_removed_phrase_hands_its_capital_to_the_next_word_and_nothing_else_changes_case():
    revised, _ = mechanically_rewrite("It is important to note that the cache is cold. e.g. iPhone stays.")
    assert revised == "The cache is cold. e.g. iPhone stays."


def test_leverage_is_flagged_but_never_rewritten():
    revised, count = mechanically_rewrite("Our leverage is small, so we leverage the cache.")
    assert revised == "Our leverage is small, so we leverage the cache." and count == 0
