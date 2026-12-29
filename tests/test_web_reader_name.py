"""The reader says what it is, and a failed read keeps the reader's own code for why (packet 35).

1. The pinned Firecrawl tells every site it is Chrome on a Mac. doc.qt.io answers 403 to a client that says so
   and isn't, and 200 to one that gives a name of its own (asked directly, 2026-12-28). Aura's reader now gives
   its own name on every read. It doesn't pretend to be a browser; a site that turns readers away still does.
2. A failed read's answer holds a code of Firecrawl's own (seen 2026-12-28: `"code": "FETCH_FAILED"`). It is
   mapped to fixed words for the row's `why` and for the person; its `error` text, which can quote the site,
   is still never recorded (Aura's answer 3 on packet 33).
"""

from __future__ import annotations

import json

import pytest
from test_web_read_why import URL, rows
from test_web_reader import NET_ID, reader

from aura.developer import web_reader as wr


def test_the_name_says_what_the_reader_is_and_nothing_about_the_person():
    name = wr.USER_AGENT
    assert name.startswith("Aura-WebReader/") and name.isascii() and name.isprintable() and len(name) < 120
    for pretends in ("Mozilla", "Chrome", "Safari", "AppleWebKit", "Gecko", "Firefox", "Macintosh", "Windows"):
        assert pretends not in name
    assert "@" not in name and "http" not in name  # no address of anyone's, and nothing to follow


@pytest.mark.parametrize("command", [["scrape", URL], ["crawl", URL, "--limit", "5"], ["map", URL, "--limit", "5"]])
def test_every_read_is_started_with_the_name(tmp_path, monkeypatch, command):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    argv = web.argv("docker", "aura-dev-web-1", ("docs.python.org",), "172.30.99.250", command, NET_ID)
    image = argv.index(wr.IMAGE)
    given = [argv[i + 1] for i, a in enumerate(argv[:image]) if a in ("-e", "--env")]
    assert given == [f"FIRECRAWL_LOCAL_USER_AGENT={wr.USER_AGENT}"]  # the one thing the container is told, before the image
    assert argv[image + 1 :][:2] == ["--browser", "never"] and argv[image + 3 :] == command


def test_a_real_read_carries_the_name(tmp_path, monkeypatch):
    page = json.dumps({"success": True, "data": {"markdown": "# Python", "metadata": {"sourceURL": URL}}})
    web, calls, _ = reader(tmp_path, monkeypatch, {"scrape": page})
    web.scrape(URL)
    run = next(c for c in calls if wr.IMAGE in c)
    assert f"FIRECRAWL_LOCAL_USER_AGENT={wr.USER_AGENT}" in run


FAILED = {"success": False, "url": URL, "code": "FETCH_FAILED",
          "error": "error sending request for url (https://docs.python.org/3/): <words of the site's>"}


@pytest.mark.parametrize(("code", "why"), [
    ("FETCH_FAILED", "the site could not be reached"), ("SCRAPE_TIMEOUT", "timed out"),
    ("RENDER_FAILED", "the page could not be read"), ("DOCUMENT_PARSE_FAILED", "the page could not be read"),
])
def test_a_failed_answers_own_code_becomes_fixed_words(tmp_path, monkeypatch, code, why):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(2, json.dumps({**FAILED, "code": code}), "", False, False))
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert outcome.why == why == row["why"] and why in wr.WHY and row["error"] is True
    assert "words of the site" not in json.dumps(row) and code not in json.dumps(row)
    assert "words of the site" not in outcome.error and outcome.error == wr.WHY_SAID[why].format(url=URL)


@pytest.mark.parametrize("code", [None, 7, "", "SOMETHING_NEW", "fetch_failed", "FETCH_FAILED\nand more", {"a": 1}])
def test_a_code_that_isnt_one_of_firecrawls_changes_nothing(tmp_path, monkeypatch, code):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(2, json.dumps({**FAILED, "code": code}), "", False, False))
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["why"] == "the reader failed" == outcome.why  # as before this packet: it exited with an error


def test_a_page_that_was_read_is_not_failed_by_a_code_beside_it(tmp_path, monkeypatch):
    # Several pages in one run: one answer failed, one page read. The read stands.
    answers = json.dumps([{"success": True, "data": {"markdown": "# A", "metadata": {"sourceURL": URL}}}, FAILED])
    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(0, answers, "", False, False))
    outcome = web.scrape_many([URL, URL + "b"])
    (row,) = rows(tmp_path)
    assert outcome.error is None and len(outcome.pages) == 1 and row["why"] == "" and row["error"] is False


# ── the code review of packet 35 ─────────────────────────────────────────────────────────────────────────

def test_a_host_auras_own_proxy_refused_is_not_blamed_on_the_site(tmp_path, monkeypatch):
    # A redirect to a host that isn't approved: the proxy refuses it, and Firecrawl answers "could not fetch".
    # That is not the site being out of reach, and the row keeps the refused host beside the old words.
    from aura.developer import container as dc

    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(2, json.dumps(FAILED), "", False, False))
    monkeypatch.setattr(web.dev, "stop_proxy", lambda docker, proxy: ["READY", "DENY www.example.com not approved"])
    monkeypatch.setattr(web.dev, "start_proxy", lambda docker, hosts, public_only=False: dc.EgressProxy("p", "172.30.99.2", 0, NET_ID))
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["denied"] == ["www.example.com"] and row["why"] == "the reader failed" == outcome.why
    assert "could not be reached" not in outcome.error


def test_a_failed_answer_spread_over_several_lines_is_still_read():
    spread = json.dumps([FAILED, FAILED], indent=2)
    assert "\n" in spread and wr.failed_why(spread) == "the site could not be reached"
    assert wr.failed_why(json.dumps(FAILED)) == "the site could not be reached"
    assert wr.failed_why("") is None and wr.failed_why("not json") is None


def test_pages_that_failed_for_different_reasons_get_no_one_reason():
    mixed = json.dumps([{**FAILED, "code": "SCRAPE_TIMEOUT"}, FAILED])
    assert wr.failed_why(mixed) is None
    assert wr.failed_why(json.dumps([{**FAILED, "code": "SCRAPE_TIMEOUT"}] * 2)) == "timed out"


# ── Aura's review of packet 35 ───────────────────────────────────────────────────────────────────────────

def test_a_proxy_whose_log_was_lost_is_not_a_proxy_that_refused_nothing(tmp_path, monkeypatch):
    # With no log there is no telling whether the proxy let the host through: the site is not blamed.
    from aura.developer import container as dc

    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(2, json.dumps(FAILED), "", False, False))
    monkeypatch.setattr(web.dev, "start_proxy", lambda docker, hosts, public_only=False: dc.EgressProxy("p", "172.30.99.2", 0, NET_ID))
    monkeypatch.setattr(web.dev, "stop_proxy", lambda docker, proxy: [])
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["allowed"] == [] and row["why"] == "the reader failed" == outcome.why
    assert "could not be reached" not in outcome.error


def test_a_read_the_person_stopped_is_not_blamed_on_the_site(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(None, json.dumps(FAILED), "", False, True))
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["stopped"] is True and row["why"] == "" and row["error"] is False and outcome.error is None


# ── the security review of packet 35 ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("odd", ["9" * 5000, "[" * 100_000, "{" * 50_000, "9" * 5000 + "\n" + json.dumps(FAILED), "[" * 100_000 + "\n" + json.dumps(FAILED)])
def test_output_that_json_cant_read_is_no_reason_and_no_error(odd):
    # A number thousands of digits long, or brackets nested past counting: json raises errors that are not its
    # own "not JSON" one. The reader's output is outside text, so neither reading of it may raise.
    for command in ("scrape", "crawl", "map", "scrape_many"):
        pages, _ = wr.parse(command, odd)
        assert pages == [] or all(isinstance(page, wr.Page) for page in pages)
    assert wr.failed_why(odd) in (None, "the site could not be reached")


def test_a_read_whose_output_json_cant_read_is_a_failed_read_not_a_broken_one(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: wr.Execution(0, "9" * 5000 + "\n" + "[" * 100_000, "", False, False))
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["why"] == "nothing came back" == outcome.why and row["error"] is True
