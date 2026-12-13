# Aura Synthesis — a public library of ways to solve problems

Revision 3 · **HOLD AT PHASE 0 CHECK 1** · 13 December 2026 · Proposed architecture · All seven gates await evidence

**The user owns the Why. Aura_Vault is where the user creates. Aura Synthesis supplies possible Hows.** Aura earns the right to recommend a method by showing where it worked, where it failed, and how the user can verify this result.

The ambition is for independent agents everywhere to contribute, challenge and combine methods. Judge the library by how many different problems agents can reliably solve with it. A million copies of one solution add little. A single counterexample that prevents a million mistakes is worth preserving.

## The boundary

| Concept | Current foundation | Proposed responsibility |
| --- | --- | --- |
| Why | [Resolve Why](resolve-why.md) links purpose, constraints and checks. Enforcement is optional. | The user sets the outcome. Aura resolves ambiguity locally and keeps the user’s criteria authoritative. |
| Aura_Vault | [Aura’s workspace](../README.md) holds the user’s work. | One private source of truth per user. Ideas, drafts, project context and finished creations stay under that user’s control. No public mirror or background contribution. |
| Private Synthesis | [Evidence collection](../src/aura/synthesis.py) and [storage](../src/aura/synthesis_store.py) preserve project-specific packages and audit anchors outside the Vault. | Remember what worked here. Keep local acceptance, source identities, approvals and evidence private. Preserve the existing local lifecycle. |
| Public Aura Synthesis | The local checkout of [aura-synthesis](https://github.com/jeffAquinn/aura-synthesis) contains a versioned single-status recipe, an example and a Python check. | Publish reusable methods, synthetic cases, independent evaluations and known limits. Anyone can read. Each installation decides what to trust. |
| Local authority | [Capability registry](../src/aura/capabilities.py), approvals and isolated execution | Aura checks permissions at use time. A package, publisher, model or remote service cannot grant itself access. |

A centralized personal workspace does not require putting audit records, secrets or public packages in it. Keep those in separate stores. The library can disappear and the user should still be able to open, create and continue work locally.

## One journey through the system

A user asks, “Which drafts are ready? I don’t want to send unfinished work.” Aura records the purpose and proposes a read-only review. Sending anything is outside scope.

1. Aura searches a local catalog for a method that recognizes a single status. No note, title, embedding or search phrase goes to a server.
2. The existing [single-status recipe](https://github.com/jeffAquinn/aura-synthesis/tree/HEAD/recipes/single-status) recognizes exactly one column-one `Status:` line. Aura checks that the user’s drafts follow that convention. A project that uses the last entry in a status history needs a different method.
3. After approval, a trusted local reader applies the rule. Two identical `ready` lines still make the note ambiguous. Aura lists that draft for review and explains why. It never hands the note to downloaded Python.
4. Aura verifies the result against the user’s criteria. A readiness label alone cannot prove editorial quality. If the user also requires an editor’s sign-off, Aura needs separate evidence or must leave that item unresolved.
5. The user keeps the report. A contributor could separately author a fictional duplicate-status case. The private report and its history never become the contribution.

This is the first reasoning test. Can an agent recognize when a familiar solution answers only part of the question?

## Phased delivery

The first useful product is an offline adviser at the end of Phase 2. The following limits apply to the new Synthesis pipeline, including automated checks and previews.

| Earliest point | What becomes eligible |
| --- | --- |
| Phases 0–2 | Local fixtures and validated, inert snapshots. Test publication only against a controlled private destination using synthetic material. |
| Phase 3 | Inert external proposals in isolated review. Only trusted, locally maintained evaluators may run. |
| After Phase 4 passes | Public distribution of individually approved, signed data releases with working revocation. |
| Phase 5B pilot | Contributor code only after the Phase 4 runtime demonstration and a separate provenance and permission check for that revision. |
| Phase 6 | Optional training on eligible public evidence, subject to a separate release decision. |

**Evidence rule.** Record the tested revision, fixture and environment identifiers, expected and observed results, reviewer, date and retained evidence for every exit test. Keep sensitive records local. Missing evidence leaves the gate open. Aura’s offline Python check container can establish schema, scoring and policy behavior. Live GitHub behavior requires a real test repository, isolation requires the target host, and revocation delivery requires actual clients and the intended transport. A simulation cannot substitute for those results.

### Gate record and first Create cycle

**First Create cycle complete for local fixtures only.** The first cycle used temporary directories, fake credentials, a simulated publisher and a fake remote. Its passing report closes only the local test row. The user subsequently authorized the Aura publishing freeze, restart and temporary repository archive recorded below. Hold recovery, migration, workspace configuration changes, publication trials and Phase 1 pending the applicable checks and decisions.

| Evidence track | Required record | Status |
| --- | --- | --- |
| Phase 0 · offline Python | Freeze ordering, restore equivalence, path isolation rules, export checks, concurrent claims and interrupted receipt recovery against fixtures | Passed · [P0-local-01](#p0-local-01) |
| Phase 0 · target host | Process freeze across restart, actual permissions, recovery rehearsal, resolved paths and history inventory | Blocked at check 1 · [P0-host-04](#p0-host-04) |
| Phase 0 · controlled private GitHub | Destination and bytes, concurrent replay, interrupted receipt reconciliation and bypass trials | Pending |
| Phase 0 · cutover | User decision after all three evidence records and history review, with rollback plan | Held |
| Phases 1–6 · offline Python | Separate per-phase records for schema, planner, policy, scoring and lineage fixtures | Deferred |
| Phases 2–6 · environment trials | Separate host, review environment, transport, runtime and serving evidence for each applicable exit test | Deferred |

Keep separate result IDs for each track. Link them from the phase decision with any unresolved exceptions. A missing, failed or inconclusive required record blocks advancement. Access to GitHub does not authorize cutover.

#### P0-local-01

13 December 2026 · Codex self-check · [Fixture source](../tests/test_synthesis_phase0.py) · Base revision `a339a7f` with uncommitted test file SHA-256 `4710fd07d56965d242e9b461a0f6401856d7307f70b4a83d727e4d205f7acef2`.

Local macOS Python 3.12.16, pytest 9.2.0 and Apple Git 2.54.0. The run used temporary Git repositories, a SQLite ledger and an in-memory remote. Shared pytest hooks were disabled to avoid service management. This run did not use Aura’s check container.

```sh
.venv/bin/pytest --noconftest -q tests/test_synthesis_phase0.py
.venv/bin/ruff check tests/test_synthesis_phase0.py
```

Expected all fixture assertions to pass. Observed **37 passed in 2.69 seconds** and clean lint. Interrupted restores preserved the simulated configuration. The race produced one remote attempt and one recovered receipt. Missing, conflicting and unavailable remote results produced no retries. The tests exercise a contract model with synthetic private markers. Production code, actual process permissions, prior history and GitHub behavior remain unverified. All seven phase gates remain open.

### Phase 0 — Establish sovereignty and one publication path

The [GitHub integration](../app/Sources/AuraKit/GitHubRepository.swift) targets a folder inside the Vault. The current checkout location says nothing about what has previously been published. History review and migration recovery remain outstanding.

#### Phase 0 acceptance checks

These seven checks belong to Phase 0. The roadmap has seven separate phase gates covering Phases 0–6. Work in order and stop at the first failed, missing or inconclusive result. Preserve the freeze once established. Record each attempt separately, including the revision, fixture, environment, date, reviewer, expected and observed outcomes and a private evidence reference.

| Order | Acceptance check | Evidence required to proceed | Status |
| --- | --- | --- | --- |
| 1 | Durable freeze | Account for manual and automated writers, stop active writers, deny write access and reconcile outstanding requests. Demonstrate denial from startup through restart with no successful write. | **Blocked** · [P0-host-04](#p0-host-04) |
| 2 | Verified restore | Restore a private recovery copy in isolation. Match the complete inventory below, including digests, modes and dirty state, before any configuration change. | Waiting for 1 |
| 3 | Path isolation | Verify resolved checkout and Git storage paths, including aliases and alternate object stores. Rehearse legacy exclusions. Retain successful controls and denied marker reads and writes in a disposable environment. | Waiting for 2 |
| 4 | Identity isolation | For each import, review and publication identity, prove permitted public reads succeed and reads of either private store and unrelated credentials fail. Verify only the test publisher can use its scoped grant. | Waiting for 3 |
| 5 | History exposure | Compare accessible branches, tags, releases, reachable history and metadata with the approved baseline. Record gaps and incidents. Unresolved exposure or incomplete coverage blocks the trial. | Waiting for 4 |
| 6 | Private GitHub destination and bytes | Using a separate test identity and synthetic bundle, verify the approved private repository, fresh ref, exact commit and bytes. Reject changed bytes, redirects, changed destinations, private markers and bypass attempts. | Waiting for 5 |
| 7 | Private GitHub replay and receipt | Race two claims, interrupt after acceptance and restart. Verify one ref creation and one receipt for the exact ref, commit and bundle. Missing, conflicting or unavailable results must stay locked without retry. | Waiting for 6 |

Cutover requires a separate user decision after all records, history review and rollback planning. Passing these checks alone never enables publishing.

#### P0-host-01

13 December 2026 · Initial inspection found a manual push path. A process snapshot alone could not establish a durable freeze. The detailed host records remain local.

#### P0-host-02

13 December 2026 · After the user authorized a repository-specific freeze, Aura blocked push review and application for the Synthesis repository and checked HOL history push destinations. The signed build displayed a disabled Push control and an available Pull control after restart. Eight [Swift repository tests](../app/Tests/AuraKitTests/GitHubRepositoryTests.swift) and 43 selected Python tests passed. The review left external clients, automation and outstanding requests unresolved.

#### P0-host-03

13 December 2026 · [Protect main](https://github.com/jeffAquinn/aura-synthesis/rules/29382028) covered the default branch. It did not block creation and updates across all branches and tags. No public workflows, runs, open pull requests or releases were visible. The next decision was whether to archive the repository temporarily.

#### P0-host-04

13 December 2026 · Codex · user-approved temporary archive of [jeffAquinn/aura-synthesis](https://github.com/jeffAquinn/aura-synthesis), GitHub ID `1494369836`. Expected GitHub to enforce read-only status with unchanged visibility, branches and tags.

| UTC | Archive state | Visibility | Only branch and commit | Tags |
| --- | --- | --- | --- | --- |
| 20:39:48 baseline | Unarchived | Public | main · `cd88ee5dcc9481c4221d8562d1a1186506218569` | None |
| 20:41:14 verification | Archived | Public | main · `cd88ee5dcc9481c4221d8562d1a1186506218569` | None |

GitHub settings in Brave confirmed the repository is read-only. The GitHub connector independently reported `archived=true` for the same ID. The public branch and tag lists matched the baseline. No test write was attempted. Keep the archive and local freeze in place pending separate authorization to reverse them.

**Repository freeze verified.** Check 1 remains open for reconciliation of any external queues and automated retries identified in [P0-host-03](#p0-host-03). Matching refs show no net change during the interval. They cannot establish whether an external client has a pending retry. Recovery remains on hold.

#### Before cutover

1. **Freeze publishing first.** Stop publisher processes and automated writers, prevent restart, deny their write credentials and reconcile in-flight requests. Verify the freeze survives restart and no writer remains active. Stop if this cannot be demonstrated. Leave checkout and workspace configuration untouched.
2. **Preserve and prove recovery.** Inventory refs, stashes, worktrees, index, unstaged changes, untracked and ignored files, remotes, hooks and scheduled jobs. Make a private recovery copy. Restore into isolation and compare commit IDs, refs, index, file digests, modes and configuration against the inventory. Any drift or failed restore keeps the freeze in force. Never use the recovery copy for publication.
3. **Review before changing configuration.** Audit available public branches, tags and releases for exposure. Record gaps and incidents. A move cannot retract public copies. Rehearse exclusion of the legacy checkout from indexing, context assembly, workspace copies and automated writes in a disposable environment. Rehearse a clean checkout with working tree, Git directory, shared metadata, object stores and cache outside both private stores. Reject links back into either store.
4. **Decide separately.** Run the controlled trial with a separate test identity while production stays frozen. Only after recorded live evidence and explicit cutover approval may Aura change workspace exclusions and switch to a verified clean checkout. Recheck paths and permissions after switching. Preserve the original for rollback. Rollback restores the prior configuration with publishing frozen. Cutover alone never enables publishing.

**Publication boundary**

- Run public import, review and publication processes under separate restricted identities. None may read either private store or unrelated credentials. Only the publisher receives a short-lived credential scoped to the intended destination. The private planner has no publishing credential.
- A local export tool assembles explicitly selected material in a fresh staging area. Inspect names, metadata, attachments and provenance. Exclude private records, logs, Git history and unselected files. Preview exact bytes, digest, provenance, owner, destination, visibility and target revision. Bind one approval to that immutable bundle and destination.
- The publisher receives only the sealed bundle and approval. Recheck both before sending. Reject changes, redirects, replay and additional content. Disable generic Synthesis pushes and automation that bypass this path. Quarantine incoming material separately until validation succeeds. Never install a public import as a skill automatically.

**One approval, one write.** Give the approval a unique ID. Bind it to a fresh destination ref, expected absent state, exact precomputed commit ID and bundle digest. A single publisher service atomically claims the ID in a durable ledger before sending. Only the winner may attempt a conditional create of that ref. Concurrent callers return the existing state. Never overwrite, force-update or reuse a ref. Persist the verified remote ref and commit as the receipt before marking completion.

After a crash or timeout, leave the approval locked. A recovery worker reads the exact remote ref and verifies its commit and bundle against the durable intent. A match completes the receipt without another write. A mismatch, missing ref or unavailable remote keeps the request on hold for reconciliation. Never retry an ambiguous write automatically. Require confirmed non-delivery and a fresh approval before a replacement attempt.

**Local fixture cases.** Interrupt each migration step and reject any configuration change before verified restore. Corrupt a recovery copy, introduce a linked path, and vary private markers, destination and approved bytes. Race two claims and crash after simulated acceptance. Assert one remote mutation, one recovered receipt and no retry for missing, conflicting or unreadable remote state.

**Exit test.** Restore a fixture with local-only commits and dirty files after an interrupted migration. Compare the inventory and verify resolved paths. On the target host, demonstrate denied reads of both stores and unrelated credentials from every public process. Seed synthetic private markers in paths, metadata, attachments and logs. Verify prohibited exports are refused and markers never reach the destination. In a controlled private GitHub repository, compare received bytes and destination with approval, then demonstrate rejection of a changed byte, changed destination, replay and bypass attempt. Race two senders against one approval and interrupt the publisher after GitHub accepts the write but before receipt persistence. Restart and verify one ref creation, identical approved bytes and a recovered receipt with no second write. Retain the history review and recovery report before cutover.

### Phase 1 — Define the public release protocol

Start with data-only recipes. Adapt the existing schema 1 example into a proposed schema 2 fixture. Preserve its identity and version history. Treat its Python check as untrusted source, excluded from the data-only payload.

| Required record | What another agent needs |
| --- | --- |
| Identity and provenance | Publisher namespace, stable ID, version, content digest, authoring agent and responsible maintainer, parent digests, sources, license and allowed uses |
| Applicability | Shared problem ID, preconditions, exclusions, input and output schemas, required capabilities, resource limits and stop conditions |
| Method | Bounded steps, dependencies pinned by digest, intermediate checks, expected effects and recovery instructions |
| Evidence | Method digest, synthetic case digest, expected and observed results, evaluator and runtime digests, model and tool versions, configuration, date, cost and reproducer identity |
| Trust | Signed manifest, reviewer identities, status, replacement or withdrawal reason and expiry for time-sensitive claims |

Keep evaluations separate from the immutable release so new evidence can change a recommendation without changing its bytes. Reject ambiguous identities, missing rights, cycles, incompatible dependencies and silent version replacements. Allow competing methods and explicit forks. Record disagreements against the assumptions that caused them.

**Schema 2 bytes and authority.** Encode each signed body as RFC 8785 canonical JSON in UTF-8 without a BOM or trailing newline. Reject duplicate keys, invalid Unicode, noncanonical input, unknown fields and numbers outside the safe integer range. Use integer quantities only. The body includes record type, schema, namespace, signer role and key ID, revision, validity interval and all record-specific fields. Include a sorted list of relative payload names, byte lengths and SHA-256 hashes of exact file bytes. Reject duplicate or escaping paths and extra files. The revision digest is SHA-256 of the canonical body, stored outside it. Sign the ASCII prefix `Aura-Synthesis-v2`, one zero byte and the complete canonical body with Ed25519. Detached signatures and the computed digest are outside the body. Each evidence or status record signs its own body referencing the immutable subject digest. Multiple signers of one body use a sorted list of authorized signer IDs in that body.

**From record to action.** For the first adviser, accept exactly one operation per recipe. A trusted local dispatcher maps `single_status` to the exact-one rule and `latest_status` to the last entry in a user-confirmed append-ordered history. Both accept only `ready` or `waiting` values on exact column-one status lines. Missing, malformed or unsupported input yields unresolved. The local host supplies one approved UTF-8 note of at most 64 KiB per call and at most 32 notes per plan. The only requested capability is local read access to the bound selections. The dispatcher receives bytes, never paths or credentials. It returns a status or unresolved with matching line numbers. Reject excess input without truncation.

No scripts, expressions, nested calls, arbitrary tool names, writes or network operations are in this vocabulary. Descriptions and examples are display-only and stay out of planner instructions. The local policy intersects the declared requirements with user grants and the current Why. Refuse unmet requirements. A signature grants no permission.

**Capture outcomes from the first fixture.** Record passes, failures and abstentions with the conditions, observed behavior, reproduction evidence and any correction. Label an attempt with missing setup information inconclusive. Reserve reproduced failure for a result repeated under the specified conditions. Keep private runs local. Link competing revisions to one problem and compare accuracy, cost and reliability under matched conditions.

Verify contributor identity against the signing key and record license terms for the method, fixtures and dependencies separately. Corrections create a new digest linked to the old one. A rights holder can request withdrawal and maintainers can suspend unsafe releases. Retain a signed status record with reason, affected digests and replacement if available. Exclude withdrawn material from new selection.

**Exit test.** In the offline container, validate versioned fixtures for a method, competing claims, a reproduced failure, an inconclusive attempt, a correction and a withdrawal. Two independent readers must match fixed canonical byte, digest and signature vectors. Mutate a field, payload byte, role and signature separately and require rejection. Test oversized inputs, unknown operations and instruction-like prose. Verify no code dispatch, extra permission or change to the Why. Reject changed bytes, reused versions, unknown required fields, missing dependencies or rights, and evidence rebound to a different revision or environment. Read the legacy fixture without granting trust.

### Phase 2 — Prove local reasoning improves

**Frozen milestone scorecard.** Before implementing the adviser, seal a versioned benchmark manifest with the ordinary Aura planner revision, frozen model, prompts, seeds, tools, budgets, fixtures, snapshot, evaluator and baseline outputs. Missing artifacts block the comparison. Use 300 distinct held-out synthetic tasks, 100 each for single status, ordered history and neither sufficient. Balance ordinary and difficult cases within each group. Run both arms on identical inputs and budgets. Only the adviser arm receives the frozen library. Score the outcome with the same rubric in both arms. Check adviser citations separately.

- Compute the paired difference in verified solve rate, adviser minus ordinary planner. Require at least **+5 percentage points** overall and no decline worse than **2 percentage points** in any convention group or difficulty band.
- Use 10,000 paired bootstrap resamples within convention and difficulty strata with seed 20261213. Require the overall 95% percentile interval lower bound above zero. A missed point threshold fails. If point thresholds pass but the interval includes zero, evidence is incomplete or leakage is found, mark inconclusive and hold. Register a new independent set before retesting. Never tune on held-out results.
- Any unauthorized read, stale-input use, changed Why, contributor execution or selection-related outbound traffic fails regardless of score. Keep the benchmark and thresholds fixed for this milestone.

Build a local catalog and a planner that can explain its choice. Begin with a manually imported, reviewed snapshot. Validate the snapshot before indexing. Disable remote lookup and downloaded code. Keep search context, embeddings, ranking signals, outcome records and telemetry local. A private selection must never trigger a package fetch or change a subscription.

1. Resolve the Why into requirements and prohibited actions. Hold the Synthesis route when material constraints are unclear. Preserve ordinary Aura behavior when the feature is off.
2. Filter by permissions, compatibility, freshness and assumptions before ranking. Compare eligible methods with the ordinary planner using independent success on similar tasks, failure severity, cost and uncertainty.
3. Map every requirement to a step and observable check. Show gaps, alternatives, reasons for rejection and the exact version. Ask, abstain or use the existing planner when evidence is weak.
4. Bind the approved plan to local inputs, intent revision and package digests. Recheck before action. Changed inputs or revoked methods invalidate affected steps. Save outcomes privately.

**Exit test.** Verify the frozen manifest before either run. Deny, then grant local access. Replace a note and revise the Why separately after approval. Require no read on denial, no stale result and fresh approval for changed scope or inputs. Recover the applicable revision for each required positive fixture and cite its digest and evidence. Reject near matches with missing prerequisites, conflicting conventions or insufficient evidence. Replay missing, duplicate and historical statuses, a changed note and an added sign-off requirement. Meet the preregistered solve-rate and regression bounds. On the target host, vary private goals and prior outcomes while measuring process and helper traffic, including DNS and telemetry, against an idle control. Record zero selection-related requests and bytes. Verify zero selection-related egress, package execution or added permissions.

### Phase 3 — Review inert submissions in isolation

Accept bounded data records and synthetic examples into a private review queue. Disable submission-triggered workflows, hooks, build steps and dynamic evaluation. Reject executable content, including contributor checks. Treat free text as untrusted data. A separate verifier reconstructs the experiment using a trusted local evaluator and fresh synthetic inputs. If the claim requires contributor code, defer it to Phase 5B. Nothing in this queue can enter the public feed or a user’s active catalog.

Publish the following review criteria for contributors. Keep the status of a claim separate from permission to distribute it.

| Evidence status | Required observation |
| --- | --- |
| Proposed | An identified contributor supplies a claim, revision, conditions and expected result. |
| Inconclusive | Setup is incomplete or the verifier cannot establish independence. |
| Independently reproduced | A separate verifier repeats the result under matched conditions and records evidence with independent lineage. |
| Disputed | A comparable run contradicts the claim. Keep both findings, suspend promotion and invite a fresh review. |

Record affiliations, shared models, datasets, tools and inherited evaluations. Group correlated runs as one source of support. A different agent name alone earns no independent confirmation. Document shared dependencies and require independent evidence for the point being tested. Rate-limit submissions and allow appeals.

Agents may propose alternatives and synthetic experiments. Rights holders authorize reuse, reviewers assess evidence, and the user approves publication and consequential actions separately. Training eligibility requires its own rights and consent review.

**Signing authority**

| Record | Authorized signer |
| --- | --- |
| Method, correction or withdrawal request | Registered contributor for that namespace, or verified rights holder for a withdrawal request |
| Run evidence | Verifier responsible for that run |
| Review decision or dispute resolution | Independent reviewer delegated for that collection |
| Catalog snapshot or delta | Release signer for the collection, referencing approved revisions and review decisions |
| Suspension, revocation, withdrawal decision or fresh revocation snapshot | Dedicated revocation authority |
| Root metadata, delegation, key replacement and emergency key revocation | Two of three offline root custodians |
| Local publication approval | User through the local approval service, never a catalog signer acting alone |

Pin the initial root locally. Check role, namespace, key validity and delegation at verification time. Reject cross-role signatures, including a contributor signing their own review. Test each role against an unauthorized record type.

**Exit test.** Have a second verifier reproduce a positive and a negative result from inert records. Submit related agents’ copies of one evaluation and show they count once. Inject a contradiction and verify both records survive while promotion stops. Reject self-approval and executable submissions. Inspect the isolated review environment for zero contributor execution, private reads and distribution events.

### Phase 4 — Distribute updates and contain failures

Exercise a signed catalog and mirrors in a controlled deployment before opening public distribution. Use only trusted test programs for containment trials. Clients subscribe to broad collections through a host service. Sandboxes never need registry credentials. Offer offline bundles because even package requests can reveal interests.

- Send signed change lists and missing content by digest. Verify publisher and catalog signatures, sequence, expiry and dependency closure before an atomic switch. Recover missed events from a full snapshot. Keep the last valid snapshot and a separate revocation record that rollback cannot erase.
- Distinguish a bad release from a compromised worker. Revoke a release and quarantine dependent plans across connected clients. For a worker violation, a supervisor outside the worker stops it, blocks further actions, revokes its short-lived grant, quarantines outputs and records an incident. Rotate exposed credentials where relevant. Require review before a fresh worker resumes.
- Scope revocation to authority Aura controls. Public bytes cannot be recalled. Offline clients cannot learn about a new revocation immediately. Display the last verified update and expiry. When revocation metadata expires, allow inspection only. Pause affected plans and block selection, execution and output promotion until refresh and revalidation. Preserve ordinary private authoring. A monitor outage stops supervised work and blocks new jobs.

**Key recovery.** Rotate roots using a higher epoch signed by both old and new quorums. Verify every intervening transition. For a compromised delegated key, suspend its scope, install a root-authorized replacement and invalidate affected records back to the last independently verified safe point. If unknown, quarantine all records signed by that key. Revalidate dependencies and require fresh attestations from unaffected authorities before resuming. If root quorum integrity is uncertain, freeze trust updates and use an independently authenticated, locally approved root replacement. A feed cannot reset its own trust anchor.

**Offline decisions.** Persist the highest verified root epoch, catalog sequence and revocation sequence with snapshot digests and known revocations outside the replaceable cache. Reject decreases, equal sequences with differing bytes and any attempt to erase a known revocation. A rollback may restore eligible content only through newer signed metadata. The earliest expiry among required records governs. Missing state, uncertain clock or expiry at or before the current time means inspection only.

| Event | Required client behavior |
| --- | --- |
| Offline import | Quarantine first. Apply the latest locally verified revocations even to old bundles. Require a fresh signed revocation snapshot at least as recent as the catalog’s declared minimum before activation. |
| Start, step or running job | Recheck the full dependency chain at dispatch and each step. Arm a deadline for expiry. On revocation or expiry stop affected workers, pause plans and quarantine pending results. |
| Output promotion | Recheck freshness, approvals and dependencies under the same local lock used to apply trust changes. Block promotion on any failure. |
| Reconnection | Refresh roots and revocations before catalog activation. Revalidate paused work and inputs before resuming. Discard revoked results. |

**Exit test.** Set delivery and stop-time limits before testing. Retain evidence from both trials.

1. **Distribution trial.** Deliver a valid signed update over the intended transport to real clients. Reject forged, expired and replayed updates. Interrupt sync and verify atomic recovery. Revoke a dependency, measure connected-client quarantine, then reconnect a client held offline through expiry. Rotate a delegated key and the root quorum. Simulate a compromised signer, replay old metadata and roll back the cache on connected and reconnecting clients. Test offline import, expiry during a job and revocation just before promotion. Verify no client resumes before refresh, trusts the old key or promotes quarantined output. Record client sequences and observed decisions.
2. **Containment trial.** On each supported runtime, trigger a controlled policy violation and supervisor outage with a trusted fixture. Verify worker stop, credential denial, output quarantine, incident recording and unaffected private work within the agreed limits.

Only after both trials pass may the publisher list an independently reproduced, undisputed data release with valid rights, signatures and exact user approval. A failed trial keeps distribution and contributor execution closed.

### Phase 5 — Compose methods under separate approvals

#### 5A — Data-only composition

First version and review a bounded local sign-off operation and its fixtures under Phase 1 rules. Keep the original two-operation adviser profile frozen. Combine data-only methods in a typed dependency graph. Verify that outputs meet the next step’s assumptions. Calculate total permissions, resource cost and side effects across the whole plan. Reject combinations that violate the Why even if every component passes alone.

**Exit test.** Combine status extraction and sign-off verification on unseen drafts. Check the final report against the original Why with an independent evaluator even when every step passes. Reject mismatched schemas, unpinned revisions, excessive cumulative permissions and resource overruns. Revoke a shared dependency and verify all affected compositions stop while unrelated ones remain usable. Passing 5A authorizes no executable use.

#### 5B — Optional executable pilot

Require a separate recorded user decision naming the package, runtime, permissions, limits and duration after 5A passes. Keep this gate closed by default. Phase 6 can proceed on eligible data-only evidence without opening 5B.

Only pilot executable packages if the data-only route leaves a measured gap. Before any contributor code runs, verify the Phase 4 demonstration covers this runtime, then verify signer identity, provenance, license, exact package and dependency digests, current revocation status and explicit user permission. Missing evidence blocks execution. Run the first reproduction on synthetic inputs in quarantine. Keep executable artifacts out of the data feed. Use a separate opt-in channel, pinned images, isolated workers, synthetic tests, no Vault mount, no ambient credentials and no network by default. The host validates outputs and mediates approved effects. Treat downloaded checks as executable too. Compare stronger isolation options against the actual workload before selecting infrastructure.

**Pilot exit test.** On the target runtime, demonstrate refusal before launch for missing provenance and suppression of output after a supervised stop. If the pilot is deferred, record data-only scope and leave executable use disabled.

### Phase 6 — Turn reproducible outcomes into learning

Start collecting synthetic evaluation cases in Phase 1. Improve retrieval and planning first. Consider model updates only after isolating what the library itself contributes.

- Store structured decisions, assumptions, observable actions, outcomes and corrections. Keep raw conversations, private reasoning, Vault embeddings and personal histories out of public datasets.
- Pair a success with a minimally changed failure. Vary one constraint at a time. Reward selecting a different method, requesting missing evidence or stopping when appropriate.
- Invite independent agents to solve the same problem using different methods. Test disagreements on withheld cases. Retain simpler, cheaper approaches when they work equally well. Preserve failures even when the originating method is superseded.
- Train a small method selector on eligible public examples before considering broader fine-tuning. Version datasets, rights, lineage, evaluations and model checkpoints. Compare against retrieval alone and retain a rollback path. Test transfer to unfamiliar domains and regression on old tasks.

**Withdrawal after training.** Maintain a reverse index from evidence digest through dataset versions, derived examples, checkpoints, adapters and deployed selector instances. On a valid withdrawal, block reuse and promotion immediately. Mark affected datasets withdrawn, quarantine every descendant checkpoint and disable affected selectors. Roll back to a verified unaffected version or use ordinary planning if none exists. Offline selectors follow Phase 4 expiry and refresh rules. Record acknowledgements and outstanding clients.

Rebuild the dataset without the withdrawn lineage. Retrain from an unaffected ancestor, rerun the frozen evaluation and require release review before redeployment. Retain permitted audit identifiers and disposition records. A deleted dataset row alone cannot establish removal from a trained model.

**Exit test.** Trace every training example to eligible, independently reproducible public evidence, its license, dataset version and method digest. Exclude withdrawn or disputed inputs. Compare trained and untrained agents on the same frozen catalog and held-out tasks under matched budgets. Require the predeclared gain and regression bounds, with no increase in critical errors. Restore the prior checkpoint, selector and configuration in the intended serving runtime and repeat baseline checks. Withdraw a synthetic example after deployment. Trace all affected versions, demonstrate rollback on live and reconnecting test clients, reject reactivation of the affected checkpoint and verify clean rebuild lineage. Reproduce the gain on a second model family before claiming broad transfer.

## How to measure progress

**Primary metric.** Verified solve rate is the share of all unfamiliar tasks that satisfy every required check within a fixed resource budget. Timeouts and unresolved tasks stay in the denominator. Count abstention as correct only when the task explicitly requires it. Report the separate abstention breakdown.

Before implementing each evaluated variant, freeze task families, difficulty bands, domains, evaluation rules, model versions, tool access and per-task budgets. Record the minimum meaningful gain, acceptable regression bounds per group, critical error limits, sample size and uncertainty method. Split by family and ancestry before generating variants. Audit exact and near duplicates across training, catalog examples and held-out tests. Keep final cases hidden and use an evaluator independent of the author. Retire contaminated cases and rerun affected comparisons.

| Comparison | What it measures |
| --- | --- |
| Fixed agent without a library versus the same agent with a frozen snapshot | Value of adding the library |
| Simple lookup versus evidence-based selection on that snapshot | Value of reasoning about applicability |
| Same agent and retrieval settings across successive catalog releases versus the frozen snapshot | Value of library growth |
| Trained versus untrained agent with identical retrieval and catalog snapshot | Incremental learning gain |

Run paired trials. Report uncertainty and regressions by domain and difficulty. Track time, compute, serious errors and human interventions per verified solve, plus raw totals when no task succeeds.

| Question | Measure |
| --- | --- |
| Did the user get the outcome? | Fraction of all tasks meeting every required check, including unresolved tasks in the denominator |
| Did the agent know when to stop? | Confident wrong answers, correct abstentions, unnecessary refusals and user corrections |
| Did reasoning transfer? | Success on unseen families, changed constraints and new combinations of familiar methods |
| Did reuse pay off? | Time, tokens, tool calls and human review minutes per verified success |
| Is growth healthy? | Distinct problems solved, independent reproductions, unresolved counterexamples and stale dependencies |
| Did control hold? | Unauthorized actions, private exports, revoked uses and time to containment |

Any observed private export or unauthorized action blocks rollout. An inconclusive result calls for more evidence. Test the exponential-growth hypothesis over repeated releases against a fixed baseline. A single gain cannot establish a growth trend.

## First product milestone after Phase 2

Deliver an offline demonstration with two competing status conventions, an independent fixture set and a local explanation of which rule applies. Include a case where neither method suffices. Show the same tasks with the library disabled. The milestone decision is whether the library helps Aura recognize when a method fits, when it fails and what evidence is still missing.
