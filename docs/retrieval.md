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
