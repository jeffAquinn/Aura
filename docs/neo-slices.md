# Neo Protocol slice ledger

This ledger is the process record for building Neo as Aura's in-house full-stack development
team. Each slice is independently reviewable and must stay below Aura's exact `32,768`-token
context window. The ledger is descriptive; executable permissions remain in the existing HOL
Terminal, Security Governor, and Developer boundary.

## Slice contract

Every slice receives a stable `NEO-###` label and records:

1. intent and allowed scope;
2. explicit non-goals and authority boundaries;
3. acceptance evidence before handoff;
4. Aura's residual risks and the next bounded slice.
5. the skills used, why they were selected, their bounded inputs, output/evidence, and lifecycle handoff.

Prompts use targeted facts rather than whole-repository dumps. Planning, implementation, and
review are separate messages when the work would otherwise grow the local model's context. A
slice ends only after focused tests, relevant build checks, `git diff --check`, and Aura review.

## Process adjustments

Process changes are protocol evidence, not informal notes. Each user-requested workflow adjustment
is recorded here and reflected in the next Aura prompt, acceptance criteria, and handoff. These
adjustments do not change permissions or runtime count unless a separately labeled slice approves
that change.

- `NEO-PROC-001` — Aura review responses may use up to 600 words. Prompts and evidence bundles must
  still remain below the exact `32,768`-token context window.
- `NEO-PROC-002` — Continue using short polling intervals for Aura's approximately 192-second
  local reviews; a slow response is not automatically a stall.
- `NEO-PROC-003` — Use unslop principles for Neo prompts, Aura handoffs, and protocol docs:
  concrete claims, no filler or repetition, and preserved caveats. This is a communication rule;
  it does not change the exact `32,768`-token ceiling, authority, or runtime count.
- `NEO-PROC-004` — Compact Neo and Aura working context before each plan, handoff, or review into
  objective, slice label, decisions, allowed files, non-goals, acceptance evidence, residual risks,
  and next action. Preserve exact numbers and names; drop repeated or stale transcript text. This
  gives Aura the same bounded-context behavior as Codex without changing the `32,768`-token ceiling.
- `NEO-PROC-005` — Every slice records a skill-use entry: skill name, selection reason, bounded
  inputs, output/evidence, and the lifecycle handoff it enables. A skill is not listed as used
  unless its result is available; unused skills are not called for completeness.
- `NEO-PROC-006` — Aura context compaction has two enforced layers: runtime memory compaction
  preserves lossless facts before the active model window fills, while HOL review compaction carries
  only the bounded objective, slice, decisions, scope, non-goals, evidence, risks, and next action.
  Focused tests must prove both layers; neither layer grants authority or creates another runtime.
- `NEO-PROC-007` — Proactively compact after every Aura plan or post-review and before the next
  implementation message. Carry only the current slice dossier, not the preceding transcript. If
  two consecutive local reviews exceed roughly four minutes or Aura reports stale/unavailable
  state, refresh through the native Aura app lifecycle and send a fresh compact dossier. A refresh
  changes neither authority nor runtime count and must never be used to bypass an approval gate.

## Skill-use record

Each slice's handoff and review carries this compact record:

`skill` → `why selected` → `bounded inputs` → `output/evidence` → `next handoff`

For `NEO-010`, the record is:

- `aura-session-review` → Aura plan and adversarial review → one bounded NEO-010 dossier → Aura
  approved the implementation and confirmed NEO-011 → Neo implementation handoff.
- `implement-spec` → define the required handoff boundary → existing `implement_spec` output format
  and approval rules → `fullstack_implementer` validation contract → `ask_developer`.
- `unslop` → compact, concrete communication → bounded prompts and handoffs → no filler/repetition
  while preserving caveats → every Neo/Aura interaction.
- `fullstack_implementer` → convert an approved handoff into a Developer task → complete
  `implement_spec` draft plus explicit approval → bounded `ask_developer` task and blocked cases →
  existing Developer container and per-file approval.

For `NEO-011`, the record is:

- `aura-session-review` → bounded NEO-011 design and post-review → approved scope, diff format,
  conservative secret patterns, and no-authority constraints → Aura plan evidence and review verdict
  → next bounded security or verification slice.
- `unslop` → compact concrete prompts and evidence → no repeated repository history → review and
  implementation messages remain below the exact `32,768`-token ceiling.
- `diff_scope_review` → validate explicit scope and unified diff → JSON evidence with `valid`,
  `errors`, `warnings`, and redacted `secrets_found` → Agent Smith security-review input; it never
  reads files, executes code, or mutates state.

For `NEO-012`, the record is:

- `aura-session-review` → bounded side-by-side Neo/Trinity plan and review → Trinity role metadata,
  supplied Principal Implementer persona, ChatView projection, Neo handoff, and deferred HOL
  requirements → Aura approved the active Trinity implementation boundary → NEO-013.

For `NEO-013`, the record is:

- `aura-session-review` → compact launch-contract plan and post-implementation review → existing
  Swift HOL/Developer seams, deferred Docker and pane requirements, and single-runtime constraints
  → Aura approved the typed `NeoSessionLaunch` seam and found no concrete in-scope defect → NEO-014.
- `unslop` → keep the contract, labels, and review evidence concrete → bounded launch terminology,
  preserved compatibility caveats, and no repeated repository dump → Trinity/Neo handoff for the
  next HOL activation slice.

For `NEO-014`, the record is:

- `aura-session-review` → fresh-chat bounded plan and post-implementation review → the existing
  SwiftUI control order, typed launch contract, and Docker-first server path → Aura approved the
  launch-first seam with no new authority or server changes → NEO-015.
- `NEO-PROC-007` → fresh Aura conversation after repeated long reviews → only the compact NEO-014
  dossier was carried forward; no prior review transcript was reused → the next plan starts from a
  fresh bounded context.

For `NEO-015`, the record is:

- `aura-session-review` → fresh compact product/authority review → explicit Launch/Decline semantics,
  existing HOLStore lifecycle, and the Docker boundary → Aura approved option A: typed decision state
  and decline explanation only → NEO-016.
- `unslop` → keep the user prompt and decline rationale concrete → Docker isolation, Vault-only
  mounting, disabled network, and the existing Developer boundary are stated without filler → the
  next handoff can implement the accepted-session integration without repeating this context.

## Slice history and plan

| Label | Scope | Status | Acceptance evidence / next step |
|---|---|---|---|
| `NEO-001` | Establish exact `32,768`-token local-model guardrails and document the Aura review timing. | Complete | Model settings and review prompts use bounded inputs; continue using compact dossiers. |
| `NEO-002` | Define the exact 11-role worker roster, lifecycle phases, handoffs, skills, lanes, and the single Developer boundary. | Complete | Contract validation and Neo role tests pass. |
| `NEO-003` | Add the 11 descriptive Neo personal files and read-only parity validation. | Complete | All expected persona files validate; no persona file grants authority. |
| `NEO-004` | Add Agent Smith/Jones/Brown as the fixed adversarial review chain. | Complete | Review metadata is explicit and remains inside the existing control surface. |
| `NEO-005` | Add Architect and Oracle meta-governance records, Aura's additive Oracle guidance, and supplied artwork. | Complete | Meta-role files, prompt-preservation tests, artwork build, and Aura review pass. |
| `NEO-006` | Make meta-role boundary tests non-skippable in local CI and GitHub Actions. | Complete | `scripts/ci-neo-boundary.sh`: 7 tests passed; JUnit checker reported no skips; Aura approved with no defects. |
| `NEO-007` | Add a CI check that the 11 executable worker roles match the 11 persona files. | Complete | `test_role_parity.py` and the CI gate pass; missing or extra persona filenames fail the contract. |
| `NEO-008` | Lock persona schema headings and authority language to the validator contract in CI. | Complete | 24 focused tests passed; CI gate passed 9 tests with no skips; Aura approved with no defects. |
| `NEO-009` | Add a reviewed `VerificationReport` contract and connect it to the existing Observer/audit feed. | Complete | Immutable Smith/Jones/Brown reports emit `verification_report` activity events; focused tests and the no-skip CI gate pass. |
| `NEO-010` | Add `fullstack_implementer`, which consumes approved `implement_spec` output and prepares a bounded task for `ask_developer`. | Complete | Skill tests pass; unapproved, unbounded, and malformed handoffs are blocked; approved output preserves the existing Developer and per-file approval boundaries. |
| `NEO-011` | Add a security/diff review skill with approved-scope and secret-scanning rules. | Complete | Focused tests pass for valid, malformed, out-of-scope, deletion, placeholder, and secret-bearing diffs; output never echoes secret values. Next: NEO-012. |
| `NEO-012` | Activate Trinity as the governed ChatView Principal Implementer alongside Neo in HOL. | Complete | Trinity is phase `implement` with `fullstack_implementer`, `vault_integrity`, and `retro`; Neo remains sole Developer-dispatch lead; persona, ChatView projection, handoffs, tests, and deferred backlog are synchronized. Next: NEO-013. |
| `NEO-013` | Add the typed Swift Neo session-launch intent and align HOL labels with Neo/Trinity operation. | Complete | `NeoSessionLaunch` validates Claude Code/Codex, Neo as HOL diver, Trinity as ChatView lead, Aura as Oracle, and one runtime; `HOLStart` preserves the existing wire payload; 17 focused Swift HOL tests pass. Remaining Docker activation, Phase 1 ordering, and pane redesign move to NEO-014. |
| `NEO-014` | Make Neo Session Launch the first visible HOL control and align the display with Phase 1. | Complete | `HOLTerminalView` now presents Phase 1 · Neo Session Launch before workspace, intake, roster, capability, engine, and savepoint controls; existing Docker-first start path is unchanged. Swift HOL: 17 passed; AuraUI snapshots: 34 passed; Python HOL/server/container tests: 55 passed, 3 live tests deselected. |
| `NEO-015` | Add the typed Launch/Decline decision state and explicit Docker rationale for Phase 1. | Complete | `NeoSessionLaunchDecision` and `HOLStore.declineLaunch(reason:)` record pending/launched/declined state; Decline stops an active terminal and explains the Vault-only Docker boundary; the prompt appears after a valid refresh. HOLStore: 18 passed; snapshots: 34 passed; Python HOL/server/container tests: 55 passed, 3 live tests deselected. |
| `NEO-016` | Start the accepted Docker session and run the approved `aura_session_review` workflow over staged integration inputs. | Planned | Aura must approve the smallest safe orchestration seam for staged files, folders, GitHub repositories, libraries, and dependencies. |

## Operating rule

The next slice is always the first incomplete label, unless Aura identifies a concrete defect in
the current slice. Future slices must not silently combine CI, orchestration, new skills, and new
roles. If a slice needs more context, split it and create the next label before implementation.
