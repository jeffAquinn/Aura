---
name: handoff
description: Writes a concise, redacted handoff of a session for the next session, another agent, or Aura's architect review, and keeps the session's save point current. Use when a handoff, save point or review packet is asked for, and offer it at the end of a long session or when work stops unfinished.
---

# Handoff

Claude Code version of Aura's `handoff` skill (v1.2.0): loop stage 8, Learn (`docs/workflow-loop.md`). Build the handoff only from facts established in this session, and verify each one (git, test output, files) rather than recalling it.

## Gather

- `git status`, `git log --oneline origin/main..HEAD`, and the current branch. Note what's committed, pushed, tagged, and still dirty.
- What was decided, attempted, or left unresolved, and the evidence for each (commands run and their results).
- What still waits on someone else: Aura's architect review, a tag waiting for Aura and the user (`git tag --contains <commit>` shows whether one exists), a key or token the user must supply.
- Where each piece of work stands in the loop (Intake to Learn), and which gate's evidence is still missing.

## Redact

Never include credentials. Replace anything shaped like a key or token with `[redacted]`: `sk-…`, `sk-ant-…`, `tvly-…`, `xoxb-`/`xoxp-`/`xapp-…`, `ghp_`/`gho_`/`github_pat_…`, Discord `a.b.c` bot tokens, `Bearer …`, OAuth tokens, and any value from the Keychain. Leave out the user's personal email address too. When in doubt, describe the secret ("the Slack bot token in the Keychain") instead of quoting it.

## Output

```
# Session Handoff — YYYY-MM-DD
## Current state      (bullets; commit hashes; pushed or not)
## Next focus         (the next smallest safe step)
## Durable artifacts  (paths, commits, docs)
## Open questions     (what's unverified; what needs approval)
## Suggested next move
```

## Deliver

This skill is the one route for a handoff, a save point and a packet's Status line, so they say the same thing.

- **For Aura's architect review:** a review packet mapped to her checkpoints, in Aura's specs folder (`Aura/docs/specs/` in the Vault) with a copy in `_scratch/` (whole-Vault review copies leave out `Aura/`). Aura sees only what is pasted to her or in those folders. Update the spec's Status line in the same step.
- **For the next session:** the save point the session's own instructions name. Update the existing one rather than adding another.
- **Otherwise:** give it in the reply.
