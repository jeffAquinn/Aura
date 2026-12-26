"""Per-model settings (docs/model-settings.md, step 5 of docs/models-window.md).

Settings belong to a model, not a role: they're keyed "<provider>:<model>" (split at the first
colon; provider names have none, model names may: "ollama:qwen3.5:9b") and kept in
model_settings.json beside model_routing.json. Every field is optional: one that isn't set isn't
sent, so the model's own default (or Aura's global value, for effort, context and reply length)
applies. The file holds no secrets.

A model uses its recommended values, if it has any (Bonsai's, measured on its Q2_0 build), and each
saved value overrides only its own field (since 2026-11-28: saving one field used to drop them all).
So a model saved before then with a few values of its own now also gets the recommended values for
the fields it left blank. Clearing the settings brings back the recommended values alone.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from aura.config import Settings
from aura.context_capacity import FALLBACK_TOKENS
from aura.model_routing import ModelChoice, llamacpp_root, local_root

# name: (lowest, highest, type)
RANGES: dict[str, tuple[float, float, type]] = {
    "temperature": (0, 2, float),
    "top_p": (0, 1, float),
    "min_p": (0, 1, float),
    "top_k": (1, 200, int),
    "presence_penalty": (-2, 2, float),
    "repeat_penalty": (0.5, 2, float),
    "context_budget": (4_096, 262_144, int),
    "max_reply_tokens": (1_024, 32_768, int),
}
@dataclass(frozen=True)
class Profile:
    """How one provider takes a model's settings (the spec's §3). Every provider-specific rule lives
    here, so a new provider is one more entry, not a branch in each function below."""

    sampling: tuple[str, ...]  # sent as the client's own fields
    extra: tuple[str, ...]  # sent in the request body (llama-server's own fields)
    efforts: tuple[str, ...]
    effort_as: str  # "reasoning_effort" (OpenAI-style, always sent) or "output_config" (only when set)
    budget_from: str  # the Settings field that holds the default context budget
    reply_capped: bool  # a local model's reply is at most half its window
    window: str  # who decides the server's window: "aura" (it starts the server), "server" (it reports it), "none"
    # The reply cap goes in the request body as max_tokens: langchain-openai renames its own max_tokens to
    # max_completion_tokens, which Ollama ignores (a looping reply then never stops).
    cap_in_body: bool = False
    # Body fields the server reads under another name than Aura's. oMLX drops a name it doesn't know without a word.
    names: dict[str, str] = field(default_factory=dict)


_COMMON = ("effort", "max_reply_tokens")
PROVIDERS: dict[str, Profile] = {
    # llama-server takes every sampling setting; Aura starts it, so its window is Aura's to set.
    "llamacpp": Profile(sampling=("temperature", "top_p", "presence_penalty"), extra=("top_k", "min_p", "repeat_penalty"),
                        efforts=("none", "low", "medium", "high"), effort_as="reasoning_effort",
                        budget_from="llamacpp_context_tokens", reply_capped=True, window="aura", cap_in_body=True),
    # Ollama's OpenAI endpoint doesn't pass top_k, min_p or repeat_penalty through; its window is its own.
    "ollama": Profile(sampling=("temperature", "top_p", "presence_penalty"), extra=(),
                      efforts=("none", "low", "medium", "high"), effort_as="reasoning_effort",
                      budget_from="context_tokens", reply_capped=True, window="server", cap_in_body=True),
    # MLX-LM exposes an OpenAI-compatible server. Its context is model/server-owned, like Ollama's.
    # Its server reads top_k and min_p from the request body (it calls repeat_penalty repetition_penalty).
    "mlx": Profile(sampling=("temperature", "top_p", "presence_penalty"), extra=("top_k", "min_p"),
                   efforts=("none", "low", "medium", "high"), effort_as="reasoning_effort",
                   budget_from="context_tokens", reply_capped=True, window="server", cap_in_body=True),
    # oMLX is also OpenAI-compatible and owns its context/KV cache policy. Its API accepts the
    # same sampling controls as its per-model settings file, so expose them instead of silently
    # leaving the server's global values in control.
    "omlx": Profile(sampling=("temperature", "top_p", "presence_penalty"),
                    extra=("top_k", "min_p", "repeat_penalty"), names={"repeat_penalty": "repetition_penalty"},
                    efforts=("none", "low", "medium", "high"), effort_as="reasoning_effort",
                    budget_from="omlx_context_tokens", reply_capped=True, window="server", cap_in_body=True),
    # Current Claude models reject temperature, top_p and top_k: effort and reply length only.
    "anthropic": Profile(sampling=(), extra=(), efforts=("low", "medium", "high", "max"), effort_as="output_config",
                         budget_from="context_tokens", reply_capped=False, window="none"),
}
EFFORTS = {name: profile.efforts for name, profile in PROVIDERS.items()}
ACCEPTED = {
    name: {*profile.sampling, *profile.extra, *_COMMON,
           *(('context_budget',) if profile.window != "none" else ())}
    for name, profile in PROVIDERS.items()
}
# Recommended values, by model family. These are the measured, stable defaults for the installed
# models on the 24 GiB Mac profile (docs/model-settings.md §5 and §6c). Bonsai's non-thinking
# values preserve visible answers at essentially the same decode rate as its terminal default,
# while its 32K context is faster than the 140.8K terminal context and leaves room for Aura's
# system prompt and memory. The same Bonsai profile applies to llama.cpp and oMLX.
RECOMMENDED: dict[str, dict[str, Any]] = {
    # Gemma 4's published instruction baseline: temperature 1.0, top_p 0.95 and top_k 64.
    # Aura keeps the local window at exactly 32,768 and gives the smaller model a shorter reply
    # reserve so it remains responsive on the 24 GB Mac profile.
    # 12B: 65,536, measured 2026-12-02 (docs/model-settings.md §6d). Only 8 of its 48 layers attend
    # to the full context, so a 64K prompt peaked at 12.0 GB in oMLX; oMLX refused 128K for memory.
    # oMLX's own per-model max_context_window for this model must match (set in ~/.omlx).
    "gemma-4-12b": {"temperature": 1.0, "top_p": 0.95, "top_k": 64,
                    "context_budget": 65536, "max_reply_tokens": 2048},
    "gemma-4-26b": {"temperature": 1.0, "top_p": 0.95, "top_k": 64,
                    "context_budget": 32768, "max_reply_tokens": 2048},
    # Bonsai's validated Aura profile favors stable agent/tool behavior over exploratory sampling.
    # min_p=0 is important: llama.cpp otherwise defaults to 0.05, while the model card explicitly
    # clears it. The same profile is used by the MLX and llama.cpp variants.
    "bonsai": {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0,
               "context_budget": 32768, "max_reply_tokens": 4096, "repeat_penalty": 1.0},
    # These are the requested 8-bit-KV sweet spots for the quantized oMLX checkpoints. Mellum is a
    # thinking model, so its larger reply allowance leaves room for a 4K–8K reasoning trace.
    "mellum2.1-12b-a2.5b-thinking-6bit": {"context_budget": 131072, "max_reply_tokens": 8192},
    "qwen2.5-coder-14b-instruct-4bit": {"context_budget": 65536},
}


# Model advice accepted "for this task" (docs/model-advice.md T7): settings in memory only, by model,
# cleared when the task ends. Validated when set; never written to model_settings.json.
TASK: dict[str, dict[str, Any]] = {}


def set_task_settings(choice: ModelChoice, values: dict[str, Any]) -> None:
    TASK[key(choice)] = validate(choice, values)


def clear_task_settings() -> None:
    TASK.clear()


def task_settings() -> dict[str, dict[str, Any]]:
    """The task's settings as they are now, for a caller that may have to put them back."""
    return {name: dict(values) for name, values in TASK.items()}


def restore_task_settings(kept: dict[str, dict[str, Any]]) -> None:
    """Put back what `task_settings` returned: a model switch that failed changes nothing."""
    TASK.clear()
    TASK.update({name: dict(values) for name, values in kept.items()})


def key(choice: ModelChoice) -> str:
    return f"{choice.provider}:{choice.model}"


def recommended(choice: ModelChoice) -> dict[str, Any]:
    """A Gemma 4 or Bonsai model's recommended values on a local backend; {} for others.

    llama.cpp and oMLX get the whole profile, measured there. MLX-LM gets only the family's
    sampling values, which belong to the model: its server otherwise samples greedily
    (temperature 0, top_p 1, top_k off), and its context and reply sizes weren't measured.
    Ollama is left to the sampling values in the model's own Modelfile."""
    if choice.provider not in ("llamacpp", "omlx", "mlx"):
        return {}
    profile = PROVIDERS[choice.provider]
    keep = {*profile.sampling, *profile.extra} if choice.provider == "mlx" else ACCEPTED[choice.provider]
    name = choice.model.lower()
    values = next((values for family, values in RECOMMENDED.items() if family in name), {})
    return {field: value for field, value in values.items() if field in keep}


def validate(choice: ModelChoice, values: dict[str, Any]) -> dict[str, Any]:
    """The settings, checked: only what the provider accepts, each within its range. Raises
    ValueError naming the field. None or "" means "not set" and is dropped."""
    accepted = ACCEPTED.get(choice.provider, set())
    out: dict[str, Any] = {}
    for name, value in values.items():
        if value is None or value == "":
            continue
        if name not in accepted:
            raise ValueError(f"{name} isn't a setting {choice.provider} models accept.")
        if name == "effort":
            if value not in EFFORTS[choice.provider]:
                raise ValueError(f"effort must be one of: {', '.join(EFFORTS[choice.provider])}.")
            out[name] = value
            continue
        low, high, kind = RANGES[name]
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number.") from None
        if kind is int and number != int(number):
            raise ValueError(f"{name} must be a whole number.")  # never silently cut 20.7 to 20
        if isinstance(value, bool) or not low <= number <= high:
            raise ValueError(f"{name} must be between {low:g} and {high:g}.")
        out[name] = kind(number)
    return out


_CACHE: dict[str, tuple[int, dict[str, dict[str, Any]]]] = {}  # path -> (mtime_ns, contents)
_WRITING = threading.Lock()  # one save at a time: two at once could otherwise lose one


@dataclass
class ModelSettingsStore:
    settings: Settings

    @property
    def path(self):
        return self.settings.data_dir / "model_settings.json"

    def all(self) -> dict[str, dict[str, Any]]:
        """The file's contents, read again only when it changes (it is consulted on every turn)."""
        try:
            stamp = self.path.stat().st_mtime_ns
        except OSError:
            return {}  # missing: no settings, today's behavior
        cached = _CACHE.get(str(self.path))
        if cached and cached[0] == stamp:
            return {k: dict(v) for k, v in cached[1].items()}
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}  # unreadable: no settings
        contents = {k: v for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
        _CACHE[str(self.path)] = (stamp, contents)
        return {k: dict(v) for k, v in contents.items()}

    def stored(self, choice: ModelChoice) -> dict[str, Any] | None:
        return self.all().get(key(choice))

    def get(self, choice: ModelChoice) -> dict[str, Any]:
        """The settings in effect: the model's recommended values, each overridden by a saved value
        for the same field (docs/model-advice.md item 7), then by this task's values (model advice
        accepted "for this task", never saved). Saving one field never drops the others: Bonsai once
        lost its sampling values when only its context budget was saved."""
        good = recommended(choice)
        for name, value in (self.stored(choice) or {}).items():  # a hand-edited bad value drops only itself
            try:
                good.update(validate(choice, {name: value}))
            except ValueError:
                continue
        good.update(TASK.get(key(choice), {}))
        return good

    def put(self, choice: ModelChoice, values: dict[str, Any]) -> dict[str, Any]:
        """Save the model's settings (validated). Empty: forget them, so recommended values (if
        any) apply again."""
        checked = validate(choice.validate(), values)
        with _WRITING:
            return self._write(choice, checked)

    def put_back(self, choice: ModelChoice, stored: dict[str, Any] | None) -> None:
        """Put back what `stored` returned before a `put` that is being undone, as it was: a value
        edited by hand that `put` would refuse is the user's, and is not dropped by an undo."""
        with _WRITING:
            self._write(choice, dict(stored or {}))

    def _write(self, choice: ModelChoice, checked: dict[str, Any]) -> dict[str, Any]:
        everything = self.all()
        if checked:
            everything[key(choice)] = checked
        else:
            everything.pop(key(choice), None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(everything, indent=2, sort_keys=True) + "\n")
        tmp.replace(self.path)
        _CACHE.pop(str(self.path), None)
        return checked


def explicit_budget(settings: Settings, choice: ModelChoice, values: dict[str, Any]) -> int | None:
    """The context budget the user or Aura's own defaults name for a local model: the model's saved
    or recommended context_budget, else the backend's configured number. None when the backend's
    setting is "auto" and nothing is saved, and for a cloud model."""
    if PROVIDERS[choice.provider].window == "none":
        return None
    configured = getattr(settings, PROVIDERS[choice.provider].budget_from)
    if "context_budget" in values:
        named = int(values["context_budget"])
        # A number the user set for the backend caps a value Aura only recommends for the model
        # (live run, 2026-12-06: a 16,384 cap was ignored for a model recommended at 131,072).
        # A budget the user saved, or took for this task, for the model itself stands as it is.
        own = "context_budget" in (ModelSettingsStore(settings).stored(choice) or {}) \
            or "context_budget" in TASK.get(key(choice), {})
        return named if own or configured is None else min(named, int(configured))
    return int(configured) if configured is not None else None


def budget(settings: Settings, choice: ModelChoice, values: dict[str, Any]) -> int | None:
    """Aura's local context budget before any runtime is asked; cloud providers own their context
    window (None). With no number anywhere, the conservative fallback."""
    if PROVIDERS[choice.provider].window == "none":
        return None
    return explicit_budget(settings, choice, values) or FALLBACK_TOKENS


CLOUD_REPLY_TOKENS = 8192  # a cloud model's reply, when no number is set: its provider owns the window
REPLY_SHARE = 4  # with no number set, a local model's reply may be a quarter of its window


def reply_tokens(settings: Settings, choice: ModelChoice, values: dict[str, Any], context: int | None) -> int:
    """The reply limit. A local model's follows its window: a quarter of it when no number is set
    (settings "auto"), and never more than half, whatever number is set. Models and runtimes differ
    too much for one fixed length (context-budgeting-design.md, B10)."""
    capped = PROVIDERS[choice.provider].reply_capped and context is not None
    default = getattr(settings, f"{choice.provider}_max_reply_tokens", None) or settings.max_reply_tokens
    limit = values.get("max_reply_tokens", default)
    if limit is None:
        return max(1, context // REPLY_SHARE) if capped else CLOUD_REPLY_TOKENS
    return min(int(limit), context // 2) if capped else int(limit)


def in_effect(settings: Settings, choice: ModelChoice, store: ModelSettingsStore,
              model_defaults: dict[str, Any] | None = None, context: int | None = None) -> dict[str, dict[str, Any]]:
    """Every setting the provider accepts, with the value in effect and where it comes from: saved by
    the user, Aura's recommended value for the family, Aura's own default (sent), or the model's or
    server's own default (not sent; its value when the server says, else None)."""
    rec, values = recommended(choice), store.get(choice)
    saved = set()
    for name, value in (store.stored(choice) or {}).items():  # only a saved value that passes its checks
        try:
            validate(choice, {name: value})
            saved.add(name)
        except ValueError:
            continue
    profile = PROVIDERS[choice.provider]
    shown: dict[str, dict[str, Any]] = {}
    for name in sorted(ACCEPTED[choice.provider]):
        task = TASK.get(key(choice), {})
        source = "task" if name in task else "saved" if name in saved else "recommended" if name in rec else None
        if name == "max_reply_tokens":  # what is sent: a local model's reply is capped at half its window
            shown[name] = {"value": reply_tokens(settings, choice, values, context or budget(settings, choice, values)),
                           "source": source or "aura"}
        elif source:
            shown[name] = {"value": values[name], "source": source}
        elif name == "effort" and profile.effort_as == "reasoning_effort" and settings.reasoning_effort:
            shown[name] = {"value": settings.reasoning_effort, "source": "aura"}
        elif name == "context_budget":
            shown[name] = {"value": budget(settings, choice, values), "source": "aura"}
        else:
            shown[name] = {"value": (model_defaults or {}).get(name), "source": "model"}
    return shown


_OLLAMA_NAMES = {"temperature": "temperature", "top_p": "top_p", "top_k": "top_k", "min_p": "min_p",
                 "presence_penalty": "presence_penalty", "repeat_penalty": "repeat_penalty"}


_DEFAULTS_SEEN: dict[str, tuple[float, dict[str, Any]]] = {}
DEFAULTS_TTL = 60.0  # seconds: a server's defaults change only when it loads another model


def server_defaults(settings: Settings, choice: ModelChoice) -> dict[str, Any]:
    """The sampling values a model runs with when Aura sends none, as its server reports them, for
    the settings its provider accepts; {} when it can't say (not loaded, another model loaded, or the
    server is down). Read-only, and kept for a minute so a settings view never waits on the server."""
    import time

    seen = _DEFAULTS_SEEN.get(key(choice))
    if seen is not None and time.monotonic() - seen[0] < DEFAULTS_TTL:
        return dict(seen[1])
    found = {name: value for name, value in _ask_server(settings, choice).items() if name in ACCEPTED[choice.provider]}
    _DEFAULTS_SEEN[key(choice)] = (time.monotonic(), found)
    return dict(found)


def _ask_server(settings: Settings, choice: ModelChoice) -> dict[str, Any]:
    try:
        if choice.provider == "ollama":
            r = httpx.post(f"{local_root(settings.base_url)}/api/show", json={"model": choice.model}, timeout=2)
            found: dict[str, Any] = {}
            for line in str(r.json().get("parameters", "")).splitlines():
                name, _, value = line.strip().partition(" ")
                if name in _OLLAMA_NAMES:
                    try:  # one odd line drops only itself
                        found[_OLLAMA_NAMES[name]] = float(value.strip().strip('"'))
                    except ValueError:
                        continue
            return found
        if choice.provider == "llamacpp":
            from aura.llama_server import API_KEY  # Aura's own server, its own key
            props = httpx.get(f"{llamacpp_root(settings)}/props", timeout=2,
                              headers={"Authorization": f"Bearer {API_KEY}"}).json()
            if choice.model not in (str(props.get("model_alias", "")), Path(str(props.get("model_path", ""))).stem):
                return {}  # another model is loaded: its defaults aren't this one's
            params = (props.get("default_generation_settings") or {}).get("params") or {}
            return {name: params[name] for name in _OLLAMA_NAMES if isinstance(params.get(name), (int, float))}
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return {}
    return {}


def ollama_loaded(settings: Settings) -> list[dict[str, Any]] | None:
    """Ollama's loaded models (`ollama ps`), each with its name and context_length; None if
    Ollama can't say. One call for the Models window, list_models and the context check."""
    try:
        listed = httpx.get(f"{local_root(settings.base_url)}/api/ps", timeout=2).json().get("models", [])
    except (ValueError, httpx.HTTPError, AttributeError):
        return None
    return [m for m in listed if isinstance(m, dict)]


def ollama_window(settings: Settings, model: str) -> int | None:
    """The context window Ollama has allocated for a loaded model; None if it isn't loaded or
    Ollama can't say. Aura can't set it: it's Ollama's own setting. "llama3" is "llama3:latest"."""
    names = {model, model if ":" in model else f"{model}:latest"}
    for m in ollama_loaded(settings) or []:
        if names & {m.get("name"), m.get("model")} and m.get("context_length"):
            return int(m["context_length"])
    return None


_QUANTIZATIONS: dict[str, tuple[float, str]] = {}


def ollama_quantization(settings: Settings, model: str) -> str:
    """An Ollama model's quantization level (`/api/show` details), "" if Ollama can't say. Part of
    a context profile's key: another quantization of the same tag gets its own window. Kept for an
    hour once known, a minute otherwise."""
    import time

    seen = _QUANTIZATIONS.get(model)
    if seen is not None and time.monotonic() - seen[0] < (MAX_WINDOW_TTL if seen[1] else 60.0):
        return seen[1]
    found = ""
    try:
        info = httpx.post(f"{local_root(settings.base_url)}/api/show", json={"model": model}, timeout=2).json()
        found = str((info.get("details") or {}).get("quantization_level") or "")
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        found = ""
    _QUANTIZATIONS[model] = (time.monotonic(), found)
    return found


_MAX_WINDOWS: dict[str, tuple[float, int | None]] = {}
MAX_WINDOW_TTL = 3600.0  # a model's largest window never changes; an hour keeps plan cards from waiting


def ollama_max_window(settings: Settings, model: str) -> int | None:
    """The largest window an Ollama model takes (its `model_info` context_length, from /api/show);
    None if Ollama can't say. Read-only, and kept for an hour."""
    import time

    seen = _MAX_WINDOWS.get(model)
    if seen is not None and time.monotonic() - seen[0] < MAX_WINDOW_TTL:
        return seen[1]
    found: int | None = None
    try:
        info = httpx.post(f"{local_root(settings.base_url)}/api/show", json={"model": model}, timeout=2).json()
        found = next((int(v) for k, v in (info.get("model_info") or {}).items()
                      if k.endswith(".context_length") and isinstance(v, int)), None)
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        found = None
    _MAX_WINDOWS[model] = (time.monotonic(), found)
    return found


def reload_ollama(settings: Settings, model: str, window: int, keep_alive: str = "10m") -> int | None:
    """Reload an Ollama model with this context window, for model advice (docs/model-advice.md T5).
    Ollama 0.40 (MLX runner) ignores num_ctx on a model already loaded (measured 2026-11-28), so it is
    unloaded first; the window set at load time then holds for requests on the OpenAI endpoint.
    Returns the window Ollama reports afterwards (None if it can't say), never the one asked for."""
    root = local_root(settings.base_url)
    try:
        httpx.post(f"{root}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
        httpx.post(f"{root}/api/generate", timeout=300,
                   json={"model": model, "prompt": "", "stream": False, "keep_alive": keep_alive,
                         "options": {"num_ctx": int(window)}})
    except httpx.HTTPError:
        return None
    return ollama_window(settings, model)


def request_options(settings: Settings, choice: ModelChoice, values: dict[str, Any], context: int | None) -> dict[str, Any]:
    """What a model's settings add to its client: each provider is sent only what it accepts."""
    profile = PROVIDERS[choice.provider]
    cap = reply_tokens(settings, choice, values, context)
    options: dict[str, Any] = {"extra_body": {"max_tokens": cap}} if profile.cap_in_body else {"max_tokens": cap}
    # oMLX includes authoritative prompt/eval timings in the final streaming usage chunk.
    # Without this opt-in, LangChain can only measure callback arrival time, which includes
    # client/server buffering and makes decode speed look artificially low.
    if choice.provider == "omlx":
        options["stream_options"] = {"include_usage": True}
    if profile.effort_as == "reasoning_effort":
        options["reasoning_effort"] = values.get("effort", settings.reasoning_effort)
    elif "effort" in values:
        options["output_config"] = {"effort": values["effort"]}
    options.update({name: values[name] for name in profile.sampling if name in values})
    if extra := {profile.names.get(name, name): values[name] for name in profile.extra if name in values}:
        options["extra_body"] = {**options.get("extra_body", {}), **extra}
    return options


def ollama_runs_here(settings: Settings, model: str) -> bool:
    """Ollama runs this model on this Mac. Its daemon here also serves cloud models, forwarding each request to
    Ollama's servers; /api/show names the remote host for those. False when that can't be established: another
    machine's address (AURA_BASE_URL), no answer, or an answer that isn't a model's details."""
    try:
        r = httpx.post(f"{local_root(settings.base_url)}/api/show", json={"model": model}, timeout=2)
        r.raise_for_status()
        info = r.json()
    except (httpx.HTTPError, ValueError):
        return False
    return isinstance(info, dict) and not info.get("remote_host") and not info.get("remote_model")
