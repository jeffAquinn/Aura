---
name: diagnosing-bugs
description: Diagnoses a reported bug, flaky test or performance regression in Aura with evidence first, in gated phases from reproduction to regression proof. Use when something is reported broken, slow or flaky, before proposing a fix.
---

# Diagnosing bugs

Claude Code version of Aura's `diagnosing_bugs` skill (v1.4.0): loop stage 3, Check first, for a bug (`docs/workflow-loop.md`). The reproduction, ideally a failing test, is the ticket's check: the fix then goes through Implement, Verify and Review like any slice. A plausible explanation is not a diagnosis: do not edit code to fix the bug until the reproduction and discriminating evidence exist.

Work through the phases in order. At each gate, write down the evidence (command, output, file:line) before moving on.

1. **Reproduce.** Find the smallest repeatable input, environment, and expected vs. actual result. Run it yourself; don't rely on the report alone.
2. **Minimise.** Remove unrelated inputs until the failure still occurs at the smallest useful seam (one test, one function, one request).
3. **Hypothesise.** List competing causes. For each, state what evidence would falsify it.
4. **Instrument.** Add or inspect the narrowest safe observation that separates the hypotheses: a focused test, a log line, `get_state` vs. `checkpointer.get_tuple`, and so on. Remove temporary instrumentation afterwards.
5. **Root cause.** On an unexplained failure, work back from the symptom before fixing it, reporting a blocker or starting a retro. For each why, record the answer and the observation that supports it (a check result, log or file and line). Split independent causes into branches. Read each chain backwards with “therefore” and check that each step explains the next. The conclusion is a proposal. Test it against alternatives.
   - Flag any link without evidence. Say what to measure next.
   - If the root blames a person or role, look for the condition that allowed the mistake.
   - Flag a branch with no root. Leave unknowns open.
   - Flag more than seven links. Stop when the evidence runs out, even before five.
6. **Fix.** Make the smallest change the evidence justifies. Don't broaden scope.
7. **Regression proof.** Show that the original reproduction now passes and that nearby behavior still works. Prefer adding a test that failed before the fix.
8. **Retro.** If discovery or proof was hard, propose one guardrail (a test, a lint, a pointer) for the user to approve. See the `retro` skill.

## In this project

- Real-model tests are marked `live` and cost money or time. Don't run them without asking.
- Parallel tool calls run in any order, so a test that asserts their order is flaky: assert on sets or keys, not positions (`tests/test_connections.py::test_sending_shows_the_exact_message_and_waits_for_the_user` was fixed this way on 2026-12-02). Diagnose any failure; don't rerun past it.
- Circuit breaker: after three attempts that end in the same error or the same lack of progress, stop and report the command and evidence to the user.
