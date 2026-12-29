"""A read that failed keeps why, in fixed words (packet 33).

Of 76 real reads in Aura's log on 2026-12-28, three failed, and each row said only `error: true`: a timeout
could not be told from a reader that exited with an error or a site that sent nothing. A read that could not
start at all (no Docker, a bad address) left no row. The row now holds `why`, one of a few fixed phrases and
never the reader's own output, which can quote the page; and a read that never started is recorded too.
"""

from __future__ import annotations

import json

import pytest
from test_web_reader import reader

from aura.developer import web_reader as wr

PAGE = json.dumps({"success": True, "data": {"markdown": "# Python", "metadata": {"title": "Python", "sourceURL": "https://docs.python.org/3/"}}})
URL = "https://docs.python.org/3/"


def rows(tmp_path):
    return [r for r in map(json.loads, (tmp_path / "audit.jsonl").read_text().splitlines()) if r["event"] == "web_read"]


def run_as(monkeypatch, execution):
    monkeypatch.setattr(wr, "execute", lambda argv, timeout, stop, kill: execution)


def test_a_read_that_worked_has_no_why(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {"scrape": PAGE})
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert outcome.error is None and row["error"] is False and row["why"] == ""


@pytest.mark.parametrize(("execution", "why"), [
    (wr.Execution(None, "", "", True, False), "timed out"),
    (wr.Execution(1, "", "TypeError: cannot read <secret page text>", False, False), "the reader failed"),
    (wr.Execution(0, "", "", False, False), "nothing came back"),
    (wr.Execution(0, json.dumps({"success": False, "error": "<page words>"}), "", False, False), "nothing came back"),
    (wr.Execution(0, "not json at all", "", False, False), "nothing came back"),
])
def test_a_read_that_failed_says_why_in_fixed_words(tmp_path, monkeypatch, execution, why):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    run_as(monkeypatch, execution)
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert outcome.error and row["error"] is True and row["why"] == why == outcome.why
    assert "secret" not in json.dumps(row) and "page words" not in json.dumps(row)  # never the reader's own output
    assert row["why"] in wr.WHY


def test_a_stopped_read_is_not_a_failed_one(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    run_as(monkeypatch, wr.Execution(None, "", "", False, True))
    web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["stopped"] is True and row["error"] is False and row["why"] == ""


def test_a_read_that_could_not_start_is_recorded_too(tmp_path, monkeypatch):
    from aura.tools.sandbox import SandboxUnavailable

    web, _, _ = reader(tmp_path, monkeypatch, {"scrape": PAGE})

    def no_docker(status=lambda s: None):
        raise SandboxUnavailable("Docker isn't running.")

    monkeypatch.setattr(web, "ensure", no_docker)
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert outcome.error == "Docker isn't running." and outcome.why == "not started"
    assert (row["read"], row["url"], row["pages"], row["error"], row["why"]) == ("scrape", URL, 0, True, "not started")
    assert row["allowed"] == [] and row["denied"] == [] and "Docker" not in row["why"]


def test_a_run_that_broke_after_it_started_says_so(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {})

    def broke(argv, timeout, stop, kill):
        raise OSError("docker: no such file")

    monkeypatch.setattr(wr, "execute", broke)
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert outcome.error == "docker: no such file" and row["why"] == "the run broke"


@pytest.mark.parametrize("read", ["scrape", "map", "crawl"])
@pytest.mark.parametrize("url", ["https://user:hunter2@example.com/", "http://example.com/", "https://10.0.0.1/", "not an address", ""])
def test_an_address_that_is_refused_is_recorded_by_its_length_and_never_its_text(tmp_path, monkeypatch, read, url):
    # Such an address can hold a password or hidden characters: its text is written nowhere (packet 22; the code
    # review). Its length is kept, which tells an empty input from a long pasted one (Aura's review).
    web, _, _ = reader(tmp_path, monkeypatch, {"scrape": PAGE})
    outcome = getattr(web, read)(url)
    (row,) = rows(tmp_path)
    assert outcome.error and outcome.why == "address refused"
    assert (row["read"], row["why"], row["error"], row["pages"]) == (read, "address refused", True, 0)
    assert row["url"] == f"{len(url)} characters, not recorded"
    assert "hunter2" not in json.dumps(row) and "example.com" not in json.dumps(row) and "10.0.0.1" not in json.dumps(row)


@pytest.mark.parametrize("urls", [[], "https://docs.python.org/3/", [7], ["https://docs.python.org/3/", "https://example.com/"],
                                  ["https://user:hunter2@docs.python.org/3/"]])
def test_a_read_of_chosen_pages_that_is_refused_whole_is_recorded_too(tmp_path, monkeypatch, urls):
    web, _, _ = reader(tmp_path, monkeypatch, {})
    outcome = web.scrape_many(urls)
    (row,) = rows(tmp_path)
    assert outcome.error and outcome.why == "address refused"
    assert (row["read"], row["url"], row["why"]) == ("scrape_many", "", "address refused")
    assert "hunter2" not in json.dumps(row) and "python.org" not in json.dumps(row)


def test_a_proxy_that_could_not_start_is_a_read_that_did_not_start(tmp_path, monkeypatch):
    from aura.tools.sandbox import SandboxUnavailable

    web, _, _ = reader(tmp_path, monkeypatch, {"scrape": PAGE})

    def no_proxy(docker, hosts, public_only=False):
        raise SandboxUnavailable("The Developer network couldn't be checked.")

    monkeypatch.setattr(web.dev, "start_proxy", no_proxy)
    outcome = web.scrape(URL)
    (row,) = rows(tmp_path)
    assert outcome.why == "not started" == row["why"] and row["url"] == URL and row["error"] is True
