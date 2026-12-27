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


# Endings that name a file or an app, not a website, after "open …" (capabilities._FILE_EXTENSIONS and more;
# tests keep the two level).
NOT_A_SITE_ENDING = frozenset({
    "md", "markdown", "txt", "text", "csv", "tsv", "pdf", "json", "jsonl", "toml", "yaml", "yml", "log", "py", "swift",
    "js", "ts", "html", "xml", "rtf", "ini", "cfg", "sh", "app", "dmg", "pkg", "exe", "zip", "png", "jpg", "jpeg", "gif",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx", "key", "pages", "numbers",
})  # fmt: skip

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
    # Spoken browsing commands (2026-12-27), kept to the forms the skill itself reads. An address is a
    # scheme, "www." or a name with a site ending: a file or app ending ("open notes.txt", "Notes.app")
    # stays with the file tools, and "the dot net project" is no address. A link is named by its place.
    # The short moves count only as the whole request ("ok, go back please"), so "let's go back to the
    # plan" doesn't bring a browsing skill into the turn.
    "web_browsing": (
        r"(?:open|visit|go to|browse to|navigate to|take me to) (?:https?://\S+|www\.\S+"
        r"|(?!(?:the|a|an|my|this|that) +dot )[\w-]+(?:(?: +dot +|\.)[\w-]+)*(?: +dot +|\.)(?!(?:" + "|".join(sorted(
            NOT_A_SITE_ENDING)) + r")\b)[a-z]{2,24})"
        r"|(?:open|follow|click|tap)(?: on)? (?:the )?(?:(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth"
        r"|tenth|last|\d{1,3}(?:st|nd|rd|th)) link|link (?:number )?(?:\d{1,3}|one|two|three|four|five|six|seven|eight"
        r"|nine|ten))"
        r"|^(?:(?:ok|okay|now|please|hey aura|aura)\W+)*(?:go back a page|go back|back a page|read more|read on"
        r"|keep reading|continue reading|scroll down|page down|previous page|next page|next part|back to the top"
        r"|go to the top|scroll to the top)(?:\W+please)?(?=\W*$|\W*\n\n\[)"
    ),
}
# A skill that only names the next call of another tool is shown with that tool, when the turn has it.
# Seeing a tool grants nothing: its own floor and cards still decide each call.
PAIRED_TOOLS = {"skill_web_browsing": ("read_page",)}
# Skills whose purpose is made of everyday words ("open", "find", "back", "read more"): matching a
# request against those words would offer them for ordinary talk, so only their pattern above counts.
PATTERN_ONLY = frozenset({"web_browsing"})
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


def without_commands(text: str, installed: set[str]) -> str:
    """The request with any installed pattern-only skill's command taken out: "open pytest.org" is a
    browsing command, and the "test" inside its address is no reason to hand it to a Developer."""
    for name in sorted(PATTERN_ONLY & installed):
        text = re.sub(rf"\b(?:{_INTENTS[name]})\b", " ", text.strip(), flags=re.IGNORECASE)
    return text


def suggest(text: str, available: list[Capability]) -> set[str]:
    text = text.strip()
    terms = _terms(text)
    scores = []
    for row in available:
        name = row.name.removeprefix("skill_")
        if name == "neo_session_protocol":
            continue
        pattern = _INTENTS.get(name)
        score = 0 if name in PATTERN_ONLY else len(terms & _terms(row.purpose))
        if pattern and re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE):
            score += 99 if name in PATTERN_ONLY else 5  # its only way in: never lost to the cut at three
        if score >= 2:
            scores.append((-score, row.name))
    return {name for _, name in sorted(scores)[:3]}
