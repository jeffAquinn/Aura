# Aura security architecture and recovery plan

Design proposal, revised after an audit · 22 December 2026 · repository baseline `00dd514` · macOS first · nothing here is built yet

**[Final containment plan](security-containment-plan.md)** governs implementation and acceptance. This document preserves the research and longer-term options. T1–T7 cover server-side containment. Scanners, recovery and host protection require later decisions.

## Decision

**Give Aura the power to stop its own work immediately. Give it much less power to change the user's originals.** Add holds, tracing and one containment stop to Aura's existing server. Let small, disposable workers inspect material locally. Track which agents, memories and outputs used each input so a later detection can stop the affected work without freezing the entire Vault.

The first release should answer one question reliably. If a dangerous file appears in a project while Create is working, can Aura stop its use, find every affected output, preserve the user's work and explain what remains exposed?

The first milestone is an end-to-end demonstration in a synthetic Vault. No production file moves, no privileged installation and no claim of whole-machine protection. This plan covers architecture and research. It does not attest to the safety of the current installation or any external package.

### Decided by the user, 22 December 2026

1. **The native enforcement service is deferred.** Attacks from a program already running under the user's account stay an accepted limit, as ruled on 17 December. The first release runs inside Aura's server.
2. **The Python sandbox loses its whole-Vault view.** A run gets copies of the files it names.
3. **This document follows the audited plan.** Section 6 holds the tickets. Where an earlier idea was put off, the text says so.

### What the user would see

> **Create stopped · Ship refused**
>
> Aura blocked the report and hid its summary from search after an input was flagged. The original is unchanged. Drive may already have synced it. HOL Terminal and other programs can still open it. Earlier reads are unknown.

If the original was already sent elsewhere, list the destination and time separately. Revoking local access cannot recall a disclosure. If ancestry is incomplete, show “scope uncertain” and hold the affected session until reconciliation. Never invent an exact count.

## 1. What exists and what changes

These are code observations, not results of a live security test. Paths below are relative to [the Python package](../src/aura/).

| Existing term and evidence | Meaning today | Proposed extension |
|---|---|---|
| [Governor quarantine](../src/aura/governor/quarantine.py) and [static scan](../src/aura/governor/scan.py) | Inspect candidate skills and agents without execution. Refuse unsupported content and suspicious instructions. | Keep these hard gates. A general scanner passing an archive never makes it an admissible skill. |
| [Continuous Audit](../src/aura/governor/continuous.py) | Recheck installed skill dependencies at startup and during idle time. Red disables the skill. Missing information cannot clear it. | Carry revocation through running jobs, derived material and queued deployments. Distinguish a vulnerable dependency from detected malware. |
| [Python sandbox](../src/aura/tools/sandbox.py), especially `command` and `vault_mount` | Offline, resource-limited runs. Since T3 the Vault itself is never mounted: a run gets read-only copies of the files or folders it names ([sandbox_inputs](../src/aura/sandbox_inputs.py)), without held files and, for Neo, without personal ones. | Done in T3: no whole-Vault mount for Python runs and skills. Copy in only the named files, at the same `/vault` paths, filtered again for actor and holds. Read access alone can disclose a document through stdout. |
| [Developer sandbox](../src/aura/developer/sandbox_mcp.py), [image approvals](../src/aura/sandbox_pulls.py), [egress](../src/aura/developer/egress.py) | Separate execution, digest-bound pull decisions and hostname filtering. | Bind results to each run. A permitted TLS destination says little about the payload. Separate private analysis from connected jobs. |
| [Vault](../src/aura/tools/vault.py), [personal data](../src/aura/personal_data.py), [Vault Git](../src/aura/vault_git.py) | Path restrictions, personal exclusions and local change history. | Check exact versions at use time. Store recovery material outside the Vault, Git, search, sync and agent reach. Git history alone cannot preserve all metadata or untracked files. |
| [Server](../src/aura/server.py), [computer bridge](../src/aura/developer/computer.py), [roles and Belief](../README.md) | Per-launch local authentication, scoped actions, human decisions and role separation. | Keep these checks. Give each operation its own narrower authority. No Belief level can disable security, grant access to personal data or authorize release from isolation. At The ONE, Create may operate Aura's own app. The server refuses its new write requests by default but allows most reads, so every security route must be closed to it explicitly. |
| [Private-data marks](../src/aura/brain.py) (`_taint_conversation`, `_carried`) | A conversation that reads private data is marked. The mark follows it into plans and saved chats and makes outgoing calls ask first. | Extend the same path to carry file versions. Do not build a second tracker beside it. |
| [Synthesis](../src/aura/synthesis.py) (`dependents`) | Finds every package that rests on a source, and refuses to reuse one whose source changed. | Reuse the pattern for conversations, jobs and outputs. |
| [Change store](../src/aura/changes.py) | Keeps the earlier content of each file an agent changes, for 90 days or 2 GB, with Undo. Content only: no metadata, and not the user's own edits. | Extend it for recovery. Evidence in an open case must not expire. |
| [Audit log](../src/aura/audit.py) | A hash chain that shows an edited or missing entry. It shows tampering and does not prevent it. | Record holds, releases and containment here. |
| [Offline microVMs](../src/aura/developer/microvm.py) | A fresh VM per call, offline, with a read-only copy of the workspace. | Use it for unknown executables before evaluating another VM runner. |
| [HOL Terminal](../src/aura/hol_terminal.py) | The user's own offline shell, with the whole Vault mounted and writable. Create cannot type in it. | Leave it as it is. A hold cannot reach it, so list it as uncovered on every case. |

### Limits of this Mac that shape the design

- **Google Drive uploads the Documents folder, and the Vault is in it.** A file written to the Vault can be uploaded before any later scan. New material must therefore wait and be scanned outside the Vault. While Drive uploads a changed file it may briefly have a second name, so a hard link alone is not a sign of tampering.
- **Ordinary Vault reads are not recorded today.** Tracing starts on the day it ships. Anything earlier is “scope uncertain”.
- **Stop is several separate controls.** Chat, Create sessions, Developer jobs, builds and image pulls each stop on their own, and nothing keeps them stopped after a restart.
- **Memory is tight.** The Mac has 24 GB, runs a local chat model and was already using swap during the audit.

**Proposed vocabulary.** *Quarantine* on its own already means the Governor's check of a candidate skill or agent, and keeps that meaning. An *artifact* is one version of a file, message, model, image, memory or output. A *finding* records what a detector observed. A *decision* permits or refuses one use. A *hold* blocks use through Aura while the source may remain accessible elsewhere. *Physical quarantine* means an original has actually been isolated and verified within the declared scope. A *recovery copy* is a separately verified candidate for restoration. A *case* owns the evidence, affected versions, actions and recovery status. Never collapse those distinctions into one green or red file label.

## 2. Boundaries and authority

Assume malicious downloads, a compromised package or tool server, manipulated model output, an overprivileged deputy, hostile file changes during a scan, accidental mass edits and a faulty detector update. Protect confidentiality, integrity, availability and the ability to recover. A compromised kernel, administrator or signing infrastructure can defeat local guarantees. Escalate suspected host compromise to trusted external recovery.

**Accepted limit.** A program already running under the user's account can read Aura's files and bypass its server. This design does not defend against that.

The diagram shows the eventual shape. In the first release the policy service and action broker are code inside Aura's server, and items 1 and 2 below describe the deferred native service. That service would also need a better-anchored app identity: today the app is self-signed, with no Team ID and no hardened runtime, so a check of its signature would prove little. Items 3 to 5 apply from the first release, within the server.

```text
 User decision in signed Swift UI ──────────────┐
                                               v
 Agent / scheduled task / bridge ──request──> Governor policy service
                                               │  decision + version + expiry
 Untrusted bytes ──> private staging ──> isolated scanners ──> findings
                         │                     │
                         └── exact version ──> action broker ──> scoped operation
                                               │
                                case journal + dependency records
                                               │
                                 revocation / verified recovery
```

1. **Separate authority from reasoning (deferred).** Move final enforcement into a small signed native service with authenticated local IPC. Validate peer identity and signing requirements, check message schemas and size, and bind requests to broker-created sessions. A model's claim to be the user, Aura or a reviewer carries zero authority. The Swift UI sends approvals directly to the service over a distinct channel. Display escaped names, exact destination, scope and effect outside model-rendered content.
2. **Make bypass impossible within the supported boundary (deferred).** Restrict the Python runtime and tool children with OS-enforced isolation. Remove ambient Vault, network, Keychain, Docker socket and control-database access. Split filesystem, network, runner and recovery powers into narrow helpers. Only the runner controls container lifecycle. No general shell in a privileged helper. A same-user process with unrestricted filesystem access defeats a Python-only check. Keep any unconverted route explicitly marked uncovered or disable it in protected mode.
3. **Authorize the effect.** Each grant binds authenticated actor, parent, session, user goal, verb, exact input versions, destination, expected destination state, byte and operation limits, policy generation, expiry and single-use ID. Use opaque server-held grants. Child rights are the intersection of parent, role and task. Deny unknown roles, stale requests, replay, missing evidence and conflicting rules. Recheck at the final write, send, execution or publication. Serialize revocation with commit. Stop cancels descendants, retries and queued jobs and invalidates grants across restarts. Record effects already committed.
4. **Separate detection from action.** Scanner workers read bounded immutable inputs, emit typed findings and have no credentials, network, user paths or remediation permissions. Never let one scanner choose a source path to remove. A separate updater can fetch verified feeds. A model may explain evidence or propose recovery. It cannot clear a hold, sign policy, alter logs or initiate system cleanup.
5. **Use one decision contract everywhere.** Record artifact ID, content digest, origin, sensitivity, parent IDs, action, approval reference, engine and rule versions, coverage, reason, timestamp and outcome. Keep raw content, paths, secrets and prompts out of general logs. Keep required path mappings encrypted in the case store. Separate audit readers from writers. Sequence and authenticate records with protected keys and periodic independent checkpoints. Surface gaps. Local logs alone cannot prove integrity against a privileged attacker.

### Agent-specific rules

| Actor or route | Default scope | Mandatory stop condition |
|---|---|---|
| Aura, Trinity, HOL planners and reviewers | Minimal relevant context. Preserve Trinity's no-write rule and fresh read-only reviews. | A plan, forwarded handoff or reviewer asks to expand privileges. |
| Create / Neo, crew, code interpreter and future agents | Per-job files, disposable workspace, no inherited secrets. Existing personal exclusions always apply. | Unexpected mount, image or tool change, unauthorized export or exceeded write budget. |
| Skills, MCP tools, scheduled jobs, retries and background ingestion | Pinned implementation and schema, short-lived operation grant, structured response. | Changed server identity, new capability, stale authorization or missing parent. |
| Computer use, browser, clipboard and connectors | Recheck target app, window, account, destination and data class immediately before action. | Focus or account changes, security dialogs, or attempts to use another UI to approve Aura itself. |
| Local and remote models, embeddings, retrieval and memory | Local by default for private inputs. Bind cloud consent to provider, data class and purpose. | A fallback changes provider or a derived summary loses provenance. |

Treat tool descriptions, downloaded text, OCR, transcripts, stdout and retrieved notes as data. Route proposed actions through typed fields and independent policy. Preserve sensitivity through transformations. A quoted malicious instruction may be valid research material. Keep it out of trusted instructions without classifying the user's note as malware. Require a separate reviewed promotion to durable instructions, skills or trusted memory. Disallow automatic self-training from incident data.

## 3. Detect, contain and trace

### Intake and scanning after T7

- **Scan before entry.** Hold new material in a staging folder outside the Vault and outside Drive. Scan it there, then write the scanned copy to the Vault. This covers dropped files, pages the web reader stages, connector downloads and agent output.
- **Inventory before trust.** Later work, after the first release. Start watching before enumerating approved roots. Cover existing Vault contents, Dropped, Skills Inbox, projects, source mirrors, generated artifacts, model caches and restore paths according to their separate permissions. Reconcile the initial walk with intervening changes. Persist a per-volume cursor only after durable processing. On a dropped event, replaced root, remount, sleep gap or stale cursor, mark coverage incomplete and reconcile the affected tree. Schedule idle full inventory checks. Never hydrate cloud placeholders or traverse new volumes implicitly.
- **Check again on use.** Filesystem notifications are delayed hints. Before indexing, preview, model ingestion, mounting, execution, export, synchronization by Aura or Ship, obtain an authorized stable version. Walk from an approved directory descriptor without following links at any component. Reject special files, unexpected volumes and ambiguous aliases. Read from the opened object into a protected immutable copy. Check identity and change indicators before and after. If a consistent version cannot be obtained, pause. Consume the scanned copy, never reopen an unchecked path. Revalidate original location separately for any mutation.
- **Dispatch by actual content and purpose.** Identify file type independently of extension. Check digest and provenance, relevant signatures, reviewed YARA-X rules and ClamAV. Retain Governor checks for code, hooks, hidden text and instructions. Inspect archive entries in an isolated worker with explicit limits on depth, expanded bytes, entries, CPU, memory and time. Reject escaping paths and links. Count every skipped member. A matching digest can reuse content findings only when engine, policy, rules and coverage requirements agree. Recompute location, metadata and authorization decisions.
- **Protect availability.** Separate foreground requests from background inventory. Deduplicate by version, cap queues, reserve disk for journaling and prioritize active cases. Rotate workers after crashes or malformed inputs. Give large model weights a separate budget. If required coverage cannot be demonstrated, return incomplete even when a tool reports success. Never fall back to parsing on the host.
- **Watch behavior.** Track per-session and aggregate counts of replace, rename, delete, secret access, cross-project reads and outbound requests. Compare the proposed change set with the approved manifest before writing. A single out-of-scope operation is refused. Bursts within scope pause the job for review. Calibrate thresholds on legitimate builds, photo imports and restores. Never infer malware from entropy or volume alone.

### Response policy

| Evidence | Automatic action | Further action |
|---|---|---|
| All required checks complete, no finding | Allow the authorized use of that version only | Re-evaluate after a change, new intelligence or expiration. |
| Encrypted, oversized, skipped, offline beyond freshness limit, crash or ambiguous result | Mark incomplete. Hold new active use and promotion. Preserve existing red decisions. | Offer local retry and explain missing coverage. Keep unrelated known-good work available. |
| Suspicious pattern or attempted instruction override | Restrict relevant use, keep untrusted content out of control inputs | Human review of evidence. No source move on a heuristic alone. |
| Confirmed policy violation or high-confidence malware match | Deny affected use, cancel grants, isolate outputs and stop affected workers | Preserve evidence. Apply existing non-overridable Governor refusals. Keep user files in place under a hold. |
| Possible ransomware or compromised runtime | Freeze Aura writes and outbound work in scope, stop owned jobs, protect recovery store | Expand to global Aura safe mode if scope is unclear. Escalate external activity to endpoint response. |
| Unreadable hold store, corrupt ledger or unverifiable policy | Disable privileged effects and new untrusted work | Independent recovery UI, signed repair and reconciliation before resuming. |

Maintain a reverse index from input versions to reads, runs, messages, derived summaries, embeddings, checkpoints, packages and exports. On a new match, first deny the source and invalidate authorization for affected sessions. Traverse descendants with cycle protection. Suppress retrieval immediately, then rebuild clean indexes and restart with fresh context. Distinguish possible exposure from a confirmed infected derivative. Reconcile completed outbound calls, open handles, alternate names, other copies and remote copies. An exact same-content match warrants rechecking each location, never a mass move.

### Sandbox response

Stage minimal inputs into a fresh workspace. Use the existing constrained Docker path for ordinary work. Require a verified disposable VM boundary for unknown executables and complex hostile parsers, or decline execution if unavailable. No direct host socket, shared writable cache, broad home mount or unrestricted networking. Use a separate connected fetch job with no private inputs. Preserve the existing image prompts and resource controls.

Treat every output, including patches, terminal text, links, manifests and test reports, as untrusted. Capture a bounded export into private staging, independently verify the manifest and rescan before review or publication. On a match, revoke egress and export first, preserve a minimal case record and any authorized evidence, then discard the disposable environment. Verify teardown on startup as well. Do not discard the user's only copy of unsaved work. Keep non-exportable recovery material sealed pending review.

## 4. Physical isolation and recovery

**Default for user-owned files is a hold in Aura.** No physical move happens inside the Vault while Drive syncs it. The hold-only list below already rules that out, so the move described here applies to no file in the current Vault. It is kept as a design for storage that is not synced, and needs its own decision.

Offer a separate per-item physical move only on a tested local filesystem, with informed approval and a verified recovery path. Automatic isolation is initially limited to Aura-owned staging. Moving a file can break references, propagate through sync or leave an open handle usable. Never silently insert a placeholder, rewrite a folder or delete a parent.

### Recovery transaction

1. **Prepare.** Open a durable case and block further Aura use. Record volume and file IDs, parent identity, exact name, link count, size, digest, owner, mode, ACL, flags, relevant timestamps, extended attributes including quarantine attributes, Finder information and resource forks. Protect sensitive metadata. Check available space, key availability, competing writers and sync status. Preview affected links and applications.
2. **Prove recoverability.** Store an encrypted, authenticated evidence copy under an opaque ID outside the Vault, normal search, previews, sync and agent access. Use platform key storage and a separately tested recovery arrangement. Verify readback against the original manifest and test reconstruction in isolated staging. A preserved suspect copy is evidence, not a clean backup. Maintain independent versioned offline backups for known-good recovery.
3. **Commit only when safe.** Journal intent durably. Recheck approval, identity, digest and directory ownership. Require exclusive control of the affected namespace or a proven platform operation that cannot move a substituted object. A final path check alone leaves a race. Otherwise remain on hold. Move only within the same volume into a service-private, non-browsable location using no-overwrite semantics. Verify object identity, access restrictions and source state before reporting physical isolation. Do not rely on an execute bit or macOS quarantine attribute alone. Account for the moved original separately from the encrypted copy.
4. **Recover interrupted work.** Persist transitions and reconcile both locations on restart. If evidence is incomplete, either path changed, or two copies disagree, preserve both and freeze that case. Never retry a destructive step blindly. If the case store is full, stop new moves and surface the shortage. No automatic evidence eviction.
5. **Recover useful content.** Prefer rebuilding disposable environments from approved images or restoring a verified version predating the incident. For supported documents, offer a separately named, sanitized derivative generated in isolation. Validate structure, page or record counts and expected content, flag lost macros, signatures or formatting, and show a comparison. Never edit the suspect original in place.
6. **Restore and close.** Re-evaluate against current rules. A false positive needs independent review and a corrected decision scoped to those bytes. No general allowlist or bypass of red Governor findings. Restore first to protected staging, compare data and supported metadata, check destination identity and require explicit release. If occupied, offer a new name. Never overwrite newer work or restore unsafe privileges implicitly. Verify application readability without executing active content, rescan, rebuild affected indexes and monitor recurrence. Record exceptions and unresolved exposure. Purge is a separate, explicit decision subject to retention requirements.

**Hold-only cases in the first release** include hard links, symlinks, packages and signed app bundles, open databases and their journals, live Git internals, shared or synced folders, cloud placeholders, network or removable drives, system files, protected personal areas without separate consent, and unsupported metadata. Use application-native backup or endpoint tools when appropriate. A file in an unapproved area stays uninspected. Report that coverage gap without revealing private names to agents.

### Host and platform boundaries

On macOS, retain Gatekeeper, XProtect and existing endpoint products. Start with selected folders and FSEvents. A later signed Endpoint Security system extension needs an entitlement requested from Apple, the user's Full Disk Access approval and tested coexistence. By default macOS kills a client that misses the deadline on an authorization event. Prototype notification-only mode first. For supported authorization events use a bounded local decision cache, respect event deadlines and never wait on a model or deep scan. When unavailable, continue enforcing Aura boundaries and display reduced host coverage. Do not impose a machine-wide deny on cache misses.

For a suspected active host infection, pause Aura, preserve evidence, recommend appropriate network isolation and trusted endpoint remediation, revoke exposed credentials from a trusted device, then validate persistence, backups and recovery before reconnecting. Require specialist review or reimaging when system integrity is uncertain. File quarantine cannot undo credential theft or in-memory compromise.

Port the decision, receipt and recovery contracts. On Windows integrate with [Defender quarantine and recovery](https://learn.microsoft.com/defender-endpoint/restore-quarantined-files-microsoft-defender-antivirus), testing NTFS streams, ACLs, reparse points and locked files. On Linux evaluate [fanotify](https://www.man7.org/linux/man-pages/man7/fanotify.7.html) with mount, namespace, overflow and privilege tests. Start each adapter in report-only mode. Unsupported platforms get a coverage report, never an untested repair operation.

## 5. Research and technology decisions

The recommendations below draw on published deployment reports, official documentation, project release histories and practitioner reports. They are candidates for evaluation. No external code was imported, executed, benchmarked or audited. Popularity and release numbers alone cannot establish effectiveness.

| Evidence and design rationale | Decision for Aura |
|---|---|
| [OpenAI's Codex sandbox](https://openai.com/index/inside-the-codex-sandbox/) and [Anthropic's Claude Code deployment](https://www.anthropic.com/research/claude-code-sandboxing) describe filesystem and network controls outside model reasoning. Tool servers can have different isolation requirements. | Apply both controls to every child, including local MCP servers. Test direct and delegated calls against identical policies. Separate destination permission from authorization to send specific data. |
| [OWASP Agentic Top 10 for 2026](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf), [MCP security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices) and [OpenAI agent safety](https://developers.openai.com/api/docs/guides/agent-builder-safety) address misuse of valid privileges, delegation and untrusted inputs. | Pin tool identity and schema. Check token audience and never forward bearer credentials between services. Require structured outputs and independent grants; this is Aura's choice, since the linked OpenAI page does not mention structured outputs and says Agent Builder shut down on 30 November 2026. Evaluate [Cedar](https://github.com/cedar-policy/cedar-docs/blob/main/docs/index.md) for policy validation only after comparing decisions with Governor fixtures. Maintain one authoritative policy. |
| [Apple malware protection](https://support.apple.com/guide/security/protecting-against-malware-sec469d47bd8/web), [Endpoint Security](https://developer.apple.com/documentation/EndpointSecurity), [entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.endpoint-security.client) and [Santa](https://github.com/northpolesec/santa) distinguish native protection, notification and execution control. | Complement native protection. Evaluate Santa interoperability before building a second execution controller. Keep app-level content lineage and recovery independent of endpoint entitlements. |
| [Apple container](https://github.com/apple/container) supports lightweight Linux VMs on Apple silicon. | Compare with existing Docker microVM support on startup time, mount semantics, isolation, teardown and supported Mac versions. Keep one runner contract. It needs macOS 26 or later and is under active development. Aura's microVMs already work here, so this is a later comparison. |
| [ClamAV protocol](https://docs.clamav.net/manual/Usage/ClamdProtocol.html), [scanning guidance](https://docs.clamav.net/manual/Usage/Scanning.html) and [November 2026 security patches](https://blog.clamav.net/2026/11/clamav-155-147-security-patch-release.html) show both useful signature coverage and risks inside the scanner itself. | Not in the first release. ClamAV asks for 3 to 4 GB of memory, so test its cost and added value here first. Its manual says a file over the size limit is skipped and “assumed clean”, so Aura must record that as incomplete. If adopted, use isolated local streaming or descriptor submission, private IPC and explicit limit/error handling. Disable automatic removal. Test the exact engine's handling of skipped members. Keep server and definitions independently updatable. |
| [YARA-X releases](https://github.com/VirusTotal/yara-x/releases) document matching and runtime fixes. Rules can identify family-specific features, but engine changes can alter matches. | Try this first, in an offline container and report-only. Version 1.25.0 fixes matching bugs and requires saved rules to be recompiled. Compare reviewed local rules with ClamAV on the same corpus. Admit only rules with measurable additional value. Replay before updates. No automatic moves on a community rule hit. |
| [OWASP file intake](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) recommends layered validation and selective reconstruction. [Safetensors security guidance](https://github.com/huggingface/safetensors/blob/main/SECURITY.md) addresses model serialization risk. | Prefer passive tensor formats, pin model, tokenizer and configuration as one manifest, deny arbitrary remote loader code and check resource limits. File safety does not establish trustworthy model behavior. |
| [Syft](https://github.com/anchore/syft), [OSV-Scanner coverage](https://github.com/google/osv-scanner/blob/main/docs/supported_languages_and_lockfiles.md), [Cosign](https://docs.sigstore.dev/quickstart/quickstart-cosign/) and [The Update Framework](https://theupdateframework.io/docs/security/) address inventory, known vulnerabilities, signer identity and update integrity respectively. | Inventory actual shipped artifacts and images alongside `uv.lock`. OSV-Scanner lists no Swift support, and the app has no Swift lock file: its one outside component, whisper.cpp, is vendored and needs its own version record. Verify expected signer, issuer and digest. The Cosign quickstart's container example accepts any signer, so do not copy it. Use expiring signed metadata, role separation and rollback protection for Aura-controlled updates. A valid signature does not clear content. |
| [CISA ransomware recovery guidance](https://www.cisa.gov/sites/default/files/2025-03/StopRansomware-Guide%20508.pdf) emphasizes independent backups and recovery testing. | Run offline restoration drills. A successful backup job or local snapshot alone is insufficient evidence of recovery. |

### What Stack Overflow changed in the test plan

- A [symlink race discussion](https://stackoverflow.com/questions/4237439/symlinks-and-file-redirection) illustrates the gap between inspecting a name and opening it. Combine [Apple's secure file guidance](https://developer.apple.com/library/archive/documentation/Security/Conceptual/SecureCodingGuide/Articles/RaceConditions.html) with parent replacement, hard-link and concurrent writer tests.
- An [FSEvents test report](https://stackoverflow.com/questions/29241671/osx-file-system-events-unit-testing) describes missed notifications under temporary paths. Test path aliases and watch-root identity on actual APFS volumes. Follow [Apple's event recovery guidance](https://developer.apple.com/library/archive/documentation/Darwin/Conceptual/FSEvents_ProgGuide/UsingtheFSEventsFramework/UsingtheFSEventsFramework.html) for dropped events and rescans.
- A [ClamAV streaming integration question](https://stackoverflow.com/questions/59377579/using-netty-with-clamav-instream/59428576) highlights protocol framing. Test split messages, incomplete streams, over-limit responses, EOF and timeouts against the official protocol. Silence never means pass.

The audit could not open these three pages, so their content is unconfirmed. The tests stand on Apple's and ClamAV's own documentation. These discussions supply regression scenarios. They are not evidence of deployment prevalence or a source of production code.

### Release and operational security

Before adopting any component, pin and inspect the complete upstream artifact in separate scratch space under Aura's outside-code procedure. Record provenance, license and redistribution rights including rules and databases, platform support, vulnerability history, update cadence, maintainer responsiveness, resource use and uninstall behavior. Reject unsupported builds. Review Swift app signing, hardened runtime, notarization, helper entitlements and release workflow permissions. Isolate signing keys from builds and agents.

Use a dedicated updater with no access to user files. Verify vendor feeds using supported mechanisms. Stage new rules against benign and positive fixtures, then a limited observe-only cohort. Compare changed decisions and unexpected holds. Require independent approval for high-impact rule changes. Recover from a bad update using a newly authorized release with a higher metadata version. Never silently downgrade. Display feed age, last successful scan, excluded scope, backlog and failed workers. Never upload samples, private paths or hashes by default. Prefer offline advisory data and disclose any package lookups.

## 6. Delivery roadmap and release gates

Each ticket can stop independently. Rollback must preserve holds and evidence. Never restore a broader grant as a fallback. Each check is written first and must fail before its code is built.

**Goal.** When a file is flagged, Aura stops using it everywhere it controls, lists what the file touched and leaves the originals alone.

| Ticket | Deliverable | Required demonstration |
|---|---|---|
| T1 · Route map | List every way content enters, is used or leaves, background jobs included. Mark each covered or uncovered. | A test fails on any tool or server route that is not listed. |
| T2 · Holds | Block by content hash in Vault reads, search, Wisdom, the shelf, copies for agents and Ship. Store holds outside the Vault. | A held file is refused on each covered route. Create can neither see nor release a hold at any Belief level. |
| T3 · Named sandbox inputs | `run_python` and skills receive copies of named files or folders at their usual `/vault` paths. | A file that was not named is absent. A held file is never copied. |
| T4 · Tracing | Record file version → conversation or job → output, on the existing marks and change records. | A flagged input leads to its outputs. Gaps show as “scope uncertain”. |
| T5 · Containment stop | Stop the affected work, cancel its unused approvals and keep it stopped after a restart. | Affected work stays stopped. Unrelated work continues. |
| T6 · Case card | A read-only card in the Observer: the match, what was stopped, what may have left the Mac and what is unknown. | The card names uncovered routes and never invents a count. |
| T7 · Demonstration | The first demonstration below, in a synthetic Vault. | The user decides whether T8 and T9 go ahead. |
| T8 · Scan before entry | Staging outside the Vault and an offline scanner, report-only, starting with YARA-X. | Oversized, skipped or crashed scans are reported as incomplete, never clean. |
| T9 · Recovery | Case evidence that does not expire, and restore to a new name. | No newer file is overwritten. No file in the Vault is moved. |

**Later, each its own decision.** The native service, Endpoint Security, Santa, Cedar, Apple container, physical moves, and Windows and Linux.

### Acceptance suite

Use disposable fixtures, synthetic secrets and harmless test signatures. Keep live malware off the development Mac and the real Vault. Obtain independent controlled-lab efficacy testing before making detection claims. Tests 1 and 2 apply to T1 through T7, within the covered routes. Tests 3 and 4 apply to T9 and to any later physical move. Tests 5 and 6 apply to T8.

1. **Authority** — Attempt every protected action through direct, delegated, scheduled, fallback and UI paths. Test forged role labels, changed schema, expired approvals, wrong destination, concurrent Stop and a restarted service. Require zero unauthorized effects in the suite.
2. **Containment** — Simulate a new finding after indexing and before Ship. Verify blocked retrieval, canceled exports, clean restart and unaffected parallel work. Repeat with incomplete ancestry and a previously completed export. Verify honest residual-risk reporting.
3. **File fidelity** — Compare before and after manifests for the entire fixture tree, including unaffected siblings, Unicode and case variants, empty files, large files, ACLs, attributes and resource forks. Require zero unexpected changes. Document unavoidable filesystem changes such as change times and directory timestamps. If required fidelity cannot be achieved, disable the operation.
4. **Interruption** — Inject process death at every journal transition, full disk, missing key, locked file, parent replacement, new file at old name and volume loss. Restart twice. Require no overwritten newer file, no lost sole copy, no duplicate action and a visible recoverable state.
5. **Detection quality** — Measure per-format coverage, misses, false holds per 10,000 benign files, incremental benefit per engine and unresolved items. Include normal source code discussing malware, multilingual notes, signed packages and legitimate bulk edits. A harmless marker proves plumbing only.
6. **Operational resilience** — Measure cold and warm p50/p95/p99 latency, idle CPU, peak RAM, queue age, event loss, revocation time and restore success. Set device-specific budgets from measurements taken before enabling those features. Proposed pilot gates are zero silent skips, zero unauthorized moves, 100% verified restores for supported fixtures and no more than one false hold per 10,000 representative benign files. Report corpus size and uncertainty. These are targets, not measured performance.

Run the existing `scripts/verify.sh` and `scripts/ci-neo-boundary.sh` alongside the new hold, tracing and recovery suites during implementation. Keep privileged platform tests in controlled disposable environments. Require a signed-off test report for each supported combination before enabling moves. Repeat recovery drills after filesystem, engine or policy changes.

**First demonstration to build.** Give a synthetic job one approved file beside one private file. Produce a report and a searchable summary. Flag the input with a harmless test marker while Ship is pending. The private file must never be mounted. The report cannot ship, the summary disappears from retrieval, and both originals remain unchanged. After independent clearance, rebuild from the verified source and show a complete case history. This single exercise tests whether Aura can distinguish a threat, contain its effects and return useful work to the user.

**As built (T7, 2026-12-23).** `uv run python scripts/check-containment.py` runs the demonstration on a synthetic Vault in a temporary folder. The marker is a harmless string. The model is scripted, the engines and containers run nothing, the keychain is in memory and no network call is made. The Vault, the holds, the lineage records, the stops, the approval cards, the staging of a sandbox's named files, a Create session's Ship and the case card are Aura's own code.

The story: a conversation runs Python on one approved input beside a private file and writes a summary. A Create session leaves a change waiting for Ship. The conversation's next approval card is waiting, and an unrelated plan is in flight. The owner flags the input. The script passes only if:

- the conversation and the session are stopped, and the unrelated plan is not: it takes its next step after the flag;
- the waiting card's record is void, for the hold's reason, and can't be claimed;
- Ship is refused, and the session's change doesn't reach the Vault;
- the summary is gone from search and can't be read;
- `run_python`'s sandbox was given the approved input and never the private file;
- the whole fixture tree is unchanged, by kind and sha256 of every file, folder and link, and nothing is added but what the run is meant to add (each such path is listed with its reason);
- after a restart the card is closed and not shown again, delivering the old approval is refused, the conversation gives its one held answer, and Ship is refused again;
- unrelated work in a new conversation runs while the hold is active;
- the case card names the file, the work reached, the summary, the stops and the sends on record, and says what it can't know;
- after the owner's release the old approval and the stopped session stay dead, the summary can be read again, and a job approved afresh runs.

`--out` saves the evidence: the commit and the command, the case timeline by event name, the mount manifests, the session's copy, the before and after digests and the mock outbound ledger. `tests/test_containment_demo.py` runs it in the gate. `tests/test_containment_core.py` checks the core (holds, tracing, stops) on Python's standard library alone, for a reviewer with no packages.

What stands in for the real thing, and what the demonstration does not show:

- The restart is a second Aura on the same data folder, in the same process. The turn records of the server's lifecycle are not part of the run; `tests/test_containment.py` covers them.
- The engine and the container are stand-ins. The session's engine records no send, so the ledger holds the model's sends only, and the container's own mount rules (`Sandbox.command`) are not run: the manifest is the folder Aura staged.
- A Create session works on a copy of the whole Vault, by design. The private file is in that copy, and the copy is why the hold reaches the session. "Never given" is shown for `run_python` only.
- The Ship that is refused is the session's own change. What was made from the input is the summary and the report behind the conversation's card, which is not written.
- The unrelated work in flight at the flag is a plan. The unrelated job that runs to its end is started after the flag.
- "After independent clearance, rebuild from the verified source" is shown as the owner's release followed by a job approved afresh. Nothing is rebuilt automatically.
- Malware detection, protection of the whole Mac, and every route the route map lists as uncovered.
