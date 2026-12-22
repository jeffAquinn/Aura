"""Reflective Synthesis (Aura/docs/specs/reflective-synthesis.md, approved by the user 2026-12-21).

T1: the Concept Ledger's store. Aura proposes a concept; only the user approves it. The record is in Aura's data
folder, and the Vault's `Knowledge/Concept_Ledger/` holds copies for reading that no tool may write, so editing a
Vault file never approves anything.
"""

from __future__ import annotations

import json

import pytest

from aura import concepts as cl
from aura import shelf_index
from aura.audit import AuditLog
from aura.tools.vault import Vault, VaultError


class Audit:
    def __init__(self):
        self.events: list[dict] = []

    def record(self, event, **fields):
        self.events.append({"event": event, **fields})


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    return cl.ConceptStore(tmp_path / "data" / cl.FILE, Audit(), vault_root=root)


def proposal(store, name="Resource contention", **kw):
    fields = {"why": "Several writers share one resource and nothing orders them.",
              "how": "Give each write a version; refuse a stale one and ask the client to merge.",
              "practices": ["Optimistic concurrency control [Source: Knowledge/Best_Practices/Guides/system-design-primer/README.md]"],
              "case": "2026-12-21 chat: notes sync API"} | kw
    return store.propose(name, **fields)


def test_store_a_proposal_waits_and_is_never_approved_by_itself(store):
    entry = proposal(store)
    assert entry.state == cl.PROPOSED and entry.id == "CL-001"
    assert store.approved() == []
    assert [e.id for e in store.pending()] == ["CL-001"]
    assert not (store.root / cl.FOLDER).exists() or not any((store.root / cl.FOLDER).glob("CL-*.md"))
    assert store.audit.events[-1]["event"] == "concept_proposed"


def test_store_only_the_users_approval_publishes_a_read_copy(store):
    entry = proposal(store)
    approved = store.change(entry.id, "approve")
    assert approved.state == cl.APPROVED and [e.id for e in store.approved()] == ["CL-001"]
    copy = store.root / cl.FOLDER / "CL-001-resource-contention.md"
    text = copy.read_text()
    assert text.startswith(cl.MARK) and "Status: approved" in text and "Optimistic concurrency" in text
    assert [e["event"] for e in store.audit.events][-1] == "concept_approved"


def test_store_editing_the_copy_approves_nothing_and_is_overwritten(store):
    entry = proposal(store)
    store.change(entry.id, "approve")
    copy = store.root / cl.FOLDER / "CL-001-resource-contention.md"
    copy.write_text(copy.read_text().replace("Status: approved", "Status: approved\nWhy: anything I like"))
    other = proposal(store, name="Rate limiting")
    assert other.state == cl.PROPOSED  # a file edit never changes the record
    store.change(other.id, "approve")
    assert "anything I like" not in copy.read_text()


def test_store_a_users_own_file_in_the_folder_is_kept(store):
    folder = store.root / cl.FOLDER
    folder.mkdir(parents=True)
    (folder / "Template.md").write_text("# my template\n")
    (folder / "CL-001-resource-contention.md").write_text("# mine\n")
    store.change(proposal(store).id, "approve")
    assert (folder / "Template.md").read_text() == "# my template\n"
    assert (folder / "CL-001-resource-contention.md").read_text() == "# mine\n"
    assert "generated_file_kept" in [e["event"] for e in store.audit.events]


def test_store_drop_edit_retire_and_what_each_state_allows(store):
    a, b = proposal(store), proposal(store, name="Backpressure")
    store.change(b.id, "drop")
    assert [e.id for e in store.pending()] == [a.id]
    edited = store.change(a.id, "edit", {"how": "Version every write."})
    assert edited.how == "Version every write." and edited.state == cl.PROPOSED
    store.change(a.id, "approve")
    with pytest.raises(PermissionError):
        store.change(a.id, "approve")
    with pytest.raises(PermissionError):
        store.change(b.id, "approve")  # a dropped proposal stays dropped
    store.change(a.id, "retire")
    assert store.approved() == [] and not (store.root / cl.FOLDER / "CL-001-resource-contention.md").exists()


def test_store_fields_are_bounded_single_lines_and_masked(store):
    with pytest.raises(ValueError):
        store.propose("", why="x", how="y")
    with pytest.raises(ValueError):
        store.propose("n", why="x" * (cl.MAX_FIELD + 1), how="y")
    entry = store.propose("Line\nbreak", why="a\u200bb", how="h", practices=["p"] * cl.MAX_PRACTICES)
    assert "\n" not in entry.name and len(entry.practices) == cl.MAX_PRACTICES
    masked = cl.ConceptStore(store.path, Audit(), mask=lambda t: t.replace("secret", "[masked]"))
    assert masked.propose("n", why="a secret", how="h").why == "a [masked]"


def test_store_an_unreadable_record_is_never_replaced(store):
    proposal(store)
    store.path.write_text("{not json")
    with pytest.raises(cl.ConceptError):
        proposal(store)
    assert store.path.read_text() == "{not json"


def test_store_cases_are_added_and_kept_to_the_newest(store):
    entry = proposal(store)
    store.change(entry.id, "approve")
    for n in range(cl.MAX_CASES + 2):
        store.add_case(entry.id, f"case {n}")
    cases = store.get(entry.id).cases
    assert len(cases) == cl.MAX_CASES and cases[-1] == f"case {cl.MAX_CASES + 1}"
    assert store.add_case("CL-999", "x") is False  # never raises
    record = json.loads(store.path.read_text())
    assert record["schema"] == 1


def test_store_no_tool_writes_in_the_concept_ledger(tmp_path):
    (tmp_path / "v").mkdir()
    vault = Vault(tmp_path / "v", AuditLog(tmp_path / "a.jsonl"))
    for path in ("Knowledge/Concept_Ledger/CL-001-x.md", "knowledge/concept_ledger/new.md", "Knowledge/Concept_Ledger",
                 "Notes/../Knowledge/Concept_Ledger/x.md"):
        with pytest.raises(VaultError, match="Concept Ledger"):
            vault.writable(path)
    vault.writable("Knowledge/other.md")


# ── T2: one lookup over approved concepts and the shelf ──────────────────────────────────────────

GUIDE = "Knowledge/Best_Practices/Guides/system-design-primer/README.md"


def shelf(root):
    guide = root / GUIDE
    guide.parent.mkdir(parents=True, exist_ok=True)
    guide.write_text("# Rate limiting\nRate limiting an API: a token bucket limits how many requests each client sends per second.\n"
                     "# Optimistic concurrency\nEach write carries a version; a stale version is refused, so concurrent edits "
                     "are never lost.\n# Caching\nCache reads close to the client.\n")
    draft = root / "Knowledge/Best_Practices/Drafts/rate.md"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text("# Rate limiting draft\nA token bucket draft about concurrent edits and versions.\n")
    return shelf_index.ShelfIndex(root)


def test_retrieve_only_approved_concepts_match(store):
    a = proposal(store)
    b = proposal(store, name="Cache stampede", why="Many clients refill one cache key at once.", how="Lock the refill.")
    assert store.matching("concurrent writes lose edits on my notes sync") == []
    store.change(a.id, "approve")
    store.change(b.id, "approve")
    found = store.matching("several writers lose edits on one shared resource")
    assert [c.id for c in found] == [a.id]
    store.change(a.id, "retire")
    assert store.matching("several writers lose edits on one shared resource") == []


def test_retrieve_a_concept_is_found_by_meaning_without_shared_words(store):
    # Live check 12-22: "two phones adding and removing items offline" shared no words with CL-001 (0.52 by meaning on
    # the local embedder), so it was never offered. The user's decision: match by meaning and by words.
    a = proposal(store)
    b = proposal(store, name="Cache stampede", why="Many clients refill one cache key at once.", how="Lock the refill.")
    store.change(a.id, "approve")
    store.change(b.id, "approve")
    query = "two phones adding and removing shopping items offline, nothing dropped on reconnect"
    near = {cl._concept_text(store.approved()[0]): [1.0, 0.0], cl._concept_text(store.approved()[1]): [0.0, 1.0]}
    meaning = lambda texts: [near.get(t, [0.6, 0.8]) for t in texts]  # the task: 0.6 to the first, 0.8 to the second
    assert store.matching(query) == []  # no shared words
    assert [c.id for c in store.matching(query, 2, meaning)] == [b.id, a.id]  # both clear 0.5, the nearer first
    far = lambda texts: [near.get(t, [0.3, 0.2]) for t in texts]  # 0.83 and 0.55 after normalising: both above the floor
    unrelated = lambda texts: [near.get(t, [0.4, -0.9]) for t in texts]  # 0.41 and below: under the floor
    assert len(store.matching(query, 2, far)) == 2
    assert store.matching(query, 2, unrelated) == []
    # A word match is still offered when its meaning score is low, first; a meaning match joins it.
    words = "several writers lose edits on one shared resource"
    assert [c.id for c in store.matching(words, 2, lambda texts: [near.get(t, [0.0, 1.0]) for t in texts])] == [a.id, b.id]
    assert store.matching(query, 2, lambda texts: None) == []  # the embedder down: words only, as before


def test_retrieve_a_word_match_keeps_its_place_on_a_small_model(store):
    # Code review 12-22: sorted by meaning alone, a loose meaning-only match took the one slot from a word match.
    a = proposal(store)
    b = proposal(store, name="Cache stampede", why="Many clients refill one cache key at once.", how="Lock the refill.")
    store.change(a.id, "approve")
    store.change(b.id, "approve")
    near = {cl._concept_text(store.approved()[0]): [1.0, 0.0], cl._concept_text(store.approved()[1]): [0.0, 1.0]}
    meaning = lambda texts: [near.get(t, [0.45, 0.89]) for t in texts]  # 0.45 to the word match, 0.89 to the other
    words = "several writers lose edits on one shared resource"
    assert [c.id for c in store.matching(words, 1, meaning)] == [a.id]
    assert [c.id for c in store.matching(words, 2, meaning)] == [a.id, b.id]


def test_retrieve_concept_vectors_are_kept_and_a_failed_embedder_rests(store, monkeypatch):
    # Code review 12-22: every turn embedded every approved concept again, and a slow embedder was waited on each turn.
    for name in ("Merge edits", "Cache stampede", "Retry storms"):
        store.change(proposal(store, name=name).id, "approve")
    asked: list[list[str]] = []

    def embedder(texts):
        asked.append(texts)
        return [[1.0, 0.0] for _ in texts]

    store.matching("two phones offline", 2, embedder)
    store.matching("two phones offline again", 2, embedder)
    assert [len(t) for t in asked] == [4, 1]  # three concepts and the task, then the task alone
    clock = [1000.0]
    monkeypatch.setattr(cl, "monotonic", lambda: clock[0])
    failed: list[list[str]] = []
    store.change(proposal(store, name="New one").id, "approve")
    assert store.matching("two phones offline", 2, lambda texts: failed.append(texts)) == []  # None: words only
    store.matching("two phones offline", 2, lambda texts: failed.append(texts))
    assert len(failed) == 1  # resting: not asked again
    clock[0] += cl.EMBED_COOLDOWN + 1
    assert len(store.matching("two phones offline", 2, embedder)) == 2  # asked again after the rest


def test_retrieve_the_shelf_finds_the_section_and_leaves_drafts_out(tmp_path):
    index = shelf(tmp_path)
    found = index.search("concurrent edits lost, stale version", 2)
    assert [(p.path, p.heading) for p in found] == [(GUIDE, "Optimistic concurrency")]
    assert index.search("weather in Paris", 2) == []


def test_retrieve_one_passage_per_file_and_a_changed_guide_is_read_again(tmp_path):
    index = shelf(tmp_path)
    assert len(index.search("token bucket rate limiting requests client", 2)) == 1
    guide = tmp_path / GUIDE
    guide.write_text(guide.read_text() + "# Backpressure\nA queue that pushes back on producers when consumers lag.\n")
    import os
    os.utime(guide, ns=(1, 1))
    assert [p.heading for p in index.search("queue producers consumers lag backpressure", 2)] == ["Backpressure"]


def test_retrieve_the_section_fits_the_budget_and_names_its_sources(store, tmp_path):
    store.change(proposal(store).id, "approve")
    store.change(proposal(store, name="Lost update", why="Two clients edit the same note and the later save wins.",
                          how="Version each note.").id, "approve")
    index = shelf(store.root)
    query = "several clients edit the same note at once and lose edits; stale version writes"
    alike = lambda texts: [[1.0, 0.0]] * len(texts)  # the local embedder finds both concepts near the task
    assert len(cl.synthesis_section(query, store, index, small=False).concepts) == 1  # by words alone: one
    big = cl.synthesis_section(query, store, index, small=False, embedder=alike)
    small = cl.synthesis_section(query, store, index, small=True, embedder=alike)
    assert len(big.offered) == 3 and len(small.offered) == 2  # two concepts and the one matching guide; then 1 + 1
    assert all(s in big.text for s in big.offered)
    assert f"[Source: {GUIDE}]" in big.text and "[Source: Knowledge/Concept_Ledger/CL-00" in big.text
    assert len(small.text) < len(big.text) <= cl.SECTION_CHARS
    assert cl.synthesis_section("", store, index, small=False).text == ""


# ── T3: the Synthesis section in Aura's prompt ────────────────────────────────────────────────────

from conftest import make_aura
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

TASK = ("I'm building a small Python web API that syncs my notes between my Mac and my phone. Several clients can hit "
        "it at once, and I want rate limiting so one client can't lose other clients' edits. How should I design this?")


@pytest.mark.parametrize("text, complex_", [
    (TASK, True), ("/plan sort my receipts by month", True), ("Plan: sort my receipts by month", True),
    ("How should I structure the database schema for a small app that tracks my reading list and notes?", True),
    ("What time is it?", False), ("How are you?", False), ("design", False),
    ("Can you read my notes file and tell me what it says about the trip next week to Denver?", False)])
def test_prompt_only_a_complex_task_gets_the_synthesis(text, complex_):
    assert cl.needs_synthesis(text) is complex_


def seeded(settings):
    aura, model = make_aura(settings, AIMessage("ok"), AIMessage("ok"))
    concept = aura.toolbox.concepts.propose("Lost update", why="Two clients edit one note and the later save wins.",
                                            how="Version each note; refuse a stale write.")
    aura.toolbox.concepts.change(concept.id, "approve")
    shelf(aura.toolbox.vault.root)
    return aura, model


def test_prompt_a_complex_mac_turn_gets_the_section_and_is_marked_private(settings):
    aura, model = seeded(settings)
    list(aura.stream(TASK))
    prompt = model.agent_calls()[0][0].text
    assert cl.HEADING in prompt and "[Source: Knowledge/Concept_Ledger/CL-001-lost-update.md]" in prompt
    assert f"[Source: {GUIDE}]" in prompt
    # The block's four lines go with the user's message, not the system prompt (live check 12-22: last in the system
    # prompt, they left Gemma 4 12B on oMLX looping empty thoughts in every replay; with the message, 4 of 4 answered).
    assert "Conflicts:" not in prompt and "Begin your answer" not in prompt
    sent = model.agent_calls()[0][-1]
    assert sent.text.startswith(TASK) and sent.text.endswith(cl.FORMAT)
    saved = [m for m in aura._agent.get_state(aura._config).values["messages"] if isinstance(m, HumanMessage)]
    assert saved[-1].text == TASK  # the note is sent, never kept
    assert aura._conversation_taint() is not None
    offered = [e for e in aura.toolbox.audit.entries() if e["event"] == "synthesis_offered"]
    assert offered and offered[-1]["sources"][0].startswith("Knowledge/Concept_Ledger/") and "text" not in offered[-1]


def test_prompt_the_format_rides_with_the_users_message_after_a_tool_too(settings):
    from conftest import call, tool_turn

    aura, model = make_aura(settings, tool_turn(call("list_vault")), AIMessage("ok"))
    concept = aura.toolbox.concepts.propose("Lost update", why="Two clients edit one note and the later save wins.",
                                            how="Version each note; refuse a stale write.")
    aura.toolbox.concepts.change(concept.id, "approve")
    shelf(aura.toolbox.vault.root)
    list(aura.stream(TASK))
    first, second = model.agent_calls()[:2]
    assert isinstance(second[-1], ToolMessage)  # the second call answers after the tool's result
    for calls in (first, second):
        asked = [m for m in calls if isinstance(m, HumanMessage)][-1]
        assert asked.text.endswith(cl.FORMAT)
    list(aura.stream("What time is it?"))
    assert not any(m.text.endswith(cl.FORMAT) for m in model.agent_calls()[-1] if isinstance(m, HumanMessage))


def test_prompt_a_quick_question_and_a_slack_turn_get_nothing(settings):
    aura, model = seeded(settings)
    list(aura.stream("What time is it?"))
    list(aura.stream(TASK, origin="slack"))
    assert all(cl.HEADING not in calls[0].text for calls in model.agent_calls())
    assert aura._conversation_taint() is None


def test_prompt_the_section_is_left_out_when_the_turn_cant_be_marked_private(settings, monkeypatch):
    aura, model = seeded(settings)
    monkeypatch.setattr(aura, "_taint_conversation", lambda by: (_ for _ in ()).throw(OSError("disk")))
    list(aura.stream(TASK))
    assert cl.HEADING not in model.agent_calls()[0][0].text


# ── T4: check the reply and flag ──────────────────────────────────────────────────────────────────

from aura import synthesis_check as sc

CONCEPT_PATH = "Knowledge/Concept_Ledger/CL-001-lost-update.md"
BLOCK = (f"**Why:** concurrent writes, not load, lose edits.\n**How:** version each note.\n"
         f"**Best practices:** optimistic concurrency [Source: {GUIDE}]; [Source: {CONCEPT_PATH}]\n**Conflicts:** none\n\n"
         "Here is the design…")


def checked(settings, reply, *before):
    aura, _ = make_aura(settings, *before, AIMessage(reply), AIMessage("ok"))
    concept = aura.toolbox.concepts.propose("Lost update", why="Two clients edit one note and the later save wins.",
                                            how="Version each note; refuse a stale write.")
    aura.toolbox.concepts.change(concept.id, "approve")
    shelf(aura.toolbox.vault.root)
    text = "".join(e.text for e in aura.stream(TASK) if hasattr(e, "text"))
    return aura, text, [e for e in aura.toolbox.audit.entries() if e["event"] == "synthesis_checked"]


def test_check_a_good_block_passes_and_the_cited_concept_gains_a_case(settings):
    aura, text, events = checked(settings, BLOCK)
    assert sc.MARK not in text and events[-1]["outcome"] == "ok"
    cases = aura.toolbox.concepts.get("CL-001").cases
    assert len(cases) == 1 and "notes" in cases[0]


def test_check_a_missing_block_is_flagged_under_the_reply(settings):
    aura, text, events = checked(settings, "Use Flask-Limiter with 10 requests a minute.")
    assert text.endswith(f"**{sc.MARK}** this answer has no Synthesis block (Why, How, Best practices, Conflicts).")
    assert events[-1]["outcome"] == "flagged" and events[-1]["missing"] == ["Why", "How", "Best practices", "Conflicts"]
    assert aura.toolbox.concepts.get("CL-001").cases == []


def test_check_a_source_nobody_offered_is_flagged(settings):
    reply = BLOCK.replace(GUIDE, "Knowledge/Best_Practices/Guides/made-up/RATE.md")
    _, text, events = checked(settings, reply)
    assert "`Knowledge/Best_Practices/Guides/made-up/RATE.md`" in text and sc.MARK in text
    assert events[-1]["unoffered"] == 1


def test_check_a_file_she_opened_this_turn_may_be_cited(settings):
    other = "Knowledge/Best_Practices/Guides/owasp/REST.md"
    from conftest import call, tool_turn
    reply = BLOCK.replace(GUIDE, other).replace(f"; [Source: {CONCEPT_PATH}]", "")
    aura, _ = make_aura(settings, tool_turn(call("read_file", path=other)), AIMessage(reply))
    (aura.toolbox.vault.root / other).parent.mkdir(parents=True)
    (aura.toolbox.vault.root / other).write_text("# REST\nVersion resources.\n")
    text = "".join(e.text for e in aura.stream(TASK) if hasattr(e, "text"))
    assert sc.MARK not in text, text


def test_check_parses_the_block_loosely_but_needs_all_four_lines():
    assert sc.missing_lines("Why: a\nHow: b\nBest practices: none found on the shelf\nConflicts: none") == []
    assert sc.missing_lines("### Why\n- **Why** - a\n**How**: b\n1. Best Practices: c\nConflicts — none") == []
    assert sc.missing_lines("Why: a\nHow: b") == ["Best practices", "Conflicts"]
    assert sc.cited("x [Source: a/b.md] y [source:  c d.md ]") == ["a/b.md", "c d.md"]


# ── T5: proposals and the user's decision ─────────────────────────────────────────────────────────


def test_propose_a_concept_with_the_same_name_refines_the_approved_one(store):
    first = proposal(store)
    store.change(first.id, "approve")
    store.add_case(first.id, "2026-12-20: sync API")
    again = proposal(store, how="Version each write and merge on the client.")
    assert again.refines == first.id and again.state == cl.PROPOSED
    store.change(again.id, "approve")
    assert store.get(first.id).state == cl.RETIRED
    assert [c.id for c in store.approved()] == [again.id] and "2026-12-20: sync API" in store.get(again.id).cases


def test_propose_a_second_proposal_of_the_same_name_is_refused(store):
    proposal(store)
    with pytest.raises(ValueError, match="CL-001"):
        proposal(store, how="Something else.")


def test_propose_the_tool_proposes_only_and_says_who_approves(store):
    (tool,) = cl.concept_tools(store)
    out = tool.invoke({"name": "Lost update", "why": "Two clients edit one note.", "how": "Version each note.",
                       "practices": [f"Optimistic concurrency [Source: {GUIDE}]"]})
    assert "CL-001" in out and "your user approves" in out and store.approved() == []
    assert "can't" in tool.invoke({"name": "", "why": "w", "how": "h"})


def test_propose_the_tool_takes_one_practice_given_as_text(store):
    # Live check 12-21 on Gemma 4 12B: `practices` came as one string, the call failed validation and the model
    # answered nothing after the error.
    (tool,) = cl.concept_tools(store)
    out = tool.invoke({"name": "Merge concurrent edits", "why": "Two writes race.", "how": "Merge, never overwrite.",
                       "practices": f"Optimistic concurrency [Source: {GUIDE}]\nVersion vectors"})
    assert "CL-001" in out
    assert store.pending()[0].practices == [f"Optimistic concurrency [Source: {GUIDE}]", "Version vectors"]


def test_propose_routes_let_only_the_user_decide(settings):
    from fastapi.testclient import TestClient
    from test_server import AUTH, TOKEN, FakeKeeper

    from aura.server import create_app

    aura, _ = make_aura(settings)
    concept = aura.toolbox.concepts.propose("Lost update", why="w", how="h")
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1", headers=AUTH)
    assert [c["id"] for c in client.get("/v1/concepts").json()["pending"]] == [concept.id]
    url = f"/v1/concepts/{concept.id}"
    edited = client.post(url, json={"action": "approve", "edits": {"how": "Version each note."}}).json()["concept"]
    assert edited["state"] == "approved" and edited["how"] == "Version each note."
    assert client.get("/v1/concepts").json()["approved"][0]["id"] == concept.id
    assert client.post(url, json={"action": "approve"}).status_code == 409
    assert client.post("/v1/concepts/CL-999", json={"action": "drop"}).status_code == 404
    assert client.post(url, json={"action": "edit", "edits": {"why": "x" * 600}}).status_code == 422
    assert client.post(url, json={"action": "edit", "edits": {"state": "approved"}}).status_code == 422
    assert TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1").get("/v1/concepts").status_code == 401


def test_propose_the_tool_is_offered_on_a_synthesis_turn_only(settings):
    aura, _ = seeded(settings)
    list(aura.stream("What time is it?"))
    assert "propose_concept" not in aura._visible_tool_names
    list(aura.stream(TASK))
    assert "propose_concept" in aura._visible_tool_names


# ── fixes from the code review (2026-12-21) ──────────────────────────────────────────────────────


def test_check_a_source_named_inside_an_offered_concept_may_be_cited(store, tmp_path):
    inner = "Knowledge/Best_Practices/Guides/other/x.md"
    store.change(proposal(store, practices=[f"Optimistic concurrency [Source: {inner}]"]).id, "approve")
    found = cl.synthesis_section("several writers lose edits on one shared resource", store, None, small=False)
    assert inner in found.offered and found.concept_paths == ["Knowledge/Concept_Ledger/CL-001-resource-contention.md"]


@pytest.mark.parametrize("budget, small", [(None, False), (200_000, False), (32_768, True), (8_192, True)])
def test_prompt_a_cloud_model_gets_the_full_section(settings, budget, small):
    aura, _ = seeded(settings)
    aura._budget = budget
    aura._synthesis_turn = True
    list(aura.stream(TASK))
    offered = [e for e in aura.toolbox.audit.entries() if e["event"] == "synthesis_offered"]
    assert offered[-1]["small"] is small


def test_prompt_a_turn_that_cards_keeps_its_synthesis_for_resume(settings, monkeypatch):
    from conftest import call, tool_turn

    from aura.brain import ApprovalNeeded
    aura, model = make_aura(settings, tool_turn(call("write_file", path="Notes/x.md", content="c")), AIMessage("done"))
    shelf(aura.toolbox.vault.root)
    events = list(aura.stream(TASK))
    assert any(isinstance(e, ApprovalNeeded) for e in events)
    assert aura._synthesis_turn and aura._synthesis is not None
    list(aura.resume([True]))
    assert cl.HEADING in model.agent_calls()[-1][0].text
    assert not aura._synthesis_turn  # the turn has ended


def test_store_more_practices_than_allowed_are_refused_not_cut(store):
    with pytest.raises(ValueError, match="at most"):
        proposal(store, practices=[f"p{n}" for n in range(cl.MAX_PRACTICES + 1)])
    entry = proposal(store)
    with pytest.raises(ValueError):
        store.change(entry.id, "edit", {"practices": [f"p{n}" for n in range(cl.MAX_PRACTICES + 1)]})


def test_retrieve_a_pipe_or_a_link_on_the_shelf_is_skipped(tmp_path):
    import os
    index = shelf(tmp_path)
    notes = tmp_path / "Knowledge/Best_Practices/Notes"
    notes.mkdir(parents=True)
    os.mkfifo(notes / "pipe.md")
    outside = tmp_path / "secret.md"
    outside.write_text("# Secret\nconcurrent edits stale version private\n")
    (notes / "link.md").symlink_to(outside)
    found = index.search("concurrent edits lost, stale version", 2)
    assert [p.path for p in found] == [GUIDE]


def test_check_after_compaction_counts_earlier_reads_and_never_the_summary(settings):
    from langchain_core.messages import HumanMessage

    from aura.concepts import Synthesis
    seen = []
    check = sc.SynthesisCheck(lambda event, **f: seen.append(f), lambda: Synthesis("x", [CONCEPT_PATH], ["CL-001"], [CONCEPT_PATH]),
                              lambda i, c: seen.append(c) or True, known=lambda: [GUIDE])
    messages = [HumanMessage(TASK), HumanMessage("Here is a summary", additional_kwargs={"lc_source": "summarization"}),
                AIMessage(BLOCK)]
    assert check.after_model({"messages": messages}, None) is None
    assert seen[0].endswith(TASK[:30]) or TASK[:40] in seen[0]
    assert seen[-1]["outcome"] == "ok"


def test_prompt_a_complex_task_with_nothing_on_the_shelf_gets_no_section_and_no_flag(settings):
    aura, model = make_aura(settings, AIMessage("Compared."))
    text = "".join(e.text for e in aura.stream(TASK) if hasattr(e, "text"))
    assert cl.HEADING not in model.agent_calls()[0][0].text and sc.MARK not in text
    assert aura._conversation_taint() is None


@pytest.mark.parametrize("block, flagged", [
    ("Why: a\nHow: b\nBest practices: Use a middleware; consider Flask-Limiter.\nConflicts: None.", True),
    (f"Why: a\nHow: b\nBest practices: optimistic concurrency [Source: {GUIDE}]\nConflicts: none", False),
    (f"Why: a\nHow: b\nBest practices:\n- versions [Source: {GUIDE}]\nConflicts: none", False),
    ("Why: a\nHow: b\nBest practices: none found on the shelf\nConflicts: none", False),
    ("**Why:** a\n**How:** b\n**Best practices:** None apply.\n**Conflicts:** none", False)])
def test_check_a_practice_without_its_source_is_flagged(block, flagged):
    """The live check (2026-12-21): a full block whose practices named Flask-Limiter and cited nothing passed."""
    assert sc.unsourced_practices(block) is flagged
