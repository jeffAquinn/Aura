"""Security T4j: the outbound ledger (docs/security-containment-plan.md, T4).

Before a holder's content leaves this Mac, or goes to another program on it, the attempt is on record:
the holder, the destination's class and the time, never an address or a payload. It is settled when the
send ends: confirmed, failed or unknown. Synthetic data only."""

from __future__ import annotations

import pytest
from test_lineage import app, owner, policy, sha  # noqa: F401

from aura import lineage as lin
from aura.lineage import Lineage, holder

THREAD = holder("thread", "t-sends")


@pytest.fixture
def records(tmp_path):
    (tmp_path / "vault").mkdir()
    found = Lineage(tmp_path / "data", tmp_path / "vault")
    found.begin(THREAD)
    return found


def sends(found, who: str = THREAD) -> list[tuple[str, str]]:
    return [(row["destination"], row["outcome"]) for row in found.outbound_of(who)]


def test_a_send_is_on_record_before_it_goes_and_settled_when_it_ends(records):
    with lin.sending(records, THREAD, "model:anthropic"):
        assert sends(records) == [("model:anthropic", "attempted")]  # before anything left
    with pytest.raises(RuntimeError), lin.sending(records, THREAD, "connector:slack"):
        raise RuntimeError("the service refused it")
    with lin.sending(records, THREAD, "engine:openai") as sent:
        sent.outcome = "unknown"  # given up on: it may still have arrived
    with lin.sending(records, THREAD, "computer") as sent:
        sent.outcome = "failed"  # the caller knows nothing was transmitted
    # A send that raised is unknown, not failed: a stop, a timeout or an error reply come after the content went.
    assert sends(records) == [("model:anthropic", "confirmed"), ("connector:slack", "unknown"), ("engine:openai", "unknown"),
                              ("computer", "failed")]
    row = records.outbound_of(THREAD)[0]
    assert set(row) == {"id", "holder", "destination", "at", "outcome"}  # no address, no payload


def test_a_send_that_cant_be_recorded_is_not_made_and_the_users_own_names_no_holder(records, monkeypatch):
    with lin.sending(records, None, "connector:slack"), lin.sending(None, THREAD, "connector:slack"):
        pass  # the user's own action, or no records wired: nothing to record
    assert sends(records) == []
    with pytest.raises(ValueError), lin.sending(records, THREAD, "https://example.invalid/a?b=c"):
        pytest.fail("an address is never a destination class")

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")
    monkeypatch.setattr(records, "outbound", fails)
    made = []
    with pytest.raises(OSError), lin.sending(records, THREAD, "model:anthropic"):
        made.append("sent")
    assert made == []


def test_a_model_request_that_leaves_this_mac_is_recorded_and_one_that_stays_is_not(records):
    from aura.middleware import LineageMiddleware
    where = {"destination": "model:anthropic"}
    middleware = LineageMiddleware(lambda: THREAD, sends=lambda: (records, where["destination"]))
    seen = []

    def handler(request):
        seen.append(sends(records))
        return "the reply"
    assert middleware.wrap_model_call(object(), handler) == "the reply"
    assert seen == [[("model:anthropic", "attempted")]] and sends(records) == [("model:anthropic", "confirmed")]
    where["destination"] = None  # a model on this Mac
    middleware.wrap_model_call(object(), handler)
    assert len(records.outbound_of(THREAD)) == 1
    # If the attempt can't be recorded, the request isn't sent, and the user is told.
    where["destination"] = "model:anthropic"
    records.close()
    answer = middleware.wrap_model_call(object(), handler)
    assert "nothing was sent" in answer.content and len(seen) == 2


def test_a_request_to_a_connected_service_is_recorded_for_the_conversation(records):
    from types import SimpleNamespace

    from aura.connections import ConnectionsError
    from aura.connections.actions import _slack

    class Http:
        def __init__(self):
            self.ok = True

        def post(self, url, json, headers):
            return SimpleNamespace(content=b"x", json=lambda: {"ok": self.ok, "error": "channel_not_found"})
    http = Http()
    slack = SimpleNamespace(http=http, token=lambda: "tok-" + "en", records=records)
    with lin.acting_for(THREAD):
        _slack(slack, "chat.postMessage", http="POST", channel="C0123456", text="hello")
        http.ok = False
        with pytest.raises(ConnectionsError):
            _slack(slack, "chat.postMessage", http="POST", channel="C0123456", text="hello")
    assert sends(records) == [("connector:slack", "confirmed"), ("connector:slack", "unknown")]  # Slack had it, and refused it


def test_a_web_search_records_each_service_the_query_went_to(records, tmp_path):
    from aura.audit import AuditLog
    from aura.tools.web import WebSearch

    def down(query, limit):
        raise RuntimeError("quota")
    search = WebSearch(None, AuditLog(tmp_path / "audit.jsonl"), tavily=down, duckduckgo=lambda query, limit: [])
    search.records = records
    search.gate.consume = lambda tool_call_id, query: None  # the user's approval of the query is tested elsewhere
    with lin.acting_for(THREAD):
        search.search("tides in the bay", tool_call_id="call-1")
    assert sends(records) == [("web:tavily", "unknown"), ("web:duckduckgo", "confirmed")]


def test_an_action_in_another_app_is_recorded_for_the_session(records, tmp_path):
    from test_computer import approved, bridge_for
    session = holder("neo", "h-aaaa1111")
    bridge, _rows, _clock, seen = bridge_for(tmp_path, approved(), {"ok": True, "text": "typed"})
    bridge.records, bridge.holder = records, session
    assert bridge.handle({"tool": "type_text", "args": {"app": "com.apple.dt.Xcode", "text": "some words"}})["ok"]
    assert sends(records, session) == [("computer", "confirmed")] and len(seen) == 1
    records.outbound = lambda *args: (_ for _ in ()).throw(OSError("the records can't be written"))
    refused = bridge.handle({"tool": "type_text", "args": {"app": "com.apple.dt.Xcode", "text": "more words"}})
    assert not refused["ok"] and "recorded" in refused["error"] and len(seen) == 1  # the app never saw it


@pytest.mark.usefixtures("editing_turns")
def test_an_engines_run_and_a_ship_are_the_sessions_sends(settings):
    from test_lineage_jobs import neo
    agent, aura, project = neo(settings)
    found = aura.toolbox.lineage
    ran_as = []
    real = agent.developer.container.run

    def run(*args, **kwargs):
        ran_as.append(lin.current())
        return real(*args, **kwargs)
    agent.developer.container.run = run
    agent.start("terminal", "review", "Make the requested scoped change.", "codex", project)
    who = holder("neo", agent.sessions["terminal"].root.name)
    result = agent.send("terminal", "Change answer.txt.")
    assert ran_as and set(ran_as) == {who}  # the engine ran as the session, so its send is the session's
    agent.decide("terminal", [True] * len(result["changes"]), override="test: allowed before Review")
    assert ("ship", "confirmed") in sends(found, who)
    agent.stop("terminal")


def test_the_anchor_moves_up_at_a_clean_shutdown_and_a_locked_start_is_not_sticky(tmp_path, monkeypatch):
    import json
    import sqlite3 as real

    (tmp_path / "vault").mkdir()
    first = Lineage(tmp_path / "data", tmp_path / "vault")
    first.begin(THREAD)
    assert first.checkpoint() is False  # no anchor yet: a hold makes the first one
    assert first.write_anchor(trusted=True)
    flagged_at = json.loads(first.anchor_path.read_bytes())["seq"]
    first.read(THREAD, None, sha(b"more work"))
    assert first.checkpoint() and json.loads(first.anchor_path.read_bytes())["seq"] > flagged_at
    first.close()

    def busy(*args, **kwargs):
        raise real.OperationalError("database is locked")
    monkeypatch.setattr(lin.sqlite3, "connect", busy)
    stuck = Lineage(tmp_path / "data", tmp_path / "vault")
    hold = policy((tmp_path / "vault" / "x.md", b"x"))
    assert stuck.blocks(THREAD, hold) and stuck.affected(hold).uncertain  # nothing can be asked in this run
    assert not stuck.uncertain_marker.exists() and stuck.checkpoint() is False  # and nothing is made sticky
    monkeypatch.undo()
    again = Lineage(tmp_path / "data", tmp_path / "vault")
    assert not again.affected(hold).uncertain and not again.uncertain_marker.exists()  # a restart ends it


def test_a_held_files_name_is_not_listed_while_a_hold_is_active(app, owner):  # noqa: F811
    _, aura = app
    vault = aura.toolbox.vault
    (vault.root / "Notes").mkdir()
    (vault.root / "Notes" / "merger-with-acme.md").write_text("SOURCE-MARK\n")
    (vault.root / "Notes" / "groceries.md").write_text("milk\n")
    assert "merger-with-acme.md" in vault.list("Notes")
    owner.flag(vault.root / "Notes" / "merger-with-acme.md")
    listing = vault.list("Notes")
    assert "merger-with-acme.md" not in listing and "groceries.md" in listing
    # nor is a held file named as clutter
    import os
    import time
    scratch = vault.root / "_scratch"
    scratch.mkdir(exist_ok=True)
    for name, text in (("merger-draft.md", "SOURCE-MARK\n"), ("old-list.md", "eggs\n")):
        (scratch / name).write_text(text)
        os.utime(scratch / name, (time.time() - 30 * 86400,) * 2)
    named = [item["path"] for item in vault.find_clutter()]
    assert "_scratch/old-list.md" in named and "_scratch/merger-draft.md" not in named  # the same bytes as the held file


def test_neos_web_reads_run_as_his_session(tmp_path):
    # Code review, 2026-12-23: the bridge answered each request on a thread with no holder, so the
    # address was sent with nothing on the ledger.
    from test_web_bridge import ID1, answer, bridge, reading, request
    read, rows, ran_as = reading(tmp_path), [], []
    read.sites.approve("docs.python.org", by="user")
    real = read.reader.scrape
    read.reader.scrape = lambda url, stop=None: ran_as.append(lin.current()) or real(url, stop=stop)
    b = bridge(tmp_path, read, rows)
    b.holder = holder("neo", "h-aaaa1111")
    b.prepare()
    request(b, ID1, "read_page", {"url": "https://docs.python.org/3/"})
    b.poll_once()
    assert answer(b, ID1)["ok"] and ran_as == [holder("neo", "h-aaaa1111")]


def test_a_summary_and_the_planner_are_on_the_ledger_only_when_their_model_is_off_this_mac(app):  # noqa: F811
    from types import SimpleNamespace
    _, aura = app
    found, who = aura.toolbox.lineage, aura._holder()
    found.begin(who)
    here, away = SimpleNamespace(provider="omlx", model="m"), SimpleNamespace(provider="anthropic", model="m")
    assert aura._destination_of(here) is None and aura._destination_of(away) == "model:anthropic"
    aura._runs_here_now = lambda choice: (_ for _ in ()).throw(RuntimeError("no answer"))
    assert aura._destination_of(here) == "model:omlx"  # not established: counted as leaving
    del aura._runs_here_now
    with aura._sending_to(here), aura._sending_to(None):
        pass
    assert sends(found, who) == []
    with aura._sending_to(away):
        assert sends(found, who) == [("model:anthropic", "attempted")]
    assert sends(found, who) == [("model:anthropic", "confirmed")]


def test_an_engine_that_cant_be_put_on_the_ledger_doesnt_start(records, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from aura.developer import container as dc
    box = dc.DevContainer(SimpleNamespace(holds=SimpleNamespace(snapshot=lambda: SimpleNamespace(restricted=False), lineage=records)),
                          SimpleNamespace(), SimpleNamespace(record=lambda *a, **k: None))
    ran = []
    monkeypatch.setattr(box, "ensure", lambda *a, **k: "docker", raising=False)
    monkeypatch.setattr(box, "_start_proxy", lambda *a, **k: SimpleNamespace(ip="10.0.0.2", network="net"))
    monkeypatch.setattr(box, "_stop_proxy", lambda *a, **k: [])
    monkeypatch.setattr(box, "argv", lambda *a, **k: ["docker", "run"])
    monkeypatch.setattr(box, "_run_engine", lambda *a, **k: ran.append(lin.current()) or dc.RunOutcome(exit_code=0, ok=True))
    monkeypatch.setattr(dc.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(dc, "container_limits", lambda argv: {})
    monkeypatch.setattr(dc, "named_network", lambda limits: limits)
    engine = SimpleNamespace(name="claude", label="Claude Code", vendor="Anthropic", hosts=("example.invalid",),
                             prepare=lambda run_dir: None, finish=lambda run_dir: None)
    session = holder("neo", "h-aaaa1111")

    def go():
        return lin.run_as(session, box.run, engine, tmp_path, tmp_path, "the task", 0.0, 5, lambda event: None, None)
    outcome = go()
    assert outcome.ok and ran == [session] and sends(records, session) == [("engine:anthropic", "confirmed")]
    records.outbound = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("the records can't be written"))
    refused = go()
    assert len(ran) == 1 and "records" in (refused.error or "")  # it never started
