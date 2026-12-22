"""The model and thinking effort each Developer runs on for the chat box's `</>` sessions and the jobs
Aura gives one with ask_developer (the user, 2026-12-22). Chosen in the Models window's Model settings.

Create (Neo, his crew and the reviewers) keeps its own model: Opus 5.5, named in engines.py (the
user's rule of 2026-12-11, kept on 2026-12-22). Workshop builds and the account check are unchanged.

Claude Code's list is fixed here: the CLI has no list of its own to read. Codex's comes from the list
Codex itself keeps on this Mac (~/.codex/models_cache.json, the models it shows), with each model's
effort levels, so it follows the user's ChatGPT plan; when that file can't be read, the default alone.
A choice is checked against the list before it's saved and again before a run, and a choice no longer
listed falls back to the default, so nothing but a listed name and level reaches a command line."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from aura.developer.engines import CODEX_HOME, Engine

CLAUDE_MODELS = (("claude-opus-5-5", "Opus 5.5"), ("claude-sonnet-5-5", "Sonnet 5.5"),
                 ("claude-haiku-5-5", "Haiku 5.5"), ("claude-fable-5-2", "Fable 5.2"))  # fmt: skip
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")  # `claude --effort` (2.1.330); all four models take all five (Anthropic's effort docs, 2026-12-22)
DEFAULTS = {"claude": ("claude-opus-5-5", "medium"), "codex": ("gpt-6.2-astra", "medium")}
# Only when Codex's own list can't be read: the levels every Codex model in its list takes.
CODEX_DEFAULT = {"id": "gpt-6.2-astra", "label": "GPT-6.2-Astra", "efforts": ["low", "medium", "high"]}
NAME = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,63}$")  # a model id or effort word: nothing to quote or escape
MAX_MODELS = 40
_SAVING = threading.Lock()  # one save at a time: two at once could lose one


class ModelChoices:
    """The saved choice per Developer (`developer_models.json` in Aura's data folder)."""

    def __init__(self, path: Path, codex_home: Path = CODEX_HOME):
        self.path = path
        self.codex_home = codex_home

    def models(self, engine: str) -> list[dict[str, Any]]:
        """The models one Developer offers, each with its effort levels."""
        if engine == "claude":
            return [{"id": i, "label": label, "efforts": list(CLAUDE_EFFORTS)} for i, label in CLAUDE_MODELS]
        if engine == "codex":
            return self._codex_models() or [dict(CODEX_DEFAULT)]
        return []

    def _codex_models(self) -> list[dict[str, Any]]:
        try:
            listed = json.loads((self.codex_home / "models_cache.json").read_text(encoding="utf-8")).get("models")
        except (OSError, ValueError, AttributeError):
            return []
        found: list[dict[str, Any]] = []
        for m in listed if isinstance(listed, list) else []:
            if not isinstance(m, dict) or m.get("visibility") != "list" or not NAME.match(str(m.get("slug", ""))):
                continue
            efforts = [str(e.get("effort")) for e in m.get("supported_reasoning_levels") or []
                       if isinstance(e, dict) and NAME.match(str(e.get("effort", "")))]  # fmt: skip
            if efforts:
                label = str(m.get("display_name") or m["slug"])[:60]
                found.append({"id": m["slug"], "label": label, "efforts": efforts})
        return found[:MAX_MODELS]

    def _saved(self) -> dict[str, Any]:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}

    def choice(self, engine: str) -> tuple[str, str]:
        """(model, effort) for one Developer: the saved choice while it's still listed, else the default,
        else (the default isn't listed either) the first listed model, on medium if it takes it."""
        models = self.models(engine)
        saved = self._saved().get(engine)
        for model, effort in ((str(saved.get("model", "")), str(saved.get("effort", ""))) if isinstance(saved, dict) else ("", ""),
                              DEFAULTS[engine]):  # fmt: skip
            listed = next((m for m in models if m["id"] == model), None)
            if listed is not None and effort in listed["efforts"]:
                return model, effort
        first = models[0]
        return first["id"], "medium" if "medium" in first["efforts"] else first["efforts"][0]

    def label(self, engine: str) -> str:
        model, _ = self.choice(engine)
        return next((m["label"] for m in self.models(engine) if m["id"] == model), model)

    def put(self, engine: str, model: str, effort: str) -> tuple[str, str]:
        if engine not in DEFAULTS:
            raise ValueError("Choose Claude Code or Codex.")
        listed = next((m for m in self.models(engine) if m["id"] == model), None)
        if listed is None:
            raise ValueError(f"'{model[:64]}' isn't one of the models this Developer offers.")
        if effort not in listed["efforts"]:
            raise ValueError(f"{listed['label']} takes effort {', '.join(listed['efforts'])}.")
        with _SAVING:
            saved = self._saved()
            saved[engine] = {"model": model, "effort": effort}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(saved, indent=2), encoding="utf-8")
            temp.replace(self.path)
        return model, effort

    def public(self, engine: str) -> dict[str, Any]:
        if engine not in DEFAULTS:
            return {}
        model, effort = self.choice(engine)
        return {"model": model, "model_label": self.label(engine), "effort": effort, "models": self.models(engine)}

    def apply(self, engine: Engine) -> Engine:
        """The engine as it runs a `</>` session or an ask_developer job: on the chosen model and effort."""
        if engine.name not in DEFAULTS:
            return engine
        return WithModel(engine, *self.choice(engine.name))  # type: ignore[return-value]


class WithModel:
    """An engine whose command names the chosen model and effort. Everything else is the wrapped engine's."""

    def __init__(self, inner: Engine, model: str, effort: str):
        if not (NAME.match(model) and NAME.match(effort)):
            raise ValueError("a model and effort are plain names")
        self.inner, self.model, self.effort = inner, model, effort

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def command(self, budget_usd: float) -> list[str]:
        argv = self.inner.command(budget_usd)
        if argv[0] == "claude":
            at = argv.index("--model") + 1
            argv[at] = self.model
            argv[at + 1:at + 1] = ["--effort", self.effort]
        elif argv[0] == "codex":
            argv[-1:-1] = ["-m", self.model, "-c", f'model_reasoning_effort="{self.effort}"']
        return argv
