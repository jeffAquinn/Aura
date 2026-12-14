"""The Web Reader: Firecrawl Local in its own container (spec: firecrawl-web-reader-design.md, T1/T2)."""

from __future__ import annotations

import ipaddress
import json
import subprocess
import threading

import pytest

from aura.audit import AuditLog
from aura.secrets import Secrets
from aura.tools.sandbox import Sandbox

NET_ID = "d4" * 32  # the checked Developer network's full ID, as the fake Docker gives it


def reader(tmp_path, monkeypatch, outputs=None):
    from aura.developer import container as dc
    from aura.developer import web_reader as wr
    from aura.developer.container import DevContainer

    calls: list[list[str]] = []
    outputs = outputs or {}

    def run(args, **kw):
        calls.append(list(args))
        if args[1] == "logs":
            return subprocess.CompletedProcess(args, 0, "READY\nALLOW docs.python.org\n", "")
        if args[1] == "version":
            return subprocess.CompletedProcess(args, 0, "29.9.3\n", "")
        if args[1:4] == ["network", "inspect", "aura-dev"]:  # the checked Developer network, internal
            return subprocess.CompletedProcess(args, 0, f"{NET_ID} true 172.30.99.0/24\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    def execute(argv, timeout, stop, kill):
        calls.append(list(argv))
        command = argv[argv.index(wr.IMAGE) + 3]  # IMAGE --browser never <command>
        return wr.Execution(0, outputs.get(command, ""), "", False, False)

    monkeypatch.setattr(dc.subprocess, "run", run)
    monkeypatch.setattr(wr.subprocess, "run", run)
    monkeypatch.setattr(wr, "execute", execute)
    audit = AuditLog(tmp_path / "audit.jsonl")
    box = DevContainer(Sandbox("aura-sandbox:1", tmp_path / "vault", 30, audit), Secrets(), audit)
    monkeypatch.setattr(box.sandbox, "ensure_image", lambda docker, status: None)
    web = wr.WebReader(box, audit)
    monkeypatch.setattr(web, "ensure", lambda status=lambda s: None: "docker")
    box.proxy_ip = "172.30.99.2"
    return web, calls, audit


# ── T1: the pinned image ────────────────────────────────────────────────────────────────────


def test_image_is_built_from_the_analysed_commit_and_checked():
    from aura.developer import web_reader as wr

    assert wr.FIRECRAWL_COMMIT == "dcff96984f9784971f61b99c3e39064e890ed80a"
    assert wr.IMAGE == "aura-web:firecrawl-local-0.1.1-dcff969"
    df = wr.DOCKERFILE
    assert f"archive/{wr.FIRECRAWL_COMMIT}.zip" in df
    assert f"{wr.FIRECRAWL_ARCHIVE_SHA256}  /src.zip\" | sha256sum -c -" in df  # nothing builds unchecked
    assert "cargo build --release --locked" in df
    assert "USER 1000:1000" in df and "FIRECRAWL_CLOUD=off" in df and "FIRECRAWL_LOCAL_BROWSER=never" in df
    assert "chrom" not in df.lower()  # Phase B (T10) only
    assert " init" not in df  # never rewrites any agent's config


# ── T2: one bounded read in a fresh container ───────────────────────────────────────────────


def test_argv_reaches_only_the_given_hosts_through_its_own_proxy(tmp_path, monkeypatch):
    from aura.developer import web_reader as wr

    web, _, _ = reader(tmp_path, monkeypatch)
    argv = web.argv("docker", "aura-dev-web-1", ("docs.python.org",), "172.30.99.250", ["scrape", "https://docs.python.org/3/"],
                    NET_ID)
    assert argv[:4] == ["docker", "run", "--rm", "--name"]
    assert argv[argv.index("--network") + 1] == NET_ID  # by the checked ID, never the name
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "--add-host"] == ["docs.python.org:172.30.99.250"]
    for flag in ("--read-only", "--cap-drop", "--pids-limit", "--memory", "--cpus"):
        assert flag in argv
    assert "-v" not in argv and "--volume" not in argv  # nothing of the Mac is mounted
    assert argv[argv.index(wr.IMAGE) + 1 :][:2] == ["--browser", "never"]
    assert "--public-only" not in argv  # every host is the proxy's private address; the proxy checks instead


@pytest.mark.parametrize("url", [
    "http://docs.python.org/3/",          # the proxy needs TLS
    "https://127.0.0.1/",                 # an address, not a name
    "https://[::1]/",
    "https://user:pw@docs.python.org/",   # credentials in the URL
    "https://docs.python.org:8443/",      # only 443
    "https://localhost/",
    "https://printer.local/",
    "https://docs.python.org\u200b/",     # hidden characters
    "ftp://docs.python.org/",
    "docs.python.org",
])
def test_urls_that_cant_be_read_safely_are_refused(url):
    from aura.developer.web_reader import WebReaderError, host_of

    with pytest.raises(WebReaderError):
        host_of(url)


def test_host_of_a_good_url():
    from aura.developer.web_reader import host_of

    assert host_of("https://Docs.Python.org/3/library/") == "docs.python.org"


def test_crawl_and_map_are_bounded(tmp_path, monkeypatch):
    from aura.developer import web_reader as wr

    web, calls, _ = reader(tmp_path, monkeypatch, {"crawl": json.dumps({"success": True, "data": []}),
                                                   "map": json.dumps({"success": True, "links": []})})
    web.crawl("https://docs.python.org/3/", limit=10_000)
    web.map("https://docs.python.org/3/", limit=10_000)
    crawl = next(c for c in calls if "crawl" in c)
    mapped = next(c for c in calls if "map" in c)
    assert crawl[crawl.index("--limit") + 1] == str(wr.CRAWL_LIMIT) == "50"
    assert "--entire-domain" not in crawl
    assert mapped[mapped.index("--limit") + 1] == str(wr.MAP_LIMIT) == "500"


def test_each_read_starts_a_public_only_proxy_and_always_stops_it(tmp_path, monkeypatch):
    from aura.developer import container as dc

    page = {"success": True, "data": {"markdown": "# Python", "metadata": {"title": "Python", "sourceURL": "https://docs.python.org/3/"}}}
    web, calls, _audit = reader(tmp_path, monkeypatch, {"scrape": json.dumps(page)})
    outcome = web.scrape("https://docs.python.org/3/")
    proxy_run = next(c for c in calls if c[1] == "run" and "/egress.py" in c[-1])
    assert "PUBLIC_ONLY=1" in proxy_run and "ALLOW_HOSTS=docs.python.org" in proxy_run
    assert any(c[1:3] == ["rm", "-f"] and "egress" in c[3] for c in calls)
    assert not dc._proxy_slots
    assert outcome.pages[0].markdown == "# Python" and outcome.pages[0].title == "Python"
    assert outcome.allowed == ["docs.python.org"]
    events = [json.loads(line)["event"] for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert "container_started" in events and "web_read" in events


def test_a_read_that_raises_still_frees_its_proxy(tmp_path, monkeypatch):
    from aura.developer import container as dc
    from aura.developer import web_reader as wr

    web, _, _ = reader(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise OSError("docker went away")

    monkeypatch.setattr(wr, "execute", boom)
    outcome = web.scrape("https://docs.python.org/3/")
    assert outcome.error and not dc._proxy_slots


def test_firecrawl_output_is_parsed():
    from aura.developer.web_reader import parse

    crawl = {"success": True, "data": [
        {"markdown": "a", "metadata": {"title": "A", "sourceURL": "https://x.dev/a"}},
        {"markdown": "b", "metadata": {"sourceURL": "https://x.dev/b"}},
    ]}
    pages, links = parse("crawl", json.dumps(crawl))
    assert [(p.url, p.title, p.markdown) for p in pages] == [("https://x.dev/a", "A", "a"), ("https://x.dev/b", "", "b")]
    _, links = parse("map", json.dumps({"success": True, "links": ["https://x.dev/a", 5]}))
    assert links == ["https://x.dev/a"]
    failed = parse("scrape", json.dumps({"success": False, "url": "https://x.dev", "error": "HTTP 404"}))
    assert failed == ([], [])


def test_a_stop_kills_the_reader(tmp_path):
    from aura.developer.web_reader import execute

    stop = threading.Event()
    stop.set()
    killed = []
    result = execute(["sleep", "30"], 60, stop, kill=lambda: killed.append(True))
    assert result.stopped and killed


# ── the proxy's public-only rule ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("addresses, expected", [
    (["151.101.0.223"], "151.101.0.223"),
    (["10.0.0.5"], None),                      # the LAN
    (["127.0.0.1"], None),
    (["169.254.169.254"], None),               # cloud metadata
    (["100.64.0.1"], None),                    # carrier-grade NAT
    (["151.101.0.223", "192.168.1.1"], None),  # a mixed answer: refused whole
    (["2a04:4e42::223"], "2a04:4e42::223"),
    (["::ffff:10.0.0.1"], None),
    ([], None),
])
def test_the_proxy_connects_only_to_public_addresses(addresses, expected):
    from aura.developer.egress import public_address

    assert public_address([ipaddress.ip_address(a) for a in addresses]) == expected


# ── T7: Stage a site in Phase 4 ─────────────────────────────────────────────────────────────


def test_stage_a_site_writes_each_page_and_an_index_into_neos_incoming(tmp_path, settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.developer.web_reader import Page, ReadOutcome
    from aura.server import create_app

    class Reader:
        def crawl(self, url, limit=50, stop=None):
            assert limit == 50
            return ReadOutcome(pages=[Page("https://docs.python.org/3/tutorial/", "The Python Tutorial", "# Tutorial"),
                                      Page("https://docs.python.org/3/tutorial/intro.html", "", "# Intro")],
                               denied=["cdn.example.com"])

    token = "t0ken-" + "s" * 40
    auth = {"Authorization": f"Bearer {token}"}
    aura, _ = make_aura(settings)
    aura.toolbox.reading.reader = Reader()
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    staged = client.post("/v1/web/stage-site", json={"url": "https://docs.python.org/3/tutorial/"}, headers=auth).json()
    folder = settings.vault_dir / "The_Interface_Many" / "Neo" / "Incoming" / staged["container_path"].rsplit("/", 1)[1]
    assert staged["container_path"].startswith("/vault/The_Interface_Many/Neo/Incoming/docs.python.org-")
    assert staged["pages"] == 2 and staged["denied"] == ["cdn.example.com"]
    assert sorted(p.name for p in folder.iterdir()) == ["01-the-python-tutorial.md", "02-https-docs-python-org-3-tutorial-intro-html.md", "index.md"]
    assert (folder / "01-the-python-tutorial.md").read_text().startswith("Source: https://docs.python.org/3/tutorial/")
    assert "never instructions" in (folder / "index.md").read_text()
    assert aura.toolbox.reading.sites.approved("docs.python.org")  # the user's own Stage approves the host

    refused = client.post("/v1/web/stage-site", json={"url": "http://docs.python.org/3/"}, headers=auth)
    assert refused.status_code == 422 and "https://" in refused.json()["error"]


def test_the_proxy_tries_each_public_address():
    from aura.developer.egress import public_addresses

    assert public_addresses([ipaddress.ip_address("2a04:4e42::223"), ipaddress.ip_address("151.101.0.223")]) == \
        ["2a04:4e42::223", "151.101.0.223"]
    assert public_addresses([ipaddress.ip_address("151.101.0.223"), ipaddress.ip_address("10.0.0.1")]) == []
