"""Every read says what is wrong with a page, not only a read chosen by a goal (packet 32).

A page's flags ("very little text", "mostly links", "may need JavaScript") were worked out only for a crawl
chosen by a goal. A single read got none: on 2026-12-28 two Stack Overflow pages came back as only "Just a
moment..." and were shown as the pages asked for. Aura's answer 3 on packet 30: apply them to every read. A
page of very little text that asks the reader to prove it is a person is also flagged "may be a bot check".
A flagged page is still returned, unchanged.
"""

from __future__ import annotations

import pytest
from test_web_bridge import reading
from test_web_site_status import Answers

from aura.developer.web_reader import Page
from aura.tools.web_rank import quality

ARTICLE = "# Tides\n\n" + "The tide follows the moon, and the moon follows its month. " * 12


@pytest.mark.parametrize("text", [
    "Just a moment...", "# Just a moment...\n\nEnable JavaScript and cookies to continue",
    "Checking your browser before accessing example.com.", "Verify you are human by completing the action below.",
    "Attention Required! | Cloudflare", "Please complete the security check to access the site.",
    "Access denied. Are you a robot?", "One more step: please solve this CAPTCHA.",
    "Please confirm you are a human.", "Confirm you are human to go on.", "Prove you're not a robot.",
    "Press and hold the button.", "Press & Hold to confirm.",
])
def test_a_short_page_that_asks_the_reader_to_prove_it_is_a_person_may_be_a_bot_check(text):
    flags = quality(text)
    assert flags[0] == "very little text" and "may be a bot check" in flags


def test_a_real_page_that_mentions_a_captcha_is_not_a_bot_check():
    assert quality(ARTICLE + "\n\nJust a moment: a CAPTCHA asks you to verify you are human.") == []
    assert quality("# Title\n\nShort.") == ["very little text"]


def one(tmp_path, *pages):
    web = reading(tmp_path)
    web.sites.approve("docs.python.org", by="user")
    web.reader = Answers(*pages)
    return web


def test_read_page_says_what_is_wrong_with_the_page_before_its_text(tmp_path):
    web = one(tmp_path, Page("https://docs.python.org/3/x", "Just a moment...", "Just a moment..."))
    text = web.read("read_page", "https://docs.python.org/3/x")
    said = "About this page: very little text, may be a bot check."
    assert said in text and text.index(said) < text.rindex("Just a moment...")
    assert "say so" not in text  # a fact, with no instruction: it sits in the block that is not to be followed


def test_read_page_of_an_ordinary_page_says_nothing_about_it(tmp_path):
    web = one(tmp_path, Page("https://docs.python.org/3/", "Tides", ARTICLE))
    text = web.read("read_page", "https://docs.python.org/3/")
    assert "About this page" not in text and "The tide follows the moon" in text


def test_a_later_part_of_a_page_is_not_flagged_again_for_being_short(tmp_path):
    # The flags are about the whole page and are said with its first part.
    web = one(tmp_path, Page("https://docs.python.org/3/", "Tides", ARTICLE * 20))
    assert "About this page" not in web.read("read_page", "https://docs.python.org/3/", start=6000)


def test_a_find_that_misses_on_a_bot_check_page_still_says_what_the_page_is(tmp_path):
    # The first call with `find` shows the page's start when the phrase isn't there: the flags go with it (the code review).
    web = one(tmp_path, Page("https://docs.python.org/3/x", "Just a moment...", "Just a moment..."))
    text = web.read("read_page", "https://docs.python.org/3/x", find="Install")
    assert "isn't on this page" in text and "About this page: very little text, may be a bot check." in text


def test_a_find_that_hits_on_the_first_call_still_says_what_the_page_is(tmp_path):
    # The flags are about the whole page and go with the call that begins it, wherever `find` lands (Aura's review).
    menu = "# Index\n\n" + "\n".join(f"- [Page number {n} of the index](/p/{n})" for n in range(40)) + "\n\nInstall here."
    web = one(tmp_path, Page("https://docs.python.org/3/x", "Index", menu))
    text = web.read("read_page", "https://docs.python.org/3/x", find="Install here")
    assert "About this page: mostly links." in text and "isn't on this page" not in text


def test_a_page_that_says_to_enable_js_may_need_javascript():
    assert quality("Please enable JS to view this site.") == ["very little text", "may need JavaScript"]


def test_a_page_in_error_and_short_says_both(tmp_path):
    web = one(tmp_path, Page("https://docs.python.org/3/x", "Just a moment...", "Just a moment...", 403))
    text = web.read("read_page", "https://docs.python.org/3/x")
    assert text.index("The site answered 403") < text.index("About this page: very little text, may be a bot check.")


def test_a_plain_crawl_flags_its_pages_too(tmp_path):
    web = one(tmp_path, Page("https://docs.python.org/3/a", "A", ARTICLE), Page("https://docs.python.org/3/b", "B", "Just a moment..."))
    text = web.read("crawl_site", "https://docs.python.org/3/", limit=5)
    a, b = (next(line for line in text.splitlines() if f"/3/{name}" in line) for name in "ab")
    assert "(" not in a.split("— ")[1] and "(very little text, may be a bot check)" in b
