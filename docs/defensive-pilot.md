# Supervised defensive engineering

The Developer container adds **Defensive Analysis** before every work prompt, including retries and read-only reviews. The fixed connection probe stays unchanged. The audit event records that Aura required the step. It cannot prove the engine reasoned correctly. The paid pilot separately requires human review of integrity, authorization and resilience, and it runs the before and after tests itself, in Aura's sandbox: nobody types in that the regression check passed, and nobody hands it a report.

Use the operator console from the project root. It has no marketplace account, agent dispatch, payment or submission tool. The one thing it runs is a job's test command, in the no-network check container (`check` and `prove`, below). It cannot stop work done outside this workflow. The operator checks the real agreement and enters only approved metadata. No client text, paths, code, receipts, names or credentials belong in these inputs. Use integer USD cents and nonoverlapping minutes. All commands below use the existing Aura installation.

## Phase A

1. Run `uv run python -m aura.agency channels` to see the strategy. HackerOne and Bugcrowd are reference channels only. Upwork or a direct client is preferred for the first funded milestone. No priority implies a platform permits automation.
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

Run `uv run python -m aura.agency assess offer.json` for the boundary card and forecast.

For a direct client, set `"channel": "Direct"` and add `"written_agreement": true` and `"funds_held": true`. Both are your statement, and Aura can't verify them: the scope, price and AI use are agreed in writing, and the full price is already paid or held by a third party. A promise to pay later doesn't count. If you were paid in advance and the job fails, refund it before `finish`. On a marketplace leave both fields out: `funded_fixed_price` covers it.

Before accepting any job, check that its tests run in Aura's sandbox:

```sh
uv run python -m aura.agency check SCOPE_DIGEST --code PATH_TO_CLIENT_CODE \
  --command 'python3 -m pytest -q --junitxml="$AURA_REPORT"'
```

It copies the folder and runs the command in the same container as `prove`, with the same limits, and needs no active job. At least one test must pass: a project that can't load reports an error and no passing test. Others may fail, the bug's own test among them, and the console prints why: read it, because a missing package can fail a test too. Every failing test must pass after your fix, or `prove` will refuse the job. For the same reason `check` refuses skipped tests (leave them out in the command) and a command that fails though no test did, such as a missed coverage limit. If the client has no passing test, add a small one first. Use the same command for `prove`. A package the container lacks, or a command that needs the network, shows up here, before you commit. The ledger keeps digests and counts for that scope, and `start` is refused without them. Running `check` again replaces the result, and a check that fails clears it. It shows that the tests run, not that the bug can be fixed. Get the client's permission before you download their code, and read it first.

Use `start offer.json` with the same command prefix only after checking funding, ownership, AI permissions, retention, scope and expenses. Confirm the displayed card in person. Revenue is a supervised work status. No receipts have yet been recorded. Production, discovery and synthetic revenue are excluded. A second assignment must wait.

`review.json`

```json
{
  "change": "deduplicate",
  "integrity_checked": true, "authorization_checked": true, "resilience_checked": true,
  "evidence_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
}
```

Before the review, run the job's tests on both revisions:

```sh
uv run python -m aura.agency prove SCOPE_DIGEST --before PATH_TO_DEFECTIVE --after PATH_TO_DELIVERABLE \
  --command 'python3 -m pytest -q --junitxml="$AURA_REPORT"'
```

Replace SCOPE_DIGEST with the approved scope hash. The two paths are folders holding the same test suite: the revision with the defect, and the deliverable. The command is the suite's own, and must write a JUnit XML report to `$AURA_REPORT`. For each folder the console takes a private copy (without `.git` and caches, links never followed), runs the command on it in Aura's check container (no network, no credentials, the code mounted read-only, two CPUs and 2 GB of memory, stopped after `--timeout` seconds, 600 unless given), reads the report, and deletes the copy. Docker must be running and Aura's Developer container prepared. Starting `prove` clears any earlier proof and review for the job, so a deliverable whose new run fails can't be closed on an old one. If the console is killed mid-run, the next `prove` removes the copy and container it left.

`prove` is refused unless at least one test ran and failed before, every test passes after and that run exits cleanly, no test from the first report is missing from the second, and the two folders differ. A test that errored counts as failed. A skipped test is neither: skipped before, it isn't a demonstrated fix, and skipped after, it isn't a pass. Each container's start and end are written to Aura's audit log, a stopped run included, and each completed run as `agency_report_run` with the digests of the code and the report: no command, output or test name. The ledger keeps the same digests and the counts, and neither one deliverable nor one after report can close two jobs.

This shows where a report came from: that exact code, run in the sandbox, at the logged time. It doesn't show that the tests mean anything. A test written to fail before and pass after would satisfy it, so read the test that was fixed. Check that the after digest on the card is the code you submit: the console can't see what you send.

Run `uv run python -m aura.agency review SCOPE_DIGEST review.json`. It takes no report files and uses only what `prove` recorded for this scope. The card shows the digests and the counts of tests, fixed and added. Running `prove` again clears the review. Check the authorized change and tests before confirming. A changed deliverable needs a new `prove` and a new review. The operator alone handles any external submission and financial decisions.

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
