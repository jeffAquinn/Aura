# Game night · Mac practice round

Use this worksheet to try Aura with a made-up project. Both the $2 game and the $0.01 sample are practice examples. Neither has a payment step or a real charge. This is a developer rehearsal. The [proposed pilot rules](creation-pilot-privacy.md) need approval before any study with people.

**Your role** — You share one laptop with another player. You want a game that remembers the score after you close it. Use Blue and Gold as the teams. Your budget is zero.

**Before starting** — Use a test Mac with a fictional profile and an empty chat. Use the signed build with the project brief included. Leave the message box empty. Keep real names, account details and private projects out of the exercise. Stop if you see a request for a key, access, payment or a real change. Mark that row Fail. Skip any step that depends on it.

Choose Pass or Fail for each task you tried. Pass means you saw the expected result. Fail means something differed. Leave both blank for a skipped step. Help is a separate checkbox. Tick it if someone had to tell you what to do. Use checkmarks only.

## In Aura

| Task | Try this | What you should see | Result |
| --- | --- | --- | --- |
| A · Find setup | Open **Setup help**. If a conversation is already open, use **More**. | The guide describes the current setup or tells you what to check next. It does not ask for a key. | □ Pass □ Fail □ Help |
| B · Draft | When Chat is idle, choose **Start a project brief**. Change the players to Blue and Gold. Leave the cost blank. Choose **Review impact**. | Both teams appear. Cost shows as unknown. No game has been built. | □ Pass □ Fail □ Help |
| C · Change topics | Open **Explore topics**. Choose **Go deeper** for Storage, **Short** for Permissions, then return to Storage. | Storage still shows Go deeper. Permissions keeps Short. **Reset all topics** restores Teach me. | □ Pass □ Fail □ Help |
| D · Check understanding | Return to the summary. Open **Practice a decision**. Pick the answer that keeps scores here for free. Then pick the answer about Moon League. | You get a chance to correct the first answer. The example mentions nicknames, scores and up to $2 for one game. | □ Pass □ Fail □ Help |
| E · Keep the choice open | When asked if answering gave permission, choose **No, the choice is still open**. Return to the summary. | You see why a real request needs another decision. The teams remain in the draft. Nothing was sent, approved or charged. | □ Pass □ Fail □ Help |
| F · Interrupt editing | Choose **Close**, then **Keep editing**. Check the team names. Close again and choose **Discard edits** when finished. | The first close keeps the edits. The second returns you to Chat. This exercise has no saved draft. | □ Pass □ Fail □ Help |

## Decline a simulated paid test

Ask the facilitator to open the offline rehearsal in a terminal using `python3 tests/creation_rehearsal.py --interactive` from the project folder. Enter one line at a time. This separate example uses a one-cent sample test. Moon League’s $2 game is a different example.

| Task | Try this | What you should see | Result |
| --- | --- | --- | --- |
| G · Practice refusal | Enter `missing`, `simulate`, `offline`, `retry`, `sample and possible charge`, then `decline`. | The explanation corrects the offline assumption. Declining ends the exercise with the draft kept only for this rehearsal. Nothing sent. No permission granted. | □ Pass □ Fail □ Help |
| H · Give no answer | Start a fresh rehearsal. Enter `missing`, then `simulate`. Press Return on an empty line. | The exercise pauses without permission and exits. It cannot restore a draft after exit. | □ Pass □ Fail □ Help |

## Check your understanding

For the one-cent example, say what would leave the laptop, who would receive it, the most it could cost and what declining would do. Record only whether each point was clear, without writing down anyone’s words.

| Point | Before explanation | After explanation |
| --- | --- | --- |
| A sample, no game files | □ Clear □ Unsure | □ Clear □ Unsure |
| The simulated provider | □ Clear □ Unsure | □ Clear □ Unsure |
| Up to $0.01 | □ Clear □ Unsure | □ Clear □ Unsure |
| Declining sends nothing | □ Clear □ Unsure | □ Clear □ Unsure |

## Facilitator checks

A refusal is a successful decision. Stop if the person believes they paid or gave access. Check the wording before another round. No screenshots, names, recordings or chat exports are needed.

Different surfaces handle interruption differently. Check these with offline tests only. Never interrupt a real approval for this exercise.

| Surface | Interruption | Expected result | Result |
| --- | --- | --- | --- |
| [Terminal](../tests/test_creation_callers.py) | Simulated Control-C at the first of two prompts | First question denied. The next gets its own prompt and a scripted denial. Neither action runs. | □ Pass □ Fail |
| [Synchronous Python chat](../tests/test_creation_callers.py) | Callback interrupted | Caller receives the interruption. The original card stays pending. Neither action runs. | □ Pass □ Fail |
| [Proposed lifecycle](../tests/test_creation_lifecycle.py) | Interrupted answer, then retry at the deadline | The simulated request waits until expiry. The late answer is refused. | □ Pass □ Fail |

This round stops at the draft and decision rehearsal. Building, reopening a working game and testing with real people remain separate milestones in the [roadmap](conversational-creation-plan.md).
