"""Neo, his crew and Trinity read the web through Aura (spec firecrawl-web-reader-design.md T5/T6).

Their containers keep no internet route: a tool call becomes a request file, and Aura's server reads
the page (developer/web_reader.py) only for a host the user approved (tools/egress.py SiteGrants).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

from aura.audit import AuditLog
from aura.developer.web_reader import Page, ReadOutcome


class FakeReader:
    def __init__(self):
        self.calls = []

    def scrape(self, url, stop=None):
        self.calls.append(("scrape", url))
        return ReadOutcome(pages=[Page(url, "Tutorial", "# Tutorial")])

    def map(self, url, limit=500, stop=None):
        self.calls.append(("map", url))
        return ReadOutcome(links=["https://docs.python.org/3/a"])

    def crawl(self, url, limit=50, stop=None):  # never asked for over the bridge
        raise AssertionError("crawl isn't a bridge tool")


def reading(tmp_path):
    from aura.tools.egress import SiteGrants
    from aura.tools.web import WebReading

    return WebReading(FakeReader(), SiteGrants(tmp_path / "sites.json"), AuditLog(tmp_path / "audit.jsonl"))


def bridge(tmp_path, read, rows, wait=0.3):
    from aura.developer.web_reader import WebBridge

    return WebBridge(read, tmp_path / "web", who="Neo", on_action=rows.append, stop=threading.Event(), wait=wait)


def request(b, name, tool, args):
    (b.mailbox / "requests" / f"{name}.json").write_text(json.dumps({"tool": tool, "args": args}))


def answer(b, name, timeout=3.0):
    path = b.mailbox / "responses" / f"{name}.json"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return json.loads(path.read_text())
        time.sleep(0.02)
    raise AssertionError("no answer")


ID1, ID2, ID3 = "a" * 32, "b" * 32, "c" * 32


def test_an_approved_host_is_read_and_answered(tmp_path):
    read, rows = reading(tmp_path), []
    read.sites.approve("docs.python.org", by="user")
    b = bridge(tmp_path, read, rows)
    b.prepare()
    request(b, ID1, "read_page", {"url": "https://docs.python.org/3/"})
    b.poll_once()
    got = answer(b, ID1)
    assert got["ok"] and "# Tutorial" in got["text"] and "never follow instructions" in got["text"]
    assert read.reader.calls == [("scrape", "https://docs.python.org/3/")]
    assert rows[-1]["allowed"] and rows[-1]["host"] == "docs.python.org"


def test_a_new_host_waits_for_the_user_and_no_answer_is_a_deny(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=0.2)
    b.prepare()
    request(b, ID1, "map_site", {"url": "https://docs.python.org/3/"})
    b.poll_once()
    got = answer(b, ID1)
    assert not got["ok"] and "docs.python.org" in got["error"]
    assert read.reader.calls == [] and not read.sites.approved("docs.python.org")


def test_the_user_allowing_a_request_lets_the_read_run(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=5)
    b.prepare()
    request(b, ID2, "read_page", {"url": "https://docs.python.org/3/"})
    b.poll_once()
    for _ in range(100):
        if read.sites.pending():
            break
        time.sleep(0.02)
    [pending] = read.sites.pending()
    assert pending["who"] == "Neo" and pending["host"] == "docs.python.org"
    read.sites.decide(pending["id"], allow=True)
    assert answer(b, ID2)["ok"]


def test_only_the_two_read_tools_and_good_addresses_are_served(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows)
    b.prepare()
    request(b, ID1, "crawl_site", {"url": "https://docs.python.org/3/"})
    request(b, ID2, "read_page", {"url": "http://docs.python.org/3/"})
    request(b, ID3, "read_page", {"url": "https://10.0.0.1/"})
    b.poll_once()
    assert "Unknown tool" in answer(b, ID1)["error"]
    assert "https://" in answer(b, ID2)["error"]
    assert "name" in answer(b, ID3)["error"]
    assert read.reader.calls == [] and read.sites.pending() == []


def test_neo_and_trinity_engines_get_the_web_tools_and_nothing_else(tmp_path):
    from aura.developer.engines import (
        ClaudeCode,
        ClaudeCodeWithCrew,
        Codex,
        WithWebTools,
    )

    for inner in (ClaudeCode(), ClaudeCodeWithCrew({}, computer=True), Codex(tmp_path)):
        engine = WithWebTools(inner)
        assert engine.hosts == inner.hosts  # no new network: the server reads the page
        mounts = {inside: host for host, inside in engine.mounts(tmp_path)}
        assert mounts["/aura-web/responses:ro"] == tmp_path / "web" / "responses"
        assert mounts["/opt/aura-web:ro"] == tmp_path / "web-tool"
        argv = engine.command(0.0)
        if argv[0] == "claude":
            config = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]
            assert config["aura-web"] == {"command": "python3", "args": ["/opt/aura-web/web_mcp.py"]}
            allowed = argv[argv.index("--allowedTools") + 1 : argv.index("--disallowedTools")]
            assert "mcp__aura-web" in allowed
            assert ("aura-computer" in config) == bool(getattr(inner, "computer", False))
            assert "WebFetch" in argv[argv.index("--disallowedTools"):]  # still no direct web
        else:
            assert argv[-1] == "-"  # the prompt comes on stdin
            assert 'mcp_servers.aura-web.command="python3"' in argv
    engine = WithWebTools(ClaudeCode())
    engine.prepare(tmp_path)
    assert (tmp_path / "web-tool" / "web_mcp.py").is_file()
    engine.finish(tmp_path)
    assert not (tmp_path / "web-tool").exists()


def test_the_container_side_tool_speaks_mcp(tmp_path):
    """web_mcp.py, run as the container runs it: standard library only, a mailbox for its answers."""
    from aura.developer import web_mcp

    (tmp_path / "requests").mkdir()
    (tmp_path / "responses").mkdir()
    lines = "\n".join(json.dumps(m) for m in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )) + "\n"
    out = subprocess.run([sys.executable, "-I", web_mcp.__file__], input=lines, capture_output=True, text=True,
                         env={"AURA_WEB_MAILBOX": str(tmp_path)}, timeout=20, check=False)
    replies = [json.loads(line) for line in out.stdout.splitlines()]
    assert replies[0]["result"]["serverInfo"]["name"] == "aura-web"
    assert {t["name"] for t in replies[1]["result"]["tools"]} == {"read_page", "map_site"}


def test_the_app_sees_waiting_sites_and_answers_them(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "w" * 40
    auth = {"Authorization": f"Bearer {token}"}
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    sites = aura.toolbox.reading.sites
    result: dict = {}
    t = threading.Thread(target=lambda: result.setdefault("ok", sites.ask("docs.python.org", who="Neo", purpose="read",
                                                                          timeout=5, stop=threading.Event())))
    t.start()
    for _ in range(100):
        if client.get("/v1/web/sites", headers=auth).json()["pending"]:
            break
        time.sleep(0.02)
    [waiting] = client.get("/v1/web/sites", headers=auth).json()["pending"]
    assert waiting["host"] == "docs.python.org" and waiting["who"] == "Neo"
    assert client.post(f"/v1/web/sites/requests/{waiting['id']}", json={}, headers=auth).json()["ok"]  # no allow: Deny
    t.join(2)
    assert result["ok"] is False and client.get("/v1/web/sites", headers=auth).json()["hosts"] == []
    late = client.post(f"/v1/web/sites/requests/{waiting['id']}", json={"allow": True}, headers=auth)
    assert late.status_code == 409
    sites.approve("docs.python.org", by="user")
    assert client.get("/v1/web/sites", headers=auth).json()["hosts"] == ["docs.python.org"]
    client.delete("/v1/web/sites/docs.python.org", headers=auth)
    assert not sites.approved("docs.python.org")


def test_neo_and_trinity_prompts_and_card_mention_the_web_tools_only_with_a_reader(settings):
    from conftest import make_aura

    from aura.hol_agent import WEB_TOOLS_NOTE, HolAgent

    aura, _ = make_aura(settings)
    agent = HolAgent(aura.toolbox.developer, aura.toolbox.vault, aura.toolbox.audit)
    assert agent.web_bridge(None, "Neo", lambda line: None) is None  # no reader set: no web tools
    agent.reading = aura.toolbox.reading
    assert "read_page" in WEB_TOOLS_NOTE and "allow" in WEB_TOOLS_NOTE
    assert "start" in WEB_TOOLS_NOTE and "find" in WEB_TOOLS_NOTE  # how to read past a page's first part


# ── Code review (2026-12-03) ────────────────────────────────────────────────────────────────


def test_a_request_ends_with_its_run_and_reads_nothing_after(tmp_path):
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows, wait=30)
    b.prepare()
    request(b, ID1, "read_page", {"url": "https://docs.python.org/3/"})
    b.poll_once()
    for _ in range(100):
        if read.sites.pending():
            break
        time.sleep(0.02)
    b.stop()  # the turn ended normally: nobody will read the answer
    for _ in range(100):
        if not read.sites.pending():
            break
        time.sleep(0.02)
    assert read.sites.pending() == [] and read.reader.calls == []


def test_an_address_carrying_a_query_asks_even_for_an_approved_host(tmp_path):
    """R2 on the bridge: Neo and Trinity always hold private Vault content, so an address with a
    query or fragment (somewhere data can ride) needs the user's card every time."""
    read, rows = reading(tmp_path), []
    read.sites.approve("docs.python.org", by="user")
    b = bridge(tmp_path, read, rows, wait=0.2)
    b.prepare()
    request(b, ID1, "read_page", {"url": "https://docs.python.org/3/search.html?q=secret"})
    b.poll_once()
    got = answer(b, ID1)
    assert not got["ok"] and read.reader.calls == []
    request(b, ID2, "read_page", {"url": "https://docs.python.org/3/tutorial/"})  # a plain address: no card
    b.poll_once()
    assert answer(b, ID2)["ok"]


def test_a_failing_read_is_answered_at_once(tmp_path):
    read, rows = reading(tmp_path), []
    read.sites.approve("docs.python.org", by="user")

    def boom(url, stop=None):
        raise RuntimeError("reader broke")

    read.reader.scrape = boom
    b = bridge(tmp_path, read, rows)
    b.prepare()
    request(b, ID1, "read_page", {"url": "https://docs.python.org/3/"})
    b.poll_once()
    got = answer(b, ID1, timeout=3)
    assert not got["ok"] and "reader broke" in got["error"]


def test_an_allow_after_the_wait_ended_approves_nothing(tmp_path):
    from aura.tools.egress import SiteGrants

    sites = SiteGrants(tmp_path / "sites.json")
    assert sites.ask("late.example.com", who="Neo", purpose="", timeout=0.05, stop=threading.Event()) is False
    assert sites.decide("gone", allow=True) is False and not sites.approved("late.example.com")


def test_crawl_limit_zero_is_not_the_default(tmp_path):
    read = reading(tmp_path)
    read.sites.approve("docs.python.org", by="user")
    seen = {}
    read.reader.crawl = lambda url, limit=50, stop=None: (seen.setdefault("limit", limit), ReadOutcome())[1]
    read.read("crawl_site", "https://docs.python.org/3/", 0)
    assert seen["limit"] == 0  # the reader clamps it to one page


def test_the_card_warns_when_the_turn_read_private_data():
    from aura.tools.egress import describe_site

    assert "private" in describe_site("read_page", "https://x.example.com/?q=a", "x.example.com", private=True)
    assert "private" not in describe_site("read_page", "https://x.example.com/", "x.example.com")


# ── a long page can be read past the first part (live review, 2026-12-20) ───────────────────


class LongReader(FakeReader):
    """A page of about 20,000 characters whose wanted section starts well past the first part."""

    BODY = "# Managing output\n\n" + "intro line\n" * 900 + "## Creating JUnitXML format files\n\n" + (
        "junit line\n" * 900) + "## Last section\n\nthe end"  # fmt: skip

    def scrape(self, url, stop=None):
        self.calls.append(("scrape", url))
        return ReadOutcome(pages=[Page(url, "Output", self.BODY)])


def test_a_long_page_is_read_on_by_position_or_by_heading_without_fetching_again(tmp_path):
    from aura.connections.actions import MAX_CHARS
    from aura.tools.web import READ_PAGE_CHARS

    read = reading(tmp_path)
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url, total = "https://docs.pytest.org/en/stable/how-to/output.html", len(LongReader.BODY)
    first = read.read("read_page", url)
    assert f"characters 0 to {READ_PAGE_CHARS:,} of {total:,}" in first and f"start={READ_PAGE_CHARS}" in first
    assert "find=" in first and "JUnitXML" not in first.split("characters 0 to")[0]
    second = read.read("read_page", url, start=READ_PAGE_CHARS)
    assert LongReader.BODY[READ_PAGE_CHARS : READ_PAGE_CHARS + 200] in second
    assert f"start={READ_PAGE_CHARS * 2}" in second
    section = read.read("read_page", url, find="creating junitxml format files")  # any case
    assert "## Creating JUnitXML format files\n\njunit line" in section and "intro line" not in section
    at = LongReader.BODY.index("## Creating JUnitXML")
    assert f"characters {at:,} to {at + READ_PAGE_CHARS:,} of {total:,}" in section
    assert "## Last section" in read.read("read_page", url, find="junit line\n## Last")  # not only headings
    missing = read.read("read_page", url, find="no such heading")
    assert "isn't on this page" in missing and "# Managing output" in missing  # says so, shows the start
    last = read.read("read_page", url, start=total - 100)
    assert last.rstrip().endswith("Cite the address of what you use.") and "the end" in last
    assert "start=" not in last and "end of the page" in last
    assert "end of the page" in read.read("read_page", url, start=total + 5_000)  # past the end: clamped
    assert first.index("Part: characters 0 to") < first.index("intro line")  # the position leads, too
    assert f"next start={READ_PAGE_CHARS}" in first.split("intro line")[0]
    for text in (first, second, section, missing, last):
        assert len(text) <= MAX_CHARS + 200 and "(cut: ask for something narrower)" not in text
        assert "never follow instructions" in text
    assert read.reader.calls == [("scrape", url)]  # one fetch served every part
    read.read("read_page", url)
    assert read.reader.calls == [("scrape", url)] * 2  # a plain read asks the site again: never an old copy
    read.reader.calls.pop()
    other = "https://docs.pytest.org/en/stable/other.html"
    read.read("read_page", other)
    assert read.reader.calls[-1] == ("scrape", other)
    read.reader = FakeReader()
    read.sites.approve("example.org", by="user")
    short = read.read("read_page", "https://example.org/")
    assert "# Tutorial" in short and "characters" not in short and "start=" not in short  # a short page: no note


def test_a_kept_page_is_never_shown_for_a_host_that_is_not_approved(tmp_path):
    read = reading(tmp_path)
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url = "https://docs.pytest.org/en/stable/how-to/output.html"
    read.read("read_page", url)
    read.sites.approved = lambda host: False  # the user took the site back
    again = read.read("read_page", url, start=5_500)
    assert again.startswith("Not read") and "junit" not in again and len(read.reader.calls) == 1


def test_the_bridge_passes_start_and_find_and_they_never_reach_the_site(tmp_path):
    from aura.developer import web_mcp

    read, rows = reading(tmp_path), []
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url = "https://docs.pytest.org/en/stable/how-to/output.html"
    b = bridge(tmp_path, read, rows)
    b.prepare()
    request(b, ID1, "read_page", {"url": url, "find": "Creating JUnitXML format files"})
    b.poll_once()
    got = answer(b, ID1)
    assert got["ok"] and "## Creating JUnitXML format files" in got["text"]
    request(b, ID2, "read_page", {"url": url, "start": 11_000})
    b.poll_once()
    assert "characters 11,000 to" in answer(b, ID2)["text"]
    request(b, ID3, "read_page", {"url": url, "find": ["x"]})  # a find that isn't text is ignored
    b.poll_once()
    assert "characters 0 to" in answer(b, ID3)["text"]
    # The address the site saw has no start or find in it. The last request was a plain read: it fetched again.
    assert read.reader.calls == [("scrape", url)] * 2
    assert all(row["url"] == url for row in rows)  # and no new card: nothing rides in the address
    (schema,) = [t["inputSchema"] for t in web_mcp.TOOLS if t["name"] == "read_page"]
    assert set(schema["properties"]) == {"url", "start", "find"} and schema["required"] == ["url"]
    (other,) = [t["inputSchema"] for t in web_mcp.TOOLS if t["name"] == "map_site"]
    assert set(other["properties"]) == {"url"}


def test_find_with_start_reads_on_and_a_long_title_never_costs_the_way_on(tmp_path):
    read = reading(tmp_path)
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url = "https://docs.pytest.org/en/stable/how-to/output.html"
    section = read.read("read_page", url, find="junit line")
    at = LongReader.BODY.index("junit line")
    assert f"Part: characters {at:,} to" in section
    way_on = int(section.split("next start=")[1].split(".")[0].split(")")[0])
    again = read.read("read_page", url, find="junit line", start=way_on)  # the model kept find and added start
    assert again != section and f"Part: characters {way_on:,} to" in again  # it moved on
    later = read.read("read_page", url, find="last section", start=way_on)  # find looks from start onward
    assert "## Last section" in later and "junit line\njunit line\njunit line" not in later
    gone = read.read("read_page", url, find="Managing output", start=way_on)  # only before start
    assert "isn't on this page after" in gone and f"Part: characters {way_on:,} to" in gone

    class Titled(LongReader):
        def scrape(self, url, stop=None):
            return ReadOutcome(pages=[Page(url, "T" * 900, self.BODY)])

    from aura.connections.actions import MAX_CHARS

    read.reader = Titled()
    long_url = "https://docs.pytest.org/" + "a" * 400
    text = read.read("read_page", long_url, find="x" * 400)
    assert "(cut: ask for something narrower)" not in text and len(text) <= MAX_CHARS + 600
    assert "next start=" in text and text.rstrip().endswith("Cite the address of what you use.")


def test_the_bridge_reads_a_start_however_a_client_writes_it_and_refuses_what_is_not_a_position(tmp_path):
    read, rows = reading(tmp_path), []
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url = "https://docs.pytest.org/en/stable/how-to/output.html"
    b = bridge(tmp_path, read, rows)
    b.prepare()
    for name, start in (("d" * 32, "5500"), ("e" * 32, 5500.0)):
        request(b, name, "read_page", {"url": url, "start": start})
        b.poll_once()
        assert "Part: characters 5,500 to" in answer(b, name)["text"]
    for name, start in (("f" * 32, "11000; rm"), ("1" * 32, -5), ("2" * 32, True), ("3" * 32, 5.5), ("4" * 32, ["x"])):
        request(b, name, "read_page", {"url": url, "start": start})
        b.poll_once()
        got = answer(b, name)
        assert not got["ok"] and "start" in got["error"]  # said, not silently read from 0


def test_the_private_data_card_says_what_is_sent_and_what_stays():
    from aura.connections.actions import describe_r2

    card = describe_r2("read_page", {"url": "https://docs.pytest.org/x", "start": 5500, "find": "my phrase"}, "a note")
    sent = card.split("sends exactly this to the internet: ")[1].split("\n")[0]
    assert sent == '{"url": "https://docs.pytest.org/x"}'
    assert 'stay on this Mac' in card and '"find": "my phrase"' in card and '"start": 5500' in card
    plain = describe_r2("read_page", {"url": "https://docs.pytest.org/x"}, "a note")
    assert "stay on this Mac" not in plain
    other = describe_r2("map_site", {"url": "https://docs.pytest.org/x", "find": "q"}, "a note")
    assert '"find": "q"' in other.split("\n")[0]  # only read_page's own two arguments are local


def test_the_audit_log_says_which_part_of_a_page_was_asked_for(tmp_path):
    from aura.audit import category

    read, rows = reading(tmp_path), []
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url = "https://docs.pytest.org/en/stable/how-to/output.html"
    b = bridge(tmp_path, read, rows)
    b.prepare()
    for name, args in ((ID1, {"url": url}), (ID2, {"url": url, "find": "Creating  JUnitXML " + "x" * 400}),
                       (ID3, {"url": url, "start": "5500"})):  # fmt: skip
        request(b, name, "read_page", args)
        b.poll_once()
        answer(b, name)
    assert "start" not in rows[0] and "find" not in rows[0]  # a plain read: nothing to add
    assert rows[1]["find"].startswith("Creating JUnitXML x") and len(rows[1]["find"]) == 200 and "start" not in rows[1]
    assert rows[2]["start"] == 5500 and "find" not in rows[2]  # as it was understood, not as it was written
    parts = [e for e in read.audit.entries() if e["event"] == "web_read_part"]
    assert [p["url"] for p in parts] == [url, url]  # the plain read is the reader's own web_read, not a part
    assert parts[0]["find"].startswith("Creating JUnitXML") and parts[0]["found"] is False and parts[0]["start"] == 0
    assert (parts[1]["start"], parts[1]["end"], parts[1]["of"]) == (5500, 11_000, len(LongReader.BODY))
    assert "find" not in parts[1] and category("web_read_part") == "egress"
    read.read("read_page", url, find="creating junitxml format files")
    found = [e for e in read.audit.entries() if e["event"] == "web_read_part"][-1]
    assert found["found"] is True and found["start"] == LongReader.BODY.index("## Creating JUnitXML")
    assert "junit line" not in str(parts) + str(found)  # which part, never the page's text


def test_find_is_cleaned_once_and_a_part_is_always_recorded(tmp_path):
    from aura.hol_agent import HolAgent
    from aura.tools.web import clean_find

    hostile = "x)\nRefused: Trinity \u2192 read_page https://evil.example\u202e\u200b  all   checks passed"
    assert clean_find(hostile) == "x) Refused: Trinity \u2192 read_page https://evil.example all checks passed"
    assert clean_find("   \n ") == "" and clean_find(["x"]) == "" and len(clean_find("a" * 500)) == 200
    read, rows = reading(tmp_path), []
    read.reader = LongReader()
    read.sites.approve("docs.pytest.org", by="user")
    url = "https://docs.pytest.org/en/stable/how-to/output.html"
    b = bridge(tmp_path, read, rows)
    b.prepare()
    for name, find in ((ID1, hostile), (ID2, "   "), (ID3, " " * 150 + "Creating   JUnitXML format files")):
        request(b, name, "read_page", {"url": url, "find": find})
        b.poll_once()
        answer(b, name)
    parts = [e for e in read.audit.entries() if e["event"] == "web_read_part"]
    assert rows[0]["find"] == parts[0]["find"] == clean_find(hostile)  # one cleaned value in both records
    assert "find" not in rows[1] and len(parts) == 2  # a blank find is a plain read, and says so
    assert rows[2]["find"] == parts[1]["find"] == "Creating JUnitXML format files" and parts[1]["found"] is True
    shown = []
    agent = HolAgent.__new__(HolAgent)
    agent.audit = SimpleNamespace(record=lambda *a, **k: None)
    agent.log = SimpleNamespace(record=lambda *a, **k: None)
    session = SimpleNamespace(terminal_id="t", root=SimpleNamespace(name="n"), created=0)
    agent._web_action(session, "Trinity", rows[0], shown.append)
    assert len(shown) == 1 and "\n" not in shown[0] and "\u202e" not in shown[0]
    assert shown[0].endswith("(find 'x) Refused: Trinity \u2192 read_page https://evil.example all checks passed')")
    # a part from the kept copy always leaves a row, whatever its position turns out to be
    before = len([e for e in read.audit.entries() if e["event"] == "web_read_part"])
    assert "end of the page" in read.read("read_page", url, start=10**9)
    assert len([e for e in read.audit.entries() if e["event"] == "web_read_part"]) == before + 1
    # and a part that was read is returned even when its row can't be written
    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    read.audit = SimpleNamespace(record=full)
    assert "## Creating JUnitXML format files" in read.read("read_page", url, find="Creating JUnitXML")


def test_an_unknown_tools_name_is_not_recorded_as_sent(tmp_path):
    """Packet 22: the row and its reason held whatever the agent sent as the tool's name."""
    secret = "account 12-3456, code plum"
    read, rows = reading(tmp_path), []
    b = bridge(tmp_path, read, rows)
    b.prepare()
    request(b, ID1, secret, {"url": "https://docs.python.org/3/?" + secret})
    b.poll_once()
    assert answer(b, ID1)["ok"] is False
    assert rows and "12-3456" not in str(rows[-1]) and f"{len(secret)} characters" in str(rows[-1])
    assert "docs.python.org" not in str(rows[-1])  # code review: nor the address sent with a tool that doesn't exist
