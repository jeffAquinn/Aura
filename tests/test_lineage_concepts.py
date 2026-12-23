"""Security T4h: Concept Ledger entries and their copies follow the holds (docs/security-containment-plan.md).

A concept is concept:CL-<n> in the lineage records. The conversation that proposes it or adds a case is
linked into it, it is linked into the conversation whose prompt it reaches, and its copy in the Vault is
its output. Synthetic data only."""

from __future__ import annotations

import pytest
from test_lineage import app, owner, sha  # noqa: F401

from aura import lineage as lin
from aura.concepts import ConceptError
from aura.holds import REFUSAL
from aura.lineage import holder
from aura.tools.vault import CONCEPT_LEDGER, VaultError

TASK = "How should we make retried requests safe when a timeout sends them twice?"


def links_of(records) -> set[tuple[str, str]]:
    return {tuple(row) for row in records._db.execute("SELECT parent, child FROM links")}


def wrote(records, who: str) -> set[str]:
    return {row[0] for row in records._db.execute("SELECT digest FROM edges WHERE kind = 'out' AND holder = ?", (who,))}


def proposed(aura, thread: str, name: str = "Idempotent retries", **more):
    with lin.acting_for(thread):
        return aura.toolbox.concepts.propose(
            name, why="Retried requests were applied twice after a timeout",
            how="Give each request a key and drop a repeat of a key already seen",
            practices=["Use an idempotency key for retried requests [Source: Knowledge/Best_Practices/retries.md]"], **more)


def setting(app_pair):
    _, aura = app_pair
    records = aura.toolbox.lineage
    thread, other = holder("thread", "t-concepts"), holder("thread", "t-other")
    for who in (thread, other):
        records.begin(who)
    return aura, aura.toolbox.vault, records, aura.toolbox.concepts, thread, other


def test_a_concept_is_linked_from_its_conversation_and_into_the_prompt_it_reaches(app):  # noqa: F811
    aura, vault, records, concepts, thread, other = setting(app)
    concept = proposed(aura, thread)
    who = holder("concept", concept.id)
    assert records.known(who) and (thread, who) in links_of(records)
    concepts.change(concept.id, "approve")  # the user's
    copy = next((vault.root / CONCEPT_LEDGER).glob(f"{concept.id}-*.md"))
    assert sha(copy.read_bytes()) in wrote(records, holder("concept_copy", concept.id))  # the copy in the Vault is on record
    with lin.acting_for(other):
        assert [c.id for c in concepts.matching(TASK)] == [concept.id]
        assert concepts.add_case(concept.id, "2026-12-23: used for the payments retry")
    copy_of = holder("concept_copy", concept.id)
    # It reached that prompt. That conversation's case reached the copy, never the concept itself.
    assert {(who, other), (other, copy_of), (who, copy_of)} <= links_of(records) and (other, who) not in links_of(records)
    assert sha(copy.read_bytes()) in wrote(records, copy_of)  # each version of the copy
    with lin.acting_for(thread):  # the conversation that proposed it reads its own words: no link back
        assert [c.id for c in concepts.matching(TASK)] == [concept.id]
    assert (who, thread) not in links_of(records)


def test_a_hold_that_reaches_a_concept_keeps_it_from_every_model_and_leaves_its_copy(app, owner):  # noqa: F811
    aura, vault, records, concepts, thread, other = setting(app)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    concept = proposed(aura, thread)
    concepts.change(concept.id, "approve")
    copy = next((vault.root / CONCEPT_LEDGER).glob(f"{concept.id}-*.md"))
    before = copy.read_bytes()
    case = owner.flag(vault.root / "report.md")
    assert concepts.held(concept.id)
    with lin.acting_for(other):
        assert concepts.matching(TASK) == []  # in no prompt
        assert not concepts.add_case(concept.id, "2026-12-23: a case that must not be added")
    assert (holder("concept", concept.id), other) not in links_of(records)
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(copy.relative_to(vault.root).as_posix())
    with pytest.raises(PermissionError, match=REFUSAL):
        concepts.change(concept.id, "edit", {"how": "Something else"})
    assert copy.read_bytes() == before
    concepts.change(concept.id, "retire")  # putting it away is always allowed
    assert copy.read_bytes() == before  # and its copy is still left exactly as it is, not removed
    # Released, the stale copy of a concept that is no longer approved is still there until the next
    # save; under any later hold it is refused, since nothing keeps it current.
    owner.release(case)
    assert vault.read(copy.relative_to(vault.root).as_posix())
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    owner.flag(vault.root / "elsewhere.md")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(copy.relative_to(vault.root).as_posix())


def test_a_concept_from_before_the_records_is_held_under_any_hold_and_its_copy_is_refused(app, owner):  # noqa: F811
    aura, vault, records, concepts, thread, _ = setting(app)
    concepts.records = None  # as before T4h: proposed and approved with no record
    concept = proposed(aura, thread)
    concepts.change(concept.id, "approve")
    concepts.records = records
    copy = next((vault.root / CONCEPT_LEDGER).glob(f"{concept.id}-*.md"))
    name = copy.relative_to(vault.root).as_posix()
    assert "idempotency key" in vault.read(name) and [c.id for c in concepts.matching(TASK)] == [concept.id]
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    owner.flag(vault.root / "elsewhere.md")  # any hold: its history is unknown
    assert concepts.held(concept.id) and concepts.matching(TASK) == []
    assert sha(copy.read_bytes()) not in vault.policy().digests  # the bytes alone don't say
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(name)


def test_a_refinement_takes_what_reached_the_concept_it_replaces(app, owner):  # noqa: F811
    aura, vault, records, concepts, thread, other = setting(app)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    first = proposed(aura, thread)
    concepts.change(first.id, "approve")
    second = proposed(aura, other, refines=first.id)  # a conversation that read nothing held
    concepts.change(second.id, "approve")  # it takes the first one's cases
    assert (holder("concept", first.id), holder("concept", second.id)) in links_of(records)
    owner.flag(vault.root / "report.md")
    assert concepts.held(second.id)


def test_a_proposal_that_cant_be_recorded_changes_nothing(app, monkeypatch):  # noqa: F811
    aura, _, records, concepts, thread, _ = setting(app)

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")
    monkeypatch.setattr(records, "derive", fails)
    with pytest.raises(ConceptError, match="couldn't be recorded"):
        proposed(aura, thread)
    assert concepts.entries() == []


def test_the_store_is_wired_and_the_vault_asks_it(app):  # noqa: F811
    _, aura = app
    box = aura.toolbox
    assert box.concepts.records is box.lineage and box.concepts.policy == box.vault.policy
    assert box.concepts.copy_held in box.vault.derived


# ── from the code review of T4h (2026-12-23) ────────────────────────────────────────────────


def legacy(app_pair, owner_cases):
    """An approved concept from before the records, and any hold: its history is unknown."""
    aura, vault, records, concepts, thread, _ = setting(app_pair)
    concepts.records = None
    concept = proposed(aura, thread)
    concepts.change(concept.id, "approve")
    concepts.records = records
    copy = next((vault.root / CONCEPT_LEDGER).glob(f"{concept.id}-*.md"))
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    owner_cases.flag(vault.root / "elsewhere.md")
    return aura, vault, concepts, concept, copy


def test_a_held_concepts_copy_is_found_by_no_search_listed_by_no_name_and_copied_for_no_job(app, owner, tmp_path):  # noqa: F811
    from aura.developer import vault_tasks as vt
    _, vault, _, _, copy = legacy(app, owner)
    name = copy.relative_to(vault.root).as_posix()
    assert vault.search_knowledge("idempotency key for retried requests").startswith("No Knowledge sources matched")
    assert copy.name not in vault.list(CONCEPT_LEDGER)
    # the same file under another spelling: the volume ignores letter case
    for spelled in (name.lower(), name.replace("Knowledge", "knowledge"), name.replace("CL-", "cl-")):
        if (vault.root / spelled).exists():
            with pytest.raises(VaultError, match="unavailable"):
                vault.read(spelled)
    with pytest.raises(vt.VaultTaskError, match="unavailable"):
        vt.prepare(vault, CONCEPT_LEDGER, tmp_path / "work")  # nor into a job's or a session's copy


def test_a_held_plans_copy_is_listed_by_no_name_and_read_under_no_spelling(app, owner):  # noqa: F811
    # The same gaps, for the plan copies shipped in 010ad24.
    from test_plans import TOOLS, step

    from aura.plans import make
    _, aura = app
    vault, plans = aura.toolbox.vault, aura.toolbox.plans
    old = make("Summarise the figures in the report", [step("Search the vault", tool="search_vault", done_when="notes listed")], TOOLS)
    old.version, old.created = 1, "2026-12-01T00:00:00+00:00"
    plans.state.put_record("plan", old.id, "active", old.to_dict())
    copy = plans.copy_path(old)
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text("# Summarise the figures in the report\nOLD-PLAN-MARK\n")
    name = copy.relative_to(vault.root).as_posix()
    assert copy.name in vault.list("_scratch/Plans")
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    owner.flag(vault.root / "elsewhere.md")
    assert copy.name not in vault.list("_scratch/Plans")
    for spelled in (name.upper(), name.replace("_scratch/Plans", "_SCRATCH/plans")):
        if (vault.root / spelled).exists():
            with pytest.raises(VaultError, match="unavailable"):
                vault.read(spelled)


def test_a_conversation_that_only_used_a_concept_doesnt_hold_it_for_the_others(app, owner):  # noqa: F811
    # With the case linked into the concept itself, one conversation that cited a concept and later
    # read a held file held the concept, every conversation it was ever offered to, and their work.
    aura, vault, records, concepts, thread, other = setting(app)
    concept = proposed(aura, thread)
    concepts.change(concept.id, "approve")
    user_of = holder("thread", "t-used-it")
    records.begin(user_of)
    with lin.acting_for(other):
        vault.write("others-note.md", "written by a conversation that was only offered the concept\n")
        assert [c.id for c in concepts.matching(TASK)] == [concept.id]
    with lin.acting_for(user_of):
        vault.write("early.md", "written before anything held was read\n")
        assert [c.id for c in concepts.matching(TASK)] == [concept.id]
        assert concepts.add_case(concept.id, "2026-12-23: used for the payments retry")
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(user_of, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    owner.flag(vault.root / "report.md")
    policy = vault.policy()
    assert records.blocks(user_of, policy)  # it read the held file
    assert not concepts.held(concept.id) and not records.blocks(other, policy) and not records.blocks(thread, policy)
    assert vault.read("others-note.md") and vault.read("early.md")  # earlier and other work stays separate
    with lin.acting_for(other):
        assert [c.id for c in concepts.matching(TASK)] == [concept.id]  # still offered
    copy = next((vault.root / CONCEPT_LEDGER).glob(f"{concept.id}-*.md"))
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(copy.relative_to(vault.root).as_posix())  # the copy holds that conversation's case


def test_a_second_proposal_of_a_name_is_told_the_id_only(app):  # noqa: F811
    aura, _, _, _, thread, other = setting(app)
    proposed(aura, thread, name="Idempotent retries for payment requests with a long wording")
    with pytest.raises(ValueError) as refused:
        proposed(aura, other, name="Idempotent retries for payment requests with a long wording")
    assert "CL-001" in str(refused.value) and "payment" not in str(refused.value)


def test_the_apps_list_gives_neo_only_live_unheld_concepts_and_links_them(app, owner):  # noqa: F811
    aura, vault, records, concepts, thread, other = setting(app)
    kept, gone = proposed(aura, thread), proposed(aura, other, name="Cache stampede")
    concepts.change(kept.id, "approve")
    concepts.change(gone.id, "drop")
    with lin.acting_for(lin.NEO):
        assert [c.id for c in concepts.shown(concepts.entries())] == [kept.id]
    assert (holder("concept", kept.id), lin.NEO) in links_of(records)
    assert (holder("concept", gone.id), lin.NEO) not in links_of(records)  # a dropped one isn't shown, so isn't linked
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    owner.flag(vault.root / "report.md")
    with lin.acting_for(lin.NEO):
        assert concepts.shown(concepts.entries()) == []


def test_a_held_concept_is_never_sent_to_the_embedder_and_a_failed_record_changes_nothing(app, owner, monkeypatch):  # noqa: F811
    aura, vault, records, concepts, thread, _ = setting(app)
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(thread, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    concept = proposed(aura, thread)
    concepts.change(concept.id, "approve")
    sent = []

    def embedder(texts):
        sent.append(list(texts))
        return [[1.0, 0.0] for _ in texts]
    assert concepts.matching(TASK, embedder=embedder) and sent
    case = owner.flag(vault.root / "report.md")
    sent.clear()
    assert concepts.matching(TASK, embedder=embedder) == [] and sent == []
    owner.release(case)  # no hold: a case would be added, if its link could be saved
    saved = concepts.path.read_bytes()

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")
    monkeypatch.setattr(records, "derive", fails)
    with lin.acting_for(holder("thread", "t-new")):
        assert not concepts.add_case(concept.id, "2026-12-23: a case whose link can't be saved")
    assert concepts.path.read_bytes() == saved
