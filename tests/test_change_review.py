"""The file-change review card's server-written summaries and advisory flags (2026-12-07)."""

from __future__ import annotations

import os

from aura import change_review
from aura.developer.vault_tasks import Change


def _work(tmp_path, rel, text="x = 1\n"):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return tmp_path


def test_a_summary_is_built_from_what_the_server_sees(tmp_path):
    work = _work(tmp_path, "notes/plan.md", "# Plan\n")
    change = Change("notes/plan.md", "create", added=1, size=7)
    summary, flags, notes = change_review.review(change, ["notes/plan.md only."], work)
    assert summary == "New file, 7 B, 1 line added. Inside the ticket's scope."
    assert flags == [] and notes == []

    summary, flags, notes = change_review.review(Change("notes/plan.md", "modify", added=2, removed=1, size=9), [], work)
    assert summary == "Changes an existing file: 2 lines added, 1 removed. The ticket names no scope to compare with."
    assert flags == [] and notes == ["overwrites an existing file"]  # a note: what it is, not a risk


def test_each_risk_is_flagged_in_plain_words(tmp_path):
    work = _work(tmp_path, "_scratch/t/stamp.py")
    scope = ["_scratch/t/stamp.py only."]
    # Fourth live run: the ticket's own script was sent back for being code. Code is a note.
    assert change_review.review(Change("_scratch/t/stamp.py", "create", added=1, size=6), scope, work)[1:] == (
        [], ["code that can be run"])
    summary, flags, _ = change_review.review(Change("_scratch/t/stamp.txt", "create", added=1, size=7), scope, work)
    assert "Outside the ticket's scope" in summary and flags == ["outside the ticket's scope"]
    assert change_review.review(Change("_scratch/t/old.md", "delete", removed=3, size=40), ["_scratch/t/"], work)[1] == [
        "deletes a file"]
    assert "overwrites an existing file" not in change_review.review(Change("a.md", "delete", size=1), ["a.md"], work)[1]

    _work(tmp_path, "docs/keys.md", "token = sk-ant-" + "api03-" + "a" * 40 + "\n")
    flags = change_review.review(Change("docs/keys.md", "create", added=1, size=60), ["docs/"], work)[1]
    assert flags == ["may hold a credential (best-effort check)"]

    assert "binary: the content can't be shown" in change_review.review(
        Change("docs/a.bin", "create", size=10, binary=True), ["docs/"], work)[1]
    assert "large change" in change_review.review(Change("docs/big.md", "create", added=900, size=300_000), ["docs/"], work)[2]

    _work(tmp_path, "docs/run", "#!/bin/sh\necho hi\n")
    assert "code that can be run" in change_review.review(Change("docs/run", "create", added=2, size=18), ["docs/"], work)[2]


def test_a_path_that_leaves_the_folder_or_follows_a_link_is_flagged(tmp_path):
    work = _work(tmp_path, "docs/real.md")
    os.symlink(work / "docs" / "real.md", work / "docs" / "link.md")
    assert "path follows a symlink" in change_review.review(Change("docs/link.md", "create", size=1), ["docs/"], work)[1]
    assert "path leaves the workspace folder" in change_review.review(Change("../out.md", "create", size=1), [], work)[1]


def test_a_scope_written_from_the_project_folder_still_matches(tmp_path):
    work = _work(tmp_path, "Aura/src/a.md")
    assert change_review.review(Change("Aura/src/a.md", "create", size=1), ["src/a.md"], work)[1] == []
    assert change_review.review(Change("Aura/src/a.md", "create", size=1), ["Aura/src"], work)[1] == []
    assert change_review.review(Change("Aura/src/ab.md", "create", size=1), ["src/a.md"], work)[1] == [
        "outside the ticket's scope"]


# ── the card and the Ship gate read the scope by one rule (Aura's audit, 2026-12-23) ─────────────────


def test_where_ship_holds_files_to_the_scope_the_card_says_what_ship_will_say(tmp_path):
    from aura.neo_intent import in_scope as gate
    work = _work(tmp_path, "Wisdom/tests/x.py")
    for path, scope in (("Wisdom/tests/x.py", ["tests/"]), ("src/aura/x.py", ["src/aura"]), ("Wisdom/Note.md", ["Note.md"]),
                        ("src/a.py", ["src/a.py and tests/ only."])):
        change = Change(path, "create", size=1)
        loose = change_review.review(change, scope, work)
        assert "Inside the ticket's scope." in loose[0] and change_review.OUT_OF_SCOPE not in loose[1]  # the card's own reading
        summary, flags, notes = change_review.review(change, scope, work, gate=gate)
        assert not gate(path, scope)  # what Ship does with it
        assert "Outside the ticket's scope." in summary and change_review.OUT_OF_SCOPE in flags, path
        assert change_review.EXACT_SCOPE in notes  # and why the two readings differ, so the refusal is no surprise
    # Written the way Ship reads it, both agree and nothing is added.
    for path, scope in (("Wisdom/tests/x.py", ["Wisdom/tests/"]), ("src/a.py", ["src/a.py"])):
        summary, flags, notes = change_review.review(Change(path, "create", size=1), scope, work, gate=gate)
        assert "Inside the ticket's scope." in summary and flags == [] and change_review.EXACT_SCOPE not in notes
    # A file neither reading takes is outside, with no note about the difference.
    summary, flags, notes = change_review.review(Change("other/y.py", "create", size=1), ["src/"], work, gate=gate)
    assert change_review.OUT_OF_SCOPE in flags and change_review.EXACT_SCOPE not in notes


def test_the_gates_rule_is_used_for_a_session_bound_to_its_plan_and_for_no_other():
    from types import SimpleNamespace

    from aura.hol_agent import HolAgent
    from aura.neo_intent import in_scope as gate
    assert HolAgent._scope_gate(None) is None
    assert HolAgent._scope_gate(SimpleNamespace(intent_mode="off", ledger=None)) is None
    assert HolAgent._scope_gate(SimpleNamespace(intent_mode="off", ledger=SimpleNamespace(intent=None))) is None
    assert HolAgent._scope_gate(SimpleNamespace(intent_mode="shadow", ledger=SimpleNamespace(intent=None))) is None
    assert HolAgent._scope_gate(SimpleNamespace(intent_mode="enforce", ledger=None)) is gate
    assert HolAgent._scope_gate(SimpleNamespace(intent_mode="off", ledger=SimpleNamespace(intent={"plan": "d"}))) is gate


def test_the_card_a_bound_session_builds_reads_the_scope_by_the_gates_rule(tmp_path):
    from types import SimpleNamespace

    from aura.hol_agent import HolAgent
    work = _work(tmp_path, "src/a.py")
    change = Change("src/a.py", "create", size=1)
    bound = SimpleNamespace(intent_mode="enforce", ledger=None, work=work)  # no ticket's scope takes the file: Ship would refuse it
    assert change_review.OUT_OF_SCOPE in HolAgent._change(change, bound)["flags"]
    free = SimpleNamespace(intent_mode="off", ledger=None, work=work)
    assert change_review.OUT_OF_SCOPE not in HolAgent._change(change, free)["flags"]  # no gate here: the card's own reading, as before
