---
name: acceptance-check
description: Turn a ticket's agreed check into a defined record before work starts on it. It says whether the check is a runnable command or an observable scenario, what Verify must record, and what makes the check unusable. Use at Plan and Check first, when a ticket's `Check:` line is written or doubted.
---

# Acceptance check

Claude Code version of Aura's `acceptance_check` skill (v1.1.0): loop stages 2 and 3, Plan and Check first (`docs/workflow-loop.md`). It describes the check. It never runs it and never judges the work: Aura's server runs a ticket's check itself.

## Classify the check

Take the ticket's goal, its `Check:` line and its file scope. The goal and the check are at most 2,000 characters each, and the scope at most 100 paths; beyond that the check isn't classified.

| Kind | When | Ready? |
|---|---|---|
| Command | The line, or its first backticked part, starts with a runner | Yes, unless a problem below applies |
| Scenario | Anything else that says what will be seen | Yes, unless it is vague |
| Missing | No check | No: Verify can never complete |

The runners are `uv`, `uvx`, `pytest`, `python`, `python3`, `npm`, `npx`, `pnpm`, `yarn`, `node`, `swift`, `xcodebuild`, `make`, `cargo`, `go`, `bash`, `sh`, `zsh`, `ruff` and `mypy`, and a path that starts with `scripts/`, `./` or `bin/`. The runner must be a word of its own: "Shows the card" doesn't start with `sh`, and "make sure …" is prose, not `make`.

## Problems that make a check unusable

- **Vague.** A scenario that says it "works", "looks right" or has "no errors" and names nothing seen, returned, printed or recorded.
- **Chained into a commit.** A command that pipes or chains into `git commit` or `git push`.
- **Outside the ticket.** Only when a scope was given: a command that names a test or file, none of which is in the ticket's scope (a scoped file may be named by its path, its name, its stem, or its test's stem).
- **Live.** A check of either kind with `-m live`, `--live` or a URL that isn't `localhost` or `127.0.0.1`. It needs the user's go-ahead first.

Warn, without refusing, when no goal was given, and when a command runs a broad suite and names no focused test.

## What Verify must record

- **For a command:** its exit code (0 to pass), an excerpt of its output, a first run that failed for the right reason (Check first), and the revision it ran against.
- **For a scenario:** what was observed, step by step, a first observation showing it absent, and the revision it was observed on.

## Output

```
# Acceptance check
- Kind: command | scenario | missing
- Ready: yes | no
- Command: `…`
## Verify must record
## Problems
## Warnings
```
