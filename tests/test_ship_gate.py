"""W8b: the user's Allow is Ship. It commits only the reviewed revision, unless the user gives a reason.

Spec: Aura_Vault/Aura/docs/specs/w8b-ship-gate-design.md."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_hol_agent import PASS, _handoff, _reviewing

from aura.developer import vault_tasks as vt
from aura.hol_agent import ShipRefused

BLOCK = "VERDICT: BLOCK\nThe test checks nothing: tests/test_answer.py:3."


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def _passed(settings, two_files: bool = False):
    """A session whose one ticket passed Review (three PASS on the revision that passed Verify)."""
    agent, developer = _reviewing(settings, ["failed", "passed", "passed"], [PASS, PASS, PASS])  # the last: the Final Integrity Check (H5)
    if two_files:
        run = developer.container.run

        def both(engine, workspace, *args, **kwargs):
            (workspace / "Aura" / "notes.txt").write_text("also changed")
            return run(engine, workspace, *args, **kwargs)

        developer.container.run = both
    agent.send("terminal", _handoff("Check: python3 -m unittest\n"))
    session = agent.sessions["terminal"]
    (ticket,) = session.ledger.tickets.values()
    assert ticket.stage == "passed"
    return agent, session


def _unticketed(settings):
    """A session with a pending change and no ticket. A live turn without a ticket is plan-only (W5),
    so the change is made in the workspace here, as an older or kept session would have it."""
    agent, _ = _reviewing(settings, [], [])
    session = agent.sessions["terminal"]
    _edit(agent, session, "changed by the isolated assistant")
    return agent, session


def _edit(agent, session, text):
    (session.work / "Aura" / "answer.txt").write_text(text)
    session.pending = vt.collect(agent.vault, session.copy, session.work)


def _records(settings) -> dict:
    return json.loads((settings.data_dir / "ships.json").read_text())


def test_allowing_the_reviewed_revision_ships_it_and_the_workflow_moves_to_learn(settings):
    agent, session = _passed(settings)
    project = settings.vault_dir / "Aura"

    agent.decide("terminal", [True])

    assert (project / "answer.txt").read_text() == "changed by the isolated assistant"
    ledger = session.ledger
    workflow_moves = [(m.to_stage, m.actor) for m in ledger.moves if m.subject == ledger.id]
    assert workflow_moves[-2:] == [("ship", "User"), ("learn", "User")]
    assert any(e.stage == "ship" and e.status == "shipped" for e in ledger.evidence)
    message = git(project, "log", "-1", "--format=%B")
    assert "Ship: reviewed" in message and "Reviewed-revision: " in message
    (record,) = _records(settings).values()
    assert record["reviewed"] is True and record["commit"] == git(project, "rev-parse", "HEAD")
    assert record["tickets"] == list(ledger.tickets) and record["override"] == ""


@pytest.mark.parametrize("setup, why", [
    ("no_ticket", "No ticket was planned"),
    ("in_review", "Review hasn't passed"),
    ("changed", "changed after Review"),
    ("partial", "Only some of the files"),
])
def test_allow_that_isnt_the_reviewed_revision_is_refused_and_writes_nothing(settings, setup, why):
    if setup == "no_ticket":
        agent, _ = _unticketed(settings)
    elif setup == "in_review":
        agent, _ = _reviewing(settings, ["failed", "passed"], [PASS, BLOCK])
        agent.send("terminal", _handoff("Check: python3 -m unittest\n"))
    else:
        agent, session = _passed(settings, two_files=setup == "partial")
        if setup == "changed":
            _edit(agent, session, "edited after Review")
    pending = agent.sessions["terminal"].pending
    allowed = [True] * len(pending) if setup != "partial" else [True] + [False] * (len(pending) - 1)
    project = settings.vault_dir / "Aura"

    with pytest.raises(ShipRefused, match=why):
        agent.decide("terminal", allowed)

    assert (project / "answer.txt").read_text() == "original"  # nothing was written
    assert not (settings.data_dir / "ships.json").exists()


def test_an_override_reason_ships_unreviewed_and_is_recorded(settings):
    agent, session = _unticketed(settings)
    project = settings.vault_dir / "Aura"

    agent.decide("terminal", [True], override="a typo fix; no ticket needed")

    assert (project / "answer.txt").read_text() == "changed by the isolated assistant"
    message = git(project, "log", "-1", "--format=%B")
    assert "Ship: unreviewed" in message and "Ship-override: a typo fix; no ticket needed" in message
    (record,) = _records(settings).values()
    assert record["reviewed"] is False and record["override"] == "a typo fix; no ticket needed"
    assert session.ledger.stage == "intake"  # an unreviewed Ship moves no stage
    note = [e for e in session.ledger.evidence if e.status == "unreviewed"]
    assert len(note) == 1 and "No ticket was planned" in note[0].output
    audit = (settings.audit_log).read_text()
    assert '"hol_ship"' in audit


def test_denying_every_file_is_never_gated(settings):
    agent, _ = _unticketed(settings)

    agent.decide("terminal", [False])

    assert (settings.vault_dir / "Aura" / "answer.txt").read_text() == "original"
    assert not (settings.data_dir / "ships.json").exists()


def test_a_kept_session_follows_the_same_rule(settings):
    agent, session = _passed(settings)
    session_id = session.root.name
    agent.stop("terminal")

    agent.decide_kept(session_id, [True])

    (record,) = _records(settings).values()
    assert record["reviewed"] is True and record["session"] == session_id


def test_a_kept_session_without_review_needs_a_reason(settings):
    agent, _ = _unticketed(settings)
    session_id = agent.sessions["terminal"].root.name
    agent.stop("terminal")

    with pytest.raises(ShipRefused, match="No ticket was planned"):
        agent.decide_kept(session_id, [True])
    agent.decide_kept(session_id, [True], override="kept from yesterday")
    (record,) = _records(settings).values()
    assert record["reviewed"] is False and record["override"] == "kept from yesterday"


def test_new_work_after_a_ship_starts_the_next_workflow_and_keeps_the_last(settings):
    agent, session = _passed(settings)
    agent.decide("terminal", [True])
    first_id = session.ledger.id
    developer_container = agent.developer.container
    developer_container.statuses += ["failed", "passed"]
    developer_container.reports += [PASS, PASS, PASS]

    result = agent.send("terminal", _handoff("Check: python3 -m unittest\n"))

    ledger = agent.sessions["terminal"].ledger
    assert ledger.id == f"{session.root.name}.2" and ledger.id != first_id
    assert any("opened" in line for line in result["output"])
    archived = json.loads((session.root / "workflow-1.json").read_text())
    assert archived["id"] == first_id and archived["stage"] == "closed"



# ── Dozer's pre-push checks (W8b §2) ────────────────────────────────────────────────────────────


@pytest.fixture
def pushing(settings, tmp_path):
    """The server, with Aura/'s history connected to a local bare repository standing in for GitHub
    (set directly: set_remote accepts only GitHub URLs)."""
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app
    from aura.ship_records import ShipRecords
    from aura.vault_git import VaultRepo

    token = "t0ken-" + "x" * 40
    project = settings.project_sandbox_dir
    project.mkdir(parents=True)
    (project / "a.txt").write_text("a")
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    client.headers["Authorization"] = f"Bearer {token}"
    repo = VaultRepo(project, aura.toolbox.audit)
    repo.ensure()
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git(project, "remote", "add", "origin", str(remote))
    git(project, "push", "-q", "origin", "main")  # the baseline is on "GitHub" already
    git(project, "fetch", "-q", "origin")
    return client, repo, project, remote, ShipRecords(settings.data_dir / "ships.json")


def _commit(repo, project, text):
    (project / "a.txt").write_text(text)
    return repo.commit(f"neo: {text}", ["a.txt"])


def test_reviewed_commits_stay_local_even_with_a_legacy_remote(pushing):
    client, repo, project, remote, ships = pushing
    sha = _commit(repo, project, "one")
    ships.add(sha, reviewed=True, snapshot="s", session="h-1", tickets=["T-1"], security_checked=True)

    report = client.get("/v1/hol/history/check").json()
    assert report["clear"] and [c["status"] for c in report["commits"]] == ["reviewed"]
    pushed = client.post("/v1/hol/history/push", json={})
    assert pushed.status_code == 409 and "stays on this Mac" in pushed.text
    assert git(remote, "rev-parse", "main") != sha


@pytest.mark.parametrize("kind", ["unreviewed", "no_record", "architect", "unchecked"])
def test_unreviewed_history_stays_local_even_with_confirmation(pushing, kind):
    client, repo, project, remote, ships = pushing
    sha = _commit(repo, project, "one")
    if kind != "no_record":
        ships.add(sha, reviewed=kind in ("architect", "unchecked"), snapshot="s", session="h-1", tickets=[],
                  override="typo" if kind == "unreviewed" else "", architect_review_required=kind == "architect",
                  security_checked=kind != "unchecked")

    refused = client.post("/v1/hol/history/push", json={})  # the app's push before W8b: an empty body
    assert refused.status_code == 409
    check = refused.json()["push_check"]
    assert check["needs_confirmation"] == [sha] and check["commits"][0]["status"] == kind
    assert git(remote, "rev-parse", "main") != sha  # nothing was sent

    pushed = client.post("/v1/hol/history/push", json={"confirm": [sha]})
    assert pushed.status_code == 409 and "stays on this Mac" in pushed.text
    assert git(remote, "rev-parse", "main") != sha


def test_a_stale_or_partial_confirmation_is_refused(pushing):
    client, repo, project, remote, _ships = pushing
    first = _commit(repo, project, "one")
    confirmed = client.get("/v1/hol/history/check").json()["needs_confirmation"]
    assert confirmed == [first]
    second = _commit(repo, project, "two")  # a new commit after the user saw the list

    stale = client.post("/v1/hol/history/push", json={"confirm": confirmed})
    assert stale.status_code == 409 and stale.json()["push_check"]["needs_confirmation"] == [first, second]
    partial = client.post("/v1/hol/history/push", json={"confirm": [second]})
    assert partial.status_code == 409
    assert git(remote, "rev-parse", "main") not in (first, second)


def test_the_check_is_recorded_in_the_audit_log_and_neo_logs(pushing, settings):
    client, repo, project, _remote, _ships = pushing
    _commit(repo, project, "one")

    client.post("/v1/hol/history/push", json={})

    entries = [json.loads(line) for line in settings.audit_log.read_text().splitlines()]
    (check,) = [e for e in entries if e.get("event") == "hol_prepush_checked"]
    assert check["allowed"] is False and check["commits"] == 1
    assert list((settings.vault_dir / "Neo_Logs").rglob("vault-history*"))


def test_legacy_remote_is_hidden_and_cannot_receive_a_checked_head(pushing):
    client, repo, project, remote, _ = pushing
    sha = _commit(repo, project, "one")
    before = git(remote, "rev-parse", "main")
    later = _commit(repo, project, "two")
    assert client.get("/v1/hol/history").json()["remote"] is None
    assert client.post("/v1/hol/history/push", json={"confirm": [sha, later]}).status_code == 409
    assert git(remote, "rev-parse", "main") == before
    assert [commit for commit, _ in repo.unpushed()] == [sha, later]


# ── The skills Aura's server runs (W8b §3) ──────────────────────────────────────────────────────


class FakeSkills:
    """Stands in for the Workshop's SkillManager: answers from a script, or raises."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def run_json(self, name, inputs):
        from aura.skills import SkillNotInstalled

        self.calls.append((name, inputs))
        answer = self.answers.get(name)
        if answer is None:
            raise SkillNotInstalled(f"{name} isn't installed")
        if isinstance(answer, Exception):
            raise answer
        return answer


def _with_skills(settings, answers, reports=(PASS, PASS, PASS)):
    from types import SimpleNamespace

    agent, developer = _reviewing(settings, ["failed", "passed", "passed"], list(reports))
    skills = FakeSkills(answers)
    developer.workshop = SimpleNamespace(manager=skills)
    agent.send("terminal", _handoff("Check: python3 -m unittest\n"))
    return agent, developer, skills


SPEC = {"valid": True, "summary": "R1 touched at Aura/answer.txt:1"}
CONTROLS = {"valid": True, "summary": "No controls triggered.", "architect_review_required": False}
SCOPE = {"valid": True, "errors": [], "warnings": [], "secrets_found": []}


def test_review_runs_both_skills_records_them_and_gives_the_reviewers_their_summaries(settings):
    agent, developer, skills = _with_skills(settings, {"spec_review": SPEC, "security_controls": CONTROLS,
                                                       "diff_scope_review": SCOPE})
    ledger = agent.sessions["terminal"].ledger
    (ticket,) = ledger.tickets.values()

    assert ticket.stage == "passed"
    runs = {name: inputs for name, inputs in skills.calls}
    assert set(runs) == {"spec_review", "diff_scope_review", "security_controls"}
    assert json.loads(runs["diff_scope_review"]["approved_scope"]) == ["Aura/answer.txt"]  # the changed files in scope
    assert runs["diff_scope_review"]["diff"] == runs["spec_review"]["diff"] and runs["diff_scope_review"]["evidence"]
    assert runs["spec_review"]["diff"].startswith("--- a/Aura/answer.txt\n+++ b/Aura/answer.txt")
    assert "Goal: answer.txt says hello" in runs["spec_review"]["spec"]
    assert set(runs["spec_review"]) == {"spec", "diff"}  # spec_review 1.2.0 has no scope; diff_scope_review is the gate
    recorded = {(e.command, e.status, e.stage) for e in ledger.evidence if e.kind == "skill"}
    assert recorded == {("spec_review", "ok", "review"), ("diff_scope_review", "ok", "review"),
                        ("security_controls", "ok", "review")}
    for review in developer.container.reviews:
        assert "Advisory: offline skills" in review["prompt"]
        assert "R1 touched at Aura/answer.txt:1" in review["prompt"]


@pytest.mark.parametrize("answers, status", [
    ({}, "not_installed"),
    ({"spec_review": RuntimeError("boom"), "security_controls": RuntimeError("boom"),
      "diff_scope_review": RuntimeError("boom")}, "failed"),
    ({"spec_review": {"valid": False, "errors": ["diff too large"]},
      "security_controls": {"valid": False, "errors": ["diff too large"]},
      "diff_scope_review": {"valid": False, "errors": ["diff too large"]}}, "invalid"),
])
def test_a_missing_or_failing_skill_is_recorded_and_never_blocks_review(settings, answers, status):
    agent, _developer, _skills = _with_skills(settings, answers)
    ledger = agent.sessions["terminal"].ledger
    (ticket,) = ledger.tickets.values()

    assert ticket.stage == "passed"
    assert {e.status for e in ledger.evidence if e.kind == "skill" and e.stage == "review"} == {status}


def test_a_retried_review_doesnt_run_the_skills_again(settings):
    agent, developer, skills = _with_skills(settings, {"spec_review": SPEC, "security_controls": CONTROLS,
                                                       "diff_scope_review": SCOPE},
                                            reports=(PASS, None))  # Jones's run fails: Review runs again
    developer.container.reports += [PASS, PASS]
    agent.decide("terminal", [True], override="test: allowed before Review finished")
    agent.send("terminal", "Carry on.")

    (ticket,) = agent.sessions["terminal"].ledger.tickets.values()
    assert ticket.stage == "passed"
    assert [name for name, _ in skills.calls] == ["spec_review", "diff_scope_review", "security_controls"]


def test_an_architect_flag_from_review_goes_into_the_ship_record(settings):
    flagged = {**CONTROLS, "architect_review_required": True}
    agent, _developer, _skills = _with_skills(settings, {"spec_review": SPEC, "security_controls": flagged})

    agent.decide("terminal", [True])

    (record,) = _records(settings).values()
    assert record["reviewed"] is True and record["architect_review_required"] is True
    assert record["security_checked"] is True  # flagged is an answer


def test_a_reviewed_ship_commits_with_release_notes_subject_and_body(settings):
    notes = {"valid": True, "subject": "Make answer.txt say hello", "body": "- Other: Aura/answer.txt (+1 −1)",
             "summary": "# Release notes"}
    agent, _developer, skills = _with_skills(settings, {"spec_review": SPEC, "security_controls": CONTROLS,
                                                       "release_notes": notes})
    agent.decide("terminal", [True])

    message = git(settings.vault_dir / "Aura", "log", "-1", "--format=%B")
    assert message.startswith("neo: Make answer.txt say hello\n\n- Other: Aura/answer.txt (+1 −1)")
    assert "Ship: reviewed" in message and "Files: answer.txt." in message  # the notes don't drop the file list
    (_, inputs) = next(call for call in skills.calls if call[0] == "release_notes")
    assert json.loads(inputs["verdicts"]) == {"Smith": "PASS", "Jones": "PASS", "Brown": "PASS"}
    assert inputs["check_evidence"] == "`python3 -m unittest` passed"


def test_a_file_outside_the_tickets_scope_reaches_the_reviewers_evidence(settings):
    """spec_review 1.2.0 dropped its scope list: diff_scope_review is the scope check Review runs."""
    outside = {"valid": False, "errors": ["diff changes files outside approved_scope: Aura/config.py"],
               "warnings": [], "secrets_found": []}
    agent, developer, _skills = _with_skills(settings, {"spec_review": SPEC, "security_controls": CONTROLS,
                                                        "diff_scope_review": outside})
    ledger = agent.sessions["terminal"].ledger
    assert ("diff_scope_review", "invalid") in {(e.command, e.status) for e in ledger.evidence if e.kind == "skill"}
    for review in developer.container.reviews:
        assert "diff_scope_review (invalid): diff changes files outside approved_scope: Aura/config.py" in review["prompt"]


def test_the_scope_check_gets_the_changed_files_the_servers_scope_rule_accepts(settings):
    """A ticket's scope may name a folder; the skill takes exact paths. A file outside the scope stays
    in the diff and out of approved_scope, so the skill reports it."""
    from types import SimpleNamespace

    agent, developer = _reviewing(settings, ["failed", "passed", "passed"], [PASS, PASS, PASS])
    run = developer.container.run

    def with_extra(engine, workspace, *args, **kwargs):
        result = run(engine, workspace, *args, **kwargs)
        (workspace / "Aura" / "zz_extra.py").write_text("X = 1\n")
        return result

    developer.container.run = with_extra
    skills = FakeSkills({"spec_review": SPEC, "security_controls": CONTROLS, "diff_scope_review": SCOPE})
    developer.workshop = SimpleNamespace(manager=skills)
    agent.send("terminal", _handoff("Check: python3 -m unittest\n"))

    given = dict(skills.calls)["diff_scope_review"]
    assert json.loads(given["approved_scope"]) == ["Aura/answer.txt"]
    assert "+++ b/Aura/zz_extra.py" in given["diff"]


def test_without_release_notes_the_ship_keeps_todays_message(settings):
    agent, _developer, _skills = _with_skills(settings, {})
    agent.decide("terminal", [True])

    message = git(settings.vault_dir / "Aura", "log", "-1", "--format=%B")
    assert message.startswith("neo: answer.txt says hello") and "Ship: reviewed" in message
    ledger = agent.sessions["terminal"].ledger
    assert any(e.stage == "ship" and e.kind == "skill" and e.status == "not_installed" for e in ledger.evidence)


# ── Code-review fixes (2026-12-03) ──────────────────────────────────────────────────────────────


def test_the_skills_get_the_whole_diff_not_the_cards_trimmed_one(settings):
    """The card trims a change at 60 lines, but its hunk header still counts them all: a skill
    parsing that would read the next file's headers as content and miss the file."""
    from types import SimpleNamespace

    agent, developer = _reviewing(settings, ["failed", "passed", "passed"], [PASS, PASS, PASS])
    run = developer.container.run

    def long_change(engine, workspace, *args, **kwargs):
        result = run(engine, workspace, *args, **kwargs)
        (workspace / "Aura" / "answer.txt").write_text("".join(f"line {i}\n" for i in range(100)))
        (workspace / "Aura" / "zz_governor.py").write_text("ALLOW = True\n")
        return result

    developer.container.run = long_change
    skills = FakeSkills({"spec_review": SPEC, "security_controls": CONTROLS})
    developer.workshop = SimpleNamespace(manager=skills)
    agent.send("terminal", _handoff("Check: python3 -m unittest\n"))

    diff = dict(skills.calls)["security_controls"]["diff"]
    assert "+line 99" in diff
    assert "--- /dev/null\n+++ b/Aura/zz_governor.py\n@@ -0,0 +1 @@\n+ALLOW = True" in diff


def test_a_security_check_that_didnt_answer_is_listed_at_push(settings):
    agent, _developer, _skills = _with_skills(settings, {"spec_review": SPEC})  # security_controls missing

    agent.decide("terminal", [True])

    (record,) = _records(settings).values()
    assert record["reviewed"] is True and record["security_checked"] is False


def test_a_failed_skill_run_is_tried_again_on_the_retried_review(settings):
    agent, developer, skills = _with_skills(settings, {"spec_review": SPEC, "diff_scope_review": SCOPE,
                                                       "security_controls": RuntimeError("docker down")},
                                            reports=(PASS, None))  # Jones's run fails: Review runs again
    skills.answers["security_controls"] = CONTROLS
    developer.container.reports += [PASS, PASS]
    agent.decide("terminal", [True], override="test: allowed before Review finished")
    agent.send("terminal", "Carry on.")

    assert [name for name, _ in skills.calls] == ["spec_review", "diff_scope_review", "security_controls",
                                                  "security_controls"]
    ledger = agent.sessions["terminal"].ledger
    assert ledger.security_checked(list(ledger.tickets))


def test_a_reviewed_allow_that_lands_only_partly_is_recorded_unreviewed(settings):
    agent, session = _passed(settings, two_files=True)
    project = settings.vault_dir / "Aura"
    (project / "answer.txt").write_text("the user edited the Vault meanwhile")

    lines = agent.decide("terminal", [True, True])["output"]

    assert any(line.startswith("Not applied") for line in lines)
    (record,) = _records(settings).values()
    assert record["reviewed"] is False
    message = git(project, "log", "-1", "--format=%B")
    assert "Ship: unreviewed" in message and "couldn't be applied" in message
    assert all(m.to_stage != "ship" for m in session.ledger.moves if m.subject == session.ledger.id)


def test_an_override_reason_is_masked_before_it_reaches_the_history(settings):
    agent, _session = _unticketed(settings)
    token = "xoxb-" + "1234567890-abcdefghij"

    agent.decide("terminal", [True], override=f"pasted {token} by mistake")

    assert token not in git(settings.vault_dir / "Aura", "log", "-1", "--format=%B")
    assert token not in (settings.data_dir / "ships.json").read_text()


def test_with_nothing_unpushed_push_sends_nothing(pushing, settings):
    client, _repo, _project, _remote, _ships = pushing

    response = client.post("/v1/hol/history/push", json={})

    assert response.status_code == 409 and "stays on this Mac" in response.text
    assert '"hol_git_pushed"' not in settings.audit_log.read_text()


def intent_forward(settings):
    from test_hol_agent import EngineStub, ReviewingContainer
    from test_neo_plan_approval import bound_proposal

    from aura.neo_agents import ReviewEnvelope

    agent, dev, s, cfg = bound_proposal(settings)
    agent.decide_plan("terminal", s.proposed_digest, False)
    dev.engines["claude"] = EngineStub()
    dev.container = ReviewingContainer(["failed", "failed", "passed", "passed"], [PASS]*3)
    forward = _handoff("Check: python3 -m unittest\nExpected failure: check said failed\n").replace(
        "answer.txt says hello", "Build wc")
    handoff = ReviewEnvelope.from_forwarded_message(forward).feedback_summary
    s.chatview = [("Trinity", f"<<NEO HANDOFF>>\n{handoff}\n<<END NEO HANDOFF>>")]
    agent.send("terminal", forward)
    assert not s.ledger.tickets
    card = agent.plan_view("terminal")
    assert card["intent"]["enforced"]
    agent.decide_plan("terminal", card["digest"], True, card["intent"]["ack"])
    return agent, dev, s, cfg


def test_intent_forward_to_review_and_ship_keeps_the_reference(settings):
    agent, dev, s, cfg = intent_forward(settings)
    assert len(dev.container.reviews) == 3
    assert all(r["read_only"] and "Required evidence" in r["prompt"] for r in dev.container.reviews)
    assert all(s.intent_ref["trace"] not in r["prompt"] for r in dev.container.reviews)
    agent.decide("terminal", [True])
    row, = _records(cfg).values()
    assert row["reviewed"] and row["intent"]["reference"] == s.intent_ref
    agent.stop("terminal")
    kept = cfg.data_dir / "hol-workflows" / s.root.name
    assert {p.name for p in kept.iterdir()} == {"workflow.json"}
    assert agent.intent.store.current(row["intent"]["reference"])["resolution"]["status"] == "resolved"


def test_intent_outside_scope_and_tampered_ticket_never_ship(settings):
    agent, _, s, cfg = intent_forward(settings)
    (s.work / "Aura" / "other.txt").write_text("outside")
    s.pending = vt.collect(agent.vault, s.copy, s.work)
    with pytest.raises(ShipRefused):
        agent.decide("terminal", [True]*len(s.pending), override="ship despite no review")
    assert not (cfg.vault_dir / "Aura" / "other.txt").exists()
    agent.decide("terminal", [False]*len(s.pending))


def test_bound_ship_refuses_changed_snapshot_during_final_check(settings):
    agent, dev, s, cfg = intent_forward(settings)
    run = dev.container.run_check

    def mutate(*args):
        outcome = run(*args)
        (s.work / "Aura" / "answer.txt").write_text("swapped during check")
        return outcome

    dev.container.run_check = mutate
    with pytest.raises(ShipRefused):
        agent.decide("terminal", [True])
    assert (cfg.vault_dir / "Aura" / "answer.txt").read_text() == "original"


def test_bound_ship_after_restart_requires_the_same_record(settings):
    from aura.hol_agent import HolAgent

    agent, dev, s, cfg = intent_forward(settings)
    agent.stop("terminal")
    new = HolAgent(dev, agent.vault, agent.audit)
    new.decide_kept(s.root.name, [True])
    row, = _records(cfg).values()
    assert row["intent"]["plan"] == s.plan_digest
