"""Turn-local routing over the loaded Workshop inventory. No execution or permission changes."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aura.capabilities import Capability


def command(text: str) -> tuple[str, str] | None:
    head, *rest = text.split(maxsplit=1) or [""]
    if not re.fullmatch(r"/[a-zA-Z][a-zA-Z0-9_-]{0,39}", head):
        return None
    body = rest[0].strip() if rest else ""
    return "skill_" + head[1:].lower().replace("-", "_"), body


def direct_arguments(fields: list[str], body: str) -> dict[str, str] | None:
    """Only dispatch directly when the user supplied unambiguous arguments."""
    if body.startswith("{"):
        try:
            obj = json.loads(body)
        except ValueError:
            return None
        if (
            isinstance(obj, dict)
            and obj.keys() == set(fields)
            and all(isinstance(v, str) for v in obj.values())
        ):
            return obj
        return None
    if fields == ["path"] and re.fullmatch(r"[^\s]+\.pdf", body, re.IGNORECASE):
        return {"path": body}
    if len(fields) == 1 and fields[0] in {"text", "diff"}:
        return {fields[0]: body}
    return None


# Common paraphrases that share few words with a manifest. New skills also participate
# through the vocabulary of their approved purpose, without a code change.
_INTENTS = {
    "resolve_contradictions": r"contradict\w*|inconsistenc(?:y|ies)|conflicting (?:instructions|requirements|constraints)|obstructive code|incompatible requirements",
    "resolve_why": r"root intent|underlying purpose|clarify (?:the )?(?:goal|intent|requirements)|why behind",
    "diagnosing_bugs": r"debug\w*|diagnos\w*|crash(?:es|ed|ing)?|regression|(?:explain|reproduce|track down|isolate|investigate) (?:a |the |this )?bug",
    "pdf_text": r"(?:extract|read|summari[sz]e|parse|pull)\b.{0,90}\bpdfs?",
    "to_tickets": r"(?:into|create|write|draft) (?:implementation )?tickets",
    "unslop": r"remove (?:the )?(?:fluff|filler)|tighten (?:this|the) (?:writing|prose)|less robotic",
    "synthesize": r"recurring themes|common threads|cross.reference (?:the )?notes",
    "release_notes": r"changelog|what changed in this release",
    "diff_scope_review": r"scope creep|out.of.scope changes",
    "spec_review": r"compare (?:the )?(?:diff|changes|implementation) (?:to|against|with) (?:the )?spec(?:ification)?",
    "model_context_guard": r"context (?:window|budget|overflow)|token budget",
    "security_controls": r"security (?:impact|review) (?:of|for|on) (?:this |the )?(?:patch|diff)",
    "domain_modeling": r"domain model|build (?:a |the )?glossary",
    "grill_with_docs": r"interview me|clarify (?:the )?requirements (?:using|from) (?:the )?docs",
    "wayfinder": r"decision map|where (?:do|should) (?:i|we) start",
    "implement_spec": r"implement (?:this |the )?(?:approved )?spec(?:ification)?",
    "acceptance_check": r"acceptance criteria|verify (?:this |the )?ticket",
    "retro": r"retrospective|lessons learned",
    "handoff": r"hand (?:this )?off|next session",
    "fullstack_implementer": r"approved developer handoff",
    "vault_integrity": r"verify (?:the )?(?:checksum|file integrity)",
}
_IGNORE = {
    "this",
    "that",
    "from",
    "with",
    "into",
    "about",
    "what",
    "which",
    "would",
    "could",
    "please",
    "skill",
    "skills",
    "using",
    "your",
    "their",
    "supplied",
    "approved",
    "explicit",
    "create",
    "review",
    "report",
    "check",
    "change",
    "file",
    "vault",
    "user",
    "task",
    "project",
}


def _terms(text: str) -> set[str]:
    return {
        word.removesuffix("s")
        for word in re.findall(r"[a-z]{4,}", text.lower())
        if word not in _IGNORE
    }


def suggest(text: str, available: list[Capability]) -> set[str]:
    terms = _terms(text)
    scores = []
    for row in available:
        name = row.name.removeprefix("skill_")
        if name == "neo_session_protocol":
            continue
        pattern = _INTENTS.get(name)
        score = len(terms & _terms(row.purpose))
        if pattern and re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE):
            score += 5
        if score >= 2:
            scores.append((-score, row.name))
    return {name for _, name in sorted(scores)[:3]}
