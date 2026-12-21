# Evals for the crew's skills

Step 6 of the skills audit (R12). Each of the crew's skills that has a Claude Code port has three cases in `<skill>/evals.json`:

| Case | The task | Passes when |
|---|---|---|
| should trigger | one the skill is for | the Skill tool is called for it |
| should not trigger | a near miss that belongs to another skill | it isn't called |
| outcome | one whose result can be checked | it is called, and the answer matches the set's patterns |

`uv run python scripts/skill-evals.py --check` validates the sets offline, and `verify.sh` runs the same checks through `tests/test_skill_evals.py`. `--run` is the live run: a new headless Claude Code for each case, on the crew's model, in an empty scratch folder that holds the 13 ports and the case's own files. It costs money and needs the user's go-ahead. Its results are not ticket evidence.

A case can read its scratch folder and nothing else on the Mac: its tools are Skill, Read, Glob and Grep, and reads are granted inside that folder only. It can't write or run anything. Grading is mechanical. No model judges another.

## Results, 20 December 2026

39 of 39 passed on `claude-opus-5-5`, one run a case. Each skill's `report.md` has its three results.

- All 13 skills were used on the task they are for, and left alone on the near miss. In 12 of the 13 near misses the model called the neighbouring skill the task belonged to. The other was a one-line typo fix, where it called none.
- The first full run scored 37. Both failures were faults in the sets, not in the skills: one pattern didn't allow for bold labels (`**Kind:** command`), and one required the port's own wording where the model asked the same question in other words. Both patterns were corrected and those two skills run again.
- A code review then found three patterns that were too loose the other way: a wrong verdict written with bold labels would have passed. Those were tightened and their skills run again. An outcome case is now graded on everything the run said, not only its last message.
- The whole exercise cost $5.87: $3.89 for the first run, $1.57 for running six skills again after a pattern or the runner changed, and $0.41 for five trial runs while the runner was built.

## What these results don't show

- **A rate.** Each case ran once. A pass says the port can work, not how often it does.
- **How the crew meets its skills.** A crew member's own skills are preloaded when Neo delegates to it, so it seldom has to choose one. These cases set the harder task: picking the right port out of 13 from its description.
- **Agreement with real use.** The Neo logs hold one use of a crew skill and one preload, both `diff_scope_review` on 20 December. There is nothing yet to compare the other 12 with.
- **`pdf_text`.** It has no Claude Code port, so it has no cases.
- **Whether a pattern is strict enough.** A pattern that is too loose passes a poor answer, and one that is too strict fails a good one. Both happened here and are noted above. Read a set's `expect` and `reject` before trusting its outcome case.
