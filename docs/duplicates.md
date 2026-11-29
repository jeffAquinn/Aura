# Duplicates: look before writing, and an audit (2026-11-28)

Approved by the user on 2026-11-28, with item 5 added at their request. Items 1 and 5 change the
approval flow, so they need a security review and Aura's review before the tag.

## Why

On 2026-11-28 Aura made a folder `_ scratch/` next to the vault's `_scratch/`, and a plan rewrote
`Knowledge/tides.md` from scratch even though its own search step had found the note. A read-only scan
of the vault (256 files, 1 second) found:

- one pair of near-identical folder names: `_scratch` and `_ scratch`
- three exact duplicate files: the `pdf_text` example and its installed copy
- 17 pairs of similar text, all from shared templates: the model `benchmarks.md` files (83%) and the
  plan copies (90%)

Finding duplicates is cheap. Deciding which ones are redundant needs judgement, so Aura shows what
exists and the user decides.

## Terms

- **duplicate**: a file with the same content as another
- **similar**: a sibling whose name differs only in spaces, letter case, `-` or `_`; the same
  normalised name elsewhere in the vault; or 50% or more shared text (five-word runs)
- **clutter** (unchanged): build output, caches, stale `_scratch` files, which `tidy_vault` moves
  to the Trash. Duplicates are never clutter: `tidy_vault` still refuses the user's own work.

## Scope

1. **The check before writing.** It runs for `write_file` on a new file and for `create_folder`.
   It looks for similar files and folders:
   - a sibling with a near-identical name
   - the same normalised name anywhere in the vault (common names such as README, index, LICENSE
     and `skill.toml` are exempt)
   - 50% or more shared text with a file in the same folder or one of the top `search_vault` hits

   On a match the tool returns before any card, for example: "Similar existing: `Knowledge/tides.md`
   (80% same text). Update it (read_file, then write_file with overwrite=true), or call again with
   new_file=true if a separate file is intended." With `new_file=true` the card still appears, Deny
   by default, and names the similar file. The check skips `_scratch/Plans`, build output, links,
   binary files and files over 2 MB.
2. **Replacing a file says so.** An overwrite card shows how much of the current text the new
   version keeps ("keeps 35% of the current text"). The tool result says "Replaced …", and a plan
   step's summary reports a replacement (F3(b) in `plans-check-findings.md`).
3. **The planning cue.** When a search step finds an existing note on the goal, the plan reads it
   and updates it rather than drafting from scratch. This is wording in `make_plan`'s guidance and
   the progress text. Enforcing it waits for F1, which gives steps a target.
4. **`find_duplicates`, a read-only audit.** It sits next to `find_clutter` and lists three kinds
   of finding: exact duplicates, near-identical names and similar text. Files that share a template
   are grouped and marked "likely intended".
5. **Choosing duplicates to delete.** After `find_duplicates`, Aura can offer
   `remove_duplicates(paths)`. Its card lists every duplicate found, each with a checkbox, and none
   is selected at first. The user ticks any or all of them, then approves or denies. Deny, the
   default, removes nothing.
   - Only the ticked paths move, and they go to the macOS Trash, where they can be recovered.
   - A path is moved only if `find_duplicates` listed it and another copy stays in the vault. If
     the ticked paths include every copy of a file, none of that group moves, and the result says
     why: the tool never chooses which copy to keep.
   - Before moving a path, the tool checks that it still matches what the card showed (its
     SHA-256); a changed file is left alone.
   - Slack and Discord can't show checkboxes. There, the card lists the paths and says to choose
     them in the Mac app.
   - A near-identical folder (such as `_ scratch` beside `_scratch`) is listed with a suggestion,
     such as moving its files into `_scratch/`, but it isn't offered for removal: its files have no
     copy. Aura has no move tool, so for now the user moves them.

## Non-goals

- Duplicate code in vault projects (layer 4: a Workshop skill for Aura to build).
- Any automatic merge or removal.
- `tidy_vault`'s rules.
- An index.

## Constraints

- Every path goes through `Vault.resolve`.
- A refusal never grants anything. `new_file=true` never skips the card, which defaults to Deny.
- A removal moves files to the Trash and never deletes outright. It is recorded in the audit log.
- The check stays local and takes well under 100 ms on the user's vault.

## Acceptance

The user chose a real-app rerun:

- Asked for the tides note again, Aura updates `Knowledge/tides.md` with one card, and the card
  shows how much text it keeps.
- Asked to write `_ scratch/x.md`, Aura is told that `_scratch/` exists, and uses it.
- `find_duplicates` on the vault lists `_scratch`/`_ scratch` and the `pdf_text` copies, and groups
  the `benchmarks.md` files as a template.
- With a copy of a note made for the test (for example `Knowledge/tides copy.md`), the
  `remove_duplicates` card lists the copy and the original, neither ticked. Ticking only the copy
  and approving moves that one file to the Trash, and nothing else. Ticking both moves neither, and
  the result says why. Deny moves nothing.

Unit tests cover each match kind, the refusal text, `new_file=true`, the skipped folders, the
audit's grouping, the last-copy and changed-file rules, and the per-item selection.
