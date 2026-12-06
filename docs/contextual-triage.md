# Contextual triage and explicit planning intent

Aura chooses between a direct response and its existing path planner before making the planning
model call. This preserves the fast path for transactional requests and reserves path planning for
work that benefits from sequencing, dependencies, and checkable outcomes.

## Direct response

Single facts, one-source summaries, simple extraction, translations, explanations, and isolated
one-step actions stay in the ordinary turn. A conceptual request with unclear goal or scope also
stays in dialogue so Aura can clarify before proposing work.

## Path planning

Clear multi-step requests, multiple files or sources, cross-folder work, architecture, migrations,
and other high-risk changes enter the existing path planner. The wording classifier is an entry
gate only: it does not decide which tools run, grant permissions, or approve a plan or action.
The existing plan card and each tool's approval remain in force.

## Explicit intent

An opening `Plan:`, `Project:`, `Plan Mode`, or imperative `Plan …` request overrides the complexity
filter. Incidental discussion such as “What does plan mode mean?” is not a command. When a usable
local planner is available, explicit intent shows the existing plan card even for a one-step path.
The classifier sees only the current turn's text; it does not inspect Vault files, web pages, or
prior tool output for intent.

## Gray zone

When a conceptual request has no clear outcome or scope, Aura asks a brief question about the goal
and whether a structured plan is wanted. It does not make a speculative plan. Once intent is clear,
the same direct-versus-plan criteria apply.
