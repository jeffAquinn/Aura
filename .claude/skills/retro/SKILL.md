---
name: retro
description: Runs a bounded retrospective on an Aura work session and ranks improvement candidates (tests, checks, pointers, notes), applied only after approval. Use when a retro or lessons learned is asked for, and offer it after a session with repeated failures, corrections or a hard-won fix.
---

# Retro

Claude Code version of Aura's `retro` skill (v1.4.0): loop stage 8, Learn (`docs/workflow-loop.md`). It suggests candidates. It doesn't change instructions, memories, tests, or checks until the user approves.

## 1. Collect evidence

Go through the session for what was slow, confusing, failed, repeated, or needed manual correction by the user. Quote the concrete moment: the command, the error, or the user's words. Don't infer frustration that wasn't expressed.

## 2. Classify each problem

| Kind | Typical signal | Preferred remedy |
|---|---|---|
| Navigation | Searching for where something lives | A one-line pointer, in a doc or a note the next session reads, to the authoritative module; don't duplicate its content |
| Automated check | A bug, regression, or failed test that slipped through | A concrete test, type check, or lint rule that catches it deterministically |
| Control flow | The same action retried, a loop, getting stuck | A recorded stop condition and fallback path |
| Context economy | The same context rediscovered, large reads | A compact reference, handoff, or note the next session reads |
| Observation | Nothing above fits | Capture one concrete failure mode before adding any rule |

## 3. Rank and present (at most five)

When a root cause is proposed, put it first with the evidence for it and a deterministic check that would catch the failure. Keep uncertainty visible. Otherwise rank the observed problems as usual.

For each candidate:

```
### High|Medium|Low — <kind>
- Evidence: <what happened>
- Candidate: <the specific change>
- Prevents: <the exact future failure>
- Where: <test file / note / skill / README>
```

Rule: prefer a deterministic check over a prose rule, and a short pointer over duplicated guidance.

## 4. Apply only what's approved

Implement only the candidates the user approves. A note that changes how future sessions work carries **Why:** and **How to apply:** lines. Update an existing note rather than adding a duplicate.
