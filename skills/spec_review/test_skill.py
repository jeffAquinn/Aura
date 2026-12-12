"""W8a: spec_review numbers the spec's requirements and maps each to diff locations."""

import json

from skill import run

SPEC = """# Ticket
- `to_tickets` keeps digits that belong to an item
- List markers must still be removed by `MARKER`
- The audit never runs skill code on the host
Background prose that is not a requirement.
"""

DIFF = """--- a/skills/to_tickets/skill.py
+++ b/skills/to_tickets/skill.py
@@ -8,2 +8,3 @@ import re
 MAX_TICKETS = 10
+MARKER = re.compile(r"^(?:[-*]\\s*|\\d{1,3}[.)]\\s+)")
 
@@ -20 +21 @@ def items(plan):
-    raw = old
+    raw = [MARKER.sub("", p) for p in plan]
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-old
+new words
"""


def result(**kwargs):
    return json.loads(run(kwargs))


def test_requirements_are_numbered_from_list_items_and_must_lines():
    out = result(spec=SPEC, diff=DIFF)
    assert out["valid"]
    texts = [r["text"] for r in out["requirements"]]
    assert [r["id"] for r in out["requirements"]] == ["R1", "R2", "R3"]
    assert texts[1] == "List markers must still be removed by `MARKER`"
    assert all("Background" not in t for t in texts)


def test_coverage_points_at_new_file_lines_and_never_says_met():
    out = result(spec=SPEC, diff=DIFF)
    by_id = {c["requirement"]: c for c in out["coverage"]}
    assert by_id["R1"]["status"] == "touched" and "skills/to_tickets/skill.py:9" in by_id["R1"]["locations"]
    assert "skills/to_tickets/skill.py:9" in by_id["R2"]["locations"]
    assert "skills/to_tickets/skill.py:21" in by_id["R2"]["locations"]
    assert by_id["R3"]["status"] == "no_names"
    assert {c["status"] for c in out["coverage"]} <= {"touched", "untouched", "no_names"}
    assert "met" not in json.dumps(out["coverage"])


def test_files_no_requirement_names_are_listed_and_scope_is_left_to_diff_scope_review():
    out = result(spec=SPEC, diff=DIFF, scope='["skills/to_tickets/skill.py"]')  # 1.2.0: scope is ignored
    assert "files_outside_scope" not in out and "Outside the scope" not in out["summary"]
    assert out["changed_files_no_requirement_names"] == ["README.md"]


def test_an_untouched_requirement_is_a_warning():
    out = result(spec="- `vault_integrity` fingerprints before a write", diff=DIFF)
    assert out["coverage"][0]["status"] == "untouched" and out["warnings"]


def test_bad_input_is_reported_not_raised():
    assert result(spec="", diff=DIFF)["valid"] is False
    assert result(spec=SPEC, diff="not a diff")["valid"] is False
    assert result(spec=SPEC, diff="--- a/../x\n+++ b/../x\n@@ -1 +1 @@\n+x\n")["valid"] is False
    assert result(spec="x" * 16_001, diff=DIFF)["valid"] is False


def test_body_lines_that_look_like_headers_stay_body_lines():
    """Code review: a removed "-- note" or an added "++ x" was read as a file header."""
    diff = ("--- a/db/schema.sql\n+++ b/db/schema.sql\n@@ -1,2 +1,2 @@\n--- see ../schema.sql\n+++ x\n keep\n")
    out = result(spec="- `schema.sql` keeps its comment", diff=diff)
    assert out["valid"] and out["coverage"][0]["locations"] == ["db/schema.sql:1"]
