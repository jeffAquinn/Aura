"""The goal-directed read, measured offline (T2): how many of the pages that matter are among the
first ten chosen, against reading the site in the order its map gives.

The site maps and pages in tests/fixtures/web_eval were written for this repository: made-up sites on
.example names, not copies of anyone's pages. A change to the ranking or the flags moves these numbers,
so the thresholds below are the record of where they stand; raise them when the ranking improves.
Run with `-s` to see the table.
"""

from __future__ import annotations

import json
from pathlib import Path

from aura.tools.web_rank import quality, rank

FIXTURES = Path(__file__).parent / "fixtures" / "web_eval"
TOP = 10


def _found(chosen: list[str], relevant: list[str]) -> float:
    return len(set(chosen) & set(relevant)) / len(relevant)


def _first_come(case: dict) -> list[str]:
    """Today's order: the start address, then the map's own order, with no goal."""
    return rank("", case["links"], case["start"], TOP)


def test_ranking_finds_more_of_what_matters_than_the_maps_own_order():
    cases = [case for case in json.loads((FIXTURES / "sites.json").read_text()) if case["relevant"]]
    assert len(cases) >= 5
    ranked, plain = [], []
    for case in cases:
        ranked.append(_found(rank(case["goal"], case["links"], case["start"], TOP), case["relevant"]))
        plain.append(_found(_first_come(case), case["relevant"]))
        print(f"{ranked[-1]:.2f} ranked  {plain[-1]:.2f} first-come  {case['name']}")
    mean, before = sum(ranked) / len(ranked), sum(plain) / len(plain)
    print(f"{mean:.2f} ranked  {before:.2f} first-come  MEAN over {len(cases)} sites, top {TOP}")
    assert mean >= 0.85, ranked
    assert min(ranked) >= 0.6, ranked  # no site may be left mostly unfound
    assert mean >= before + 0.5, (mean, before)  # and it must beat today's order by a wide margin


def test_ranking_without_a_matching_word_changes_nothing():
    (case,) = [case for case in json.loads((FIXTURES / "sites.json").read_text()) if not case["relevant"]]
    assert rank(case["goal"], case["links"], case["start"], TOP) == _first_come(case)


def test_every_kind_of_page_gets_the_flags_expected_of_it():
    pages = json.loads((FIXTURES / "pages.json").read_text())
    assert len(pages) >= 8
    wrong = [(page["name"], quality(page["markdown"]), page["flags"]) for page in pages
             if quality(page["markdown"]) != page["flags"]]  # fmt: skip
    assert not wrong, wrong
