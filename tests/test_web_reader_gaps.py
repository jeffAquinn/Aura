"""Three gaps the earlier packets left noted (packet 34).

1. A read that broke with an error nobody expected left no row, like a read that never started before packet 33.
2. A bot check's page with a little more text than "Just a moment..." (a line about the connection, a Ray ID)
   passed "very little text" and went unflagged.
3. A "not found" page that the site answers with 200 was shown as the page asked for.
The flags are words beside a page that is still returned; none of them changes what is read.
"""

from __future__ import annotations

import json

import pytest
from test_web_page_flags import ARTICLE
from test_web_read_why import PAGE, URL, rows
from test_web_reader import reader

from aura.developer import web_reader as wr
from aura.tools.web_rank import quality


def test_a_read_that_broke_in_a_way_nobody_expected_is_recorded_and_the_error_still_raised(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {"scrape": PAGE})

    def broke(argv, timeout, stop, kill):
        raise ValueError("unexpected <page words>")

    monkeypatch.setattr(wr, "execute", broke)
    with pytest.raises(ValueError):  # as before: only the row is new
        web.scrape(URL)
    (row,) = rows(tmp_path)
    assert (row["url"], row["error"], row["why"], row["pages"]) == (URL, True, "the run broke", 0)
    assert "page words" not in json.dumps(row) and "ValueError" not in json.dumps(row)


def test_an_unexpected_error_before_the_reader_ran_is_a_read_that_did_not_start(tmp_path, monkeypatch):
    web, _, _ = reader(tmp_path, monkeypatch, {"scrape": PAGE})

    def no_proxy(docker, hosts, public_only=False):
        raise RuntimeError("nobody expected this")

    monkeypatch.setattr(web.dev, "start_proxy", no_proxy)
    with pytest.raises(RuntimeError):
        web.scrape(URL)
    (row,) = rows(tmp_path)
    assert row["why"] == "not started" and row["error"] is True


def test_an_unexpected_error_whose_row_cant_be_written_is_still_the_error_raised(tmp_path, monkeypatch):
    web, _, audit = reader(tmp_path, monkeypatch, {"scrape": PAGE})

    def broke(argv, timeout, stop, kill):
        raise ValueError("the first fault")

    record = audit.record

    def full(event, **fields):
        if event == "web_read":
            raise OSError("disk full")
        return record(event, **fields)

    monkeypatch.setattr(wr, "execute", broke)
    monkeypatch.setattr(web.audit, "record", full)
    with pytest.raises(ValueError, match="the first fault"):  # not the OSError of the row
        web.scrape(URL)


LONGER_CHECK = ("# Just a moment...\n\nexample.com needs to review the security of your connection before proceeding.\n\n"
                "Verification successful. Waiting for example.com to respond...\n\nRay ID: 8a1b2c3d4e5f6a7b\n\n"
                "Performance & security by Cloudflare. Enable JavaScript and cookies to continue.")


def test_a_bot_checks_page_with_a_few_more_lines_is_still_flagged():
    assert len(LONGER_CHECK) > 200  # past "very little text"
    assert quality(LONGER_CHECK) == ["may be a bot check"]


def test_an_article_that_talks_about_bot_checks_is_not_one():
    about = ARTICLE + "\n\nJust a moment: a site may review the security of your connection and show a Ray ID."
    assert quality(about) == []
    assert quality("# Notes\n\n" + "A captcha is a test. " * 60) == []


@pytest.mark.parametrize("page", [
    ("# Page not found\n\nWe couldn't find the page you were looking for. Try the search, or go back to the home page.\n\n"
     + "\n".join(f"- [Section {n}](/s/{n})" for n in range(6)) + "\n\nIf you followed a link here, the page may have moved since."),
    ("# 404\n\nNot Found. The requested URL was not found on this server. That is all we know about it, sorry to say so.\n\n"
     "Please check the address for mistakes, go back to the page you came from, or begin again from the site's first page."),
    "# Oops! That page doesn't exist\n\nThe page you requested could not be found. It may have been moved or deleted. " * 2,
])
def test_a_short_page_that_says_it_is_not_found_may_be_a_not_found_page(page):
    assert len(page) > 200 and "may be a 'not found' page" in quality(page)


def test_an_article_about_the_404_status_is_not_a_not_found_page():
    assert quality("# HTTP 404\n\n" + "A server answers 404 Not Found when the page was not found. " * 40) == []
    assert quality(ARTICLE + "\n\nPage not found errors are common.") == []


# ── the code review of packet 34: the two flags were too loose, and missed common wordings ─────────────────

FILL = " It has several plain sentences after that, so that the page is not one of very little text, and none of them matters here at all."


@pytest.mark.parametrize("page", [
    "# getItem\n\nReturns the item for the given array id, or null when the array identifier is unknown." + FILL * 2,
    "# Signing in\n\nA captcha is shown after three wrong tries. Wait a minute and try again with the right password." + FILL,
    "# Contact\n\nOur office has moved to 12 High Street. The old phone line has been removed." + FILL,
    "# Room 404\n\nThe seminar meets in room 404 on Tuesdays. Bring the reading." + FILL,
    "# 2.1\n\nThe --foo option has been removed. Use --bar in its place from now on." + FILL,
    "# X-ray ideas\n\nThree x-ray ideas for the lab day." + FILL * 2,
    # Aura's review: pages she ran the first rules on, each wrongly flagged.
    "# Help\n\nWe answer within a day. Can't find what you need? Write to us." + FILL * 2,
    "# Fixing errors\n\nWhen a visitor sees a 404 error, check the server logs for the address they asked for." + FILL,
    "# 404 Squadron\n\nThe squadron flew from 1941." + FILL * 2,
    "# Visiting\n\nBring your X-ray ID card. We do a security check at the door." + FILL,
    "# Signing in\n\nIf a security check or a captcha appears, complete it and sign in again." + FILL,
    "# Files\n\nYour file has been deleted. It stays in the bin for thirty days." + FILL,
    "# Notice\n\nOur mailing address has moved to 12 High Street, on the second floor of the old mill." + FILL,
    # Aura's second review: each of these was still flagged.
    "Skip to content\n\n# Events\n\nThe meetup has been moved to Friday." + FILL * 2,
    "Home page | Events\n\n# News\n\nThe talk has been moved to room 2." + FILL * 2,
    "# 3.2\n\nThe export link has been removed from the menu." + FILL * 2,
    "# Help\n\nCan't find the right page? Use the search." + FILL * 2,
    "# Invites\n\nCan't find your invite link? Ask the admin." + FILL * 2,
    "# Trash\n\nA page that has been deleted stays in the bin for 30 days." + FILL * 2,
    "# Issues\n\n#404\n\nSee the issue above for the history." + FILL * 2,
])
def test_an_ordinary_short_page_gets_neither_flag(page):
    assert 200 < len(page) < 600 and quality(page) == []


@pytest.mark.parametrize("page", [
    "# Sorry\n\nWe can't find that page. Try the home page instead." + FILL,
    "# Sorry\n\nWe couldn\u2019t find that page. It doesn\u2019t exist any more." + FILL,
    "# Sorry\n\nThe page you asked for cannot be found on this site." + FILL,
    "# Site\n\n" + "\n".join(f"- [Section number {n} of the guide](/s/{n})" for n in range(9)) + "\n\nPage not found.",
    "# Moved\n\nThis page has been moved. Follow the link to its new place." + FILL,
    "# Error 404\n\nNothing here." + FILL,
    "# Hmm\n\nWe can't seem to find the page you're looking for." + FILL,
    "# Gone\n\nThis page is no longer available." + FILL,
    "# Not Found\n\nThe requested URL was not found on this server." + FILL,
])
def test_a_not_found_page_is_flagged_however_it_says_so(page):
    assert "may be a 'not found' page" in quality(page)


def test_one_bot_check_phrase_is_enough_only_on_a_page_of_very_little_text():
    assert quality("Please solve the captcha.") == ["very little text", "may be a bot check"]
    assert quality("# Check\n\nPlease solve the captcha to continue." + FILL * 2) == []
    # Past "very little text", two different phrases that only a check's page says; "captcha" alone is not one.
    assert quality("# Check\n\nPlease solve the captcha. Ray ID: 8a1b2c3d." + FILL * 2) == []
    assert quality("# Just a moment...\n\nChecking. Ray ID: 8a1b2c3d4e." + FILL * 2) == ["may be a bot check"]


def test_a_bot_check_phrase_that_is_only_in_a_links_label_still_counts_on_a_page_of_very_little_text():
    # The shipped rule read a link's label; the first build of this packet stopped reading it (Aura's review).
    assert quality("Please [verify you are human](/challenge) to go on.") == ["very little text", "may be a bot check"]


def test_two_spellings_of_one_phrase_are_one_phrase():
    assert quality("# Wait\n\nVerify you are human. We are verifying you are human now." + FILL * 2) == []


def test_a_heading_that_is_nothing_but_not_found_marks_the_page():
    for heading in ("# 404", "## Error 404", "# 404 Not Found", "# 404 - Page not found", "# Not Found", "# Page not found."):
        assert "may be a 'not found' page" in quality(heading + "\n\nNothing is here." + FILL), heading
    for heading in ("# 404 Squadron", "# Not found in translation", "# Room 404 and its history"):
        assert quality(heading + "\n\nA short page about it." + FILL * 2) == [], heading
