# Performance baseline: where the time goes (2026-11-28)

The user asked for a baseline to measure slowdowns against. Two runs on 2026-11-28, measured from the
model servers' own logs with `scripts/perf_report.py`. Rerun that script after each fix and compare.

    uv run python scripts/perf_report.py llama                          # llama-server (Bonsai)
    uv run python scripts/perf_report.py ollama --since 17:19 --until 17:40

## The runs

| | Run A: tides plan | Run B: Aura's review of `docs/duplicates.md` |
|---|---|---|
| Model | gemma4:26b (Ollama), effort high | Ternary-Bonsai-2.5-27B-Q2_0 (llama-server) |
| Window | 16,384 (Ollama's) | context budget 32,768 (saved by the user) |
| Code | b4e5b36 (before a564c33) | b4e5b36 (before a564c33) |
| Wall time | 20.4 min for a 4-step plan (baseline plan `p-4e8d10d0`: 15.2) | four turns, 0 characters shown: stopped at 41 min, abandoned at 59 min, stopped at 5 min, one still running at 22 min |
| Model requests | 19 in 19.0 min | 78 in 168 min: reading prompts 51 min, generating 117 min |

## What the time went on

1. **Memory summaries.** In run A, every agent call (about 16k tokens, 8 to 31 s) followed a
   summarizer call (about 3k tokens, 90 to 130 s). In run B, the summarizer replies are the long
   generations: 3,500 to 8,192 tokens at about 12.5 tokens/s, so 5 to 11 minutes each. Three of them
   stopped at the 8,192-token reply cap, which means those summaries were cut off, and facts may have
   been lost (36 minutes in all).
   - Cause, fixed in part: the trigger measured the whole prompt, about 8.8k of which is fixed
     (a564c33).
   - Still open: Aura's lossless summary keeps growing (about 5.9k tokens in run A). On a slow model
     it costs minutes to write and can run past the reply cap.
2. **Cold prompts.** In run B, 48 of 78 requests read their whole prompt again (13k to 18k tokens,
   65 to 95 s at about 210 tokens/s). llama-server has one slot, so each summarizer request evicts
   the agent's cached prompt, and the next agent call starts cold. A compaction also changes the
   prompt's start by design.
3. **Bonsai without its recommended values.** The user saved a context budget for Bonsai, and saving
   any setting replaces the recommended values (`ModelSettingsStore.get`). So Bonsai was sent no
   sampling values (`max_tokens` 8192 and `reasoning_effort` none only) and ran on its file's
   thinking-mode defaults: temperature 1.0, top_p 0.95, min_p 0.05. On 2026-11-27 the recommended
   values measured 30% faster at the same accuracy. The Model settings page doesn't show what is in
   effect, so nothing showed this.
4. **Large inputs.** Run B's turn held an 18k-character pasted message and `read_file` results of
   22.7k and 13.2k characters: contexts of 17k to 23k tokens. Run A's searches returned about 5.6k
   characters each after b4e5b36, up from about 0.9k.
5. **Wasted cards and calls.** A `run_python` card for a "think" step. A refused write, then its retry
   (F3).
6. **Unknown.** Run B's turns showed 0 characters across 22 tool calls. Why the reply never reached
   the user isn't diagnosed yet.

## What changes them

| Item | Change | Where |
|---|---|---|
| 1 | Room-based compaction trigger | a564c33 (done) |
| 1, 2 | Model advice: a window and settings that fit the task | `docs/model-advice.md` |
| 1 | A bounded summary (cap its size; summarize at low effort) | to specify |
| 3 | Saved settings override recommended values one field at a time, and the page shows each value in effect and where it comes from | `docs/model-advice.md`, item 7 |
| 4 | Smaller default search results; large reads in parts | to measure |
| 5 | F3 in `plans-check-findings.md` | waits for Aura |
| 6 | Diagnose with `diagnosing-bugs` | to do |

## Live checks, 2026-12-06 (automatic context budgets and the Creative Process)

`uv run pytest -q -m live tests/test_live_context.py -s`, on oMLX with `Mellum2.1-12B-A2.5B-Thinking-6bit` already loaded (24 GB Mac), a scratch vault and data folder.

**One scripted conversation at two windows** (14 turns of about 450 tokens each, with three planted facts and one correction, then one recall question):

| | 16,384 window | 32,768 window |
|---|---|---|
| Compactions | 2 (turns 9 and 14) | 0 |
| Median turn | 0.8 s | 0.8 s |
| Slowest turn | 6.0 s (a compaction) | 4.4 s (the recall question) |
| Whole run | 23 s | 16 s |
| Largest prompt, as oMLX counted it | 7,217 tokens | 9,548 tokens |
| Tool results cut, requests refused | 0, 0 | 0, 0 |
| Messages in the transcript | 30 of 30 | 30 of 30 |
| Recalled: code now 7320, was 7319, Ines Okafor, hull 4471 | all four | all four |

- The small window compacted earlier, as it should, and a compaction cost about 4 to 5 seconds.
- Both answers named the corrected code and the one it replaced, after two compactions in the small run.
- A turn without compaction took under a second at either window: oMLX reuses the prompt it has already read.
- The run found one bug, fixed the same day: a number set for the backend (`AURA_OMLX_CONTEXT_TOKENS`) didn't cap a model's recommended budget.

**The Creative Process** (same model, automatic budget of 131,072): "Read tides.md and moon.md from my vault, then write a short note at Knowledge/tides-and-moon.md that explains how the moon causes tides."

- The local planner proposed the path in 8 seconds: 4 steps and 3 goal criteria, no gaps.
- It arrived on the plan card. The plan card and the write's own card were each answered.
- Every check ran: three steps proved by code, the think step done without proof. The plan ended complete, 3 of 3 criteria, in 32 seconds, over 10 model calls at about 53 tokens a second.
- This ran through Aura's agent in a test process, not the ChatView window.
