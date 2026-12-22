# Reflective Synthesis

Aura's Reflective Synthesis Protocol (`Knowledge/Reflective_Synthesis_Protocol.md` in the Vault) asks her to work
out why a problem arose and how to solve it, and to check that against established practice. The spec is
`Aura/docs/specs/reflective-synthesis.md` in the Vault, approved by the user on 2026-12-21.

The first test, before any code, showed that the protocol as a document isn't followed: asked to design rate
limiting for a notes-sync API, Aura opened nothing, cited nothing and missed the real problem (lost edits come
from concurrent writes, not from load). So code makes each step happen.

## When it applies

Only in the user's own chat on the Mac, never in Slack or Discord, and only on a complex task
(`concepts.needs_synthesis`): a plan, `/plan`, a request `path_triage` says needs several steps, or a request of
12 words or more that asks how to design, build, structure or approach something. A quick question gets nothing,
so a small model keeps its room.

## What the prompt gets

`concepts.synthesis_section` adds one section after Wisdom and the plan lessons:

- Concepts the user approved from the Concept Ledger. With the local embedder, a concept comes when it shares
  words with the task (BM25) or its meaning is at least 0.5 near, the nearest first, two at most; a task worded
  differently from a concept still finds it. Without the embedder, by words alone and one at most, as for Wisdom.
- Sections of the Best Practices shelf's `Guides/` and `Notes/` (`shelf_index.py`). Drafts and the Library's
  book lists are left out. The shelf's 811 files (about 12,500 sections) are indexed once in memory and read
  again only when a file's size or time changes: about 0.3 s for the first build, then under 20 ms a turn. One
  section per file, so two passages bring two sources.
- Two concepts and two sections, each cut to 600 characters; on a context window of 32K or less, one and one,
  cut to 400. The whole section stays under 4,000 characters.
- Each line names its `[Source: path]`. The request for a Synthesis block of four lines (Why, How, Best
  practices with their sources, and Conflicts, which go to the user to decide) is sent with the user's
  latest message on each model call, and never kept in the chat. At the end of the system prompt it left
  Gemma 4 12B on oMLX looping empty thoughts and saying nothing (live check, 2026-12-22).

When nothing matches, there is no section and no check: a plain multi-step task isn't asked for a block it has
nothing to fill with.

The passages are the user's notes, so the conversation is marked as holding private data (R2) first; if that
can't be recorded, the section is left out. The audit log's `synthesis_offered` lists the sources, never text.

## The check

`synthesis_check.SynthesisCheck` reads the answer, as `read_claims` does. It shows and flags, as the user chose:
it never blocks or retries. A line goes under the answer when the block is missing or lacks a line, or when a
`[Source: …]` names something the section didn't offer and no tool opened in that turn. `synthesis_checked` on
the audit log records the outcome and counts. When an answer with a complete block cites an approved concept,
the concept gains a dated case (the newest five are kept).

## The Concept Ledger

`concepts.ConceptStore` keeps the record in `concepts.json` in Aura's data folder. Aura proposes with the
`propose_concept` tool, shown on complex turns. A proposal is never used. The user approves, edits or drops it in
the Observer, under Changes (`GET` and `POST /v1/concepts`); an approved concept can be edited or retired. A
proposal with the name of an approved concept is a refinement: approving it retires the old one and keeps its
cases. A second proposal of a name still waiting is refused.

Approved concepts are copied to `Knowledge/Concept_Ledger/CL-<number>-<name>.md` for reading. Nothing reads the
copies back, and the Vault refuses every tool write or delete in that folder, so editing a file never approves
anything. A file of the user's there, such as `Template.md`, is never replaced.

## Limits

- Shelf passages are matched by words. On the real shelf a password-storage question found OWASP's multifactor sheet before
  its password-storage sheet. Aura can still search the shelf with `search_knowledge` and cite a file she
  opened.
- The check reads the block's shape and its sources, not whether the reasoning is right.
- Create, Trinity and the crew are not covered; they keep the `best_practices` skill.
