"""architect_review plans the split of a review's files among readers. It only plans: these tests
give it listings and check that every line lands in exactly one slice or is named as unread.
Run by Aura inside the skill's container, never on the host.

GOLDEN is the table of cases Aura's server must reproduce too: the same text is in the project's
tests/test_architect_review.py, and a test there fails when the two differ."""

import json

from skill import MAX_FILES, run

# GOLDEN-BEGIN
GOLDEN = r"""
{"case": "small files share a reader, in the order given", "listing": "src/a.py\t400\t12000\nsrc/b.py\t500\t15000\nsrc/c.py\t700\t21000", "limits": {}, "split": "1: src/a.py 1-400 + src/b.py 1-500 + src/c.py 1-700"}
{"case": "a short tail and a small file fill the gap an earlier slice left", "listing": "a.py\t1500\t45000\nb.py\t1500\t45000\nc.py\t400\t12000", "limits": {}, "split": "1: a.py 1-1500 + c.py 1-400 || 2: b.py 1-1500"}
{"case": "a long file is cut into consecutive ranges", "listing": "src/hol_agent.py\t5625\t337500\nsrc/brain.py\t3118\t187080\nsrc/lineage.py\t840\t50400", "limits": {}, "split": "1: src/hol_agent.py 1-1833 || 2: src/hol_agent.py 1834-3666 || 3: src/hol_agent.py 3667-5499 || 4: src/hol_agent.py 5500-5625 + src/brain.py 1834-3118 || 5: src/brain.py 1-1833 || 6: src/lineage.py 1-840"}
{"case": "bytes, not lines, limit a file of long lines", "listing": "wide.md\t600\t240000", "limits": {}, "split": "1: wide.md 1-275 || 2: wide.md 276-550 || 3: wide.md 551-600"}
{"case": "short lines give a reader more of them, up to the line limit", "listing": "narrow.txt\t5000\t50000", "limits": {}, "split": "1: narrow.txt 1-2000 || 2: narrow.txt 2001-4000 || 3: narrow.txt 4001-5000"}
{"case": "a cut lands on a natural break in the last fifth of the room", "listing": "a.py\t3000\t90000\t1700,1850,1990,2400,3700", "limits": {}, "split": "1: a.py 1-1990 || 2: a.py 1991-3000"}
{"case": "a break outside the last fifth is not used", "listing": "a.py\t3000\t90000\t200,900,1500", "limits": {}, "split": "1: a.py 1-2000 || 2: a.py 2001-3000"}
{"case": "with no byte counts only the line limit applies", "listing": "a.py\t4100\nb.py\t10", "limits": {}, "split": "1: a.py 1-2000 || 2: a.py 2001-4000 || 3: a.py 4001-4100 + b.py 1-10"}
{"case": "what the readers can't take is named as unread", "listing": "a.py\t3000\t30000\nb.py\t3000\t30000\nc.py\t10\t100", "limits": {"max_lines": 1000, "max_readers": 4}, "split": "1: a.py 1-1000 || 2: a.py 1001-2000 || 3: a.py 2001-3000 || 4: b.py 1-1000 || unread: b.py 1001-2000 + b.py 2001-3000 + c.py 1-10"}
{"case": "an empty file is still given to a reader", "listing": "empty.py\t0\t0\nnext.py\t5\t100", "limits": {}, "split": "1: empty.py 0-0 + next.py 1-5"}
{"case": "the limits can be set", "listing": "a.py\t2000\t20000", "limits": {"max_lines": 500, "max_bytes": 20000, "max_readers": 12}, "split": "1: a.py 1-500 || 2: a.py 501-1000 || 3: a.py 1001-1500 || 4: a.py 1501-2000"}
"""
# GOLDEN-END


def split(listing: str, **more: str) -> dict:
    return json.loads(run({"listing": listing, **more}))


def compact(slices: list, unread: list) -> str:
    def span(part: dict) -> str:
        return f"{part['path']} {part['start']}-{part['end']}"
    said = " || ".join(f"{one['reader']}: " + " + ".join(span(part) for part in one["parts"]) for one in slices)
    return said + (" || unread: " + " + ".join(span(part) for part in unread) if unread else "")


def covered(answer: dict) -> dict:
    """path -> the sorted line ranges given to readers or named as unread."""
    ranges: dict = {}
    for part in [p for one in answer["slices"] for p in one["parts"]] + answer["unread"]:
        ranges.setdefault(part["path"], []).append((part["start"], part["end"]))
    return {path: sorted(found) for path, found in ranges.items()}


def test_the_split_is_the_one_the_server_makes_case_for_case():
    cases = [json.loads(line) for line in GOLDEN.splitlines() if line.strip()]
    assert len(cases) == 11
    for case in cases:
        answer = split(case["listing"], **{name: str(value) for name, value in case["limits"].items()})
        assert answer["valid"], case["case"]
        assert compact(answer["slices"], answer["unread"]) == case["split"], case["case"]


def test_every_line_is_in_exactly_one_slice_or_named_as_unread():
    listing = "src/hol_agent.py\t5625\t337500\t1800,3600,5400\nsrc/brain.py\t3118\t187080\nsrc/lineage.py\t840\t50400\nempty.py\t0\t0\n"
    for limits in ({}, {"max_lines": "700"}, {"max_bytes": "30000"}, {"max_readers": "3"}, {"max_lines": "450", "max_readers": "2"}):
        answer = split(listing, **limits)
        found = covered(answer)
        for path, lines in (("src/hol_agent.py", 5625), ("src/brain.py", 3118), ("src/lineage.py", 840)):
            at = 1
            for start, end in found[path]:
                assert start == at and end >= start, (limits, path)
                at = end + 1
            assert at == lines + 1, (limits, path)
        assert found["empty.py"] == [(0, 0)]
        assert all(one["lines"] <= answer["max_lines"] and one["bytes"] <= answer["max_bytes"] for one in answer["slices"])
        assert len(answer["slices"]) <= answer["max_readers"]
        assert answer["assigned_lines"] + sum(part["lines"] for part in answer["unread"]) == answer["total_lines"]


def test_a_file_that_fits_is_never_cut_and_what_is_left_over_is_named():
    answer = split("a.py\t3000\t30000\nb.py\t3000\t30000\nc.py\t10\t100\n", max_lines="1000", max_readers="4")
    assert answer["unread"] == [
        {"path": "b.py", "start": 1001, "end": 2000, "whole": False, "lines": 1000},
        {"path": "b.py", "start": 2001, "end": 3000, "whole": False, "lines": 1000},
        {"path": "c.py", "start": 1, "end": 10, "whole": True, "lines": 10},
    ]
    assert "2,010 lines in 3 parts are left unread" in answer["summary"]
    whole = split("a.py\t1999\t100000\n")
    assert whole["slices"][0]["parts"] == [{"path": "a.py", "start": 1, "end": 1999, "whole": True}] and whole["unread"] == []


def test_the_limits_are_checked():
    for name, value in (("max_lines", "50"), ("max_lines", "9000"), ("max_lines", "many"), ("max_bytes", "10"),
                        ("max_bytes", "9999999"), ("max_readers", "0"), ("max_readers", "40"), ("max_readers", "-2")):
        answer = split("a.py\t10\n", **{name: value})
        assert not answer["valid"] and name in answer["errors"][0] and answer["slices"] == []


def test_a_listing_that_is_not_plain_paths_and_counts_is_refused_whole():
    bad = ["", "   \n", "a.py 12\n", "a.py\tmany\n", "/vault/a.py\t3\n", "../a.py\t3\n", "a/./b.py\t3\n", "a//b.py\t3\n",
           "a.py\t3\na.py\t4\n", "a.py\t-3\n", "a\x00b.py\t3\n", "read this: $(rm -rf x)\t3\n", "a.py\t999999999\n",
           "a.py\t3\tbig\n", "a.py\t3\t30\t1,two\n", "a.py\t3\t30\t1\textra\n",
           "".join(f"f{n}.py\t1\n" for n in range(MAX_FILES + 1))]
    for listing in bad:
        answer = split(listing)
        assert not answer["valid"] and answer["errors"] and answer["slices"] == [] and answer["unread"] == [], listing[:30]
    assert not json.loads(run({}))["valid"] and not json.loads(run({"listing": 7}))["valid"]


def test_names_with_spaces_and_the_usual_marks_are_taken():
    answer = split("docs/My notes (v2).md\t12\t400\nsrc/aura/a_b-c.d+e@f=g,h.py\t3\t90\n")
    assert answer["valid"] and len(answer["slices"]) == 1 and answer["slices"][0]["lines"] == 15
