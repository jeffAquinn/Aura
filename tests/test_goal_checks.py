"""Goal checks that can be met and proved (live run of 2026-12-18: a check nobody could prove, and a text nobody was told)."""

import json

import pytest

from aura import path_checks, path_planner
from aura.plans import make
from aura.tools.plans import progress

TOOLS = {"read_file", "write_file", "run_python"}
REAL = "assert open('/vault/n.md').read().count('moon') == 2"
STEPS = [{"does": "Read it", "tool": "read_file", "result": "read"}, {"does": "Write it", "tool": "write_file", "result": "written"}]
STEPS_MADE = [{"does": "Write it", "tool": "write_file", "done_when": "written"}]


def path(criteria):
    return path_planner.parse_path(json.dumps({"steps": STEPS, "criteria": criteria}), "Write n.md", TOOLS)


@pytest.mark.parametrize("code", [
    "import os\nassert os.path.exists('Notes/summary.md')",  # gemma-4-12B-it-4bit, live: six plans of 24
    "import os.path\nassert os.path.exists(\"Notes/summary.md\"), 'missing'",
    "from pathlib import Path\nassert Path('Notes/summary.md').exists()",
    "import os\nassert os.path.exists('/vault/Notes/summary.md')",
    "import pathlib\nassert pathlib.Path('Notes/summary.md').exists()",
])
def test_code_that_only_asks_for_a_file_is_the_file_check(code):
    assert path_checks.validate({"kind": "python", "code": code}) == ({"kind": "file_exists", "path": "Notes/summary.md"}, [])


@pytest.mark.parametrize("code", [
    REAL, "import os\nassert not os.path.exists('a.md')", "import os\nassert os.path.exists('a.md') and True",
    "import os\nassert os.path.exists(name)", "import os\nassert os.path.exists('/etc/hosts')", "import os\nassert os.path.exists('../a.md')",
    "import shutil\nimport os\nassert os.path.exists('a.md')", "import os\nos.remove('b')\nassert os.path.exists('a.md')",
    "import fake as os\nassert os.path.exists('a.md')", "assert os.path.exists(", "assert os.path.isfile('a.md')",
])
def test_any_other_code_stays_python(code):
    assert path_checks.validate({"kind": "python", "code": code}) == ({"kind": "python", "code": code}, [])


@pytest.mark.parametrize("code", [
    "assert os.path.exists('a.md')", "assert Path('a.md').exists()", "import pathlib\nassert Path('a.md').exists()",
    "import os\nassert Path('a.md').exists()", "from pathlib import Path\nassert pathlib.Path('a.md').exists()",
    "import pathlib\nassert os.path.exists('a.md')",
])
def test_code_whose_import_is_missing_or_another_one_stays_python(code):
    """Run, it ends in a NameError and proves nothing, so it isn't the file check either (Aura's review, 2026-12-18)."""
    with pytest.raises(NameError):
        exec(code, {})  # noqa: S102 (this test's own lines)
    assert path_checks.validate({"kind": "python", "code": code}) == ({"kind": "python", "code": code}, [])


def test_the_same_check_written_twice_counts_once():
    file = {"kind": "file_exists", "path": "n.md"}
    assert path([file, {"kind": "python", "code": "import os\nassert os.path.exists('n.md')"}]).criteria == [file]


def test_the_planner_is_asked_for_plain_words_not_a_phrase():
    """Asked for "<text>", it made phrases from file names, which the file then missed (live: 4 of 9 plans had a risky check; then 0)."""
    assert "one to three plain words the finished file will surely hold, never a file name" in path_planner.planner_prompt("Write n.md", {})


def test_open_criteria_are_named_until_they_pass():
    steps = [{"does": "Read it", "tool": "read_file", "done_when": "read"}, *STEPS_MADE]
    plan = make("Write n.md", steps, TOOLS, criteria=[{"kind": "file_exists", "path": "n.md"}, {"kind": "contains", "path": "n.md", "text": "Summary of May"}])
    assert "Still open: file exists: n.md; n.md contains “Summary of May”." in progress(plan)
    plan.criteria_results = [{"status": "passed", "why": ""}] * 2
    assert "Still open" not in progress(plan)


@pytest.mark.parametrize("text", ["Summary of May", "Every decision of the May and June meetings, with its owner and its date. " * 3])
def test_the_step_that_writes_the_file_names_its_text_whole(text):
    plan = make("Write n.md", STEPS_MADE, TOOLS, criteria=[{"kind": "contains", "path": "n.md", "text": text}])
    said = progress(plan)
    assert f"(call write_file, with this line in n.md, word for word: “{text}”; done when: written)" in said and "Still open" not in said
    plan.criteria_results = [{"status": "passed", "why": ""}]
    assert "(call write_file; done when: written)" in progress(plan)


def test_deeply_nested_code_stays_python_and_never_raises():
    code = "assert os" + ".a" * 900 + "()"
    assert path_checks.validate({"kind": "python", "code": code}) == ({"kind": "python", "code": code}, [])
