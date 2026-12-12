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
