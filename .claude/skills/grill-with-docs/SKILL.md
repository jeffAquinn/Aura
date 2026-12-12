---
name: grill-with-docs
description: Runs a document-grounded intake interview before an Aura change is planned or coded: reads the durable docs, asks clarifying questions one at a time, and proposes a spec for approval. Use when a request is a new feature, a sprint idea, or unclear about outcome, scope or acceptance evidence; skip it for small, well-specified fixes.
---

# Grill with docs

Claude Code version of Aura's `grill_with_docs` skill (v1.1.0): loop stage 0, Intake (`docs/workflow-loop.md`). Don't edit code or hand off implementation during this skill. The output is an agreed specification.

## 1. Read the durable context (silently)

Read whatever exists in scope: `README.md`, `docs/sprint-*-design.md` (the latest design shows the current architecture and the architect's decisions), Aura's specs (`Aura/docs/specs/` in the Vault), ADRs, glossaries, coding standards, and the module docstrings of the code involved. Note the existing terms so you reuse them rather than coin competing ones.

## 2. Brief the user

Briefly list the documents you found and the terms that apply to this change.

## 3. Interview, one question at a time

Ask these in order. Skip one when the docs or the user's request already answer it, and say which doc answered it:

1. What observable outcome should be different when this is complete?
2. What is explicitly out of scope?
3. Who or what uses this today, and what must stay compatible (app, Slack/Discord remote, vault layout, approvals)?
4. Which term or concept is most likely to be misunderstood or overloaded?
5. Is any decision here expensive to reverse (data, security, the Integrity Rule, the Security Governor, integrations, public behavior)?
6. What evidence would convince the user it works: a test, a screenshot, a command, or a user-visible scenario?

Wait for each answer before asking the next question. When the answer is a choice, offer the concrete options.

## 4. Propose

When the answers are clear, propose a short specification: outcome, scope, non-goals, constraints, acceptance evidence, and any glossary or design-doc additions. The acceptance evidence must include at least one runnable check: a command that fails before the change and passes after it (the Plan gate). If only a live or manual check can prove it, say so and name it. Ask for approval. If the change touches Aura's security model or architecture, point out that Aura, the project architect, reviews it first. Once the spec is approved, continue with `to-tickets` or `implement-spec`.
