import json

from skill import run


def link(why, answer, evidence="seen in the log"):
    return {"why": why, "answer": answer, "evidence": evidence}


CLEAN = [
    link("Why did the audit stop?", "The worker ran out of memory"),
    link("Why did it run out of memory?", "Each file was held in memory"),
    link("Why was each file held?", "The reader buffers the whole file"),
]


def review(**extra):
    return run({"symptom": "The audit stops at 92%", **extra})


def test_diagnosis_is_evidence_gated():
    out = run({"symptom": "The audit stops at 92%", "scope": "Workshop"})
    assert "Reproduce" in out and "Regression proof" in out and "record evidence" in out


def test_diagnosis_does_not_claim_a_cause():
    assert "plausible explanation is not a diagnosis" in run({"symptom": "It broke"})


def test_root_cause_sits_between_instrument_and_fix():
    out = run({"symptom": "It broke"})
    assert out.index("### 4. Instrument") < out.index("### 5. Root cause") < out.index("### 6. Fix")
    assert "### 7. Regression proof" in out and "### 8. Retro" in out
    assert out.count("- Gate: record evidence before continuing.") == 8


def test_no_chain_review_without_chain_or_branches():
    assert "## Chain review" not in run({"symptom": "It broke"})
    assert "## Chain review" not in run({"symptom": "It broke", "chain": "  ", "branches": ""})


def test_clean_chain_has_no_flags_and_reads_backwards():
    out = review(chain=json.dumps(CLEAN))
    assert "\n## Chain review\n" in out
    assert out.index("## Constraint") < out.index("## Chain review")
    assert "Flags: none" in out
    assert "The reader buffers the whole file therefore Each file was held in memory therefore" in out
    assert "1. Why: Why did the audit stop? / Answer: The worker ran out of memory / Evidence: seen in the log" in out
    assert out.rstrip().endswith("This chain is a proposal. It is not a proven cause.")
    assert "proven cause." in out and "is a proven" not in out


def test_flag_a_missing_evidence():
    chain = [CLEAN[0], link("Why?", "The buffer is unbounded", " ")]
    out = review(chain=json.dumps(chain))
    assert "Link 2 has no evidence. Say what to measure next." in out
    assert "Evidence: (none)" in out and "Link 1 has no evidence" not in out


def test_flag_b_root_names_a_person():
    out = review(chain=json.dumps(CLEAN[:2] + [link("Why?", "The Developer FORGOT the limit")]))
    assert "The root names a person or role." in out
    # whole words only: "they" inside "theyre"-like words and "user" inside "username" do not count
    out = review(chain=json.dumps(CLEAN[:2] + [link("Why?", "The username field is unbounded")]))
    assert "names a person" not in out and "Flags: none" in out


PERSON_FLAG = "- The root names a person or role. Look for the condition that allowed it."

BLAMING_ROOTS = [
    # 1a: person or role, then a blame word within four words
    "the developer forgot to add it",
    "the team was careless",
    "someone made a mistake",
    "the reviewer should have caught it",
    # 1b: blame word, "by", optional "the"/"a", person or role
    "a mistake by the reviewer",
    "overlooked by Neo",
    # 1c: named error phrases
    "Human error during the deploy",
    "it was user error",
    "OPERATOR ERROR on the night shift",
]

NON_BLAMING_ROOTS = [
    "no gate requires a check to be satisfiable within its scope; the user confirms the file",
    "Trinity flagged it before the handoff",
    "the check failed to run because the user's file is missing",
    "the scope names two files and the team agreed it",
]


def with_root(answer):
    return json.dumps(CLEAN[:2] + [link("Why?", answer)])


def test_flag_b_fires_on_each_blaming_root():
    for root in BLAMING_ROOTS:
        out = review(chain=with_root(root))
        assert out.count(PERSON_FLAG) == 1, root


def test_flag_b_ignores_a_mention_without_blame():
    for root in NON_BLAMING_ROOTS:
        out = review(chain=with_root(root))
        assert "names a person" not in out and "Flags: none" in out, root


def test_flag_b_window_is_four_words():
    # "forgot" is the 4th word after "developer", then the 5th
    assert PERSON_FLAG in review(chain=with_root("the developer in the office forgot it"))
    assert "names a person" not in review(chain=with_root("the developer in the old office forgot it"))


def test_flag_b_only_reads_the_root():
    chain = [link("Why?", "the developer forgot to add it"), *CLEAN[1:]]
    assert "names a person" not in review(chain=json.dumps(chain))


def test_flag_b_fires_inside_a_branch():
    out = review(branches=json.dumps([CLEAN, CLEAN[:2] + [link("Why?", "a mistake by the reviewer")]]))
    branch_two = out[out.index("### Branch 2"):]
    assert PERSON_FLAG in branch_two and out.count(PERSON_FLAG) == 1
    assert "Flags: none" in out[out.index("### Branch 1"):out.index("### Branch 2")]


def test_flag_c_no_root():
    out = review(chain=json.dumps(CLEAN[:2] + [link("Why?", "")]))
    assert "This branch has no root. Leave it open and say what is unknown." in out
    assert "This branch has no root." in review(chain="[]")


def test_flag_d_more_than_seven_links():
    out = review(chain=json.dumps([link(f"Why {n}?", f"Answer {n}") for n in range(8)]))
    assert "More than seven links. Stop where the evidence runs out." in out
    assert "More than seven" not in review(chain=json.dumps([link(f"Why {n}?", f"Answer {n}") for n in range(7)]))


def test_invalid_chain_is_reported_not_raised():
    for bad in ("{not json", '{"why": "x"}', '[1, 2]', '[{"why": 3, "answer": "a", "evidence": "e"}]', "[" * 100_000):
        out = review(chain=bad)
        assert "## Chain review" in out and "could not be read" in out and "Flags" not in out


def test_chain_that_is_an_object_is_reported_not_raised():
    out = review(chain=json.dumps({"why": "Why?", "answer": "A", "evidence": "E"}))
    assert "The chain could not be read: a chain must be a JSON array." in out
    assert "Flags" not in out and out.rstrip().endswith("not a proven cause.")


def test_branches_are_reviewed_under_headings():
    out = review(branches=json.dumps([CLEAN, [link("Why?", "The disk was full")]]))
    assert "### Branch 1" in out and "### Branch 2" in out and "Flags: none" in out
    assert "could not be read" in review(branches=json.dumps([CLEAN, "nope"]))


def test_limits_are_applied_and_reported():
    long = "x" * 2_000
    out = review(chain=json.dumps([link(long, long, long) for _ in range(20)]))
    assert "x" * 501 not in out
    assert "Only the first 12 of 20 links were reviewed" in out and "could not be read" not in out
    out = review(branches=json.dumps([CLEAN] * 9))
    assert "### Branch 5" in out and "### Branch 6" not in out
    assert "Only the first 5 of 9 branches were reviewed" in out
    big = review(branches=json.dumps([[link(long, long, long)] * 12] * 5))
    assert len(big) < 8_000 and "shortened to fit" in big and big.rstrip().endswith("not a proven cause.")


def test_odd_inputs_never_raise():
    assert "Diagnosis Plan" in run({"symptom": None, "chain": 5})
    assert "Diagnosis Plan" in run("not a dict")
