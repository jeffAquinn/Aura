"""Choosing which pages of a site to read for a goal, and saying how good a read page is (T1, T3).

Pure functions: nothing here reads the web. The pages and addresses are made up for these tests."""

from __future__ import annotations

import time

from aura.tools.web_rank import in_order, near_duplicates, quality, rank, ranked

START = "https://docs.example.dev/guide/"
SITE = [
    "https://docs.example.dev/guide/",
    "https://docs.example.dev/guide/install",
    "https://docs.example.dev/guide/quickstart",
    "https://docs.example.dev/guide/errors/handling-timeouts",
    "https://docs.example.dev/guide/errors/",
    "https://docs.example.dev/guide/reference/retry-policy",
    "https://docs.example.dev/guide/changelog",
    "https://docs.example.dev/guide/login",
    "https://docs.example.dev/guide/tags/python",
    "https://docs.example.dev/guide/logo.png",
    "https://docs.example.dev/blog/handling-errors-well",  # not under the start address
    "https://other.example.org/guide/errors",  # another site
    "http://docs.example.dev/guide/errors/insecure",  # not https
]


# --- T1: ranking


def test_rank_puts_the_pages_about_the_goal_first():
    ranked = rank("how do I handle timeout errors", SITE, START, 4)
    assert ranked[0] == START  # the address asked for is always read
    assert ranked[1] == "https://docs.example.dev/guide/errors/handling-timeouts"
    assert "https://docs.example.dev/guide/errors/" in ranked
    assert len(ranked) == 4


def test_rank_matches_word_endings():
    assert rank("retries", SITE, START, 2)[1] == "https://docs.example.dev/guide/reference/retry-policy"
    assert rank("installing", SITE, START, 2)[1] == "https://docs.example.dev/guide/install"


def test_rank_keeps_to_the_start_address_and_its_site():
    ranked = rank("errors", SITE, START, 50)
    assert all(link.startswith(START) for link in ranked)
    assert "https://docs.example.dev/blog/handling-errors-well" not in ranked
    assert not any(link.startswith(("http://", "https://other.")) for link in ranked)


def test_rank_leaves_out_noise_and_files():
    chosen = rank("python guide", SITE, START, 50)
    for noise in ("login", "tags/python", "logo.png"):
        assert not any(link.endswith(noise) for link in chosen), noise
    named = rank("python login tags logo", SITE, START, 50)  # a goal that names one keeps it; a picture never
    assert any(link.endswith("login") for link in named) and not any(link.endswith("logo.png") for link in named)


def test_rank_drops_repeats_of_one_page():
    links = [START, "https://docs.example.dev/guide/install", "https://docs.example.dev/guide/install/",
             "https://docs.example.dev/guide/install#macos", "https://DOCS.example.dev/guide/install"]
    assert rank("install", links, START, 50) == [START, "https://docs.example.dev/guide/install"]


def test_rank_without_a_usable_goal_keeps_the_sites_own_order():
    kept = [link for link in SITE[:7]]
    for goal in ("", "   ", "the and of", "???"):
        assert rank(goal, SITE, START, 50) == kept, goal


def test_rank_prefers_the_shallower_page_on_a_tie_and_is_bounded():
    links = [START, "https://docs.example.dev/guide/a/b/c/errors", "https://docs.example.dev/guide/errors"]
    assert rank("errors", links, START, 50)[1] == "https://docs.example.dev/guide/errors"
    assert rank("errors", SITE, START, 0) == []
    assert rank("errors", SITE, START, -3) == []
    assert len(rank("errors", [f"{START}errors/{n}" for n in range(900)], START, 10_000)) <= 50


def test_rank_takes_bad_input_without_raising():
    assert rank("errors", ["not a url", "", "https://", 7, None, START], START, 5) == [START]  # type: ignore[list-item]
    assert rank("errors", SITE, "not a url", 5) == []
    assert rank("x" * 100_000, SITE, START, 3)[0] == START


def test_rank_leaves_out_what_the_reader_would_refuse():
    """One odd entry in a site's map must not fail the whole read (security review, 2026-12-27)."""
    odd = ["https://docs.example.dev:8443/guide/errors", "https://user@docs.example.dev/guide/errors",
           "https://docs.example.dev/guide/err\u202eors", "https://docs.example.dev@evil.example/guide/errors",
           "https://127.0.0.1/guide/errors", "-o /tmp/errors", "--browser always"]
    assert rank("errors", [*odd, "https://docs.example.dev/guide/errors"], START, 50) == [
        START, "https://docs.example.dev/guide/errors"]
    assert rank("errors", SITE, "https://user@docs.example.dev/guide/", 5) == []  # a start the reader would refuse


def test_rank_start_address_without_a_closing_slash_means_its_folder():
    ranked = rank("errors", SITE, "https://docs.example.dev/guide/quickstart", 50)
    assert ranked[0] == "https://docs.example.dev/guide/quickstart"
    assert "https://docs.example.dev/guide/errors/" in ranked


def test_rank_a_section_address_without_a_closing_slash_stays_in_that_section():
    """Code review, 2026-12-27: "/3" took in the whole site, so a goal read reached other sections."""
    links = ["https://d.example/2/errors", "https://d.example/3/errors", "https://d.example/3/library/errors"]
    assert rank("errors", links, "https://d.example/3", 10) == ["https://d.example/3", "https://d.example/3/errors",
                                                               "https://d.example/3/library/errors"]
    page = rank("errors", [*links, "https://d.example/3/intro.html"], "https://d.example/3/intro.html", 10)
    assert "https://d.example/2/errors" not in page and "https://d.example/3/errors" in page  # a page: its folder


def test_ranked_says_when_nothing_matched_and_then_keeps_the_sites_order():
    g = "https://d.example/g/"
    links = [g, g + "a/b/c", g + "x", g + "y/z"]
    assert ranked("kubernetes", links, g, 10) == ([g, g + "a/b/c", g + "x", g + "y/z"], 0)  # not shallowest first
    chosen, matched = ranked("errors", [*links, g + "deep/down/errors"], g, 10)
    assert matched == 1 and chosen[:2] == [g, g + "deep/down/errors"] and chosen[2:] == [g + "a/b/c", g + "x", g + "y/z"]
    assert ranked("errors", links, "not a url", 10) == ([], 0)


def test_rank_keeps_a_page_the_goal_names_and_pages_that_only_look_like_files():
    g = "https://d.example/g/"
    links = [g + "search/query-syntax", g + "api/print", g + "next.js", g + "intro", g + "login", g + "data.json"]
    assert rank("search api", links, g, 10)[:3] == [g, g + "search/query-syntax", g + "api/print"] or \
        set(rank("search api", links, g, 10)) >= {g + "search/query-syntax", g + "next.js", g + "data.json"}
    found = rank("how do I search and print", links, g, 10)
    assert g + "search/query-syntax" in found and g + "api/print" in found and g + "login" not in found
    assert g + "next.js" in rank("next", links, g, 10) and g + "login" in rank("login help", links, g, 10)


def test_in_order_puts_pages_back_in_the_order_asked_for():
    chosen = ["https://d.example/g/", "https://d.example/g/best", "https://d.example/g/second"]
    back = ["https://d.example/g/second/", "https://d.example/g/other", "https://d.example/g/best#top", "https://d.example/g"]
    assert [back[i] for i in in_order(chosen, back)] == [back[3], back[2], back[0], back[1]]
    assert in_order(chosen, []) == []


# --- T3: quality


ARTICLE = "# Handling timeouts\n\n" + "A timeout means the other side did not answer in time. " * 12


def test_quality_of_a_good_page_has_no_flags():
    assert quality(ARTICLE) == []


def test_quality_flags_very_little_text():
    assert quality("# Title\n\nShort.") == ["very little text"]
    assert quality("") == ["very little text"]


def test_quality_flags_a_page_that_is_mostly_links():
    menu = "\n".join(f"- [Section number {n}](/guide/section-{n})" for n in range(40))
    assert quality(menu) == ["mostly links"]
    assert quality(ARTICLE + "\n[One link](/a)") == []


def test_quality_flags_a_page_that_needs_javascript():
    assert quality("You need to enable JavaScript to run this app.") == ["very little text", "may need JavaScript"]
    assert quality(ARTICLE + " JavaScript is a language.") == []


def test_quality_is_quick_on_a_page_written_to_slow_it_down():
    """Code review, 2026-12-27: a page of "[" with no "]" took minutes, with the server waiting on it."""
    for page in ("[" * 2_000_000, "[a](" * 500_000, "[" + "x" * 2_000_000, ("[" * 299 + "]") * 5_000):
        began = time.monotonic()
        quality(page)
        near_duplicates([page, page])
        assert time.monotonic() - began < 2.0, page[:12]


def test_quality_a_long_page_that_holds_a_short_one_is_no_copy():
    """Code review, 2026-12-27: every article was dropped as a copy of a seven-word header page."""
    shell = "Skip to main content Docs API Blog"
    timeouts = shell + " " + "A timeout means the other side did not answer in time, so the caller gives up. " * 20
    logging = shell + " " + "Logging sends each record to its handlers, which write it where it is wanted. " * 20
    assert near_duplicates([shell, timeouts, logging]) == set()
    assert near_duplicates([timeouts, shell, timeouts + " Printed."]) == {2}


def test_quality_takes_bad_input_without_raising():
    assert quality(None) == ["very little text"]  # type: ignore[arg-type]
    assert quality("word " * 400_000) == []


def test_quality_near_duplicates_are_the_later_copies():
    article = "# Handling timeouts\n\n" + " ".join(f"Step {n}: the caller waits {n} seconds and then gives up." for n in range(40))
    other = "# Retry policy\n\n" + " ".join(f"Try {n}: wait {n * 2} seconds longer after that failure." for n in range(40))
    pages = [article, other, article + "\n\nPrinted from the guide.", "  " + article.upper(), ""]
    assert near_duplicates(pages) == {2, 3}
    assert near_duplicates([]) == set()
    assert near_duplicates(["", ""]) == set()  # two empty pages are flagged as empty, not as copies
