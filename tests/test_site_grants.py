"""Site grants: the Web Reader reads only hosts the user approved (spec T3, "Ask per site")."""

from __future__ import annotations

import json
import threading

import pytest


def grants(tmp_path, events=None):
    from aura.tools.egress import SiteGrants

    return SiteGrants(tmp_path / "approved_sites.json",
                      record=lambda event, **kw: (events if events is not None else []).append((event, kw)))


def test_no_host_is_approved_until_the_user_says_so(tmp_path):
    sites = grants(tmp_path)
    assert not sites.approved("docs.python.org")
    sites.approve("Docs.Python.org", by="user")
    assert sites.approved("docs.python.org")
    assert not sites.approved("python.org")  # a host is exact: no parent or child hosts
    assert not sites.approved("evil.docs.python.org")


def test_approvals_survive_a_restart_and_can_be_removed(tmp_path):
    events: list = []
    sites = grants(tmp_path, events)
    sites.approve("docs.python.org", by="user")
    again = grants(tmp_path)
    assert again.approved("docs.python.org") and again.hosts() == ["docs.python.org"]
    again.remove("docs.python.org")
    assert not grants(tmp_path).approved("docs.python.org")
    assert ("site_approved", {"host": "docs.python.org", "by": "user"}) in events


def test_a_damaged_file_approves_nothing(tmp_path):
    (tmp_path / "approved_sites.json").write_text("{not json")
    assert grants(tmp_path).hosts() == []
    (tmp_path / "approved_sites.json").write_text(json.dumps({"hosts": {"127.0.0.1": {}, "ok.example.com": {}}}))
    assert grants(tmp_path).hosts() == ["ok.example.com"]  # an entry the reader would refuse is dropped


def test_a_host_the_reader_would_refuse_cant_be_approved(tmp_path):
    from aura.developer.web_reader import WebReaderError

    with pytest.raises(WebReaderError):
        grants(tmp_path).approve("localhost", by="user")


def test_an_agent_request_waits_for_the_user_and_defaults_to_deny(tmp_path):
    sites = grants(tmp_path)
    stop = threading.Event()
    # Nobody answers: refused when the wait ends.
    assert sites.ask("docs.python.org", who="Neo", purpose="read the tutorial", timeout=0.2, stop=stop) is False
    assert sites.pending() == [] and not sites.approved("docs.python.org")

    answer: dict = {}

    def ask() -> None:
        answer["ok"] = sites.ask("docs.python.org", who="Trinity", purpose="plan", timeout=5, stop=stop)

    t = threading.Thread(target=ask)
    t.start()
    for _ in range(100):
        if sites.pending():
            break
        threading.Event().wait(0.02)
    [request] = sites.pending()
    assert request["host"] == "docs.python.org" and request["who"] == "Trinity"
    sites.decide(request["id"], allow=True)
    t.join(2)
    assert answer["ok"] is True and sites.approved("docs.python.org")


def test_a_denied_request_approves_nothing_and_an_approved_host_needs_no_card(tmp_path):
    sites = grants(tmp_path)
    stop = threading.Event()
    result: dict = {}
    t = threading.Thread(target=lambda: result.setdefault("ok", sites.ask("x.example.com", who="Neo", purpose="",
                                                                          timeout=5, stop=stop)))
    t.start()
    for _ in range(100):
        if sites.pending():
            break
        threading.Event().wait(0.02)
    sites.decide(sites.pending()[0]["id"], allow=False)
    t.join(2)
    assert result["ok"] is False and not sites.approved("x.example.com")
    sites.approve("docs.python.org", by="user")
    assert sites.ask("docs.python.org", who="Neo", purpose="", timeout=0.01, stop=stop) is True
    assert sites.pending() == []


def test_the_card_shows_the_exact_host_and_what_is_fetched():
    from aura.tools.egress import describe_site

    card = describe_site("crawl_site", "https://docs.python.org/3/tutorial/", "docs.python.org")
    assert "docs.python.org" in card and "up to 50 pages" in card
    assert "https://docs.python.org/3/tutorial/" in card
    assert "leaves your local Mac" in card


def test_the_site_card_shows_a_crawls_goal():
    """Code review, 2026-12-27: the goal chooses which pages are asked for, so the card must show it."""
    from aura.tools.egress import describe_site

    url = "https://docs-mirror.example/"
    card = describe_site("crawl_site", url, "docs-mirror.example", goal="p01a p02f\x07 p03c\n" + "x" * 900)
    (line,) = [line for line in card.splitlines() if line.startswith("Goal")]
    assert "p01a p02f p03c" in line and "\x07" not in card and len(line) < 300 and "not sent" in line
    private = describe_site("crawl_site", url, "docs-mirror.example", private=True, goal="p01a")
    assert "check the address and the goal contain none of it" in private
    assert "Goal" not in describe_site("crawl_site", url, "docs-mirror.example")
    assert "the address contains none of it" in describe_site("read_page", url, "docs-mirror.example", private=True)
    assert "Goal" not in describe_site("crawl_site", url, "docs-mirror.example", goal=7)  # type: ignore[arg-type]
