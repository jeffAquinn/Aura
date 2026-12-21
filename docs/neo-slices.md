# Create slice ledger

This ledger is the process record for building Create as Aura's in-house full-stack development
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
- `NEO-PROC-003` — Use unslop principles for Create prompts, Aura handoffs, and protocol docs:
  concrete claims, no filler or repetition, and preserved caveats. This is a communication rule;
  it does not change the exact `32,768`-token ceiling, authority, or runtime count.
- `NEO-PROC-004` — Compact Create and Aura working context before each plan, handoff, or review into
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
  approved the implementation and confirmed NEO-011 → Create implementation handoff.
- `implement-spec` → define the required handoff boundary → existing `implement_spec` output format
  and approval rules → `fullstack_implementer` validation contract → `ask_developer`.
- `unslop` → compact, concrete communication → bounded prompts and handoffs → no filler/repetition
  while preserving caveats → every Create/Aura interaction.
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
  `errors`, `warnings`, and redacted `secrets_found` → the Adversary security-review input; it never
  reads files, executes code, or mutates state.

For `NEO-012`, the record is:

- `aura-session-review` → bounded side-by-side Create/Trinity plan and review → Trinity role metadata,
  supplied Principal Implementer persona, ChatView projection, Create handoff, and deferred HOL
  requirements → Aura approved the active Trinity implementation boundary → NEO-013. (History:
  since 2026-12-02 Trinity plans and reviews, and Create implements.)

For `NEO-013`, the record is:

- `aura-session-review` → compact launch-contract plan and post-implementation review → existing
  Swift HOL/Developer seams, deferred Docker and pane requirements, and single-runtime constraints
  → Aura approved the typed `NeoSessionLaunch` seam and found no concrete in-scope defect → NEO-014.
- `unslop` → keep the contract, labels, and review evidence concrete → bounded launch terminology,
  preserved compatibility caveats, and no repeated repository dump → Trinity/Create handoff for the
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

For `NEO-015b`, the record is:

- `aura-session-review` → bounded progress-bar review → existing `TurnStage`, `TurnProgress`, and
  `ActivePlan.Step.status` data → Aura's model-context guard halted after 12 filesystem operations;
  the user explicitly directed Codex to continue without Aura → segmented, status-driven progress
  rendering with no invented fractional step completion → NEO-016a.
- `unslop` → keep status labels and accessibility text concrete → no fake percentages or vague
  completion claims → truthful step-state display and reduced-motion behavior → NEO-016a.

For `NEO-016a`, the record is:

- direct Codex implementation after the user's Aura override → repository-wide identity audit and
  built-in HOL registry seams → `neo_session_protocol` is canonical; runner validation, tests,
  endpoints, and docs migrated; no persisted external alias was found → NEO-016b.

For `NEO-016b`, the record is:

- direct Codex implementation after the user's Aura override → existing HOL Developer boundary,
  `NeoOrchestration`, Create intake, ChatView projection, and Trinity persona contract → the session
  prompt and staged-intake handoff describe the full lifecycle; Create remains sole Developer
  dispatcher; Trinity is the active ChatView lead; Aura remains architect; all 11 roles remain governed
  projections → post-implementation Aura review.

For `NEO-017`, the record is:

- `diagnosing-bugs` → reproduce the two recorded full-suite failures and separate stale test
  expectations from runtime defects → focused reproduction, source inspection, and competing
  hypotheses → the capability table included the newly registered `search_archived_chats`; plan
  tool admission was hardened for transitional/test-double active entries; injected-model routing
  now permits offline explicit model selection → full Python suite.

For `NEO-018`, the record is:

- direct Codex implementation after NEO-017 verification → existing `HOLTerminalView` control order,
  `NeoSessionLaunch` contract, and deferred left-pane requirements → the controls now follow the
  lifecycle from Phase 1 session/engine/container through Phase 5 evidence/recovery; launch requires
  an explicit Claude Code or Codex choice; intake is correctly labeled Phase 2 → focused Swift HOL
  and snapshot tests, then the app build.

For `NEO-019`, the planning record is:

- `aura-session-review` → bounded terminal-window design plan → current `HOLTerminalView`,
  `HOLStore`, `HOLTerminalState`, code-rain background, and existing Docker/Developer boundaries →
  Aura proposed a 1999-era terminal chrome, smaller code-rain symbols, truthful active-session
  identity, cursor/scroll treatment, accessibility, and snapshot/build evidence. The current
  protocol exposes terminal ID, engine, running state, and output sequence but no PID, so PID
  telemetry is explicitly outside this visual slice → user approval → Codex implementation →
  focused and full Swift verification, production build, and Aura post-review. Aura found no
  concrete in-scope defect. Contrast verification, delayed-state freshness, and PID telemetry
  remain separate future slices.

For `NEO-020`, the record is:

- HOL full-cycle testing exposed a Codex lead startup failure after Docker launch and repository
  staging; the user also required direct UI controls only for computer-use interaction → the
  built-in Create prompt and generated upgrade prompt now prohibit keyboard commands, keyboard
  shortcuts, and system shortcuts while preserving the existing isolated Developer boundary →
  version `1.5.0`, prior `1.4.0` upgrade recognition, and focused HOL tests.

For `NEO-021`, the record is:

- the first Codex HOL full-cycle test stopped during orient/diagnose because Phase 2 displayed a
  staged `/vault/...` path but the Developer container correctly had no Vault mount → the server,
  Swift transport, and HOL launch flow now carry the typed `staged_path` explicitly → HOL resolves
  that path inside `Aura_Vault`, rejects traversal/outside/symlink targets, and binds only that file or
  directory read-only at `/neo-intake/source` → the Developer prompt uses the container path and no
  longer tells it to access `/vault` → focused Python, Swift HOL, full Swift, production-build, and
  diff checks are the acceptance evidence; Aura reviewed the completed slice as a pass with no
  concrete defects. Its next bounded recommendation is NEO-022: exercise rejected intake paths at
  the container seam and record that no runtime is started after traversal/symlink rejection.

For the ChatView correction, the record is:

- Create testing showed that ChatView changed its persona name to Trinity but retained the static Aura
  portrait, while it also rendered persistent role cards for the entire governed roster → the view
  now derives its displayed portrait from the observed Create session state, loading Trinity only while
  the session is active and falling back to the original Aura image on stop or failed launch → the
  main ChatView renders no Create agent status cards at all; agent activity data remains available to
  the HOL Terminal and future agent-specific chat windows → the HOL roster, read-only projection,
  approval path, and single Developer boundary are unchanged.

## Slice history and plan

| Label | Scope | Status | Acceptance evidence / next step |
|---|---|---|---|
| `NEO-001` | Establish exact `32,768`-token local-model guardrails and document the Aura review timing. | Complete | Model settings and review prompts use bounded inputs; continue using compact dossiers. |
| `NEO-002` | Define the exact 11-role worker roster, lifecycle phases, handoffs, skills, lanes, and the single Developer boundary. | Complete | Contract validation and Create role tests pass. |
| `NEO-003` | Add the 11 descriptive Create personal files and read-only parity validation. | Complete | All expected persona files validate; no persona file grants authority. |
| `NEO-004` | Add Adversary/Auditor/Boundary Keeper as the fixed adversarial review chain. | Complete | Review metadata is explicit and remains inside the existing control surface. |
| `NEO-005` | Add system-architect and architect meta-governance records, Aura's additive architect guidance, and supplied artwork. | Complete | Meta-role files, prompt-preservation tests, artwork build, and Aura review pass. |
| `NEO-006` | Make meta-role boundary tests non-skippable in local CI and GitHub Actions. | Complete | `scripts/ci-neo-boundary.sh`: 7 tests passed; JUnit checker reported no skips; Aura approved with no defects. |
| `NEO-007` | Add a CI check that the 11 executable worker roles match the 11 persona files. | Complete | `test_role_parity.py` and the CI gate pass; missing or extra persona filenames fail the contract. |
| `NEO-008` | Lock persona schema headings and authority language to the validator contract in CI. | Complete | 24 focused tests passed; CI gate passed 9 tests with no skips; Aura approved with no defects. |
| `NEO-009` | Add a reviewed `VerificationReport` contract and connect it to the existing Observer/audit feed. | Complete | Immutable Adversary/Auditor/Boundary Keeper reports emit `verification_report` activity events; focused tests and the no-skip CI gate pass. |
| `NEO-010` | Add `fullstack_implementer`, which consumes approved `implement_spec` output and prepares a bounded task for `ask_developer`. | Complete | Skill tests pass; unapproved, unbounded, and malformed handoffs are blocked; approved output preserves the existing Developer and per-file approval boundaries. |
| `NEO-011` | Add a security/diff review skill with approved-scope and secret-scanning rules. | Complete | Focused tests pass for valid, malformed, out-of-scope, deletion, placeholder, and secret-bearing diffs; output never echoes secret values. Next: NEO-012. |
| `NEO-012` | Activate Trinity as the governed ChatView Principal Implementer alongside Create in HOL. | Complete, then superseded on 2026-12-02: Trinity plans and reviews and Create implements (see "Who does what in Create" in `HOL_WORKFLOW.md`) | As shipped then: Trinity is phase `implement` with `fullstack_implementer`, `vault_integrity`, and `retro`; Create remains sole Developer-dispatch lead; persona, ChatView projection, handoffs, tests, and deferred backlog are synchronized. Next: NEO-013. |
| `NEO-013` | Add the typed Swift Create session-launch intent and align HOL labels with Create/Trinity operation. | Complete | `NeoSessionLaunch` validates Claude Code/Codex, Create as HOL diver, Trinity as ChatView lead, Aura as architect, and one runtime; `HOLStart` preserves the existing wire payload; 17 focused Swift HOL tests pass. Remaining Docker activation, Phase 1 ordering, and pane redesign move to NEO-014. |
| `NEO-014` | Make Create Session Launch the first visible HOL control and align the display with Phase 1. | Complete | `HOLTerminalView` now presents Phase 1 · Create Session Launch before workspace, intake, roster, capability, engine, and savepoint controls; existing Docker-first start path is unchanged. Swift HOL: 17 passed; AuraUI snapshots: 34 passed; Python HOL/server/container tests: 55 passed, 3 live tests deselected. |
| `NEO-015` | Add the typed Launch/Decline decision state and explicit Docker rationale for Phase 1. | Complete | `NeoSessionLaunchDecision` and `HOLStore.declineLaunch(reason:)` record pending/launched/declined state; Decline stops an active terminal and explains the Vault-only Docker boundary; the prompt appears after a valid refresh. HOLStore: 18 passed; snapshots: 34 passed; Python HOL/server/container tests: 55 passed, 3 live tests deselected. |
| `NEO-015b` | Make plan progress truthful at the individual-step level. | Complete | Header and plan bars use server-reported `ActivePlan.Step.status` segments; 34 AuraUI snapshots pass. |
| `NEO-016a` | Make `neo_session_protocol` the canonical approved Create session identity. | Complete | Built-in manifest, runner validation, endpoints, tests, and docs migrated; 65 focused Python tests pass; no external persisted alias was found. |
| `NEO-016b` | Run the complete governed Create development lifecycle over explicitly staged inputs. | Complete | Create/Trinity/Aura operating model, full lifecycle prompt, staged-input handoff, role roster, and Trinity ChatView persona are synchronized; focused Swift and Python tests pass; Aura post-review found no in-scope defects. |
| `NEO-017` | Resolve the two unrelated baseline regressions: capability-table drift and model-advice routing with injected models. | Complete | Full Python suite: 954 passed, 65 deselected; plan-tool admission is defensive; production model availability checks remain unchanged. |
| `NEO-018` | Reorganize the HOL Terminal's left controls around the current Create lifecycle and require engine selection before Phase 1 launch. | Complete | Phase 1–5 labels and order are aligned; Phase 2 intake wording is corrected; HOLStore: 18 passed; AuraUI snapshots: 34 passed. |
| `NEO-019` | Restyle the right HOL Terminal pane as a 1999-era terminal while preserving the code-rain background and showing the active Claude Code/Codex HOL stream. | Complete | `MatrixCodeBackground` supports a bounded compact scale and the pane uses `0.65`; classic chrome, scanlines, monospace output, truthful session/engine/terminal identity, explicit stopped states, and an active-only cursor are presentation-only. Focused snapshots: 36 passed; full Swift suite: 163 tests in 26 suites passed; production build and `git diff --check` passed. Aura post-review found no concrete defect. |
| `NEO-020` | Make direct visible UI controls the only permitted computer-use interaction in a Create session. | Complete | Built-in `neo_session_protocol` upgraded to `1.5.0`; the prompt forbids keyboard commands and shortcuts without granting host/shell access; `1.4.0` live sessions are recognized for Workshop upgrade; focused HOL tests pass. |
| `NEO-021` | Make explicitly staged Phase 2 intake available to the Codex/Claude Developer without mounting the Vault. | Complete | Typed staged-path transport, Vault-boundary validation, read-only `/neo-intake/source` mount, focused traversal/symlink rejection coverage, full Python/Swift verification, production build, and Aura post-review pass. Next: NEO-022. |
| `NEO-022` | Verify rejected traversal/symlink intake at the container seam and prove no partial runtime mount occurs. | Planned | Use a narrow mount-construction/runtime test or controlled Docker seam; do not widen the Vault mount or alter the single Developer boundary. |
| `NEO-023` | Synchronize the Create ChatView identity and keep Create agent activity out of the main ChatView. | Complete | Trinity avatar is derived from active Create state and restores Aura outside the session; the main ChatView renders no persistent agent status cards; agent projection data remains available only for dedicated agent windows. Focused Swift tests, full Swift tests, production build, and Aura approval pass. Next: NEO-024. |
| `NEO-024` | Design dedicated agent chat windows for task and feedback conversations without reintroducing cards into the main ChatView. | Planned | UI-only design first; consume the retained read-only projection, preserve human approval authority, and keep each agent window explicitly scoped. |
| `NEO-025` | Run a full Create synchronization test with Codex in HOL and Trinity in ChatView. | Complete | Codex ran `neo_session_protocol 1.5.0` in the disposable no-network container over the staged `/vault/The_Interface_Many/Neo/Incoming/Aura-7d5fa8f8` input. The HOL turn produced the bounded Phase 2 Decoding Report and recorded the exact 32,768-token policy. Trinity’s ChatView review returned three next actions and one human-gate question; her Trinity portrait rendered beside the reply. Explicit forwarding created the untrusted Reviewer envelope, advanced the Guide/Create handoff activity, and produced Create’s second HOL response. No code or staged source changed. |
| `NEO-026` | Align ChatView avatar accessibility metadata with the active Create persona. | Planned | Functional rendering passed visually: Trinity’s portrait is present during a Create session. The shared `AvatarView` still exposes the fixed accessibility label `Aura` for Trinity-rendered messages; make the label persona-aware without changing the ordinary Aura session or the single Developer boundary. |
| `NEO-027` | Make ChatView’s context-budget display agree with the enforced Create/Aura budget. | Planned | The runtime halt correctly enforced exactly 32,768 tokens, but the composer briefly reported larger reply-headroom values during the same session. Audit the display calculation and label it as policy budget versus reply headroom so users never infer that the model may exceed 32,768. |
| `NEO-028` | Apply context limits only to local models and keep cloud Claude Code/Codex outside Aura’s local governor. | Complete | Anthropic cloud choices no longer accept or receive Aura context budgets, local compaction, local filesystem-evidence limits, or local reply-window caps. Local providers retain model/server/hardware-aware budgets: Ollama follows its allocated window, llama.cpp uses its configured server window, and oMLX uses its configured profile plus live dynamic/Metal admission. HOL prompts now identify Claude Code and Codex as cloud Developer engines with provider/session and terminal safeguards instead of the local 32,768 rule. Backend: 958 passed, 65 deselected; Swift: 164 passed across 26 suites. |
| `NEO-029` | Tune installed local-model defaults and make the effective recommendations visible in Model Settings. | Complete | Gemma 4 12B/26B use the published 1.0 / 0.95 / 64 baseline with a 32,768 local window and 2,048 reply reserve; Bonsai uses the measured 0.7 / 0.8 / 20 / min_p 0 profile with a 32,768 window and 4,096 reply reserve. oMLX exposes the supported sampling controls and its persisted operator cap is synchronized to 32,768. Initial and post-reload live probes passed for both Gemma 26B text aliases, Gemma 12B, oMLX Bonsai, and llama.cpp Bonsai with `n_ctx_slot = 32768`; the audio-only TTS entry is intentionally outside chat tuning. Focused backend: 95 passed, 1 deselected; full Python: 959 passed, 65 deselected; Swift: 163/164 passed on the first run, with the unrelated async ChatStore test passing on rerun; production build passed. |

## Operating rule

The next slice is always the first incomplete label, unless Aura identifies a concrete defect in
the current slice. Future slices must not silently combine CI, orchestration, new skills, and new
roles. If a slice needs more context, split it and create the next label before implementation.
