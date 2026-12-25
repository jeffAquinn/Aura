# Pillar 3: the Observer

Status: **approved by the user and by Aura (architect), 2026-11-26. Built 2026-11-27** (see §8), committed in 5692a2f and tagged `observer`.

Aura 2.0's third pillar (`docs/aura-2-plan.md` item 3, D1, D7, D9): "Aura reports on its own activity: the containers it starts (resources, duration, network mode), turns and approvals, vault changes made during a task, and egress grants. It's shown in the app."

## 1. Outcome

An **Observer** window in the Mac app shows a live, colour-coded log of Aura's own activity. It opens with the recent history and then follows new events as they happen. You can pause it to read an entry, resume, and filter by type. It is read-only: nothing in it acts on Aura, and nothing in it goes back to the model.

## 2. What it shows

| Type | Examples | Source |
|---|---|---|
| Turns | a message from the Mac or Slack; done, stopped or failed; tools used | the live feed (`/v1/turns/live`), already masked |
| Actions | a tool's status line; an approval asked, allowed or denied | the feed and the audit log |
| Vault | a file written, a change applied or denied, a vault task | the audit log |
| Containers | a sandbox run, a Developer run, an audit's sandbox: start, end, duration, exit, network mode, memory and CPU limits | **new** audit records |
| Egress | a web search query granted and used, or refused | **new** audit records (the Egress Gatekeeper) |
| Connections | signing in, tokens renewed or expired, Slack chat switched | the audit log |
| Alerts | Continuous Audit alerts, skills flagged, recursion halted | the audit log |

The audit log (`actions.jsonl`) already records about 60 kinds of Aura activity, masked as it's written. The Observer is mostly a live view of it.

## 3. Design

- **One source:** `AuditLog.record()` gains a listener. Every entry, already masked, is also published on the existing turn broadcast as an `activity` frame (the Unified Command Stream's feed). There's no second logging service.
- **History:** `GET /v1/activity?limit=200` returns the newest audit entries, so the window has context when it opens. The feed then supplies live events, with the same numbered catch-up and `reset` as the mirror.
- **New records:**
  - `container_started` / `container_finished`: kind, network mode, memory and CPU limits, duration, exit code. Recorded where Aura runs `docker run` (`tools/sandbox.py`, `developer/container.py`).
  - `egress_granted` / `egress_used` / `egress_refused`, recorded in `tools/egress.py`.
  - Neither record holds a query's text beyond what the approval card already showed.
- **The app:**
  - A new **Observer** window, opened from the menu bar and the panel's header, like the Workshop.
  - It shows one row per event: time, type (colour and symbol), a one-line summary, and details on click.
  - Pause/Resume holds the view while events keep arriving, and the newest events come in when you resume.
  - A type filter.
  - The chat ignores `activity` frames.
- **Never blocks:** publishing is an append to the bounded broadcast buffer, so a full buffer drops the oldest frames. Aura never waits for a viewer.

## 4. Scope and non-goals

- No model reasoning ("THOUGHT"): the user's choice, 2026-11-26.
- No tool for Aura to read the log: the user's choice. Log text never re-enters the model, so there's no new prompt-injection path.
- Nothing beyond Aura's own activity (D7).
- No live container sampling (`docker stats`). Containers show their configured limits and duration.
- No change to what the audit log records today, apart from the new container and egress entries.
- `aura-session-review` reports reading the same log is a follow-up.

## 5. Terms

- **Observer:** the window, and its live view of Aura's activity.
- **Audit log:** `actions.jsonl`, the masked record the Observer shows.
- **Activity frame:** one audit entry on the live feed.
- **Live feed:** `/v1/turns/live`, the Unified Command Stream's mirror feed, which now also carries activity frames.

## 6. Unchanged

The Integrity Rule, approval cards defaulting to Deny, R1/R2/R5, the Egress Gatekeeper's behavior, and masking (entries are masked once, when recorded).

## 7. Acceptance evidence

- Offline tests:
  - An audit entry appears on the feed as an `activity` frame, masked.
  - `/v1/activity` returns the newest entries and needs the token.
  - Sandbox and Developer runs record start and finish with their limits and network mode.
  - Egress grants and uses are recorded.
  - The chat ignores activity frames.
  - A slow or absent viewer never delays a turn.
- Swift tests: the Observer store merges history and live frames, pauses and resumes without losing events, and filters by type.
- App: `scripts/build-app.sh`, and the window rendered offscreen with sample events.
- Live, by the user: open the Observer, ask Aura to search the web or run Python, and watch the approval, the container and the egress events appear.

## 8. As built (2026-11-27)

Built as designed, with these changes and clarifications:

- **The server names each entry's type.** `aura.audit.category()` maps every event name to its type, and the feed and `/v1/activity` carry that type. The log file itself doesn't. A test runs every event name in the source through the mapping, so the app keeps no list of its own. HOL Terminal start and stop count as Containers, and their records now include the limits.
- **Turn rows appear only live.** Turns, status lines and turn errors come from the feed's turn frames, not the audit log. They aren't in the history the window opens with, and a `reset` reload brings back only the audit entries. An approval that was answered is the exception: it is an audit entry as well (`approval`, with its decision), so it is in the history. A card that was only raised is not. If the view is paused during a reset, the live-only rows it's holding are kept for Resume.
- **History and the feed never overlap or leave gaps.** `AuditLog.record()` runs its listeners while it holds the log's lock. `/v1/activity` takes the entries and the feed's position together (`AuditLog.snapshot`), so each entry is either in the history or arrives afterwards on the feed, never both. Reading history goes back from the end of `actions.jsonl` only as far as it needs to, so a long log doesn't hold up recording.
- **Container records match what actually ran.**
  - A Developer container is recorded as started only after its egress proxy is up.
  - Its finish is recorded even when an error escapes the run, marked `interrupted`.
  - A sandbox run that finds Docker down records `never_started`.
  - The Developer's egress proxy container isn't recorded separately.
- **The window stops following when it closes.** Reopening it loads the history again. A start that's still waiting for its history when the window closes, or when a second start replaces it, gives up.
- **Turn frames and activity frames share the feed's buffer.** The buffer was doubled to 4,000 frames. A very large burst of audit entries can still push a reconnecting panel into a `reset`.
- **Evidence:**
  - 699 offline Python tests, including `tests/test_observer.py`.
  - 142 Swift tests, including the Observer store and the window rendered offscreen.
  - `code-review` and `security-review`: no vulnerabilities found. The review fixes are listed above.
  - The live check by the user is still to come.

## 9. The Trust Ledger (2026-12-04)

Spec: `Aura/docs/specs/neo-protocol-trust-ledger-design.md` (Part B), approved by Aura. Until now the
Observer was read-only. Its new **Changes** page lets the user act on agent changes; the **Live**
page is unchanged.

- **Change records (B1).** Every agent write to the Vault keeps the file's earlier content first. That
  covers Aura's file tools and each file Create's Ship applies. The content goes in the change store,
  `data_dir/changes/`, named by its SHA-256, mode 0600, outside the Vault and every container. Each
  write is an `agent_change` audit entry: id, path, kind (created, changed, deleted), line counts,
  hashes before and after, and the actor. For Create's Ship it also records who approved it (`by: user`
  or `by: neo` at its Belief level), the session and the tickets. Content is kept for 90 days or up to
  2 GB, oldest first. An expiry is its own entry (`agent_change_expired`).
- **The Changes page (B2).** `GET /v1/changes` lists the records newest first, filtered by actor,
  session or path. Each one offers:
  - **Diff**: the earlier content against the file now.
  - **Flag**: marks it wrong, with a note (`change_flagged`). No file changes.
  - **Undo**: restores the earlier content exactly. If the file changed after the agent's change, the
    server answers with the file as it is now. Undo goes ahead only when the user confirms that state
    (**Undo Anyway**). Inside `Aura/` an Undo is also a commit in the project history.
  - **Edit**: saves the user's own version, written only over the state the user opened.
  - **Correct**: writes a correction linked to the change (below).

  Undo and Edit are recorded as the user's own changes (`by: user`), so they can be undone too.
- **Corrections (B3).** A correction is the user's text, its scope (all agents, Aura, Create and its crew,
  or one agent), the changes it came from, and an optional path fence such as `Wisdom/**`. They live
  in `data_dir/corrections.json` (0600, no links followed). An active correction:
  - goes into the prompts of the agents in its scope, and no others, under the moral code ("The
    user's corrections. These are law.");
  - refuses outright any write by those agents under its fence. The user is never fenced;
  - goes to the Adversary's review, which must BLOCK a ticket that breaks one and name its id.

  Each time one holds, `correction_held` is recorded. The page lists the corrections with how many
  times each has held, and the user can retire one.
- **Proof of Integrity (B4).** Each audit entry carries `prev`, the hash of the entry before it, and
  `actions.jsonl.head` holds the newest entry's hash. Each Neo_Logs session file is chained the same
  way, with its head in `data_dir/neo-log-heads/`. Each save of a `workflow.json` puts its hash in the
  audit chain (`ledger_anchor`). `GET /v1/activity/integrity` checks all of these and the kept
  content. The badge at the top of the window shows "Ledger intact" or where it broke; click it to
  check again. The chain shows tampering; it doesn't prevent it.
- **Attribution (B5).** Every entry says who acted (`actor`): `user`, `aura`, `neo`, a crew member's
  name or `trinity`.
- **Only the user.** Every route here needs the app's token, and the server refuses Create's actor header
  on all of them at every Belief level, Full Approval included.

## 10. The Security page (2026-12-23)

Security containment T6 (`docs/security-containment-plan.md`). The Observer has a third page, **Security**: one read-only case for each file the owner flagged.

- **What a case says.** The file and when it was flagged. The work the lineage records show it reached, by kind and count. The stops: confirmed, told and not yet ended, and those that could not be told. The files on record as written from it: Aura withholds what was written, and a file changed since is not told apart. Every send the affected work made, confirmed ones apart from those that may have gone. Then what stays open on every case: the HOL Terminal, sync programs and other programs on the Mac.
- **What it never says.** It never says that nothing left the Mac: an empty log is not proof. It never says work was stopped, or that nothing was running, beyond the stops on record. When the records of file use are lost or can't be asked, it says so and lists nothing as known. It carries no hash, no whole case id and no id of a piece of work.
- **Where it comes from.** `GET /v1/security/cases`, built in `src/aura/security_case.py`. The hold records and the lineage records keep only hashes of paths, so a name on the card is found by walking the Vault's file names for this view, and is written nowhere. A link is never taken for the file. When the Vault has more names than the walk looks at (200,000), a name that wasn't found is shown as not looked up, never as gone.
- **Who sees it.** The user alone. No tool returns it and it is never added to a conversation. The server refuses the route to a request the app sends while Neo acts in the app (`neo_belief.neo_refusal`, and again in the route).
- **On screen.** The page is covered until the user presses Show, and leaving it drops what was fetched. Before the app carries out any action of Neo's in its own window, a screenshot included, it takes the cases off the screen (`SecurityCaseStore.hideBeforeNeoActs`). An answer to Show that arrives after that, or while Neo acts, is dropped. Closing the Observer window drops them too.
- **Names.** A file name is untrusted. The server writes out every control, direction, zero-width and line-separator character as its code, and the app draws names as plain text, never as Markdown or a link.
- **Nothing here changes a case.** Flagging and releasing stay the owner's own command in Terminal.

No notification is sent for a case. The app's two notifications (an answer from Slack, a card waiting) don't name a held file.
