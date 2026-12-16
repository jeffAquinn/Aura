"""Knowledge search reads whole files, shows the section that matches and ranks fairly
(the user, 2026-12-15: best-practices shelf; ranking on the Slime Mold principle of intent_routing:
fixed tiers of evidence, a stable tie-break, and the reason each result ranks where it does)."""

from __future__ import annotations

import os

import pytest

import aura.tools.vault as V
from aura.audit import AuditLog
from aura.tools.vault import Vault


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "vault"
    (root / "Knowledge").mkdir(parents=True)
    return Vault(root, AuditLog(tmp_path / "audit.jsonl")), root / "Knowledge"


def entries(result: str) -> list[str]:
    """The cited paths, in the order the search ranked them."""
    return [line.split("]")[0].removeprefix("- [Source: ") for line in result.splitlines() if line.startswith("- [Source:")]


def test_a_section_past_the_old_128_kb_limit_is_found(library):
    vault, kb = library
    filler = "".join(f"### Lang{i}\n* [Book {i}](https://example.org/{i}) - Author\n" for i in range(3000))
    assert len(filler.encode()) > 128_000
    (kb / "langs.md").write_text(filler + "### Rust\n* [The Rust Programming Language](https://doc.rust-lang.org/book/) - Klabnik\n")

    result = vault.search_knowledge("rust")

    assert "[Source: Knowledge/langs.md]" in result
    assert "The Rust Programming Language" in result


def test_the_snippet_is_the_matching_section_not_the_table_of_contents(library):
    vault, kb = library
    contents = "## Index\n" + "".join(f"* [{n}](#{n.lower()})\n" for n in ("Python", "Ruby", "Rust", "Scala"))
    (kb / "langs.md").write_text(contents + "\n### Python\n* [Think Python](https://example.org/tp)\n"
                                 "\n### Rust\n* [Rust by Example](https://example.org/rbe)\n")

    result = vault.search_knowledge("rust")

    assert "### Rust" in result and "Rust by Example" in result
    assert "(#rust)" not in result  # the contents line is never the snippet


def test_a_note_titled_for_the_query_outranks_a_long_list_that_only_mentions_it(library):
    vault, kb = library
    (kb / "list.md").write_text("".join(f"* Rust crate {i}, rust tooling, rust again\n" for i in range(40)))
    (kb / "notes.md").write_text("# Rust\nOwnership: one owner, many borrows.")

    assert entries(vault.search_knowledge("rust"))[:2] == ["Knowledge/notes.md", "Knowledge/list.md"]


def test_a_file_holding_more_of_the_query_ranks_first_and_says_why(library):
    vault, kb = library
    (kb / "a.md").write_text("Rust rust rust rust rust rust rust.")
    (kb / "b.md").write_text("Rust ownership explained.")

    result = vault.search_knowledge("rust ownership")

    assert entries(result) == ["Knowledge/b.md", "Knowledge/a.md"]
    assert "all words" in result.splitlines()[1] and "1 of 2 words" in result


def test_words_match_at_the_start_of_a_word_only(library):
    vault, kb = library
    (kb / "trust.md").write_text("Building trust with your team.")
    (kb / "tides.md").write_text("Tides rise twice a day.")

    assert "No Knowledge sources matched" in vault.search_knowledge("rust")
    assert entries(vault.search_knowledge("tide")) == ["Knowledge/tides.md"]  # "tide" starts "tides"


def test_common_words_dont_decide_the_ranking(library):
    vault, kb = library
    (kb / "howto.md").write_text("How to use the tools in the shop, and how to use them well.")
    (kb / "rust.md").write_text("Rust error handling with Result.")

    assert entries(vault.search_knowledge("how to use rust")) == ["Knowledge/rust.md"]


def test_the_top_files_show_up_to_three_matching_sections(library):
    vault, kb = library
    (kb / "langs.md").write_text("### Rust\n* [Rust Book](https://x.org/1)\n\n### Go\n* [Go Book](https://x.org/2)\n"
                                 "\n### Rust tools\n* [Cargo Guide](https://x.org/3)\n")

    result = vault.search_knowledge("rust")

    assert "Rust Book" in result and "Cargo Guide" in result and "Go Book" not in result


def test_reading_stops_at_the_per_file_cap_and_the_search_budget(library, monkeypatch):
    vault, kb = library
    (kb / "a.md").write_text("x " * 600 + "needle")  # the word sits past a 1 KB cap
    (kb / "b.md").write_text("needle here")
    monkeypatch.setattr(V, "KNOWLEDGE_READ_BYTES", 1_000)
    assert entries(vault.search_knowledge("needle")) == ["Knowledge/b.md"]

    monkeypatch.setattr(V, "KNOWLEDGE_READ_BYTES", 16 * 2**20)
    monkeypatch.setattr(V, "KNOWLEDGE_SEARCH_BYTES", 1_000)  # a.md alone uses the whole budget
    result = vault.search_knowledge("needle")
    assert "[search stopped after reading" in result


def test_a_large_file_is_never_read_whole_into_memory(library, monkeypatch):
    vault, kb = library
    (kb / "big.md").write_text("needle " + "y" * 5_000)
    monkeypatch.setattr(V, "KNOWLEDGE_READ_BYTES", 100)
    monkeypatch.setattr(type(kb), "read_bytes", lambda self: pytest.fail("read_bytes reads the whole file"))
    assert "Knowledge/big.md" in vault.search_knowledge("needle")


def test_the_limits_are_the_users_choice():
    assert V.KNOWLEDGE_READ_BYTES == 16 * 2**20
    assert V.KNOWLEDGE_SEARCH_BYTES == 512 * 2**20
    assert V.KNOWLEDGE_FILE_LIMIT == 20_000


def test_a_snippet_starts_near_its_first_whole_word_match_under_its_heading(library):
    vault, kb = library
    (kb / "team.md").write_text("## Practices\n" + "Trust the process. " * 20 + "Then use Rust for the parser.")

    result = vault.search_knowledge("rust")

    assert "## Practices … " in result and "Rust for the parser" in result


def test_the_snippet_starts_at_the_line_holding_the_most_query_words(library):
    vault, kb = library
    books = "".join(f"* [Python Book {i}](https://x.org/{i})\n" for i in range(30))
    (kb / "langs.md").write_text("### Python\n" + books + "* [Think Python](https://greenteapress.com/thinkpython)\n")

    result = vault.search_knowledge("think python")

    assert "### Python … * [Think Python]" in result


def test_a_thorough_list_outranks_a_thin_one_on_the_same_heading(library):
    vault, kb = library
    (kb / "thin.md").write_text("### Python\n* [Python Book](https://x.org/1)\n")
    (kb / "thorough.md").write_text("### Python\n" + "".join(f"* [Python Guide {i}](https://x.org/{i}) - Python\n" for i in range(80)))

    assert entries(vault.search_knowledge("python"))[:2] == ["Knowledge/thorough.md", "Knowledge/thin.md"]


def test_extra_sections_are_shown_only_when_as_strong_as_the_best(library):
    vault, kb = library
    (kb / "langs.md").write_text("### Python\n* [Think Python](https://x.org/1)\n\n### Java\n* [Thinking in Java](https://x.org/2)\n")

    assert "Thinking in Java" not in vault.search_knowledge("think python")


def test_a_title_with_nothing_under_it_names_the_file_but_the_snippet_is_a_passage(library):
    vault, kb = library
    (kb / "notes.md").write_text("# Database Design\n\n## Keys\nGive every table a primary key; design the schema first.\n")

    result = vault.search_knowledge("database design")

    assert "## Keys … " in result or "## Keys Give every table" in result
    assert "title" in result.splitlines()[1]


def test_an_extra_section_under_another_heading_isnt_shown_when_the_best_is_titled(library):
    vault, kb = library
    (kb / "langs.md").write_text("### Rust\n* [Rust Book](https://x.org/1)\n\n### Java\n* [XML and Java](https://x.org/2) - Elliotte Rusty Harold\n")

    assert "Rusty" not in vault.search_knowledge("rust")


def test_a_snippet_finds_its_match_in_text_that_folds_longer(library):
    vault, kb = library
    (kb / "de.md").write_text("## Notizen\n" + "ß" * 300 + " Rust ist schnell.")  # each "ß" folds to "ss"

    assert "Rust ist schnell" in vault.search_knowledge("rust")


def test_a_phrase_in_a_table_of_contents_doesnt_lift_a_file(library):
    vault, kb = library
    (kb / "a.md").write_text("* [Rust error handling](#rust-error-handling)\n\n## Notes\nRust: error values, careful handling.\n")
    (kb / "b.md").write_text("## Notes\nRust error handling with Result.\n")

    result = vault.search_knowledge("rust error handling")

    assert entries(result) == ["Knowledge/b.md", "Knowledge/a.md"]
    assert "phrase" not in result.splitlines()[2]


def test_only_the_files_shown_get_a_snippet(library, monkeypatch):
    vault, kb = library
    for i in range(30):
        (kb / f"n{i:02}.md").write_text(f"## Rust {i}\nRust note {i}.")
    made = []
    real = V._KnowledgeSection.snippet
    monkeypatch.setattr(V._KnowledgeSection, "snippet", lambda self, *a: made.append(1) or real(self, *a))

    vault.search_knowledge("rust", limit=2)

    assert len(made) <= 2 * V.KNOWLEDGE_SECTIONS


# --- Aura's review (2026-12-15): her conditions, each a regression test ---

def test_rust_outranks_rusty(library):
    vault, kb = library
    # "Rusty" sits in the shorter section (the stronger one by length) and first by path: only the
    # whole-word tier puts "Rust" first.
    (kb / "a-java.md").write_text("## Java\nRusty Harold.\n")
    (kb / "b-langs.md").write_text("## Systems\n* Programming Rust, a practical guide - Jim Blandy and Jason Orendorff\n")

    result = vault.search_knowledge("rust")

    assert entries(result) == ["Knowledge/b-langs.md", "Knowledge/a-java.md"]
    assert "word starts only" in result.splitlines()[2]


def test_a_coherent_passage_outranks_words_scattered_across_sections(library):
    vault, kb = library
    (kb / "a-scattered.md").write_text("## Rust\nRust Rust Rust Rust.\n\n## Memory\nOwnership ownership ownership.\n")
    (kb / "b-coherent.md").write_text("## Notes\nIn Rust, ownership decides who frees memory.\n")

    assert entries(vault.search_knowledge("rust ownership")) == ["Knowledge/b-coherent.md", "Knowledge/a-scattered.md"]


def test_a_file_matching_only_in_its_table_of_contents_isnt_found(library):
    vault, kb = library
    (kb / "contents.md").write_text("* [Rust](#rust)\n* [Go](#go)\n\n## Go\n* [Go Book](https://x.org/go)\n")

    assert "No Knowledge sources matched" in vault.search_knowledge("rust")


def test_neo_never_sees_a_file_whose_personal_data_sits_past_the_old_128_kb(library):
    from aura.audit import asked_by_actor
    vault, kb = library
    # Made up: passes Luhn, as in test_neo_personal_data.py. Built from parts, so this file (and its
    # review packet) never holds it whole: the privacy filter would keep the packet from Aura's copy.
    card = "4539 5787" + " 6362 1486"
    (kb / "deep.md").write_text("## Tides\nTide tables.\n" + "filler line\n" * 20_000 + f"card {card}\n")
    assert (kb / "deep.md").stat().st_size > 128_000

    with asked_by_actor("neo"):
        hidden = vault.search_knowledge("tide")
    assert "deep.md" not in hidden and card not in hidden and "hit(s)" not in hidden
    assert "Knowledge/deep.md" in vault.search_knowledge("tide")  # the user's own search still finds it


def test_a_search_ends_itself_at_its_time_budget(library, monkeypatch):
    vault, kb = library
    (kb / "a.md").write_text("needle")
    monkeypatch.setattr(V, "KNOWLEDGE_SEARCH_SECONDS", 0.0)

    assert "[search stopped after 0 s: narrow the search]" in vault.search_knowledge("needle")
    assert not vault.search_knowledge("needle").startswith("No Knowledge sources matched")


def test_the_answer_stays_within_its_token_budget_even_in_wide_scripts(library):
    vault, kb = library
    for i in range(20):
        (kb / f"zh{i:02}.md").write_text("## Rust\n" + "".join(f"* Rust 语言圣经 第{j}章 所有权与借用\n" for j in range(80)))

    result = vault.search_knowledge("rust", limit=20)

    assert V._estimated_tokens(result) <= V.KNOWLEDGE_RESULT_TOKENS
    assert "more file(s), not shown to keep this answer short" in result
    assert len(entries(result)) >= 2


def test_the_token_budget_is_an_eighth_of_the_smallest_working_window():
    from aura.context_capacity import MIN_WORKING_WINDOW
    assert V.KNOWLEDGE_RESULT_TOKENS * 8 == MIN_WORKING_WINDOW


def test_the_line_naming_left_out_files_counts_against_the_budget(library, monkeypatch):
    vault, kb = library
    for i in range(20):
        (kb / f"python-guide-with-a-long-file-name-{i:02}.md").write_text("## Python\n" + "Python tips. " * 30)
    monkeypatch.setattr(V, "KNOWLEDGE_RESULT_TOKENS", 400)

    result = vault.search_knowledge("python", limit=20)

    assert V._estimated_tokens(result) <= 400 and "more file(s)" in result


# --- the code review of Aura's conditions (2026-12-15) ---

def test_a_long_query_or_wide_passage_never_breaks_the_token_budget(library, monkeypatch):
    vault, kb = library
    (kb / "语言圣经-所有权与借用-深入理解.md").write_text("## Rust\n" + "Rust 所有权与借用 " * 200)
    (kb / "b.md").write_text("## Rust\nRust notes.")
    monkeypatch.setattr(V, "KNOWLEDGE_RESULT_TOKENS", 300)

    result = vault.search_knowledge("rust " + "x" * 3_000)

    assert V._estimated_tokens(result) <= 300
    assert "[Source: Knowledge/语言圣经-所有权与借用-深入理解.md]" in result  # the path is never cut


def test_the_walk_stops_at_the_deadline_instead_of_listing_everything_first(library, monkeypatch):
    vault, kb = library
    for i in range(50):
        (kb / f"d{i:02}").mkdir()
        (kb / f"d{i:02}" / "a.md").write_text("nothing here")
    clock = iter(range(10**6))  # each look at the clock is a second later
    monkeypatch.setattr(V.time, "monotonic", lambda: next(clock))
    listed = []
    real_scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path=".": listed.append(path) or real_scandir(path))

    vault.search_knowledge("needle")

    assert len(listed) < 10  # folders listed: the walk ended near the deadline, not after all 51


def test_a_search_stopped_before_any_match_isnt_read_as_no_match(library, monkeypatch):
    from aura.middleware import _no_progress
    vault, kb = library
    (kb / "a.md").write_text("needle")
    monkeypatch.setattr(V, "KNOWLEDGE_SEARCH_SECONDS", 0.0)

    result = vault.search_knowledge("needle")

    assert "stopped before it found a match" in result
    assert not _no_progress("search_knowledge", result)  # the loop breaker doesn't count it as empty
    monkeypatch.setattr(V, "KNOWLEDGE_SEARCH_SECONDS", 3.0)
    assert _no_progress("search_knowledge", vault.search_knowledge("zebra"))  # a real miss still counts


# --- Aura's round 2 review (2026-12-15) ---

def test_a_walk_that_ends_at_the_deadline_still_says_the_search_stopped(library, monkeypatch):
    from aura.middleware import _no_progress
    vault, kb = library
    for i in range(3):
        (kb / f"d{i}").mkdir()
        (kb / f"d{i}" / "a.md").write_text("nothing here")
    # The deadline is set at 0; every later look at the clock is past it, so the walk ends after the top
    # folder (it holds no files) before the search loop ever sees a file or the clock.
    clock = iter([0.0])
    monkeypatch.setattr(V.time, "monotonic", lambda: next(clock, 100.0))

    result = vault.search_knowledge("needle")

    assert "search stopped after" in result and not _no_progress("search_knowledge", result)


def test_a_large_file_cant_carry_the_search_far_past_its_deadline(library, monkeypatch):
    vault, kb = library
    (kb / "big.md").write_text("".join(f"## Part {i}\nneedle {i}\n" for i in range(20_000)))
    ticks = iter(range(10**7))  # each look at the clock is a millisecond later
    monkeypatch.setattr(V.time, "monotonic", lambda: next(ticks) / 1_000)
    monkeypatch.setattr(V, "KNOWLEDGE_SEARCH_SECONDS", 0.005)
    cut = V._knowledge_sections

    looks = []
    def counted(*args):
        result = cut(*args)
        looks.append(result)
        return result
    monkeypatch.setattr(V, "_knowledge_sections", counted)

    result = vault.search_knowledge("needle")

    assert looks == [None]  # the cut gave up inside the file, at the deadline
    assert "search stopped after" in result


def test_a_contents_heading_names_nothing(library):
    vault, kb = library
    (kb / "toc.md").write_text("## [Rust](#rust)\n\n## Go\n* [Go Book](https://x.org/go)\n")
    (kb / "real.md").write_text("## Rust\nThe Rust book.\n")

    result = vault.search_knowledge("rust")

    assert entries(result) == ["Knowledge/real.md"]
    assert "[Rust](#rust)" not in result


def test_an_answer_whose_path_alone_is_over_the_budget_is_still_cut_to_it(library, monkeypatch):
    vault, kb = library
    deep = kb.joinpath(*["很长的文件夹名称" * 4] * 6)
    deep.mkdir(parents=True)
    (deep / "rust.md").write_text("## Rust\nRust notes.")
    monkeypatch.setattr(V, "KNOWLEDGE_RESULT_TOKENS", 120)

    result = vault.search_knowledge("rust")

    assert V._estimated_tokens(result) <= 120 and "cut to fit" in result


# --- the code review of the round 2 fixes (2026-12-15) ---

def test_many_query_words_over_one_huge_section_stop_at_the_deadline(monkeypatch):
    calls = iter(range(1, 10**6))  # each look at the clock is a second later
    monkeypatch.setattr(V.time, "monotonic", lambda: next(calls))
    patterns = {f"w{i}": V.re.compile(f"(?<!\\w)w{i}") for i in range(40)}

    assert V._knowledge_sections("## One section\n" + "w1 w2 w3\n" * 100, patterns, None, deadline=5) is None


def test_the_last_cut_keeps_the_stop_line():
    stop = "[search stopped after 3 s: narrow the search]"

    result = V._within_budget("- [Source: " + "很长" * 5_000 + "]", [stop])

    assert result.endswith(stop) and "cut to fit" in result
    assert V._estimated_tokens(result) <= V.KNOWLEDGE_RESULT_TOKENS


def test_a_search_that_read_everything_just_past_the_deadline_is_a_real_miss(library, monkeypatch):
    from aura.middleware import _no_progress
    vault, kb = library
    (kb / "a.md").write_text("## Hay\nhaystackneedle\n")  # passes the quick test, matches no word start
    now = [0.0]
    monkeypatch.setattr(V.time, "monotonic", lambda: now[0])
    cut = V._knowledge_sections
    def slow(*args):
        result = cut(*args)
        now[0] = 100.0  # the deadline passes while the last file is read
        return result
    monkeypatch.setattr(V, "_knowledge_sections", slow)

    result = vault.search_knowledge("needle")

    assert result.startswith("No Knowledge sources matched") and _no_progress("search_knowledge", result)


def test_a_self_linked_heading_with_content_under_it_keeps_its_heading(library):
    vault, kb = library
    (kb / "readme.md").write_text("## [Rust](#rust)\n* The Rust Programming Language\n")

    result = vault.search_knowledge("rust")

    assert entries(result) == ["Knowledge/readme.md"]
    assert 'heading "## [Rust](#rust)"' in result


# --- Aura's round 3 review (2026-12-15): the remaining passes check the clock ---

def test_the_deadline_stops_whole_word_scoring_after_counting_succeeds(monkeypatch):
    looks = []
    def clock():
        looks.append(None)
        return len(looks)  # each look at the clock is a second later
    monkeypatch.setattr(V.time, "monotonic", clock)
    patterns = {w: V.re.compile(f"(?<!\\w){w}") for w in ("rust", "error", "handling")}
    # One section: 1 look before its first line, 3 while counting (all pass: 2, 3, 4 < 5), then the
    # first whole-word pass looks at 5 and must give up.
    result = V._knowledge_sections("## Rust\nrust error handling\n", patterns, None, deadline=5)

    assert result is None and len(looks) == 5


def test_the_deadline_stops_the_quick_test(library, monkeypatch):
    from aura.middleware import _no_progress
    vault, kb = library
    (kb / "a.md").write_text("## Notes\nnothing to see\n")
    looks = iter([0.0, 0.0, 0.0])  # the deadline is set, the walk and the loop look; then it has passed
    monkeypatch.setattr(V.time, "monotonic", lambda: next(looks, 100.0))

    result = vault.search_knowledge("alpha beta gamma")

    assert "stopped before it found a match" in result and not _no_progress("search_knowledge", result)


def test_a_snippet_past_the_deadline_stops_looking_and_still_shows_its_section():
    section = V._KnowledgeSection("## Rust", "first line\n" * 1_000 + "rust here", frozenset({"rust"}), True, 1, False, 1)
    patterns = {"rust": V.re.compile(r"(?<!\w)rust")}

    assert section.snippet(patterns, None, deadline=float("-inf")).startswith("## Rust first line")
    assert "rust here" in section.snippet(patterns, None)  # with time left it finds the matching line


def test_snippets_built_past_the_deadline_never_mark_a_finished_search_stopped(library, monkeypatch):
    vault, kb = library
    (kb / "a.md").write_text("## Rust\nrust notes\n")
    now = [0.0]
    monkeypatch.setattr(V.time, "monotonic", lambda: now[0])
    check = V.personal_data.hidden_from_neo
    def slow(*args):
        result = check(*args)
        now[0] = 100.0  # the deadline passes after the only file is read and checked, before its snippet
        return result
    monkeypatch.setattr(V.personal_data, "hidden_from_neo", slow)

    result = vault.search_knowledge("rust")

    assert entries(result) == ["Knowledge/a.md"] and "stopped" not in result


# --- Aura's round 4 review (2026-12-15): a snippet checks the clock before each word ---

def test_a_snippet_expiring_between_two_words_on_one_line_keeps_the_best_line_so_far(monkeypatch):
    looks = []
    def clock():
        looks.append(None)
        return len(looks)  # each look at the clock is a second later
    monkeypatch.setattr(V.time, "monotonic", clock)
    section = V._KnowledgeSection("## Notes", "intro\nrust basics\nrust error handling", frozenset({"rust", "error"}),
                                  False, 3, False, 2)
    patterns = {w: V.re.compile(f"(?<!\\w){w}") for w in ("rust", "error")}
    # Two looks per line: "intro" (1, 2), "rust basics" (3, 4: the best so far), then "rust error
    # handling" looks at 5 for "rust" and at 6, the deadline, before "error".
    result = section.snippet(patterns, None, deadline=6)

    assert len(looks) == 6
    assert result == "## Notes … rust basics rust error handling"  # from the best line before the deadline
    assert section.snippet(patterns, None).startswith("## Notes … rust error handling")  # with time: the better line


def test_a_snippet_expiring_inside_a_line_leaves_the_finished_search_unmarked(library, monkeypatch):
    # Guards what Aura asked to keep (it passes before this round's fix too): the search is done.
    vault, kb = library
    (kb / "a.md").write_text("## Rust\nrust error handling on one long line\n")
    now = [0.0]
    monkeypatch.setattr(V.time, "monotonic", lambda: now[0])
    real = V._KnowledgeSection.snippet
    def snippet(self, patterns, phrase, deadline=None):
        now[0] = deadline - 1  # time left at the line's first word ...
        original = dict(patterns)
        class Late(dict):
            def values(self):
                for i, pattern in enumerate(original.values()):
                    if i == 1:
                        now[0] = deadline + 1  # ... and gone before its second
                    yield pattern
        return real(self, Late(original), phrase, deadline)
    monkeypatch.setattr(V._KnowledgeSection, "snippet", snippet)

    result = vault.search_knowledge("rust error")

    assert entries(result) == ["Knowledge/a.md"] and "stopped" not in result
    assert "## Rust" in result  # the passage is still shown
