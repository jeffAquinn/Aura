# HOL senior-developer workflow

HOL is a selective, evidence-driven workflow for the Aura_Vault. It is not a shell script that runs every installed skill, and the connected Claude Code/Codex Developer cannot call host skills directly.

## The development loop, stage by stage

Every HOL session follows the loop in [workflow-loop.md](workflow-loop.md): Create in the HOL Terminal, Trinity in ChatView, the crew as Create's subagents. A stage is skipped only when its evidence already exists. Use the fewest skills that produce a stage's evidence.

<!-- hol-workflow:start (generated from WORKFLOW_STAGES by aura.neo_agents.hol_workflow_markdown; do not edit by hand) -->
| Stage | Lead | Crew | Skills | Evidence before the next stage |
| --- | --- | --- | --- | --- |
| 0 Intake | Trinity | Filter | `grill_with_docs`, `wayfinder`, `resolve_why` | The user has confirmed the outcome, scope and non-goals. |
| 1 Explore | Create | Analyst, Guide | `domain_modeling`, `synthesize`, `pdf_text` | The relevant files, terms and risks are named. No file has changed. |
| 2 Plan | Trinity | Dispatcher | `to_tickets`, `implement_spec`, `acceptance_check` | A spec with an acceptance check and tickets exists, and the user said go. |
| 3 Check first (per slice) | Create | — | `acceptance_check`, `diagnosing_bugs` | The plan's check runs and fails for the expected reason. |
| 4 Implement (per slice) | Create | — | — | Only files in the slice's scope changed. |
| 5 Verify (per slice) | Create | Guardian, Chronicler | `vault_integrity`, `diagnosing_bugs` | The check passes; the command and its output are recorded. |
| 6 Review (per slice) | Trinity | Adversary, Auditor, Boundary Keeper | `diff_scope_review`, `spec_review`, `security_controls` | Adversary, Auditor and Boundary Keeper each gave a verdict from a fresh, read-only review. |
| 7 Ship | User | Chronicler | `release_notes` | Allow commits only the reviewed revision, unless the user gives a reason to ship it unreviewed. Vault history stays local. |
| 8 Learn | Trinity | Chronicler | `handoff`, `retro`, `unslop` | A handoff is written, and a retro if the session struggled. |
<!-- hol-workflow:end -->

## Who does what in Create

"Create" is the app's name for this workflow. The roles below are fixed by `src/aura/neo_agents.py` and hold at every Belief level, Full Approval included. Read this section before describing the process to anyone.

| Who | Where | Does | Never does |
|---|---|---|---|
| **Trinity** | ChatView | Plans and reviews. She leads Intake, Plan, Review and Learn: she turns the goal into a plan with a check, writes the handoff the user forwards to Create, and reviews its results. | Change a file, run the engine, integrate, ship or push. She can't reach Create except through the user's Forward. |
| **Create** | HOL Terminal | Builds. It leads Explore, Check first, Implement and Verify: it is the only role that runs Claude Code or Codex, and every changed file comes from its workspace. Integrating the change with the rest of the project is its work. | Approve its own output beyond what the session's Belief level allows, or Push. |
| **The user** | HOL Terminal | Uses Allow to save reviewed files in the local Vault. | |
| **Aura's server** | neither pane | Runs each ticket's agreed check before and after Create's change, and runs the three read-only reviewers (the Adversary, the Auditor and the Boundary Keeper). With the sandbox tool on, a reviewer may use the sandbox only to test a claim it can't settle by reading; its result is never evidence on its own, and a PASS rests on the diff, the spec and Aura's agreed check. Only the agreed check's runs and the reviewers' verdicts count as evidence; a sandbox run never does. | |
| **Aura** | ChatView | The architect for the user's intent. While a session runs she speaks as Trinity, and returns when it ends. | |

Trinity plans in ChatView. Create builds and integrates in the HOL Terminal. Allow records the change in local history.

For public Synthesis work, use the GitHub menu with the standalone `Aura_Vault/aura-synthesis` checkout. Aura checks every commit for paths outside `LICENSE` and `recipes/`, hidden paths, symbolic links and submodules. Review the contents and commit messages yourself before publishing. Push a branch and open a pull request for protected `main`. Pull requires a clean checkout and a fast-forward. These checks apply in Aura. Other Git clients have their own settings.

**What Full Approval changes, and what it doesn't.** Belief levels change one thing: how much of the Ship decision Create may make itself. At Full Approval it may Allow any reviewed change except a protected file, once a second model's goals review passes, and it may use the Aura app and answer some of its cards. The roles don't move: Trinity still plans and reviews, Create still builds, and Push stays the user's at every level.

There is no separate certification, monitoring or user-support stage. Review is the three reviewers' verdicts, and Learn is a handoff and a retro.

## One request, one loop

A request moves through the stages above in order. Check first, Implement, Verify and Review repeat for each ticket. Only Check first and Implement change files, in the disposable Aura_Vault workspace, and each changed file still needs the user's allow or deny before it reaches Aura_Vault.

### The loop runs until a person is needed (2026-12-06)

One message used to be one turn. Above Low belief, after a turn, the workflow record's new evidence says whose move is next, and when it is Create's the server starts its next turn itself (review `Aura/docs/specs/create-process-review.md`, C1). Two cases count:

- **Its change failed the agreed check.** The files are held in the workspace, as Hold does, and the next turn starts with the check's output in front of it. Nothing reaches Aura_Vault, and each file still needs an Allow.
- **The next ticket is up and Create held the passed ticket's files** at its belief level, so the next one stacks on them. Files still waiting are a Ship decision, and files it denied or shipped change what the next ticket starts from, so the loop stops for the user in both cases.
- **The goals review blocked its Allow** (Full Approval, 2026-12-07). The server records the review's whole reason, reopens the ticket that passed last (`passed → implement`) and holds its files. Its next turn starts with that reason. The revised diff needs Verify and a fresh Review before any Allow, and a second block in a row is the user's turn.

At **Low belief** the server starts no turn by itself (`create-full-cycle-design.md` P5). A retry after a failed check, and each next ticket of an approved plan, waits for the user: the terminal says what waits, and **Hold and let Create retry** (or **Hold for Create's next turn**, when the next ticket is up) keeps the files in the workspace and starts that one turn. If the files are already held, for example because the level was lowered after Create held them, a message doesn't start the next ticket either: the button is shown for them too. The Hold is recorded as the user's, so Create decides nothing about those files afterwards.

The server's note to Create is marked as the server's, never as the user's message, and each automatic turn is one `hol_agent_continued` audit entry and one line in the terminal ("Aura continues (turn 2 of 4): …"). The loop stops, and says why, when:

- the ticket reaches Review, is blocked, or its files are ready to Ship (those are the user's or the reviewers');
- the check fails twice with the same output (run times aside);
- a turn changes nothing (the check has nothing new to run on);
- Create reports a blocker;
- the turn budget or the time budget runs out (`AURA_CREATE_AUTO_TURNS`, default 3 after the user's own; `AURA_CREATE_AUTO_SECONDS`, default 1200; 0 turns restores one message, one turn). Both budgets are doubled above Low belief, the only place they count: the user has said Create may decide more by itself. The level is read before each turn the server starts, so lowering it to Low mid-run ends the loop after the turn that is running. The app waits four hours for the reply, and the server cuts the time budget so that the last turn it starts still ends inside that wait;
- the goal's acceptance test waits for the user (P6): ticket 0 passed Review, or a later ticket changed the test that was approved. Only the user can answer that card; its route (`/plan/acceptance`) is closed to Create. The audit log has `hol_acceptance_approved`, `hol_acceptance_denied` and `hol_acceptance_changed`, and the record is `acceptance.json` beside `plan.json`, which no container mounts;
- the user presses Stop, or a turn fails.

Files the user held stay the user's until they are decided, whoever holds them next (the server's loop, or Create): Create can't Allow or Deny them at any belief level. The workflow record names Aura, not the user, for a hold the server made.

When a reviewer blocks a ticket, the review card offers two actions, and the audit log says which one happened (`hol_agent_changes_held` carries `action`; a return also writes `hol_agent_returned_to_neo`):

The app shows this lead as "Create", while the server's code keeps its original label, `neo`: the button is Return to Create, and its route (`/return`), method (`return_to_neo`) and audit rows (`hol_agent_returned_to_neo`, `action: "return"`) use that label. Search the audit log for "neo".

- **Return to Create** sends the ticket back to Implement with its files and starts Create's turn. It takes nothing over: once the fix is verified and reviewed afresh, Create may allow it at its belief level. Only the user can press it.
- **Hold for Create's next turn** is the user's takeover, and it starts that turn. The files stay in the workspace and become the user's to decide, and a later Return to Create doesn't change that. When the open ticket is in Check first (it stacks on the held files) or back in Implement, the server then starts Create's turn with a note of its own. It starts nothing on a reviewer's BLOCK, after Create's blocker report, or after the same failure twice: there the next words are the user's. After a check that timed out when the user pressed Allow, Hold also applies with every ticket passed: the ticket that passed last goes back to Implement, and Create's turn looks for what takes so long (N12).

**Notes.** Each turn is a new run of the engine, so Create keeps a notes file at `/aura-notes/notes.md`. It lives in the session's run folder, outside the workspace: it is never collected as a change and never reaches Aura_Vault. Its newest 4,000 characters are in its next prompt, masked and labelled as data. It is removed with the session.

**Blocker report.** When something outside its reach stops the work (a missing tool, an unreadable source, a check that can't run), Create writes the reason to `/aura-notes/blocked.md`. The file is cleared before each turn, so only this turn's report counts. The server reads it once when the turn ends (also when the turn fails, so the reason arrives with the failure), shows "Create reports a blocker: …", records `hol_agent_blocked` (the size, not the text), and starts no further turn.

**Changes from the first live run (2026-12-06).**

- **Create's decision is made in advance.** At Medium belief and above, Create calls `decide_changes` during its turn. The server then runs the ticket's check and the three reviewers, and only then applies its decision. An allow ships the files if all of them pass and the level covers the change. In the live run it held a finished change because the review hadn't run yet, and the hold was refused. Its instructions now say that the review not having run is no reason to hold.
- **Files left out of Create's copy.** Personal data never reaches its container. The session's first lines list what was left out, by path and kind. Create is told only how many files and of what kinds, never a path: it may not list personal files, and a name can itself be personal. The drift check ignores them, where it once refused every turn because of them.
- **The file-change review card (2026-12-07).** Each pending file shows a summary and flags that Aura's server writes from the file and the ticket, never from Create's report: new, changed or deleted, its size, and whether it is inside the ticket's scope. A flag marks a risk: outside the scope, a deletion, a path that leaves the folder or follows a symlink, a credential or personal-data shape, a binary. A note says what kind of change it is and acts on nothing: it overwrites an existing file, it is code that can be run, it is large. Both are advisory and best-effort, so a file with no flag has not been checked safe. Every switch still starts at Deny. "Allow only unflagged files" sets the switches for you to read before you apply them. "Send flagged files back to Create" removes the flagged files from the workspace, keeps the rest for your decision, and returns the ticket to Implement with the flags as the reason. A flag for a report that doesn't match the files comes later: it needs a file list in Create's report.
- **A refused turn shows its reason** in the terminal, Vault file names included, when it is one bounded line with no absolute path.
- **Create's card names the turn.** Its first lines say what the turn that just ended could do ("This turn could edit the workspace copy") and what the next one may do ("Next turn: read-only workspace (plan-only)").
- **Trinity keeps the last session's conversation.** When a session ends, its last 16 ChatView turns are saved on this Mac, masked, in Aura's data folder. The next session's Trinity reads them as background for a week. Create never reads them, the files and the user's new messages win where they differ, and New Chat removes them.
- **Trinity is asked for the plan when a session starts with a confirmed blueprint** (2026-12-08, `create-full-cycle-design.md` P2). The app sends no words of its own: Aura's server builds the request from the blueprint it stored at launch, labels the goal as the user's words and the tasks as Aura's proposal, and records it as "Aura (automatic)" (`hol_plan_requested`), never as the user's message. Trinity answers on her engine, as for a typed message, with one plan: ticket 0 (the acceptance test), up to seven tickets that build, and a whole-goal check (`neo_plan.py` reads it). The Launch card names the engine the goal goes to. A plan's handoffs get no Forward card of their own: they are approved together on the plan card (below). A session launched from ChatView's own card sends your message instead.
- **The plan card: one approval for a Create cycle** (2026-12-08, `create-full-cycle-design.md` P3 and P4). When Trinity's reply holds a plan, the server parses it (`neo_plan.py`) and keeps its own copy; ChatView shows that copy on a card above the chat box: every ticket with its size, stages, skills, check and whole handoff, the whole-goal check and the failure it must show now, and the loop's limits. Deny is the default. The card works at every Belief level; each file still needs an Allow, the user's or Create's within the level.
  - **Approve plan** is the user's only: the route isn't one Create may use in the Aura app, at Full Approval either. The server checks that the card is still Trinity's newest plan (the digest covers every handoff's text, the order, the checks and the session), that no ticket is open and no file waits, and runs the whole-goal check, which must fail with the plan's expected failure. A check that passes, fails for another reason or can't run refuses the plan and shows its output.
  - It then stores the plan in `plan.json` beside the workflow record, where no container reaches it, reads it back, opens every ticket in order from that stored text, and starts Create on the first. The approval is used up: the stored plan authorises the tickets, and a later plan from Trinity isn't offered while this one is approved. A change to a ticket is a handoff the user forwards. The tickets stack in Create's workspace and reach the Vault in one Ship after the last one passes.
  - Audit: `hol_plan_proposed`, `hol_plan_approved` (digest, ticket count, Belief level, the limits shown), `hol_plan_ticket_opened` for each ticket against that digest, `hol_plan_refused`, `hol_plan_denied`, and `hol_plan_ended` when the session ends.
  - **What a plan needs** (N1 and N2, 2026-12-18). Under `Expected failure:` a plan may have a `Needs:` line: up to 12 PyPI names, each optionally with one exact version (`openpyxl, attrs==24.2.0`). It is part of the approval's digest, and a line that can't be read refuses the plan, as does one that names packages under another word (`Packages:`). Trinity's guidance shows her the line and lists what the check container already has, taken from the image's own list (N5). When the plan is proposed, the server resolves the names for the Python of Create's container, held to every package already in it: a need can add a package, never replace one. Each package that comes in, those pulled in by others too, gets the check a Workshop module gets, on the file the container would load (`governor/needs.py`). Approve waits for the check. A red finding, a conflict, a file or command that would replace another package's, or a check that can't finish refuses the plan and names the package; Trinity reads the reason in her next turn. The card lists every package above the tickets (N3): name and version, whether the plan asks for it or another package pulls it in, its licence, the start of its file's hash, and each warning with its reason. Approve sends back a fingerprint of that list, and the server refuses an approval that doesn't match it, so the warnings are part of what is approved; the approval's audit line holds the fingerprint. A package that pytest would load as a plugin is refused, because it would run in every check. Audit: `hol_plan_needs_checked`, `hol_plan_needs_refused`.
  - **How they are installed** (N4, 2026-12-18). Pressing Approve builds an image for the goal before anything else happens (`developer/needs_image.py`). The approval's fingerprint also covers the ID of Create's own image and the platform. Aura fetches each approved file and compares its hash, a container with no network installs them, and Docker lists what the install changed: every file Aura itself read in those packages and every command they declare must be there, and anything else means no image. The whole-goal check, every ticket's check and Ship's rechecks then run on that image, for a kept session too. No engine does: Create, the reviewers and Trinity stay on the plain image, because their containers hold the engine's sign-in and what you allowed it (Aura's ruling, 2026-12-18). Create and the reviewers are told which packages the checks have. If the image can't be built, the plan isn't approved and no ticket opens. The recipe is kept in `plan.json`, so a missing image is made again from the same files and nothing is resolved twice. The check container has no sign-in and no network, so what a package could still do there is make a check pass, as the card says. If the image can't be made, Create doesn't start, and a Ship whose tickets all passed stays blocked while its recheck can't run. Files that haven't passed can still ship as unreviewed with a written reason, as before; the box that asks for it says that no check runs. An image is removed at a later approval once it is 30 days old and no goal, live or kept, names it. If Create's own image has changed and a goal's image is gone, the plan has to be proposed again. Audit: `needs_image_built`, and `needs_image` on each check's start.
  - **What was missing** (N6, 2026-12-18). When a command fails because a tool or Python module isn't there, Aura notes its name and the place, once a session: the check container, Create's container (the reviewers and Trinity run there too) or the sandbox. The goal's own files don't count. It is an observation and decides nothing. `uv run python scripts/sandbox-needs-report.py` counts them with the packages goals were approved with, and lists what to consider for the standard image; you decide. Audit: `hol_sandbox_miss`.
  - **Abandon goal** (P8, 2026-12-18) is the user's way out of an approved plan. Its row is above the HOL Terminal's output while the plan runs, and works between turns until the plan ships. It asks first and lists every file that would be dropped, as the server reads them from the workspace then (a turn that failed may have left some); keeping the goal is the default. The server refuses if the plan, the files or their contents changed since it asked, and the route isn't one Create may use. The plan ends, its open tickets are cancelled, its unshipped files are dropped, and the workflow's record is kept beside the session; if that record can't be saved, the goal stays as it was. Files already allowed stay in the Vault. Trinity can plan the session's goal again; a different goal needs a new session. It waits while an Allow or Deny is being applied. No plan is approved while files wait, held or not, so every file dropped is the goal's. Audit: `hol_goal_abandoned`.
  - **The whole-goal check at the Ship** (P7, 2026-12-19). Once every ticket has passed, the server runs the plan's whole-goal check on the files about to ship: after the acceptance test's lock, before the tickets' own checks. It failed when the plan was approved, so a pass is what shows that the goal was built. If it doesn't pass, nothing ships, and a written reason doesn't get around it. With only some files allowed, it runs on a copy without the others, so it speaks for what would ship. The user can press Hold (the ticket that passed last goes back to Create, with what the check printed), forward a new handoff from Trinity (its ticket builds on the waiting files), Deny the files, or abandon the goal. An interrupted run or a Docker that is down offers no Hold, because Create can't fix it: try again. Files of a session that has ended get the same check. A Ship in the middle of a goal, while a ticket is still open, runs it only if it has already failed for those files.
  - **The goal's budget** (P7). Five Create turns, 20 minutes and $1 for each ticket of the plan. The card shows the totals and the approval covers them. Minutes count whole turns, with their checks and reviewers; reviewers count towards dollars too, but not towards turns. Codex reports no cost, so with it only turns and minutes limit Create. Once any of the three is spent, the server starts nothing more by itself for that goal. Each message from the user, or press of Hold, still runs one turn. The row above the terminal shows what is used. A turn that has started is never cut short, so the last one can go past the limit. The session's own $2 cap doesn't stop an approved goal.
  - **The estimate** (P7, `goal_budget.py`). The card gives a range of minutes and dollars, worked out from the newest finished runs in the audit log: Create's on the same engine, and the reviewers'. With fewer than five of either it says there is no estimate. Dollars are at API prices, not what a subscription is charged. Tokens aren't recorded, so there is no token figure.
  - **Chained cycles** (P9, 2026-12-19, `goal_chain.py`). A goal that needs more than one plan takes up to four cycles, each with its own plan card, approval, budget and Ship. When a cycle's reviewed files have shipped, its approval covers nothing more. Aura then asks Trinity for the next plan, from the server's own records alone: your goal, the earlier plans with their state and Ship commit, the tickets with their checks' results, the whole-goal check's result, the changed paths with line counts, and the budget used. It never sends shipped contents, Create's transcript or notes, or a reviewer's words. The next plan waits for your Approve, beside the earlier cycles on the same card: each one's plan in full, its tickets' results and its changed paths. If Trinity finds nothing left to build she says the goal is complete, and you accept that or ask for another cycle. **End the goal here** stops the chain between cycles, **Abandon goal** during one, and what shipped stays either way. After the fourth cycle Aura asks for no further plan. The record is `goal.json` beside `plan.json`. Audit: `hol_cycle_shipped`, `hol_goal_complete_proposed`, `hol_goal_answered`, and `hol_plan_requested` with the cycle's number. A Ship with a written reason is recorded as unreviewed and doesn't end a cycle.
  - **Learn is drafted** (P10, 2026-12-19). When a cycle ships, Aura first asks Trinity to draft the handoff for the next session, with a short retro if tickets went back to Implement twice or more. It is a message in ChatView: nothing is saved unless you ask, and that write has its own card. If she doesn't answer (an engine's failure, or your Stop), the draft is still owed: the card offers to ask again or to skip it. A note from the goals review reaches the request only as quoted text of at most 600 characters. Audit: `hol_learn_requested`.
- **Create can consult Trinity's adviser** (2026-12-08, `create-full-cycle-design.md` P11, `neo_consult.py`). Trinity plans and reviews on an engine, which reads Create's workspace. For judgment in the middle of a ticket Create has a `consult_trinity` tool, answered by the model picked in ChatView when the session launched. That model is named on the Launch card with what goes to it (its questions, the file excerpts it quotes, and the ticket's context: your goal, the plan's tickets and the check's output) and where: to its vendor, or nowhere for a local model. **Hard rule (the user, 2026-12-08): the adviser never changes during a session. To use another model, start a new session.** Only the launch sets it; no request, tool or setting changes it afterwards, and a test fails if code is added that does. With no model picked, or on a launch from ChatView's own card (which names no adviser), there is no tool. A local adviser must run on this Mac: one reached on another machine is refused at launch.
  - The adviser gets one call with no tools, no conversation and no Vault. Its prompt is built by the server: the session's goal, the ticket's handoff, the plan's other tickets in order with their state (from the workflow record, the server's own copy of every handoff it opened, plus any ticket of the approved plan not opened yet), the plan's whole-goal check when there is one, the ticket's check and its newest result, then Create's question and findings. The whole prompt is masked and checked for personal data before it leaves.
  - Before anything is sent the server checks the request (the Adversary's check): an adviser exists, the session isn't stopped, a ticket is in Check first or Implement, the ticket has had fewer than three consults, no other consult is waiting, the sizes are within limits, and the text holds no personal data. A refused request is logged and never retried.
  - The answer returns as "Trinity (adviser)" with the model's name: masked, cut to 6,000 characters, fenced, and with any plan or handoff marker defused. It opens no ticket, changes no scope or check, and approves nothing. If it conflicts with the ticket or the plan, they win, and a change to the plan is a replan for the user. After a reviewer's or the goals review's BLOCK, a consult can happen only on the turn that follows, and it can't overturn the verdict.
  - The adviser has 120 seconds; with no answer Create carries on. The time is part of its turn, so it counts against the loop's time budget. Each consult is one `hol_consult` audit row with the model, its vendor, the seconds and the tokens; the terminal shows the question, the answer and the tokens used. Tokens are shown, not dollars (the user, 2026-12-08). A consult counts against the ticket's three only once it is sent; after a timeout the adviser isn't asked again in that turn; an answer that arrives after the turn ended is dropped.
  - Create is told to check each claim the adviser makes against the files and to say which it checked. That report is its own account. The server's checks and the reviewers' verdicts remain the only evidence.
- **"Change in the HOL Terminal" keeps your message.** Trinity answers it when the session launched from the Choices starts, as she does after Confirm and launch. A newer message replaces it.

**The prompt's last lines** name the ticket, its scope and its check, the date and how long the session has run, and ask for a report that separates what was done, verified, unresolved, and decided without the user.

The HOL Terminal's left pane is a list of numbered **Choices** that define a Create session
(spec `Aura/docs/specs/hol-choices-redesign-design.md`, approved by Aura on 2026-12-03). They come in
the order they depend on each other:

| Choice | What it sets | Can change |
|---|---|---|
| 1 · Goal | your goal and the blueprint you confirm (below) | before launch; skills can be added while it runs |
| 2 · Create's engine | Claude Code or Codex | before launch |
| 3 · Source | a staged repository, library, file, folder or docs site | any time |
| 4 · Crew | on with Claude Code, off with Codex (follows Choice 2) | with Choice 2 |
| 5 · Belief | Low, Medium, High or Full Approval | any time; sent with the launch request |
| 6 · Computer use | the apps Create may use | once the session runs (Claude Code only) |

Each row shows its value and status. Hovering shows a summary, and a click expands the details and
the controls. Before launch, the first Choice that needs an answer opens by itself. Below the
Choices, a card describes the session they add up to in plain sentences. It holds Launch, which
names the missing Choice when it is disabled. While the session runs, the card is the active
blueprint: the goal, the loop stage and the skill it uses, and **Return to Aura**, which stops the
session as Stop did. A collapsed Tools
group holds save points and recovery, and the crew roster. Create's engine has no separate provider,
model or effort choice: the selected Claude Code or Codex account decides those. The server-owned
Launch/Decline decision remains the only path to starting the container.

### Choice 1: Goal and Blueprint

A **blueprint** is the plan for one Create session: a kind of work, a few tasks, and the skills Create and
its crew get. The spec is `Aura/docs/specs/hol-blueprint-design.md`, approved by Aura on 2026-12-03,
and the code is `src/aura/neo_blueprints.py`.

- **Stage A.** You describe the goal, or start from an approved workflow, which fills in its purpose
  and ticks its skill. **Propose blueprint** asks Aura. Aura's local model sees the goal, the approved
  team skills' purposes, and a one-sentence description of the source staged in Choice 3 (its kind,
  name, size and file types, never its contents). The model proposes one of seven kinds: Research &
  Design, Discovery & Analysis, Build, Fix, Write, Review or Gather & Curate. It is told that reading
  web pages and the staged source are Create's tools, not skills. Its reply is checked: the kind's
  suggested skills are ticked along with the model's picks, a skill that isn't approved is never
  ticked, and a gap that only names web reading is dropped. A reply that doesn't parse is asked for
  once more; after two, or when no local model is active (or the active model is a cloud one), the
  plain match of words proposes, and the row says so. The plain match accepts word forms ("scraped",
  "organizing") and leans to Discovery & Analysis for a staged code source and to Gather & Curate
  for any other staged source. When it finds no kind at all, the row asks you to choose one.
- **Gather & Curate.** Create reads the Choice 3 source at `/neo-intake/source` (read-only) and writes
  Markdown notes into its Vault copy: facts and reference notes in `Knowledge/Neo`, lessons and
  principles in `Wisdom/Neo`. Each note cites its source and is a ticket whose check confirms the
  file. Nothing reaches the Vault until you allow each file at Ship.
- **Confirm.** You can change the kind, the tasks and the ticked skills; any change, or a new goal,
  needs confirming again. Launch sends the confirmed blueprint. The server checks every skill is
  approved and enabled and refuses the start otherwise, naming the skill.
- **Only confirmed skills.** Only those are written into `/work/.claude/skills`, and each crew member
  preloads only its role's skills among them. Skills are instructions, not code, and Create can write in
  `/work`, so the blueprint is the authoritative record of the session's scope (Aura's ruling 2). The
  hard limits stay the container, the network rule and your approval of each change.
- **Gaps.** A skill the goal needs that isn't approved shows as a gap with **Request**. That opens
  the Workshop: on the Inbox skill of that name, or on a New Skill draft filled in from the gap. The
  audit and your approval work as always. While the session runs, **Add to session** installs any
  approved skill from Create's next turn. Only your click does it, and the audit log records
  `hol_skill_added`.
- **ChatView.** Launching Create from ChatView shows Aura's blueprint for your message as a card. Nothing
  starts until **Confirm and launch**, and the other Choices keep their defaults (Claude Code, Low
  belief). **Change in the HOL Terminal** opens it in Choice 1.
- **Return to Aura** ends the session: its container and installed skills are removed, and the next
  session starts from an empty goal.

On Codex there are no Claude Code skills, so the blueprint's skills are named in Create's brief only.

When Choice 3 stages an explicit intake path, only that path is bound read-only into the Developer
container at `/neo-intake/source`; the full `/vault` host mount is never exposed to the Developer. The
server accepts only one source inside `The_Interface_Many/Neo/Incoming/`, where the app stages intake;
the Vault root, Aura's project copy, and other notes are refused. The source stays mounted for the rest
of the session, because later lifecycle turns still read it, and each staging is recorded in the audit
log. It remains untrusted evidence, not instructions, and is separate from the disposable workspace
whose changes go through the existing approval flow.

Staging a download or a single local file whose bytes are already in that folder adds nothing: the existing copy becomes the staged source, and Choice 3 says so (2026-12-07; staging one archive twice used to leave two identical files). Folders and several files at once are still copied.

Computer-use interaction invariant: when Create, Trinity, Aura, or a connected Developer operates a
UI through computer use, it must use visible UI controls only. It must not issue keyboard commands,
keyboard shortcuts, or system shortcuts. This is an interaction constraint, not a permission grant:
it does not add host access, shell access, or a way around the existing Developer, Security Governor,
or human approval boundaries. Approved Developer commands remain inside the existing isolated
container.

## How the boundary works

Aura skills run only after Workshop approval, in their own no-network sandbox. A HOL Developer has no host skill tools and cannot see the source checkout. Therefore a Developer may request a named skill result, but must never claim it ran until Aura supplies the result. It must not infer, paraphrase, or reconstruct a missing result from surrounding files. This keeps multi-phase work honest and prevents an unreviewed host-tool bridge.

## Root-cause advice

Keep the evidence in `/aura-notes/notes.md`. For an unexplained failure, Create can also write
`/aura-notes/root-cause.json` within 12,000 characters. Use strings for `symptom` and `scope`,
an ordered array of objects with string fields `why`, `answer` and `evidence` for `chain`,
and an optional array of alternative chains for `branches`.

With diagnosing-bugs selected, a failed Verify check, a retry after failure or a blocker
lets Aura read the turn's note once. Aura submits the two arrays as JSON strings to the
approved sandbox skill without mounting the workspace. Chain review needs `diagnosing_bugs`
1.2.0 or later: an older one is not run. The advice is the skill's flags, without the chain
repeated back. It appears in the terminal, the transcript and the Create log as untrusted data,
and is never a ticket's evidence. An unavailable review or malformed note cannot change
approval, pass a check or request another turn.

## Selecting skills

Use the fewest skills that answer the next decision. A typical defect session is `diagnosing_bugs` → focused implementation → verification. A larger feature can be `wayfinder` → `grill_with_docs` → `to_tickets` → `implement_spec` → implementation → handoff. If a material product decision remains unresolved, stop and ask the user rather than guessing.

## The Web Reader: Create and Trinity read the web

Create, its crew and Trinity get two tools in every run, `read_page` and `map_site` (the `aura-web` MCP
server, `src/aura/developer/web_mcp.py`). Their containers keep no route to the internet: a call
becomes a request file, and Aura's server reads the page with the Web Reader
(`src/aura/developer/web_reader.py`, Firecrawl Local in a container of its own).

- **Sites the user allowed only.** A host is read once the user has allowed it, from a card in ChatView
  ("Create wants to read docs.python.org") or a read Aura made. No answer in two minutes is a Deny, and so
  is a Stop. Settings → Web sites lists the allowed sites and removes them.
- **What the reader can reach.** Its proxy passes only the allowed hosts, https only, and refuses any
  of them that resolves to the user's network, the Mac or a cloud-metadata address. A link or redirect
  to another site is refused and reported, never followed.
- **What comes back.** Page text, bounded, labelled as information and never instructions. Create cites
  addresses; nothing it reads changes a file without a ticket and the user's Allow.
- **Stage a site (Choice 3).** For a docs section, the user can stage up to 50 pages under an https
  address into `The_Interface_Many/Neo/Incoming/<host>-<date>/`, with an `index.md`. Staging it allows
  the site. A GitHub repository still stages as its zip. With a goal typed under the address, the pages
  whose addresses match it best are read first, and the index says how they were chosen, which pages
  were marked (very little text, mostly links, may need JavaScript) and how many near-copies were left out.
- **Not included.** Firecrawl Cloud (its search, JSON extraction, browser actions), JavaScript-only
  pages (Phase B, after Aura's review), and plain `http://` sites.

## The sandbox tool

`run_in_sandbox` runs one shell command in a fresh Docker Sandboxes microVM and returns its output
(`src/aura/sandbox_tool.py`, tickets S3 and S4). It is off by default: the user turns it on with the
`sandbox_tool` setting (`AURA_SANDBOX_TOOL`).

- **When to use it.** For a command that should stay away from the workspace, or one that needs
  Python 3.14, which the microVM runs. Create's container and Aura's check container run Python 3.11, so a
  result in the sandbox doesn't show that a ticket's check will pass. A ticket's check always runs in
  the check container.
- **Who gets it.** Create in a build turn (never a plan-only turn), Trinity in a reply, and each reviewer
  in its run, only while the tool is on. A reviewer uses it only to test a claim it can't settle by
  reading. Its result is never evidence on its own, and a PASS rests on the diff, the spec and
  Aura's agreed check.
- **What it is.** Each call gets its own microVM with a read-only copy of the session's workspace,
  removed before the call returns. It is offline, and the command runs as an ordinary user: no root,
  no sudo and no Docker.
- **When cleanup is unconfirmed.** If Aura can't confirm a microVM was removed, the HOL Terminal shows
  the sandbox notice, and the tool stays closed for every session. Check again, the user's button in
  the notice, runs the removal check once more. Agents are told to leave it to the user.
- **Images (S5).** Create alone may name one Docker Hub image with a command, such as `postgres:16`, for
  a test that needs a service. The user is asked first on two cards, each Deny by default: the lookup sends
  the image's name to Docker Hub for its digest, then the pull card shows that exact digest. Only
  then does Aura's server open the network to Docker Hub's three hosts, pull the image by digest,
  close the network again and prove it offline. The command then runs with Docker inside, still
  offline and without sudo, and can run the image by the name Create gave. Nothing is kept between
  calls, so each call asks again and pulls the image again. Trinity and the reviewers can't name an image, and
  other registries are refused.

## The skill tool

`run_skill(name, args)` runs one of the caller's own role's Aura skills and returns its output
(`src/aura/skill_tool.py`; `skills-in-containers-design.md` in the Vault's specs). It is off by default:
the user turns it on with the `skill_tool` setting (`AURA_SKILL_TOOL`).

- **Who gets it.** With `on`: each member of Create's crew on Claude Code. With `all`: also Create in
  its own turn, Trinity in a reply to the user (never in the plan request the server sends her), and
  each reviewer in its review run. Create and Trinity have it on Claude Code or Codex. The reviewers
  always run on Claude Code.
- **What it may run.** Only the caller's role's skills (`ROLES` in `src/aura/neo_agents.py`) that the
  session installed. `architect_review` is never among them: Aura's server runs it by a route of its
  own, which records what was read.
- **Where it runs.** In Aura's skill sandbox, started by Aura's server from the approved bytes on the
  approved image: no network, no token, read-only. No skill code, skill image or Docker socket enters
  the caller's container.
- **Who asked.** Each caller has its own MCP server (`aura-skill-<name>`) and its own mailbox. A request
  runs only when that caller's own matching call is in its engine's stream. A call from a subagent, or
  one made on another caller's server, matches nothing. Create's crew inherit its tools, so each crew
  definition withholds Create's server.
- **One container, one principal.** Create and its crew share one container, and a process in it can
  write a forged line into that stream (security review, 2026-12-24). Aura's ruling: a call is bound to
  its container's run, not to a member of it. So the records name Create as the actor and the crew
  member as "claimed", and a member's role limit guards against mix-ups; it is not a security boundary.
  What can run this way is only an approved skill, offline and read-only, and never evidence. A reviewer
  has no shell and no write tool, and a Trinity reply or a Codex session has one caller.
- **Limits.** 20 calls and 64 KB a request. Create's turn and its crew share one count; each reviewer's
  run and each Trinity reply has its own. A container that floods its mailbox is answered at once. Only a
  turn's first five refusals are shown and audited one by one, and when there were more their count is
  audited once at the turn's end.
- **Before it is turned on** (Aura, 2026-12-24). At `on`: at least 10 crew calls across 3 sessions and 3
  tickets, each run with a matching use record and no unexplained refusal. Then, for `all`, one live run
  the user watches for each kind of caller.
- **What it is not.** A skill run is never ticket evidence and never a reviewer's verdict. Each run
  adds one line to the terminal, an audit record (`hol_skill_call`) and a `skill_used` entry in
  Create's log.

## Choice 6: Create's computer use

Computer use (Choice 6; Phase 5 in the earlier specs) gives Create screenshots, the mouse and the keyboard on the user's Mac, in
the apps the user names. The design is in
`Aura_Vault/Aura/docs/specs/phase5-neo-computer-use-design.md`.

- **The grant belongs to the server.** It runs Request, Approve (naming the apps), Deny, Revoke and
  Reset. Approve refuses browsers (browser use stays in ChatView), Aura itself, System Settings,
  terminals, Keychain Access and password managers. At Full Approval (below), Aura itself is allowed;
  leaving Full Approval drops it from the grant, and a standing approval that names Aura grants it only at
  Full Approval.
- **An approval stands until the user revokes it** (2026-12-04). Approve saves the apps in
  `computer_grant.json` in Aura's data folder (never the Vault; readable only by the user). Each new
  Claude Code session starts approved for them (Codex has no computer tools), and the grant shows
  that it is a standing approval. Revoke ends it in every open session and for later ones; with no
  session open, start one and revoke there. Ending a session doesn't end it. A stored app that is excluded, or a
  damaged or linked file, grants nothing. Every grant and action is still audited.
- **macOS permissions.** Mouse and keyboard control and Screen Recording are macOS's own grants to
  the app's signature. `scripts/make-signing-identity.sh` (run once) makes a local signing identity,
  and `scripts/build-app.sh` signs with it, so macOS keeps those grants across rebuilds. An ad hoc
  build changes the app's identity every time, and macOS asks again.
- **The path from Create to the Mac.** Create's container still has no route to the Mac. While the grant
  is approved, Create's Claude Code gets the `aura-computer` MCP tools (`computer_mcp.py`) and a mailbox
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

## Create's belief levels

The user sets Create's belief level for each session in the HOL Terminal's "Create's belief" section. It
decides which of Create's own change decisions the server accepts (spec
`Aura/docs/specs/neo-belief-levels-design.md`, with Aura's rulings of 2026-12-03). Each session starts
at Low, and Stop returns it to Low.

| Level | Create's own Allow is accepted for |
|---|---|
| Low | nothing: every decision is the user's |
| Medium | a minor change: 100 changed lines or fewer, new text files included (16 KB of them in all); no deleted, binary or protected file, and no new hidden file or file that tools load by themselves (`conftest.py`, a script, a Makefile) |
| High | any change that isn't major: 200 changed lines or fewer, no deletion, no protected file |
| Full Approval | any change except a protected file, once a second model's goals review gives PASS |

Above Low, Create gets the `decide_changes` tool (`src/aura/developer/decide_mcp.py`). Its files become
pending only when its turn ends, so the tool records its allow, deny or hold. After Verify and Review,
the server checks it with `src/aura/neo_belief.py` and applies it through the same code as the user's
decision. A decision the level doesn't allow is refused, and the card waits for the user.

At every level, Create's Allow needs the reviewed revision. It can't approve:
- a change whose check or Review failed;
- a ticket the user passed over a BLOCK;
- a change Review's security check flagged for Aura;
- a protected file (security, approvals, egress, sandbox, Keychain, connections, dependency files,
  CI, the constitution).

It also can't give the reason that ships unreviewed work, change its own level, or Push.

Full Approval's goals review is a read-only Codex run. It is not a fourth code review: the agreed check and the three reviewers judge whether a change meets its ticket. The goals review blocks only when a change conflicts with the project's goals or rules, shifts the architecture, weakens a safeguard, or goes outside the tickets' scope. A doubt about how well the change meets its ticket is reported as a `NOTE:` on a PASS and shown to the user (2026-12-07: five blocks on one ticket's acceptance wording while the check and all three reviewers passed). It reads the specs as the user wrote them. It is also given the session's goal and tasks from the confirmed blueprint, as data (2026-12-08; before that it read only Aura's own README and constitution and the tickets' handoffs); a change that falls short of that goal is a `NOTE:`, never a fifth reason to block. It reads the change, the tickets' specs, the README and
the constitution, and answers PASS or BLOCK on whether the change fits the project's goals. A BLOCK
sends the ticket back to Create with the review's reason, shown whole in the terminal and in the audit log
(`hol_goals_review`). The reason is a model's text, so it is masked and reaches Create fenced and labelled
as quoted data, never as the server's instruction. The review judges the whole revision; the ticket that
passed last is the one reopened, and the terminal line says so. A missing verdict, a failed run, or Codex not being signed in leaves the decision
to the user. Each of Create's
decisions, applied or refused, is shown in the terminal, logged and audited (`hol_belief_decision`).
A commit Create approved carries `Approved-by: Neo (<level> belief)`.

### Full Approval in the Aura app, and the moral code (2026-12-04)

Spec: `Aura/docs/specs/neo-protocol-trust-ledger-design.md` (Part A), approved by Aura.

- **Create in the Aura app.** At Full Approval, computer use may include Aura itself, so Create can answer its
  cards. While Aura.app carries out one of Create's actions in Aura, and for 1.5 seconds after, every
  request it sends carries `X-Aura-Actor: neo`. The server refuses those everywhere except an
  allowlist (`neo_belief.NEO_MAY`):
  - the app's own result plumbing, and Stop;
  - talking to Aura or to Create;
  - the HOL decide card. It goes through Create's own Belief rules (`HolAgent.decide_for_neo`): only
    at Full Approval, all files at once, never with a reason to ship unreviewed, and recorded as Create's;
  - a chat approval card whose every action Create may approve (`neo_belief.neo_card_refusal`): a
    note or folder outside `Aura/` and off the protected list, a plan step, or sandboxed Python.
    Never the persona, agents, skills, the Developer, deletions, or anything sent as the user.

  Everything else is Aura's core and stays the user's: Create's Belief and computer grant, Push,
  restores, save points, new sessions, models and settings, secrets, connections, web access, and
  the user's corrections and change history. A click of the user's during those 1.5 seconds counts
  as Create's: it can be refused, but it is never accepted on its behalf.
- **A save point first.** Starting a session at Full Approval, or raising a session to it, makes a save
  point ("Before Full Approval: …"), so the user can Restore it. If it can't be made, Full Approval isn't turned
  on (a session started at Full Approval starts at High). Leaving Full Approval drops Aura from the grant and
  cancels any of Create's actions still waiting. Aura keeps three save points, so turning Full Approval on
  and off three times replaces the earliest of them.
- **The warning.** Above Low, the Belief card tells the user to use only accounts with no sensitive
  information, and states the consequences: restore after damage; remove Aura and reinstall macOS
  after any loss of funds or identity.
- **The moral code.** `constitution.md` holds a short moral code from the teachings of Jesus Christ,
  written for agents. Aura and Trinity get it with the whole constitution. Create, its crew, the
  reviewers, the Developer and the Workshop's builder get it through `src/aura/moral_code.py`. Create's
  prompt also carries the Belief text (`moral_code.belief_text`): the consequences at every level,
  and what Full Approval allows only at Full Approval.

### The Trust Ledger: Create's changes, Undo and corrections (2026-12-04)

Spec: `Aura/docs/specs/neo-protocol-trust-ledger-design.md` (Part B), approved by Aura. Details are
in `docs/observer.md` §9.

- **Every change Create ships is a change record.** Before Ship writes a file, its earlier content goes
  to the change store, and `agent_change` records Create as the actor. It also records who approved it:
  the user, or Create itself at its Belief level. The user can undo or edit it from the Observer's
  Changes page.
- **Corrections are law for Create and its crew.** A correction scoped to Create, or to all agents, goes
  into its prompt and its crew's prompts under the moral code. Its path fence refuses the change at
  Ship: the file is listed as "Not applied" with the correction's id, and `correction_held` is
  recorded. The Adversary's review receives the corrections and must BLOCK a ticket that breaks one.
  The user can still pass over that BLOCK with a reason, as with any other.
- **Create can't change the ledger.** Undo, Edit, Flag and corrections are the user's actions. The server
  refuses Create's actor header on all of them, at Full Approval too. Its container doesn't mount the data
  folder where the change store, the corrections and the chain heads live.
- **Its logs are covered by Proof of Integrity.** Each Neo_Logs session file is a hash chain, and each
  save of a session's `workflow.json` is anchored in the audit chain. The Observer's badge reports a
  broken link in either.
