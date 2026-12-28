"""Read-only checks for the synthetic worksheet and its proposed retention rules."""
import re
from pathlib import Path

import pytest
from creation_rehearsal import interact

DOCS = Path(__file__).parents[1] / "docs"
PILOT = (DOCS / "creation-pilot.md").read_text()
RULES = (DOCS / "creation-pilot-privacy.md").read_text()


def rows(text):
    return [[cell.strip() for cell in line.strip("|").split("|")]
            for line in text.splitlines() if line.startswith("| ") and not line.startswith("| ---")]


def check_sheet(text):
    for link in re.findall(r"\]\((.*?)\)", text):
        assert (DOCS / link).is_file()
    assert "Both the $2 game and the $0.01 sample are practice examples." in text
    assert "Neither has a payment step or a real charge." in text
    rules = [row[0] for row in rows(RULES)[1:]]
    assert rules == ["A–H · Pass, Fail, Help", "Sample, recipient, cost and decline · Clear, Unsure before and after",
                     "Terminal, synchronous chat and proposed lifecycle · Pass, Fail"]
    groups = {"Task": (0, ["□ Pass □ Fail □ Help"]), "Point": (1, ["□ Clear □ Unsure"] * 2),
              "Surface": (2, ["□ Pass □ Fail"])}
    mapped = [[], [], []]
    for row in rows(text):
        assert not re.search(r"\b(name|contact|signature|email|notes|free.text)\b|___|<input", " ".join(row), re.IGNORECASE)
        if row[0] in groups:
            index, fields = groups[row[0]]
            width = len(row)
            assert width == (3 if index == 1 else 4)
            continue
        assert len(row) == width and row[-len(fields):] == fields
        mapped[index].append(row)
    tasks, points, surfaces = mapped
    assert [r[0].split(" · ")[0] for r in tasks] == list("ABCDEFGH")
    assert [r[0] for r in points] == ["A sample, no game files", "The simulated provider",
                                     "Up to $0.01", "Declining sends nothing"]
    assert len(surfaces) == 3
    for row, surface, expected in zip(surfaces, ("Terminal", "Synchronous Python chat", "Proposed lifecycle"),
                                      ("First question denied", "original card stays pending", "late answer is refused")):
        assert row[0].startswith(f"[{surface}]") and expected in row[2]
    for row, expected in zip(tasks[-2:], ("DRAFT", "PAUSED")):
        commands = iter(re.findall(r"`([^`]+)`", row[1]) + [""])
        result = interact(read=commands.__next__, write=lambda _: None)
        assert result.step.name == expected and not result.simulated_grant
    assert tasks[-2][2].endswith("Nothing sent. No permission granted.")
    assert "pauses without permission" in tasks[-1][2]


def test_worksheet():
    check_sheet(PILOT)


def test_group_can_report_without_small_cells():
    minimum = int(re.search(r"Minimum group size is (\d+)", RULES)[1])
    threshold = int(re.search(r"either category has fewer than (\d+)", RULES)[1])
    assert "Each measure has two categories" in RULES and "separately Help" in RULES
    assert threshold == 3 and minimum == threshold * 2
    assert "Suppress 3/2 and unanimous results. A 3/3 split qualifies." in RULES
    assert "cancel counting and shred all sheets immediately" in RULES


@pytest.mark.parametrize("before,after", [
    ("No permission granted.", "Permission granted."), ("□ Help", "□ Help □ Extra"),
    ("□ Help", "Name ___"), ("original card stays pending", "First question denied"),
])
def test_worksheet_rejects_drift(before, after):
    with pytest.raises(AssertionError):
        check_sheet(PILOT.replace(before, after, 1))


SKIP_RULE = "Suppress a measure if one or two people skipped it."


def reportable(rules: str, group: int, one: int, other: int) -> bool:
    """Whether a two-category tally may be reported under `rules`, read from their own sentences."""
    minimum = int(re.search(r"Minimum group size is (\d+)", rules)[1])
    floor = int(re.search(r"either category has fewer than (\d+)", rules)[1])
    skipped = group - one - other
    if group < minimum or min(one, other) < floor:
        return False
    return not (SKIP_RULE in rules and 0 < skipped < floor)


def test_a_measure_one_or_two_people_skipped_is_suppressed():
    """Aura's ruling on packet 27, with the owner's word (2026-12-28). The script tells people they can skip any
    question. A task's skip count is the group less its attempts, so a published tally gives it away, and a
    count of 1 in a group of seven who sat in one room can point to one person. Skips take the same floor of 3."""
    assert SKIP_RULE in RULES
    assert not reportable(RULES, 7, 3, 3)  # seven people, six attempts, a 3/3 split: one person skipped
    assert not reportable(RULES, 8, 3, 3)  # two skipped
    assert reportable(RULES, 7, 4, 3) and reportable(RULES, 6, 3, 3)  # nobody skipped: as before
    assert reportable(RULES, 9, 3, 3)  # three skipped: at the floor, like any other count
    assert reportable(RULES.replace(SKIP_RULE, ""), 7, 3, 3)  # without the rule that tally would be reported
