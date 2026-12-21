# The development loop

Status: canonical. `WORKFLOW_STAGES` in `src/aura/neo_agents.py` is the source of truth; the table
below is generated from it, and `tests/test_workflow_loop.py` fails if the two differ. The plan
behind it is `docs/specs/workflow-loop-plan.md` in the Vault's Aura folder (2026-12-02).

Aura, Trinity, Create and the crew all follow this loop. It is modelled on how Anthropic recommends
running development work with Claude:

- make the goal specific, and interview the user into a spec when it isn't;
- plan before editing;
- give the agent a pass/fail check to run, and record the command and its output;
- review the diff against the spec with fresh eyes and read-only tools;
- keep context lean, and use the simplest pattern that works;
- enforce hard rules with deterministic controls, and put a human checkpoint before anything ships.

Sources: Claude Code best practices (code.claude.com/docs/en/best-practices), Building effective
agents (anthropic.com/engineering/building-effective-agents), and Claude Code common workflows.

## Stages

<!-- workflow:start (generated from WORKFLOW_STAGES; do not edit by hand) -->
| # | Stage | Goal | Gate (evidence before the next stage) | Lead | Crew | Skills |
|---|---|---|---|---|---|---|
| 0 | Intake | Know what done means. | The user has confirmed the outcome, scope and non-goals. | Trinity | Filter | `grill_with_docs`, `wayfinder`, `resolve_why` |
| 1 | Explore | Understand the code and docs before changing anything. | The relevant files, terms and risks are named. No file has changed. | Create | Analyst, Guide | `domain_modeling`, `synthesize`, `pdf_text` |
| 2 | Plan | A small plan the user approved. | A spec with an acceptance check and tickets exists, and the user said go. | Trinity | Dispatcher | `to_tickets`, `implement_spec`, `acceptance_check` |
| 3 | Check first (per slice) | A check that proves the slice works, failing before the change. | The plan's check runs and fails for the expected reason. | Create | — | `acceptance_check`, `diagnosing_bugs` |
| 4 | Implement (per slice) | One vertical slice. | Only files in the slice's scope changed. | Create | — | — |
| 5 | Verify (per slice) | Prove the slice works. | The check passes; the command and its output are recorded. | Create | Guardian, Chronicler | `vault_integrity`, `diagnosing_bugs` |
| 6 | Review (per slice) | Fresh eyes on the diff against the spec. | Adversary, Auditor and Boundary Keeper each gave a verdict from a fresh, read-only review. | Trinity | Adversary, Auditor, Boundary Keeper | `diff_scope_review`, `spec_review`, `security_controls` |
| 7 | Ship | Land the change safely. | Allow commits only the reviewed revision, unless the user gives a reason to ship it unreviewed. Vault history stays local. | User | Chronicler | `release_notes` |
| 8 | Learn | Leave the next session better than this one. | A handoff is written, and a retro if the session struggled. | Trinity | Chronicler | `handoff`, `retro`, `unslop` |
<!-- workflow:end -->

## Rules

- **Gates.** A stage ends only when its gate's evidence exists. A stage may be skipped only when its
  gate is already met, and the skip is recorded with the reason.
- **Slices.** Stages 3 to 6 repeat for each ticket. Keep a slice small enough to review in one sitting.
- **Edits.** Workspace files change only in the stages Create leads that allow edits (Check first and
  Implement). Every change still reaches the Vault only after the user's per-file decision.
- **Review.** The Adversary, the Auditor and the Boundary Keeper review from fresh context with read-only tools,
  against the spec. Outside review they keep their full tools.
- **Ship.** The user decides each file. Allow commits to `Aura_Vault/Aura`'s history only the
  revision that passed Review, all of its files. Anything else needs the user's reason and is recorded
  as unreviewed; no check runs on it, and the box that asks for the reason says so. When every ticket passed,
  the checks run again before the Ship, and no reason replaces one that can't run: before files ship on a
  reason, the server runs that check again, and while it still can't run the Ship is refused. Deny is never
  gated. The Vault history stays on this Mac.
- **A check that times out at Ship.** The user can Deny, try again, or Hold the files. Hold sends the ticket
  that passed last back to Implement and starts Create's turn on what takes so long (N12, 2026-12-19). An
  earlier ticket's check passed on that ticket's own work, so the cause came later. After that turn the check
  runs again, even when nothing changed: the Mac may only have been busy.
  Public Synthesis changes use the [standalone checkout](HOL_WORKFLOW.md) in the GitHub menu.
- **Stopping.** Aura, as the architect, can stop the loop at any gate when the user's intent is unclear.
- **The plan card.** In a session with a confirmed blueprint, Aura's server asks Trinity for the plan, and the user
  approves it once on its card. That approval opens the tickets in order, from the stored text. It covers one cycle,
  and each file still needs an Allow (P3 and P4, 2026-12-08).
- **The chain.** When a cycle ships, the server asks Trinity for a Learn draft and then for the next cycle's plan, which
  waits for its own card. A goal takes four cycles at most. It ends when the user accepts Trinity's word that it is
  complete, or ends it; the server never ends it alone (P9 and P10, 2026-12-19). A request that
  ends without an answer (Stop, or an engine's failure) is still owed: the card asks again, or skips the draft.
- **The consult.** In Check first or Implement, Create can ask Trinity's adviser a question, three times a ticket. The answer
  is advice: it opens no ticket, changes no check and overturns no verdict (P11, 2026-12-08).
- **The acceptance test is the user's.** When ticket 0 of an approved plan passes Review, a card shows the test's
  files, and nothing else starts until the user approves it, at every belief level (P6, 2026-12-19). Approve
  locks the files by their SHA-256 and starts the next ticket; it is no Allow. Deny, the default, sends ticket 0
  back to Implement with the user's note. A later change to a locked file, or a new file beside it that tools load by
  themselves (`conftest.py`), fails Verify and brings the card back; Deny then
  has the server put the approved files back, byte for byte. While a ticket is open, the test stays in the workspace when
  the waiting files are denied. What the user changed in the Vault is never undone by that: the card asks. No handoff replaces a blocked ticket 0. Ship compares the hashes before any check
  runs. An ended session has no card, so its files then ship only as unreviewed, on the user's reason.

## Root cause after a failure

Every blueprint suggests `diagnosing_bugs`. With the skill selected, Create traces an unexplained
check failure before fixing it, raising a blocker or writing a retro. Each answer points to
evidence. Read the links backwards with “therefore” and keep competing explanations separate.
A missing observation calls for more instrumentation. The chain remains a hypothesis.

The adviser can help challenge the links. Trinity asks for the chain when learning from a
struggle or replanning a failed whole-goal check. A retro can turn the proposed cause into
a deterministic regression check. See [the server review](HOL_WORKFLOW.md#root-cause-advice).

## The record

Each Create session keeps one record of the loop, `workflow.json`, beside its workspace
(`src/aura/neo_workflow.py`). The record holds the workflow's stage, its tickets, every move, and the
evidence that allowed each move. Only the moves the contract permits are accepted.

- **HOL Terminal.** The Create panel's "Development loop" block reads this record. It shows the
  workflow's stage, each ticket's stage, and the ticket's latest evidence: a check's command and
  status, or a reviewer's verdict. Stage names come from `WORKFLOW_STAGES`.
- **Neo_Logs.** Each saved ticket, move and piece of evidence is also written to the session's log
  as a `workflow_ticket`, `workflow_move` or `workflow_evidence` event. The session summary gets a
  Workflow section listing the stage, the tickets, and each ticket's latest evidence.
- **Failures.** A failure to write the log never stops the record.

## The Verify gate (W4)

- **Tickets.** Forwarding Trinity's handoff opens a ticket: its Goal is the title, its Scope the
  scope, and its `Check:` line the agreed check. The Forward is the recorded reason for Intake,
  Explore and Plan.
- **Who runs the check.** Aura's server runs the agreed check itself, in its own container: Create's
  image, no engine, no credentials, no network, and the workspace mounted read-only. Only that run
  is evidence. Create can't write it.
- **Check first.** Before Create's turn, the check must fail on the unchanged workspace. The ticket
  then moves to Implement. A check that already passes can't prove the change, so the ticket stays
  put.
- **Verify.** After a turn that changed files, the check runs again.
  - A pass moves the ticket to Review on that exact snapshot.
  - A failure sends it back to Implement, and Create's next turn gets the end of the output.
  - A timeout or a Stop moves nothing.
- **Earlier tickets' checks.** When a ticket's own check passes Verify, the server also runs the
  checks of the tickets that passed before it in this workflow, on the same workspace. If one no
  longer passes, that failure is recorded on the current ticket and it goes back to Implement.
  Above Low belief the server starts Create's fix itself, once; the same failure twice stops for the
  user. At Low every retry, and every next ticket, is the user's to start, with Hold (P5). A cancelled ticket, or one sent back when its
  files were denied, is not passed and its check isn't run (2026-12-08; until then a broken
  earlier check was found only by the Final Integrity Check at Ship).
- **No check.** A handoff without `Check:` opens a ticket whose check is recorded as `missing`.
  That ticket can't complete Verify.
- **A check over several lines.** The check is everything from `Check:` to the next field, without a
  code fence or backticks, and it is never cut. The Forward card shows the whole command that will run.
- **A check that already passes.** The ticket is blocked and Create doesn't start. Forwarding a revised
  handoff cancels the blocked ticket and opens a new one.
- **One ticket at a time.** The first ticket not yet passed or cancelled holds the queue, even while
  it waits in Review. A later handoff's ticket waits behind it.
- **A check may write files; they are thrown away. The copy leaves out caches and build output (`__pycache__`, `node_modules`, `.venv` and the like), as the workspace snapshot does, so a check never depends on them. After a failed check, a turn that only adds or removes such a folder still gets the check once more; a turn that changes nothing at all doesn't. The Developer image turns Python's bytecode cache off for every run.** The server mounts the workspace read-only at
  `/src` and runs the check in `/work`, a copy held in the check container's memory. What the check
  writes never reaches the workspace or the Vault (2026-12-07; until then `/work` was read-only and
  a check that wrote beside its script could not pass).
- **What a pass is tied to.** The ledger takes every snapshot itself, so no caller can supply one.
  A snapshot covers each file's content and mode, each link and its target, and each folder, empty
  ones included. Top-level dot-folders, `.git` and generated folders are outside it, so a check must
  not depend on them. Only the server ("Aura") may record a check.
- **The Stop hook (Claude Code only).**
  - It runs the check the way the server does: in `/work`, with a bare environment that doesn't
    include the Claude token.
  - When an earlier ticket's check sent this ticket back, the hook runs that check too, after the
    ticket's own one passes, and the reminder names the earlier ticket (P13).
  - It blocks the end of Create's turn once. After that, Create is asked to explain why the check can't
    pass, but that explanation isn't checked. What is enforced is the server's run after the turn.

Design and Aura's review: `Aura/docs/specs/w4-verify-gate-design.md` in Aura_Vault.

## Plan-only turns (W5)

Create changes files only while the ticket at the head of the queue is in Check first or Implement, the
stages whose `edits` flag is set in `WORKFLOW_STAGES`. Every other Create turn is plan-only:

- ordinary chat with no ticket;
- Intake, Explore and Plan;
- a ticket in Verify, Review or `blocked`.

On a plan-only turn, Create's container mounts `/work` read-only. The kernel refuses every write,
whether from Claude Code's tools, the shell, a crew subagent, or Codex. Create's prompt and the terminal
say the turn is plan-only and why. The HOL panel shows "Plan-only" or "Edits allowed", and Neo_Logs
records `plan_only` on each turn. To change files, forward Trinity's handoff: it opens a ticket.

Claude Code's `--permission-mode plan` is not used. The read-only mount already enforces the rule
for every tool, and plan mode's handling of read-only shell commands in a headless run is
unverified.

## The review pass (W6)

When a ticket's check passes Verify, Aura's server runs the review itself. The Adversary, the Auditor
and the Boundary Keeper each review the change in turn, each in a fresh Claude Code process with no context
from Create.

**What each reviewer gets:**
- the forwarded handoff, saved on the ticket as its spec;
- the exact diff that passed Verify;
- the server's check evidence;
- the verdicts given earlier in this round.

**What a reviewer can do.** Read-only is enforced, not requested:
- the workspace is mounted read-only;
- only Read, Glob and Grep are allowed, in `dontAsk` mode;
- Edit, Write, Bash, Agent, WebFetch and WebSearch are refused;
- there are no subagents, no MCP servers, and no hooks (managed settings with
  `allowManagedHooksOnly`).

The one exception is the sandbox tool (S4, S7). While the user has it on, each reviewer also gets
`run_in_sandbox`, the `aura-sandbox` MCP server's single tool. It runs one command in a throwaway
microVM with a read-only copy of `/work`; the reviewer still can't edit, delegate or reach the web.
The reviewer's prompt names the tool only when it has it, with S7's rule: use the sandbox only to test a claim
you can't settle by reading; its result is never evidence on its own, and a PASS rests on the diff,
the spec and Aura's agreed check.

Codex can't be restricted this way, so the review always runs on Claude Code. Without Claude Code,
the ticket waits in Review.

**How the verdicts count:**
- The server records each verdict (`VERDICT: PASS` or `BLOCK` on the report's first line) in the
  ledger. A report without that line counts as BLOCK. A run that fails records nothing, and the
  review runs again before the next message.
- Three PASS verdicts pass the ticket. The chain stops at the first BLOCK, and the ticket stays in
  Review.
- After a BLOCK, the user's next message sends the ticket back to Implement, and from there through
  Verify and a fresh Review. Instead, the user can override the BLOCK with a reason
  (`POST /v1/hol/terminals/{id}/override`). Only the user can do that, and the ledger records it.
- A ticket can pass only on the revision that passed Verify. If the user denies files after Verify,
  the ticket goes back to Implement.

Outside this pass, Create's crew keep all of Create's tools. Create can still ask a reviewer for advice
during its turn, but that advice is not a verdict.
