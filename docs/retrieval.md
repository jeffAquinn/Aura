# Retrieval: fewer model calls for vault searches (2026-11-28)

Approved by the user on 2026-11-28. Aura commented on the draft, and items 1 and 2 include its
suggestions. Item 4 waits for Aura's ruling on F1/F2 (`Aura/docs/specs/plans-check-findings.md`).

## Why

On the user's vault (813 MB, 255 files) the search code takes 11 to 48 ms, and `search_knowledge`
under 1 ms. The time a plan step takes goes to model calls: at least two per step, and each one
sends the whole conversation again. Today's baseline from the audit log, for plan `p-f1956580` on
gemma4:26b: 106 s from the plan's approval to the search starting, then 91 s from the search to the
step being recorded done. A search that misses costs whole extra rounds. "tides oceanography" missed
`Knowledge/tides.md`: the old search matched only lines, and the note doesn't contain
"oceanography" at all.

## Outcome

A plan step that finds vault material finishes in fewer model calls. A search with several words
finds the right file on the first try.

## Scope

1. **`search_vault` matches within a whole file.** A file matches when its text or its name holds
   any of the query's words, anywhere, not only on one line. (As built: the first design kept the
   phrase as a gate, so one file holding the phrase hid every other match, `tides.md` included. The
   phrase is now a ranking, not a gate.)
2. **Results are grouped and ranked by file.** Files holding more of the query's words come first;
   among those, the exact phrase, then a name match, then more hits. Each file shows its path, how
   it matched (`name`, `phrase`, `all words`, `1 of 2 words`), its hit count and its first line
   (usually the title). Below that come the matching lines, with one line of context either side.
   A short file (up to 1,500 characters) among the first three is shown in full and says so, so the
   model needn't call `read_file` for it. `limit` caps the lines shown (at most 100, each cut to 200
   characters); the files left out are named.
3. **`search_knowledge` also matches file names.** A file whose name contains a query word ranks
   higher (it counts as ten mentions). A file must still mention a word to be found. The
   `[Source: …]` citation format stays exactly as it is.
4. **Steps finish from their tool's result (waits for Aura).** A plan's tool step would be recorded
   done from its tool's result, which saves the `finish_step` call. This depends on Aura's F1/F2
   rulings: how a result is matched to its step's target. It gets its own ticket and isn't built yet.

## Non-goals

CapabilitySelection, the tool descriptions sent to the model, the effort setting and prompt size
don't change. F4 (`read_file` hidden by tool selection) gets its own diagnosis.

## Constraints

- Every path still goes through `Vault.resolve`.
- The skip rules stay the same: build output, dot-files, links, binary files, files over 2 MB.
- No index and no background service: the scan stays.
- Read-only tools still raise no card. The approval cards, Deny by default, and R1 don't change.

## Acceptance

- Unit tests for items 1 to 3. The existing search and citation tests still pass.
- A timed real-app rerun of the same tides and moon-phase plans on gemma4:26b, before and after:
  for each step, the number of model calls (counted from the conversation) and the time (from the
  audit log).

## Knowledge search reads whole files (2026-12-15)

Asked by the user for the best-practices shelf (`Aura/docs/specs/best-practices-plan.md`). The Free Programming Books lists in `Knowledge/Best_Practices/Library/` run to 203 KB. `search_knowledge` read only the first 128 KB of a file, so the languages after Perl were never found.

- **Depth.** Each file is read to 16 MB, at most 512 MB in one search, across at most 20,000 files. Past a limit the search stops and says so. A file is read from its start, never whole into memory. Measured on this Mac: 50 to 65 ms on today's library (1.6 MB); one 16 MB file in 0.2 to 1 s; a search that reads the full 512 MB, with a match in every file, in about 7 s. What reaches the model stays bounded: at most 20 files, each with one 400-character passage, and up to two more for the first three files, all within 2,048 estimated tokens (an eighth of the smallest working window, 16,384). Files past that are named, not shown. The estimate counts a quarter token for each ASCII character and one for any other, since CJK runs near one token a character. A search ends itself after 3 s, the folder walk and the reading of a large file included (each folder is listed as it is reached, and every pass made once per query word checks the clock first: the quick test over a file, the counting and the whole-word test over a section). Snippets are built after the search, so one built past the deadline (the clock is checked before each word's search of a line) stops looking and shows its section from the best line found before it, without marking the search stopped. well inside the 30 s Stop waits for a step to end. Only a search that left something unread says it stopped; one stopped before any match says so, and isn't read as "no match" by the loop breaker (`middleware._no_progress`). The query an answer repeats is cut at 200 characters, and the budget is measured on the whole answer; a path is cut only as a last resort, when it alone is over the budget, and the answer says so; the stop line and the left-out files are never cut. A heading made only of in-page links ("## [Rust](#rust)") with nothing under it is a contents entry and names nothing; with content under it, it is a real section.
- **Sections.** A file is cut at its Markdown headings (not inside fenced code). Lines whose links all point inside the page, a table of contents, are never matched or shown. The passage shown is the section that matched, under its heading, from its line holding the most query words; the exact phrase decides a tie between lines. Passages are built only for the files shown, and positions are taken from the original text, not its case-folded copy.
- **Words.** A query word matches at the start of a word: "tide" finds "tides", "rust" doesn't find "trust". Common words ("how", "to", "use"…) are left out unless the query has nothing else.
- **Ranking.** On the Slime Mold principle of `intent_routing.rank`: fixed tiers of evidence, the most decisive first, then a stable tie-break by path, and each result states how it matched. The tiers:
  1. how many of the query's words its best section holds, so a coherent passage beats words scattered across sections;
  2. how many the whole file holds;
  3. whether a heading or the file's name names them;
  4. whole words over word starts ("rust" over "rusty");
  5. the exact phrase, in a section (never from a table of contents);
  6. the best section's strength: matches over the square root of its length, so a long list that only mentions a word doesn't beat a focused note, and a thorough list still beats a thin one.

  A heading with nothing under it names the file and isn't shown as its passage. Extra passages come only from sections in the best one's tier.
- **Unchanged.** The `[Source: …]` citation format, the folders searched, no index and no background service. The privacy check for Create runs on the whole text read, before anything about the file is shown, so personal data past the old 128 KB now hides a file too.
- **Aura's review (2026-12-15).** Her conditions added the time and token budgets, tiers 1 and 4, and tests for each.

Tests: `tests/test_knowledge_search.py`.
