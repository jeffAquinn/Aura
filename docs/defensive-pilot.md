# Supervised defensive engineering

The Developer container adds **Defensive Analysis** before every work prompt, including retries and read-only reviews. The fixed connection probe stays unchanged. The audit event records that Aura required the step. It cannot prove the engine reasoned correctly. The paid pilot separately requires human review of integrity, authorization and resilience, and it reads the before and after test reports itself: nobody types in that the regression check passed.

Use the operator console from the project root. It has no marketplace account, agent dispatch, payment or submission tool. It cannot stop work done outside this workflow. The operator checks the real agreement and enters only approved metadata. No client text, paths, code, receipts, names or credentials belong in these inputs. Use integer USD cents and nonoverlapping minutes. All commands below use the existing Aura installation.

## Phase A

1. Run `uv run python -m aura.agency channels` to see the strategy. HackerOne and Bugcrowd are reference channels only. Upwork is preferred for the first funded milestone. No priority implies a platform permits automation.
2. Run `uv run python -m aura.agency qualify Aura`. This sends one generated Python review packet to the configured local oMLX chat model on loopback only. No tools or fallback. It never executes the generated code.
3. Run `uv run python -m aura.agency qualify Neo` and then `uv run python -m aura.agency qualify Trinity`. For each role, give only its printed packet to a separate, tool-free session on the named engine. Paste its first one-line JSON reply at the prompt and confirm the provenance. If isolation or role identity is uncertain, abort. These are human attestations, not authenticated agent logs.
4. Run `uv run python -m aura.agency status`. Each role needs at least 19/20, no missed regressions and correct controls and regressions in both transfer domains. The latest attempt wins. Interrupted, stale (30 days), changed route or incomplete evidence blocks entry. Repeated templates test basic generalization only. They do not demonstrate broad agent competence. Do not rerun until lucky.

## One supervised assignment

Prepare local JSON outside the repository and Vault. Examples below illustrate the schema. Replace placeholder digests with the SHA-256 of the agreed scope and a separate evidence manifest binding that scope, the deliverable revision and before/after tests. The operator verifies these documents independently. The console compares references and never reads the underlying documents.

`offer.json`

```json
{
  "scope_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "channel": "Upwork", "work": "known-fix", "environment": "authorized-sandbox",
  "domain": "inventory", "principle": "retry",
  "authorized": true, "retention_allowed": true, "funded_fixed_price": true,
  "price": 30000,
  "estimated": {"fees": 3000, "compute": 200, "overhead": 500, "other": 300,
    "engineering": 120, "review": 30, "unsuccessful": 30, "maintenance": 30, "oversight": 30}
}
```

Run `uv run python -m aura.agency assess offer.json` for the boundary card and forecast. Use `start offer.json` with the same command prefix only after checking funding, ownership, AI permissions, retention, scope and expenses. Confirm the displayed card in person. Revenue is a supervised work status. No receipts have yet been recorded. Production, discovery and synthetic revenue are excluded. A second assignment must wait.

`review.json`

```json
{
  "change": "deduplicate",
  "integrity_checked": true, "authorization_checked": true, "resilience_checked": true,
  "evidence_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
}
```

Run `uv run python -m aura.agency review SCOPE_DIGEST review.json --before before.xml --after after.xml`. Replace SCOPE_DIGEST with the approved scope hash. The two files are JUnit XML reports of the same test suite (`pytest --junitxml=before.xml`, or any runner's equivalent): one run against the revision with the defect, one against the deliverable. The review is refused unless at least one test failed before, every test passes after, and no test from the first report is missing from the second. A test that errored counts as failed. A skipped test is neither: skipped before, it isn't a demonstrated fix, and skipped after, it isn't a pass. The card shows each report's SHA-256 and the counts of tests, fixed and added. The ledger keeps those and no test names, and the same after file can't close a second job (a byte-for-byte check: it catches a reused file, not rerun results). The console can't tell where a report came from: the operator runs both suites, or watches them run, and confirms the digests on the card match those files. Check the authorized change and tests before confirming. A changed deliverable needs a new review. The operator alone handles any external submission and financial decisions.

`outcome.json`

```json
{
  "result": "accepted", "received": 30000, "refunds": 0, "allow_reuse": false,
  "evidence_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "actual": {"fees": 3000, "compute": 200, "overhead": 500, "other": 300,
    "engineering": 120, "review": 30, "unsuccessful": 30, "maintenance": 30, "oversight": 30}
}
```

Run `uv run python -m aura.agency finish SCOPE_DIGEST outcome.json` after reconciling receipts, refunds and expenses. Enter gross settled receipts and account for fees once. Allocate all fixed costs, labor expenses, support, unsuccessful effort and other expenses once across the closed jobs. For failed or cancelled work use `failed` or `cancelled`, include sunk time and costs, and resolve any prepayment first. The example yields $260 net and $65/hour. The ledger is a management estimate at close, not a bank reconciliation or tax record.

## Retention and learning

The operator-only ledger lives under `~/Library/Application Support/Aura/Agency` outside the Vault. No automatic ingestion. The local OS account is trusted. Restrict access to the account and any backups. `snapshot` creates a private point-in-time directory with Resolution, Work_Logs and Knowledge JSON views. It excludes raw qualification packets. Snapshots persist until removed by the operator.

For reuse, confirm that the two projects truly are unrelated and both permit sharing the generalized lesson. `promote retry` needs two accepted jobs in distinct domains, different evidence and reuse permission from each, then explicit approval. Only the predefined rule and domain count enter Knowledge. The next matching start card shows the rule. No project-specific text is copied.

| Principle | Reviewed change |
|---|---|
| integrity | validate-before-write |
| ownership | check-owner |
| retry | deduplicate |
| concurrency | atomic-reservation |
| bounds | enforce-boundary |

Supported domains are inventory, scheduling, documents, accounting, messaging and education. Work types are known-fix, regression-test and defensive-review. Only owned or authorized-sandbox work can enter Revenue.

`status --reserve 60000 --required 60000` compares operator-reported reserves against an explicit target in cents. Expansion review requires three consecutive closed calendar months each at or above 120% cost coverage. Empty months or missing reserve targets fail. Nothing expands automatically.
