"""A turn's site requests stop being asked after a few go unallowed, and its left-out refusals get one line in
the terminal (packet 24).

Aura's rulings on packet 23. The cap on a turn's recorded refusals covered `hol_web_read` only: every request
for a site not yet approved still wrote `site_requested` and `site_denied`, each with a host the agent chose,
and raised a request for the user to answer. And refusals past the fifth left no line in the terminal, so
nothing on screen said rows had been left out.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

from test_computer import approved, bridge_for
from test_web_bridge import FakeReader, bridge

from aura.developer.computer import MAX_REFUSALS_SHOWN


def reading(tmp_path):
    """As test_web_bridge's, with the site grants writing their rows to the same audit log, as the app's do."""
    from aura.audit import AuditLog
    from aura.tools.egress import SiteGrants
    from aura.tools.web import WebReading

    audit = AuditLog(tmp_path / "audit.jsonl")
    return WebReading(FakeReader(), SiteGrants(tmp_path / "sites.json", record=audit.record), audit)


def site_rows(read, event):
    return [row for row in read.audit.entries() if row["event"] == event]


def test_after_a_few_sites_go_unallowed_no_more_are_asked_for_in_the_turn(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=0.01)
    counted: list[tuple] = []
    b.on_refusals = lambda refused, shown, kinds: counted.append((refused, shown, kinds))
    b.prepare()
    for n in range(MAX_REFUSALS_SHOWN + 4):
        answer = b.handle({"tool": "read_page", "args": {"url": f"https://site{n}.example.com/"}})
        assert answer["ok"] is False
    assert len(site_rows(read, "site_requested")) == len(site_rows(read, "site_denied")) == MAX_REFUSALS_SHOWN
    assert read.sites.pending() == []
    assert "no more are asked for" in answer["error"]  # the agent is told why, and that asking again won't help
    # A site the user already approved is still read in the same turn: nothing is asked for it.
    read.sites.approve("docs.python.org", by="user")
    assert b.handle({"tool": "read_page", "args": {"url": "https://docs.python.org/3/"}})["ok"] is True
    b.stop()
    ((refused, _shown, kinds),) = counted
    assert refused == MAX_REFUSALS_SHOWN + 4 and kinds == {"not allowed": MAX_REFUSALS_SHOWN, "sites not asked": 4}


def test_a_site_the_user_allows_doesnt_count_against_the_turn(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=2.0)
    b.prepare()

    def allow_each() -> None:
        seen = 0
        while seen < MAX_REFUSALS_SHOWN + 2:
            for pending in read.sites.pending():
                read.sites.decide(pending["id"], allow=True)
                seen += 1
            threading.Event().wait(0.01)

    threading.Thread(target=allow_each, daemon=True).start()
    for n in range(MAX_REFUSALS_SHOWN + 2):
        assert b.handle({"tool": "read_page", "args": {"url": f"https://ok{n}.example.com/"}})["ok"] is True
    assert len(site_rows(read, "site_requested")) == MAX_REFUSALS_SHOWN + 2 and not site_rows(read, "site_denied")


def test_a_stopped_bridge_asks_for_nothing(tmp_path):
    """Code review, packet 23: once the turn had ended, each request left in the batch was still asked for, and
    wrote `site_requested` and `site_denied` as fast as the files could be read."""
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=0.01)
    b.prepare()
    b.stop()
    answer = b.handle({"tool": "read_page", "args": {"url": "https://late.example.com/"}})
    assert answer == {"ok": False, "error": "The run ended before the read."}
    assert not site_rows(read, "site_requested") and not site_rows(read, "site_denied")


def test_refusals_left_out_get_one_closing_line_in_the_terminal(tmp_path):
    from aura.hol_agent import HolAgent

    agent = HolAgent.__new__(HolAgent)
    agent.audit = SimpleNamespace(record=lambda *a, **k: None)
    agent.log = SimpleNamespace(record=lambda *a, **k: None)
    session = SimpleNamespace(terminal_id="t", root=SimpleNamespace(name="n"), created=0)
    shown: list[str] = []
    bridge_, _rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    bridge_.on_refusals = lambda refused, limit, kinds: agent._bridge_refusals(session, "computer", "Neo", shown.append,
                                                                             refused, limit, kinds)
    for _ in range(MAX_REFUSALS_SHOWN):
        bridge_.handle({"tool": "nope", "args": {}})
    bridge_.handle({"tool": "key", "args": {"app": "com.apple.dt.Xcode", "combo": "cmd+space"}})
    bridge_.handle({"tool": "click", "args": {"app": "com.apple.Notes", "x": 1, "y": 1}})
    bridge_.stop()
    line = (f"Refused: Neo → {MAX_REFUSALS_SHOWN + 2} computer requests this turn; only the first {MAX_REFUSALS_SHOWN} are "
            f"listed (app not named 1, system shortcut 1, unknown tool {MAX_REFUSALS_SHOWN}).")
    assert shown == [line]
    # A line that can't be shown doesn't end the turn badly, and the count is still recorded.
    recorded: list[str] = []
    agent.audit = SimpleNamespace(record=lambda event, **fields: recorded.append(event))
    agent._bridge_refusals(session, "web", "Trinity", lambda line: (_ for _ in ()).throw(OSError("gone")), 9, MAX_REFUSALS_SHOWN, {"address": 9})
    assert recorded == ["hol_web_refusals"]


def test_requests_that_arrive_together_cant_ask_for_more_sites_than_the_limit(tmp_path):
    """Aura on packet 24: the limit was read without the lock, and four requests run at once, so up to eight
    sites could be asked for in a turn. A request takes its place under the lock before it asks."""
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=0.4)
    b.prepare()
    answers: list[dict] = []
    threads = [threading.Thread(target=lambda n=n: answers.append(b.handle({"tool": "read_page", "args": {"url": f"https://at-once{n}.example.com/"}})))
               for n in range(MAX_REFUSALS_SHOWN + 6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(answers) == MAX_REFUSALS_SHOWN + 6 and not any(answer["ok"] for answer in answers)
    assert len(site_rows(read, "site_requested")) == MAX_REFUSALS_SHOWN
    # The six that found every place taken are told to wait, not that sites were refused: none had been yet.
    assert sum("waiting for the user's answer" in answer["error"] for answer in answers) == 6


def test_a_request_that_only_has_to_wait_its_turn_isnt_told_sites_were_refused(tmp_path):
    """Code review, packet 24: with every place held by requests still waiting for the user's answer, the next
    one was told "5 sites weren't allowed", which was false and told the agent to give up."""
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=0.6)
    counted: list[dict] = []
    b.on_refusals = lambda refused, shown, kinds: counted.append(kinds)
    b.prepare()
    waiting = [threading.Thread(target=b.handle, args=({"tool": "read_page", "args": {"url": f"https://wait{n}.example.com/"}},))
               for n in range(MAX_REFUSALS_SHOWN)]
    for thread in waiting:
        thread.start()
    deadline = threading.Event()
    while len(read.sites.pending()) < MAX_REFUSALS_SHOWN and not deadline.wait(0.01):
        pass
    answer = b.handle({"tool": "read_page", "args": {"url": "https://one-more.example.com/"}})
    assert answer["ok"] is False and "waiting for the user's answer" in answer["error"] and "weren't allowed" not in answer["error"]
    for thread in waiting:
        thread.join(5)
    for _ in range(MAX_REFUSALS_SHOWN):
        b.handle({"tool": "read_page", "args": {"url": "http://x.example.com/"}})  # enough refusals for a count
    b.stop()
    assert counted[-1]["sites waiting"] == 1 and "sites not asked" not in counted[-1]


def test_reads_of_one_new_site_at_once_dont_count_once_the_user_allows_it(tmp_path):
    """Code review, packet 24: four reads of one new site each raised a card. The user allows one and leaves the
    look-alikes: they timed out as "didn't allow", for a site that was now approved, and counted against the turn."""
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=0.5)
    b.prepare()
    answers: list[dict] = []
    threads = [threading.Thread(target=lambda n=n: answers.append(b.handle({"tool": "read_page", "args": {"url": f"https://docs.python.org/3/page{n}"}})))
               for n in range(3)]
    for thread in threads:
        thread.start()
    deadline = threading.Event()
    while len(read.sites.pending()) < 3 and not deadline.wait(0.01):
        pass
    read.sites.decide(read.sites.pending()[0]["id"], allow=True)  # one card allowed; the other two left alone
    for thread in threads:
        thread.join(5)
    assert [answer["ok"] for answer in answers] == [True, True, True]
    assert b._unallowed == 0 and all(row["allowed"] for row in rows)


def test_a_deny_stands_even_when_the_site_was_allowed_on_another_card(tmp_path):
    """Security review, packet 24: a Deny and no answer were read alike, so a request the user denied went
    through when the same site had been allowed on another request's card a moment before."""
    read = reading(tmp_path)
    stop = threading.Event()
    results: dict[str, bool] = {}
    threads = [threading.Thread(target=lambda name=name: results.__setitem__(
        name, read.sites.ask("example.com", who="Neo", purpose=name, timeout=5, stop=stop))) for name in ("a", "b")]
    for thread in threads:
        thread.start()
    deadline = threading.Event()
    while len(read.sites.pending()) < 2 and not deadline.wait(0.01):
        pass
    by_purpose = {request["purpose"]: request["id"] for request in read.sites.pending()}
    with read.sites._decided:  # both answers land before either request wakes
        assert read.sites.decide(by_purpose["a"], allow=True) and read.sites.decide(by_purpose["b"], allow=False)
    for thread in threads:
        thread.join(5)
    assert results == {"a": True, "b": False}
    assert [row["host"] for row in site_rows(read, "site_denied")] == ["example.com"]
    # And in the other order, as Aura asked: the Deny first, then the Allow on another card.
    read.sites.remove("example.com")
    results.clear()
    threads = [threading.Thread(target=lambda name=name: results.__setitem__(
        name, read.sites.ask("example.com", who="Neo", purpose=name, timeout=5, stop=stop))) for name in ("c", "d")]
    for thread in threads:
        thread.start()
    while len(read.sites.pending()) < 2 and not deadline.wait(0.01):
        pass
    by_purpose = {request["purpose"]: request["id"] for request in read.sites.pending()}
    with read.sites._decided:
        assert read.sites.decide(by_purpose["c"], allow=False) and read.sites.decide(by_purpose["d"], allow=True)
    for thread in threads:
        thread.join(5)
    assert results == {"c": False, "d": True}
