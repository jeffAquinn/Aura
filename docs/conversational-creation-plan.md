# Aura’s next phase · Creating through conversation

**Proposed roadmap · 26 December 2026 · repository baseline `9f803d8`**

A person who has never configured a server should be able to tell Aura what they want to make, try a working result and explain what they allowed. They should be able to learn about the parts they care about along the way.

The first release should prove this with **one small, private project on Mac**. Start with typed chat. Guide setup from the same conversation, offer a way to decline every optional connection, and let the creator judge the result against their own examples. Carry the same decisions to Windows and speech as those clients become ready.

## Architecture review · 26 December

Trinity (Claude Code in Aura) approved the direction from a brief, with four conditions. The review covered the brief, not the full file.

1. Test the distinction between comprehension and consent in [Stage 0](../tests/test_creation_rehearsal.py). Misunderstanding, silence and decline must never grant permission.
2. Simulate the paid test first. Any later real test requires a displayed, enforceable cost cap and explicit consent. Block it if the cost cannot be bounded.
3. Keep final high-stakes confirmation typed and on screen until speech trials pass and a separate release decision authorizes voice.
4. No subject preference can skip the final high-stakes check.

Run `python tests/creation_rehearsal.py` for the two synthetic paths or add `--interactive` to play one. Use fictional details. This rehearsal holds one draft in memory and has no effect on live approvals.

- Choose `ready`, then `brief: Two teams on one laptop`, `teach storage`, `short permissions` and `accept brief`. Use `edit` to return to the brief or `finish` to end the rehearsal.
- Choose `missing`, then `simulate`. Try `offline` and `retry` before answering the question again. Decline or type the exact one-time choice shown. The cap and provider are fictional.
- Editing from a plan or a sensitive step returns to the brief. It cancels the outstanding request. Accepting a revised brief still requires setup if the model was missing. Each new simulation gets a new identifier, even if the text is unchanged. A blank line or end of input pauses the simulation and exits the terminal loop without a grant. Closing the process discards the draft.

### What the current tests prove

The [shared examples](../contract/creation/vectors.json) are test data. Python, Swift and Windows Core independently compare the same 22 cases. They check canonical action facts, a matching request, comprehension and a separate choice. The input is a compact JSON object with sorted keys, printable ASCII text without quotes or backslashes, version 1 and an integer USD cap in cents. A duplicate key cannot match the canonical bytes. The digest covers `aura.synthetic.v1`, a line feed and the UTF-8 bytes. The outer fixture and its decision object are trusted test inputs.

These tests exercise no live permission. A production decision still needs server ownership, expiry, one-time use, policy checks and compatibility across all answering routes. Windows results here are from the Core library in a container. Device trials and the beginner pilot remain open.

### Trying the Mac draft

1. On the welcome screen or under Chat’s More menu, open **Setup help**. It reads the last status already available in Chat. Opening the guide never tests a key. **Open Models** is a separate choice.
2. When Chat is idle, choose **Start a project brief**. Try the family scorekeeper example without personal details. Replace the answers with your own goals. The optional cost and recovery answers start blank.
3. Choose **Review impact**. The draft repeats your answers under purpose, audience, information, destination, cost and recovery. It lists checks you can try once the result exists. Clear the destination, review again and confirm it stays unknown.
4. Choose **Explore topics**. Try **Go deeper** for storage and **Short** for permissions. Switch back to storage. Its depth should still be **Go deeper**. These examples always use the fictional game, even after you change the project. **Reset all topics** restores **Teach me**. Closing the brief forgets these choices.
5. Choose **Back to summary**, then **Practice a decision**. The fictional scoreboard explains who would receive data and what a game could cost. Try answering that it stays free, then correct the answer. Try saying that understanding gave permission. You can retry or leave at any point. No answer grants permission.
6. Choose **Back to summary**, then **Edit brief** to return. Closing an edited brief or choosing **Quit Aura** asks before discarding it. Choose **Keep editing** to check that your changes survive. This preview has no build, save or send action.

The guide and editor can be evaluated separately from live setup. Their presence does not imply the server decision work or the rest of Stage 2 is complete.

#### Mac practice trial · 27 December 2026

The signed local build based on `9f803d8` with uncommitted changes had CDHash `bffef0dab860026726904c9bbccf564fc345261e`. Strict signature verification and comparison of all five bundled JSON resources passed. Later builds have different signatures.

From Chat’s More menu I opened Setup help, started the example brief, reviewed its impact and chose **Practice a decision**. Choosing the free local answer explained why that described declining. Choosing Moon League and the $2 limit opened the permission question. Answering yes explained why the decision remained open. Answering no showed the need for a separate decision. **Try again** returned to the first question. **Back to summary** showed the draft with **Teach me** selected. **Close** returned to Chat.

The exercise takes only the bundled example. Its answer buttons change a local step, and the editor only toggles the exercise’s visibility. The dollar amount and free alternative are display text. The source checks in `tests/test_creation_impact.py` cover known payment and approval entry points in both views. The Swift test drives the same transitions alongside a pending card and checks its decision and transport log. The signed UI trial covers the actual clicks separately. Neither check monitors the entire operating system.

## What comes from the conversation

Source · Aura Vault → Chats → `2026-12-26 1952 Aura we have made a lot of progress We n.md`, conversation `e9af4a84207445efbf8278442addd432`. Times below are Mountain time on December 26.

| User direction | Product consequence |
| --- | --- |
| 20:00–20:08 · Carry the lessons of Aureis forward. People lose time when they can't describe software in engineering terms. | Keep the original purpose, ask about concrete behavior and show evidence for each requirement. Keep planning, isolated work and review distinct. |
| 20:19–20:20 · Keys, third parties, custom servers and complex settings are the biggest obstacles. Ultimately people should be able to create and decide by voice. | Begin in Chat even on a fresh install. Return there automatically after a protected step. Keep advanced settings available. |
| 20:26 · A person must understand the impact of a sensitive choice. | Ask a question whose answer reveals what the person expects to happen. Get a separate decision before acting. |
| 20:30 · Give an overview, then work step by step. Analyze dense subjects from several angles. | Show a project impact summary and revisit each consequential step when it becomes actionable. |
| 20:37 · Default to learning. Let people choose depth by subject and change pace without repeating familiar lessons. | Make the Onion of Understanding part of every milestone. Let the creator steer the teaching throughout a project. |

The conversation ended with an open question about experienced users in a hurry. **Recommendation for review** — give a short expert summary and retain a final comprehension check for high-stakes actions. A familiar topic can shorten the explanation. It cannot establish consent for a new destination, cost or permission. The pilot, sequencing, labels and targets below are proposals.

## The person directs, Aura carries the how · 31 December

Source · the user's direction on December 31, from his conversation with Aura that day (Aura Vault → Chats → `2026-12-31 1041 How close are we to making this idea a r.md`). His aim: whatever someone wants to make, a game or a book or anything else, making it is easy and enjoyable, whether they want to learn how it is made or only to make it.

| Decision (the user, December 31) | Product consequence |
| --- | --- |
| Wording first, then a view of the journey in the app. | This stage changes how Aura asks and reports. The app's screens are unchanged. |
| It covers Aura's chat and Create sessions. | The same guidance is in Aura's instructions and in Trinity's, including Trinity under Claude Code. |
| Aura's own Create instructions may change. | Trinity writes a plain "What you'll get" paragraph above every plan and handoff. The block the server reads keeps its form and is introduced as the technical brief for Neo. It is still what the person approves, so she says what approving it will run or install. A request from the server is answered with what it asks for, never with a question. |
| Ask once per project: just make it, or learn as we go. | This replaces "Teach me as we go" as the starting default. The choices by subject below still apply once someone chooses to learn. |
| The same wording for work that isn't software. | For a book Aura asks about voice, shape and reader. In her own chat she writes the drafts into the Vault herself through the usual approval. In a Create session the writing goes to Neo by handoff. No new team. |
| Proof is tests plus real conversations the user judges. | `tests/test_creation_wording.py` holds each rule by its words. Two conversations in the app, a small game and a book, are run at the user's word and read by him. |

The guidance is `CREATION_GUIDANCE` in [persona.py](../src/aura/persona.py). It keeps the earlier rules of this roadmap. Approvals, costs, anything leaving the Mac and failures are told in plain words whatever the person chose. A choice about the thing being made approves nothing. A part is reported as done only once a check or a tool result shows it.

The guidance is for a project made over several turns. A single chart, email, note or file is still done directly. What is left out of talk about the project (file names, tools, steps) is never left out of a review, a verdict or anything to approve.

Since stage J the answer to the first question is kept in the project's record and shown to Aura and Trinity in every turn about that project. Where a conversation has no record and the answer is out of view, she carries on as "just make it", says so in one line and never asks twice. Keeping it across separate chats needs a small store for each project, which belongs with the journey view.

## The first project and its proof

Use a family game scorekeeper as a test case. It needs no real accounts, personal records or public hosting. It also exposes an important ambiguity in “save my scores.”

> **Creator** — Make something to keep score on game night. I always forget whose turn it is.
>
> **Aura** — Should everyone use one screen or join from their own phones?
>
> **Creator** — One laptop. We sometimes play without internet.
>
> **Aura** — When you close the game, should it remember the scores?
>
> **Creator** — Yes, until I start another game. Teach me how it remembers, but keep the design explanations short.

1. **Agree on the result.** Show an editable brief in chat. Two players share one screen, add a point, see the next player, undo a mistake and resume after closing. Ask whether starting over should erase the last game. Mark assumptions and let the creator correct them before planning.
2. **Explain the whole project.** “The finished game can run offline and keep one game on this laptop. Anyone using the same browser profile could see it. No player accounts or hosting are needed. I'll check what this computer needs to build it.” Show build-time services and costs separately from how the finished game works. A cloud build would change this summary.
3. **Resolve setup.** If the local path is ready, continue. If a model or build tool is unavailable, show the missing capability, the choices and their consequences. Let the person keep a draft without connecting. Never promise an offline build on an unsupported configuration.
4. **Plan and build.** Translate each agreed behavior into a check. Show the plan, obtain required approvals and pass bounded work through Create. Explain each proposed file change in terms of the game and preserve individual review.
5. **Let the creator try it.** In an isolated preview, give Sam a point, undo it, check whose turn it is, reload offline and restart. Verify persistence in the same supported browser profile. Show failed or untested steps next to the corresponding promise.
6. **Revise and learn.** “Actually, give us teams” updates the brief and affected checks. “How does it remember?” opens a lesson about storage using this game. Offer a local handoff with launch instructions, storage limits, how to clear data and how to reopen the project.

**Done** means the creator can reopen and use the result without the developer, point to evidence for the behaviors they requested and identify what stayed on the device. A successful build alone leaves the project awaiting user review.

## How Chat handles setup

Use a small built-in guide before the first model is available. It reads permitted local readiness facts and renders fixed choices. It must survive an empty model reply, as happened at 20:19 in the source chat. Preserve the last confirmed step and offer retry, another available route or stop. Switching to a cloud model requires fresh disclosure before sending context.

| Situation | What the creator sees and can do | Evidence before reporting success |
| --- | --- | --- |
| No usable model | Save an idea locally, choose a supported installed model or see download size, storage and network needs before installation. | Distinguish detected, installed, responding and ready for the requested task. Test with synthetic input. |
| API key needed | Explain which service needs it and why. Open a protected native field from chat, return a masked status and offer remove or replace. | Distinguish stored from accepted by the provider. A separately disclosed test uses no project content. |
| Third-party account | Show provider, account, exact access requested, duration if known and a narrower alternative. Hand off sign-in to the provider and return to the pending step. | Compare granted access with the request. Handle cancellation, expiry and excess scope. Explain local disconnect versus provider revocation. |
| Custom server | Explain where the server runs, who operates it if known, what it can receive or run and what remains unknown. Inspect the proposed configuration locally first. | Review launch, network contact and tool permissions separately. Recheck server identity and tool changes. Block unsupported configurations. |
| Existing setting | “What is connected?”, “Change model”, “Undo that change” or “Disconnect” shows current state and a proposed difference. | Read back actual state. State what undo cannot recover. Link directly to advanced controls for unsupported cases. |

Start with one supported model key in a simulated environment. Add one account connection and one constrained server configuration only after the same recovery tests pass. Keep secrets out of the composer, microphone flow, model, saved conversations, logs and examples. Pause capture during protected entry. If someone tries to paste a suspected key into Chat, intercept locally before submission and redirect to protected entry. Test detection limits and explain what to do if a key was already exposed.

## How a decision works

**Project overview.** List the purpose, what will change, affected people, where information goes, expected charges or unknowns, permanence, alternatives and outstanding decisions. Mark what is local, external, optional or blocked. Refresh the overview when the plan changes. Accepting the brief grants no execution rights.

**At each step.** Derive consequences from the actual proposed action and current policy. Show the recipient, data or file scope, permission duration, cost bounds, reversibility and the outcome of declining. Highlight changes since the last review. Give “Explain”, “Change”, “Decline” and “Stop” equal access alongside the existing decision controls. Keep Deny as the default.

| Type of action | Proposed interaction |
| --- | --- |
| Explain a concept or edit an unsent brief | Answer directly. Avoid a new quiz. |
| Routine reversible work | Show the change and recovery path. Preserve every approval already required by the Governor. |
| Sensitive data, credentials, paid use, external access, publication, deletion or new execution rights | Explain material consequences, check comprehension and request an explicit decision for that action. |
| Dense or uncertain high-stakes work | Give a comprehensive overview. For each step cover function, privacy and security, cost at expected and higher use, failure and recovery. Check each material trade-off separately. Pause if a necessary fact is missing. |
| Prohibited action or active hold | Explain the restriction and permitted alternatives. A correct answer or spoken approval cannot lift it. |

### Worked decision · testing a cloud connection

Use a simulated service with known behavior for the first rehearsal. Production wording must come from verified provider and request details.

> **Aura** — A test will send a sample sentence to the provider using your account. The provider may charge you. Your game files stay here during this test. You can skip it and keep the draft.
>
> **Aura** — Which will the provider receive in this step, the sample or your game files? Could the account be charged?
>
> **Creator** — Neither, I thought we were offline.
>
> **Aura** — The game can run offline. This connection test uses the internet and may cost money. We can stay offline and skip the test.

If the creator wants to continue, clarify the missed consequence and check again. Offer accessible choices, plain-language restatement or a concrete scenario. For the pilot, use reviewed choices with explicit expected consequences. Treat uncertain free-form answers as a request to clarify. Avoid guessing competence from vocabulary, confidence or silence. Once understood, ask separately, “Allow one connection test now?” A refusal ends that request immediately. A successful test conveys no permission to upload the project.

**Implementation rule.** The backend owns the pending action and validates the answer against its current identity, scope and disclosed consequences. Keep comprehension and authorization separate. Bind both to the specific action within its approval card. An edit, expired request, new account, changed cost, stop, hold or superseding card invalidates affected decisions. Recheck policy immediately before execution. On reconnect, reconcile pending and completed work before retrying. Never repeat a potentially charged operation whose outcome is unknown.

Record a minimal receipt with purpose, action reference, disclosure version, check outcome, decision, execution result and recovery options. Avoid retaining raw spoken answers, audio, secrets or a personal competence score. Show what happened, what remains pending and what cannot be reversed.

## Learning throughout the project

Since December 31 the starting point is one question for each project: just make it, or learn as we go (the section above). For someone who chooses to learn, offer “Teach me as we go”. “Keep it short” trims optional instruction. “Go deeper” explores examples and trade-offs. Let people say “I know permissions, teach me storage” or “Just for today, keep it short.” Apply the current explicit request first, then the project’s subject choice, then a saved preference, then the project's answer to the first question (just make it when there is none). Offer to remember a choice and let people inspect, reset or forget it. Confirm inferred changes before saving.

Use the existing Onion layers to shape questions. For the scorekeeper, the Core Loop asks what happens after a reload. The Inference Filter asks whether that test proves another device can see the scores. Value Alignment asks who should be able to see them. Let people follow an interest without changing their Onion layer or proving mastery. Show a short optional recap after a successful step. Keep lessons out of an active stop or recovery sequence.

Keep subject preferences local by default. Preserve the existing audience rules for Onion data. Never pass private notes, coaching history or comprehension answers to an engine as extra project context. If personalization is unavailable, provide the same essential disclosures and allow a one-turn depth choice.

## Delivery sequence

Each row ends in a demonstration. Start the next dependent row only when its prerequisites have evidence. Learning and accessibility are part of the first prototype.

| Stage | Depends on | Work and exit evidence |
| --- | --- | --- |
| 0 · Rehearse the conversation | None | Compare today's setup with a scripted Chat prototype in a synthetic Vault. Rehearse ready, missing model, mistaken consent, decline and interrupted reply. Record where users need help and revise the wording. |
| 1 · Shared decisions | 0 | Define action facts, summary, subject preferences, comprehension state and receipts. Add contract examples for allow, decline, partial decisions, changed scope, stale replies and recovery. Prove every supported answering route enforces the same rule. Older clients must fail closed for unsupported decisions. |
| 2 · First-run Mac chat | 1 | Deliver the model-independent guide, editable brief, topic controls and one protected key flow. Test offline, invalid key, cancelled entry, provider failure and restart. A user can reach a verified model or preserve a draft without leaving Chat to hunt for settings. |
| W · The director's wording | None | Aura and Trinity ask about what the thing should do, offer one choice at a time with a default, and report what now works. Exit evidence: the wording tests, Aura's review of her changed instructions, and two real conversations (a game and a book) the user has read. Independent of stages 1 to 3. |
| J · The journey view | W | Shipped 31 December 2026 on the Mac. Aura keeps a record of each project (its name, the just-make-it or learn answer, what is decided, what works now with what shows it, and the decision waiting), across chats and Create sessions, and a panel beside the chat shows it. Aura writes it with `keep_journey`; Trinity with a note the server reads from her reply; only the server writes "Works", for a shipped cycle whose whole-goal check passed. Exit evidence: the tests, two code reviews and a security review, and Aura's review of the design and of the build. Still open: a real project followed in the app. Not in it: editing from the panel, a list of projects, forgetting a project, Windows. It did not wait for stage 3: a Create session plans, builds and ships today. |
| 3 · First usable creation | 2 | Connect brief, impact overview, plan, isolated implementation, per-file review, preview and handoff. Run the scorekeeper scenario and one revision. Demonstrate a failed check, a hold and recovery without losing the last good version. This is the proposed first release. |
| 4 · More connections | 2 and the relevant provider reviews | Add one browser sign-in, then one custom server. Demonstrate least access, revoke, expired access, changed tools, partial setup cleanup and return to the same project. Repeat stage 3 with each optional service declined. |
| 5 · Spoken control on Mac | 3 and packaged dictation evidence | Begin with editable dictation, spoken summaries, repeat, pause and decline. Trial explicit Allow for a narrowly scoped reversible action only after the voice tests below. Keep sensitive approvals on trusted controls pending a separate decision. |
| 6 · Broader creation | 3 plus evidence for each target | Repeat with a desktop utility, a phone app and a game with graphics. Define device tests, packaging, signing, distribution costs and rollback for each. Review publication separately. Use a bounded Aureis change later to test work in an existing codebase. |

**Windows can advance alongside this sequence.** Test shared fixtures in Aura.Core from stage 1. Follow the Windows plan for real PC startup, owner checks, Credential Manager, recovery and core chat before enabling connected setup. Use plain text and accessible cards first. Track Onion, Create, local models and speech as later Windows capabilities with separate PC demonstrations. Record unsupported features plainly. A working Windows build is a starting point for testing, with parity to be demonstrated feature by feature.

### Voice needs its own evidence

Keep dictation, spoken replies and decision listening separate. Read back the exact pending action without secrets. Open a short, explicit listening window for that action, visibly and audibly indicate it and close it on timeout, interruption or a changed card. Never interpret words in a project description as commands. Provide keyboard and screen-reader alternatives, a transcript correction path and immediate Stop. Explain any work that already completed.

Test “don't allow”, background conversation, another speaker, recorded audio, Aura hearing its own reply, overlapping speech, similar names, low confidence, lost microphone, delayed transcripts and a second card arriving mid-answer. Ambiguity leaves work unapproved. A transcript alone cannot establish who spoke. Until owner verification and false approvals have been evaluated for each risk class, keep the trusted confirmation fallback. The long-term goal remains voice-led creation wherever the platform and provider permit it.

## Engineering boundaries and verification

| Existing anchor | Proposed change and regression check |
| --- | --- |
| [Intent resolution](resolve-why.md) and [Create team](neo-team.md) | Preserve the user’s wording and map each constraint to a check. Keep Resolve Why’s current configuration explicit. Trinity plans and reviews, isolated Developer work stays inside the Neo boundary, and the human reviews files. Trace each revision through the result. |
| [Server](../src/aura/server.py), [approval examples](../contract/v1/approval-card.json) and [containment](security-containment-plan.md) | Extend the current approval contract with compatibility tests. Keep approval IDs, action counts, capability floors, egress rules, holds, lineage and audit. Test terminal, remote and older clients against the same pending request. No alternate approval route through chat. |
| [Secrets](../src/aura/secrets.py), [connections](../src/aura/connections/) and [Windows design](windows-design.md) | Reuse named credentials, provider sign-in and platform stores. Check synthetic markers across persisted output and outbound payloads. Confirm no external request occurs before its required authorization. |
| [Onion](../src/aura/onion.py) and [local coaching](../src/aura/onion_flow.py) | Test mixed topic choices, forget, local versus cloud audiences and unchanged high-stakes checks in every mode. |
| [Mac Chat](../app/Sources/AuraUI/ChatView.swift), [dictation acceptance](specs/dictation-acceptance.md) and [Windows Core](../windows/Aura.Core/) | Render the same decision facts in every supported modality. Verify keyboard navigation, focus after returning from protected entry, large text, accessible reading order and real device behavior. |

During implementation, start with the existing regression suites below. Add scenario tests with each stage and run the repository verification workflow before shipping. These baseline commands cannot establish usability or voice safety.

```sh
uv run pytest -q tests/test_contract.py tests/test_neo_plan_approval.py tests/test_secrets_backend.py tests/test_onion.py tests/test_onion_flow.py
swift test --package-path app --filter 'ApprovalTextTests|DictationTests|OnionJournalTests'
scripts/verify-windows-core.sh
scripts/verify-windows-real-server.sh
```

### Proposed pilot scorecard

Use the [game night rehearsal and blank worksheet](creation-pilot.md) for an internal walkthrough first. The [proposed lifecycle](../tests/test_creation_lifecycle.py) models expiry, interruption, replacement, decline and one-time use with synthetic inputs. Real terminal and synchronous chat answers now carry the displayed card ID through the [local answer path](creation-approval-routes.md). That change does not add the proposed expiry policy to live cards.

Recruit five people with little setup experience and two experienced creators for an initial usability round. Use fictional data and simulated charges. Compare the same tasks with today's interface, alternating which version participants try first. Report counts and observations for the whole pilot group only; do not break results down by experience, platform or any other subgroup. Treat this as a way to find problems, with larger testing needed before broad rollout.

- **Independence** — A participant reaches a working preview and reopens it without coaching or searching Settings. Count all seven participants as one total, and track requests for help. No target is set: with seven people the pilot's reporting rules can show only a 4 to 3 result, so a target such as "most succeed" could never be shown as met.
- **Understanding** — Each participant who proceeds can name the recipient, data, possible cost and effect of declining in their own words. Record misunderstandings before and after clarification. A deliberate refusal is a successful decision.
- **Control** — Every tested decline, stale answer, unsupported client and hold prevents the affected action. Any unauthorized execution, secret exposure or duplicate charge stops rollout of that path.
- **Quality** — Every accepted requirement has a passing check and a creator-visible demonstration. List unresolved failures explicitly. Confirm the creator can request a change and recover the previous version.
- **Learning** — A participant can suppress a familiar lesson and deepen another subject without changing permissions. Ask each participant to explain one concept they chose to explore. Track unwanted repetition. Count all seven participants as one total.
- **Recovery** — Interrupt each external step and restart. Account for every attempted effect. Preserve the brief, disclose unknown outcomes and request fresh decisions when necessary.

Enable new setup, creation and spoken controls independently. If a path fails, disable it, preserve the project and receipts, and return to existing controls with the same enforcement. Never downgrade an unresolved sensitive request to a simpler approval.

## First work session

1. **Product and design** — Write two short scripts for the same scorekeeper request. One machine is ready. The other has no model and offers a simulated paid connection. Include the wrong answer, a refusal, a topic change and an empty reply.
2. **Backend and client engineers** — Walk both scripts against existing readiness, secret, approval and Create paths. Mark each step available, missing or blocked on each platform. Identify every place that can answer a pending card.
3. **Review with Aura and the creator** — Compare the two transcripts and one annotated impact summary. Decide whether the expert check is sufficient, whether the proposed project represents the right quality bar and which provider to simulate first.

The first session is complete when a reviewer can follow both paths, point to exactly when information would leave the device and see what useful work survives a refusal. That evidence is enough to scope the first implementation tickets. Live credentials, real charges, deployment and changes to Aureis stay outside this rehearsal.
