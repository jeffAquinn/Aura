"""Private Synthesis, including failures at the disk and approval boundaries."""
import json

import pytest
from test_intent_store import record

from aura.audit import AuditLog
from aura.intent_store import IntentStore, digest
from aura.synthesis import Synthesis
from aura.tools.vault import Vault


@pytest.fixture
def library(tmp_path):
    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit"))
    vault.ensure_exists()
    (vault.root / "notes.md").write_text("Observation A. Counterexample B.")
    store = IntentStore(tmp_path, digest(str(vault.root))[:24], vault.audit)
    return Synthesis(store, vault), store.save(record())


def note(lib, ref, parents=(), text="Analogy only"):
    return lib.research(ref, topics=["physics"], finding=text, kind="analogy",
                        citations={"notes.md": "Observation A."}, counterevidence=["Counterexample B."],
                        parents=parents)


def accept(lib, item):
    verified = lib.verify(item)
    return lib.accept(verified, confirmation=verified["digest"])


def test_replay_and_revision(library):
    lib, ref = library
    candidate = note(lib, ref)
    assert note(lib, ref) == candidate
    verified = lib.verify(candidate)
    with pytest.raises(ValueError):
        lib.accept(verified, confirmation=candidate["digest"])
    item = lib.accept(verified, confirmation=verified["digest"])
    assert item == lib.accept(verified, confirmation=verified["digest"])
    lib = Synthesis(lib.records, lib.vault)
    result = lib.reuse(item)
    assert result["resolution"] == record()
    assert result["evidence"]["counterevidence"] == ["Counterexample B."]
    assert lib.find(trace=ref["trace"], root="Why1", topic="physics") == [item]
    revised = record()
    revised["resolution"]["revision"] += 1
    lib.records.save(revised, ref["digest"])
    assert lib.status(item) == "reconciliation"
    with pytest.raises(ValueError):
        lib.reuse(item)


def test_nested_tamper_and_reverse_lookup(library):
    lib, ref = library
    child = accept(lib, note(lib, ref))
    parent = accept(lib, note(lib, ref, [child], "Another analogy"))
    assert {p["id"] for p in lib.dependents("notes.md")} == {child["id"], parent["id"]}
    folder = lib.store.root / child["id"] / str(child["version"])
    (folder / "evidence.json").write_text("{}")
    assert lib.status(child) == lib.status(parent) == "quarantined"
    with pytest.raises(ValueError):
        lib.reuse(parent)


def test_reviewed_ship_survives_cleanup(settings):
    from test_ship_gate import intent_forward

    agent, _, s, cfg = intent_forward(settings)
    agent.decide("terminal", [True])
    agent.stop("terminal")
    lib = Synthesis(agent.intent.store, agent.vault)
    item, = lib.find(workflow=s.ledger.id)
    package = lib.reuse(item)
    assert package["manifest"]["commit"] in agent.ships.all()
    assert package["evidence"]["plan"] == s.plan_digest
    assert len(package["evidence"]["checks"][0]["verdicts"]) == 3
    assert package["resolution"]["resolution"]["Trace_ID"] == s.intent_ref["trace"]
    (cfg.data_dir / "hol-workflows" / s.root.name / "workflow.json").unlink()
    assert lib.status(item) == "quarantined"


def test_crash_before_anchor_cannot_promote_or_duplicate(library, monkeypatch):
    lib, ref = library
    item = lib.verify(note(lib, ref))
    with monkeypatch.context() as patch:
        patch.setattr(lib.records.audit, "record", lambda *a, **kw: None)
        with pytest.raises(ValueError):
            lib.accept(item, confirmation=item["digest"])
    with pytest.raises(ValueError, match="Unanchored"):
        lib.accept(item, confirmation=item["digest"])
    assert not lib.find(state="accepted")


def test_missing_log_and_forged_version(library):
    lib, ref = library
    item = accept(lib, note(lib, ref))
    for bad in (dict(item, project="foreign"), dict(item, version=1), dict(item, id="../outside")):
        assert lib.status(bad) == "quarantined"
    lib.records.audit.path.unlink()
    assert lib.status(item) == "quarantined"


def test_source_change_and_supersession(library):
    lib, ref = library
    first = accept(lib, note(lib, ref))
    second = accept(lib, note(lib, ref, [first], "Dependent finding"))
    retired = lib.supersede(first)
    assert lib.status(retired) == "superseded"
    assert lib.status(second) == "reconciliation"
    with pytest.raises(ValueError):
        lib.reuse(second)
    other = accept(lib, note(lib, ref, text="Fresh"))
    (lib.vault.root / "notes.md").write_text("Changed")
    assert lib.status(other) == "reconciliation"


def test_citations_scope_and_masking(library):
    lib, ref = library
    for citations in ({}, {"notes.md": "Unsupported"}, {"other.md": "Other"}):
        with pytest.raises(ValueError):
            lib.research(ref, topics=["Notes"], finding="Unsupported", kind="hypothesis", citations=citations)
    item = note(lib, ref, text="Bearer ABCDEFGHIJKLMNOPQRSTUV")
    assert "ABCDEFGHIJKLMNOPQRSTUV" not in json.dumps(lib.inspect(item))
    with pytest.raises(ValueError):
        lib.reuse(item)


@pytest.mark.parametrize("agreement", [False, True])
def test_recipe_needs_acceptance_and_revalidation(settings, monkeypatch, agreement):
    from dataclasses import replace

    from langchain_core.messages import AIMessage
    from test_creative_path import _enforced, _path

    from aura.path_checks import CheckResult
    from aura.path_planner import Path

    settings = replace(settings, success_agreement=agreement)
    aura, goal = _enforced(settings, monkeypatch, AIMessage("Waiting"))
    store = aura.toolbox.plans
    policy = store.intent_policy
    lib = Synthesis(policy.records, policy.vault)
    step = {"does": "Read notes.md", "tool": "read_file", "done_when": "Notes read", "covers": ["C1"]}
    path = _path([step], goal)
    path.criteria[0] = {"kind": "file_exists", "path": "notes.md"}
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: path)
    with monkeypatch.context() as first_run:  # agreed then, when its criterion was still to be reached
        first_run.setattr("aura.path_checks.agreement", lambda *said: ({"includes": ["a"], "excludes": ["b"]}, []))
        list(aura.stream(goal))
        list(aura.resume([True]))
    plan = store.active()[-1]
    plan.start("s1")
    passed = CheckResult("passed", "OK")
    plan.finish("s1", "done", "Read", evidence="call-1", check=passed, criteria=[passed])
    store.save(plan)
    item, = lib.find(kind="recipe", state="verified")
    record = policy.records.current(plan.intent["reference"])
    assert not list(lib.recipes(record, 1))
    accepted = lib.accept(item, confirmation=item["digest"])
    monkeypatch.setattr(Synthesis, "_fingerprint", lambda *args: pytest.fail("Read before approval"))
    rejected = Path(goal, "", [], [], source="rejected", rejected=("invalid",))
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: rejected)
    card = list(aura.stream(goal))[-1]
    assert card.actions[0].plan["intent"]["recipe"] == accepted
    lib.supersede(accepted)
    list(aura.resume([True]))
    assert not store.active()


def test_transitive_source_index_and_analogy(library):
    from uuid import uuid4

    lib, _ = library
    data = record()
    data["resolution"]["Trace_ID"] = str(uuid4())
    data["sources"]["target"] = "Read physics.md and psychology.md so that edits are traceable"
    ref = lib.records.save(data)
    (lib.vault.root / "physics.md").write_text("Physical observation")
    (lib.vault.root / "psychology.md").write_text("Behavioral observation")
    first = {"physics.md": "Physical observation"}
    second = {"psychology.md": "Behavioral observation"}
    with pytest.raises(ValueError, match="all sources"):
        lib.research(ref, topics=["notes"], finding="A possibility", kind="analogy", citations=first)
    source = accept(lib, lib.research(ref, topics=["notes"], finding="Different mechanisms",
                                      kind="counterevidence", citations=first))
    derived = accept(lib, lib.research(ref, topics=["notes"], finding="One pattern",
                                       kind="hypothesis", citations=second, parents=[source]))
    assert {p["id"] for p in lib.dependents("physics.md")} == {source["id"], derived["id"]}
    analogy = accept(lib, lib.research(ref, topics=["notes"], finding="Possible resemblance",
                                       kind="analogy", citations={**first, **second},
                                       counterevidence=["Different mechanisms"]))
    preview = lib.markdown(analogy)
    assert "Analogy" in preview and "Different mechanisms" in preview and "psychology.md" in preview
    assert not list(lib.vault.root.glob("*summary*"))
    (lib.vault.root / "physics.md").write_text("A new observation")
    assert lib.status(derived) == "reconciliation"


def test_depth_and_invalid_parent(library):
    lib, ref = library
    candidate = note(lib, ref)
    with pytest.raises(ValueError):
        note(lib, ref, [candidate])
    parent = accept(lib, candidate)
    with pytest.raises(ValueError):
        note(lib, ref, [{**parent, "digest": "0" * 64}])
    for i in range(6):
        parent = accept(lib, note(lib, ref, [parent], f"Finding {i}"))
    with pytest.raises(ValueError, match="graph exceeds"):
        note(lib, ref, [parent], "Too deep")


def test_unreviewed_ship_does_not_create_a_package(settings):
    from test_ship_gate import intent_forward

    agent, _, s, _ = intent_forward(settings)
    ticket = next(iter(s.ledger.tickets.values()))
    ticket.override = "user overrode review"
    s.ledger.note("review", "note", "recorded", "", "override")
    agent.decide("terminal", [True], override="user overrode review")
    assert not next(iter(agent.ships.all().values()))["reviewed"]
    assert not Synthesis(agent.intent.store, agent.vault).find()


def test_simultaneous_acceptance_creates_one_version(library):
    from concurrent.futures import ThreadPoolExecutor

    lib, ref = library
    verified = lib.verify(note(lib, ref))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: lib.accept(verified, confirmation=verified["digest"]), range(2)))
    assert results[0] == results[1]
    assert lib.find(state="accepted") == results[:1]
    assert len([e for e in lib.records.audit.recent(20) if e["event"] == "plan_synthesis_anchor"]) == 3


def test_operator_review_uses_exact_digest_and_never_writes_to_vault(library, monkeypatch, capsys):
    import sys
    from types import SimpleNamespace

    from aura.config import Settings
    from aura.synthesis import main

    lib, ref = library
    settings = SimpleNamespace(audit_log=lib.records.audit.path, data_dir=lib.data, vault_dir=lib.vault.root,
                               start_problem=lambda: None)  # its places are fine: not what this test is about
    monkeypatch.setattr(Settings, "from_env", lambda: settings)
    candidate = note(lib, ref)

    def command(action, *args):
        monkeypatch.setattr(sys, "argv", ["synthesis", action, candidate["id"], *args])
        main()
        return capsys.readouterr().out

    verified = json.loads(command("verify"))
    assert json.loads(command("inspect"))["reference"] == verified
    with pytest.raises(SystemExit):
        command("accept", "--confirm", candidate["digest"])
    accepted = json.loads(command("accept", "--confirm", verified["digest"]))
    assert lib.status(accepted) == "accepted"
    assert accept(lib, note(lib, ref)) == accepted
    assert "Counterexample B." in command("markdown")
    assert {p.name for p in lib.vault.root.iterdir()} == {"notes.md"}
    (lib.store.root / accepted["id"] / "3" / "manifest.json").unlink()
    assert lib.find() == [accepted] and lib.status(accepted) == "quarantined"
    with pytest.raises(SystemExit):
        command("markdown")


def test_forbidden_research_read_is_held_before_opening_notes(library, monkeypatch):
    from uuid import uuid4

    lib, _ = library
    data = record()
    data["resolution"]["Trace_ID"] = str(uuid4())
    data["resolution"]["Resolution_Matrix"][0].update(
        exclusion=True, predicate={"op": "forbid", "tool": "read_file"})
    ref = lib.records.save(data)
    monkeypatch.setattr(lib, "_source", lambda name: pytest.fail("read was prohibited"))
    with pytest.raises(ValueError, match="prohibited read"):
        note(lib, ref)
