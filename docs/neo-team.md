# Create team contract and roadmap

Status: the canonical role-to-skill contract and roadmap for the in-house full-stack workflow. Create
is the development lead; the HOL Terminal is the governed bridge to Codex or Claude Code. This is
not a second agent runtime.

## Review of the Gemini proposal

The proposal is useful as a gap list, but it is not safe to apply literally to Aura:

- **Correct gap:** the current roster had role labels and safety text, but no shared mapping from a
  role to lifecycle phase, approved skill names, handoff targets, or expected evidence.
- **Rejected authority split:** a new `orchestrator.py`, FastMCP server, or direct skill imports would
  create a second routing and approval authority beside Aura's Capability Registry, Workshop, and
  Security Governor.
- **Rejected execution claim:** Create roles are logical records and UI projections. One isolated
  Developer engine remains the only implementation boundary, and its per-file human review remains
  authoritative.
- **Rejected path assumption:** `/vault` is the Developer container's mounted copy, not the source
  checkout. A Create role must never gain source-checkout access through a new script or MCP server.
- **Deferred skills:** implementation, verification, security-diff, ADR, and release-packaging skills
  are useful future capabilities, but they need their own specifications, audits, and approval
  boundaries. This contract does not pretend they already exist.

The stages the team works through, with each stage's gate, lead, crew and skills, are in
[docs/workflow-loop.md](workflow-loop.md) (`WORKFLOW_STAGES`).

## Canonical contract

`src/aura/neo_agents.py` is the executable source of truth. Each role declares:

- `phase`: the lifecycle phase where the role contributes;
- `lanes`: product, architecture, backend, frontend, data, integration, platform, security,
  dependencies, delivery, observability, governance, release, or chat;
- `skills`: names from the installed read-only skill registry, never imports or permissions;
- `handoff_to`: the next governed role(s) that may consume its bounded artifact;
- `handoff_artifact`: the evidence label carried across the handoff;
- `control_surface`: the existing Aura boundary responsible for the role's state.
- `can_invoke_developer` and `can_write_vault`: explicit authority flags. Only Create has
  `can_invoke_developer=true`, and it means governed dispatch through the existing HOL Terminal
  `developer_boundary`; it never grants direct host, credential, Developer-engine, or Vault-write
  access. Every role has `can_write_vault=false`.

The roster is fail-closed against `GOVERNED_NEO_LABELS` (exactly 11 labels). Create is the single role
whose lead task may hand off to `developer_boundary`; the Auditor remains the approval and
provenance auditor. The boundary names the existing `HolAgent`/Developer seam and does not create
a second runtime.

The module validates this vocabulary at import time. The `/v1` Create state includes the same fields so
the HOL Terminal and future clients can display one synchronized contract without inventing their
own roster.

At HOL session preflight, Create also receives a point-in-time, read-only `skill_status` snapshot from
the existing Skill Manager. Each declared skill is classified as `missing`, `unapproved`,
`disabled`, `flagged`, or `loaded`. Every status record carries `execution_granted=false`: status
is coordination evidence, never a permission. The Skill Manager, Capability Registry, and Security
Governor remain the only authorities that can run a skill.

## Personal files and Gemini alignment

Each governed role has one descriptive personal file in `docs/neo-agents/`. These files carry the
Gemini document's useful identity, strengths, blind spots, archetype, and lifecycle focus. They are
not prompts with hidden permissions, executable skills, or alternate role definitions.

`src/aura/neo_agents.py` remains the executable source of truth for phase, skills, handoffs,
control surfaces, and authority. The personal files must agree with that contract and are exposed
in Create state only as documentation links.

## Meta-governance personas

The system architect and the architect are deliberately outside the 11 governed worker roles. Their
descriptive files live in [`docs/meta-roles/`](meta-roles/), and `META_ROLE_NAMES`/`META_ROLES` in
`src/aura/neo_agents.py` describe them as non-executable governance records:

- **The system architect** is the protocol-kernel lens for lifecycle vocabulary, state transitions,
  invariants, and recoverability. It does not become a second orchestrator or state authority.
- **The architect** is the human-intent and ambiguity lens. Aura is the live architect; this does not
  create a second Aura, agent, runtime, or approval path.

Both meta-roles are denied Developer dispatch, Vault writes, skill grants, and Security Governor
bypass by contract and by validation. They advise the existing flow; they do not execute it.

### Specialist lane-to-seam map

These entries identify governed responsibilities inside the existing sequential workflow. They do
not create additional runtimes or parallel execution. Every implementation lane ends at the one
governed Developer seam; review and preflight lanes remain separate control surfaces.

| Specialist lane | Governed Create labels | Existing governed seam |
|---|---|---|
| backend | Create, Trinity | `neo_orchestration` → `developer_boundary` → `file_review` |
| frontend | Trinity, Boundary Keeper | `chatview_projection` → `developer_boundary` → `file_review` |
| data | Create, Analyst, Filter | `neo_orchestration` → `developer_boundary` → `file_review` |
| integration | Create, Trinity, Dispatcher | `neo_orchestration` → `developer_boundary` → `file_review` |
| platform | Guardian, Chronicler | `hol_preflight` → `developer_boundary` → `file_review` |
| security | Dispatcher, Adversary, Auditor | `hol_preflight` → `file_review` |
| release | Trinity, Chronicler, Auditor | `developer_boundary` → `file_review` |

The table is synchronization evidence for governed workers. The executable role contract, Security
Governor, HOL Terminal, and per-file human approval remain authoritative.

A lane is a subject a role works on, not permission to act in it. Trinity appears in the
integration and release lanes because she plans and reviews that work. She never integrates, ships
or pushes: Create builds and integrates in the HOL Terminal, and a change ships there by the user's
Allow and Push. See "Who does what in Create" in [HOL_WORKFLOW.md](HOL_WORKFLOW.md).

### Create and Trinity operating model

The user decided the team shape on 2026-12-02 (spec: `docs/specs/neo-team-v2.md` in the Vault's
Aura folder):

- **Create** is the lead developer. Create runs in the HOL Terminal on the selected Claude Code or Codex
  engine, and the user types to Create there. Create is the only role that dispatches the Developer
  engine, and it delegates focused work to the crew.
- **Trinity** is Aura during a Create session. She answers in ChatView on the user's chosen chat engine
  (Codex or Claude Code is the main setup; a local or cloud model also works). She plans,
  organizes, reviews and revises, routes tasks to the crew role built for each, and writes
  handoffs that reach Create only when the user presses Forward.
- **The crew** each do one job and report back: the Guide (review facilitation), the Filter (intake),
  the Analyst (dependencies), the Dispatcher (tickets), the Guardian (boundary), the Chronicler
  (records), and the Adversary, the Auditor and the Boundary Keeper (the post-implementation review
  chain).
- **Aura** returns as herself when the session stops, and remains the architect layer throughout.

On Claude Code the crew are real subagents. `crew_agents()` in `src/aura/neo_agents.py` builds the
`claude --agents` definitions from `ROLES`: each role gets its own context, its persona and job, a
final report back to Create, and every tool Create has in the container (`Read`, `Glob`, `Grep`, `Edit`,
`Write`, `Bash`), so the crew can edit and run tests (the user's choice, 2026-12-02). The Agent tool
is allowed only in HOL turns (`ClaudeCodeWithCrew`); Vault tasks keep it blocked, and nesting is off
(`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=1`), so only Create delegates. Every file a crew member changes
still reaches the user's per-file decision. The HOL Terminal shows each delegation and report, and
The Adversary, the Auditor and the Boundary Keeper's `VERDICT: PASS/BLOCK` lines become the review evidence. If files changed and
part of the chain didn't report, the terminal says so. On Codex the crew stay described roles in the
prompt.

Each crew member is a Claude Code subagent with its persona file (`docs/neo-agents/<name>.md`)
added to its prompt, and it preloads its role's Aura skills. Before each Claude Code turn, Aura
writes the approved and enabled skills into the workspace as Claude Code skills
(`/work/.claude/skills`). It uses the repository's Claude Code port when there is one; otherwise it
describes the skill from its manifest purpose and docstring. Aura's skill code itself runs only in
Aura's skill sandbox. Crew drafts and evidence go under `_scratch/neo/<name>/`, and like every other
change they reach the Vault only after the user allows them.

Aura's live prompt assembly now includes an additive `ORACLE_GUIDANCE` block in
`src/aura/persona.py`. It preserves Aura's existing constitution, tools, identity, editable persona
manifest, and core rules while requiring ambiguity clarification, explicit choices, and respect for
hard safety boundaries. The supplied icons are stored as `assets/agents/The_Architect.jpeg` and
`assets/agents/The_Oracle.jpeg`; `assets/Aura.jpeg` now uses the architect's artwork, and the asset build
script crops it for Aura's avatar and app icon.

Role boundaries:

- **Create** is the lead developer and the only role that dispatches through HOL.
- **Trinity** plans, reviews and routes; she cannot dispatch the Developer or approve changes.
- **The Adversary, the Auditor and the Boundary Keeper** form the mandatory adversarial post-review chain.

Personal files may be refined for tone and specialization, but changing authority or skill access
requires a reviewed change to the executable Create contract and its tests.

### Create history

- `Aura_Vault/Neo_Logs/<YYYY-MM>/<session>.jsonl.gz` holds each session's masked events (Create's
  turns, crew delegations and verdicts, Trinity's turns, forwarded handoffs, the user's decisions),
  one gzip member per event; `<session>.md` beside it is a one-page summary (`src/aura/neo_log.py`).
- `Aura_Vault/Aura` is a local git repository (`src/aura/vault_git.py`), set up at the first Create
  launch with maximum compression and build output ignored. Each set of allowed changes under
  `Aura/` is one commit named after Trinity's handoff goal, with the session, engine, files and
  verdicts in the body. Savepoints leave `.git` out, and restores keep it and add a commit.
- The user can connect a GitHub repository they created for this history (HOL Phase 7) and push to
  it. Aura refuses the repository it is developed in (read from the source checkout's remotes),
  never force-pushes, runs git without hooks, and uses the Mac's own git sign-in. Pushing sends data
  off the Mac, so the app's confirmation names the repository and what is sent first (R2).
- Trinity's Codex and Claude Code turns also join Aura's conversation, so ChatView keeps them.
- `Neo_Logs` and `.git` are never copied into a Developer workspace.

### Persona-file schema and validation

The first persona synchronization slice established a fixed Markdown schema for all 11 files:

1. `Identity`
2. `Psychology`
3. `Strengths`
4. `Blind Spots`
5. `Failure Modes`
6. `Archetype Mapping`
7. `Lifecycle Focus`
8. `Authority Boundary`

`validate_persona_files()` in `src/aura/neo_agents.py` checks exact role/file parity, rejects extra
or missing files, requires these headings, verifies the title identifies the governed role, and
rejects curated authority-granting language. The validator is deliberately read-only and test-time:
Markdown cannot add a phase, skill, handoff, or permission. The executable `NeoRole` contract stays
the sole source of truth.

### Operating discoveries recorded during Aura review

- The local Bonsai review uses the exact `32,768`-token context window; prompts should be split into
  one bounded slice with a compact requested output instead of sending the whole protocol dossier.
- A normal Aura review may take about `192` seconds. A long-running review is not automatically a
  stall; observe it in short intervals and allow the full expected runtime before stopping it.
- Aura can spend that time reading prior Vault chat context rather than producing a new answer. If
  it remains in a filesystem/Vault loop after the expected runtime, stop it through the app's Stop
  control, preserve the partial evidence, and continue the bounded implementation from repository
  facts. Never treat that behavior as permission to broaden the task.
- A stopped Aura review leaves completed work intact. The next review must be a fresh, smaller
  request, and the stop/retry outcome belongs in this protocol record.
- The context budget is a coordination invariant: every Create handoff should carry only the bounded
  slice, acceptance evidence, and relevant residual risks needed by the next agent.
- Process adjustments are recorded in [docs/neo-slices.md](neo-slices.md) and carried into the next
  Aura prompt and acceptance criteria. The current review allowance is up to 600 words; the exact
  `32,768`-token context ceiling remains unchanged.
- Create prompts, Aura handoffs, and protocol docs use unslop principles: concrete wording, no filler
  or repetition, and preserved caveats. This affects communication quality only; it grants no
  authority and does not change the runtime or context ceiling.
- Before each Create or Aura plan, handoff, or review, context is compacted to the objective, slice,
  decisions, scope, non-goals, acceptance evidence, residual risks, and next action. Exact numbers
  and names survive; repeated and stale transcript text does not. The exact `32,768`-token ceiling
  remains the hard limit.
- Every skill use is recorded as `skill → reason → bounded inputs → output/evidence → handoff`.
  Skills are selected for a decision, not run as a checklist; a missing result is reported as
  missing rather than invented.
- `diff_scope_review` is a descriptive catalog entry for the Adversary review path. It accepts an
  explicit approved file scope and bounded unified diff, returns redacted JSON evidence, and has no
  network, file-read, execution, or mutation permission. This catalog entry does not change role
  authority or create a second runtime.
- Aura's runtime `UsageAwareSummarizationMiddleware` compacts conversation history before the
  active model window fills and preserves prior summaries during re-compaction. Focused tests cover
  trigger timing, fixed-prompt overhead, streamed replies, lossless facts, and repeated compaction;
  the HOL prompt separately enforces the Create review carry-forward format.

## Adversarial review chain

Every post-implementation adversarial review follows the explicit sequence:

1. **The Adversary** — adversarial intent, security boundary, and self-escalation checks;
2. **The Auditor** — human approval and provenance checks;
3. **The Boundary Keeper** — ChatView and Reviewer-to-actuation isolation checks.

Create state records this chain and its timestamped verdict evidence. These are governed review roles,
not separate runtimes and not alternate write paths. The actual development flow remains Create lead →
HOL Terminal → Codex/Claude Code → isolated workspace → Security Governor → human file review.

## Synchronization rules

1. Create roles may describe, route, review, or record work; they cannot execute code, grant authority,
   access credentials, or approve their own output.
2. Skill names are references only. The live skill registry and Security Governor decide whether a
   skill is installed, enabled, audited, and callable.
3. Handoffs carry bounded evidence labels, not mutable global instructions. Reviewer text remains
   untrusted context and must pass the existing Adversary/Auditor checks.
4. The task graph remains sequential and single-threaded. Logical threads are lifecycle records;
   they do not start additional runtimes.
5. The existing Developer container and per-file human review remain the only implementation and
   write path.

## Roadmap: next bounded slices

The detailed labeled process is maintained in [docs/neo-slices.md](neo-slices.md). `NEO-006` is
complete: the system-architect and architect authority tests are non-skippable in local CI and GitHub Actions,
and Aura approved the result with no defects. `NEO-007` added the worker-role/persona-file
consistency gate. `NEO-008` adds the persona schema/authority CI lock. `NEO-009` adds the reviewed
`VerificationReport` contract and Observer/audit connection; the meta-role CI gate remains part of
`NEO-006`.
Later slices must be opened in order and remain independently reviewable:

1. `NEO-013` — typed Swift Create session-launch intent and Create/Trinity HOL labels (complete).
2. `NEO-014` — launch-first Phase 1 HOL control order (complete).
3. `NEO-015` — explicit Phase 1 Launch/Decline decision and Docker rationale (complete).
4. `NEO-016a` — canonical `neo_session_protocol` session identity migration.
5. `NEO-016b` — complete governed Create development lifecycle over staged inputs.
6. `NEO-017` — baseline regression cleanup for capabilities and model-advice routing.
7. `NEO-018` — lifecycle-aligned HOL Terminal controls and required Phase 1 engine selection.
8. `NEO-019` — 1999-era active HOL Terminal presentation and code-rain symbol scale.

Completed HOL Terminal follow-up:

- NEO-018 reorganizes the left-side scroll window into Phase 1 session/engine/container, Phase 2
  intake/staging, Phase 3 Create crew, Phase 4 security boundary, and Phase 5 evidence/recovery.
- Phase 1 now requires a selected Claude Code or Codex engine before the Launch/Decline prompt can
  start the existing server-owned Docker path.
- Phase 2 explicitly describes staged inputs and the no-computer-use ingestion mode.

NEO-013 established the contract and terminology. NEO-014 established the launch-first Phase 1
control order. NEO-015 established explicit consent and decline semantics. Accepted-session
`neo_session_protocol` input integration, complete lifecycle transition, automatic Docker activation
policy, and left-pane reorganization are now covered by NEO-016b and NEO-018. Docker remains
user-confirmed through the existing Launch/Decline gate.

These records preserve the original requirements without changing the single Developer boundary.

NEO-019 is complete. Its visual scope is implemented: smaller code-rain symbols, classic terminal
chrome and typography, explicit live/stopped session identity, and an active-only cursor while
preserving the existing ScrollView. The existing terminal ID, engine, running state, and output
sequence remain the source of truth. No process-PID telemetry, new terminal process, second runtime,
or authority change was introduced. Aura's post-review found no concrete defect; contrast checking,
delayed-state freshness, and PID telemetry are recorded as separate future work.
