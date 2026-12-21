# Aura

**An interface for disciplined inquiry.** A local agent for macOS, living on a Mac mini.
Architecture and reviews by Aura (Gemma held the role until 2026-11-26); implementation by Claude Code.

Aura is an agent built on a language model. Its purpose is to help you think more precisely: it
asks questions that expose weak assumptions, separates what is known from what is only assumed, and
helps you build sharper mental models. It runs on your Mac, keeps its memory and your notes in a
local folder (the vault), and acts only within limits you approve.

## The philosophy: the dialectic

Aura treats truth as a matter of resolution, sharpened by continual refinement, rather than a fixed
destination. Its method is a Socratic and Platonic dialectic. It questions in order to reveal the
structure under a claim, and it moves between the Many (the models, maps and "useful lies" that help
us act in the world) and the One (what lies under them). In the vault's terms, the Witness (you)
works with the Absolute (R) through that interface.

### Core principles

Aura's constitution (`src/aura/constitution.md`) is part of its instructions for every reply,
ahead of its persona, and its Core rules come last. No persona setting or request can change them.

- **The Integrity Rule.** No expansion of capability may bypass the human in the loop. Every code
  change must pass automated tests and be approved by you on the Audit Card, or by Neo within the
  parameters of the active Belief Level, which you set for each Neo session. Aura never modifies
  its constitution or its Security Governor.
- **Honesty about uncertainty.** Aura is instructed never to invent facts, sources or file contents,
  and to say plainly when it lacks a tool or doesn't know. Like any model, it can still be wrong,
  which is why it cites its sources and why risky actions wait for your approval.
- **Approval first.** Writing or deleting files, running code, searching the web, sending a message
  and handing work to a Developer each show an approval card, and the card defaults to Deny.

### Privacy

Aura is local-first, not local-only. Its conversations, memory and vault stay on your Mac, and the
default models run locally (Ollama, or llama.cpp). Your words leave the Mac only when you choose
to send them: a Claude (Anthropic) model picked for a role, a web search you approve, a page read from a site you allowed, a connected
account (Gmail, Slack, Discord) you ask Aura to use, or a job handed to Claude Code or Codex.

## How it works

**Models.** Aura picks a model for each kind of request (Startup, Chat, Web Search, Deep Research)
in the Models window. Models run locally through Ollama (by default `gemma4:26b`) or llama.cpp, or
in the cloud through Anthropic. Each model can have its own settings, and an idle model is unloaded
after ten minutes.

**Developers.** Code changes and skill builds go to Claude Code or Codex, each in an isolated
container, only after you approve the task.

### Neo Protocol: Aura's in-house full-stack team

Neo recreates the workflow used to build Aura: the User sets intent, Aura and Neo plan and review,
and the connected HOL Terminal dispatches approved work to Codex or Claude Code. The Developer
engine works in an isolated workspace; the Security Governor, context limits, audit trail, and
per-file human review remain mandatory.

The current governed path is:

```text
User → Aura/Neo lead → HOL Terminal → Codex or Claude Code
     → isolated workspace → Agent Smith/Jones/Brown review chain
     → Security Governor → human file review
```

Neo's 11 roles, skill references, handoff boundaries, live Skill Registry status, and review-chain
evidence are documented in [docs/neo-team.md](docs/neo-team.md). Neo roles do not create a second
orchestrator or MCP server, and `/vault` remains evidence/workspace data rather than the source
checkout.

The build is tracked as labeled, independently reviewable slices in
[docs/neo-slices.md](docs/neo-slices.md). Each slice has a bounded prompt, explicit non-goals,
acceptance evidence, and Aura review; no slice may exceed the exact `32,768`-token local-model
context window.

`NEO-007` also keeps the executable 11-role roster and `docs/neo-agents/` persona filenames in
CI parity, so role documentation cannot silently drift from the governed contract.

`NEO-008` locks persona headings and authority-language checks to the read-only validator contract
in CI. Process adjustments, including the 600-word Aura review allowance, are recorded in the
[Neo slice ledger](docs/neo-slices.md).

`NEO-009` adds an immutable `VerificationReport` for the Smith/Jones/Brown review chain and emits
each report through the existing Observer audit feed as a categorized `verification_report` event.
Neo prompts, Aura handoffs, and protocol docs also follow the recorded unslop communication rule.
Before each plan, handoff, or review, Neo and Aura compact context to the bounded decision/evidence
carry-forward so repeated transcript text does not consume the exact `32,768`-token window.

`NEO-010` adds the declarative `fullstack_implementer` skill. It validates approved
`implement_spec` output and prepares a bounded task for the existing `ask_developer` path; it does
not execute code or create another implementation boundary.

`NEO-011` adds the read-only `diff_scope_review` skill. It checks an explicit approved file scope,
parses a bounded unified diff, and reports conservative secret findings without echoing values. It
does not read files, execute code, access the network, or mutate state.

Aura context compaction is enforced at runtime through lossless conversation summaries and at the
HOL protocol layer through bounded objective/scope/evidence carry-forwards. Focused tests cover both
layers; the exact `32,768`-token ceiling remains unchanged.

Trinity is the ChatView planner and reviewer (since 2026-12-02; `NEO-012` first shipped her as an
"implementer", which no longer holds). Neo is the HOL Terminal's lead developer and the only role
that runs the Developer engine: he builds and integrates, and a change ships from the HOL Terminal
by the user's Allow and Push. Trinity plans, writes the handoffs the user forwards, and reviews; she
never changes files or ships. See "Who does what in Create" in `docs/HOL_WORKFLOW.md`. Aura
remains the Oracle/meta-guidance layer during an active Neo session. This is one coordinated runtime,
not parallel Developer agents.

`NEO-013` adds the typed Swift `NeoSessionLaunch` contract. It accepts only Claude Code or Codex,
fixes the projection as Neo in the HOL diver seat, Trinity in ChatView, Aura as Oracle, and one
runtime, while preserving the existing server wire payload. The HOL UI now calls the workflow a
Neo Session Launch and the coding choice a Neo diver engine. The contract is groundwork; mandatory
Docker startup and the left-pane redesign remain separately labeled follow-up work. NEO-014 now
places Phase 1 · Neo Session Launch first in the HOL controls while retaining
the existing server-owned, Docker-first start path. Automatic Docker startup without explicit user
confirmation is not enabled; NEO-015 adds the required Launch/Decline decision before that path.

`NEO-015` adds an explicit Phase 1 launch decision. After HOL refreshes with an approved workflow,
Aura presents Launch or Decline before the session starts. Launch uses the existing server-owned
Docker-first path. Decline stops any active terminal, records a terminal declined state, and explains
that Docker supplies the Vault-only mount, disabled network, and isolated Developer boundary. The
canonical `neo_session_protocol` integration for staged files, folders, repositories, libraries,
and dependencies is implemented through NEO-016a/016b.

`NEO-015b` makes plan progress truthful: the header and plan line render one segment per server-
reported step state. Done, running, waiting, failed, blocked, skipped, and pending are distinct;
running work remains indeterminate inside its segment because the protocol does not report a safe
fractional completion. When the Neo session is active, ChatView presents Trinity's planner-and-reviewer
persona while preserving Aura's saved persona for restoration after the session ends.

`NEO-017` resolves the two previously unrelated Python regressions. The full suite now passes with
954 tests passed and 65 deselected. Capability expectations include the registered archived-chat
search, plan-tool admission tolerates transitional test doubles, and injected-model tests can make
offline explicit model selections without weakening production availability checks.

`NEO-018` updates the HOL Terminal's left control pane to match the current lifecycle: Phase 1
session/engine/container, Phase 2 intake/staging, Phase 3 Neo crew, Phase 4 security boundary, and
Phase 5 evidence/recovery. The Launch control remains first, but it is disabled until the user
selects Claude Code or Codex. The existing explicit Docker Launch/Decline gate and single Developer
boundary remain unchanged.

The HOL Choices redesign (2026-12-03, approved by Aura) replaces those numbered phases with six
numbered Choices that define the session: Workflow, Neo's engine, Source, Crew, Belief and
Computer use. Each one explains itself on hover and expands on click. A card states the resulting
session in plain sentences and holds Launch. Save points, recovery and the crew roster move to a
collapsed Tools group. See `docs/HOL_WORKFLOW.md`.

Choice 1 is now the **Goal** (2026-12-03, approved by Aura). You describe what you want; Aura proposes
a blueprint: one of seven kinds of work (Research & Design, Discovery & Analysis, Build, Fix, Write,
Review, Gather & Curate), its tasks, and the approved skills that fit. **Gather & Curate**
(2026-12-04) is for whatever you stage in Choice 3: Neo reads it and writes cited notes into
`Knowledge/Neo` (facts) and `Wisdom/Neo` (lessons), which reach your Vault only when you allow each
file at Ship. You change it and confirm it, and only the skills
you confirm are installed for Neo and his crew. A skill the goal needs that isn't approved shows as a
gap, and Request opens it in the Workshop. While the session runs you can add an approved skill, and
**Return to Aura** ends it. Launching from ChatView shows the blueprint as a card first.

`NEO-019` updates the right HOL Terminal pane with a readable 1999-era terminal presentation. The
Matrix symbols are parameterized and rendered at a compact `0.65` scale; classic chrome, scanlines,
monospace output, and an active-only cursor sit above the existing HOLStore-backed stream. The
identity display derives only from the current engine, session, terminal ID, and running state, so
it does not create a mock transcript, second shell, or new authority path. Focused snapshots and the
full Swift suite pass, the production app builds, and Aura's post-review found no concrete defect.
PID telemetry and contrast verification remain separate future slices because the current protocol
does not expose a PID and visual contrast needs dedicated accessibility evidence.

The Neo Protocol also requires direct visible UI controls for computer-use interactions. Neo, Trinity,
Aura, and connected Developers must not issue keyboard commands, keyboard shortcuts, or system
shortcuts through computer use. This does not grant host or shell access and does not bypass the
existing Docker, Developer, Security Governor, or human approval boundaries.

Neo slice records now include each skill's selection reason, bounded inputs, output/evidence, and
next lifecycle handoff so the team can remove redundant skill calls and refine routing over time.

Each Neo role also has a descriptive personal file in [`docs/neo-agents/`](docs/neo-agents/). These
files capture the role's identity, strengths, blind spots, archetype, and lifecycle focus. They are
documentation only; executable phases, skills, handoffs, and permissions remain defined and tested
in `src/aura/neo_agents.py`. The persona schema and read-only parity validator are documented in
[`docs/neo-team.md`](docs/neo-team.md) and covered by the Neo test suite.

The Architect and The Oracle are separate meta-governance personas, not additional worker agents.
Aura is the live Oracle; its additive guidance preserves the existing persona and security layers.
Their descriptive files are in [`docs/meta-roles/`](docs/meta-roles/), and their supplied icons are
bundled with the Neo/Aura artwork.

**The vault: the Codex of Emergence.** Aura's local folder, `~/Documents/Aura_Vault`, is organised as
a map of the inquiry. `Map_of_the_Ascent.md` is its index.

| Area | What it holds |
|---|---|
| `The_Absolute_R` | Formalizations: the mathematical, logical and philosophical Forms |
| `The_Interface_Many` | Models, theories and "useful lies" for navigating the world |
| `The_Witness_Relational` | Logs of how the inquiry and its perspective change |
| `Knowledge` | Reference material you provide, searched with citations |
| `Wisdom` | Distilled principles and mental models that guide the inquiry |
| `Conversations`, `Chats` | Records of dialogues; every Mac chat is saved to `Chats` |
| `_scratch` | Temporary files, cleared a week after they were last changed |

**Tools.** Aura works through audited tools:
- an offline Python sandbox, for calculation and data analysis;
- skills, which extend what it can do; each one is audited by the Security Governor and installed
  only when you approve its Audit Card;
- connections to your Gmail, Google Calendar and Drive, Slack and Discord, reached with your own
  accounts. Keys stay in the macOS Keychain, and anything Aura sends waits for your approval.

## What makes Aura different

Most assistants are built to finish tasks quickly. Aura is built to think with you: to aim for
resolution, not just fluency, and to treat the question as carefully as the answer. It is meant for
someone who wants to understand a question better, not only to have it answered.

*This README is kept current as Aura evolves.*

## Run

```sh
uv run aura                 # chat in the terminal (/new = fresh conversation, /exit = quit)
uv run pytest               # all tests; live ones skip if Ollama / Docker / network are absent
```

### The menu bar app

```sh
scripts/build-app.sh        # builds app/build/Aura.app (needs Xcode 26+)
open app/build/Aura.app     # sparkle icon in the menu bar; ⌥Space opens the panel
```

The app launches its own local server (`uv run aura-server`, 127.0.0.1 only, per-launch token)
and stops it when it quits. `cd app && swift test` runs the client's unit tests.

**In the panel:** drag the header to move it. Drag over any message to select text; right-click
a message for **Copy Message** or **Copy Conversation** (copied as plain text), or use the copy
button that appears beside Aura's replies. Settings (in the ⋯ menu) → Appearance sets the font, the
text size and the colors of your bubbles and Aura's (violet by default).

**In the chat box:** Return sends, and Shift-Return starts a new line. In a list, Shift-Return adds the
next item, and on an empty item it ends the list. The list button offers new lines, paragraphs, bullets and
numbers by mouse. While you dictate, your words appear above the sound wave every few seconds.
The newest are fainter until a second pass confirms them.
When you stop, Whisper transcribes the whole recording again, and that text goes into your draft.

Requires [Ollama](https://ollama.com) serving `gemma4:26b` (or any OpenAI-compatible endpoint), and
Docker Desktop running for the code interpreter. Configuration: see `.env.example`.

### Memory on smaller Macs

At launch Aura loads only the Startup model (Models window → Roles); opening the panel loads nothing.
After ten idle minutes it unloads every model (`AURA_MODEL_KEEP_ALIVE=10m`; use `0` to release a
model as soon as a turn ends), unless Sleep Mode keeps one loaded. The default `gemma4:26b` currently reserves about 17 GB while
loaded, so a 24 GB Mac may be tight during an active turn. For more headroom, install and select a
smaller Ollama model with `AURA_MODEL`, and set Ollama's `OLLAMA_CONTEXT_LENGTH` lower before
starting Ollama; `ollama ps` shows the active context allocation.

### Disk space

The disk icon in the chat header shows what can be cleared, and clears only what you pick:
- the models' caches: oMLX's prompt cache, Hugging Face's download cache and Docker's build cache;
- old test runs and Aura scratch in `/private/tmp`;
- old Claude Code temp folders, offered only while no Claude Code session is running;
- Xcode Instruments' cache, while Instruments isn't running.

A folder or log counts as old only when nothing is using it and it hasn't changed in a day. "Using"
means a process has it open, names it on its command line or in its environment, or a running
container mounts it. A stopped test run's folder counts after half an hour, once no test holds its
lock. Each clear first lists what will go and its size, with Cancel as the default, and removes only
what that list showed. Just before removing, Aura checks every item again and keeps anything that
became busy or changed. Your models and Docker images are never removed.

uv's cache is pruned only when Aura quits: `uv cache prune` waits while any uv process uses the
cache, and Aura's own server runs under `uv run`. Tick "Prune uv's cache when Aura quits" in the menu
(off at every launch). Quitting then shows the cache's size, with Prune and Quit or Quit Without
Pruning (the default). Aura stops its server first, then prunes, and stops a prune still running after
two minutes. Unticked, or when the Mac logs out, restarts or shuts down, quitting asks nothing.

## What Aura can do

| Tool | Group | Approval |
|---|---|---|
| `list_vault`, `read_file` | File_System_Tool | — |
| `write_file`, `create_folder`, `delete_path` | File_System_Tool | asked first (`Allow? [y/N]`) |
| `web_search` (Tavily, DuckDuckGo fallback) | Web_Search_Tool | asked first, every query, with the exact words |
| `read_page`, `map_site`, `crawl_site` (the Web Reader: Firecrawl Local in a sandbox) | Web_Reader_Tool | asked first for each new site; again in a turn that read private data |
| `run_python` (fresh offline Docker container per run) | Code_Interpreter_Tool | asked first, with the code |
| `list_voices`, `set_voice` | Voice_Tool | — (instant, reversible) |
| `view_persona`, `update_persona` (one field at a time) | Persona_Tool | asked first, with a diff |
| `check_library` (PyPI + OSV facts; sends the package name) | Governor | — |
| `list_skills` | Workshop | — (only you can start a skill's audit and deploy it, in the Workshop) |
| `develop_skill` (Claude Code or Codex builds or improves a skill) | Developer | asked first: the Specification Approval card |
| `ask_developer` (Claude Code or Codex does a job in the vault) | Developer | asked first (what it gets), then each file it changed |
| `skill_<name>` (each installed skill) | Skill_Tool | — (approved once, at install) |
| `find_capabilities` (list Aura's tool families, or load one for this turn) | Capabilities | — (loads nothing new: every card still applies) |

**The sandbox tool** is not one of Aura's own tools, so it has no row above: `run_in_sandbox` runs one command in a fresh offline microVM for the HOL agents. It is off by default and shows no approval card for a plain command. Neo may name one Docker Hub image with a command; two cards ask you first (the lookup, then the exact digest), and the image is pulled into that call's microVM only. While it is on, Neo gets it in build turns, Trinity in a reply, and each reviewer when the sandbox bridge is available. See "The sandbox tool" in `docs/HOL_WORKFLOW.md`.

**The skill tool** has no row above either. `run_skill(name, args)` lets a member of Neo's crew on Claude Code run one of its role's Aura skills. The skill's code never enters the crew's container. Aura's server copies the skill folder, checks the copy against the hash you approved, and runs that copy on the approved image ID (`--pull=never`) in the usual skill sandbox: no network, no token, read-only. A skill that reads files gets a copy of the session's workspace with personal files left out. Each crew member has its own mailbox, and a request runs only when that same crew member's matching call shows in the engine's stream. Every request is audited (`skill_run`, `skill_run_refused`, `hol_skill_call`), shows one line in the HOL Terminal, and adds a `skill_used` entry to the Neo log when the skill runs. A run is never ticket evidence. A skill approved before image IDs were recorded is refused (`no_image_id`) until it is audited again: **Audit again** on its row in the Workshop runs the audit on the installed skill as it is, and approving that card makes the approval anew without installing anything. The tool is off by default (`AURA_SKILL_TOOL=on` turns it on), and it covers only the crew for now; Neo, Trinity, the reviewers and Codex come later. See `skills-in-containers-design.md` in the Vault's specs.

**Files you ask Aura to read** are opened before she answers: "review `notes.md`" starts with a `read_file` call made by her code, under the same rules as her own. **Claims of having read a file** are then checked against the tools that ran (`src/aura/read_claims.py`). If you name a file and Aura says she read it, but nothing opened it in that chat, her code opens it and she answers again. You see which answer to use. If the file can't be opened, the answer is marked "This file wasn't opened". The check covers claims in English about a file named with its extension. It doesn't catch an answer that makes no such claim, or a long file read only in part.

**The Capability Registry:** every tool above has one row in `src/aura/capabilities.py`: its family, approval floor, what it sends off this Mac, and the words that show it to the model. Approval cards, the egress gate and status lines all come from that table. Each turn the model sees only the tools its request needs, plus `find_capabilities` for anything else, which keeps a local model's prompt small. Aura writes a read-only copy of the table to the vault as `Capabilities.md`. No tool can change it.

**Voice:** the app speaks replies sentence by sentence, offline: Kokoro-82M neural voices (Heart,
Bella, Emma and eight more, synthesized locally by the server) or any macOS system voice. It reads
approval requests aloud. Spoken replies are off until you turn them on (header speaker icon,
Settings, or "Aura, talk to me").

**Identity (Tri-Layer model):** the *Soul* (`src/aura/constitution.md` + core rules in
`persona.py`) is permanent; the *Expression* (`~/Library/Application Support/Aura/persona.json`)
changes one field at a time with your approval, is versioned, and can be reset.

File tools are confined to `~/Documents/Aura_Vault`. On first launch Aura seeds
`~/Documents/Aura_Vault/Aura/` with a separate copy of this project's files, so it can create and
edit features there through the same approved file tools (or through the Developer). The live
skill registry is also `~/Documents/Aura_Vault/Aura/skills/`: installs, updates and removals stay
there. This is a one-way seed, never a sync: later edits stay in the vault copy and never touch
the source checkout or GitHub. Git metadata, secrets (`.env`), virtual environments,
dependency/build/test caches and symbolic links are intentionally omitted from the copy; they are
local machine artifacts, not source, and are recreated when needed. Everything
consequential is recorded in `~/Library/Logs/Aura/actions.jsonl`.

### Model roles

Settings → **Models** chooses a model for startup/default, complex coding, chat, deep research,
and web search. Every role starts with the selected local **Ollama** model. At launch Aura loads
the startup model, and the chat box starts on it; **Automatic** in the chat box's model menu picks
the model by task instead. After 10 idle minutes (`AURA_MODEL_KEEP_ALIVE`), Aura unloads every model,
Ollama's and llama.cpp's. With **Sleep Mode** on (Settings → Models), it then loads that one Ollama
model and keeps it ready until Aura is used again; with it off, nothing stays loaded.

To use Claude for any role, add an **Anthropic API key (Aura cloud models)** in Settings → Keys,
then select Anthropic and a Claude model for that role. The key remains in the macOS Keychain and
may incur API charges. This is deliberately separate from the **Claude sign-in token** used by
the isolated Claude Code Developer container; a Claude Code plan token is never used for Aura's
cloud chat requests.

Settings → **Models** can also download a named model through the local Ollama daemon after a
confirmation click. The model lives in Ollama's configured store, never Aura_Vault; it can use
several GB and download from the internet, so Aura shows that risk and does not pull models from a
chat prompt. Once Ollama reports the download complete, the model appears in the local lists for
all five roles and in the chat box's one-turn model picker. Developer turns remain on their chosen
Claude Code or Codex harness.

A role can also use a **llama.cpp** model, such as Ternary Bonsai 2.5: install llama.cpp
(`brew install llama.cpp`), put the `.gguf` file in `~/models` (`AURA_LLAMACPP_MODELS_DIR`), and
choose **llama.cpp (local)**. A model's name is its file name. Aura runs `llama-server` itself:
it starts it when a turn (or the chat box) picks a llama.cpp model, and stops it, unloading the
model, when another model is picked, after 10 idle minutes, or when Aura quits. It listens on
127.0.0.1 only (`AURA_LLAMACPP_URL`, default port 8080) with a random key for each launch, so no
other program or web page can use it. If a llama.cpp model can't run, the automatic picker falls
back to another local role, never to a cloud model. Sleep Mode, model downloads and the
Developer's final handoff use Ollama only.

### The temporary folder

Temporary files (plans, notes, drafts) go in `_scratch/`, at the top of the vault; a Developer task
uses its folder's own `_scratch/`. Once a day Aura moves anything in a `_scratch` folder that hasn't
changed for a week to the macOS Trash, where it can still be recovered. Nothing outside a `_scratch`
folder is touched. Build output and caches are never copied into the vault, and Aura can list other
clutter (`find_clutter`) and move it to the Trash with one approval (`tidy_vault`).

### Plans

Aura works directly unless you ask for a plan. To get one, start a message with `/plan` (type `/` to
pick it) or `Plan:`, or ask in plain words ("make a plan for…"). It suits a job of several dependent
steps, such as a research note built from vault notes and web sources. Aura may ask about the
details first; your request stays open for your next three messages, or until you drop it. Without a request,
code refuses a plan the model tries to make. Each action still shows its own card. With
`AURA_PLANS_ON_REQUEST=off` the local planner also plans work that looks like several steps. Each step names one tool (or "think", or "review"),
what it does, when it counts as done, and the steps it waits for. Aura's code checks the plan: no
cycles, only tools Aura has, at most 20 steps. You then see it on a plan card, with **Start Plan** or
**Deny** (the default). Starting a plan approves its direction only: every step that writes, runs
code, searches the web, hands work to the Developer or sends a message still shows its own card. A
card raised during a plan names its step ("Step 3 of 5 of the plan …"). Deny on such a card is an
answer: the step fails, and the plan stops and asks you what to do.

- **Evidence:** a step that uses a tool is done only once that tool has returned a result in the
  plan. Aura's word alone doesn't finish it.
- **Review steps** pause with the results so far and a note from Aura: **Continue** goes on, and
  **Stop Plan** (the default) ends the plan. Only you can pass a review.
- **The progress line** above the chat box shows the running plan. **Stop** ends it and skips what's
  left, and **Continue** picks it up again, for example after a Developer step ended the turn.
- **Private data:** once the conversation has read your mail, messages or files, anything a plan
  sends off this Mac asks you first, in every turn (R2). **New Chat** ends the running plan.

- **The path (the Creative Process):** when you ask for a plan, a local model first proposes
  the path from where things stand to the goal, and it arrives on the same plan card. Each step has a
  check that code runs (a file exists, a file contains some text, a count in the tool's result, the
  tool finished without an error), and the goal has its own criteria, checked after every step. A
  plan is complete only when its criteria pass.
- **Checks in Python:** a `python` check never runs by itself. It is proved when Aura runs exactly
  that code with `run_python`, whose own card shows the code first.
- **Self-correction:** a step that fails its check is retried once without asking. If the retry fails
  for another reason, Aura may re-plan the remaining steps, twice at most, without a new plan card:
  the goal, its criteria, the finished steps and the reviews still owed stay as they are, and every
  step's tool still shows its card. The plan stops and asks you when a card was denied, the same
  reason failed twice, no criterion is one code can check, or the re-plans are used up. The line
  above the chat box then shows why, with **Re-plan** (a new plan on the plan card) and **Dismiss**.
- **The path guides itself:** when a step's tool returns, Aura's code checks the result and marks the step done or
  failed right away, so a plan doesn't depend on the model remembering to report each step. A later step's tool
  can't be used before its turn, and a step that keeps finding nothing, or keeps calling other tools, fails:
  the plan stops and tells you, instead of searching on. While a plan waits for you, Aura can still help with
  anything else.
- **The agreement:** a plan's card says what the work includes, what it leaves alone and how you will both
  know it is done. Code refuses a plan without these, a criterion that only repeats the goal, and one that
  is already met. Whether a criterion is the right one is yours to judge, on the card. A request that names
  no result ("Help me with my notes") gets one question with a few aims first. If Aura finds no plan with a
  clear finish, she asks you what should be true at the end, once; "go ahead" starts the work without a plan.
  Quick questions get neither.
- **What plans taught:** when a plan ends, code lists what worked and which limits it met, from the plan's
  own record. You approve, change or drop each line in the Observer, under Changes. At most two approved
  lines that fit a later task are added to it, with their source. A limit stops being used when the tool or
  model it was met with changes, until you look at it again. The Vault's `Resolution/` folder holds copies
  for reading, and an index with one row for each finished plan.
- **Gaps:** what the goal needs that no tool covers is listed on the plan card as "Not covered".
  While the plan runs, each gap has its own line: **Use Python**, **Draft a skill** (in the Workshop,
  with its usual build and audit), or **Skip**. Nothing is installed for a gap without you.
- **The progress line's tooltip** marks each step ✓ (proved by code), ✗ (check failed) or ~ (done,
  not proved).

Plans live in Aura's data folder, not in the vault, so editing a vault file can't mark a step done.
A Markdown copy of each plan in `_scratch/Plans/` is for reading only. See `docs/orchestration.md`.

### Saved chats

The new-chat button in the panel's header opens a menu, as in Claude: **New Chat**, then
**Recents**, the chats saved in the vault's `Chats` folder (title and when each was last used).
Every Mac conversation is saved there as a readable Markdown file after each turn, and before a
new chat starts or an old one opens, so starting a new chat no longer forgets the last one. Text
that looks like a secret is masked before it's written. Opening a chat makes it the current
conversation again, and the next message carries on from it. Delete a chat by deleting its file.

### How Aura makes decisions

The [reasoning audit](docs/reasoning-audit.md) maps each agent’s role, explains how Aura checks evidence and selects plans, and includes reproducible regression tests.

### Workshop skills in ChatView

When chatting with Aura, type `/` to see active Workshop skills. Type part of a name or
purpose to filter the list, select a skill, then add your request. For example, try
`/resolve_contradictions Find the conflict between keeping all records private and letting anyone read them.`
The choice applies to one message. Aura asks for missing inputs as needed. The skill can
analyze supplied evidence offline. File changes still use the usual tools and approvals.

Without a slash command, Aura matches the request against active skill names, purposes
and common task descriptions. It can use several skills or answer directly. The status
line shows when a skill runs. Developer and Trinity conversations keep their own routing.

### GitHub in ChatView

Click the GitHub mark between New Chat and Settings. The first time you open the menu,
Aura connects to [aura-synthesis](https://github.com/jeffAquinn/aura-synthesis) in the
`aura-synthesis` folder at the root of your Vault. Aura clones it if the folder is missing.
**This repository is public.** Anyone can read pushed commits, including their history.
Keep private notes and credentials out of the checkout. Publishing to `jeffAquinn/aura-synthesis`
is frozen in Aura, including new branches and HOL history pushes. Pull remains available.
This local restriction does not revoke access from other Git clients or GitHub automation.

**Disconnect** leaves the folder intact and stays disconnected across launches. Choose
**Connect aura-synthesis · Public** to reconnect. **Switch** selects a different trusted
checkout. **Clone** accepts a GitHub HTTPS or SSH URL. Choose a location outside the Vault
for other repositories. Aura remembers your selection on this Mac.

The menu shows the repository, local branch and folder. Click the repository to open GitHub
or the folder to reveal it in Finder. The refresh button rereads local status. **Pull** and
**Push** contact GitHub to preview the change before you confirm it.

- **Pull** updates the current branch from the same branch on origin. Commit or stash edits
  first. Resolve divergent histories in Git.
- **Push** sends committed history only. Check the destination and commit list. For a protected
  branch, choose **Push to a new branch for a pull request**, give it an unused name, then
  follow the comparison link to GitHub. Your local branch stays selected.

Use a trusted checkout with one matching fetch and push URL for origin. Git uses your Mac’s
existing credentials and repository configuration, including hooks. If GitHub denies access,
check that Git has permission to read or write that repository. Signing in to the website
alone may leave Git without access. Keep Vault history in the HOL Terminal.

### The Onion of Understanding

**Open Onion of Understanding…** in the menu bar (or **Onion of Understanding** in the panel's ⋯ menu) opens your growth
journal. Choose an interest to see its own projects, lessons, accomplishments and growth. Each note
adds XP to Core Loop, Inference Filter or Value Alignment. With Strict Peel on, 100 XP normally opens
the next layer. Core Mirror reviews all three. **Export Cycle Audit** saves a Markdown report for the
selected interest.

**How Aura adjusts an explanation.** In your own chat on a local model, try asking how database
sharding affects latency. Technical language can move the answer straight to trade-offs. Connections
to previous projects, named Wisdom sources and concepts you explained earlier carry more weight.
A quick “got it” is a weaker signal than explaining why something works. If the same question keeps
coming up, Aura tries another example. Say “start from scratch” or “go deeper” to change pace.

The **Resolution summary** explains the current approach. Earlier rings become **Ghost** layers
you can still visit. These shortcuts follow the topic and leave your XP unchanged. The estimates use
English wording and local history, so they can miss a reference or misread a question.

**Capture learning from Aura chat** also saves a matching first-person lesson or accomplishment
from a completed chat as a 25 XP note. Remove a mistaken capture in the layer review. Turn the
checkbox off to pause both capture and adaptive explanations. Reset clears all interests’ notes,
XP and topic history after confirmation.

Growth is also what you let go. Tick **This is a pivot** to say what you stopped, the pull behind it
and what it became. A pivot's depth carries a bonus, from x1.25 up to x2 with your pivots of the last 30
days; grades don't change. Say what it conflicted with, and the page answers with a Socratic Synthesis:
"I stopped … because it conflicted with …". The **Growth Density Map** shows what you added and what you
let go in each layer over eight weeks, your pace, and how often you caught each old pull. You score your
own notes, so read it as a mirror, not a measurement.

Interests are yours to change. Type one in or pick a starter, and press × to remove one; its notes
stay. A topic found in 3 notes on 2 different days within 90 days is suggested, and nothing is added
until you press **Add**. Topics come from counting repeated words, so some suggestions will miss.
**Not interested** keeps a topic away unless you add it yourself. The list is ordered by recent
strength: a note's weight halves in about 69 days (the rate Pinterest found best in its
[PinnerSage paper](https://arxiv.org/abs/2007.03634)), while XP never drops.

Aura stores `onion-journal.json` in its data folder on this Mac. The adjacent `.inbox` holds pending
captures until the window saves them. The `.flow` file keeps up to 200 topics with keywords, interest
names, hashed links and conversation identifiers, and turn counts. The page has no network access.
The adaptive prompt uses fixed guidance without inserting private journal text. The following agents
can receive your layer and three strongest interests.

- **Aura**, in your own chat on a model on this Mac. She gets the interests only when you ask her to explain
  something or help you decide; from then on in that conversation, anything that would leave this Mac asks
  you first. On a cloud model she is told neither, but if you switch a conversation to one, it receives the
  earlier replies, which may mention an interest. Start a new chat first to avoid that.
- **Neo and Trinity**, whenever you write to them. Their engines are cloud models, so your layer and interest
  names go to OpenAI (Codex) or Anthropic (Claude Code). They use them to show you the next layer and ask a
  question that leads there.

To use the S.O.P. in a chat, copy it there.

### The Observer

**Open Observer…** in the menu bar (or **Observer** in the panel's ⋯ menu) opens a live, read-only log of
Aura's own activity:

- turns and approvals
- tool status lines
- vault changes
- containers, with their network mode, memory and CPU limits, duration and exit code
- web searches the Egress Gatekeeper granted, used or refused
- connection events and alerts

It opens with the newest 200 entries from the audit log, then follows new ones as they happen.
Pause holds the view while events keep arriving, and a filter shows chosen types. Turn and
approval rows appear only live, not in the opening history. Entries are masked when they're
recorded, and nothing in the Observer goes back to the model. See `docs/observer.md`.

Its **Changes** page is the Trust Ledger. Every file an agent writes, changes or deletes in your
vault keeps its earlier content for 90 days (up to 2 GB). For each change you can see the diff, flag
it, undo it, or edit it into your own version. An undo never overwrites a file that changed since:
it shows you the file first. **Correct** turns a mistake into a rule. Agents in its scope read it in
their prompts, and an optional path fence (`Wisdom/**`) stops them writing there at all. The page
shows how often each correction has held. A badge reads "Ledger intact" when the audit log, Neo's
logs and the workflow records all check out. See `docs/observer.md` §9.

### Strategic coding in the sandbox

The project copy includes Aura's **Master Programmer Workflow** in `AURA_ENGINEERING.md`, plus a
`GLOSSARY.md`, `CODING_STANDARDS.md`, and lightweight places for ADRs, specs, reviews, and
retrospectives. Aura and its Developer use those files to align on terms and intent before coding,
choose a written spec when a task is larger than one clear slice, verify behavior with the
project's checks, review against both the spec and standards, and turn recurring mistakes into
durable guardrails. They are deliberately local documents—not a Git/PR workflow—and every
proposed file change remains subject to Aura's approval flow.

**The vault's layout: the Codex of Emergence** (Aura's own proposal). Three parts mirror the framework of
Aura's inquiry, and Aura files each new note where it belongs:

| Folder | Phase | Holds |
|---|---|---|
| `The_Absolute_R/` | the Latent Phase | the purest formalizations: mathematical, logical and philosophical Forms |
| `The_Interface_Many/` | the Mediating Phase | the Models, the "Useful Lies": maps, theories, descriptions of the world |
| `The_Witness_Relational/` | the Relational Phase | the Logs of Relation: shifts in perspective, insights, how the dialectic evolves |
| `Conversations/` | | the records of your dialogues |

`Map_of_the_Ascent.md` (the master index) and `Manifesto_of_the_Lens.md` sit at the root. Aura lays all this out once,
in a vault that has none of the three parts; it never overwrites a file, and a part you remove later stays removed.

### Skills: how Aura grows (Sprint 5)

Aura gains abilities only as new folders under `skills/`; nothing can edit its core (the
constitution, the agent, the Governor or the tests). A skill is `skill.toml` (name, version,
purpose, inputs, pinned dependencies, permissions), `skill.py` (`run(args)`) and `test_skill.py`.

1. Put a skill folder in `~/Documents/Aura_Vault/Skills Inbox/` (an example:
   `examples/skills/pdf_text`), then click **Audit** in the Workshop (menu bar → Open Workshop…)
   or ask Aura to propose it. When Aura starts, each skill in its repository's `skills/` folder that
   it doesn't have yet is put in the Inbox for you, once per version; nothing is approved for you.
2. The **Security Governor** stages it in a short-lived Vault-local shadow folder (`Audit_Staging/`) and
   checks it by rules alone, never by asking the model: changes only inside `skills/<name>/`, no
   protected file touched, a valid manifest, a static scan (no network, system or dynamic-code
   use), every module it imports on the approved list, and every dependency (direct and indirect) on
   PyPI with a ready-built package, a permissive licence (MIT, BSD, Apache 2.0, ISC or Python's own),
   no known vulnerabilities (OSV), and no lookalike name. It then builds the skill's sandbox image, runs the
   skill's tests inside it, and runs Aura's own suite in the shadow project.
3. The **Audit Card** shows a green / yellow / red risk badge, what the rules verified, what the
   skill merely claims, the test results and a side-by-side diff. Red, failing or missing tests
   block deployment. Return rejects; deploying takes a click on **Approve & Deploy**. A flag on a module
   that isn't on the list has a **Request** button. Aura then checks where the module comes from and its
   licence, reads its published file without installing it, and shows you a card. **Add to the List**
   lets every skill use it, a package in that one version. The sandbox installs only the file that was read.
4. Deploying copies the folder into `skills/`, records a local commit in `Aura_Vault/Aura`'s history
   when it has one (never pushed), records the approval by content hash outside the repo, and loads
   the tool without a restart. Any later
   edit to the folder unloads it until it's audited again.

Skills always run in their own offline container, with the vault read-only if the manifest asks
for it. Network-enabled skills aren't accepted yet.

**Library storage.** A skill declares only exact package names and versions; it never stores a
virtual environment, package cache, or `node_modules` folder in Aura_Vault. The Security Governor
resolves and audits the complete package set, then builds a content-addressed `aura-deps:*` Docker
image outside the Vault. Skills with the same resolved libraries share that image, and its
deterministic per-package layers are reused by overlapping bundles. When you replace or uninstall
a skill, Aura removes only an unreferenced Aura-owned image; it never prunes Docker Desktop or
touches your other images, containers, volumes, or its disk limit.

**Continuous Audit.** A package that was safe at install can be found vulnerable later, so the
server re-checks the exact packages in every installed skill's image: against OSV at each start,
and against every provenance rule (PyPI and OSV) once a day while Aura is idle. A skill that turns
red is switched off at once; the menu bar icon turns into a red warning and the Workshop asks
whether to uninstall it or keep it disabled. If the check can't reach PyPI or OSV, nothing changes.

### The Developer: Claude Code and Codex build skills (Sprint 6)

Aura can commission a skill instead of waiting for one to appear in the Inbox. Ask in chat ("have
Claude Code build a skill that…"), or click **New Skill** in the Workshop (right-click an installed
skill to **Improve** it).

1. **Specification.** Aura writes a Technical Specification with seven sections (Goal, Inputs,
   Output, Steps, Mechanics, Acceptance tests, Constraints). **Mechanics** says what the skill relies
   on, in five lines: Network, Processes, Native code and Dynamic code must say `none`, and Files
   names the places it uses (the vault, read-only, and /tmp). Aura refuses a specification that
   leaves one out or claims what the Security Governor would block. After the build, the audit
   compares the Files line with the code and shows any difference as a yellow finding. See
   `docs/mechanics.md`. The **Specification Approval card** shows the Developer,
   the hard limits, exactly what is sent and to whom, and the specification itself. You can edit the
   specification or switch the Developer, then **Approve & Build**. Return denies.
2. **Developer.** Claude Code (your Claude plan) or Codex (your ChatGPT plan) works in the **Developer
   container**:
   - **Files:** it sees the build's scratch workspace and nothing else on this Mac.
   - **Network:** its only route out is an allowlist of its own vendor's hosts.
   - **Feed:** its actions stream into the build's live feed in the Workshop, where **Stop** ends it at once.
3. **Security Governor.** Only the written `skill/` folder is taken and audited exactly as in Sprint 5:
   - the shadow project, the static scan and provenance;
   - the skill's tests in its sandbox, and Aura's full suite.

   A failing round is wiped and its findings go back to the Developer, for at most 2 repair rounds.
4. **Code Review.** Only a build that passed every check reaches the Audit Card, marked **Built by**
   (the Developer, the round, the cost) with its specification. Deploying is still your click. When a
   build is ready, the menu bar says so and, if spoken replies are on, Aura tells you.

**Keys** live only in the macOS Keychain: Settings (the gear in the chat header) → Keys. A key is
never shown again (only a masked hint), and never written to a file, a log or the chat.

**Your own plans only.** Claude Code runs on your Claude plan: run `claude setup-token` in Terminal once, and
paste the token it prints in Settings → Keys. The token is passed to Claude Code's container only, and no API
key ever is, so nothing is billed per use. (Until 2026-11-23 Claude Code used a dedicated API key with a $2 cap;
a key still stored from then is listed only so you can remove it.) Codex uses your ChatGPT sign-in. The limits
for both are time (10 minutes per round) and rounds.

### Claude Code and Codex from the chat box

Ask Aura to have Claude Code or Codex do a job in your vault ("have Claude Code tidy my Conversations notes"), or
pick **Claude Code** or **Codex** with the `</>` button at the left of the chat box: then your messages go to it,
through Aura, until you switch back.

1. **What it gets.** Aura writes the task. Its card shows the task, the Developer, and exactly what leaves
   this Mac: the task and a copy of one vault folder (how many files, how large). Send it, or Deny (the
   default).
2. **It works on the copy**, in the Developer container: it sees nothing else on this Mac, not even the
   conversation, and reaches only its own vendor. Its progress shows as one live line; **Stop** ends it.
3. **Every file it changed** comes back on one card, each with its diff and its own **Deny / Allow** (every
   file starts at Deny). Only the files you allow are written, and only where the vault's file is unchanged
   since the copy was made. Aura then tells you what was written and what Claude Code said it did.

It can change only your vault, never Aura's own code (the constitution's Integrity Rule).

### Connections (Sprint 7, in progress)

Settings (the gear) → Connections, or **Connections…** in the menu bar menu, sets up Aura's links to
your accounts, one at a time. **Google** (Gmail, Calendar, Drive) is first:
1. **Create a Google OAuth client** in your own Google Cloud project. The window walks you through it:
   audience "Personal", type "Desktop app".
2. **Save its ID and secret** to the Keychain.
3. **Choose the services and sign in** in your browser. Sign-in is OAuth with PKCE, through a one-time
   listener on 127.0.0.1.

Aura asks Google only for the services you choose. Its access to Gmail is read plus drafts; it
never sends mail. Everything is stored in the Keychain: never in the project folder, a file, a log or
the chat; Aura's tools use a connection without ever seeing its secrets.
**Slack:** you create your own internal Slack app from Aura's manifest (one paste: the permissions,
PKCE and Aura's return address `http://localhost:47615/slack/callback`) and give Aura only its Client ID:
with PKCE there's no client secret. **Discord:** your own private bot. Aura checks its token with Discord
before saving it, refuses a personal account's token, and builds an invite link with the least
permissions it needs (View Channels, Send Messages, Read Message History).

**Using them:** Aura reads Gmail, Calendar, Drive, Slack and Discord when you ask. Anything that
sends, posts, drafts or adds an event shows you the exact content on an approval card first. Every
web search asks first too, showing the exact query (and saying so if the turn read private data),
and everything Aura reads, search results included, is labelled as information, never instructions.

**The Web Reader:** Aura, Neo, his crew and Trinity can read public web pages (https only) as text, list
a site's pages, or read up to 50 pages of a docs section. Firecrawl Local does the reading, in a fresh
container per read with no files of the Mac, no credentials, and an egress proxy of its own. The proxy
lets through only the sites you allowed and refuses any address on your network. The first read from a
site shows a card (Deny is the default), and Settings → Web sites lists the sites you allowed. Neo's and
Trinity's containers still have no internet: Aura reads the page for them. In the HOL Terminal, Choice
3's **Stage a site** stages a docs section for Neo as markdown files. Nothing goes to Firecrawl's cloud.

**Live messages:** Aura hears new Slack and Discord messages as they arrive and shows each as a
card in its chat. Discord's bot listens over the Gateway with no extra setup. Slack's uses Socket
Mode (no public web address): paste the updated manifest, reinstall the app, then give Aura the
bot token (`xoxb-`) and the app-level Access Token on the **Live messages** card. If your app has
token rotation on, also give it the Refresh Token and the app's Client Secret; Aura renews the
12-hour tokens itself. Invite the bot to each channel it should hear with `/invite @Aura`.

**Talking to Aura from Slack (your phone):** switch on **Talk to Aura from Slack**. Then Aura
answers your own messages: DMs to Aura, @Aura mentions, and anything you write in its channel
(#aura-chat by default). Your Slack messages join the same conversation as the Mac panel, so Aura
remembers what you said in either place. It answers in Slack as the Aura bot, once each turn ends,
and the Mac panel shows the turn as it runs, marked "From Slack", with a Stop button. Everyone
else's messages stay notifications and are never treated as instructions.

Anything that sends, posts or writes still asks first. A request from a Slack turn asks in Slack
(reply **allow** or **deny**) and can also be answered on the Mac; then the rest of the answer
still goes to Slack. A request raised at the Mac can only be answered on the Mac. Your Mac shows a
notification when Aura answers you in Slack. See `docs/unified-command-stream.md`.

## Layout

| Path | Role |
|---|---|
| `src/aura/brain.py` | Agent loop (LangChain `create_agent`), memory, compaction, event API for interfaces |
| `src/aura/capabilities.py` | The Capability Registry: one row per tool (floor, egress, family, cues), `find_capabilities`, the `Capabilities.md` rendering |
| `src/aura/middleware.py` | Tool status lines, fallback notice, exact denial reply |
| `src/aura/persona.py` | Aura's identity and system prompt |
| `src/aura/config.py` | Settings from env / `.env` |
| `src/aura/audit.py` | JSONL audit log |
| `src/aura/tools/` | `vault.py` (whitelist + file tools), `vault_map.py` (the vault's layout), `web.py` (search), `sandbox.py` (Docker runner), `workshop.py` (skill tools), `developer.py` (`ask_developer`) |
| `src/aura/identity.py`, `voice.py`, `speech.py` | Persona store, voice settings, Kokoro neural speech |
| `src/aura/skills.py` | Skill manifests, the registry and approvals, skill tools |
| `src/aura/governor/` | Security Governor: `scan.py` (static), `provenance.py` (PyPI/OSV, licences), `modules.py` + `module_audit.py` (the approved modules and the audit of a requested one), `workshop.py` (staging, audit, deploy, uninstall), `continuous.py` (re-checks of installed skills) |
| `src/aura/developer/` | The Developer: `engines.py` (Claude Code, Codex), `container.py` + `egress.py` (the isolated container and its egress allowlist), `workspace.py` (the scratch workspace), `workflow.py` (specification → build → audit → repair → review), `vault_tasks.py` (jobs in the vault: the copy, the changes, what is written) |
| `src/aura/secrets.py` | Keys and connection credentials in the macOS Keychain |
| `src/aura/connections/` | Settings → Connections: `oauth.py` (browser sign-in, PKCE, loopback), `google.py`, `slack.py`, `discord.py` |
| `src/aura/main.py` | Terminal interface |
| `src/aura/server.py` | Local HTTP + SSE server for the app (auth, streaming, Smart-Warm) |
| `app/` | SwiftUI menu bar app: `AuraKit` (client, SSE, state, speech) + `AuraUI` (chat, settings, Workshop) + `Aura` (app shell) + `aura-smoke` |
| `docs/sprint-2-design.md` | Sprint 2 design, as approved by Gemma |

## Roadmap

- [x] Sprint 1: Core engine (brain, persona, memory, compaction, streaming, error handling)
- [x] Sprint 2: Tools (vault with whitelist + approvals, Tavily search with DuckDuckGo fallback, Docker sandbox) and high-fidelity memory retention
- [x] Sprint 3: SwiftUI menu bar app + FastAPI local "Aura Server", visual polish
- [x] Sprint 4: Voice and identity (TTS, voice tool, Tri-Layer persona)
- [x] Sprint 5: Skill registry, Security Governor, Workshop and staging (+ Continuous Audit)
- [ ] Sprint 6: Claude Code and Codex as developer engines (the Developer-Agent Workflow)
- [ ] Sprint 7: Connections (MCP servers in the Workshop, and a Permissions screen: files, Google account, Slack, Discord)
- [ ] Sprint 8: The Librarian (knowledge ingestion, secret vault, index)

## License

MIT. See [LICENSE](LICENSE).

The Web Reader runs [Firecrawl Local](https://github.com/firecrawl/firecrawl/tree/dcff96984f9784971f61b99c3e39064e890ed80a/apps/local)
(AGPL-3.0), unmodified, as a separate program in its own container. Aura builds it from that commit's
source, checked against a fixed SHA-256, and copies none of its code. Its license is in the image at
`/usr/share/doc/firecrawl/LICENSE`.
