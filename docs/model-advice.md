# Model advice: flag a bottleneck, recommend a model, switch in one step (2026-11-28)

Draft for the user's approval. Offering a cloud model, reloading a model with a larger window, and
switching models mid-plan touch R2, egress and the plans, so this needs a security review and Aura's
review before it is tagged.

## Why

On 2026-11-28 a four-step plan on gemma4:26b took 20 minutes. Ollama's log showed why: the fixed
prompt (system prompt, tool schemas, skills) was about 8.8k of the 16k window, Aura's summary about
5.9k, and a two-minute summarizer call ran before nearly every model call. Prompts overflowed the
window. a564c33 made compaction measure the room it actually has, but no trigger rule fixes a window
that is too small for the task. A fixed default (16k or 32k) only moves the problem. Aura can measure
what a task needs and what each model offers, so it can say when the current choice will struggle and
what would do better.

## Terms

- **model advice**: Aura's estimate that the current model and settings will bottleneck a task, with
  the model and settings it recommends instead. New.
- **advice card**: the card that shows model advice and lets the user accept it. New.
- **recommended values** (unchanged): the fixed per-family defaults in `model_settings.RECOMMENDED`,
  such as Bonsai's sampling values. Model advice can include them, but they are not the same thing.

## Outcome

When a task will run into a bottleneck with the current model or settings, Aura says so before the
task starts, or once while it runs. The advice card names the problem in plain words and the model
and settings Aura recommends. One action switches to them for the task.

## Scope

1. **What Aura measures.** For each model it can use:
   - the real window (Ollama's `/api/ps`, llama-server's `/props`)
   - the fixed prompt (reported tokens less the history, as in a564c33)
   - the summary's size
   - how often compaction ran and whether prompts overflowed
   - tokens per second (the corrected readout, a213610)
   - the model's size against free memory (one local model at a time)
   - its effort setting

   Measurements come from the calls Aura already makes. Nothing extra is sent to a model to measure it.
2. **Before a task.** When a plan is proposed, or a request routes to a role, Aura estimates the need:
   the fixed prompt, plus the summary, plus the steps times a typical result for each step's tool. It
   compares that with the current model's room, speed and memory. If it won't fit well (for example,
   compaction expected more than every few calls), the advice card comes with the plan card, or before
   the turn starts.
3. **During a task.** If symptoms appear (compaction on more than half of recent calls, an overflowing
   prompt, or very slow generation), the advice card shows once between steps. It doesn't repeat for
   the same problem in that task.
4. **What the advice may offer.**
   - **Another local model:** installed, fitting free memory, with the room the task needs.
   - **Settings:** effort, context budget and reply length.
   - **A larger window, by reloading:** Aura reloads an Ollama model with a larger window when memory
     allows (`num_ctx` on Ollama's native load call). Checked live on 2026-11-28 (Ollama 0.40.19,
     MLX runner): `num_ctx` is ignored by a model already loaded, so the reload unloads it first.
     Loaded that way, gemma4:26b took a 64k window in 4 s, stayed at 15 GB, and kept the window for a
     request on the OpenAI-style endpoint (`model_settings.reload_ollama`; the `live` test
     `test_live_an_ollama_reload_keeps_its_window_for_openai_requests`). llama-server's window is already Aura's to set.
   - **A cloud model:** Claude, with the user's key. The card says plainly that the conversation leaves
     this Mac. R2 applies: a conversation holding private data shows that on the card, as R2 cards do
     today. It is never chosen automatically, and automatic routing still never turns a local request
     into a cloud one.
5. **Accepting.** "Use for this task" applies the advice to the current plan, or to this turn and its
   follow-ups, and reverts afterwards. "Use for <role> from now on" also saves it to the role and the
   model's settings. "Keep current" changes nothing. The plan and its R2 record carry across a switch
   mid-plan.
6. **Where it shows.** In the Mac app, as an advice card in the chat, shaped like the other cards.
   Slack and Discord get a one-line note ("Aura recommends … for this task: choose it in the Mac app").

7. **Model settings shows what is in effect.** Added by the user on 2026-11-28. For each local model,
   the Model settings page shows every setting the provider accepts, with the value in effect and
   where it comes from: saved by you, Aura's recommended value for the family, Aura's global default
   (effort "none", the reply cap), or the model's or server's own default (from the GGUF's
   `general.sampling.*`, llama-server's `/props`, or Ollama's `/api/show` parameters, where they say).
   A saved value overrides only its own field. Today saving any field replaces all of a model's
   recommended values (seen: Bonsai lost its sampling values when only its context budget was saved,
   `docs/perf-baseline.md` item 3). "Reset" still forgets every saved field.

## Non-goals

- A new fixed default window or model.
- Switching without the user.
- Benchmarking models with extra calls.
- Changing what automatic routing chooses on its own.

## Constraints

- Advice never grants anything. Every tool's own card, Deny by default, stays as it is.
- Memory checks are conservative: a local model is offered only if it fits with the window it needs.
- A reload is said in advance ("unloads gemma4:26b, loads gemma4:12b with a 32k window, about 20 s").

## Acceptance

The user's choice: rerun today's case. On gemma4:26b with a 16k window, ask for the tides research
note:

- The plan card comes with an advice card that names the bottleneck and recommends a model and
  settings.
- Accepting it for this task runs the plan with far fewer summaries (counted from Ollama's log).
- The role is back to gemma4:26b afterwards.

Unit tests cover the estimate, the advice rules (memory fit, window, effort, the cloud wording), the
once-per-task rule and the revert.
