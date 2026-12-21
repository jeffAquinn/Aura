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
TREES = ("1" * 64, "2" * 64)
PROOF = pilot.prove(("c" * 64, BEFORE), ("d" * 64, AFTER), TREES, "f" * 64)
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


def junit(tests):
    cases = "".join(
        f'<testcase classname="t" name="{name[3:]}">{"" if ok else "<failure/>"}</testcase>'
        for name, ok in tests.items()
    )
    return f"<testsuites><testsuite>{cases}</testsuite></testsuites>".encode()


def proven(state, scope=OFFER.scope_sha256, **changes):
    """What `prove` leaves in the ledger after two sandbox runs."""
    state["proof"] = {"scope_sha256": scope} | PROOF.model_dump() | changes


def fitted(state, scope=OFFER.scope_sha256):
    """What `check` leaves in the ledger once the client's tests ran in the sandbox."""
    state.setdefault("fits", {})[scope] = pilot.fit(
        ("c" * 64, BEFORE), "1" * 64, "f" * 64
    ).model_dump()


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
        "fits": {
            OFFER.scope_sha256: pilot.fit(
                ("c" * 64, BEFORE), "1" * 64, "f" * 64
            ).model_dump()
        },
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
        {"channel": "Direct"},
        {"channel": "Direct", "written_agreement": True},
        {"channel": "Direct", "funds_held": True},
        {"channel": "Direct", "written_agreement": 1, "funds_held": True},
    ],
)
def test_incompatible_never_approved(ready, changes):
    with pytest.raises((ValueError, ValidationError)):
        offer = pilot.Offer.model_validate(OFFER.model_dump() | changes)
        pilot.start(ready, offer, ROUTE, lambda _: pytest.fail("invalid card"))
    assert not ready["active"]


@pytest.mark.parametrize(
    "changes",
    [
        {"channel": "Fiverr"},
        {"channel": "Direct", "written_agreement": True, "funds_held": True},
    ],
)
def test_direct_and_fiverr_jobs_can_start(ready, changes):
    offer = pilot.Offer.model_validate(OFFER.model_dump() | changes)
    shown = []
    pilot.start(ready, offer, ROUTE, lambda card: shown.append(card) or True)
    assert shown[0]["scope"]["channel"] == changes["channel"]
    assert ready["active"]["channel"] == changes["channel"]


def test_no_start_before_the_sandbox_check(ready):
    fit = ready["fits"].pop(OFFER.scope_sha256)
    fitted(ready, "9" * 64)  # another job's check
    with pytest.raises(ValueError, match="check"):
        pilot.start(ready, OFFER, ROUTE, lambda _: pytest.fail("unchecked job"))
    ready["fits"][OFFER.scope_sha256] = fit
    with pytest.raises(ValueError):
        pilot.start(ready, OFFER, ROUTE, lambda _: False)
    assert OFFER.scope_sha256 in ready["fits"]  # a denied card keeps the check
    shown = []
    pilot.start(ready, OFFER, ROUTE, lambda card: shown.append(card) or True)
    assert shown[0]["sandbox_check"] == fit
    assert (fit["tests"], fit["failing"]) == (2, 1)
    assert list(ready["fits"]) == ["9" * 64]  # used once
    cancelled = RESULT.model_copy(
        update={"result": "cancelled", "received": 0, "refunds": 0}
    )
    pilot.finish(ready, OFFER.scope_sha256, cancelled, yes)
    assert ready["Resolution"][0]["sandbox_check"] == fit and "fit" not in ready
    # Only skipped, or only errors: a missing package leaves a report with one error and no test run.
    for tests in ({"t::a": None}, {"::test_x": False}):
        with pytest.raises(ValueError, match="No test passed"):
            pilot.fit(("c" * 64, tests), "1" * 64, "f" * 64)
    # What `prove` would always refuse later is refused here, before the commitment.
    with pytest.raises(ValueError, match="skipped"):
        pilot.fit(("c" * 64, BEFORE | {"t::s": None}), "1" * 64, "f" * 64)
    with pytest.raises(ValueError, match="no test did"):
        pilot.fit(("c" * 64, {"t::a": True}), "1" * 64, "f" * 64, clean=False)


def test_check_runs_the_clients_tests_before_the_job(tmp_path, monkeypatch, capsys):
    root, code = tmp_path / "Agency", tmp_path / "client"
    code.mkdir()
    (code / "a.py").write_text("bug")
    events, copies = [], []
    audit = SimpleNamespace(record=lambda event, **data: events.append((event, data)))
    result = {"status": "failed", "raw": junit(BEFORE)}

    def sandbox(docker, workspace, command, timeout, record):
        copies.append(workspace)
        return dc.CheckOutcome(result["status"], 1, "client output"), result["raw"]

    monkeypatch.setattr(console, "clear_reports", lambda _: None)
    monkeypatch.setattr(console, "run_report", sandbox)
    monkeypatch.setattr(console, "sandbox_ready", lambda: "docker")

    def check(scope=OFFER.scope_sha256):
        return console.check_job(root, scope, code, "pytest -q", 60, audit)

    with pytest.raises(ValueError, match="scope"):
        check("client-name")
    assert not events and not copies
    fit = check()  # needs no active job: this comes before the commitment
    assert (fit["tests"], fit["failing"]) == (2, 1)
    # The operator sees why a test failed: it may be a missing package, not the bug.
    assert "client output" in capsys.readouterr().err
    assert not copies[0].exists()
    assert [(e, d["side"]) for e, d in events] == [("agency_report_run", "check")]
    assert "client output" not in str(events) and "pytest" not in str(events)
    with console.ledger(root) as state:
        assert state["fits"] == {OFFER.scope_sha256: fit}
        assert "pytest" not in json.dumps(state) and not state["active"]
    import fcntl

    with open(root / ".prove.lock", "r+") as other:  # another run holds the sandbox
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(BlockingIOError):
            check()
    with console.ledger(root) as state:
        assert state["fits"] == {OFFER.scope_sha256: fit}  # nothing ran, nothing lost
    held = []
    ledger = console.ledger

    def watched(where):
        with open(root / ".prove.lock", "r+") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        return ledger(where)

    with monkeypatch.context() as patch:
        patch.setattr(console, "ledger", watched)
        check()
    assert held[-2:] == [True, True]  # cleared and saved while the sandbox is held
    result.update(status="failed", raw=junit({"t::kept": True}))
    with pytest.raises(ValueError, match="no test did"):
        check()  # a coverage limit, say: every test passes and the command still fails
    for status, hint in (("passed", "AURA_REPORT"), ("timed_out", "no network")):
        result.update(status=status, raw=b"")
        with pytest.raises(ValueError, match=hint):
            check()
        with console.ledger(root) as state:
            assert not state["fits"]  # a failed check clears the earlier one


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
    with pytest.raises(ValueError, match="prove"):
        pilot.review(
            ready, OFFER.scope_sha256, CHECKS, ROUTE, yes
        )  # nothing was run in the sandbox
    proven(ready, scope="9" * 64)
    with pytest.raises(ValueError, match="prove"):
        pilot.review(
            ready, OFFER.scope_sha256, CHECKS, ROUTE, yes
        )  # another job's runs
    proven(ready)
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
                ROUTE,
                yes,
            )
    with pytest.raises(ValidationError):
        pilot.Review.model_validate(CHECKS.model_dump() | {"regression_passed": True})
    with pytest.raises(ValueError):
        pilot.review(ready, OFFER.scope_sha256, CHECKS, ROUTE, lambda _: False)
    shown = []
    reviewed = pilot.review(
        ready,
        OFFER.scope_sha256,
        CHECKS,
        ROUTE,
        lambda c: shown.append(c) or True,
    )
    assert not reviewed["submitted"]
    assert shown[0]["tests"] == PROOF.model_dump()
    assert (PROOF.tests, PROOF.fixed, PROOF.added) == (3, 1, 1)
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
        fitted(ready, offer.scope_sha256)
        pilot.start(ready, offer, ROUTE, yes)
        assert ready["proof"] is None  # a new job never inherits the last job's runs
        proven(
            ready,
            offer.scope_sha256,
            after_sha256=str(i) * 64,
            after_tree_sha256=str(i + 5) * 64,
        )
        pilot.review(
            ready,
            offer.scope_sha256,
            CHECKS.model_copy(update={"evidence_sha256": outcome.evidence_sha256}),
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
        pilot.prove(("c" * 64, before), ("d" * 64, after), TREES, "f" * 64)


def test_reports_are_parsed_strictly():
    before, after = (
        console.parse_report(junit(BEFORE)),
        console.parse_report(junit(AFTER)),
    )
    assert before[1] == BEFORE and after[1] == AFTER and before[0] != after[0]
    with pytest.raises(ValueError):
        pilot.prove(before, before, TREES, "f" * 64)
    with pytest.raises(ValueError, match="same code"):
        pilot.prove(before, after, ("1" * 64, "1" * 64), "f" * 64)
    for kind, read in (("error", False), ("failure", False), ("skipped", None)):
        raw = f'<testsuite><testcase classname="t" name="a"><{kind}/></testcase></testsuite>'
        assert console.parse_report(raw.encode())[1] == {"t::a": read}
    for bad in (
        "<testsuite/>",
        "not a report",
        '<!DOCTYPE x [<!ENTITY a "b">]><testsuite><testcase classname="t" name="a"/></testsuite>',
        '<testsuite><testcase classname="t" name="a"/><testcase classname="t" name="a"/></testsuite>',
        '<testsuite><testcase classname="t"/></testsuite>',
        '<testsuite><testcase classname="t" name="a"/></testsuite>'.encode("utf-16"),
    ):
        with pytest.raises(ValueError):
            console.parse_report(bad if isinstance(bad, bytes) else bad.encode())


def test_the_same_run_cannot_close_a_second_job(ready):
    pilot.start(ready, OFFER, ROUTE, yes)
    proven(ready)
    pilot.review(ready, OFFER.scope_sha256, CHECKS, ROUTE, yes)
    pilot.finish(ready, OFFER.scope_sha256, RESULT, yes)
    assert "proof" not in ready
    other = OFFER.model_copy(update={"scope_sha256": "9" * 64, "domain": "education"})
    fresh = CHECKS.model_copy(update={"evidence_sha256": "8" * 64})
    fitted(ready, other.scope_sha256)
    pilot.start(ready, other, ROUTE, yes)
    for reused in ({"after_tree_sha256": "7" * 64}, {"after_sha256": "7" * 64}):
        proven(
            ready, other.scope_sha256, **reused
        )  # one of report and code is the closed job's
        with pytest.raises(ValueError, match="already used"):
            pilot.review(ready, other.scope_sha256, fresh, ROUTE, yes)


def test_snapshot_is_private_exact_and_refuses_what_it_cannot_copy(
    tmp_path, monkeypatch
):
    import os

    src = tmp_path / "job"
    (src / "pkg/__pycache__").mkdir(parents=True)
    (src / ".git").mkdir()
    (src / ".git/HEAD").write_text("ref")
    (src / "pkg/__pycache__/x.pyc").write_text("cache")
    (src / "pkg/a.py").write_text("a = 1\n")
    (src / "run.sh").write_text("#!/bin/sh\n")
    (src / "run.sh").chmod(0o755)
    (tmp_path / "outside.txt").write_text("private")
    (src / "link").symlink_to("../outside.txt")
    first = console.snapshot_tree(src, tmp_path / "one")
    copy = tmp_path / "one"
    assert sorted(x.name for x in copy.rglob("*")) == ["a.py", "link", "pkg", "run.sh"]
    assert (copy / "link").is_symlink() and os.readlink(
        copy / "link"
    ) == "../outside.txt"
    assert os.access(copy / "run.sh", os.X_OK)
    assert (
        console.snapshot_tree(src, tmp_path / "two") == first
    )  # .git and caches don't count
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    for item in ("pkg/a.py", "run.sh"):
        (worktree / item).parent.mkdir(exist_ok=True)
        (worktree / item).write_bytes((src / item).read_bytes())
    (worktree / "run.sh").chmod(0o755)
    (worktree / "link").symlink_to("../outside.txt")
    (worktree / ".git").write_text(
        "gitdir: /somewhere/else"
    )  # a worktree's .git is a file
    assert console.snapshot_tree(worktree, tmp_path / "wt") == first
    assert not (tmp_path / "wt/.git").exists()
    (src / "pkg/a.py").write_text("a = 2\n")
    assert console.snapshot_tree(src, tmp_path / "three") != first
    os.mkfifo(src / "pipe")
    with pytest.raises(ValueError):
        console.snapshot_tree(src, tmp_path / "four")
    (src / "pipe").unlink()
    with pytest.raises(ValueError):
        console.snapshot_tree(
            src / "link", tmp_path / "five"
        )  # the tree itself is never a link
    with pytest.raises(ValueError):
        console.snapshot_tree(src, tmp_path / "six", limit=3)
    with (src / "huge.bin").open("wb") as big:
        big.truncate(3_000_000_000)  # sparse: refused by its size, never read
    monkeypatch.setattr(
        Path, "read_bytes", lambda _: pytest.fail("read a whole file into memory")
    )
    with pytest.raises(ValueError, match="too large"):
        console.snapshot_tree(src, tmp_path / "seven")


def test_report_runs_in_the_check_sandbox(monkeypatch):
    argv = dc.check_argv("docker", "n", Path("/w"), "pytest")
    report = dc.check_argv(
        "docker", "n", Path("/w"), "pytest", script=dc.REPORT_SCRIPT, extra=("m",)
    )
    assert argv[-3:] == [dc.CHECK_SCRIPT, "aura-check", "pytest"]
    assert report[:-4] == argv[:-3] and report[-4:] == [
        dc.REPORT_SCRIPT,
        "aura-check",
        "pytest",
        "m",
    ]
    assert report[report.index("--network") + 1] == "none" and "/w:/src:ro" in report
    assert (
        "AURA_REPORT=" in dc.REPORT_SCRIPT and 'sh -c "$1"' in dc.REPORT_SCRIPT
    )  # never spliced in
    import io

    calls, events = [], []

    def record(event, **data):
        events.append((event, data))

    class Run:
        def __init__(self, args, **kw):
            assert (
                kw["stderr"] == dc.subprocess.STDOUT
            )  # one bounded stream, docker's own errors included
            self.args, self.killed = args, False
            marker = args[-1].encode()
            self.stdout = io.BytesIO(self.out(marker))

        def out(self, marker):
            return b"1 failed\n" + marker + b"\nfake\n" + marker + b"\n<x/>"

        def poll(self):
            return 1

        def wait(self):
            return 1

        def kill(self):
            self.killed = True

    monkeypatch.setattr(dc.subprocess, "Popen", Run)
    monkeypatch.setattr(dc.subprocess, "run", lambda args, **kw: calls.append(args))
    outcome, raw = dc.run_report("docker", Path("/w"), "pytest", 5, record)
    assert (outcome.status, outcome.exit_code, raw) == (
        "failed",
        1,
        b"<x/>",
    )  # only what follows the last marker
    assert calls[-1][:3] == ["docker", "rm", "-f"] and calls[-1][3].startswith(
        "aura-prove-"
    )
    assert [e for e, _ in events] == ["container_started", "container_finished"]
    assert events[0][1] == {
        "container": calls[-1][3],
        "kind": "report",
        "network": "none",
        "workspace": "private copy",
    }
    assert events[1][1]["status"] == "failed"

    class Flood(Run):
        def out(self, marker):
            return (
                b"\0" * (dc.REPORT_LIMIT + dc.CHECK_OUTPUT + 100_000)
                + b"\n"
                + marker
                + b"\n<x/>"
            )

        def poll(self):
            return 1 if self.killed else None

    monkeypatch.setattr(dc.subprocess, "Popen", Flood)
    outcome, raw = dc.run_report("docker", Path("/w"), "pytest", 5, record)
    assert (outcome.status, raw) == ("unrunnable", b"") and "output" in outcome.problem
    assert any(c[:2] == ["docker", "kill"] for c in calls)

    class Slow(Run):
        def poll(self):
            return 1 if self.killed else None

    monkeypatch.setattr(dc.subprocess, "Popen", Slow)
    outcome, raw = dc.run_report("docker", Path("/w"), "pytest", 0, record)
    assert (outcome.status, raw) == ("timed_out", b"")

    def stopped(args, **kw):
        raise KeyboardInterrupt

    events.clear()
    monkeypatch.setattr(dc.subprocess, "Popen", stopped)
    with pytest.raises(KeyboardInterrupt):
        dc.run_report("docker", Path("/w"), "pytest", 5, record)
    assert [e for e, _ in events] == [
        "container_started",
        "container_finished",
    ]  # a stopped run is still logged
    assert events[1][1]["status"] == "interrupted"


def test_prove_records_only_what_the_sandbox_ran(tmp_path, monkeypatch, ready, capsys):
    root = tmp_path / "Agency"
    before, after = tmp_path / "before", tmp_path / "after"
    for folder, body in ((before, "bug"), (after, "fix")):
        folder.mkdir()
        (folder / "a.py").write_text(body)
    events, seen = [], []
    audit = SimpleNamespace(record=lambda event, **data: events.append((event, data)))
    reports = {"bug": (1, junit(BEFORE)), "fix": (0, junit(AFTER))}

    def sandbox(docker, workspace, command, timeout, record):
        assert workspace.is_relative_to(root) and workspace.parent.name.startswith(
            "prove-"
        )
        assert record == audit.record
        seen.append(workspace)
        code, raw = reports[(workspace / "a.py").read_text()]
        return dc.CheckOutcome(
            "failed" if code else "passed", code, "client \x1b[2Joutput\n"
        ), raw

    swept = []
    monkeypatch.setattr(console, "clear_reports", swept.append)
    monkeypatch.setattr(console, "run_report", sandbox)
    monkeypatch.setattr(console, "sandbox_ready", lambda: "docker")

    def prove(scope=OFFER.scope_sha256, first=before, second=after):
        return console.prove_job(
            root, scope, first, second, "pytest -q", 60, ROUTE, audit
        )

    with pytest.raises(ValueError):
        prove()  # no active job
    with console.ledger(root) as state:
        state.update(ready)
        pilot.start(state, OFFER, ROUTE, yes)
        state["review"] = {"stale": True}
    with pytest.raises(ValueError):
        prove(scope="9" * 64)
    assert not seen and not events
    for first, second in ((before, before), (after, after), (after, before)):
        with pytest.raises(ValueError):
            prove(first=first, second=second)
    reports["fix"] = (
        1,
        junit(AFTER),
    )  # a passing report from a run that exited non-zero
    with pytest.raises(ValueError, match="after"):
        prove()
    reports["fix"] = (0, b"")
    with pytest.raises(ValueError, match="report"):
        prove()
    assert (
        "client ?[2Joutput" in capsys.readouterr().err
    )  # no control characters reach the terminal
    reports["fix"] = (0, junit(AFTER))
    with console.ledger(root) as state:
        assert not state.get("proof")
    events.clear()
    left = root / "prove-left-by-a-killed-run"
    (left / "src").mkdir(parents=True)
    proof = prove()
    assert (
        not left.exists() and swept
    )  # a killed run's copy and container go at the next prove
    assert (proof["tests"], proof["fixed"], proof["added"]) == (3, 1, 1)
    assert all(
        not folder.exists() for folder in seen
    )  # no copy of the job's code is kept
    assert [e for e, _ in events] == ["agency_report_run"] * 2
    assert [d["side"] for _, d in events] == ["before", "after"]
    assert (
        events[1][1]["tree_sha256"]
        == proof["after_tree_sha256"]
        != proof["before_tree_sha256"]
    )
    assert events[1][1]["report_sha256"] == proof["after_sha256"]
    assert "client output" not in str(events) and "pytest" not in str(events)
    with console.ledger(root) as state:
        assert state["proof"] == {"scope_sha256": OFFER.scope_sha256} | proof
        assert state["review"] is None  # new runs need a new review
        assert "pytest" not in json.dumps(state["proof"])
    reports["fix"] = (1, junit(AFTER))  # the deliverable changed and its new run fails
    with console.ledger(root) as state:
        state["review"] = {"reviewed": "the earlier deliverable"}
    with pytest.raises(ValueError):
        prove()
    with console.ledger(root) as state:
        assert (
            state["proof"] is None and state["review"] is None
        )  # the old proof can't close the job
    from aura.audit import category

    assert category("agency_report_run") == "actions"


def test_console_round_trip_from_documented_cards(tmp_path, monkeypatch, ready):
    docs = (Path(__file__).parents[1] / "docs/defensive-pilot.md").read_text()
    offer, checks, outcome = re.findall(r"```json\n(.*?)\n```", docs, re.DOTALL)
    root = tmp_path / "Agency"
    card = tmp_path / "card.json"
    monkeypatch.setattr(qa, "route_for", lambda _: ROUTE)

    def invoke(action, data):
        card.write_text(data)
        args = SimpleNamespace(action=action, file=card, scope="a" * 64)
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
    with pytest.raises(ValueError, match="prove"):
        invoke("review", checks)
    with console.ledger(root) as state:
        proven(state)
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
