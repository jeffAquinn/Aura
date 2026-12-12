# Resolve Why in ordinary Aura Plans

The offline skill returns source-linked purposes and one proof obligation per constraint. A resolved record qualifies for planning. Each action still goes through Aura's usual approvals.

Set `AURA_INTENT_MODE` before starting the server.

| Mode | Behaviour |
|---|---|
| `off` (default) | Keep the ordinary planner. The approved standalone skill is still available. |
| `advisory` | Offer the local planner goals and constraints. Report missing intent or coverage without preventing an ordinary proposal. |
| `enforce` | Require a resolved trace and a verified plan before starting eligible Mac plans. Missing skills, unsupported routes, unknown files, gaps and stale evidence hold the plan. |

For example, try “Plan: Read notes.md so that edits are traceable” in a test Vault. The card lists the purpose, C1 and the step that covers it. If the request lacks a purpose, use the exact Purpose prefix in Aura's question to attach an answer to the same local trace. A conflicting request requires a revised plan. Stop stays available even if a record is damaged.

## Scope at Phase 3

- Direct conversational answers remain available. Create, Trinity, Neo, public sharing and route scoring are outside this integration.
- Enforcement is conservative. Name exact relative files and operations. The automatic path accepts file actions with a recognized operation and one explicit path per step, plus thinking and human review. Other tools, Python checks and unguarded exclusions need a different plan. A review must quote the obligation it covers.
- The skill recognizes explicit English purpose clauses and selected conflicts. It cannot establish arbitrary motives or factual feasibility. Structured constraints can specify a shared scope and a predicate with `op` of `require` or `forbid` plus `tool`, or `gt`, `ge`, `lt`, `le` or `eq` plus `unit` and `value`. Use distinct scopes for different audiences, metrics or time windows. Suggested links remain unconfirmed.
- Standalone tool output can be shortened for display. The server reads the sandbox's JSON directly and validates it independently. Skill code and tests run inside Workshop only.
- For read and list steps, the server compares Vault file identity, size and timestamps with the proposal. A change before approval invalidates the proposal. Later changes hold the affected steps and their dependents. Plan status lists the stale steps. This conservative check can also flag an intentional edit to a previously read file. Stop and request a new plan against the updated inputs.
- The server keeps masked source excerpts and immutable revisions in `<data_dir>/intent/<vault-id>/<trace-id>/<revision>.json`. The project key derives from the configured Vault root. The audit chain anchors each digest. A new revision invalidates older approvals. Missing or changed files require a new plan. Turning enforcement off pauses old bound work until it is stopped or enforcement is restored.

The implementation lives in `src/aura/intent.py`, `intent_store.py`, `cfo.py` and `intent_plans.py`. Run the host checks with `uv run pytest -q tests/test_intent*.py tests/test_cfo.py tests/test_creative_path.py tests/test_plan_tools.py tests/test_plans.py tests/test_path_planner.py --basetemp /private/tmp/aura-pytest-intent` and the release gate with `scripts/verify.sh`.
