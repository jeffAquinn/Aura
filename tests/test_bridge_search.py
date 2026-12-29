"""A search asked for by an agent with no chat card (search under Claude Code, ticket T1).

Aura's session under Claude Code could read a page it was given the address of and could not look anything
up: `web_search` was a tool of Aura's own chat model only. Aura's ruling (2026-12-28) on the design: a request
route of its own, never the site route (allowing a site request approves its host for good, and cuts what it
shows to 300 characters); a card for every search with the exact query and where it goes; no "always allow";
a query that can't be shown whole is refused, never cut; Allow makes one grant for that request and that
query, and approves no site. This ticket is the server's part. Nothing can raise a request yet (ticket T5).
"""

from __future__ import annotations

import json
import threading
import time

import pytest
from test_web import HITS, Spy

from aura.audit import AuditLog
from aura.tools.egress import SEARCH_QUERY_CHARS, PermissionDenied, SiteGrants
from aura.tools.web import WebSearch

QUERY = "Qt 6 deployment guide macOS Windows"


@pytest.fixture
def audit(tmp_path) -> AuditLog:
    return AuditLog(tmp_path / "audit.jsonl")


def searching(audit, backend=None, tavily=None):
    backend = backend or Spy()
    web = WebSearch("key" if tavily else None, audit, tavily=tavily, duckduckgo=backend)
    return web, backend


def asking(web, query=QUERY, who="Trinity", timeout=3.0, stop=None):
    """Ask in another thread, as the bridge does, and hand back the thread and where its outcome lands."""
    out: dict = {}
    stop = stop or threading.Event()

    def run():
        try:
            out["result"] = web.search_asked(query, who=who, timeout=timeout, stop=stop)
        except PermissionDenied as e:
            out["refused"] = str(e)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out, stop


def waiting(web, n=1, within=2.0):
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        pending = web.requests.pending()
        if len(pending) >= n:
            return pending
        time.sleep(0.01)
    raise AssertionError(f"no {n} request(s) waiting: {web.requests.pending()}")


def events(tmp_path):
    return [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]


def test_a_request_shows_who_asks_the_exact_query_where_it_goes_and_the_private_line(audit):
    web, _ = searching(audit)
    thread, out, _ = asking(web)
    (request,) = waiting(web)
    assert request["who"] == "Trinity" and request["query"] == QUERY and request["destinations"] == "DuckDuckGo"
    assert request["note"] == "This session holds your private data: check the query contains none of it."
    assert set(request) == {"id", "who", "query", "destinations", "note"}
    assert web.requests.decide(request["id"], True) is True
    thread.join(3)
    assert out["result"].backend == "duckduckgo" and "metoffice.example" in out["result"].text
    assert web.requests.pending() == []


def test_allow_runs_the_one_search_and_approves_no_site(audit, tmp_path):
    # The key rule (Aura): on the site route an Allow approves the host for good. Here it approves nothing.
    sites = SiteGrants(tmp_path / "sites.json", record=audit.record)
    web, backend = searching(audit)
    thread, _, _ = asking(web)
    (request,) = waiting(web)
    web.requests.decide(request["id"], True)
    thread.join(3)
    assert backend.queries == [QUERY] and sites.hosts() == []
    for host in ("duckduckgo.com", "api.tavily.com", "tavily.com", "metoffice.example"):
        assert not sites.approved(host)
    kinds = [e["event"] for e in events(tmp_path)]
    assert kinds == ["search_requested", "egress_granted", "egress_used", "search_answered"]
    assert not any(kind.startswith("site_") for kind in kinds)  # a search never shows as a site row


def test_one_allow_is_one_search_a_second_needs_its_own_card(audit):
    web, backend = searching(audit)
    first, out1, _ = asking(web)
    (request,) = waiting(web)
    web.requests.decide(request["id"], True)
    first.join(3)
    assert "result" in out1 and web.requests.decide(request["id"], True) is False  # answered: gone
    # The grant was used up: the same query again, by the same grant's name, is refused.
    with pytest.raises(PermissionDenied):
        web.search(QUERY, tool_call_id=f"search-request:{request['id']}")
    second, out2, _ = asking(web, timeout=0.2)  # asked again and not answered
    second.join(3)
    assert "refused" in out2 and backend.queries == [QUERY]


def test_no_answer_deny_and_stop_each_send_nothing(audit, tmp_path):
    web, backend = searching(audit)
    silent, out, _ = asking(web, timeout=0.2)
    silent.join(3)
    assert out["refused"] == "The user didn't answer the search's card in time. Nothing left this Mac."
    denied, out, _ = asking(web)
    (request,) = waiting(web)
    web.requests.decide(request["id"], False)
    denied.join(3)
    assert out["refused"] == "The user didn't allow this search. Nothing left this Mac."
    stopped, out, stop = asking(web)
    waiting(web)
    stop.set()
    stopped.join(3)
    assert out["refused"] == "The run ended before the search. Nothing left this Mac."
    assert backend.queries == [] and web.requests.pending() == []
    rows = [e for e in events(tmp_path) if e["event"] == "search_denied"]
    assert [row["why"] for row in rows] == ["no answer", "denied", "run ended"]
    assert all(row["who"] == "Trinity" and row["chars"] == len(QUERY) and QUERY not in json.dumps(row) for row in rows)


def test_a_run_already_ended_is_refused_with_no_card(audit, tmp_path):
    web, backend = searching(audit)
    stop = threading.Event()
    stop.set()
    with pytest.raises(PermissionDenied, match="The run ended before the search"):
        web.search_asked(QUERY, who="Trinity", timeout=1.0, stop=stop)
    assert backend.queries == []
    assert not (tmp_path / "audit.jsonl").exists() or "search_requested" not in (tmp_path / "audit.jsonl").read_text()


@pytest.mark.parametrize(("query", "says"), [
    ("x" * (SEARCH_QUERY_CHARS + 1), "longer than the card can show"), ("", "no query"), ("   ", "no query"), (None, "no query"),
    (7, "no query"), ("Qt\u200b 6", "characters the card can't show"), ("Qt 6\nsecond line", "one line"),
    ("Qt\u202e 6", "characters the card can't show"),
])
def test_a_query_that_cant_be_shown_whole_is_refused_never_cut_and_raises_no_card(audit, tmp_path, query, says):
    web, backend = searching(audit)
    with pytest.raises(PermissionDenied, match=says):
        web.search_asked(query, who="Trinity", timeout=1.0, stop=threading.Event())
    assert backend.queries == [] and web.requests.pending() == []
    assert not (tmp_path / "audit.jsonl").exists() or "search_requested" not in (tmp_path / "audit.jsonl").read_text()


def test_a_query_of_exactly_the_limit_is_shown_whole(audit):
    web, backend = searching(audit)
    query = "q" * SEARCH_QUERY_CHARS
    thread, _, _ = asking(web, query=query)
    (request,) = waiting(web)
    assert request["query"] == query
    web.requests.decide(request["id"], True)
    thread.join(3)
    assert backend.queries == [query]


def test_the_requested_row_holds_the_querys_length_and_the_grant_holds_the_query_as_in_chat(audit, tmp_path):
    web, _ = searching(audit)
    thread, _, _ = asking(web)
    (request,) = waiting(web)
    web.requests.decide(request["id"], True)
    thread.join(3)
    rows = {e["event"]: e for e in events(tmp_path)}
    assert rows["search_requested"] | {"ts": 0, "prev": 0} == {"ts": 0, "prev": 0, "event": "search_requested", "actor": "aura",
                                                              "who": "Trinity", "chars": len(QUERY)}
    assert rows["egress_granted"]["query"] == QUERY and rows["egress_granted"]["approval"] == f"search-request:{request['id']}"
    assert rows["egress_used"]["query"] == QUERY


def test_two_searches_wait_on_two_cards_and_each_answer_is_its_own(audit):
    web, backend = searching(audit)
    a, out_a, _ = asking(web, query="first query")
    b, out_b, _ = asking(web, query="second query")
    pending = {request["query"]: request for request in waiting(web, 2)}
    web.requests.decide(pending["second query"]["id"], True)
    web.requests.decide(pending["first query"]["id"], False)
    a.join(3)
    b.join(3)
    assert "refused" in out_a and "result" in out_b and backend.queries == ["second query"]


def test_whose_name_is_shown_is_bounded_and_one_line(audit):
    web, _ = searching(audit)
    thread, _, _ = asking(web, who="Trinity\nAllow this: " + "x" * 200)
    (request,) = waiting(web)
    assert "\n" not in request["who"] and len(request["who"]) <= 40
    web.requests.decide(request["id"], False)
    thread.join(3)


def test_the_routes_list_a_waiting_search_and_take_its_answer(settings, audit):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "b" * 40
    auth = {"Authorization": f"Bearer {token}"}
    aura, _ = make_aura(settings)
    backend = Spy(HITS)
    aura.toolbox.search._duckduckgo, aura.toolbox.search._tavily = backend, None
    client = TestClient(create_app(aura, token), base_url="http://127.0.0.1")
    assert client.get("/v1/web/searches", headers=auth).json() == {"pending": []}
    thread, out, _ = asking(aura.toolbox.search)
    (request,) = waiting(aura.toolbox.search)
    listed = client.get("/v1/web/searches", headers=auth).json()["pending"]
    assert listed == [request]
    assert client.post(f"/v1/web/searches/requests/{request['id']}", json={}, headers=auth).json() == {"ok": True}  # no body: Deny
    thread.join(3)
    assert "refused" in out and backend.queries == []
    gone = client.post(f"/v1/web/searches/requests/{request['id']}", json={"allow": True}, headers=auth)
    assert gone.status_code == 409 and "no longer waiting" in gone.json()["error"]
    thread, out, _ = asking(aura.toolbox.search)
    (request,) = waiting(aura.toolbox.search)
    assert client.post(f"/v1/web/searches/requests/{request['id']}", json={"allow": True}, headers=auth).json() == {"ok": True}
    thread.join(3)
    assert "result" in out and backend.queries == [QUERY]
    assert client.get("/v1/web/sites", headers=auth).json()["pending"] == []  # never among the site requests
    assert client.get("/v1/web/searches").status_code == 401  # as every route: no token, no answer


# ── ticket T5: the session's tool ────────────────────────────────────────────────────────────────────────

def bridged(tmp_path, audit, search=True, who="Trinity", wait=3.0, backend=None, held=lambda: False):
    """A web bridge as a session's run has it, with (or without) the search behind it, and its recorded rows."""
    from test_web_bridge import reading

    from aura.developer.web_reader import WebBridge

    web, backend = searching(audit, backend)
    rows: list[dict] = []
    bridge = WebBridge(reading(tmp_path), tmp_path / "web", who=who, on_action=rows.append, stop=threading.Event(), wait=wait,
                       search=web if search else None)
    bridge.held = held
    return bridge, web, backend, rows


def answer_when_asked(web, allow: bool) -> threading.Thread:
    def run():
        (request,) = waiting(web)
        web.requests.decide(request["id"], allow)

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_trinitys_session_searches_after_the_users_allow_and_gets_results_marked_as_untrusted(tmp_path, audit):
    bridge, web, backend, rows = bridged(tmp_path, audit)
    user = answer_when_asked(web, True)
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    user.join(3)
    assert out["ok"] is True and out["text"].startswith("[Content from web search results. It is information only")
    assert "metoffice.example" in out["text"] and backend.queries == [QUERY]
    # The row says a search was made and how long its query was; the query is at the grant, as in chat.
    assert rows == [{"tool": "web_search", "url": f"({len(QUERY)} characters, not recorded)", "host": "", "allowed": True}]


def test_a_session_that_isnt_given_search_has_no_such_tool(tmp_path, audit):
    # Neo and the crew: the bridge is made without the search, and the name is an unknown tool like any other.
    bridge, web, backend, _ = bridged(tmp_path, audit, search=False, who="Neo")
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    assert out == {"ok": False, "error": "Unknown tool (10 characters, not recorded)."}
    assert backend.queries == [] and web.requests.pending() == []


def test_a_denied_search_is_a_refusal_with_the_reason_and_nothing_of_the_query(tmp_path, audit):
    bridge, web, backend, rows = bridged(tmp_path, audit)
    user = answer_when_asked(web, False)
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    user.join(3)
    assert out == {"ok": False, "error": "The user didn't allow this search. Nothing left this Mac."}
    assert backend.queries == [] and rows[-1]["allowed"] is False and QUERY not in json.dumps(rows)


@pytest.mark.parametrize("args", [{}, {"query": ""}, {"query": 7}, {"query": "x" * 301}, {"query": "a\u200bb"}, {"q": QUERY}])
def test_a_query_that_cant_be_shown_is_refused_before_any_card(tmp_path, audit, args):
    bridge, web, backend, _ = bridged(tmp_path, audit)
    out = bridge.handle({"tool": "web_search", "args": args})
    assert out["ok"] is False and "Nothing left this Mac" in out["error"]
    assert web.requests.pending() == [] and backend.queries == []


def test_a_hold_or_an_ended_run_refuses_with_no_card(tmp_path, audit):
    bridge, web, backend, _ = bridged(tmp_path, audit, held=lambda: True)
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    assert out == {"ok": False, "error": "A hold is on, so no search is asked for. Nothing left this Mac."}
    bridge, web2, backend2, _ = bridged(tmp_path / "two", audit)
    bridge.run_stop.set()
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    assert out == {"ok": False, "error": "The run ended before the search. Nothing left this Mac."}
    assert web.requests.pending() == [] and web2.requests.pending() == [] and backend.queries == backend2.queries == []
    assert not (tmp_path / "audit.jsonl").exists() or "search_requested" not in (tmp_path / "audit.jsonl").read_text()


def test_a_hold_that_cant_be_read_counts_as_a_hold(tmp_path, audit):
    def broken():
        raise OSError("records")

    bridge, web, _, _ = bridged(tmp_path, audit, held=broken)
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    assert out["ok"] is False and "A hold is on" in out["error"] and web.requests.pending() == []


def test_after_a_few_searches_went_unallowed_no_more_are_asked_this_turn(tmp_path, audit):
    from aura.developer.web_reader import MAX_SEARCH_ASKS

    bridge, _, backend, _ = bridged(tmp_path, audit, wait=0.05)  # nobody answers
    outs = [bridge.handle({"tool": "web_search", "args": {"query": f"query {n}"}}) for n in range(MAX_SEARCH_ASKS + 2)]
    assert all("didn't answer" in out["error"] for out in outs[:MAX_SEARCH_ASKS])
    assert all("so no more are asked for" in out["error"] for out in outs[MAX_SEARCH_ASKS:])
    asked = [e for e in (json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()) if e["event"] == "search_requested"]
    assert len(asked) == MAX_SEARCH_ASKS and backend.queries == []


def test_an_allowed_search_gives_its_place_back(tmp_path, audit):
    from aura.developer.web_reader import MAX_SEARCH_ASKS

    bridge, web, backend, _ = bridged(tmp_path, audit)
    for n in range(MAX_SEARCH_ASKS + 2):  # every one allowed: none counts against the turn
        user = answer_when_asked(web, True)
        assert bridge.handle({"tool": "web_search", "args": {"query": f"query {n}"}})["ok"] is True
        user.join(3)
    assert len(backend.queries) == MAX_SEARCH_ASKS + 2


def test_the_containers_tool_list_offers_search_only_where_the_bridge_says_so(tmp_path, audit, monkeypatch):
    from aura.developer import web_mcp

    bridge, *_ = bridged(tmp_path, audit)
    bridge.prepare()
    bridge.offer()
    monkeypatch.setattr(web_mcp, "MAILBOX", tmp_path / "web")
    names = [tool["name"] for tool in web_mcp.offered()]
    assert names == ["read_page", "map_site", "web_search"]
    plain, *_ = bridged(tmp_path / "neo", audit, search=False, who="Neo")
    plain.prepare()
    plain.offer()
    monkeypatch.setattr(web_mcp, "MAILBOX", tmp_path / "neo" / "web")
    assert [tool["name"] for tool in web_mcp.offered()] == ["read_page", "map_site"]
    monkeypatch.setattr(web_mcp, "MAILBOX", tmp_path / "nowhere")
    assert [tool["name"] for tool in web_mcp.offered()] == ["read_page", "map_site"]  # no word from the bridge: no search
    assert [tool["name"] for tool in web_mcp.TOOLS] == ["read_page", "map_site"]  # what Neo's blueprint lists is unchanged


def test_only_trinitys_bridge_is_made_with_the_search(tmp_path):
    from types import SimpleNamespace

    from aura.hol_agent import HolAgent

    made = []

    class Bridge:
        def __init__(self, reading, mailbox, who, on_action, stop, search=None):
            made.append((who, search))

        def start(self):
            pass

    agent = SimpleNamespace(reading=SimpleNamespace(reader=object()), search="the search", _run_dir=lambda session: tmp_path, vault=None,
                            _web_action=lambda *a: None, _session_holder=lambda name: "session:x",
                            _bridge_refusals=lambda *a: None, _session_held=lambda vault, name: False)
    session = SimpleNamespace(root=SimpleNamespace(name="s1"), stop=threading.Event(), terminal_id="t")
    import aura.developer.web_reader as wr

    original, wr.WebBridge = wr.WebBridge, Bridge
    try:
        for who in ("Trinity", "Neo", "Agent Smith"):
            HolAgent.web_bridge(agent, session, who, lambda line: None)
    finally:
        wr.WebBridge = original
    assert made == [("Trinity", "the search"), ("Neo", None), ("Agent Smith", None)]



# ── the security review of the five tickets ──────────────────────────────────────────────────────────────

def test_a_refused_searchs_row_holds_its_querys_own_length(tmp_path, audit):
    bridge, web, _, rows = bridged(tmp_path, audit)
    user = answer_when_asked(web, False)
    bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    user.join(3)
    assert rows[-1]["url"] == f"({len(QUERY)} characters, not recorded)"  # not the length of that sentence
    bridge.run_stop.set()
    bridge.handle({"tool": "web_search", "args": {"query": "q" * 77}})
    assert rows[-1]["url"] == "(77 characters, not recorded)" and rows[-1]["reason"].startswith("The run ended")


def test_the_record_of_a_query_that_cant_be_shown_holds_fixed_words_and_the_session_is_told_why(tmp_path, audit):
    bridge, _, _, rows = bridged(tmp_path, audit)
    out = bridge.handle({"tool": "web_search", "args": {"query": "a\u200bb\u202ec"}})
    assert "U+200B" in out["error"] and "U+202E" in out["error"]  # the session can correct its query
    assert rows[-1]["reason"] == "The query can't be shown whole on a card." and "U+" not in json.dumps(rows)
    assert rows[-1]["url"] == "(5 characters, not recorded)"


def test_an_answer_given_after_the_wait_ended_is_refused_as_late_not_taken_and_dropped(audit):
    web, backend = searching(audit)
    thread, out, _ = asking(web, timeout=0.15)
    (request,) = waiting(web)
    thread.join(3)
    assert "refused" in out and web.requests.decide(request["id"], True) is False and backend.queries == []
    assert web.requests._answers == {} and web.requests._requests == {}


def test_a_hold_placed_while_the_card_waits_stops_the_search_the_allow_would_send(audit, tmp_path):
    web, backend = searching(audit)
    held = {"now": False}
    out: dict = {}

    def run():
        try:
            out["result"] = web.search_asked(QUERY, who="Trinity", timeout=3.0, stop=threading.Event(), held=lambda: held["now"])
        except PermissionDenied as e:
            out["refused"] = str(e)

    thread = threading.Thread(target=run)
    thread.start()
    (request,) = waiting(web)
    held["now"] = True  # the hold comes while the card is up
    web.requests.decide(request["id"], True)
    thread.join(3)
    assert out == {"refused": "A hold is on, so the search wasn't made. Nothing left this Mac."} and backend.queries == []
    # The log says how it ended: an approved query with no row after it would read as sent (Aura's review).
    kinds = [(e["event"], e.get("why")) for e in events(tmp_path)]
    assert kinds == [("search_requested", None), ("egress_granted", None), ("search_denied", "hold after allow")]
    with pytest.raises(PermissionDenied):  # the grant was given back: nothing can use it
        web.search(QUERY, tool_call_id=f"search-request:{request['id']}")


# ── the code review of the five tickets ──────────────────────────────────────────────────────────────────

def test_a_request_whose_row_cant_be_written_is_not_left_on_screen(tmp_path):
    from aura.tools.egress import EgressGate, SearchRequests

    def full(event, **fields):
        raise OSError("disk full")

    requests = SearchRequests(EgressGate(), lambda: "DuckDuckGo", record=full)
    with pytest.raises(OSError):
        requests.ask(QUERY, "Trinity", 1.0, threading.Event())
    assert requests.pending() == [] and requests._answers == {}


def test_a_grant_whose_row_cant_be_written_is_taken_back(tmp_path):
    from aura.tools.egress import EgressGate, SearchRequests

    def only_grants_fail(event, **fields):
        if event == "egress_granted":
            raise OSError("disk full")

    gate = EgressGate(record=only_grants_fail)
    requests = SearchRequests(gate, lambda: "DuckDuckGo")
    out: dict = {}

    def run():
        try:
            out["name"] = requests.ask(QUERY, "Trinity", 3.0, threading.Event())
        except OSError as e:
            out["error"] = str(e)

    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 2
    while not requests.pending() and time.monotonic() < deadline:
        time.sleep(0.01)
    requests.decide(requests.pending()[0]["id"], True)
    thread.join(3)
    assert out == {"error": "disk full"} and gate.pending() == 0  # no grant is left for anything to use


def test_a_very_long_query_is_refused_by_its_length_without_being_looked_through(monkeypatch):
    from aura.tools import egress

    looked = []
    monkeypatch.setattr(egress, "hidden_characters", lambda text: looked.append(len(text)) or [])
    with pytest.raises(PermissionDenied, match="longer than the card can show"):
        egress.SearchRequests.shown("\ue000" * 60_000)
    assert looked == []



# ── Aura's architect review ──────────────────────────────────────────────────────────────────────────────

def test_a_run_that_ends_after_the_allow_is_recorded_as_not_sent(audit, tmp_path):
    web, backend = searching(audit)
    stop = threading.Event()
    thread, out, _ = asking(web, stop=stop)
    (request,) = waiting(web)
    original = web.requests.decide

    def allow_then_stop(request_id, allow):
        answered = original(request_id, allow)
        stop.set()  # the run ends in the moment after the answer is taken
        return answered

    allow_then_stop(request["id"], True)
    thread.join(3)
    assert backend.queries == [] and "refused" in out
    assert events(tmp_path)[-1]["event"] == "search_denied" and events(tmp_path)[-1]["why"] in ("run ended", "run ended after allow")


def test_a_card_that_named_one_service_never_sends_to_another(audit, tmp_path):
    # A search key saved while the card waits: the card said DuckDuckGo, and the search would go to Tavily.
    tavily = Spy()
    web, backend = searching(audit)
    thread, out, _ = asking(web)
    (request,) = waiting(web)
    assert request["destinations"] == "DuckDuckGo"
    web._tavily = tavily  # as `set_key` does when a key is saved in Settings
    assert web.destinations != request["destinations"]
    web.requests.decide(request["id"], True)
    thread.join(3)
    assert "Where the search goes changed" in out["refused"] and tavily.queries == [] and backend.queries == []
    assert events(tmp_path)[-1]["why"] == "destinations changed" and web.gate.pending() == 0
    # Asked again, the card names where it goes now, and its Allow sends there.
    thread, out, _ = asking(web)
    (request,) = waiting(web)
    assert request["destinations"] == "Tavily; DuckDuckGo if Tavily fails"
    web.requests.decide(request["id"], True)
    thread.join(3)
    assert out["result"].backend == "tavily" and tavily.queries == [QUERY]


def test_a_search_whose_record_cant_be_written_is_refused_not_left_unanswered(tmp_path, audit):
    bridge, web, backend, rows = bridged(tmp_path, audit)

    def full(event, **fields):
        raise OSError("disk full")

    web.requests._record = full
    out = bridge.handle({"tool": "web_search", "args": {"query": QUERY}})
    assert out == {"ok": False, "error": "Aura couldn't record the search, so it wasn't made. Nothing left this Mac."}
    assert backend.queries == [] and web.requests.pending() == [] and rows[-1]["allowed"] is False
