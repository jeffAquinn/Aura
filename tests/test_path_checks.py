"""A path step's check (Creative Process, T1; spec Aura/docs/specs/creative-process-path-design.md, D9).

Fixed kinds, run by code, never by the model. A kind that can't prove a step is `judged`: shown as
unproven, never as passed."""


import pytest

from aura.audit import AuditLog, asked_by_actor
from aura.path_checks import KINDS, evaluate, validate
from aura.tools.vault import Vault


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "Reports").mkdir(parents=True)
    (root / "Reports/risk.md").write_text("# Risk\n\n## Sources\n- a\n")
    (root / "Finance").mkdir()
    (root / "Finance/budget.md").write_text("rent 1200")
    return Vault(root, AuditLog(tmp_path / "audit.jsonl"))


def test_the_kinds_are_fixed():
    assert KINDS == ("file_exists", "contains", "count_at_least", "tool_ok", "python", "judged")
    assert validate(None) == ({"kind": "tool_ok"}, []) and validate(None, "judged") == ({"kind": "judged"}, [])


@pytest.mark.parametrize("raw, expected", [
    (None, {"kind": "tool_ok"}),
    ({"kind": "file_exists", "path": "Reports/risk.md"}, {"kind": "file_exists", "path": "Reports/risk.md"}),
    ({"kind": "contains", "path": "Reports/risk.md", "text": "Sources"},
     {"kind": "contains", "path": "Reports/risk.md", "text": "Sources"}),
    ({"kind": "count_at_least", "pattern": "^- ", "n": "3"}, {"kind": "count_at_least", "pattern": "^- ", "n": 3}),
    ({"kind": "python", "code": "assert 1 + 1 == 2"}, {"kind": "python", "code": "assert 1 + 1 == 2"}),
    ({"kind": "judged", "extra": "ignored"}, {"kind": "judged"}),
])
def test_a_valid_check_is_normalised(raw, expected):
    assert validate(raw) == (expected, [])


@pytest.mark.parametrize("raw, reason", [
    ({"kind": "vibes"}, "kind"),
    ({"kind": "file_exists"}, "path"),
    ({"kind": "contains", "path": "x.md"}, "text"),
    ({"kind": "count_at_least", "pattern": "(", "n": 2}, "pattern"),
    ({"kind": "count_at_least", "pattern": "a", "n": 0}, "n"),
    ({"kind": "python", "code": ""}, "code"),
    ({"kind": "python", "code": "x" * 3000}, "code"),
    ("tool_ok", "object"),
])
def test_an_invalid_check_says_why(raw, reason):
    check, reasons = validate(raw)
    assert check is None and reasons and reason in reasons[0]


def test_files_are_checked_in_the_vault(vault):
    assert evaluate({"kind": "file_exists", "path": "Reports/risk.md"}, "", vault).status == "passed"
    missing = evaluate({"kind": "file_exists", "path": "Reports/none.md"}, "", vault)
    assert missing.status == "failed" and "Reports/none.md" in missing.why
    assert evaluate({"kind": "contains", "path": "Reports/risk.md", "text": "sources"}, "", vault).status == "passed"
    assert evaluate({"kind": "contains", "path": "Reports/risk.md", "text": "Method"}, "", vault).status == "failed"
    outside = evaluate({"kind": "file_exists", "path": "../secret.txt"}, "", vault)
    assert outside.status == "failed" and "outside" in outside.why.lower()


def test_a_check_never_shows_neo_personal_data(vault):
    with asked_by_actor("neo"):
        result = evaluate({"kind": "contains", "path": "Finance/budget.md", "text": "1200"}, "", vault)
    assert result.status == "failed" and "personal data" in result.why and "1200" not in result.why


def test_counts_and_tool_results_are_checked_on_the_steps_result(vault):
    found = "1. a\n2. b\n3. c\n4. d\n5. e"
    assert evaluate({"kind": "count_at_least", "pattern": r"^\d+\.", "n": 5}, found, vault).status == "passed"
    few = evaluate({"kind": "count_at_least", "pattern": r"^\d+\.", "n": 6}, found, vault)
    assert few.status == "failed" and "5" in few.why and "6" in few.why
    assert evaluate({"kind": "tool_ok"}, "Saved Reports/risk.md", vault).status == "passed"
    for bad in ("", "Blocked: outside the vault", "Error: no such file", "Refused: the user's correction"):
        assert evaluate({"kind": "tool_ok"}, bad, vault).status == "failed", bad


def test_judged_is_unproven_never_passed(vault):
    result = evaluate({"kind": "judged"}, "looks good", vault)
    assert result.status == "unproven"


def test_python_never_runs_without_the_users_ok(vault):
    # run_python's floor is ask: a check never runs model-written code without a card (D3).
    result = evaluate({"kind": "python", "code": "assert True"}, "", vault)
    assert result.status == "unproven" and "OK" in result.why


def test_a_refusal_to_neo_is_audited_and_a_tool_result_starting_with_error_words_is_ok(vault):
    with asked_by_actor("neo"):
        evaluate({"kind": "file_exists", "path": "Finance/budget.md"}, "", vault)
    assert "personal_data_refused" in vault.audit.path.read_text()
    assert evaluate({"kind": "tool_ok"}, "Errors found: 0", vault).status == "passed"


def test_a_check_never_raises(vault):
    assert evaluate({"kind": "vibes"}, "", vault).status == "failed"
    assert evaluate("nonsense", "", vault).status == "failed"


# ── Review fixes (code-review, 2026-12-04) ────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [
    {"kind": "count_at_least", "pattern": "a{99999999999}", "n": 1},
    {"kind": "count_at_least", "pattern": "a", "n": float("inf")},
    {"kind": "count_at_least", "pattern": "a", "n": 2.9},
    {"kind": "count_at_least", "pattern": "(a|aa)+$", "n": 1},
    {"kind": "count_at_least", "pattern": "(a+)+b", "n": 1},
    {"kind": "count_at_least", "pattern": "(\\w*)*x", "n": 1},
])
def test_a_bad_or_runaway_pattern_is_a_reason_never_a_crash(raw):
    check, reasons = validate(raw)
    assert check is None and reasons


def test_a_long_result_is_searched_in_bounded_time(vault):
    import time

    started = time.monotonic()
    evaluate({"kind": "count_at_least", "pattern": "a+b", "n": 1}, "a" * 300_000, vault)
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("text", ["Not applied: Move x", "Not created: y", "Couldn't reach Slack (Timeout)",
                                  "The user declined this action.", "Failed: no network"])
def test_tool_ok_fails_every_refusal_shape(vault, text):
    assert evaluate({"kind": "tool_ok"}, text, vault).status == "failed"


def test_a_file_cut_short_is_unproven_not_failed(vault, monkeypatch):
    import aura.path_checks as pc

    monkeypatch.setattr(pc, "MAX_READ", 10)
    result = evaluate({"kind": "contains", "path": "Reports/risk.md", "text": "Sources"}, "", vault)
    assert result.status == "unproven" and "first" in result.why
