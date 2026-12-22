# Per-model settings

Status: **implemented and verified in the working tree; terminal settings sweep refreshed on 2026-12-02.**

## 1. Why

Aura applies a model family's recommended sampling settings by default. A saved model-specific
value overrides only that field; clearing the override returns to the recommendation.

Measured on this Mac (2026-11-27), with Ternary Bonsai 2.5 27B served by llama-server:
- The GGUF carries its own defaults (`general.sampling.*`): temperature 1.0, top_p 0.95, top_k 20, min_p 0.05. These are thinking-mode values.
- Aura sends `reasoning_effort: "none"`, and Bonsai then doesn't think at all (zero reasoning tokens).
- So Bonsai's non-thinking turns run at thinking-mode temperatures.

The context budget is local-model policy only. Cloud providers own their context window and Aura does
not apply `AURA_CONTEXT_TOKENS`, a saved `context_budget`, local compaction, or local filesystem
evidence limits to them.

## 2. Outcome

In Settings → **Models** → **Model settings**, you pick any model Aura knows and set its settings. Aura sends them on every call to that model: Mac turns, the chat box's one-turn pick, and Slack turns. A blank field means "don't send it", so the server's or the model's own default applies.

## 3. Settings, by provider

A field a provider doesn't accept is hidden for that provider.

| Setting | llama.cpp | Ollama | oMLX | Anthropic |
|---|---|---|---|---|
| temperature, top_p, presence_penalty | yes | yes | yes | no: current Claude models reject them with a 400 |
| top_k, min_p, repeat_penalty | yes | only if its OpenAI endpoint passes them through | yes, through `extra_body` | no |
| Thinking / effort | `reasoning_effort` none, low, medium or high | `reasoning_effort` | `reasoning_effort` | `output_config.effort`, low to max |
| Context budget (Aura's local-model compaction limit) | yes, checked against llama-server's `/props` `n_ctx` | yes, checked against `/api/ps` `context_length` | yes, bounded by the configured server profile and live memory guard | no: Anthropic owns the cloud context window |
| Reply length (`max_reply_tokens`) | `max_tokens` on the request | `max_tokens` on its OpenAI endpoint | `max_tokens` on the request | `max_tokens` (required by the API) |

The Anthropic column follows the `claude-api` reference. Fable 5.x, Opus 5.5, 5, 4.8 and 4.7, and Sonnet 5 reject `temperature`, `top_p` and `top_k`. Sonnet 5.5 and Haiku 5.5 reject any non-default value. API version `2026-10-21` rejects them on every model. Thinking can't be turned off on Opus 5.5: effort is its only control, and its default is `medium`.

## 4. Rules

- **Settings belong to a model, not a role.** They're keyed by provider plus model name and stored in `model_settings.json`, next to `model_routing.json`. Two roles that use the same model share its settings. The file holds no secrets and never a credential.
- **Values are range-checked:**
  - temperature 0 to 2
  - top_p and min_p 0 to 1
  - top_k 1 to 200
  - presence_penalty -2 to 2
  - repeat_penalty 0.5 to 2 (sent to oMLX as `repetition_penalty`, the name it reads; until 2026-12-18 it had no effect there)
  - context budget at least 4,096
  - reply length 1,024 to 32,768 tokens, and for a local model at most half its context budget (a longer value is capped at that, with the same warning as the context check)
- **No setting means the defaults:** the model's recommended values if it has any (§5, §5a); otherwise the global `reasoning_effort=none`, an automatic context budget (§4a), an automatic reply length (§4b), and no sampling values sent.
- **Reply length is an override:** a model's `max_reply_tokens` replaces the global `AURA_MAX_REPLY_TOKENS` for that model only. `build_model` applies it, as it applies the global value today; nothing else in a turn changes.
- **HOL:** a HOL session's own effort choice still wins over the model's setting.
- **Context check:** Aura's context budget is a compaction limit. The server's context window is what Ollama or llama-server allocates, which Aura can't set. If the budget is larger than the window, Settings warns, and Aura uses the smaller of the two, so the server never drops or refuses part of a conversation.

## 4a. Automatic context budget (2026-12-06)

`AURA_CONTEXT_TOKENS` defaults to `auto`. For an Ollama model, Aura takes the first of these as the window:

1. the window Ollama reports for the loaded model (`/api/ps`, the CONTEXT column of `ollama ps`);
2. the window last seen for the same model, quantization, backend and device, kept in `context_profiles.json` in Aura's data folder (sizes only);
3. the number in `AURA_CONTEXT_TOKENS`, if one is set;
4. 8,192 tokens. This fallback is small on purpose: a guess that is too small compacts early, and one that is too large lets Ollama drop the oldest messages without saying so.

- A number in `AURA_CONTEXT_TOKENS`, or a model's saved context budget, is a cap. Aura never uses more than it, and uses less when Ollama allocates less.
- The budget is worked out again when the model changes and at the start of each turn, so it follows a reload with another window.
- Model settings shows the budget in effect for the answering model and where it came from: the server's window, the remembered one, your limit, or the fallback.
- **oMLX** (`AURA_OMLX_CONTEXT_TOKENS`, default `auto`): the budget is never more than the model's own maximum as oMLX reports it (`max_model_len` in `/v1/models`, which also reflects a per-model limit set in oMLX). A value measured for the model (saved in Model settings, or recommended in §5a and §5b) is a cap, and is trusted over any estimate. A model with no such value is also held to what fits in memory beside its weights: the KV-cache memory one token takes is worked out from the model's `config.json` (layers, KV heads, head size, and the KV-cache bits set in oMLX), against oMLX's own memory ceiling. oMLX's guard still decides each request.
- **llama.cpp** (`AURA_LLAMACPP_CONTEXT_TOKENS`, default `auto`): Aura starts llama-server itself, so it picks the window and budgets for the same number. A measured or saved value is used as it is. Otherwise the window is the model's trained context length from its GGUF header, held to what fits in this Mac's memory beside the file with the q8_0 KV cache.
- **MLX-LM** reports no window: it uses the configured number or the fallback.

## 4b. Reply length and the request check (2026-12-06)

Nothing about a local model's sizes is fixed, because models and runtimes differ too much for one number.

- **Reply length.** `AURA_MAX_REPLY_TOKENS` defaults to `auto`: a local model's reply may be a quarter of its window. A number, or a model's saved reply length, is a cap, and a local reply is never more than half the window. It is also held to ten minutes of writing at the model's measured speed (§4e). A cloud model's default stays 8,192.
- **The request check.** Before each local model call, Aura sizes the request: its own prompt, the tool schemas, the messages, and room for a reply of at least 1/16 of the window. The estimate is padded by 15% until the server reports a real count, and corrected from then on.
  - If it doesn't fit, the largest tool results are shortened in the copy that is sent, each with a marker that says how much was left out. The conversation keeps them whole.
  - If it still doesn't fit, the model isn't called. Aura says so, with the two sizes, and records `context_request_refused`.
  - A window Aura only guessed (the fallback) never cuts or refuses anything. Aura asks the runtime again, and checks from the moment it answers.
- Entries for the Observer (`context_request_cut`, `context_request_refused`) hold sizes only, never text.
- `AURA_FIT_REQUESTS=off` turns the check off.

**An empty reply (2026-12-18).** A local model sometimes answers with nothing: no words and no tool call. Gemma 4 12B on oMLX did so in about four of ten calls while a plan ran, writing empty thoughts until its reply cap. Aura asks again, up to four times in all, before any tool runs, and shows each retry in the status line. It doesn't start a retry once 60 seconds have passed, or when oMLX is near its memory ceiling. On oMLX the loop is cut off after two empty thoughts, and a retry adds a repetition penalty of 1.1 unless you set your own in Model settings. A retry also ends with one line from Aura saying the last reply was empty; that line isn't kept in the conversation. If every try is empty, Aura says so and the plan stays open. The Observer records `model_reply_empty` with the number of empty replies, never text.

## 4c. The transcript is not the model's context (2026-12-06)

When a conversation outgrows the budget, Aura replaces its oldest messages in the model's context with a summary. Before that, the transcript was read from the same context, so those turns also left ChatView after a restart, and left the saved chat in `Chats/`.

- What the user saw of each removed message (their own messages and Aura's replies, never tool calls or summaries) is now stored first, by conversation, in `state.sqlite` (`transcripts.py`). Secrets are masked as in saved chats.
- `GET /v1/conversation` and the saved chat are the stored messages followed by the ones still in context.
- If storing fails, nothing is compacted.
- New Chat, and deleting the open chat, remove the stored messages.
- Aura can search those stored turns: `search_archived_chats` also covers the earlier part of the conversation being held, with a plain word match, capped, framed as reference material. It is refused to Create like the archive.

## 4d. Compaction's own bounds (2026-12-06)

- **When it runs.** With the request check on, the trigger is worked out, not a fixed 60% of the window: the history is compacted when it would crowd out the reply and the summary (`room - reply reserve - summary cap`, where the room is the window less Aura's fixed prompt as the request check last sized it), and never before a third of the room is used. It is then halved.
- **What one summary call reads.** At most half the window (a single tool-call group larger than that has its largest results shortened for the summarizer). A longer stretch isn't trimmed, because trimming drops the oldest messages, which is where the earlier summary and its facts are. Instead, one pass folds away only as much as the cap allows, oldest first, and the rest goes at the next pass.
- **What it writes.** At most 15% of the window and never more than 2,048 tokens, sent as that call's own reply cap. A model with its own reply length set (a thinking model, whose reasoning counts against the cap) keeps that length for the summary call.
- **If the summary fails** (a model error, a timeout, an empty reply), it runs once more on a shorter prompt and the older half of that stretch. If that fails too, nothing is compacted, `context_summary_failed` is recorded with sizes only, and the request check still fits the call to the window. The summarizer isn't asked again until the history has grown by a tenth. Stop during a summary ends the turn; it isn't a failed summary.
- **Corrections.** The summary keeps a corrected fact with what it replaced, for example "the code is 7320 (corrected from 7319)", and carries that note forward.

## 4e. Measurements, pressure and reply time (2026-12-06)

- **One entry per turn, `context_turn`,** holds what the turn cost in context: the window and where it came from, the number of model calls, the largest prompt, the reply cap, tool results cut, compactions and the summary's size, seconds spent on prompts and in total, and the model's measured speed. Sizes and times only: no entry holds a word of the conversation. `context_budget_changed` records a budget that moved, with both sizes.
- **Pressure.** A request that had to be cut or refused means the budget was too generous for what is being sent. Compaction starts earlier at once (three quarters of the usual point, once per turn, never under half). It eases one step after ten calls in a row whose prompt left a quarter of the window free.
- **Reply time.** With no reply length set, a reply may be a quarter of the window. Once the model's speed has been measured over three streamed replies of 32 tokens or more, it is also held to what the model writes in ten minutes, so a model that loops stops in bounded time on a large window. A new model starts unmeasured.

## 5. Bonsai

- `scripts/llama-server-bonsai.sh` gains flash attention (`-fa on`) and a q8_0 KV cache (`--cache-type-k q8_0 --cache-type-v q8_0`), each checked against this llama.cpp build.
- Bonsai's settings **start filled in with the recommended values** measured on this Q2_0 build (§10): temperature 0.7, top_p 0.8, top_k 20, min_p 0, presence_penalty 0, repeat_penalty 1.0. The user confirmed them on 2026-11-27. A **Use recommended** button puts them back after an edit.
- The default local reply reserve is 4,096 tokens. This is a stability-oriented Aura default for the 24 GB Mac profile; it is independent of the exact 32,768-token context policy.

## 5a. Gemma 4

- Gemma 4 12B and 26B start with the published instruction baseline: temperature 1.0, top_p 0.95 and top_k 64. These values are from Google's Gemma 4 model card and are sent to oMLX through its typed `extra_body` controls.
- Gemma 4 12B uses a 65,536-token context budget (§6d); oMLX's per-model `max_context_window` for it is set to the same value. Gemma 4 26B keeps 32,768: on its own it fills nearly all of oMLX's memory ceiling. Both keep a 2,048-token reply reserve.
- Model Settings shows each effective value with a `recommended` source until the user saves a model-specific override.
- On MLX-LM, Gemma and Bonsai get only their sampling values (temperature, top_p, top_k, and Bonsai's min_p and presence_penalty). Without them, `mlx_lm.server` samples greedily: temperature 0, top_p 1, top_k off. Context and reply sizes were measured only on oMLX and llama.cpp, so MLX-LM keeps Aura's own values for those. MLX-LM names the repetition setting `repetition_penalty`, so Aura doesn't send `repeat_penalty` there. Ollama uses the sampling values in the model's own Modelfile.

## 5b. Mellum 2.1 and Qwen 2.5 Coder

- `Mellum2.1-12B-A2.5B-Thinking-6bit` uses an oMLX 8-bit KV cache and a 131,072-token context budget, the upper end of the measured 96K–131K 8-bit-KV sweet spot. Its default reply allowance is 8,192 tokens so a complex review can retain a 4K–8K thinking trace.
- `Qwen2.5-Coder-14B-Instruct-4bit` uses an oMLX 8-bit KV cache and a 65,536-token context budget, the upper end of the measured 48K–64K 8-bit-KV sweet spot.
- When either checkpoint is downloaded, Aura writes the matching oMLX per-model `max_context_window` alongside the 8-bit KV profile. Existing user-saved KV or context values remain authoritative.
- These are memory-aware defaults, not model allowlists. The model's weights still must fit the Mac's live oMLX memory ceiling before a load can succeed.

## 6. Out of scope

- Starting or stopping Ollama/oMLX, or changing a remote provider's context window, from Aura. Local oMLX's persisted operator cap is configured separately and is synchronized to 32,768 for the supported 24 GB profile.
- `sysctl iogpu.wired_limit_mb` and other system changes.
- Thinking-mode sampling presets.
- Switching which model a role uses. Benchmark evidence is recorded here when it changes a supported
  model's recommended defaults.

## 6a. Refreshed live probe (2026-12-01)

Each installed text model received the same short probe (`Reply with exactly the single token OK.`)
with its recommended sampling values. The oMLX service was restarted between memory-pressure cases,
and the llama.cpp probe used `n_ctx_slot = 32768`.

| Backend / model | Result | Observed provider evidence |
|---|---|---|
| oMLX Gemma 4 12B | pass | 1 completion token; 5.42 generation tok/s; 1.68 s total |
| oMLX Gemma 4 26B | pass when isolated | 1 completion token; 2.25 generation tok/s; 1.81 s total; projected 24.16 GB, so it must not share the active cache with the other large models on this 24 GB profile |
| oMLX Gemma 4 26B packaging alias | pass when isolated | 1 completion token; 2.22 generation tok/s; 4.43 s total; receives the same `gemma-4-26b` family defaults |
| oMLX Ternary Bonsai 2.5 27B | pass | exact `OK`; 6.02 generation tok/s; 7.88 s total including 38 reasoning tokens |
| llama.cpp Ternary Bonsai 2.5 27B | pass | exact `OK`; 13.75 decode tok/s; `n_ctx_slot = 32768` |

The 26B isolation requirement is an operational memory constraint, not a context-budget failure. The
user-visible defaults remain model-specific and are shown in Model Settings as `recommended` until a
model-specific override is saved.

## 6b. Post-reload verification (2026-12-01)

After the Aura app reload, the managed oMLX service required a restart before it began listening on
port 8000. Once healthy, every chat-capable entry passed the same `OK` probe with the persisted
recommendations: Gemma 4 12B (0.67 s total), primary Gemma 4 26B (4.28 s), the alternate 26B alias
(1.52 s), and oMLX Bonsai (3.93 s, including 38 reasoning tokens). The standalone llama.cpp Bonsai
probe also passed, reporting 14.33 decode tok/s and `n_ctx_slot = 32768`. The audio-only TTS entry
was not sent a chat request.

## 6c. Terminal settings sweep (2026-12-02)

The installed chat-capable models were tested from the terminal with the same 128-word benchmark
prompt, two warm trials per profile, and the provider's own generation-rate field. The audio-only
Qwen TTS entry was excluded. The oMLX packaging alias was not retested separately because it maps
to the same Gemma 4 26B family defaults.

| Model / profile | Median decode rate | Result |
|---|---:|---|
| Gemma 4 12B, terminal defaults | 18.28 tok/s | valid output |
| Gemma 4 12B, recommended | 18.39 tok/s | valid output; keep recommended |
| Gemma 4 26B, terminal defaults | 37.04 tok/s | valid output |
| Gemma 4 26B, recommended | 37.52 tok/s | valid output; keep recommended |
| oMLX Bonsai, terminal defaults | 12.08 tok/s | exhausted its output budget in hidden reasoning; no visible answer |
| oMLX Bonsai, recommended | 12.02 tok/s | valid visible output; keep recommended |
| llama.cpp Bonsai, 16K context + recommended | 13.41 tok/s | valid output |
| llama.cpp Bonsai, 32K context + recommended | 13.87 tok/s | valid output; Aura default |
| llama.cpp Bonsai, 64K context + recommended | 14.07 tok/s | marginally faster, but higher memory cost |
| llama.cpp Bonsai, 140.8K context + recommended | 11.95 tok/s | slower; do not use as Aura default |

The resulting defaults are unchanged in value but now have current terminal evidence: Gemma 4 uses
temperature 1.0, top_p 0.95 and top_k 64; Bonsai uses temperature 0.7, top_p 0.8, top_k 20,
min_p 0, presence penalty 0 and repeat penalty 1.0; on oMLX and llama.cpp both use a 32,768-token
Aura context budget, except Gemma 4 12B, raised to 65,536 afterwards (§6d). MLX-LM gets the sampling values only (§5a). Existing saved model-specific values remain overrides. Clearing those values
returns the model to these recommendations.

## 6d. Gemma 4 12B context window (2026-12-02)

Gemma 4 12B is rated for 262,144 tokens. Only 8 of its 48 layers attend to the whole context (one
shared 512-dim key/value head each); the other 40 use a 1,024-token sliding window. Measured on
oMLX with nothing else loaded (checked before and after each prompt), distinct random-word
prompts, other apps open as usual:

| Prompt | Result | Prefill | oMLX peak footprint |
|---|---|---|---|
| idle, model loaded | | | 9.0–9.6 GB |
| 32,313 tokens | ok | 71.5 s (452 tok/s) | 10.0 GB |
| 64,597 tokens | ok | 175.6 s (368 tok/s) | 12.0 GB |
| ~130,000 tokens | refused by oMLX's prefill guard | | needs ~17.25 GB, limit 17.06 GB |

oMLX budgets about 66 KB per token for a long prefill, so the most that could ever fit is just
under 128K, and less whenever other apps use more memory. Aura's own preflight estimate is
128 KiB per token, which stops a prompt near 64K first. The budget is therefore 65,536, set in
both Aura (`RECOMMENDED["gemma-4-12b"]`) and oMLX (`~/.omlx/model_settings.json`,
`max_context_window`). A fresh 64K prompt takes about three minutes to read; later turns reuse
oMLX's prefix cache and read only what is new.

## 7. Unchanged

The Integrity Rule, approval cards defaulting to Deny, R1/R2/R5, the Egress Gatekeeper, the llama.cpp localhost rule, and automatic routing's rule that a local request never becomes a cloud one.

## 8. Acceptance evidence

- Offline tests:
  - Settings are saved, validated and kept across restarts.
  - Each provider is sent only its own parameters, and a blank field is left out.
  - A HOL session's effort wins.
  - The context check warns and uses the smaller of the two values.
- A live check: a real Bonsai turn through Aura. llama-server's `/slots` shows the temperature and top_k that Aura sent, and clearing a field brings back the GGUF default.

## 9. Terms

- **Model settings:** the sampling, effort and context-budget values Aura sends to one model.
- **Context budget:** Aura's own limit, which triggers memory compaction. It isn't the server's context window.
- **Cloud context:** provider-owned. Claude cloud chat and the cloud Claude Code/Codex Developer
  boundary do not inherit Aura's local context budget. Transport, transcript, approval, and tool-call
  safeguards still apply.

## 10. Aura's review (2026-11-27) and the measurement

Aura approved the spec with these revisions:
- **The context check runs when Aura builds each turn,** not only in Settings. The warning shows in Settings, and an Observer entry is recorded when Aura caps the budget. (The budget is Aura's compaction limit, not a request parameter. The server's window comes from llama-server's `/props` and Ollama's `/api/ps`.)
- **Claude models:** the temperature, top_p and top_k fields are greyed out with a short "not accepted by this model" note, not hidden.
- **Script flags:** the evidence is llama-server's KV-cache size in its log, before and after.
- **Recommended values must be tested on this Q2_0 build.** Aura also proposed untested values (0.7 / 0.9 / top_k 40). The user chose to measure them first.

**Measurement (2026-11-27).** The run used the 20 prompts and the family scoring of `tests/test_live_capabilities.py`. Each prompt went through Aura's real agent with Bonsai, twice per profile, with every approval card denied. First, llama-server's `/slots` confirmed that the values Aura sends arrive, and that a blank field falls back to the GGUF's own defaults.

| Profile | temp / top_p / top_k / min_p | Right tool family | Median turn |
|---|---|---|---|
| GGUF defaults (nothing sent) | 1.0 / 0.95 / 20 / 0.05 | 34/40 (85%) | 23.8 s |
| Document, non-thinking | 0.7 / 0.8 / 20 / 0 | 34/40 (85%) | 16.9 s |
| Aura's proposal | 0.7 / 0.9 / 40 / 0.05 | 34/40 (85%) | 17.1 s |

- **The misses come from the prompts, not the sampling.** All three profiles missed "Change the way you sound." (6 of 6 runs) and "What add-ons have you got installed?" (5 of 6). Bonsai answered both without calling a tool.
- **Speed:** both 0.7 profiles are about 30% faster at the median.
- **Looping:** once, Aura's profile called `list_vault` 14 times instead of handing a job to the Developer. The document's profile did the same with 6 calls. This happened once per profile, so it's weak evidence.
- **Recommendation:** the document's non-thinking values. They tie on accuracy, have the fastest median, and keep the model's own top_k.

## 11. Revision (2026-11-27): Aura runs llama-server, and the Startup model is the one in use

The user asked for four changes after the measurement.

1. **Recommended is the default.** Bonsai's settings start with the §5 values instead of blank.
2. **Aura starts and stops llama-server, and it loads and unloads models like Ollama.**
   - Aura launches one llama-server in **router mode** when Aura starts, and stops it when Aura quits. Router mode starts with no model loaded, lists every GGUF in the models folder, and loads a model on its first request.
   - The models folder is `AURA_LLAMACPP_MODELS_DIR`, default `~/models`. A model's name is its file name without `.gguf` (for example `Ternary-Bonsai-2.5-27B-Q2_0`), as router mode reports it.
   - Aura writes a presets file (`--models-preset`) with each model's server flags: `--jinja`, the context size, `-fa on` and the q8_0 KV cache (§5). At most one model is loaded at a time (`--models-max 1`), because of the Mac's 24 GB.
   - The idle timer is `--sleep-idle-seconds`, the same value as Ollama's keep-alive (item 3). "Loaded" in health comes from router mode's per-model `status`, as Ollama's comes from `/api/ps`.
   - Sleep Mode can keep a llama.cpp model loaded, as it does for Ollama.
   - The saved role choice `bonsai-2.5-27b` is moved to the new name once, when Aura first finds the file.
   - `scripts/llama-server-bonsai.sh` stays, for running Bonsai by hand on another port.
3. **The idle unload time goes from 5 to 10 minutes** (`AURA_MODEL_KEEP_ALIVE` default `10m`), for Ollama and llama.cpp alike.
4. **At launch, the chat box's model picker starts on the Startup model,** not on "Automatic". It stays there until the user changes it, and "Automatic (Chat setting)" stays in the menu. The Startup model is loaded at launch whether it's an Ollama or a llama.cpp model.

**Security (for Aura's review):**
- llama-server listens on 127.0.0.1 only, on `AURA_LLAMACPP_PORT` (default 8081, so it doesn't clash with a hand-run server on 8080).
- Aura gives it a random API key for each launch, passed in the environment (`LLAMA_API_KEY`, not on the command line, where `ps` would show it), and sends that key on every call. Router mode warns that, by default, it has no key and allows every CORS origin. With the key, another local program or a web page can't use it. CORS is also limited with `--cors-origins localhost`.
- Aura runs only the `llama-server` program it finds at a fixed place (`AURA_LLAMA_SERVER`, default the Homebrew path), never one named by a model or a skill. It serves only files in the models folder.
- The localhost-only URL rule (§7) and automatic routing's rule that a local request never becomes a cloud one are unchanged.

**Acceptance evidence, added to §8:**
- Offline tests: the server's command line and presets file, the key passed in the environment, health read from router status, the name migration, the picker starting on the Startup model, and the 10-minute default.
- Live: Aura launches, llama-server is running with nothing loaded until the Startup model loads; a turn runs; after 10 idle minutes the model reports unloaded; quitting Aura stops llama-server.

### As built (2026-11-27)

The user asked for this to be built before Aura's review ("easy and seamless"); Aura reviews it before the tag.
- `src/aura/llama_server.py` runs **one llama-server per model**, not router mode: Aura starts it with `-m <file>` for the model a turn needs and stops the process to unload it. This keeps the load, unload and idle timing in Aura's hands, the way Ollama's keep-alive works.
- It starts on every turn's first step (Mac and Slack alike), when the chat box picks a model (`POST /v1/models/prepare`), and at launch for a llama.cpp Startup model. A turn on any other model stops it. After 10 idle minutes it stops, never during a turn. Quitting Aura stops it, and a llama-server left by an Aura that crashed is stopped at the next launch (pid file, checked against the command line).
- Port: kept at 8080 (`AURA_LLAMACPP_URL`), not 8081. If something else holds the port, Aura says so instead of using it.
- Names: a model's name is its file name, so no saved choice needed moving (no role used `bonsai-2.5-27b`).
- Not done: Sleep Mode for llama.cpp models, and the KV-cache size evidence (llama-server's default log level doesn't print it). The per-model sampling settings (§1 to §10, with Bonsai's recommended values as defaults) are still to build.
- Live check: Bonsai loaded in 11.8 s with `-fa on`, the q8_0 cache and `--cors-origins localhost`; a request without the key got 401; another web origin got no CORS permission; `n_ctx` was 16,384; switching to an Ollama model stopped the process.
- Bonsai's recommended values (§5) are now sent by default (`brain.RECOMMENDED_SAMPLING`, matched by the family name "bonsai" for llama.cpp models). llama-server's `/slots` confirmed 0.7 / 0.8 / 20 / min_p 0 / presence 0 / repeat 1.0 on a live turn. The Settings screen to edit them is still to build.
- The prompt now names the provider with the model ("gemma4:26b (Ollama, on this Mac)") and says Aura sets it for every message, after gemma doubted the name it was given.
- **Built (2026-11-27), server side:** `src/aura/model_settings.py` (store, validation, what each provider is sent), `GET/PUT /v1/models/settings`, `build_model` applying them, the context check at turn build. Recommended values apply to a model with nothing saved (no migration file). **Changed 2026-11-28 (docs/model-advice.md item 7):** a saved value now overrides only its own field, and the other recommended values still apply. Saving only a context budget had dropped Bonsai's sampling values (docs/perf-baseline.md item 3). A blank field means the recommended value, or the model's own default where there is none. Reset still forgets every saved field. The Model settings page (the editor) is step 6 of `docs/models-window.md`.

## 12. Claude Code and Codex: the ChatView's model and the HOL Terminal's (2026-12-22)

The user asked to choose the model Claude Code and Codex run on, from a list for each, with Opus 5.5 for Claude Code and GPT-6.2-Astra for Codex by default, both on medium effort. There are two separate choices (the user, after the first live check):

- **The ChatView** (Models window, Model settings, card "Claude Code and Codex (</>)"): Trinity's replies when the user sends with `</>`, and the jobs Aura gives a Developer with `ask_developer`.
- **The HOL Terminal** (a model and effort picker under its Create engine picker): Create. Neo (his crew are subagents that inherit his model), the reviewers (always Claude Code) and the goals check (always Codex).

The first build covered only `ask_developer` jobs and kept Create on Opus 5.5. The live check showed that `</>` replies come from Trinity, who ran the shared engine with no choice, so that build didn't reach them.

- **The lists:** Claude Code's is fixed in `src/aura/developer/model_choice.py` (Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.2; each takes low to max, per Anthropic's effort docs). Opus 5.6 and Sonnet 5.6 are left out because the Developer container's Claude Code (2.1.330) doesn't know them. Codex's list is read from the one Codex keeps on this Mac (`~/.codex/models_cache.json`): only the models it shows, each with its own effort levels. If that file can't be read, the list is GPT-6.2-Astra on low, medium or high.
- **The command:** `ModelChoices.apply(engine, scope)` returns a copy of the engine (same type, so checks for Claude Code or Codex still hold) carrying the model and effort. Claude Code puts them in `--model <id> --effort <level>`, Codex in `-m <id> -c model_reasoning_effort="<level>"`. The shared engine is never changed. A choice is checked against the list when saved and again before each run, and only plain names (lowercase letters, digits, dots, dashes) are accepted. A saved model that leaves the list falls back to the default, then to the first listed model.
- **Where it's kept:** `developer_models.json` in Aura's data folder: the ChatView's choice at the top level, the HOL Terminal's under `create`. `GET /v1/developer` and the HOL overview give each engine's list and both choices. `PUT /v1/developer/{engine}/model` with `scope` `chat` or `create` saves one and writes `developer_model_chosen` to the audit log. Neo's actor header is refused there, as on every core write, so Create can't choose its own model.
- **Unchanged:** Workshop builds and the account check run on each engine's own default.
