"""W8a: release_notes drafts a commit and changelog entry from the reviewed diff, claiming nothing it wasn't given."""

import json

from skill import run

DIFF = ("--- a/src/aura/a.py\n+++ b/src/aura/a.py\n@@ -1,2 +1,3 @@\n-old\n+new\n+more\n keep\n"
        "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@ -1 +1,2 @@\n x\n+def test_a(): pass\n"
        "--- /dev/null\n+++ b/docs/a.md\n@@ -0,0 +1 @@\n+# A\n")


def result(**kwargs):
    return json.loads(run(kwargs))


def test_files_are_counted_and_grouped_with_tests_listed_separately():
    out = result(diff=DIFF, title="Keep digits in tickets.")
    assert out["valid"] and out["subject"] == "Keep digits in tickets"
    files = {f["path"]: (f["added"], f["removed"]) for f in out["files"]}
    assert files == {"src/aura/a.py": (2, 1), "tests/test_a.py": (1, 0), "docs/a.md": (1, 0)}
    assert "Tests:" in out["body"] and "tests/test_a.py" in out["body"].split("Tests:")[1]
    assert out["changelog"].startswith("- Keep digits in tickets")


def test_without_verdicts_and_evidence_it_is_a_draft_that_claims_nothing():
    out = result(diff=DIFF, title="Keep digits")
    assert out["draft"] and "Draft: not reviewed" in out["body"]
    assert "Verified" not in out["body"] and "Reviewed" not in out["body"] and out["warnings"]


def test_with_verdicts_and_evidence_it_reports_them():
    out = result(diff=DIFF, title="Keep digits", verdicts='{"Smith": "PASS", "Jones": "PASS", "Brown": "PASS"}',
                 check_evidence="uv run pytest -q tests/test_a.py\n1 passed")
    assert not out["draft"]
    assert "Reviewed: Brown PASS, Jones PASS, Smith PASS" in out["body"]
    assert "Verified: uv run pytest -q tests/test_a.py" in out["body"]


def test_a_block_verdict_is_never_ready():
    out = result(diff=DIFF, title="Keep digits", verdicts={"Smith": "BLOCK"}, check_evidence="ok")
    assert out["draft"] and any("BLOCK" in w for w in out["warnings"])


def test_the_subject_is_bounded_and_past_tense_is_flagged():
    out = result(diff=DIFF, title="Fixed " + "very " * 30 + "long title")
    assert len(out["subject"]) <= 72 and any("imperative" in w for w in out["warnings"])


def test_it_never_writes_coauthor_or_push_lines():
    text = json.dumps(result(diff=DIFF, title="Keep digits", verdicts={"Smith": "PASS"}, check_evidence="ok"))
    assert "Co-Authored" not in text and "git push" not in text


def test_bad_input_is_reported_not_raised():
    assert result(diff=DIFF, title="")["valid"] is False
    assert result(diff="nope", title="x")["valid"] is False
    assert result(diff=DIFF, title="x", verdicts="{not json")["valid"] is False


def test_a_long_subject_is_cut_at_a_clause_not_mid_phrase():
    out = result(diff=DIFF, title="W7: fix the four confirmed skill bugs, with Aura's reproductions as tests")
    assert out["subject"] == "W7: fix the four confirmed skill bugs"


def test_imperative_verbs_ending_like_past_tense_are_not_flagged():
    for title in ("Embed the token", "Bring back Stop"):
        assert not any("imperative" in w for w in result(diff=DIFF, title=title)["warnings"]), title


def test_a_deleted_file_is_counted_under_its_old_path():
    out = result(diff="--- a/old.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n", title="Remove old.py")
    assert out["files"] == [{"path": "old.py", "added": 0, "removed": 2}]
