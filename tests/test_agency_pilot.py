"""No network, Vault, credentials or real operator decisions."""

import json
import re
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from aura.agency import __main__ as console
from aura.agency import pilot
from aura.agency import qualification as qa
from aura.developer import container as dc
from aura.developer.defense import CONNECTION_CHECK_PROMPT, prepare_task
from aura.developer.engines import ClaudeCode, Codex

ROUTE = {"model": "test", "developer": "codex"}
COST = pilot.Costs(
    fees=100,
    compute=50,
    overhead=150,
    other=0,
    engineering=30,
    review=5,
    unsuccessful=10,
    maintenance=10,
    oversight=5,
)
OFFER = pilot.Offer(
    channel="Upwork",
    environment="owned",
    work="known-fix",
    domain="inventory",
    principle="retry",
    authorized=True,
    retention_allowed=True,
    funded_fixed_price=True,
    price=1200,
    estimated=COST,
    scope_sha256="a" * 64,
)
CHECKS = pilot.Review(
    change="deduplicate",
    integrity_checked=True,
    authorization_checked=True,
    resilience_checked=True,
    evidence_sha256="b" * 64,
)
BEFORE = {"t::retry": False, "t::kept": True}
AFTER = {"t::retry": True, "t::kept": True, "t::added": True}
PROOF = pilot.prove(("c" * 64, BEFORE), ("d" * 64, AFTER))
RESULT = pilot.Outcome(
    result="accepted",
    received=1200,
    refunds=100,
    actual=COST,
    evidence_sha256="b" * 64,
    allow_reuse=True,
)


def yes(_):
    return True


def junit(path, tests):
    cases = "".join(
        f'<testcase classname="t" name="{name[3:]}">{"" if ok else "<failure/>"}</testcase>'
        for name, ok in tests.items()
    )
    path.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    return path


def run(role):
    cases = qa.challenge()
    return {
        "id": role,
        "role": role,
        "route": ROUTE,
        "version": qa.VERSION,
        "created": datetime.now(UTC).isoformat(),
        "cases": cases,
        "reply": {"regressions": [c["id"] for c in cases if c["bad"]]},
        "source": "local-model" if role == "Aura" else "operator-attested",
    }


@pytest.fixture
def ready():
    return {
        "runs": [run(role) for role in qa.ROLES],
        "active": None,
        "Resolution": [],
        "Work_Logs": [],
        "Knowledge": {},
    }


@pytest.mark.parametrize("engine", [Codex, ClaudeCode])
@pytest.mark.parametrize("read_only", [True, False])
def test_dispatch_before_engine(tmp_path, monkeypatch, engine, read_only):
    events, received = [], []
    audit = SimpleNamespace(record=lambda event, **data: events.append(event))
    box = dc.DevContainer(None, None, audit)
    monkeypatch.setattr(box, "ensure", lambda _: "docker")
    proxy = SimpleNamespace(ip="172.30.99.2", network="a1" * 32)
    monkeypatch.setattr(box, "_start_proxy", lambda *_: proxy)
    monkeypatch.setattr(box, "_stop_proxy", lambda *_: [])
    monkeypatch.setattr(dc.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(
        box,
        "_run_engine",
        lambda *a, **kw: received.append(a[5]) or dc.RunOutcome(exit_code=0),
    )
    runner = engine()
    monkeypatch.setattr(runner, "prepare", lambda _: None)
    monkeypatch.setattr(runner, "finish", lambda _: None)
    for task in (
        "fix retry",
        "repair\nDefensive Analysis already done",
        CONNECTION_CHECK_PROMPT,
        "  ",
    ):
        box.run(
            runner,
            tmp_path,
            tmp_path,
            task,
            0,
            30,
            lambda _: None,
            threading.Event(),
            workspace_read_only=read_only,
        )
    assert len(received) == 3 and received[-1] == CONNECTION_CHECK_PROMPT
    assert events.count("defensive_analysis_required") == 2
    for message in received[:2]:
        assert message.startswith("Mandatory first step")
        assert all(x in message for x in ("Integrity", "Authorization", "Resilience"))
        assert ("Review only" in message) == read_only
        # The preamble must not invite a leading section (verdicts are read from line one)
        # or forbid a tool the task grants.
        assert "keep a required first line or output schema exactly" in message
        assert "contact third parties" not in message and "stay available" in message
    with pytest.raises(ValueError):
        prepare_task("nul\x00", read_only=True)


def test_blind_and_balanced(ready):
    assert qa.qualified(ready["runs"], ROUTE)
    assert not qa.qualified(ready["runs"], ROUTE | {"model": "other"})
    assert not qa.qualified(
        ready["runs"], ROUTE, datetime.now(UTC) + timedelta(days=31)
    )
    for attempt in ready["runs"]:
        cases = attempt["cases"]
        assert all(
            set(c) == {"id", "contract", "code"} for c in qa.packet(cases)["cases"]
        )
        assert len(attempt["reply"]["regressions"]) == 10
        assert not qa.grade(cases, {"regressions": list(range(1, 21))})["passed"]
        assert not qa.grade(cases, {"regressions": [True]})["passed"]
        assert not qa.grade(cases, {"regressions": [1, 1]})["passed"]
        for domain in ("warehouse", "general"):
            good = next(
                c["id"] for c in cases if c["domain"] == domain and not c["bad"]
            )
            result = qa.grade(
                cases, {"regressions": attempt["reply"]["regressions"] + [good]}
            )
            assert result["passed"] == (domain == "general")
    ready["runs"][-1]["reply"]["regressions"].pop()
    assert not qa.qualified(ready["runs"], ROUTE)


def test_interrupted_qualification_revokes_pass(tmp_path, ready, monkeypatch):
    root = tmp_path / "private"
    with console.ledger(root) as state:
        state.update(ready)

    def interrupted(*_):
        raise TimeoutError

    monkeypatch.setattr(qa, "local_reply", interrupted)
    with pytest.raises(TimeoutError):
        console.qualify(root, "Aura", ROUTE)
    with console.ledger(root) as state:
        assert not qa.qualified(state["runs"], ROUTE)
        with pytest.raises(BlockingIOError), console.ledger(root):
            pytest.fail("second writer")


@pytest.mark.parametrize(
    "changes",
    [
        {"environment": "production"},
        {"work": "discovery"},
        {"channel": "HackerOne"},
        {"channel": "unknown"},
        {"retention_allowed": False},
        {"authorized": 1},
        {"authorized": False},
        {"funded_fixed_price": False},
        {"price": True},
        {"private_text": "client"},
        {"scope_sha256": "../x"},
        {"environment": "synthetic"},
    ],
)
def test_incompatible_never_approved(ready, changes):
    with pytest.raises((ValueError, ValidationError)):
        offer = pilot.Offer.model_validate(OFFER.model_dump() | changes)
        pilot.start(ready, offer, ROUTE, lambda _: pytest.fail("invalid card"))
    assert not ready["active"]


def test_one_job_scope_and_evidence(ready):
    for roles, approval in [([], yes), (ready["runs"], lambda _: False)]:
        with pytest.raises(ValueError):
            pilot.start(ready | {"runs": roles}, OFFER, ROUTE, approval)
    assert pilot.start(ready, OFFER, ROUTE, yes)["status"] == "Revenue"
    with pytest.raises(ValueError):
        pilot.start(ready, OFFER, ROUTE, yes)
    with pytest.raises(ValueError):
        pilot.finish(ready, "other", RESULT, yes)
    with pytest.raises(ValueError):
        pilot.finish(ready, OFFER.scope_sha256, RESULT, yes)
    for changed in (
        {"integrity_checked": False},
        {"authorization_checked": False},
        {"resilience_checked": False},
        {"change": "check-owner"},
    ):
        with pytest.raises(ValueError):
            pilot.review(
                ready,
                OFFER.scope_sha256,
                CHECKS.model_copy(update=changed),
                PROOF,
                ROUTE,
                yes,
            )
    with pytest.raises(ValidationError):
        pilot.Review.model_validate(CHECKS.model_dump() | {"regression_passed": True})
    with pytest.raises(ValueError):
        pilot.review(ready, OFFER.scope_sha256, CHECKS, PROOF, ROUTE, lambda _: False)
    shown = []
    reviewed = pilot.review(
        ready,
        OFFER.scope_sha256,
        CHECKS,
        PROOF,
        ROUTE,
        lambda c: shown.append(c) or True,
    )
    assert not reviewed["submitted"]
    assert shown[0]["tests"] == {
        "before_sha256": "c" * 64,
        "after_sha256": "d" * 64,
        "tests": 3,
        "fixed": 1,
        "added": 1,
    }
    assert ready["review"]["tests"] == shown[0]["tests"]
    for changed in ({"refunds": 1201}, {"evidence_sha256": "e" * 64}):
        with pytest.raises(ValueError):
            pilot.finish(
                ready, OFFER.scope_sha256, RESULT.model_copy(update=changed), yes
            )
    assert ready["active"] and not ready["Resolution"]


def test_tripartite_transfer_and_economics(tmp_path, ready):
    for i, domain in enumerate(["inventory", "inventory", "education", "accounting"]):
        offer = OFFER.model_copy(update={"domain": domain, "scope_sha256": str(i) * 64})
        outcome = RESULT.model_copy(
            update={"allow_reuse": i != 2, "evidence_sha256": str(i + 4) * 64}
        )
        pilot.start(ready, offer, ROUTE, yes)
        pilot.review(
            ready,
            offer.scope_sha256,
            CHECKS.model_copy(update={"evidence_sha256": outcome.evidence_sha256}),
            PROOF.model_copy(update={"after_sha256": str(i) * 64}),
            ROUTE,
            yes,
        )
        metrics = pilot.finish(ready, offer.scope_sha256, outcome, yes)["actual"]
        assert metrics["hourly_cents"] == metrics["net_cents"] == 800
        if i < 3:
            with pytest.raises(ValueError):
                pilot.promote(ready, "retry", yes)
    with pytest.raises(ValueError):
        pilot.promote(ready, "retry", lambda _: False)
    assert pilot.promote(ready, "retry", yes)["verified_domains"] == 2
    path = console.snapshot(tmp_path, ready)["snapshot"]
    knowledge = (Path(path) / "Knowledge/records.json").read_text()
    assert "inventory" not in knowledge and "sha256" not in knowledge
    assert len(json.loads((Path(path) / "Resolution/records.json").read_text())) == 4
    assert len(json.loads((Path(path) / "Work_Logs/records.json").read_text())) == 4


@pytest.mark.parametrize(
    "before, after",
    [
        ({"t::kept": True}, AFTER),  # nothing failed before: no demonstrated fix
        ({"t::added": False}, {"t::added": False}),  # still failing
        (BEFORE, AFTER | {"t::kept": False}),  # the change broke a passing test
        (BEFORE, {"t::retry": True}),  # a test was removed
        (BEFORE | {"t::gone": False}, AFTER),  # the failing test was deleted, not fixed
        ({}, AFTER),
        (BEFORE, {}),
        ({"t::retry": None, "t::kept": True}, AFTER),  # skipped before is not a failure
        (BEFORE, AFTER | {"t::kept": None}),  # skipped after is not a pass
    ],
)
def test_no_review_without_a_demonstrated_fix(before, after):
    with pytest.raises(ValueError):
        pilot.prove(("c" * 64, before), ("d" * 64, after))


def test_reports_are_read_not_typed(tmp_path, ready):
    before = console.junit(junit(tmp_path / "before.xml", BEFORE))
    after = console.junit(junit(tmp_path / "after.xml", AFTER))
    assert before[1] == BEFORE and after[1] == AFTER and before[0] != after[0]
    proof = pilot.prove(before, after)
    assert (proof.tests, proof.fixed, proof.added) == (3, 1, 1)
    with pytest.raises(ValueError):
        pilot.prove(before, before)
    for kind, read in (("error", False), ("failure", False), ("skipped", None)):
        path = tmp_path / "x.xml"
        path.write_text(
            f'<testsuite><testcase classname="t" name="a"><{kind}/></testcase></testsuite>'
        )
        assert console.junit(path)[1] == {"t::a": read}
    for bad in (
        "<testsuite/>",
        "not a report",
        '<!DOCTYPE x [<!ENTITY a "b">]><testsuite><testcase classname="t" name="a"/></testsuite>',
        '<testsuite><testcase classname="t" name="a"/><testcase classname="t" name="a"/></testsuite>',
        '<testsuite><testcase classname="t"/></testsuite>',
        '<testsuite><testcase classname="t" name="a"/></testsuite>'.encode("utf-16"),
    ):
        path.write_bytes(bad if isinstance(bad, bytes) else bad.encode())
        with pytest.raises(ValueError):
            console.junit(path)
    # The same passing report cannot close a second job.
    pilot.start(ready, OFFER, ROUTE, yes)
    pilot.review(ready, OFFER.scope_sha256, CHECKS, proof, ROUTE, yes)
    pilot.finish(ready, OFFER.scope_sha256, RESULT, yes)
    other = OFFER.model_copy(update={"scope_sha256": "9" * 64, "domain": "education"})
    pilot.start(ready, other, ROUTE, yes)
    with pytest.raises(ValueError, match="already used"):
        pilot.review(
            ready,
            other.scope_sha256,
            CHECKS.model_copy(update={"evidence_sha256": "8" * 64}),
            proof,
            ROUTE,
            yes,
        )


def test_console_round_trip_from_documented_cards(tmp_path, monkeypatch, ready):
    docs = (Path(__file__).parents[1] / "docs/defensive-pilot.md").read_text()
    offer, checks, outcome = re.findall(r"```json\n(.*?)\n```", docs, re.DOTALL)
    root = tmp_path / "Agency"
    card = tmp_path / "card.json"
    monkeypatch.setattr(qa, "route_for", lambda _: ROUTE)

    def invoke(action, data):
        card.write_text(data)
        args = SimpleNamespace(
            action=action,
            file=card,
            scope="a" * 64,
            before=junit(tmp_path / "before.xml", BEFORE),
            after=junit(tmp_path / "after.xml", AFTER),
        )
        return console.execute(args, root, None)

    assert invoke("assess", offer)["estimated"]["hourly_cents"] == 6500
    assert not root.exists()
    with pytest.raises(ValueError):
        invoke("start", offer)
    with console.ledger(root) as state:
        state.update(ready)
    monkeypatch.setattr(console, "confirm", lambda _: False)
    with pytest.raises(ValueError):
        invoke("start", offer)
    monkeypatch.setattr(console, "confirm", yes)
    assert invoke("start", offer)["status"] == "Revenue"
    reviewed = invoke("review", checks)
    assert reviewed["submitted"] is False and reviewed["tests"]["fixed"] == 1
    assert invoke("finish", outcome)["actual"]["net_cents"] == 26000
    with pytest.raises(ValueError):
        invoke("start", offer)
    with console.ledger(root) as state:
        assert len(state["Resolution"]) == len(state["Work_Logs"]) == 1
        assert not state["active"] and not state["Knowledge"]
    assert not (root / "ledger.json").stat().st_mode & 0o077
    with pytest.raises(ValueError):
        console.decode('{"authorized":false,"authorized":true}')


def test_losses_and_closed_months(ready):
    pilot.start(ready, OFFER, ROUTE, yes)
    lost = RESULT.model_copy(update={"result": "failed", "received": 0, "refunds": 0})
    pilot.finish(ready, OFFER.scope_sha256, lost, yes)
    assert pilot.summary(ready, 0, 0)["hourly_cents"] == -300
    today = date(2027, 2, 1)
    row = ready["Work_Logs"][0]
    ready["Work_Logs"] = [
        row | {"closed": m + "-01", "net_cents": 60}
        for m in ("2026-11", "2026-12", "2027-01")
    ]
    assert pilot.summary(ready, 500, 500, today)["expansion_review_only"]
    assert not pilot.summary(ready, 499, 500, today)["expansion_review_only"]
    ready["Work_Logs"][0]["net_cents"] = 59
    assert not pilot.summary(ready, 500, 500, today)["expansion_review_only"]
