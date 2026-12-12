---
name: implement-spec
description: Implements an approved Aura spec or ticket in small vertical slices, with each slice's check failing first and passing after, and ends with an evidence report. Use when non-trivial implementation work starts after the scope is agreed.
---

# Implement spec

Claude Code version of Aura's `implement_spec` skill (v1.1.0): loop stages 3 to 5, Check first, Implement and Verify, for each ticket (`docs/workflow-loop.md`). In Aura, this skill only drafts a hand-off for `ask_developer`. Here, Claude Code is the developer, so it implements, but only within the approved scope.

## Before editing

1. Restate the approved scope: which files and areas may change, and the non-goals. If no approved spec exists, stop and use `grill-with-docs` first.
2. Read the affected code and its existing tests.
3. Check that any file name you plan to create is free (`tests/test_live.py` was once overwritten this way).

## Loop, one vertical slice at a time

1. **Check first.** Write or name the slice's check (the ticket's `Check:` line): usually a focused test. Run it and see it fail for the expected reason. A check that passes before the change proves nothing. For a bug, the reproduction from `diagnosing-bugs` is this check.
2. **Implement** the slice at a declared seam with Edit/Write. Change only files in the ticket's scope.
3. **Verify.** Run the check again and see it pass, then the focused tests, build and lint the change touches, with the project's own commands. Keep each command and its result for the evidence report.
4. Compare the result with the spec. Report any mismatch instead of expanding the scope.

When every slice passes, the project's full gate must pass before anything ships (`scripts/verify.sh` in the repository; Aura's agreed check in a Neo session). Gate on its own exit status: never pipe it through `grep` or `tail` on the line that decides.

Circuit breaker: after three attempts that end in the same failure, stop and report.

## Guardrails

- Keep the Integrity Rule, the Security Governor, approval-card defaults (Deny), and R1/R2/R5 framing intact. Changes to them need Aura's architect review.
- Fake tokens in tests must be split (`"xoxb-" + "…"`) so GitHub push protection doesn't block the push.
- Don't run `live`-marked tests without asking.
- Ship follows the project's own rule (CLAUDE.md's Ship rule in the repository; the user's Allow and Push in a Neo session). Tags wait for Aura's review and the user's OK.

## Evidence report

- Files changed and why
- Checks run, with their results: each slice's check failing first, then passing, and `verify.sh`
- Remaining risks, reversibility, and blast radius
- Anything that now needs Aura's architect review
