# Aura Local Model Defaults

## Recorded 2026-12-02

This is the terminal benchmark evidence for Aura's recommended local-model settings. It is the
fallback reference when a user clears or resets model-specific inputs. A saved model-specific value
still wins until the user clears it.

### Machine and method

- Mac mini with 24 GiB unified memory and a 20 GiB Metal wired-memory ceiling.
- Same benchmark prompt for every run: request a 128-word paragraph about repeatable local-model
  benchmarks; output only the paragraph.
- Two warm terminal trials per configuration.
- Rates below are the provider-reported decode rates, not client wall-clock time.
- The audio-only Qwen TTS model was not tested as a chat model.

### Recommended defaults

| Model family | Provider | Temperature | Top P | Top K | Min P | Presence | Repeat | Context |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Gemma 4 12B | oMLX | 1.0 | 0.95 | 64 | model default | model default | model default | 65,536 |
| Gemma 4 26B | oMLX | 1.0 | 0.95 | 64 | model default | model default | model default | 32,768 |
| Ternary Bonsai 2.5 27B | oMLX or llama.cpp | 0.7 | 0.8 | 20 | 0 | 0 | 1.0 | 32,768 |

Gemma 4 12B's 65,536 was measured on 2026-12-02: a 64K prompt peaked at 12.0 GB in oMLX, and oMLX
refused ~130K for memory. oMLX's per-model `max_context_window` for it is 65,536 too.

On MLX-LM the same families get only their sampling values (MLX-LM has no `repeat_penalty`), since
`mlx_lm.server` otherwise samples greedily; its context and reply sizes stay at Aura's own values.

Reasoning effort should default to `none` for local models. Bonsai's terminal defaults consumed the
whole output budget in hidden reasoning and returned no visible paragraph. The recommended Bonsai
profile produced visible output at essentially the same decode rate.

### Evidence

| Model / profile | Median decode rate | Outcome |
|---|---:|---|
| Gemma 4 12B, terminal defaults | 18.28 tok/s | valid |
| Gemma 4 12B, recommended | 18.39 tok/s | valid; recommended wins |
| Gemma 4 26B, terminal defaults | 37.04 tok/s | valid |
| Gemma 4 26B, recommended | 37.52 tok/s | valid; recommended wins |
| Bonsai oMLX, terminal defaults | 12.08 tok/s | no visible answer |
| Bonsai oMLX, recommended | 12.02 tok/s | valid; recommended wins on behavior |
| Bonsai llama.cpp, 16K context | 13.41 tok/s | valid |
| Bonsai llama.cpp, 32K context | 13.87 tok/s | valid; Aura default |
| Bonsai llama.cpp, 64K context | 14.07 tok/s | slightly faster, higher memory cost |
| Bonsai llama.cpp, 140.8K context | 11.95 tok/s | slower; avoid |

For Aura, 32K is the best balance for llama.cpp: it preserves the conversation room Aura needs and
avoids the memory cost and slower decode observed at 140.8K. A 64K terminal context is only a small
speed improvement and is not the default for the 24 GiB profile.

### Model transitions recorded

- `none -> gemma-4-12B-it-4bit`
- `gemma-4-12B-it-4bit -> gemma-4-26b-a4b-it-UD-MLX-4bit`
- `gemma-4-26b-a4b-it-UD-MLX-4bit -> Ternary-Bonsai-2.5-27B-mlx-2bit`
- `Ternary-Bonsai oMLX -> Bonsai llama.cpp`
- llama.cpp context changes: `32K -> 64K -> 140.8K -> 16K`
