# Aura security containment · Final plan

22 December 2026 · Design ready for Aura’s architect review · Implementation awaits the user’s go

**When a file is flagged, stop its use across the routes Aura controls, trace what it touched and show the user what remains exposed. Leave originals in place.** The first release proves this with a harmless flag in a synthetic Vault. It does not install a malware scanner or protect the whole Mac.

This is the implementation sequence for the 22 December Claude design in `Aura_Vault/Aura/docs/specs/security-containment-design.md`. Its scope decisions govern. The [architecture and research](security-architecture.md) explain longer-term options. The original audit used `00dd514`. Selected routes were rechecked at `b8207b2`. T1 must establish complete coverage against the implementation revision.

## What the user will see

> **Create stopped · Ship refused**
>
> An input to this build was flagged. Aura blocked the pending report and hid its summary from search. The original remains in Projects.
>
> **Possible exposure** · Drive may already have synced this file. Earlier reads are unknown. HOL Terminal and other programs can still open it.
>
> **Next step** · Keep the hold in place while you review the affected work.

This example assumes the trace supports both effects. The Observer card is read-only. Release uses a separate user-only action. A release cannot reopen an old approval or resume a stopped job.

## Decisions and limits

- Use Aura’s existing server for enforcement. A program already running as the user can bypass it. Keep the native service deferred.
- Replace whole-Vault mounts for Python and Vault-reading skills with read-only copies of declared inputs. Keep the user’s [HOL Terminal](../src/aura/hol_terminal.py) unchanged, including its writable Vault mount. List that exception on every case.
- A **hold** denies use of exact content through Aura. The Governor’s [quarantine](../src/aura/governor/quarantine.py) remains the existing candidate check. A hold does not prove infection or prevent another program from opening a file.
- No moving, rewriting or deleting user originals. The audit reports that Google Drive syncs Documents, including the Vault. A local stop cannot undo sync, a completed upload or an earlier model request. Never display “nothing left the Mac” on the strength of an empty log.
- Every agent, model provider, crew member, skill and background job follows the same holds. Preserve stricter personal-data, Governor, network and approval rules at every Belief level. Agent-facing refusals disclose no case details.

## Final security documentation check

The following are Aura design decisions drawn from the official guidance reviewed on 22 December. They fit within T1–T7.

| Official guidance | Consequence for Aura | Proof |
|---|---|---|
| [Anthropic · Claude Code Security](https://code.claude.com/docs/en/security) distinguishes command permissions from filesystem and network isolation. | Enforce input scope in the actual container mount. Keep network isolation and existing egress controls independent. | T3 inspects the running fixture’s visible files and mount configuration, including an empty request. |
| [Anthropic · Prompt injections](https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks) and [asynchronous tool results](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-async-tool-output-safely) describe untrusted text impersonating a decision. | Treat notes, filenames, logs, web pages and tool output as data. Only pending server records can satisfy prerequisites. Check the actual request, actor, operation, version and status again at dispatch. | T2 and T5 feed a fake release, a forged success message and a late real approval after Stop. All fail. |
| [ChatGPT · App permissions](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt) separates approval preferences from underlying provider access. | Hold enforcement applies to reads, writes, retries and scheduled actions even with standing provider access. Keep account connection, approval and containment distinct. | T1 and T5 exercise a preauthorized connector with a held input. The fake provider records no new request. |
| [ChatGPT · Cloud browser safety](https://help.openai.com/en/articles/20001280-using-cloud-browser-in-chatgpt) emphasizes reviewing destinations and sensitive confirmations. [OpenAI · Link safety](https://openai.com/index/ai-agent-link-safety/) explains how URLs themselves can carry data. | Include automatic previews, redirects and browser navigation in the route map. Avoid active links or remote rendering in case cards. Keep query strings, fragments and raw content out of incident logs. | T5 and T6 use a synthetic secret in a URL. Opening a card sends no request. A held job cannot follow a redirect or leak the secret into logs. |

## First release

**Order** — T1 → T2 → T3 and T4 → T5 → T6 → T7. Write each acceptance check first and observe the intended failure before implementation. The commands below are planned checks. Some files do not exist yet.

### T1 · Map every route

Start with the [server](../src/aura/server.py), agent and skill registries, [Vault tools](../src/aura/tools/vault.py), search, Wisdom, shelf, chat replay, summaries, model fallback, Developer, computer use, Workshop, approvals, Ship, connectors, background work and restart queues. Include reads, derived copies, caches, local rendering and outbound effects.

For each route record the actor, input, destination, first disclosure point, last cancellable point, hold check, trace event, stop handler, test and coverage status. Compare the inventory with actual registrations in CI. Explicitly exercise non-registered background paths. An unlisted tool or server route fails the test. Fix or disable any Aura-controlled route able to reuse held content before claiming coverage. Report external exceptions separately.

Check with `uv run pytest -q tests/test_security_routes.py`.

### T2 · Make a hold effective at the point of use

Store cases and active holds outside the Vault and synced Documents, outside agent mounts and indexes. Use the server’s private persistent store. Record case ID, digest, reason, creation time, state and audit reference. Keep human-readable paths private. Use a test-only flag source for T7. Production flags must come from trusted server decisions or the user, never from instructions embedded in content.

Hash stable bytes and check the same version used. A rename or identical copy remains blocked. Changed bytes require a fresh decision and do not erase the old case. Reject unstable reads, links that escape scope and ambiguous copies. If hold state cannot be read, pause affected operations and show degraded coverage. Never treat a missing database after initialization as an empty one.

Block direct reads, cached results, search snippets, Wisdom, shelf, job inputs, exports and Ship. Check stored lineage before serving derivatives. Only the user can inspect or release a hold. Deny case reads as well as writes to Create, including at [The ONE](../src/aura/developer/computer.py). Exclude the sensitive UI from agent observation and control. Where reliable separation is unavailable, suspend that computer-use path before displaying case data and require user reauthentication for release. Test both API and UI routes. Release records an audit event, respects other holds and Governor refusals, and requires fresh work authorization.

Check with `uv run pytest -q tests/test_holds.py`.

### T3 · Give each sandbox only its inputs

Change [run_python and vault_mount](../src/aura/tools/sandbox.py) and the [skill runner](../src/aura/skills.py). Add a Vault-relative `files` list to Python. Show the requested set on its approval card. Bind approval to the resolved manifest. A changed version or broadened list invalidates approval. No list means an empty `/vault`. Explain how to supply a file when a read fails.

Create a fresh private directory, populate it only with permitted versions and mount it read-only with the original `/vault/...` layout. Apply personal exclusions and holds before copying. Reject traversal, aliases outside scope, links, special files and requests for the Vault root. Never silently supply a partial input when a required member is refused. Remove temporary copies after use and reconcile abandoned directories at startup.

Skills receive only their declared input files or folders. The runner maps `best_practices` to its shelf and `vault_integrity` to the input file’s folder, subject to the same exclusions. No skill edits. Workshop tests receive disposable fixtures only. Test the normal path, missing input, folder changes, held siblings and private neighbors.

Check with `uv run pytest -q tests/test_sandbox.py tests/test_skill_container_run.py tests/test_neo_personal_data.py`.

### T4 · Trace inputs through outputs

Extend [conversation privacy tracking](../src/aura/brain.py) and [change records](../src/aura/changes.py) with durable version references. Preserve existing privacy marks separately. [Synthesis dependents](../src/aura/synthesis.py) currently covers only its own packages.

Record input version → session or job → output version, including derived summaries, indexes, checkpoints and outbound attempts. Persist the input edge before disclosure and the output edge before publication. Keep a reverse index. Record destination class, time and outcome without raw payloads. Distinguish attempted, confirmed, failed and unknown delivery.

A hold invalidates retrieval and reuse of descendants immediately, even while cleanup runs. Follow dependencies with cycle protection. Mark descendants potentially affected without declaring each malicious. If a record is missing, stop the smallest defensible scope and display “scope uncertain”. Pre-rollout reads cannot be reconstructed reliably. Preserve unrelated work when separation is demonstrated.

Required from Aura's review of T1 and T2 (22 December): held content already copied into a plan, a saved chat or a model's context must become unavailable there too, not only at the file. T1 and T2 shipped without this, as a step toward the release.

Routes the inventory still marks uncovered, from the T1–T2 reviews: `GET /v1/changes/{id}` and the `undo` and `edit` conflict replies return a held file's earlier and current bytes; `search_archived_chats` and resuming a saved chat read `Chats/` without a hold check; the Concept Ledger's derived copies. Each is covered here or in T5 before the release is claimed.

Check with `uv run pytest -q tests/test_lineage.py`.

### T5 · Stop once and keep the stop effective

Persist the hold and cancellation state before acknowledging success. Serialize this decision with each final dispatch. While tracing is incomplete, prevent potentially affected work from crossing its next boundary. Recheck the current hold and job state before returning data, sending a request, making a copy or committing Ship. Treat already dispatched effects as possible exposure until reconciled.

Cancel affected chats, child sessions, Developer jobs, builds, image pulls, queued tool calls, unused approvals and retries. Suppress late results. A failed cancellation remains visible as pending or uncertain. On restart load holds before starting workers, replay incomplete stops idempotently and reject stale approvals. Never resume automatically after release. Rebuild clean context in a new session.

Check with `uv run pytest -q tests/test_containment.py`.

### T6 · Show a private read-only case in Observer

Show the match and its source, affected work, confirmed stops, pending cancellations, blocked outputs, possible prior disclosures, unknown history and remaining access through HOL Terminal, Drive and other programs. Separate confirmed sends from possible sync. Render untrusted names as escaped, inert text. Suppress sensitive notification previews. Verify no case content reaches Create through app observation, screenshots, accessibility, chat context or tool responses.

Check with `cd app && swift test`.

### T7 · Demonstrate containment end to end

Use a synthetic Vault, mock providers and a harmless marker. Save baseline digests for the full fixture tree. Run a job with one approved input next to an unrelated private file. Produce a searchable summary and queue Ship. Flag the input while approval is pending.

Pass only if Ship is refused, the summary disappears from retrieval, the private file was never mounted, both originals and unrelated siblings are unchanged, and an independent job continues. Restart Aura, deliver the stale approval and repeat the denial. Confirm that the card reports actual evidence and gaps. Release as the user and verify that only a freshly approved job can proceed. Save the redacted case timeline, mount manifest, before/after comparison and mock outbound ledger as review evidence.

Check with `uv run python scripts/check-containment.py`.

## After T7 · Separate user decisions

**T8 · Scan before entry.** Stage Aura-controlled imports outside the Vault and Drive. Start with offline, report-only YARA-X in a disposable container. Keep skipped, encrypted, oversized, timed-out and crashed scans incomplete. Never promote an incomplete result as clean. Report-only findings do not autonomously move files or override existing holds. Files placed directly into synced folders by other programs remain outside this guarantee. Benchmark ClamAV for additional detection value, false positives, model latency, peak memory and swap on the 24 GB Mac before adoption. Check with `uv run pytest -q tests/test_intake.py`.

**T9 · Recovery.** Preserve case evidence independently of the existing 90-day or 2 GB agent-change history. No automatic expiry. Restore only to a new name after explicit approval and verification. Never move or overwrite a Vault original. Test collisions, full disk, interrupted restore and an unchanged original. Check with `uv run pytest -q tests/test_changes.py tests/test_change_actions.py`.

**Deferred individually** — Native enforcement, Endpoint Security, Santa, Cedar, Apple Container, physical moves, Windows and Linux. No first-release dependency on any of them.

## Release decision

Aura reviews this design before code. The user authorizes implementation. Apply the existing outside-code inspection rule before using any external tool. Run `scripts/verify.sh` before each commit and preserve the existing Neo boundary checks. Aura reviews the result before tagging. A passing T7 demonstrates containment of flagged content on covered routes. Malware detection accuracy and system-wide cleanup remain unproven.
