# Aura: your personal AI agent for macOS

**An interface for disciplined inquiry.** A local agent that lives on a Mac mini.
Architecture and reviews by Aura (Gemma held the role until 2026-11-26); implementation by Claude Code and Codex.

Aura is an agent built on language models, and its purpose is to help you think more precisely. It asks
questions that expose weak assumptions, separates what is known from what is only assumed, and helps you
build sharper mental models. Most assistants are built to finish tasks quickly. Aura is built to think with
you: to aim for resolution, not just fluency, and to treat the question as carefully as the answer.

**Why Aura**

- **Local control.** Aura runs on your Mac and keeps its memory and your notes in a local folder, the
  vault. Your words leave the Mac only when you choose to send them (see [Privacy](#privacy)).
- **Help with hard questions.** Aura works as a high-resolution interface to a problem: it guides the
  inquiry step by step until the issue is resolved, rather than handing back the first plausible answer.
- **Less friction.** Aura takes on routine work (finding notes, drafting, planning, running checks) so
  your attention goes to the parts that need it.

**What makes it different**

- **Reflective and dialectic.** Its tone is precise and well informed. It questions in order to reveal
  the structure under a claim, and you reach the answer together.
- **Constitutional integrity.** A constitution is part of its instructions for every reply, and no
  persona setting or request can change it. Risky actions wait for your approval on a card that defaults
  to Deny (see [Core principles](#core-principles)).
- **It improves with use, under your control.** Aura proposes what it learns from finished work (lessons
  from plans, concepts for its Concept Ledger), and nothing it proposes is used until you approve it.

**How it works, in brief**

- **The Socratic-Platonic dialectic** dismantles false certainties through guided inquiry
  ([the philosophy](#the-philosophy-the-dialectic)).
- **Memory stays local.** The vault holds your notes, Aura's memory and saved chats, and Aura acts only
  within the limits you approve.
- **Models you choose.** Local models (Ollama, oMLX or llama.cpp) by default, or a Claude model from
  Anthropic for a role you pick ([How it works](#how-it-works)).

**Getting started.** On a Mac, build and open the menu bar app ([Run](#run)); for Windows, see [Get Aura](#get-aura). Aura sets up its vault at `~/Documents/Aura_Vault` on first launch; then
explore what Aura can do ([What Aura can do](#what-aura-can-do)).

*This README is kept current as Aura evolves (last full update: 21 December 2026).*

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
  change must pass automated tests and be approved by you on the Audit Card, or by Create within the
  limits of the Belief level you set for each Create session. Aura never modifies
  its constitution or its Security Governor.
- **Honesty about uncertainty.** Aura is instructed never to invent facts, sources or file contents,
  and to say plainly when it lacks a tool or doesn't know. Like any model, it can still be wrong,
  which is why it cites its sources and why risky actions wait for your approval.
- **Approval first.** Writing or deleting files, running code, searching the web, sending a message
  and handing work to a Developer each show an approval card, and the card defaults to Deny.

### Privacy

Aura is local-first, not local-only. Its conversations, memory and vault stay on your Mac, and the
default models run locally (Ollama, oMLX or llama.cpp). Dictation runs on this Mac too (Whisper). Your words leave the Mac only when you choose
to send them: a Claude (Anthropic) model picked for a role, a web search you approve, a page read from a site you allowed, a connected
account (Gmail, Slack, Discord) you ask Aura to use, or a job handed to Claude Code or Codex.

## How it works

**Models.** Aura picks a model for each kind of request (Startup, Chat, Web Search, Deep Research)
in the Models window. Models run locally through Ollama (by default `gemma4:26b`), oMLX or
llama.cpp, or in the cloud through Anthropic. Each model can have its own settings, its context window
is worked out for it instead of fixed, and an idle model is unloaded after ten minutes. One local model
is loaded at a time.

**Developers.** Code changes and skill builds go to Claude Code or Codex, each in an isolated
container, only after you approve the task.

### Create: Aura's in-house development team

Create is Aura's own development team, and it works the way Aura itself is built. You set the goal. Trinity plans and
reviews in ChatView. Create, the lead developer, builds in the HOL Terminal on Claude Code or Codex,
with a crew of specialist roles. Nothing ships without your Allow and Push.

```text
You → Trinity's plan (approved on a card) → Create builds in an isolated container
    → Adversary, Auditor and Boundary Keeper review → Security Governor → your decision per file → Ship
```

- **Who does what.** Trinity plans, writes the handoffs you forward with **Forward to Create**, and
  reviews; she never changes files. Create is the only role that runs the Developer engine. Aura is the
  architect: she guides the session and reviews architecture and security changes. On Claude Code the
  crew are subagents, one job each: Guide, Guardian, Filter, Analyst, Dispatcher, Chronicler, and the
  review chain of Adversary, Auditor and Boundary Keeper. Codex has no subagents, so there Create works
  alone and the review runs on Claude Code.
- **One loop for every agent.** Nine stages, Intake to Learn, each ending at a gate with its evidence
  recorded ([docs/workflow-loop.md](docs/workflow-loop.md)). Aura's server runs the agreed check, and
  only that run counts as Verify evidence. Reviewers work in a fresh, read-only pass.
- **Choices.** The HOL Terminal's left pane holds six numbered Choices: **Goal** (Aura proposes a
  blueprint: one of seven kinds of work, its tasks and the approved skills that fit), Create's
  **engine**, **Source** (files, folders, repositories or a site you stage for it), **Crew**, **Belief**
  and **Computer use**. A card states the session in plain sentences and holds Launch. A goal can run
  as a chain of up to four cycles, each with its own plan card and Ship.
- **Belief.** How many of its own change decisions Create may make. **Low**, the default, leaves every
  decision to you. **Medium** allows minor reviewed changes, and **High** any reviewed change that isn't
  major. **Full Approval** allows any reviewed change except protected files, once a second model's
  goals review passes, and asks you twice. Push stays yours at every level, personal data is refused
  at every level, and Stop returns the level to Low.
- **Your decision per file.** Each file Create changed gets Deny (the default), Allow or Hold. Allow
  commits only the reviewed revision, and the Vault's history stays on this Mac.
- **Isolation.** Create works in a no-network Docker container on a copy of your Vault, with personal
  files left out. With Computer use, it gets screenshots, mouse and keyboard only in the apps you name.
- **Names.** What the app shows comes from `names.json` at the project root, which you can edit. Code,
  file and folder names keep their original labels (`neo_agents.py`, `Neo_Logs`).

For who does what in detail, see [docs/HOL_WORKFLOW.md](docs/HOL_WORKFLOW.md). The roles, their skills and
the review chain are in [docs/neo-team.md](docs/neo-team.md), and the build history in
[docs/neo-slices.md](docs/neo-slices.md).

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

## Get Aura

One repository holds Aura for both platforms. The server, the contract and the tests are shared; each
platform's app has a folder of its own, and neither is built from the other's. `docs/platforms.toml`
lists which paths belong to which, and [`docs/repo-policy.md`](docs/repo-policy.md) has the rules for
branches, tags and downloads.

| | Status | Its own code | Start at |
|---|---|---|---|
| **Aura for Mac** | In use. Built from source | `app/` | [Run](#run) |
| **Aura for Windows** | In development. Nothing to install yet | `windows/` | `docs/windows-design.md` |

### Aura for Mac

The menu bar app is in `app/`, with the shared server in `src/`. Build and run it from the `main`
branch as [Run](#run) describes. Nothing under `windows/` is built, run or needed on a Mac. There is
no packaged download yet, so a Mac build starts from a clone of this repository.

### Aura for Windows

The Windows app is in `windows/`: a native app in front of the same server, which runs inside WSL2.
It is still being built and tested, and there is no installer. Nothing under `app/` is built, run or
needed on a PC. The `windows` branch is the PC's work branch and holds its proofs; it is not a
download. `docs/windows-pc-setup.md` is for the PC that tests it.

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

Requires a local model server: [Ollama](https://ollama.com) serving `gemma4:26b` by default, or oMLX or
llama.cpp (any OpenAI-compatible endpoint works). Docker Desktop runs the code interpreter, the Developer
and Create's containers. Configuration: see `.env.example`.

### Memory on smaller Macs

At launch Aura loads only the Startup model (Models window → Roles); opening the panel loads nothing.
After ten idle minutes it unloads every model (`AURA_MODEL_KEEP_ALIVE=10m`; use `0` to release a
model as soon as a turn ends), unless Sleep Mode keeps one loaded. The default `gemma4:26b` reserves
about 17 GB while loaded, so a 24 GB Mac may be tight during an active turn. A smaller model leaves more
headroom: Gemma 4 12B on oMLX, for example, runs with a measured 64K context. Select one in the Models
window or with `AURA_MODEL`. oMLX refuses a turn that wouldn't fit in memory, and Aura says why.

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

**The sandbox tool** is not one of Aura's own tools, so it has no row above: `run_in_sandbox` runs one command in a fresh offline microVM for the HOL agents. It is off by default and shows no approval card for a plain command. Create may name one Docker Hub image with a command; two cards ask you first (the lookup, then the exact digest), and the image is pulled into that call's microVM only. While it is on, Create gets it in build turns, Trinity in a reply, and each reviewer when the sandbox bridge is available. See "The sandbox tool" in `docs/HOL_WORKFLOW.md`.

**The skill tool** has no row above either. `run_skill(name, args)` lets an agent in a container run one of its own role's Aura skills. The skill's code never enters the agent's container. Aura's server copies the skill folder, checks the copy against the hash you approved, and runs that copy on the approved image ID (`--pull=never`) in the usual skill sandbox: no network, no token, read-only. A skill that reads files gets a copy of the session's workspace with personal files left out. Each agent has its own mailbox, and a request runs only when that same agent's matching call shows in its engine's stream. Create and its crew share one container, and a process in it can write a forged line into that stream. So a call is bound to its container, not to a member of it: the records name Create as the actor and the crew member as "claimed", and a member's role limit guards against mix-ups, not against a forged call. Every request is audited (`skill_run`, `skill_run_refused`, `hol_skill_call`), shows one line in the HOL Terminal, and adds a `skill_used` entry to Create's log (`Neo_Logs`) when the skill runs. A run is never ticket evidence and never a reviewer's verdict. A skill approved before image IDs were recorded is refused (`no_image_id`) until it is audited again: **Audit again** on its row in the Workshop runs the audit on the installed skill as it is, and approving that card makes the approval anew without installing anything. The tool is off by default. `AURA_SKILL_TOOL=on` gives it to Create's crew on Claude Code. `AURA_SKILL_TOOL=all` also gives it to Create itself, to Trinity in a reply to you, and to each reviewer in its review run; Create and Trinity have it on Claude Code or Codex. Each of them has its own call count and may run only its own role's skills. `architect_review` is the exception: Aura's server runs it by a route of its own, so nobody reaches it through `run_skill`. See `skills-in-containers-design.md` in the Vault's specs.

**Files you ask Aura to read** are opened before she answers: "review `notes.md`" starts with a `read_file` call made by her code, under the same rules as her own. **Claims of having read a file** are then checked against the tools that ran (`src/aura/read_claims.py`). If you name a file and Aura says she read it, but nothing opened it in that chat, her code opens it and she answers again. You see which answer to use. If the file can't be opened, the answer is marked "This file wasn't opened". The check covers claims in English about a file named with its extension. It doesn't catch an answer that makes no such claim, or a long file read only in part.

**The Capability Registry:** every tool above has one row in `src/aura/capabilities.py`: its family, approval floor, what it sends off this Mac, and the words that show it to the model. Approval cards, the egress gate and status lines all come from that table. Each turn the model sees only the tools its request needs, plus `find_capabilities` for anything else, which keeps a local model's prompt small. Aura writes a read-only copy of the table to the vault as `Capabilities.md`. No tool can change it.

**Voice:** the app speaks replies sentence by sentence, offline: Kokoro-82M neural voices (Heart,
Bella, Emma and eight more, synthesized locally by the server) or any macOS system voice. It reads
approval requests aloud. Spoken replies are off until you turn them on (header speaker icon,
Settings, or "Aura, talk to me"). Dictation is the microphone button in the chat box: Whisper runs on
this Mac, and no audio leaves it.

**Times and reading aloud:** the top left inside each message and card shows a speaker icon and
when it was said (messages from before 21 Dec 2026 have no time). The speaker reads it aloud; press it
again to stop. The ⋯ menu's **Read
Aloud** reads the whole conversation, from the middle, or the first or last five messages; right-click a
message for **Read From Here**. In the chats list, the speaker beside a saved or archived chat reads it
the same ways without opening it. Reading uses your voice even when spoken replies are off, skips tool
status lines, and announces code and tables rather than reciting them. Details: `Aura/docs/specs/chat-read-aloud.md` in the Vault.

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
- **Review findings:** when Agent Smith, Agent Jones or Agent Brown blocks a ticket, the reviewer's reasons
  wait in the same list as a proposed finding, already filled in. You can add to them, then approve or drop
  it. An approved finding goes to Neo while he implements a later ticket: the two that best match the
  ticket, or up to three you tick for it in the HOL Terminal. Neo answers each one (`addressed:` with where,
  or `n/a:` with why), and the reviewers check his answers first. Findings never go into Aura's own prompt,
  and their text is kept in Aura's data folder, not in the Vault. The index has a second table, Review
  rounds, with how many reviews each passed ticket took.
- **Reflective Synthesis:** on a complex task in your own chat (a plan, `/plan`, or a design question of 12
  words or more), Aura's prompt gets up to two concepts you approved from the Concept Ledger and two sections
  from the Best Practices shelf's Guides and Notes, one of each on a model with a 32K window or less. She is
  asked to start with a Synthesis block: Why, How, Best practices with their `[Source: …]`, and Conflicts,
  which she puts to you. Code checks the answer: a missing block, or a source the turn neither offered nor
  opened, gets a "Synthesis check" line under it. Aura may propose a concept with `propose_concept`; you
  approve, edit or drop it in the Observer, under Changes, and nothing is used before you approve it. The
  Vault's `Knowledge/Concept_Ledger/` holds copies for reading that no tool may write. Details:
  [docs/reflective-synthesis.md](docs/reflective-synthesis.md).
- **Gaps:** what the goal needs that no tool covers is listed on the plan card as "Not covered".
  While the plan runs, each gap has its own line: **Use Python**, **Draft a skill** (in the Workshop,
  with its usual build and audit), or **Skip**. Nothing is installed for a gap without you.
- **The progress line's tooltip** marks each step ✓ (proved by code), ✗ (check failed) or ~ (done,
  not proved).

Plans live in Aura's data folder, not in the vault, so editing a vault file can't mark a step done.
A Markdown copy of each plan in `_scratch/Plans/` is for reading only. See `docs/orchestration.md`.

### Making things with Aura

Tell Aura what you want to make: a game, an app, a book, a plan. You decide what it is, and she works
out how it is made. Her first question on a new project is whether you want to **just make it** or
**learn how it is made as you go**. She keeps to your answer, and you can change it by saying so.

She then asks about the thing itself, one choice at a time, with two or three options and the one she
would start with ("a fixed number of slots, or a weight you can carry?"). When a part is done she says
what now exists and what you can do with it, then offers the next decision. File names, tools and steps
stay out of that unless you ask or chose to learn. An approval, a cost, anything leaving your Mac and a
failure are always said in plain words.

**The project beside the chat.** Aura keeps a record of each project: its name, your answer to the first
question, what you have decided, what works now, and the one decision waiting. A panel at the right of
the chat shows it, and it is still there in the next chat about that project. It only shows; to change
something, tell her.

Each line under **Works now** says what shows it:

| Mark | Means |
| --- | --- |
| Works | A build shipped and its whole-goal check passed. Only Aura's server writes this |
| Shipped, not checked | A build shipped and no check ran |
| Written | A file in your Vault that this conversation wrote, unchanged since |
| Written, changed since / no longer there | That file has been edited or removed |
| Aura says | Nothing above shows it |

A decision keeps its number. When you change your mind the new wording replaces the old, and the old one
stays on file. A decision written while your mail, calendar or other private data was in view carries a
lock in the panel: it stays on this Mac and goes to no cloud model. A project that drew on a file you
have put on hold shows nothing until the hold is released.

In her own chat Aura keeps the record with a tool, `keep_journey`, which asks on no card: it writes only
this record. In a Create session Trinity writes a short note at the end of a reply, which the server
reads and removes. The record is in Aura's own data on the Mac, not in the Vault. There is no list of
all projects yet, no editing from the panel and no way to forget a project.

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
- **Create and Trinity**, whenever you write to them. Their engines are cloud models, so your layer and interest
  names go to OpenAI (Codex) or Anthropic (Claude Code). They use them to show you the next layer and ask a
  question that leads there.

To use the S.O.P. in a chat, copy it there.

### Moments

**Moments** in the panel's ⋯ menu keeps the Awe-ha moments and breakthroughs you choose to record. **New**
describes one yourself, and **Review** shows suggestions you can acknowledge or drop: a suggestion is saved
only if it matches your experience. Recognition, voice analysis and permanent retention all start off, and
each is your choice in **Privacy**. Everything is analysed on this Mac. See
[docs/moments.md](docs/moments.md).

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
shows how often each correction has held. A badge reads "Ledger intact" when the audit log, Create's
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
A skill that needs the web page a conversation read last can ask Aura to fill an input with it, in a
`[host_inputs]` table: the page's text (one part), its address, where its next part starts, or the
addresses of the pages read. Aura takes these from that conversation's own `read_page` results; the
model is never asked for them and can't set them. A skill that reads the Vault can't have the table,
and the audit card says which inputs are filled.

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

Skills always run in their own offline container. A skill whose manifest reads the vault gets
read-only copies of the files or folders its inputs name, and nothing else from the vault. Network-enabled skills aren't accepted yet.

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
Each pass also asks OSV about the packages Aura itself runs on, read from the running Python. What
it finds is shown in the Workshop and switches nothing off: upgrading one is your decision.

**Improvement Scout.** After the daily pass the server writes a short, ranked list of what Aura's
own code and records suggest improving next: a package of Aura's with a known vulnerability, a
module no test names, the count of older lint errors, a ticket that took many review rounds, a
review finding given again and again, a limit that rests. The list is in the Workshop and, as a copy
for reading, in the Vault's `Resolution/Improvement_Report.md`. The Scout proposes and never applies.
It calls no model and reaches no network, its ranking is a fixed table in the code, and it holds
paths, names, ids and counts only. "Copy as a Goal" gives you a goal with the evidence and a draft
check to hand to Aura or the HOL Terminal; from there it is ordinary work, with the usual checks and
reviews. You can dismiss an item or switch off a source that keeps producing noise.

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

**The Librarian (Sprint 8)** keeps a record of every build where you and Aura can read it. When a build
finishes, whatever its result, Aura's server writes a note to `Knowledge/Builds/` in the Vault: the skill, the
Developer, the result, the rounds, the cost, the build's last message, the specification and each round's
findings. What an engine's container printed is left out of the note and stays in the build's record in
Aura's data folder. The note is written
again when you Deploy or Reject on the Audit Card, and `Build_Index.md` in the same folder lists every build,
the newest first. At start, builds that have no note yet are brought in. Secrets are masked and the Developer's
live feed is left out. The specification and the findings are quoted line by line, because Aura's Knowledge
search reads these notes and nothing in them is an instruction. The notes are Aura's copies for reading: a
change you make to one is overwritten, and a file of your own under the same name is kept as it is. No model
writes these notes, and none of Aura's tools can write or delete in that folder. While a security hold reaches
a build, its note isn't written, listed, read or searched; a build that a hold stopped gets no further note.

**Keys** live only in the macOS Keychain: Settings (the gear in the chat header) → Keys. A key is
never shown again (only a masked hint), and never written to a file, a log or the chat. This Keychain store,
with the connections' credentials in Settings → Connections, is the secret vault the Librarian was planned to
have. It holds only the keys Aura itself uses: it is not a general password store.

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

### Connections (Sprint 7)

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

**The Web Reader:** Aura, Create, its crew and Trinity can read public web pages (https only) as text, list
a site's pages, or read up to 50 pages of a docs section. Firecrawl Local does the reading, in a fresh
container per read with no files of the Mac, no credentials, and an egress proxy of its own. The proxy
lets through only the sites you allowed and refuses any address on your network. The first read from a
site shows a card (Deny is the default), and Settings → Web sites lists the sites you allowed. Create's and
Trinity's containers still have no internet: Aura reads the page for them. In the HOL Terminal, Choice
3's **Stage a site** stages a docs section for Create as markdown files. Give either one a goal (what you
are looking for) and Aura reads the site's map, ranks its addresses against the goal on this Mac, and reads
the best matches first. The goal's words are never sent; the site sees only which pages are read. A page with very little text, mostly links, or
signs that it needs JavaScript is marked, and near-copies are left out. Nothing goes to Firecrawl's cloud.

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

### Permissions

Settings (the gear) → Permissions → **Manage…**, or **Permissions…** in the menu bar menu, lists every one of
Aura's capabilities by family, each with your own setting:

- **Off:** Aura doesn't have the tool. The model never sees it, `find_capabilities` doesn't list it and a plan
  can't use it.
- **Ask:** Aura shows you a card before each use, with Deny as the default.
- **Allowed:** it runs.

Nothing changes until you change a setting: the defaults are how Aura behaved before this page existed. The page
can only tighten. Anything that writes, sends, creates, deletes or runs code always asks first and can't be set
to Allowed; those rows show a lock and the reason. `find_capabilities` stays on, and a skill is switched on and
off in the Workshop. An account's rows (Google, Slack, Discord) are listed while that account is connected; the
family's header links to Connections. A change applies from Aura's next turn, and a card that was waiting when
you changed a setting is cancelled.

Only you change a setting. Aura has no tool for it, and a request Create makes through the app is refused. The
settings are kept in Aura's data folder, not in the Vault, with the last 50 versions, and every change is in the
audit log. If the settings file can't be read, nothing loosens: the last saved version is used and the page says
so, and with no readable version every capability without a card of its own asks first until you set it again.
While a security hold is active you can tighten a setting, and nothing loosens until the hold is released.
`Capabilities.md` shows what is off. While `read_file` is Off or Ask, Aura's code doesn't read a file to check a
plan's criterion either: the criterion counts as unproven. These settings govern Aura's own agent, on the Mac,
from Slack and in a terminal session. Create, Trinity and the Developers have none of Aura's tools.

### Custom servers

Settings (the gear) → Connections → **Custom servers** adds a remote MCP server by its `https` address, with a
token if the server needs one. Aura asks the server for its own list of tools and nothing else, and the
Governor audits that list by rules, with no model involved. The Connection Card then shows each tool with the
server's own words, each argument as Aura's model will read it, what the server claims about the tool, the one
host that will be reached and the credential used. You pick up to 12 tools, and Deny is the default. Nothing is
loaded before you approve.

- **Every call asks.** An approved tool is named `<connection>__<tool>`. Each call shows a card with the host and
  every argument in full, and no custom tool can be set to Allowed. A server's "read-only" label is shown as
  its claim and changes nothing. What comes back is marked as untrusted and counts as a private read.
- **What blocks a server.** In any text of a definition, at any depth: a character you can't see, words aimed
  at an AI, a rule about other tools, or free text that names one of Aura's own tools. A server may give its own
  tool a name Aura uses (`web_search`): loaded, it is `<connection>__web_search`. A tool with a field, a name or
  a schema Aura doesn't take is listed as unavailable, with the reason, and the rest can still be approved.
- **One host.** The client is Aura's own, on `httpx`. It reaches the connection's host only, at a public
  address it resolves itself and then connects to, follows no redirect, takes no proxy from the environment,
  reads an answer of 1 MiB at most, and gives a request up after 60 seconds by the clock. A server's error
  message is marked as untrusted like any other text of its own. The official SDK isn't used: importing it
  loads its server side and changes how the importing process handles its exit signal.
- **Pins.** Approving stores each chosen definition whole, with its digest, in Aura's data folder. The server's
  list is compared with the pins at every connect and once a day. If a pinned tool changed or is gone, the
  connection is paused, the call in progress is refused before its arguments are sent, and the page shows the
  words before and after. Only your approval, through the audit again, brings it back. A list that is missing
  or can't be read loads no server.
- **The token** (12 characters or more) is held in memory while its server is being looked at and goes into the
  Keychain only when you approve. It is sent as a bearer header to that host only, masked like every key, and
  removed with the connection. An id that is already a connection can only be looked at again at its own
  address, so its token is never sent anywhere else.

Only you add, approve, remove or look at a server: Aura has no tool for it, and Create's requests through the
app are refused, reading included. Create, Trinity and the Developers get none of these tools. Your Off for a
custom tool is kept while its connection is paused. Not in this phase: servers that run on
this Mac, OAuth sign-in, the 2026-07-28 protocol revision (a server that speaks only that one is told apart and
refused), and anything but text in a result.

### Supervised paid work (pilot)

Aura, Create and Trinity can take on one supervised paid job at a time, for a client you find and approve
(Upwork, Fiverr or a direct client). A console (`uv run python -m aura.agency`) qualifies each role on
synthetic tasks, checks a job's tests in Aura's no-network container before it is accepted, and runs them
again on the delivered revision. It has no marketplace account, payment or submission tool: you deal with
the client. See [docs/defensive-pilot.md](docs/defensive-pilot.md).

## Layout

| Path | Role |
|---|---|
| `src/aura/brain.py` | Agent loop (LangChain `create_agent`), memory, compaction, event API for interfaces |
| `src/aura/capabilities.py` | The Capability Registry: one row per tool (floor, egress, family, cues), `find_capabilities`, the `Capabilities.md` rendering |
| `src/aura/middleware.py` | Tool status lines, fallback notice, exact denial reply |
| `src/aura/persona.py`, `constitution.md`, `moral_code.py` | Aura's identity, her constitution and the moral code every agent carries |
| `src/aura/config.py` | Settings from env / `.env` |
| `src/aura/audit.py`, `integrity.py` | The JSONL audit log and the Trust Ledger's integrity checks |
| `src/aura/plans.py`, `path_planner.py`, `resolution.py` | Plans, the path to a goal and its checks, and what finished plans taught |
| `src/aura/librarian.py` | The Librarian: each finished skill build's record as a note in `Knowledge/Builds`, and their index |
| `src/aura/permissions.py` | Permissions: your Off / Ask / Allowed for each capability, kept in the data folder |
| `src/aura/connections/mcp_host.py`, `mcp_pins.py`, `governor/connection_audit.py` | Custom servers: Aura's own MCP client, the approved servers and their pins, and the audit of a server's tool list |
| `src/aura/read_claims.py` | Opens a file before Aura answers about it, and checks her claims of having read one |
| `src/aura/tools/` | `vault.py` (whitelist + file tools), `vault_map.py` (the vault's layout), `web.py` (search), `sandbox.py` (Docker runner), `workshop.py` (skill tools), `developer.py` (`ask_developer`) |
| `src/aura/identity.py`, `voice.py`, `speech.py` | Persona store, voice settings, Kokoro neural speech |
| `src/aura/skills.py`, `skill_tool.py` | Skill manifests, the registry and approvals, skill tools, and the agents' `run_skill` |
| `src/aura/governor/` | Security Governor: `scan.py` (static), `provenance.py` (PyPI/OSV, licences), `modules.py` + `module_audit.py` (the approved modules and the audit of a requested one), `workshop.py` (staging, audit, deploy, uninstall), `continuous.py` (re-checks of installed skills) |
| `src/aura/developer/` | The Developer: `engines.py` (Claude Code, Codex), `container.py` + `egress.py` (the isolated container and its egress allowlist), `workspace.py` (the scratch workspace), `workflow.py` (specification → build → audit → repair → review), `vault_tasks.py` (jobs in the vault: the copy, the changes, what is written) |
| `src/aura/hol.py`, `hol_agent.py`, `neo_agents.py`, `trinity_agent.py` | Create: the HOL Terminal's sessions, the development loop and its roles, and Trinity in ChatView |
| `src/aura/sandbox_tool.py`, `sandbox_pulls.py` | The sandbox tool and its image pulls |
| `src/aura/display_names.py`, `names.json` | The names shown on screen |
| `src/aura/onion.py`, `moments/` | The Onion of Understanding and Moments |
| `src/aura/agency/` | The supervised paid-work pilot's console |
| `src/aura/secrets.py` | Keys and connection credentials in the macOS Keychain |
| `src/aura/connections/` | Settings → Connections: `oauth.py` (browser sign-in, PKCE, loopback), `google.py`, `slack.py`, `discord.py` |
| `src/aura/main.py` | Terminal interface |
| `src/aura/server.py` | Local HTTP + SSE server for the app (auth, streaming, Smart-Warm) |
| `app/` | SwiftUI menu bar app: `AuraKit` (client, SSE, state, speech) + `AuraUI` (chat, settings, Workshop, HOL Terminal) + `Aura` (app shell) + `aura-smoke` |
| `scripts/check-packet.py` | Read-only, before a packet goes to Aura: fails on a file her copy of the Vault would leave out (by its name or by something in it shaped like a credential), on a Drive link, on two copies that differ, and on a Status time later than now |
| `scripts/verify.sh`, `scripts/ship-from-clone.sh` | The full check before every commit, and shipping from a clean clone |
| `scripts/verify-linux.sh` | The same suite on Linux, in a container with no network. CI runs it too (`.github/workflows/linux-suite.yml`) |
| `scripts/pc-proofs.sh`, `scripts/pc-server-scratch.sh`, `scripts/pc-outside-edit.sh`, `docs/windows-pc-setup.md`, `docs/windows-design.md` | The Windows work on the PC: setting up WSL2, and the proofs that can only be made there |
| `scripts/check-containment.py` | Security containment, demonstrated end to end on a synthetic Vault (`docs/security-containment-plan.md`, T7). `--out` saves the evidence |
| `src/aura/creations.py`, `src/aura/tools/journey.py`, `src/aura/journey_block.py`, `app/Sources/AuraKit/Journey.swift`, `app/Sources/AuraUI/JourneyPanel.swift` | The record of each thing you are making, and the panel that shows it (stage J of `docs/conversational-creation-plan.md`). `creations.py` keeps it in `state.sqlite`, each change in one transaction, under the holds as a plan is. `tools/journey.py` is Aura's `keep_journey`. `journey_block.py` reads Trinity's note from her reply. `GET /v1/creations/current` serves the panel, and Neo is refused it |
| `docs/platforms.toml`, `docs/repo-policy.md`, `.gitattributes`, `tests/test_platform_separation.py` | Which paths belong to the Mac, which to Windows and which to both; the rules for branches, tags and downloads; line endings pinned to LF. The test fails when a path or workflow is unassigned, or when one platform's build files name the other's paths |
| `contract/v1/`, `tests/contract_recorder.py` | The wire format a second client is built against: recorded examples of the routes the first Windows release needs, and `core.toml`, which puts every route the server has in one of four lists. `tests/test_contract.py` holds the server to them and `ContractTests` holds the Mac app to the same files. A route that is meant to change is recorded again with `AURA_CONTRACT_RECORD=1`, in the same commit |
| `windows/Aura.Core`, `windows/Aura.Core.Tests`, `scripts/verify-windows-core.sh` | The Windows app's logic, as a C# library that uses nothing only Windows has: the types that read the server's answers, the parser of a turn's event stream, and the rules for an approval card (Deny when no answer is given, every answer under the card's own id, and asking `GET /v1/approvals/pending` after any error answer, and after any turn's stream that broke, stopped short of its end, or said the turn failed or was stopped). Its tests hold it to `contract/v1/`, as the Mac app's hold the Mac app. On the Mac they run in a container from Microsoft's .NET image, pinned by digest, with no network; GitHub runs them on Windows and on Linux (`.github/workflows/windows-core.yml`). The only outside packages are MSTest and what it needs, all Microsoft's, each held to the hash of its file; `tests/test_windows_core.py` fails when one is added or moves before it has been read through |
| `windows/Aura.Client`, `scripts/verify-windows-real-server.sh`, `tests/scripted_server.py` | The Windows app's link to its server and its first two stores, in C#. `ServerLink` is the one class that touches the network: it reaches 127.0.0.1 on its port and nothing else, calls only the contract's core routes, puts the token in the Authorization header alone, sends each request once, and reads a turn's stream to its end. `ConversationStore` keeps the rules that span requests (one turn at a time, a card answerable only when the server says it waits, an answer for the card that was shown and no other, Deny when a card is closed). `ChatsStore` lists, opens, archives and deletes saved chats. Their tests run with the library's. One more runs the link against Aura's real server with a scripted model: the server in the Linux suite's image and the test in the library's, on a network that is loopback only, on the Mac and on GitHub |
| `docs/` | Design notes; the sprint designs were approved by the architect of the time |

## Roadmap

Done:

- [x] Sprint 1: Core engine (brain, persona, memory, compaction, streaming, error handling)
- [x] Sprint 2: Tools (vault with whitelist + approvals, Tavily search with DuckDuckGo fallback, Docker sandbox) and high-fidelity memory retention
- [x] Sprint 3: SwiftUI menu bar app + FastAPI local "Aura Server", visual polish
- [x] Sprint 4: Voice and identity (TTS, voice tool, Tri-Layer persona)
- [x] Sprint 5: Skill registry, Security Governor, Workshop and staging (+ Continuous Audit)
- [x] Sprint 6: Claude Code and Codex as developer engines (the Developer-Agent Workflow)
- [x] Aura 2.0: the Capability Registry, Mechanics in skill specifications, and the Observer
- [x] Create: Aura's in-house team in the HOL Terminal, with one development loop for every agent, Belief levels, Hold and the Ship gate
- [x] The Trust Ledger: every agent write kept and undoable, corrections, an attributed and chained audit log
- [x] Plans as the Creative Process: checked steps, self-correction, goal criteria, plans on request (`/plan`)
- [x] Context budgets worked out per model, for Ollama, oMLX and llama.cpp
- [x] The sandbox tool (offline microVMs) and the crew's skills from checked bytes
- [x] Knowledge search with citations, and Wisdom applied by relevance
- [x] The Onion of Understanding, Moments, local dictation, and the chat box's lists
- [x] On-screen names from `names.json`
- [x] Reflective Synthesis: approved concepts and the Best Practices shelf on complex tasks, with a checked Synthesis block
- [x] The skill tool for Create itself, Trinity, the reviewers and Codex (off by default: `AURA_SKILL_TOOL=all`)
- [x] Sprint 8: the Librarian (each build's record as a Knowledge note, with an index; the Keychain store is the secret vault)
- [x] Sprint 7: Permissions, your own Off / Ask / Allowed for each of Aura's capabilities (it can only tighten)
- [x] Sprint 7: custom servers, remote MCP servers added by address through the Governor's audit (every call asks)

- [x] Making things with Aura: she asks what a thing should do and reports what now works, and keeps a record of each project that a panel beside the chat shows ([docs/conversational-creation-plan.md](docs/conversational-creation-plan.md), stages W and J)
- [x] Windows, phase W0: the server runs on Linux, which is what WSL2 is. The whole suite passes there, and the controls that differ by platform each name their proof (`docs/security-platforms.toml`)

Next:

- [ ] Aura on Windows: the server inside WSL2 and a native app. Phase W0 is done and tagged. The contract between server and app (W1) has its first three tickets: the core routes' examples in `contract/v1/`, held by the server's tests and the Mac app's. The start-up exchange and the rules document wait for a proof on the PC. Of the app itself (W2), what needs no window is built and tested against the same examples (`windows/`): the library that holds its logic, the link to the server, and the stores for the conversation and the saved chats. The examples cover a failed and a stopped turn, a plan's cards, the conversation, the saved chats, health, the chat capacity, the approved sites, the remote messages and an agent's changes. The settings and changes stores, the app's windows, and everything that needs the PC, come after. Two controls block a release until the app exists: placing a hold, and keeping real keys ([docs/windows-pc-setup.md](docs/windows-pc-setup.md))
- [ ] The first supervised paid job, chosen and approved by you
- [ ] The Onion: show the top five jobs for an interest that pass Aura's checks, ranked by pay and growth
- [ ] Aura Synthesis, a public library of methods: on hold at Phase 0 ([docs/aura-synthesis-roadmap.md](docs/aura-synthesis-roadmap.md))

## License

MIT. See [LICENSE](LICENSE).

The Web Reader runs [Firecrawl Local](https://github.com/firecrawl/firecrawl/tree/dcff96984f9784971f61b99c3e39064e890ed80a/apps/local)
(AGPL-3.0), unmodified, as a separate program in its own container. Aura builds it from that commit's
source, checked against a fixed SHA-256, and copies none of its code. Its license is in the image at
`/usr/share/doc/firecrawl/LICENSE`.
