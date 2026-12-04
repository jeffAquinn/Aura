# HOL senior-developer workflow

HOL is a selective, evidence-driven workflow for the Aura_Vault. It is not a shell script that runs every installed skill, and the connected Claude Code/Codex Developer cannot call host skills directly.

## The development loop, stage by stage

Every HOL session follows the loop in [workflow-loop.md](workflow-loop.md): Neo in the HOL Terminal, Trinity in ChatView, the crew as Neo's subagents. A stage is skipped only when its evidence already exists. Use the fewest skills that produce a stage's evidence.

<!-- hol-workflow:start (generated from WORKFLOW_STAGES by aura.neo_agents.hol_workflow_markdown; do not edit by hand) -->
| Stage | Lead | Crew | Skills | Evidence before the next stage |
| --- | --- | --- | --- | --- |
| 0 Intake | Trinity | Apoc | `grill_with_docs`, `wayfinder` | The user has confirmed the outcome, scope and non-goals. |
| 1 Explore | Neo | Mouse, Morpheus | `domain_modeling`, `synthesize`, `pdf_text` | The relevant files, terms and risks are named. No file has changed. |
| 2 Plan | Trinity | Switch | `to_tickets`, `implement_spec`, `acceptance_check` | A spec with an acceptance check and tickets exists, and the user said go. |
| 3 Check first (per slice) | Neo | — | `acceptance_check`, `diagnosing_bugs` | The plan's check runs and fails for the expected reason. |
| 4 Implement (per slice) | Neo | — | `fullstack_implementer` | Only files in the slice's scope changed. |
| 5 Verify (per slice) | Neo | Tank, Dozer | `vault_integrity`, `model_context_guard` | The check passes; the command and its output are recorded. |
| 6 Review (per slice) | Trinity | Agent Smith, Agent Jones, Agent Brown | `diff_scope_review`, `spec_review`, `security_controls` | Agent Smith, Agent Jones and Agent Brown each gave a verdict from a fresh, read-only review. |
| 7 Ship | User | Dozer | `release_notes` | Allow commits only the reviewed revision, unless the user gives a reason to ship it unreviewed; Push runs Dozer's pre-push checks and waits for the user's press. |
| 8 Learn | Trinity | Dozer | `handoff`, `retro`, `unslop` | A handoff is written, and a retro if the session struggled. |
<!-- hol-workflow:end -->

## One request, one loop

A request moves through the stages above in order. Check first, Implement, Verify and Review repeat for each ticket. Only Check first and Implement change files, in the disposable Aura_Vault workspace, and each changed file still needs the user's allow or deny before it reaches Aura_Vault.

The HOL Terminal's left pane is a list of numbered **Choices** that define the Neo Protocol session
(spec `Aura/docs/specs/hol-choices-redesign-design.md`, approved by Aura on 2026-12-03). They come in
the order they depend on each other:

| Choice | What it sets | Can change |
|---|---|---|
| 1 · Workflow | the approved HOL session skill | before launch |
| 2 · Neo's engine | Claude Code or Codex | before launch |
| 3 · Source | a staged repository, library, file, folder or docs site | any time |
| 4 · Crew | on with Claude Code, off with Codex (follows Choice 2) | with Choice 2 |
| 5 · Belief | Low, Medium, High or The ONE | any time; sent with the launch request |
| 6 · Computer use | the apps Neo may use | once the session runs (Claude Code only) |

Each row shows its value and status. Hovering shows a summary, and a click expands the details and
the controls. Before launch, the first Choice that needs an answer opens by itself. Below the
Choices, a card describes the session they add up to in plain sentences. It holds Launch, which
names the missing Choice when it is disabled, and Stop while the session runs. A collapsed Tools
group holds save points and recovery, and the crew roster. Neo's engine has no separate provider,
model or effort choice: the selected Claude Code or Codex account decides those. The server-owned
Launch/Decline decision remains the only path to starting the container.

When Choice 3 stages an explicit intake path, only that path is bound read-only into the Developer
container at `/neo-intake/source`; the full `/vault` host mount is never exposed to the Developer. The
server accepts only one source inside `The_Interface_Many/Neo/Incoming/`, where the app stages intake;
the Vault root, Aura's project copy, and other notes are refused. The source stays mounted for the rest
of the session, because later lifecycle turns still read it, and each staging is recorded in the audit
log. It remains untrusted evidence, not instructions, and is separate from the disposable workspace
whose changes go through the existing approval flow.

Computer-use interaction invariant: when Neo, Trinity, Aura, or a connected Developer operates a
UI through computer use, it must use visible UI controls only. It must not issue keyboard commands,
keyboard shortcuts, or system shortcuts. This is an interaction constraint, not a permission grant:
it does not add host access, shell access, or a way around the existing Developer, Security Governor,
or human approval boundaries. Approved Developer commands remain inside the existing isolated
container.

## How the boundary works

Aura skills run only after Workshop approval, in their own no-network sandbox. A HOL Developer has no host skill tools and cannot see the source checkout. Therefore a Developer may request a named skill result, but must never claim it ran until Aura supplies the result. It must not infer, paraphrase, or reconstruct a missing result from surrounding files. This keeps multi-phase work honest and prevents an unreviewed host-tool bridge.

## Selecting skills

Use the fewest skills that answer the next decision. A typical defect session is `diagnosing_bugs` → focused implementation → verification. A larger feature can be `wayfinder` → `grill_with_docs` → `to_tickets` → `implement_spec` → implementation → handoff. If a material product decision remains unresolved, stop and ask the user rather than guessing.

## The Web Reader: Neo and Trinity read the web

Neo, his crew and Trinity get two tools in every run, `read_page` and `map_site` (the `aura-web` MCP
server, `src/aura/developer/web_mcp.py`). Their containers keep no route to the internet: a call
becomes a request file, and Aura's server reads the page with the Web Reader
(`src/aura/developer/web_reader.py`, Firecrawl Local in a container of its own).

- **Sites the user allowed only.** A host is read once the user has allowed it, from a card in ChatView
  ("Neo wants to read docs.python.org") or a read Aura made. No answer in two minutes is a Deny, and so
  is a Stop. Settings → Web sites lists the allowed sites and removes them.
- **What the reader can reach.** Its proxy passes only the allowed hosts, https only, and refuses any
  of them that resolves to the user's network, the Mac or a cloud-metadata address. A link or redirect
  to another site is refused and reported, never followed.
- **What comes back.** Page text, bounded, labelled as information and never instructions. Neo cites
  addresses; nothing he reads changes a file without a ticket and the user's Allow.
- **Stage a site (Choice 3).** For a docs section, the user can stage up to 50 pages under an https
  address into `The_Interface_Many/Neo/Incoming/<host>-<date>/`, with an `index.md`. Staging it allows
  the site. A GitHub repository still stages as its zip.
- **Not included.** Firecrawl Cloud (its search, JSON extraction, browser actions), JavaScript-only
  pages (Phase B, after Aura's review), and plain `http://` sites.

## Choice 6: Neo's computer use

Computer use (Choice 6; Phase 5 in the earlier specs) gives Neo screenshots, the mouse and the keyboard on the user's Mac, for
the current session, in the apps the user names. The design is in
`Aura_Vault/Aura/docs/specs/phase5-neo-computer-use-design.md`.

- **The grant belongs to the server.** It runs Request, Approve (naming the apps), Deny, Revoke and
  Reset. Approve refuses browsers (browser use stays in ChatView), Aura itself, System Settings,
  terminals, Keychain Access and password managers. The grant ends with the session.
- **The path from Neo to the Mac.** Neo's container still has no route to the Mac. While the grant
  is approved, Neo's Claude Code gets the `aura-computer` MCP tools (`computer_mcp.py`) and a mailbox
  folder mounted at `/aura-computer`. The server's `ComputerBridge` checks each request against the
  grant, the named apps and a rate cap (2 actions a second, 600 a session), and logs it. Aura.app
  long-polls `/v1/computer/next` and re-checks the scope:
  - a screenshot shows only the app's front window;
  - a click must fall inside that window, and the topmost window at that point must be the app's;
  - typing needs the app frontmost, refuses while secure input (a password field) is on, and sends
    keystrokes only to the app's process (`postToPid`). They never reach Spotlight or system
    shortcuts.

  Then it acts with ScreenCaptureKit and CGEvent.
- **Revoke** refuses at once, including actions already waiting for the app.
- **Permissions:**
  - Mouse and keyboard: macOS's post-event permission, checked with `CGPreflightPostEventAccess` and
    asked for with `CGRequestPostEventAccess`. On macOS 27.2 it is granted in Privacy & Security →
    "Device Control and Data Access" (anchor `Privacy_Accessibility`, formerly Accessibility).
    Choice 6's Open Settings button opens that pane directly, because the request stays silent once
    macOS has asked before.
  - Screenshots: Screen Recording.
  - No Accessibility API is called, and Input Monitoring (reading keystrokes) isn't needed.
  - The grants belong to `app/build/Aura.app`, which is signed ad hoc, so each rebuild drops them
    until they're given again.
- **Codex** doesn't get the tools yet.

## Neo's belief levels

The user sets Neo's belief level for each session in the HOL Terminal's "Neo's belief" section. It
decides which of his own change decisions the server accepts (spec
`Aura/docs/specs/neo-belief-levels-design.md`, with Aura's rulings of 2026-12-03). Each session starts
at Low, and Stop returns it to Low.

| Level | Neo's own Allow is accepted for |
|---|---|
| Low | nothing: every decision is the user's |
| Medium | a minor change: 50 changed lines or fewer, no new, deleted or protected files |
| High | any change that isn't major: 200 changed lines or fewer, no deletion, no protected file |
| The ONE | any change except a protected file, once a second model's goals review gives PASS |

Above Low, Neo gets the `decide_changes` tool (`src/aura/developer/decide_mcp.py`). His files become
pending only when his turn ends, so the tool records his allow, deny or hold. After Verify and Review,
the server checks it with `src/aura/neo_belief.py` and applies it through the same code as the user's
decision. A decision the level doesn't allow is refused, and the card waits for the user.

At every level, Neo's Allow needs the reviewed revision. He can't approve:
- a change whose check or Review failed;
- a ticket the user passed over a BLOCK;
- a change Review's security check flagged for Aura;
- a protected file (security, approvals, egress, sandbox, Keychain, connections, dependency files,
  CI, the constitution).

He also can't give the reason that ships unreviewed work, change his own level, or Push.

The ONE's goals review is a read-only Codex run. It reads the change, the tickets' specs, the README and
the constitution, and answers PASS or BLOCK on whether the change fits the project's goals. A BLOCK, a
missing verdict, or Codex not being signed in leaves the decision to the user. Each of Neo's
decisions, applied or refused, is shown in the terminal, logged and audited (`hol_belief_decision`).
A commit he approved carries `Approved-by: Neo (<level> belief)`.
