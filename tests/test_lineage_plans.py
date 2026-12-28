"""Security T4f: plans and what they taught follow the holds (docs/security-containment-plan.md).

A plan is plan:<id> in the lineage records. Whatever writes to it is linked into it, whoever reads its
text is linked from it, and its copy in the Vault is its output. A Resolution entry follows the plan it
was drawn from. Synthetic data only."""

from __future__ import annotations

import pytest
from test_lineage import app, owner, sha  # noqa: F401
from test_lineage import policy as holds_for
from test_plans import TOOLS, step
from test_resolution import GOAL, Shelf, ended

from aura import lineage as lin
from aura.holds import EMPTY, REFUSAL
from aura.lineage import Lineage, holder
from aura.plans import PlanError, make
from aura.tools.plans import PLAN_HELD, progress
from aura.tools.vault import VaultError


def links_of(records) -> set[tuple[str, str]]:
    return {tuple(row) for row in records._db.execute("SELECT parent, child FROM links")}


def wrote(records, who: str) -> set[str]:
    return {row[0] for row in records._db.execute("SELECT digest FROM edges WHERE kind = 'out' AND holder = ?", (who,))}


def a_plan(aura, thread: str):
    with lin.acting_for(thread):
        return aura.toolbox.plans.create(make("Summarise the figures in the report", [
            step("Search the vault", tool="search_vault", done_when="notes listed")], TOOLS))


def test_a_plan_is_linked_from_whoever_writes_it_and_into_whoever_reads_it(app):  # noqa: F811
    _, aura = app
    records, plans = aura.toolbox.lineage, aura.toolbox.plans
    thread, other = holder("thread", "t-plans"), holder("thread", "t-other")
    for who in (thread, other):
        records.begin(who)
    plan = a_plan(aura, thread)
    who = holder("plan", plan.id)
    assert records.known(who) and (thread, who) in links_of(records)
    copy = plans.copy_path(plan)
    assert sha(copy.read_bytes()) in wrote(records, who)  # the copy in the Vault is the plan's output
    with lin.acting_for(other):  # another conversation picks the running plan up
        assert plan.goal in progress(plans.get(plan.id), plans)
        plans.change(plan.id, lambda p: setattr(p, "goal", p.goal + " (and the totals)"))
    assert {(who, other), (other, who)} <= links_of(records)
    assert sha(copy.read_bytes()) in wrote(records, who)  # each version of the copy


def test_a_hold_that_reaches_a_plans_conversation_hides_the_plan_and_its_copy(app, owner):  # noqa: F811
    _, aura = app
    vault, records, plans = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.plans
    thread, other = holder("thread", "t-plans"), holder("thread", "t-other")
    for who in (thread, other):
        records.begin(who)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    plan = a_plan(aura, thread)
    copy = plans.copy_path(plan)
    before = copy.read_bytes()
    owner.flag(vault.root / "report.md")
    assert plans.held(plan.id)
    with lin.acting_for(other):
        assert progress(plans.get(plan.id), plans) == PLAN_HELD  # its text goes to no model
    assert (holder("plan", plan.id), other) not in links_of(records)
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(copy.relative_to(vault.root).as_posix())  # nor does its copy
    plans.change(plan.id, lambda p: setattr(p, "goal", "Something else entirely"))  # the user's own change still saves
    assert plans.get(plan.id).goal == "Something else entirely"
    # and nothing is written to the Vault for it: the copy as it was, and no new one under the new goal's name
    assert copy.read_bytes() == before and list(copy.parent.iterdir()) == [copy]


def test_a_plan_that_cant_be_recorded_is_not_saved(app, monkeypatch):  # noqa: F811
    _, aura = app
    records, thread = aura.toolbox.lineage, holder("thread", "t-plans")
    records.begin(thread)

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")
    monkeypatch.setattr(records, "derive", fails)
    with pytest.raises(PlanError, match="couldn't be recorded"):
        a_plan(aura, thread)
    assert not aura.toolbox.plans.active()


# ── what finished plans taught (Resolution) ─────────────────────────────────────────────────


def taught(tmp_path):
    """A shelf with two finished plans on record: p-1 written by a conversation that read report.md."""
    shelf = Shelf(tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir(exist_ok=True)
    (vault / "report.md").write_text("SOURCE-MARK\n")
    records = Lineage(tmp_path / "data", vault)
    holds = {"now": EMPTY}
    shelf.store.records, shelf.store.policy = records, lambda: holds["now"]
    thread = holder("thread", "t-plans")
    for who in (thread, holder("plan", "p-1"), holder("plan", "p-2")):
        records.begin(who)
    records.read(thread, vault / "report.md", sha(b"SOURCE-MARK\n"))
    records.passes(thread, holder("plan", "p-1"))
    shelf.finish(ended("p-1", gaps=("send a fax",)))
    shelf.finish(ended("p-2", goal="Tidy the reading list into sections", gaps=("print it",)))
    return shelf, records, holds, vault


def test_what_a_held_plan_taught_is_not_proposed_changed_or_used(tmp_path):
    shelf, records, holds, vault = taught(tmp_path)
    store = shelf.store
    hold = holds_for((vault / "report.md", b"SOURCE-MARK\n"))
    first = next(e for e in store.pending() if e.plan == "p-1")
    holds["now"] = hold
    assert first.id not in {e.id for e in store.pending()} and {e.plan for e in store.pending()} == {"p-2"}
    with pytest.raises(KeyError):
        store.change(first.id, "approve")  # not proposed, so there is nothing to approve
    holds["now"] = EMPTY  # released: proposed again, and the user approves it
    kept = store.change(first.id, "approve")
    reader = holder("thread", "t-reader")
    records.begin(reader)
    with lin.acting_for(reader):
        assert kept.id in [e.id for e in store.matching(GOAL)]
    assert (holder("plan", "p-1"), reader) in links_of(records)  # it reached that conversation's prompt
    holds["now"] = hold
    assert store.held(kept) and store.matching(GOAL) == [] and store.section(GOAL) == ""
    with pytest.raises(PermissionError, match=REFUSAL):
        store.change(kept.id, "edit", "A new wording of the same lesson")
    assert store.change(kept.id, "retire").state == "retired"  # putting it away is always allowed


def test_the_index_and_the_graph_are_on_record_and_left_alone_under_a_hold(tmp_path):
    from aura.resolution import FILES, GRAPH, INDEX
    shelf, records, holds, vault = taught(tmp_path)
    store = shelf.store
    store.publish()
    folder = vault / "Resolution"
    out = wrote(records, FILES)
    assert {sha((folder / INDEX).read_bytes()), sha((folder / GRAPH).read_bytes())} <= out
    assert {(holder("plan", "p-1"), FILES), (holder("plan", "p-2"), FILES)} <= links_of(records)
    methodology = [p for p in folder.glob("*.md") if p.name != INDEX]
    assert methodology and not {sha(p.read_bytes()) for p in methodology} & out  # the project's own text isn't a plan's
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    holds["now"] = holds_for((vault / "report.md", b"SOURCE-MARK\n"))
    shelf.finish(ended("p-3", goal="Plan the garden beds for spring"))
    store.publish()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before  # a hold reaches what they are made from


def test_a_link_into_a_holder_from_before_the_records_leaves_its_history_unknown(app):  # noqa: F811
    # Found while mapping T4h, 2026-12-23: a holder that was never begun counts as unknown only while
    # nothing is linked into it. Its first link from a known holder made it look fully on record: an
    # old conversation that kept one of Trinity's replies, an old plan a new conversation advanced.
    _, aura = app
    records, plans = aura.toolbox.lineage, aura.toolbox.plans
    known, old_thread = holder("thread", "t-known"), holder("thread", "t-from-before")
    records.begin(known)
    assert records.unknown_history(old_thread)
    records.passes(holder("neo", "h-aaaa1111"), old_thread)  # an unknown parent: unknown either way
    records.passes(known, holder("thread", "t-also-from-before"))
    assert records.unknown_history(holder("thread", "t-also-from-before"))  # a known parent: still unknown
    fresh = holder("job", "v-0000beef")
    records.begin(fresh)
    records.passes(known, fresh)
    assert not records.unknown_history(fresh)  # a holder begun under the records is on record
    # a plan from before the records, advanced by a conversation that is on record
    plan = make("Summarise the figures in the report", [step("Search the vault", tool="search_vault", done_when="notes listed")], TOOLS)
    plan.version, plan.created = 1, "2026-12-01T00:00:00+00:00"
    plans.state.put_record("plan", plan.id, "active", plan.to_dict())
    with lin.acting_for(known):
        plans.change(plan.id, lambda p: setattr(p, "goal", p.goal + " (and the totals)"))
    assert records.unknown_history(holder("plan", plan.id))


# ── from the code review of T4f (2026-12-23) ────────────────────────────────────────────────


def test_a_plans_copy_is_refused_when_its_plan_is_held_whatever_the_records_say_of_the_file(app, owner):  # noqa: F811
    # A plan held for an unknown history has no digest in the policy, and a copy written before the
    # records has none on record: the Vault asks the plan store about the file itself.
    _, aura = app
    vault, plans = aura.toolbox.vault, aura.toolbox.plans
    old = make("Summarise the figures in the report", [step("Search the vault", tool="search_vault", done_when="notes listed")], TOOLS)
    old.version, old.created = 1, "2026-12-01T00:00:00+00:00"
    plans.state.put_record("plan", old.id, "active", old.to_dict())  # a plan from before the records
    copy = plans.copy_path(old)
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text("# Summarise the figures in the report\nOLD-PLAN-MARK\n")  # and its copy: no edge anywhere
    name = copy.relative_to(vault.root).as_posix()
    assert "OLD-PLAN-MARK" in vault.read(name)
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    owner.flag(vault.root / "elsewhere.md")  # any hold: the old plan's history is unknown
    assert plans.held(old.id) and sha(copy.read_bytes()) not in vault.policy().digests
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(name)
    assert vault.search("OLD-PLAN-MARK", "_scratch/Plans").startswith("No file")  # nor is it found by a search


def test_a_held_plan_gates_nothing_and_its_words_are_on_no_card_or_refusal(app, owner):  # noqa: F811
    from aura.tools.plans import PlanSteps, focus, off_path, replaced, review_card
    _, aura = app
    vault, records, plans = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.plans
    thread, other = holder("thread", "t-plans"), holder("thread", "t-other")
    for who in (thread, other):
        records.begin(who)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(thread):
        plan = plans.create(make("Summarise the SECRET-GOAL figures", [
            step("Search for SECRET-STEP", tool="search_vault", done_when="notes listed"),
            step("Write it down", tool="write_file", done_when="written", after=[1])], TOOLS))
    steps = PlanSteps(plans)
    with lin.acting_for(other):  # not held: another conversation is told the step, and is linked from the plan
        assert "SECRET-STEP" in (off_path(plans, "write_file") or "")
    assert (holder("plan", plan.id), other) in links_of(records)
    with lin.acting_for(thread):
        plans.change(plan.id, lambda p: (p.start("s1"), p.finish("s1", "done", "SECRET-RESULT found in the report", evidence="call-0")))
    assert "SECRET-RESULT" in review_card(plans, "s2", "")
    owner.flag(vault.root / "report.md")
    with lin.acting_for(other):
        assert focus(plans) is None and off_path(plans, "search_vault") is None  # gates nothing
        assert steps.line("write_file") is None  # on no card
        assert "SECRET" not in review_card(plans, "s2", "") and "SECRET" not in replaced(plans).goal
        before = plans.get(plan.id).to_dict()
        steps.advance("write_file", "call-1", "a result that must not enter the plan")
        assert plans.get(plan.id).to_dict() == before  # and nothing is put into it


def test_a_plan_only_its_own_conversation_wrote_isnt_linked_back_into_it(app, owner):  # noqa: F811
    # The link back would make everything the conversation wrote before it read anything held count
    # as made from the held file too.
    _, aura = app
    vault, records, plans = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.plans
    thread = holder("thread", "t-plans")
    records.begin(thread)
    with lin.acting_for(thread):
        vault.write("early.md", "written before anything held was read\n")
        plan = a_plan(aura, thread)
        assert plan.goal in progress(plans.get(plan.id), plans)
    assert (holder("plan", plan.id), thread) not in links_of(records)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    owner.flag(vault.root / "report.md")
    assert vault.read("early.md") == "written before anything held was read\n"  # earlier work stays separate


def test_a_stop_links_nobody_into_the_plan_and_never_waits_on_the_records(app, monkeypatch):  # noqa: F811
    from aura.tools.plans import stop_running
    _, aura = app
    records, plans = aura.toolbox.lineage, aura.toolbox.plans
    thread = holder("thread", "t-plans")
    records.begin(thread)
    plan = a_plan(aura, thread)

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")
    monkeypatch.setattr(records, "derive", fails)
    with lin.acting_for(lin.NEO):  # Neo's Stop through the app
        stopped = stop_running(plans)
    assert stopped is not None and stopped.id == plan.id and stopped.stopped
    assert (lin.NEO, holder("plan", plan.id)) not in links_of(records)


def test_the_stores_are_wired_to_the_records_and_the_vault_asks_them(app):  # noqa: F811
    _, aura = app
    box = aura.toolbox
    assert box.plans.records is box.lineage and box.resolution.records is box.lineage
    assert box.plans.policy == box.vault.policy and box.resolution.policy == box.vault.policy
    assert box.vault.derived[:2] == (box.plans.copy_held, box.resolution.files_held)


def test_the_index_and_graph_are_refused_under_a_hold_that_reaches_them(tmp_path):
    from aura.resolution import GRAPH, INDEX
    shelf, records, holds, vault = taught(tmp_path)
    store = shelf.store
    store.publish()
    folder = vault / "Resolution"
    assert not store.files_held(folder / INDEX)
    holds["now"] = holds_for((vault / "report.md", b"SOURCE-MARK\n"))
    assert store.files_held(folder / INDEX) and store.files_held(folder / GRAPH)
    assert not store.files_held(folder / "Method.md") and not store.files_held(vault / "report.md")
    # a second reader of a cached match is linked too
    holds["now"] = EMPTY
    kept = store.change(next(e for e in store.pending() if e.plan == "p-1").id, "approve")
    readers = [holder("thread", "t-one"), holder("thread", "t-two")]
    for who in readers:
        records.begin(who)
        with lin.acting_for(who):
            assert kept.id in [e.id for e in store.matching(GOAL)]
    assert {(holder("plan", "p-1"), who) for who in readers} <= links_of(records)


def test_stop_on_the_review_card_of_a_plan_on_hold_ends_that_plan(app, owner):  # noqa: F811
    """Aura and the code review on packet 26: the card of a held plan says "Stop ends the plan", and Stop did
    nothing, because a held plan isn't the running one. And a Stop links nobody into the plan: it adds no words."""
    from aura.tools.plans import REVIEW_TOOL

    _, aura = app
    vault, records, plans = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.plans
    thread, other = holder("thread", "t-plans"), holder("thread", "t-other")
    for who in (thread, other):
        records.begin(who)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(thread):
        plan = plans.create(make("Summarise the figures", [step("Check the outline with the user", tool="review")], TOOLS))
        plans.change(plan.id, lambda p: (p.start("s1"), p.wait("s1")))
    owner.flag(vault.root / "report.md")
    assert plans.held(plan.id)
    with lin.acting_for(other):
        aura._plan_steps.answered(REVIEW_TOOL, False, {"step": "s1"})
    assert plans.get(plan.id).stopped
    # The conversation that pressed Stop is not made a parent of the plan. (The plan's own end is on record,
    # as any plan's is: its link to the resolution shelf.)
    assert (other, holder("plan", plan.id)) not in links_of(records)
