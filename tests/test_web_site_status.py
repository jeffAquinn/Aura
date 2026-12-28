"""A page the site answered with an error is said to be one (packet 30).

Firecrawl reads whatever the site sends. A site's own "not found" page, or the page a bot check sends in
place of the one asked for, came back as an ordinary read: `error: false` in the audit log, and the error
page's text shown as if it were the page (2026-12-28: two Stack Overflow reads returned only "Just a
moment..."). The reader now keeps the status the site answered with, where Firecrawl gives one, and every
place a page is shown says so when that status is an error. The page's text is still returned, unchanged.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from test_web_bridge import reading
from test_web_reader import reader

from aura.developer.web_reader import Page, ReadOutcome, parse, site_said


def answer(status, markdown="# Not here", url="https://docs.python.org/3/gone"):
    meta = {"title": "Page Not Found", "sourceURL": url}
    if status is not None:
        meta["statusCode"] = status
    return {"success": True, "data": {"markdown": markdown, "metadata": meta}}


def test_the_status_the_site_answered_with_is_kept_with_the_page():
    (page,), _ = parse("scrape", json.dumps(answer(404)))
    assert page.status == 404 and page.markdown == "# Not here"
    (plain,), _ = parse("scrape", json.dumps(answer(200)))
    assert plain.status == 200
    many, _ = parse("scrape_many", json.dumps([answer(200), answer(403)]))
    assert [p.status for p in many] == [200, 403]


@pytest.mark.parametrize("status", [None, "404", True, 404.0, 99, 600, -1, [404], {"code": 404}])
def test_a_status_that_isnt_one_is_no_status(status):
    # Firecrawl's answer is text from a container that read an outside page: only a whole number a site can
    # answer with counts. Anything else means "not known", and the page is shown as before.
    (page,), _ = parse("scrape", json.dumps(answer(status)))
    assert page.status is None


@pytest.mark.parametrize(("status", "words"), [
    (404, "404 (not found)"), (410, "410 (gone)"), (403, "403 (refused: often a bot check, or a page that isn't public)"),
    (401, "401 (refused"),
    (429, "429 (too many requests"), (500, "500 (the site's own error)"), (503, "503 (the site's own error)"),
    (418, "418 (an error)"),
])
def test_an_error_status_is_said_in_plain_words(status, words):
    assert words in site_said(status)


@pytest.mark.parametrize("status", [None, 200, 204, 301, 304, 399])
def test_a_status_that_is_no_error_says_nothing(status):
    assert site_said(status) is None


class Answers:
    """A reader whose pages come with the status given."""

    def __init__(self, *pages):
        self.pages = list(pages)

    def scrape(self, url, stop=None):
        return ReadOutcome(pages=self.pages[:1])

    def crawl(self, url, limit=50, stop=None):
        return ReadOutcome(pages=self.pages)


def test_read_page_says_first_that_the_site_answered_with_an_error_and_still_returns_the_page(tmp_path):
    web = reading(tmp_path)
    web.sites.approve("docs.python.org", by="user")
    web.reader = Answers(Page("https://docs.python.org/3/gone", "Page Not Found", "# Not here\nTry the index.", 404))
    text = web.read("read_page", "https://docs.python.org/3/gone")
    said = "The site answered 404 (not found) for this address."
    assert said in text and "its own error page, not the page asked for." in text
    assert "say so" not in text and "don't present" not in text  # a fact only: it sits in the block not to be followed
    assert text.index(said) < text.index("# Not here") and "Try the index." in text  # said first; the page unchanged
    # A bot check is the same case: the site answers 403 with a page that says to wait.
    web.reader = Answers(Page("https://docs.python.org/3/x", "Just a moment...", "Just a moment...", 403))
    assert "The site answered 403 (refused" in web.read("read_page", "https://docs.python.org/3/x")


@pytest.mark.parametrize("status", [None, 200])
def test_read_page_of_a_page_the_site_served_is_as_before(tmp_path, status):
    web = reading(tmp_path)
    web.sites.approve("docs.python.org", by="user")
    web.reader = Answers(Page("https://docs.python.org/3/", "Python", "# Python", status))
    text = web.read("read_page", "https://docs.python.org/3/")
    assert "The site answered" not in text and "# Python" in text


def test_a_crawl_marks_each_page_the_site_answered_with_an_error(tmp_path):
    web = reading(tmp_path)
    web.sites.approve("docs.python.org", by="user")
    web.reader = Answers(Page("https://docs.python.org/3/a", "A", "# A"),
                         Page("https://docs.python.org/3/b", "Gone", "# Not here", 404))
    text = web.read("crawl_site", "https://docs.python.org/3/", limit=5)
    a, b = (next(line for line in text.splitlines() if f"/3/{name}" in line) for name in "ab")
    assert "site answered" not in a and "(the site answered 404 (not found))" in b


def test_the_reads_row_counts_the_pages_the_site_answered_with_an_error(tmp_path, monkeypatch):
    web, _calls, _audit = reader(tmp_path, monkeypatch, {"scrape": json.dumps(answer(404))})
    web.scrape("https://docs.python.org/3/gone")
    row = next(r for r in map(json.loads, (tmp_path / "audit.jsonl").read_text().splitlines()) if r["event"] == "web_read")
    assert row["site_errors"] == 1 and row["site_statuses"] == [404] and row["pages"] == 1 and row["error"] is False
    web2, _c, _a = reader(tmp_path / "two", monkeypatch, {"scrape": json.dumps(answer(200))})
    web2.scrape("https://docs.python.org/3/")
    row = next(r for r in map(json.loads, (tmp_path / "two" / "audit.jsonl").read_text().splitlines()) if r["event"] == "web_read")
    assert row["site_errors"] == 0 and row["site_statuses"] == []


def test_the_reads_row_keeps_which_errors_once_each_and_in_order(tmp_path, monkeypatch):
    # Which statuses, so that a 403 can be told from a 404 afterwards: numbers only, nothing of a page's.
    pages = [answer(404), answer(200), answer(403), answer(404), answer(None)]
    web, _calls, _audit = reader(tmp_path, monkeypatch, {"scrape": json.dumps(pages)})
    web.scrape_many([f"https://docs.python.org/3/{n}" for n in range(5)])
    row = next(r for r in map(json.loads, (tmp_path / "audit.jsonl").read_text().splitlines()) if r["event"] == "web_read")
    assert row["site_errors"] == 3 and row["site_statuses"] == [403, 404]


def test_a_staged_page_the_site_answered_with_an_error_says_so_in_its_file_and_the_index(tmp_path, settings):
    from aura.tools.web import stage_site

    web = reading(tmp_path)
    web.sites.approve("docs.python.org", by="user")
    web.reader = Answers(Page("https://docs.python.org/3/a", "A", "# A"),
                         Page("https://docs.python.org/3/b", "Gone", "# Not here", 404))
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    stage_site(web, "https://docs.python.org/3/", incoming)
    (folder,) = [entry for entry in incoming.iterdir() if entry.is_dir()]
    files = {entry.name: entry.read_text() for entry in pathlib.Path(folder).iterdir()}
    gone = next(text for name, text in files.items() if name.startswith("02-"))
    served = next(text for name, text in files.items() if name.startswith("01-"))
    assert "Site answered: 404 (not found)\n" in gone and "Site answered" not in served
    assert "(the site answered 404 (not found))" in files["index.md"]
