"""Small, deterministic gates for deciding when a user turn needs a path plan."""

from __future__ import annotations

import re

_EXPLICIT_PLAN = re.compile(
    r"(?im)^\s*(?:please\s+)?(?:plan\s*:|project\s*:|plan\s+mode\b|plan\s+(?=\S))"
    r"|\b(?:use|enter|switch\s+to)\s+plan\s+mode\b"
)
_MULTI_ARTIFACT = re.compile(
    r"\b(?:multiple|several|across)\s+(?:[\w-]+\s+){0,2}"
    r"(?:files?|folders?|documents?|repositories|repos|systems)\b"
    r"|\b(?:multi[- ]file|cross[- ]file|cross[- ]folder)\b",
    re.IGNORECASE,
)
_MULTI_SOURCE = re.compile(
    r"\b(?:multiple|several|different)\s+(?:independent\s+)?sources\b"
    r"|\bmulti[- ]source\b"
    r"|\b(?:compare|synthesize|reconcile)\b.{0,100}\b(?:sources|studies|papers|articles|reports|"
    r"datasets|documents|options|systems)\b",
    re.IGNORECASE,
)
_TRANSFORMATIVE = re.compile(
    r"\b(?:refactor|migrate|reorganize|architect(?:ure|ural)?|end[- ]to[- ]end|"
    r"long[- ]term project|build a new skill|audit the entire)\b",
    re.IGNORECASE,
)
_HIGH_RISK_CHANGE = re.compile(
    r"\b(?:delete|remove|overwrite|migrate|deploy|publish|change permissions|"
    r"rotate credentials|production rollout)\b"
    r"|\b(?:change|disable|grant|modify|weaken|remove)\b.{0,60}"
    r"\b(?:security|authentication|encryption|permissions|credentials|production)\b",
    re.IGNORECASE,
)
_SEQUENCED_ACTIONS = re.compile(
    r"\b(?:then|after that|before that|once .*? is done|first .*? then)\b",
    re.IGNORECASE,
)
_ACTION = re.compile(
    r"\b(?:read|search|compare|summari[sz]e|draft|write|create|update|edit|report|"
    r"review|verify|test|deploy|publish|send|delete|migrate|refactor)\b",
    re.IGNORECASE,
)
_FILE_PATH = re.compile(r"(?<!\w)[\w./-]+\.(?:py|swift|js|ts|tsx|jsx|md|toml|json|yaml|yml|sh)\b", re.IGNORECASE)


def has_explicit_plan_intent(request: str) -> bool:
    """Recognize deliberate plan commands while avoiding incidental mentions of plan mode."""
    return bool(_EXPLICIT_PLAN.search(request or ""))


def needs_path_plan(request: str) -> bool:
    """Return whether the request clearly needs multi-step structure or explicitly asks for it.

    Unclear conceptual requests stay in ordinary dialogue, where Aura can ask the user to choose a
    goal or clarify scope before proposing a path. This classifier only selects the planning call;
    it never approves a plan or any tool action.
    """
    text = " ".join((request or "").split())
    if not text:
        return False
    if has_explicit_plan_intent(text):
        return True
    if (_MULTI_ARTIFACT.search(text) or _MULTI_SOURCE.search(text)
            or _TRANSFORMATIVE.search(text) or _HIGH_RISK_CHANGE.search(text)):
        return True
    if len(_FILE_PATH.findall(text)) >= 2:
        return True
    return bool(_SEQUENCED_ACTIONS.search(text) and len(_ACTION.findall(text)) >= 2)
