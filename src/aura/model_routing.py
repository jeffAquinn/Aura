"""User-selected model roles.

Model choices are ordinary, non-secret preferences in Aura's application-support directory.
Credentials never appear here: Anthropic's API key stays in the macOS Keychain, while Ollama
and llama.cpp need no credential.  Keeping this separate also prevents a Claude Code plan token from ever
being mistaken for a general-purpose Claude API credential.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, get_args
from urllib.parse import urlsplit

from aura.config import Settings

Provider = Literal["ollama", "llamacpp", "mlx", "omlx", "anthropic"]
PROVIDERS: tuple[str, ...] = get_args(Provider)
# Providers that run on this Mac. Automatic routing never turns a local request into a cloud one.
LOCAL_PROVIDERS = ("ollama", "llamacpp", "mlx", "omlx")
ROLES = ("startup", "coding", "chat", "deep_research", "web_search")
DEVELOPER_ENGINES = ("claude", "codex")
ROLE_LABELS = {
    "startup": "Model on startup",
    "coding": "Legacy coding model",
    "chat": "Chat",
    "deep_research": "Deep Research",
    "web_search": "Web Search",
}
# A useful offline catalog. The Settings "Sync cloud models" control replaces this with the
# account-visible list returned by Anthropic's Models API. A saved model name remains valid even
# when it is no longer in this suggestion list, so updating the catalog never destroys a choice.
ANTHROPIC_MODELS = (
    "claude-fable-5-2",
    "claude-opus-5-5",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-opus-4-7",
    "claude-opus-4-6",
    "claude-sonnet-5",
    "claude-sonnet-4-6",
    "claude-haiku-4-5-20251001",
)
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,199}$")


@dataclass(frozen=True)
class ModelChoice:
    provider: Provider
    model: str

    def validate(self) -> ModelChoice:
        if self.provider not in PROVIDERS:
            raise ValueError("Choose Ollama, llama.cpp, MLX, oMLX, or Anthropic.")
        if not valid_model_name(self.model):
            raise ValueError("The model name contains unsupported characters.")
        return self

    def public(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class SleepMode:
    """An opt-in local model that Ollama should keep resident until the user turns it off."""

    enabled: bool
    model: str

    def validate(self) -> SleepMode:
        ModelChoice("ollama", self.model).validate()
        return self

    def public(self) -> dict[str, str | bool]:
        return asdict(self)


def valid_model_name(name: str) -> bool:
    return bool(_MODEL.fullmatch(name))


def local_root(url: str) -> str:
    """A local model server's root (no ``/v1``), refusing anything but plain HTTP on this Mac."""
    root = url.rstrip("/").removesuffix("/v1")
    parsed = urlsplit(root)
    if parsed.scheme != "http" or parsed.hostname not in LOCAL_HOSTS:
        raise ValueError("A local model server must be on 127.0.0.1 or localhost.")
    return root


def llamacpp_root(settings: Settings) -> str:
    """llama-server's root. A llama.cpp choice is shown as a local model, so its conversation must
    never leave the Mac because of a mistyped ``AURA_LLAMACPP_URL``."""
    return local_root(settings.llamacpp_url)


def mlx_root(settings: Settings) -> str:
    """MLX-LM's OpenAI-compatible server, kept on this Mac."""
    return local_root(settings.mlx_url)


def omlx_root(settings: Settings) -> str:
    """oMLX's local OpenAI-compatible server, kept on this Mac."""
    return local_root(settings.omlx_url)


class ModelRouting:
    """Load model-role preferences and the user's coding-harness preference.

    ``coding`` remains in the file for backwards compatibility with existing HOL preferences,
    but normal Aura code requests use ``coding_engine`` (Claude Code or Codex), not a cloud chat
    model. This prevents a cloud model selection from silently becoming a coding-agent choice.
    """

    def __init__(self, settings: Settings):
        self.path = settings.data_dir / "model_routing.json"
        fallback = ModelChoice("ollama", settings.model)
        self._choices: dict[str, ModelChoice] = {role: fallback for role in ROLES}
        self._coding_engine = "claude"
        self._sleep_mode = SleepMode(False, settings.model)
        self._anthropic_models: tuple[str, ...] = ANTHROPIC_MODELS
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text())
            choices = raw.get("roles", {})
            for role in ROLES:
                item = choices.get(role)
                if isinstance(item, dict):
                    self._choices[role] = ModelChoice(str(item["provider"]), str(item["model"])).validate()
            engine = raw.get("coding_engine")
            if engine in DEVELOPER_ENGINES:
                self._coding_engine = engine
            sleep = raw.get("sleep_mode")
            if isinstance(sleep, dict):
                self._sleep_mode = SleepMode(bool(sleep["enabled"]), str(sleep["model"])).validate()
            models = raw.get("anthropic_models")
            if isinstance(models, list):
                valid = tuple(sorted({ModelChoice("anthropic", str(model)).validate().model for model in models}))
                if valid:
                    self._anthropic_models = valid
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            # The safe fallback is local Ollama. A malformed hand-edited preference must never
            # cause Aura to contact a cloud provider.
            return

    def choice(self, role: str) -> ModelChoice:
        if role not in ROLES:
            raise ValueError("Unknown model role.")
        return self._choices[role]

    def replace(self, values: dict[str, ModelChoice]) -> None:
        if set(values) != set(ROLES):
            raise ValueError("Provide one model choice for every role.")
        checked = {role: choice.validate() for role, choice in values.items()}
        self._choices = checked
        self._save()

    def coding_engine(self) -> str:
        return self._coding_engine

    def replace_coding_engine(self, engine: str) -> None:
        if engine not in DEVELOPER_ENGINES:
            raise ValueError("Choose Claude Code or Codex for coding.")
        self._coding_engine = engine
        self._save()

    def sleep_mode(self) -> SleepMode:
        return self._sleep_mode

    def replace_sleep_mode(self, value: SleepMode) -> None:
        self._sleep_mode = value.validate()
        self._save()

    def anthropic_models(self) -> tuple[str, ...]:
        return self._anthropic_models

    def replace_anthropic_models(self, values: list[str]) -> None:
        """Persist the API-confirmed cloud catalog without ever storing credentials."""
        checked = tuple(sorted({ModelChoice("anthropic", value).validate().model for value in values}))
        if not checked:
            raise ValueError("Anthropic did not return any usable cloud models.")
        self._anthropic_models = checked
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "roles": {role: choice.public() for role, choice in self._choices.items()},
            "coding_engine": self._coding_engine,
            "sleep_mode": self._sleep_mode.public(),
            "anthropic_models": list(self._anthropic_models),
        }, indent=2) + "\n")
        tmp.replace(self.path)

    def public(self) -> dict[str, dict[str, str]]:
        return {role: self.choice(role).public() for role in ROLES}


def infer_role(text: str, developer: str | None = None) -> str:
    """A small, transparent routing heuristic; explicit task words win over general chat."""
    if developer is not None:
        return "coding"
    words = text.lower()
    if any(phrase in words for phrase in ("web search", "search the web", "look online", "latest", "current news")):
        return "web_search"
    if any(phrase in words for phrase in ("deep research", "research this", "investigate", "compare sources", "literature review")):
        return "deep_research"
    if any(phrase in words for phrase in ("code", "bug", "debug", "refactor", "implement", "test", "repository", "repo")):
        return "coding"
    return "chat"
