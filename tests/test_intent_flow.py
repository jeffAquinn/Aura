"""Phase 7. Exercise real approval and storage boundaries with synthetic objectives."""

import json
from unittest.mock import Mock

import pytest
from test_neo_plan_approval import bound_proposal

from aura import intent
from aura.hol_agent import HolAgentError


def test_public_access_and_latency_are_independent():
    manager = Mock()
    manager.run_json.side_effect = RuntimeError("stop after intake")
    with pytest.raises(RuntimeError):
        intent.resolve(manager, "Create a public API that responds in under 100 ms.")
    rows = json.loads(manager.run_json.call_args.args[1]["constraints"])
    assert [r["scope"] for r in rows] == ["access", "latency"]
    assert rows[1]["predicate"] == {"op": "lt", "unit": "ms", "value": 100}


def test_revision_names_affected_tickets_and_invalidates_the_card(settings):
    agent, _, session, _ = bound_proposal(settings)
    card = agent.plan_view("terminal")
    original = agent.intent.manager().run_json

    def revised(name, args):
        result = original(name, args)
        result["Nested_Whys"][1]["text"] = "users can compare revisions"
        return result

    agent.intent.manager().run_json = revised
    view = agent.clarify_plan("terminal", session.root.name, 1, card["intent"]["ack"],
                              "Build wc so that users can compare revisions")
    assert view["intent"]["changed"] == ["C1"]
    assert view["intent"]["affected_tickets"] == [0, 1]
    with pytest.raises(HolAgentError):
        agent.decide_plan("terminal", card["digest"], True, card["intent"]["ack"])
    assert not session.ledger.tickets


def replay(number):
    from pathlib import Path

    sample = json.loads((Path(__file__).parent / "fixtures/intent/release.json").read_text())[number - 1]
    manager = Mock()
    manager.run_json.return_value = sample["resolution"]
    record = intent.resolve(manager, sample["sources"]["target"], trace=sample["resolution"]["Trace_ID"])
    assert record == sample
    return record


def test_measurement_must_be_confirmed_and_strict():
    unresolved = replay(1)["resolution"]
    assert unresolved["status"] == "needs_clarification" and not unresolved["Root_Intent_Map"]
    assert unresolved["Conflict_Report"][0]["question"] == "Which percentile and load?"
    assert all(r["strength"] == "hard" for r in unresolved["Resolution_Matrix"])
    confirmed = replay(2)
    conditions = {"percentile": 95, "requests_per_second": 50}
    assert intent.latency_passes(confirmed, **conditions, milliseconds=99.99)
    for ms in (100, 101, -1, float("nan"), True):
        assert not intent.latency_passes(confirmed, **conditions, milliseconds=ms)
    assert not intent.latency_passes(confirmed, percentile=90, requests_per_second=50, milliseconds=1)
    assert not intent.latency_passes(confirmed, percentile=95, requests_per_second=10, milliseconds=1)


def test_privacy_conflict_and_infeasible_requests_stay_blocked():
    from aura.intent_plans import IntentPolicy

    conflict = replay(3)["resolution"]
    assert conflict["status"] == "conflict"
    assert [r["state"] for r in conflict["Resolution_Matrix"]] == ["open", "open"]
    assert conflict["Conflict_Report"][0]["question"] == "Should everyone see the records, or only a public proof?"
    assert replay(4)["resolution"]["status"] == "resolved"
    unsupported = replay(5)["resolution"]
    message = IntentPolicy.question(Mock(), "thread", {}, unsupported)
    assert "Transmission takes time." in message and "Which nonzero bound" in message
    assert unsupported["Resolution_Matrix"][0]["predicate"] == {}


def test_trace_round_trip_after_cleanup_and_duplicate_approval(settings):
    from test_ship_gate import intent_forward

    from aura.synthesis import Synthesis

    agent, _, session, cfg = intent_forward(settings)
    agent.decide("terminal", [True])
    agent.stop("terminal")
    library = Synthesis(agent.intent.store, agent.vault)
    commit, = agent.ships.all()
    item, = library.find(commit=commit)
    package = library.reuse(item)
    e = package["evidence"]
    check, = e["checks"]
    assert len(check["verdicts"]) == 3 and e["plan"] == session.plan_digest
    workflow = cfg.data_dir / "hol-workflows" / session.root.name / "workflow.json"
    ledger = json.loads(workflow.read_text())
    final = next(row for row in ledger["evidence"] if row["id"] == check["final"])
    assert final["snapshot"] == e["snapshot"] and final["command"] == check["command"]
    result = package["resolution"]["resolution"]
    row, = result["Resolution_Matrix"]
    assert row["constraint"] in check["constraints"]
    root, = row["roots"]
    goal = next(n["text"] for n in result["Nested_Whys"] if n["id"] == root)
    assert goal in package["resolution"]["sources"]["target"]
    assert library.find(trace=result["Trace_ID"], root=root, ticket=check["ticket"]) == [item]
    agent.audit.record("hol_intent_bound", session=session.root.name, workflow=ledger["id"],
                       binding=next(x["binding"] for x in agent.audit.recent(200)
                                    if x["event"] == "hol_intent_bound"), by="user", plan=e["plan"])
    assert library.status(item) == "quarantined"


@pytest.mark.parametrize("actor", ["aura", "neo"])
def test_no_duplicate_or_forged_approval(settings, actor):
    from test_ship_gate import intent_forward

    from aura.intent_store import digest

    agent, _, session, _ = intent_forward(settings)
    ledger = session.ledger
    agent.intent.verify_ledger(ledger)
    agent.audit.record("hol_intent_bound", session=session.root.name, workflow=ledger.id, actor=actor,
                       binding=digest(ledger.intent), plan=session.plan_digest, by="user")
    with pytest.raises(ValueError):
        agent.intent.verify_ledger(ledger)


def test_truncated_answer_and_legacy_plan():
    from aura.plans import Plan

    legacy = {"id": "prior", "goal": "Summarize", "steps": []}
    assert Plan.from_dict(legacy).intent is None
    sample = replay(2)
    manager = Mock()
    manager.run_json.return_value = sample["resolution"]
    manager.run_json.return_value["Resolution_Matrix"].pop()
    with pytest.raises(ValueError):
        intent.resolve(manager, sample["sources"]["target"], trace=sample["resolution"]["Trace_ID"])


@pytest.mark.parametrize("mode", ["off", "advisory", "enforce"])
@pytest.mark.parametrize("missing", [False, True])
def test_rollout_and_rollback(settings, monkeypatch, mode, missing):
    from time import perf_counter
    from types import SimpleNamespace

    from conftest import make_aura
    from langchain_core.messages import AIMessage
    from test_creative_path import _path
    from test_intent import fixture

    from aura.brain import ApprovalNeeded

    aura, _ = make_aura(settings, AIMessage("Ready"), creative_process=True, intent_mode=mode)
    store = aura.toolbox.plans
    policy = store.intent_policy
    (settings.vault_dir / "notes.md").write_text("Original")
    goal = "Plan: Read notes.md" + ("" if missing else " so that edits are traceable")

    def resolve(name, args):
        answer = fixture()
        answer["Trace_ID"] = json.loads(args["trace_log"])["Trace_ID"]
        answer["Nested_Whys"][0]["text"] = answer["Resolution_Matrix"][0]["proof"] = "Plan: Read notes.md"
        if missing:
            answer.update(status="needs_clarification", Root_Intent_Map=[])
            answer["Nested_Whys"].pop()
            answer["Nested_Whys"][0].update(serves=[], stop="missing_evidence")
            answer["Resolution_Matrix"][0].update(roots=[], state="open")
            answer["Conflict_Report"] = [{"kind": "ambiguous", "blocking": True, "ids": ["C1"],
                                          "evidence": "Purpose unconfirmed.", "question": "Which outcome?",
                                          "proposal": "State the purpose."}]
        return answer

    calls = Mock(side_effect=resolve)
    policy.manager = SimpleNamespace(run_json=calls, loaded=lambda: [SimpleNamespace(name="resolve_why")])
    step = {"does": "Read notes.md", "tool": "read_file", "done_when": "Read", "covers": ["C1"]}
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: _path([step], goal))
    start = perf_counter()
    events = list(aura.stream(goal))
    elapsed = (perf_counter() - start) * 1000
    asked = sum("Which outcome?" in getattr(e, "text", "") for e in events)
    card = isinstance(events[-1], ApprovalNeeded)
    held = missing and mode == "enforce"
    print(f"rollout={mode} missing={missing} ms={elapsed:.1f} clarifications={asked} card={card}")
    assert calls.call_count == int(mode != "off")
    assert asked == int(missing and mode != "off")
    assert card != held
    if held:
        assert not store.active()
        return
    assert ("intent" in events[-1].actions[0].plan) == (mode == "enforce")
    assert not store.active()
    list(aura.resume([True]))
    plan, = store.active()
    assert plan.intent_mode == mode
    assert (plan.intent is not None) == (mode == "enforce")
    if mode == "enforce":
        ref = plan.intent["reference"]
        restarted, _ = make_aura(settings, intent_mode="off", fresh=False)
        assert restarted._plan_steps.intent_problem("read_file", {"path": "notes.md"})
        saved = restarted.toolbox.plans
        assert saved.get(plan.id).intent_mode == "enforce"
        assert saved.change(plan.id, lambda p: p.stop()).stopped
        assert saved.intent_policy.records.current(ref)["sources"]["target"] == goal


@pytest.mark.parametrize("forwarded", [False, True])
def test_revised_trace_refuses_both_approval_routes(settings, monkeypatch, forwarded):
    from test_ship_gate import intent_forward

    from aura.hol_agent import HolAgent

    decide = HolAgent.decide_plan
    refused = []

    def revise_before_approval(agent, terminal_id, digest, approve, intent_ack=""):
        if not approve:
            return decide(agent, terminal_id, digest, approve, intent_ack)
        session = agent.sessions[terminal_id]
        assert session.binding["forwarded"] is forwarded
        ref = session.intent_ref
        revised = agent.intent.store.current(ref)
        revised["resolution"]["revision"] += 1
        agent.intent.store.save(revised, ref["digest"])
        with pytest.raises(HolAgentError, match="changed"):
            decide(agent, terminal_id, digest, approve, intent_ack)
        assert not session.ledger.tickets
        refused.append(ref["trace"])

    monkeypatch.setattr(HolAgent, "decide_plan", revise_before_approval)
    if forwarded:
        intent_forward(settings)
    else:
        agent, _, _session, _ = bound_proposal(settings)
        card = agent.plan_view("terminal")
        agent.decide_plan("terminal", card["digest"], True, card["intent"]["ack"])
    assert len(refused) == 1


def test_single_forged_approval_is_not_a_user_decision():
    from aura.integrity import approved_intent

    anchor = {"prev": "prior", "actor": "neo", "by": "user", "binding": "binding", "plan": "plan"}
    assert not approved_intent([anchor], "binding", "plan")
    assert not approved_intent([{**anchor, "actor": "aura", "by": "neo"}], "binding", "plan")
