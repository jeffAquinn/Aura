---
name: release-notes
description: Draft a commit subject, body and changelog line from the reviewed diff, with each file's added and removed lines. Without reviewer verdicts and check evidence the draft is marked as one and claims nothing about verification. Use at Ship, once Verify and Review have passed.
---

# Release notes

Claude Code version of Aura's `release_notes` skill (v1.1.0): loop stage 7, Ship (`docs/workflow-loop.md`). It drafts text only. It never commits or pushes, and it adds no attribution lines.

## Inputs

The diff that passed Verify and Review, a title saying what the change does, the reviewers' verdicts if there are any, and the output of the agreed check that passed. A title over 300 characters or a diff over 64,000 isn't drafted from. Nor is a diff that names a file by an absolute path, a path with `..` or a backslash in it, or a path not in its plain form (`./a`, `a//b`, a trailing slash): say the diff holds an unsafe or non-canonical path and stop.

## Steps

1. **Subject.** The title on one line: first letter capital, no full stop, in the imperative ("Fix", not "Fixed" or "Fixes"). 72 characters at most: cut a longer one at a whole clause, else at whole words.
2. **Body.** One line per area, listing each changed file with its counts: `path (+added −removed)`. The areas, by the first that fits: Docs (`docs/` or any `.md`), App (`app/`), Skills (`skills/`), Scripts (`scripts/`), Code (`src/`), Other. Test files (under `test/`, `tests/` or `Tests/`; `test_….py`, `…_test.py`, `…Test.swift`, `…Tests.swift`) go on a line of their own, last.
3. **Status line.** Say only what the evidence supports:
   - with every verdict PASS and check evidence supplied: `Reviewed: <name> PASS, …` and `Verified: <first line of the check's output, 200 characters at most>`;
   - otherwise: `Draft: not reviewed. Confirm the verdicts and the check before using these notes.`
4. **Warnings.** A verdict that isn't PASS ("Not ready to ship: …"), no verdicts, no check evidence, a subject that isn't imperative.
5. **Changelog.** One line: `- <subject> (<n> files, +<added> −<removed>)`.

## Output

```
# Release notes
<subject>

- <Area>: path (+a −r), path (+a −r)
- Tests: path (+a −r)

Reviewed: … / Draft: not reviewed. …
Verified: …

## Changelog
- <subject> (<n> files, +<a> −<r>)
```

In this repository the commit itself follows CLAUDE.md's Ship rule: `scripts/verify.sh` exits 0 first, and the commit is made by path.
