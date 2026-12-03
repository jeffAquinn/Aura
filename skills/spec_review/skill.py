"""Workflow-loop W8a: a spec's requirements mapped to diff locations (Review).

Deterministic and offline: it finds where a requirement's names (backticked terms, paths and code
identifiers) appear in the diff's added lines. "touched" means a name appears there; whether the
requirement is met is the reviewer's call."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

MAX_SPEC = 16_000
MAX_DIFF = 64_000
MAX_REQUIREMENTS = 40
MAX_LOCATIONS = 10

ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+(.*\S)")
NORMATIVE = re.compile(r"(?i)\b(must|should|shall|never|always)\b")
TICKED = re.compile(r"`([^`]+)`")
IDENTIFIER = re.compile(r"\b(?:[A-Za-z]\w*_\w+|[a-z]+[A-Z]\w*|[A-Z][a-z]+[A-Z]\w*|[A-Z]{2,}\w*)\b")
PATH = re.compile(r"\b[\w-]+(?:/[\w.-]+)+|\b[\w-]+\.(?:py|swift|md|toml|json|sh|ts|js)\b")
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _safe_path(header: str) -> str | None:
    raw = header[4:].split("\t", 1)[0].strip()
    if PurePosixPath(raw).parts == ("/", "dev", "null"):  # a diff header for an added or deleted file
        return None
    raw = raw[2:] if raw.startswith(("a/", "b/")) else raw
    pure = PurePosixPath(raw)
    if not raw or raw.startswith("/") or "\\" in raw or ".." in pure.parts or raw != str(pure):
        raise ValueError("the diff contains an unsafe or non-canonical file path")
    return raw


def parse_diff(diff: str) -> tuple[list[str], list[tuple[str, int, str]], list[tuple[str, str]]]:
    """Changed files; each added line as (path, new line number, text); each removed line as (path, text).

    Inside a hunk, the @@ header's line counts decide what is a body line, so a removed "-- note" or an
    added "++ x" is never read as a file header. A deleted file is named by its old path."""
    files: list[str] = []
    added: list[tuple[str, int, str]] = []
    removed: list[tuple[str, str]] = []
    old_path = path = None
    line = old_left = new_left = 0
    for raw in diff.splitlines():
        if old_left > 0 or new_left > 0:
            if path is None:
                raise ValueError("diff has a hunk before its file headers.")
            if raw.startswith("+"):
                added.append((path, line, raw[1:]))
                line, new_left = line + 1, new_left - 1
            elif raw.startswith("-"):
                removed.append((path, raw[1:]))
                old_left -= 1
            elif not raw.startswith("\\"):  # context (a "\ No newline" marker counts for neither side)
                line, old_left, new_left = line + 1, old_left - 1, new_left - 1
        elif raw.startswith("--- "):
            old_path = _safe_path(raw)
        elif raw.startswith("+++ "):
            path = _safe_path(raw) or old_path
            if path and path not in files:
                files.append(path)
        elif (hunk := HUNK.match(raw)) is not None:
            old_left = int(hunk.group(1) or 1)
            line, new_left = int(hunk.group(2)), int(hunk.group(3) or 1)
    if not files:
        raise ValueError("diff must be a unified diff with file headers.")
    return files, added, removed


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


def _scope(value: object) -> list[str] | None:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        return None
    return [p.strip() for p in value]


def _invalid(message: str) -> str:
    return json.dumps({"valid": False, "errors": [message], "warnings": [], "summary": f"Not reviewed: {message}"},
                      sort_keys=True)


def run(args: dict) -> str:
    spec, diff = args.get("spec"), args.get("diff")
    if not isinstance(spec, str) or not spec.strip() or len(spec) > MAX_SPEC:
        return _invalid(f"spec must be non-empty text of at most {MAX_SPEC} characters.")
    if not isinstance(diff, str) or not diff.strip() or len(diff) > MAX_DIFF:
        return _invalid(f"diff must be non-empty text of at most {MAX_DIFF} characters.")
    scope = _scope(args.get("scope"))
    if scope is None:
        return _invalid("scope must be a JSON array of relative file paths.")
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

    outside = [p for p in files if p not in scope] if scope else []
    unnamed = [p for p in files if p not in named_files]
    warnings = [f"{c['requirement']} is untouched: none of its names appear in the diff." for c in coverage
                if c["status"] == "untouched"]
    warnings += [f"{c['requirement']} names nothing traceable; put a file, function or term in backticks." for c in coverage
                 if c["status"] == "no_names"]
    if not listed:
        warnings.append("No requirements were found: use list items or must/should/never lines.")
    lines = ["# Spec review", "", f"{len(listed)} requirements, {len(files)} changed files.", ""]
    lines += [f"- {c['requirement']} {c['status']}: {', '.join(c['locations'][:3]) or '—'}" for c in coverage[:20]]
    if outside:
        lines += ["", "Outside the scope: " + ", ".join(outside[:10])]
    if unnamed:
        lines += ["", "Changed but named by no requirement: " + ", ".join(unnamed[:10])]
    lines += ["", "Touched means a requirement's names appear in the diff; whether it is met is the reviewer's call."]
    return json.dumps({"valid": True, "errors": [], "warnings": warnings, "requirements": listed, "coverage": coverage,
                       "files_outside_scope": outside, "changed_files_no_requirement_names": unnamed,
                       "summary": "\n".join(lines[:40])}, sort_keys=True)
