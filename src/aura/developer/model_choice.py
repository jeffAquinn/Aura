"""The model and thinking effort each Developer runs on, in two separate choices (the user, 2026-12-22):

- "chat": the ChatView, chosen in the Models window's Model settings. Trinity's replies to the chat
  box's `</>` and the jobs Aura gives a Developer with ask_developer.
- "create": the HOL Terminal, chosen under its Create engine picker. Neo (his crew inherit his model),
  the reviewers and the goals check.

Both default to Opus 5.5 for Claude Code and GPT-6.2-Astra for Codex, on medium. Workshop builds and
the account check are unchanged.

Claude Code's list is fixed here: the CLI has no list of its own to read. Codex's comes from the list
Codex itself keeps on this Mac (~/.codex/models_cache.json, the models it shows), with each model's
effort levels, so it follows the user's ChatGPT plan; when that file can't be read, the default alone.
A choice is checked against the list before it's saved and again before a run, and a choice no longer
listed falls back to the default, so nothing but a listed name and level reaches a command line."""

from __future__ import annotations

import copy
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
SCOPES = ("chat", "create")  # the ChatView's choice (saved at the top level, as first built) and the HOL Terminal's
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

    def _scoped(self, saved: dict[str, Any], scope: str) -> dict[str, Any]:
        if scope not in SCOPES:
            raise ValueError("Choose the chat or Create.")
        if scope == "chat":
            return saved
        inner = saved.get(scope)
        return inner if isinstance(inner, dict) else {}

    def choice(self, engine: str, scope: str = "chat") -> tuple[str, str]:
        """(model, effort) for one Developer: the saved choice while it's still listed, else the default,
        else (the default isn't listed either) the first listed model, on medium if it takes it."""
        models = self.models(engine)
        saved = self._scoped(self._saved(), scope).get(engine)
        for model, effort in ((str(saved.get("model", "")), str(saved.get("effort", ""))) if isinstance(saved, dict) else ("", ""),
                              DEFAULTS[engine]):  # fmt: skip
            listed = next((m for m in models if m["id"] == model), None)
            if listed is not None and effort in listed["efforts"]:
                return model, effort
        first = models[0]
        return first["id"], "medium" if "medium" in first["efforts"] else first["efforts"][0]

    def label(self, engine: str, scope: str = "chat") -> str:
        model, _ = self.choice(engine, scope)
        return next((m["label"] for m in self.models(engine) if m["id"] == model), model)

    def put(self, engine: str, model: str, effort: str, scope: str = "chat") -> tuple[str, str]:
        if scope not in SCOPES:
            raise ValueError("Choose the chat or Create.")
        if engine not in DEFAULTS:
            raise ValueError("Choose Claude Code or Codex.")
        listed = next((m for m in self.models(engine) if m["id"] == model), None)
        if listed is None:
            raise ValueError(f"'{model[:64]}' isn't one of the models this Developer offers.")
        if effort not in listed["efforts"]:
            raise ValueError(f"{listed['label']} takes effort {', '.join(listed['efforts'])}.")
        with _SAVING:
            saved = self._saved()
            if scope == "chat":
                saved[engine] = {"model": model, "effort": effort}
            else:
                inner = saved.get(scope) if isinstance(saved.get(scope), dict) else {}
                saved[scope] = {**inner, engine: {"model": model, "effort": effort}}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(saved, indent=2), encoding="utf-8")
            temp.replace(self.path)
        return model, effort

    def public(self, engine: str) -> dict[str, Any]:
        if engine not in DEFAULTS:
            return {}
        model, effort = self.choice(engine)
        create_model, create_effort = self.choice(engine, "create")
        return {"model": model, "model_label": self.label(engine), "effort": effort, "models": self.models(engine),
                "create": {"model": create_model, "model_label": self.label(engine, "create"), "effort": create_effort}}

    def apply(self, engine: Engine, scope: str = "chat") -> Engine:
        """The engine as it runs for the ChatView ("chat") or the HOL Terminal ("create"): a copy that
        names that place's chosen model and effort in its command. The copy keeps its type, so the
        checks that look for Claude Code or Codex still see it."""
        if engine.name not in DEFAULTS:
            return engine
        try:  # never in the way of a run: anything unexpected leaves the engine on its own default
            model, effort = self.choice(engine.name, scope)
        except Exception:  # noqa: BLE001
            return engine
        if not (NAME.match(model) and NAME.match(effort)):
            return engine
        chosen = copy.copy(engine)
        chosen.model, chosen.effort = model, effort
        return chosen
