"""Workflow-loop W8a: a spec's requirements mapped to diff locations (Review).

Deterministic and offline: it finds where a requirement's names (backticked terms, paths and code
identifiers) appear in the diff's added lines. "touched" means a name appears there; whether the
requirement is met is the reviewer's call."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

from difftools import parse_diff

MAX_SPEC = 16_000
MAX_DIFF = 64_000
MAX_REQUIREMENTS = 40
MAX_LOCATIONS = 10

ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+(.*\S)")
NORMATIVE = re.compile(r"(?i)\b(must|should|shall|never|always)\b")
TICKED = re.compile(r"`([^`]+)`")
IDENTIFIER = re.compile(r"\b(?:[A-Za-z]\w*_\w+|[a-z]+[A-Z]\w*|[A-Z][a-z]+[A-Z]\w*|[A-Z]{2,}\w*)\b")
PATH = re.compile(r"\b[\w-]+(?:/[\w.-]+)+|\b[\w-]+\.(?:py|swift|md|toml|json|sh|ts|js)\b")


def requirements(spec: str) -> list[str]:
    found: list[str] = []
    for raw in spec.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        item = ITEM.match(raw)
        text = item.group(1) if item else raw.strip() if NORMATIVE.search(raw) else ""
        if text and text not in found:
            found.append(text)
    return found[:MAX_REQUIREMENTS]


def names(requirement: str) -> set[str]:
    ticked = {t.strip() for t in TICKED.findall(requirement)}
    plain = TICKED.sub(" ", requirement)
    return {n for n in ticked | set(PATH.findall(plain)) | set(IDENTIFIER.findall(plain)) if len(n) >= 3}


def _invalid(message: str) -> str:
    return json.dumps({"valid": False, "errors": [message], "warnings": [], "summary": f"Not reviewed: {message}"},
                      sort_keys=True)


def run(args: dict) -> str:
    spec, diff = args.get("spec"), args.get("diff")
    if not isinstance(spec, str) or not spec.strip() or len(spec) > MAX_SPEC:
        return _invalid(f"spec must be non-empty text of at most {MAX_SPEC} characters.")
    if not isinstance(diff, str) or not diff.strip() or len(diff) > MAX_DIFF:
        return _invalid(f"diff must be non-empty text of at most {MAX_DIFF} characters.")
    try:
        files, added, _ = parse_diff(diff)
    except ValueError as error:
        return _invalid(str(error))

    listed = [{"id": f"R{i}", "text": text} for i, text in enumerate(requirements(spec), 1)]
    coverage, named_files = [], set()
    for requirement in listed:
        wanted = names(requirement["text"])
        hits: list[str] = []
        for path, line, text in added:
            if any(n in text or n in path for n in wanted):
                named_files.add(path)
                if len(hits) < MAX_LOCATIONS:
                    hits.append(f"{path}:{line}")
        for path in files:  # a file named outright counts even with no added lines (a deletion)
            if any(n == path or n == PurePosixPath(path).name for n in wanted):
                named_files.add(path)
        status = "no_names" if not wanted else "touched" if hits else "untouched"
        coverage.append({"requirement": requirement["id"], "names": sorted(wanted), "locations": hits, "status": status})

    unnamed = [p for p in files if p not in named_files]
    warnings = [f"{c['requirement']} is untouched: none of its names appear in the diff." for c in coverage
                if c["status"] == "untouched"]
    warnings += [f"{c['requirement']} names nothing traceable; put a file, function or term in backticks." for c in coverage
                 if c["status"] == "no_names"]
    if not listed:
        warnings.append("No requirements were found: use list items or must/should/never lines.")
    lines = ["# Spec review", "", f"{len(listed)} requirements, {len(files)} changed files.", ""]
    lines += [f"- {c['requirement']} {c['status']}: {', '.join(c['locations'][:3]) or '—'}" for c in coverage[:20]]
    if unnamed:
        lines += ["", "Changed but named by no requirement: " + ", ".join(unnamed[:10])]
    lines += ["", "Touched means a requirement's names appear in the diff; whether it is met is the reviewer's call."]
    return json.dumps({"valid": True, "errors": [], "warnings": warnings, "requirements": listed, "coverage": coverage,
                       "changed_files_no_requirement_names": unnamed,
                       "summary": "\n".join(lines[:40])}, sort_keys=True)
