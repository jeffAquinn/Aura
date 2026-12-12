# Resolve Why in Aura Plans and Create

The offline skill returns source-linked purposes and one proof obligation per constraint. A resolved record qualifies for planning. Each action still goes through Aura's usual approvals.

Set `AURA_INTENT_MODE` before starting the server.

| Mode | Behaviour |
|---|---|
| `off` (default) | Keep the ordinary planner. The approved standalone skill is still available. |
| `advisory` | Offer the local planner goals and constraints. Report missing intent or coverage without preventing an ordinary proposal. |
| `enforce` | Require a resolved trace and a verified plan before starting eligible Mac plans. Missing skills, unsupported routes, unknown files, gaps and stale evidence hold the plan. |

For example, try “Plan: Read notes.md so that edits are traceable” in a test Vault. The card lists the purpose, C1 and the step that covers it. If the request lacks a purpose, use the exact Purpose prefix in Aura's question to attach an answer to the same local trace. A conflicting request requires a revised plan. Stop stays available even if a record is damaged.

## Ordinary Aura Plans

- Direct conversational answers remain available. Public sharing remains outside this integration.
- Enforcement is conservative. Name exact relative files and operations. The automatic path accepts file actions with a recognized operation and one explicit path per step, plus thinking and human review. Other tools, Python checks and unguarded exclusions need a different plan. A review must quote the obligation it covers.
- The skill recognizes explicit English purpose clauses and selected conflicts. It cannot establish arbitrary motives or factual feasibility. Structured constraints can specify a shared scope and a predicate with `op` of `require` or `forbid` plus `tool`, or `gt`, `ge`, `lt`, `le` or `eq` plus `unit` and `value`. Use distinct scopes for different audiences, metrics or time windows. Suggested links remain unconfirmed.
- Standalone tool output can be shortened for display. The server reads the sandbox's JSON directly and validates it independently. Skill code and tests run inside Workshop only.
- For read and list steps, the server compares Vault file identity, size and timestamps with the proposal. A change before approval invalidates the proposal. Later changes hold the affected steps and their dependents. Plan status lists the stale steps. This conservative check can also flag an intentional edit to a previously read file. Stop and request a new plan against the updated inputs.
- The server keeps masked source excerpts and immutable revisions in `<data_dir>/intent/<vault-id>/<trace-id>/<revision>.json`. The project key derives from the configured Vault root. The audit chain anchors each digest. A new revision invalidates older approvals. Missing or changed files require a new plan. Turning enforcement off pauses old bound work until it is stopped or enforcement is restored.

The implementation lives in `src/aura/intent.py`, `intent_store.py`, `cfo.py` and `intent_plans.py`. Run the host checks with `uv run pytest -q tests/test_intent*.py tests/test_cfo.py tests/test_creative_path.py tests/test_plan_tools.py tests/test_plans.py tests/test_path_planner.py --basetemp /private/tmp/aura-pytest-intent` and the release gate with `scripts/verify.sh`.

## Create sessions in Phase 4

New sessions use the server's intent mode. In advisory mode Trinity gets a masked summary when available. In enforce mode keep `resolve_why` selected on the blueprint. Without a blueprint, provide the objective directly to Trinity. An incomplete goal prompts a question on the plan card. **Update intent** saves the answer. Ask Trinity to plan again and review the new card. A replacement objective starts a linked trace. A clarification advances the existing revision.

Trinity should quote each requirement in the Goal or Acceptance of an implementation ticket. Include Non-goals, one Check and exact Vault-relative files or directories ending in a slash. Fence multiline commands. The acceptance ticket covers the whole goal. Each ticket inherits the exclusions. Forwarding a single handoff also requires an Expected failure of 12–300 characters and opens a one-ticket card. Only the latest unchanged handoff is eligible. Older app versions can deny a bound proposal. Approval requires the new card.

The mapping checks quoted requirements and literal paths. Reviewers still judge whether the work and tests meet the stated purpose. An updated skill selection, damaged trace, changed ticket or expanded scope can stop execution. Use a fresh plan for revised work. Denying files stays available. Review overrides are recorded as unreviewed. The ordinary file and Push decisions still apply.

The server keeps the approved plan in `hol-sessions/<session>/plan.json` and its linked workflow in `workflow.json` under the data directory. Session cleanup retains workflow files in `hol-workflows/<session>/`. Follow the reference from a workflow or `ships.json` to the separate masked intent record. The planner receives a summary and the reviewers receive the relevant ticket obligations. The private record stays outside the Developer workspace.

## Choosing a route in Phase 5

With a resolved intent, the local planner can return one plan and up to three complete alternatives in the same response. Aura checks the tools, file scope, Vault restrictions, dependencies and requirement coverage of each proposal. A missing first input blocks a read. An unavailable step disqualifies its entire route. When enforcement is on and nothing qualifies, Aura reports the blocker and opens no card.

Aura compares eligible routes in this order.

1. Cover more confirmed preferences. Hard requirements already apply to every eligible plan.
2. Prefer stronger proposed checks. For each requirement, Aura takes the strongest check and compares the weakest requirement across plans. A specific content, count or existence check ranks above tool success, which ranks above a judgment. The check still has to run.
3. Prefer more reversible work. Folder creation adds one risk point, a write adds two and deletion adds three. Lower totals win.
4. Prefer fewer planned tool calls. Unknown counts sort last. Comparable verified runtimes can break a tie. The planner cannot supply timings and Aura does not use sandbox outcome history.
5. Break ties by a stable digest of the proposed plan.

The audit event `plan_intent_routing` records candidate IDs, exclusions, estimates and the deciding comparison. In enforce mode the approval card shows the choice and the server binds the comparison into the ticket. A failed step pauses the route. Repeat the explicit Plan request to compare fresh alternatives and review a replacement card. Denying a step stops the plan. Aura never switches routes automatically.

The ranking code lives in `src/aura/intent_routing.py`. Accepted read recipes can fill unused slots in the four-route limit under Phase 6.

## Private Synthesis in Phase 6

Packages live under `<data_dir>/synthesis/<vault-id>/<package-id>/<version>/`. Each version contains a manifest, a copy of the masked intent record in `resolution.json`, and `evidence.json`. Aura publishes the directory atomically, then anchors the manifest digest in its audit chain. An interrupted write with no anchor cannot be used. Retrying the same submission or decision uses the same version. The original evidence stays in private storage after session cleanup.

### What Aura keeps

- **Reviewed code.** When you allow every file in an intent-bound Ship, Aura checks the passed tickets, three independent verdicts per ticket, final checks, snapshot and landed files. A successful review and your Ship decision qualify the package for acceptance. Partial, delegated and unreviewed Ships do not qualify. A storage failure after Ship leaves the applied files alone. Reuse requires the original anchored workflow and the Ship record when there is a commit.
- **Read recipes.** A completed intent-bound plan with only `read_file` steps, recorded calls, passing checks and proven goal criteria can become a verified recipe. It stores the plan and evidence references without the tool results. You must accept it before routing can use it. The objective, context, goals, matrix and input file identities must match. Before approval Aura compares metadata without opening the inputs. Aura reruns the ordinary checks, presents a new plan card and checks the recipe again before dispatch. Retiring the recipe invalidates an outstanding card. Recipes never contain a write or a command.
- **Research.** Submit local citations against a resolved intent. A finding is an observation, hypothesis, analogy or counterexample (`counterevidence`). Quote each source exactly. An analogy must cite every named source. Aura checks provenance and keeps contrary findings visible. You judge whether the conclusion follows from the passages. Acceptance records that decision.

### Local review

Run these commands from the checkout with the same data, Vault and audit settings as Aura. The command is for the local operator and is unavailable to the model. Use the full package ID from `find`. Inspect the current version before confirming its digest.

```sh
uv run python -m aura.synthesis find
uv run python -m aura.synthesis inspect "$id"
uv run python -m aura.synthesis verify "$id"
uv run python -m aura.synthesis inspect "$id"
uv run python -m aura.synthesis accept "$id" --confirm "$verified_digest"
uv run python -m aura.synthesis dependents --source notes.md
uv run python -m aura.synthesis markdown "$id"
uv run python -m aura.synthesis supersede "$id" --confirm "$accepted_digest"
```

Use `verify` only for candidates. Read recipes already start review at verified. The digest for each decision is `reference.digest` from the latest inspection. The Markdown command prints a preview. Saving a copy in the Vault goes through Aura's ordinary approved write. There is no automatic Vault export or public sharing.

To submit research, pass a JSON object on standard input to `uv run python -m aura.synthesis research`. Copy the full `ref` from the approved plan's `intent.reference`. Use an exact reference from `find` for each accepted parent, keeping only its project, id, version and digest. The following example assumes the intent names both files and the passages exist.

```json
{
  "ref": {"project": "<vault-id>", "trace": "<trace-id>", "revision": 1, "digest": "<intent-digest>"},
  "topics": ["feedback"],
  "kind": "analogy",
  "finding": "Both examples describe feedback, but the mechanisms may differ.",
  "citations": {"physics.md": "The circuit oscillates.", "psychology.md": "The response repeats."},
  "counterevidence": ["The second account contains no timing measurements."],
  "parents": []
}
```

### Reconciliation and quarantine

Parents must be accepted under the same intent revision. The library limits each package to eight parents, six dependency levels and 48 distinct packages per verification. It checks sources and evidence at promotion and reuse. A changed source, revised objective or retired dependency requires reconciliation. Submit updated evidence against the current intent. Broken hashes, absent logs, linked paths and missing evidence quarantine the affected packages. These are computed statuses. They do not rewrite history.

`Synthesis.find` indexes by project, topic, root, trace, workflow, ticket, commit, matrix and source. Use `dependents` for indirect dependencies. A lookup returns references for inspection. Only `reuse` returns a revalidated accepted package. Run `uv run pytest -q tests/test_synthesis.py` for the private library checks.

## Phase 7 release checks

The default stays `off`. Use separate test configurations for `off`, `advisory` and `enforce`. Restart Aura between mode changes. Ordinary plans keep the mode they started in. Earlier records without a mode use their existing binding, if present. The Create session keeps its original mode. Turning enforcement off stops new bindings and pauses existing bound actions. Stop remains available. Restoring enforcement still requires current evidence.

For the public API case, use “Create a public API that responds in under 100 ms at p95 and 50 requests/s so that previews stay responsive”. The host splits public access and response time into separate hard requirements for this explicit form. Without the measurement conditions Aura asks for percentile and load. It never assumes a real-time purpose. `latency_passes` compares a supplied measurement only at the matching percentile and request rate. It does not benchmark a service. At the stated load, 99.9 ms passes and 100 ms fails.

The Create card lists affected ticket numbers from the old proposal after a revision. Both forwarding and Trinity approval recheck the latest record. A new exclusion affects the entire proposed ticket set. A missing, duplicated or wrongly attributed approval blocks dispatch and reuse of the corresponding Ship evidence.

### Reproducing the evidence

Run from a checkout named `Aura` so the Vault project and live skill registry resolve correctly. Use a new local directory outside the Vault for each Workshop replay.

```sh
uv run python scripts/check-live-skills.py
uv run python scripts/check-skill-alignment.py
uv run python scripts/check-intent-release.py /private/tmp/aura-release-evidence-01
uv run pytest -q -s tests/test_intent_flow.py
scripts/verify.sh
```

The replay uses the approved image without networking or a Vault mount. It runs the skill tests and checks five synthetic resolutions against `tests/fixtures/intent/release.json`. The output directory holds `workshop.json`, `release.json`, the local audit chain and each masked revision. The release report pairs expected and observed status with the trace, revision, digest, elapsed milliseconds and evidence path. These synthetic IDs are fixed for comparison and stay outside the live store.

The host tests use scripted responses and temporary roots. They follow a Ship through cleanup in both directions, reject stale approvals on both routes, and exercise rollback. For each mode the tests print elapsed time to the first decision, the number of clarification questions and whether a card opened. A complete read request reaches a card in all three modes. For a missing purpose, advisory asks and offers a card, while enforcement asks and holds the plan. These timings include local test overhead and exclude model inference. The release checks do not enable enforcement on a live installation or publish any evidence.
