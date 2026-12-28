"""The computer and web bridges record a turn's first few refusals, then their count (packet 23).

Aura's rulings on packet 22. Every refused request was recorded: an audit row, a line in the agents' log, a
line in the terminal. The skill, sandbox and consult bridges stop after `MAX_REFUSALS_SHOWN`; these two did
not, so a container that floods its mailbox could fill all three, and with a length recorded in place of an
unknown name, a run of refusals with chosen lengths could spell text out. And an address the web reader refuses
was recorded as sent, up to 2,000 characters, though it need not be an address at all.
"""

from __future__ import annotations

from test_computer import approved, bridge_for
from test_web_bridge import ID1, ID2, ID3, answer, bridge, reading, request

from aura.developer.computer import MAX_REFUSALS_SHOWN

SECRET = "account 12-3456, code plum"


def test_the_computer_bridge_records_a_turns_first_refusals_then_their_count(tmp_path):
    bridge_, rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    counted: list[tuple] = []
    bridge_.on_refusals = lambda refused, shown, kinds: counted.append((refused, shown, kinds))
    for n in range(MAX_REFUSALS_SHOWN + 7):
        assert bridge_.handle({"tool": "x" * (n + 1), "args": {}})["ok"] is False  # every one is still answered
    assert len(rows) == MAX_REFUSALS_SHOWN and all(row["allowed"] is False for row in rows)
    assert bridge_.grant.refused == MAX_REFUSALS_SHOWN + 7  # the grant's own count is of all of them
    bridge_.stop()
    bridge_.stop()  # stopping twice says it once
    assert counted == [(MAX_REFUSALS_SHOWN + 7, MAX_REFUSALS_SHOWN, {"unknown tool": MAX_REFUSALS_SHOWN + 7})]
    # An allowed action is recorded however many refusals came before it.
    bridge_.handle({"tool": "click", "args": {"app": "com.apple.dt.Xcode", "x": 1, "y": 1}})
    assert rows[-1]["allowed"] is True and len(rows) == MAX_REFUSALS_SHOWN + 1


def test_a_turn_with_few_refusals_says_no_count(tmp_path):
    bridge_, rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    counted: list[tuple] = []
    bridge_.on_refusals = lambda refused, shown, kinds: counted.append((refused, shown, kinds))
    for _ in range(MAX_REFUSALS_SHOWN):
        bridge_.handle({"tool": "nope", "args": {}})
    bridge_.stop()
    assert len(rows) == MAX_REFUSALS_SHOWN and counted == []


def test_the_web_bridge_does_the_same(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows)
    counted: list[tuple] = []
    b.on_refusals = lambda refused, shown, kinds: counted.append((refused, shown, kinds))
    b.prepare()
    for _ in range(MAX_REFUSALS_SHOWN + 3):
        assert b.handle({"tool": "read_page", "args": {"url": "http://docs.python.org/3/"}})["ok"] is False
    assert len(rows) == MAX_REFUSALS_SHOWN
    b.stop()
    assert counted == [(MAX_REFUSALS_SHOWN + 3, MAX_REFUSALS_SHOWN, {"not https": MAX_REFUSALS_SHOWN + 3})]


def test_an_address_the_reader_refuses_is_recorded_by_its_host_or_its_length(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows)
    b.prepare()
    request(b, ID1, "read_page", {"url": "http://docs.python.org/3/?q=account-12-3456"})  # not https: a host can be read
    request(b, ID2, "read_page", {"url": SECRET})  # not an address at all
    request(b, ID3, "read_page", {"url": "https://user:" + "pw" + f"@docs.python.org/{SECRET}"})
    b.poll_once()
    assert [answer(b, name)["ok"] for name in (ID1, ID2, ID3)] == [False, False, False]
    assert all("12-3456" not in str(row) and "plum" not in str(row) for row in rows), rows
    assert all(row["url"].endswith("characters, not recorded)") for row in rows)
    assert sorted(row["reason"] for row in rows) == ["Addresses with a user name or password can't be read.",
                                                     "Only https:// pages can be read.", "Only https:// pages can be read."]
    hosts = sorted(row["host"] for row in rows)
    # A host is read only from a plain web address: not from text that isn't one, nor from one with a user's name.
    assert hosts == ["", "", "docs.python.org"]
    # An address the reader accepts is recorded as before: it is the action, and the user's card showed it.
    assert all(row["allowed"] is False for row in rows)


def test_the_count_goes_on_record_once_for_the_turn():
    """The agents' side: one audit row and one line in their log, with the count and how many were shown."""
    from types import SimpleNamespace

    from aura.hol_agent import HolAgent

    audited, logged = [], []
    agent = HolAgent.__new__(HolAgent)
    agent.audit = SimpleNamespace(record=lambda event, **fields: audited.append((event, fields)))
    agent.log = SimpleNamespace(record=lambda *a, **fields: logged.append((a, fields)))
    session = SimpleNamespace(terminal_id="t", root=SimpleNamespace(name="n"), created=0)
    lines: list[str] = []  # the closing line for the terminal (packet 24)
    agent._bridge_refusals(session, "computer", "Neo", lines.append, 12, MAX_REFUSALS_SHOWN, {"too fast": 10, "system shortcut": 2})
    agent._bridge_refusals(session, "web", "Trinity", lines.append, 9, MAX_REFUSALS_SHOWN, {"address": 9})
    assert audited == [("hol_computer_refusals", {"terminal": "t", "session": "n", "actor": "neo", "who": "Neo", "refused": 12,
                                                   "shown": MAX_REFUSALS_SHOWN, "kinds": {"too fast": 10, "system shortcut": 2}}),
                       ("hol_web_refusals", {"terminal": "t", "session": "n", "actor": "trinity", "who": "Trinity", "refused": 9,
                                             "shown": MAX_REFUSALS_SHOWN, "kinds": {"address": 9}})]
    assert len(logged) == 2 and logged[0][1]["refused"] == 12
    # A count that can't be written doesn't end the turn badly.
    agent.audit = SimpleNamespace(record=lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    agent._bridge_refusals(session, "web", "Neo", lines.append, 9, MAX_REFUSALS_SHOWN, {})


def test_a_numeric_address_is_not_a_sites_name_and_each_bridge_has_its_own_lock(tmp_path):
    """Aura on packet 23: `_host_named` took 10.0.0.1 and names ending in a number, which aren't site names;
    and one lock was shared by every bridge, so they waited on each other."""
    from aura.developer.web_reader import _host_named

    assert _host_named("http://docs.python.org/3/") == "docs.python.org"
    for url in ("http://10.0.0.1/x", "http://1.2.3.4.5/", "http://example.123/", "http://12-3456.99/", "http://localhost/", SECRET):
        assert _host_named(url) == "", url
    one, _rows, _clock, _seen = bridge_for(tmp_path / "a", approved(), {"ok": True})
    two, _rows, _clock, _seen = bridge_for(tmp_path / "b", approved(), {"ok": True})
    web = bridge(tmp_path / "w", reading(tmp_path), [])
    locks = {id(b._refusal_guard()) for b in (one, two, web)}
    assert len(locks) == 3 and one._refusal_guard() is one._refusal_guard()
    # A bridge built on this class with a constructor of its own (the consult bridge) can still be stopped.
    from aura.neo_consult import ConsultBridge

    consult = ConsultBridge(tmp_path / "consult", lambda question, findings: {"ok": True, "text": "x"}, lambda why: None)
    consult.prepare()
    consult.stop()


def test_the_count_says_what_kinds_of_refusal_there_were(tmp_path):
    """Code review, packet 23: with every reason counted alike, five refusals of no weight (a wrong tool's name,
    the rate cap) hid what came after: an app the user didn't name, a system shortcut. The count row carries a
    tally by kind, each a fixed word, so those still leave a trace."""
    bridge_, rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    counted: list[tuple] = []
    bridge_.on_refusals = lambda refused, shown, kinds: counted.append((refused, shown, kinds))
    for _ in range(MAX_REFUSALS_SHOWN):
        bridge_.handle({"tool": "nope", "args": {}})
    bridge_.handle({"tool": "key", "args": {"app": "com.apple.dt.Xcode", "combo": "cmd+space"}})
    bridge_.handle({"tool": "click", "args": {"app": "com.apple.Notes", "x": 1, "y": 1}})
    bridge_.handle({"tool": "key", "args": {"app": "com.apple.dt.Xcode", "combo": SECRET}})
    bridge_.stop()
    assert len(rows) == MAX_REFUSALS_SHOWN
    ((refused, shown, kinds),) = counted
    assert (refused, shown) == (MAX_REFUSALS_SHOWN + 3, MAX_REFUSALS_SHOWN)
    assert kinds == {"unknown tool": MAX_REFUSALS_SHOWN, "system shortcut": 1, "app not named": 1, "not a key": 1}
    assert "12-3456" not in str(counted)


def test_a_refusal_that_lands_after_the_bridge_stopped_is_still_counted(tmp_path):
    """Code review, packet 23: a request still in hand when the bridge stops is refused a moment later, on its
    own thread, after the count was read: it got no row and no count."""
    bridge_, _rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    counted: list[tuple] = []
    bridge_.on_refusals = lambda refused, shown, kinds: counted.append((refused, shown))
    for _ in range(MAX_REFUSALS_SHOWN + 1):
        bridge_.handle({"tool": "nope", "args": {}})
    bridge_.stop()
    bridge_.handle({"tool": "nope", "args": {}})  # late
    assert counted == [(MAX_REFUSALS_SHOWN + 1, MAX_REFUSALS_SHOWN), (MAX_REFUSALS_SHOWN + 2, MAX_REFUSALS_SHOWN)]
    # And one that lands late in a turn that hadn't reached the limit is recorded as a row, as before the stop.
    quiet, quiet_rows, _c, _s = bridge_for(tmp_path / "q", approved(), {"ok": True})
    quiet.stop()
    quiet.handle({"tool": "nope", "args": {}})
    assert len(quiet_rows) == 1


def test_a_host_is_read_only_from_a_web_address_and_every_refusal_records_a_length(tmp_path):
    """Code review, packet 23: a host was read from any scheme or none, at any length, and past odd characters;
    and an address the reader accepted but then refused for another reason was still recorded whole."""
    from aura.developer.web_reader import _host_named

    for url in ("x://the-password-is.plum-42.account-12-3456", "//account-12-3456.code-plum", "javascript://secret-words.here.now/x",
                "https://evil.com\\@good.com/", "https://exa\tmple.com:99/", "https://user@docs.python.org/",
                "https://" + "a" * 70 + ".example.com/"):
        assert _host_named(url) == "", url
    assert _host_named("http://docs.python.org/3/") == _host_named(" https://Docs.Python.org./x ") == "docs.python.org"
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows)
    b.prepare()
    b.handle({"tool": "read_page", "args": {"url": f"https://docs.python.org/?q={SECRET}", "start": -1}})
    assert rows[-1]["allowed"] is False and rows[-1]["host"] == "docs.python.org"
    assert rows[-1]["url"].endswith("characters, not recorded)") and "12-3456" not in str(rows[-1])


def test_the_counts_row_comes_back_from_the_real_audit_log(tmp_path):
    """Aura on packet 23: `kinds` is a mapping, and the other test of the row uses a stand-in for the log. Through
    the real one: its keys go through the mask and the cut as any row's do, and come back as they were sent."""
    from types import SimpleNamespace

    from aura.audit import AuditLog
    from aura.hol_agent import HolAgent

    agent = HolAgent.__new__(HolAgent)
    agent.audit = AuditLog(tmp_path / "audit.jsonl")
    agent.log = SimpleNamespace(record=lambda *a, **k: None)
    session = SimpleNamespace(terminal_id="t", root=SimpleNamespace(name="n"), created=0)
    lines: list[str] = []  # the closing line for the terminal (packet 24)
    bridge_, _rows, _clock, _seen = bridge_for(tmp_path / "b", approved(), {"ok": True})
    bridge_.on_refusals = lambda refused, shown, kinds: agent._bridge_refusals(session, "computer", "Neo", lines.append, refused, shown, kinds)
    for _ in range(MAX_REFUSALS_SHOWN):
        bridge_.handle({"tool": "nope", "args": {}})
    bridge_.handle({"tool": "key", "args": {"app": "com.apple.dt.Xcode", "combo": "cmd+space"}})
    bridge_.handle({"tool": "click", "args": {"app": "com.apple.Notes", "x": 1, "y": 1}})
    bridge_.stop()
    (row,) = [entry for entry in agent.audit.entries() if entry["event"] == "hol_computer_refusals"]
    assert row["kinds"] == {"unknown tool": MAX_REFUSALS_SHOWN, "system shortcut": 1, "app not named": 1}
    assert (row["refused"], row["shown"], row["who"], row["terminal"], row["session"]) == (MAX_REFUSALS_SHOWN + 2, MAX_REFUSALS_SHOWN, "Neo", "t", "n")
    assert agent.audit.verify()["intact"]


def test_the_fix_rounds_review_of_packet_23(tmp_path):
    """The second code review. The count's row was written as Aura's, while the rows it stands in for are the
    agent's; the count could go on record twice with one number, or with the older number last; a host was read
    from a bracketed literal and past an empty user part; and the web bridge counted every address it refused
    as one kind, so a numeric address or one with a password looked like a page asked for over http."""
    from types import SimpleNamespace

    from aura.developer.web_reader import _host_named
    from aura.hol_agent import HolAgent

    audited = []
    agent = HolAgent.__new__(HolAgent)
    agent.audit = SimpleNamespace(record=lambda event, **fields: audited.append(fields))
    agent.log = SimpleNamespace(record=lambda *a, **k: None)
    session = SimpleNamespace(terminal_id="t", root=SimpleNamespace(name="n"), created=0)
    lines: list[str] = []  # the closing line for the terminal (packet 24)
    agent._bridge_refusals(session, "computer", "Neo", lines.append, 7, MAX_REFUSALS_SHOWN, {"too fast": 7})
    agent._bridge_refusals(session, "web", "Agent Smith", lines.append, 7, MAX_REFUSALS_SHOWN, {"not https": 7})
    assert [row["actor"] for row in audited] == ["neo", "agent-smith"]

    # A count is said only when it is higher than the last one said: never twice the same, never an older one last.
    bridge_, _rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    said: list[int] = []
    bridge_.on_refusals = lambda refused, shown, kinds: said.append(refused)
    for _ in range(MAX_REFUSALS_SHOWN + 2):
        bridge_.handle({"tool": "nope", "args": {}})
    bridge_.stop()
    bridge_._say_refusals()
    bridge_._say_refusals()
    assert said == [MAX_REFUSALS_SHOWN + 2]

    for url in ("http://[v1.docs.python.org]/", "http://[v1.the-code-is-plum]:99/", "https://:@docs.python.org/", "https://@docs.python.org/"):
        assert _host_named(url) == "", url

    read, rows = reading(tmp_path), []
    b = bridge(tmp_path / "w", read, rows)
    counted: list[dict] = []
    b.on_refusals = lambda refused, shown, kinds: counted.append(kinds)
    b.prepare()
    for url in ["http://example.com/"] * MAX_REFUSALS_SHOWN + ["https://169.254.169.254/latest/", "https://localhost/",
                                                              "https://user:" + "pw" + "@docs.python.org/", "https://docs.python.org:8443/"]:
        assert b.handle({"tool": "read_page", "args": {"url": url}})["ok"] is False
    b.stop()
    assert counted == [{"not https": MAX_REFUSALS_SHOWN, "numeric address": 1, "not public": 1, "credentials": 1, "port": 1}]
