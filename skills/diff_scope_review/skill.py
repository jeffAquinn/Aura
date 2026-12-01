"""Review a bounded unified diff for scope drift and obvious secret leakage."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

MAX_DIFF = 64_000
MAX_SCOPE_ITEMS = 100

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_GITHUB_TOKEN = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{22,}\b")
_AWS_ACCESS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_BEARER = re.compile(r"(?i)\b(?:authorization\s*:\s*)?bearer\s+[A-Za-z0-9._~+/=-]{16,}")
_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|password|secret|private[_-]?key|"
    r"aws[_-]?secret|gh[_-]?token)\b\s*[:=]\s*[\"']?([A-Za-z0-9_./+=-]{12,})"
)
_PLACEHOLDER = re.compile(r"(?i)(example|sample|test|dummy|fake|placeholder|changeme|replace|your[_-]?|<|\.\.\.)")


def _error(message: str, *, warnings: list[str] | None = None,
           secrets: list[str] | None = None) -> str:
    return json.dumps({
        "valid": False,
        "errors": [message],
        "warnings": warnings or [],
        "secrets_found": secrets or [],
    }, sort_keys=True)


def _parse_scope(value: object) -> tuple[list[str] | None, str | None]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None, "approved_scope must be a JSON array of exact relative file paths."
    if not isinstance(value, list) or not value or len(value) > MAX_SCOPE_ITEMS:
        return None, "approved_scope must be a non-empty JSON array of at most 100 paths."

    paths: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or "\x00" in item:
            return None, "approved_scope contains an invalid path."
        path = item.strip()
        pure = PurePosixPath(path)
        if path.startswith("/") or "\\" in path or ".." in pure.parts or pure == PurePosixPath("."):
            return None, f"approved_scope contains unsafe path: {path[:160]}"
        if path != str(pure) or path in paths:
            return None, f"approved_scope contains a duplicate or non-canonical path: {path[:160]}"
        paths.append(path)
    return paths, None


def _header_path(value: str) -> str | None:
    raw = value[4:].split("\t", 1)[0].strip()
    if raw == "/dev/null":
        return None
    if raw.startswith("a/") or raw.startswith("b/"):
        raw = raw[2:]
    pure = PurePosixPath(raw)
    if not raw or raw.startswith("/") or "\\" in raw or ".." in pure.parts or raw != str(pure):
        raise ValueError("the diff contains an unsafe or non-canonical file path")
    return raw


def _changed_paths(diff: str) -> tuple[set[str], str | None]:
    paths: set[str] = set()
    headers = 0
    for line in diff.splitlines():
        if line.startswith("--- ") or line.startswith("+++ "):
            headers += 1
            try:
                path = _header_path(line)
            except ValueError as exc:
                return set(), str(exc)
            if path is not None:
                paths.add(path)
    if headers < 2 or not paths:
        return set(), "diff must be a non-empty unified diff with file headers."
    return paths, None


def _secret_labels(diff: str) -> list[str]:
    found: list[str] = []
    for number, line in enumerate(diff.splitlines(), start=1):
        if not line.startswith("+") or line.startswith("+++"):
            continue
        content = line[1:]
        label: str | None = None
        if _PRIVATE_KEY.search(content):
            label = "private_key"
        elif _GITHUB_TOKEN.search(content):
            label = "github_token"
        elif _AWS_ACCESS_KEY.search(content):
            label = "aws_access_key"
        elif _BEARER.search(content):
            label = "bearer_token"
        else:
            match = _ASSIGNMENT.search(content)
            if match and not _PLACEHOLDER.search(match.group(2)):
                label = match.group(1).lower().replace("-", "_")
        if label:
            found.append(f"diff line {number}: {label}")
    return found


def run(args: dict) -> str:
    """Return JSON evidence; never read files, execute a diff, or mutate state."""
    scope, scope_error = _parse_scope(args.get("approved_scope"))
    if scope_error:
        return _error(scope_error)
    diff = args.get("diff")
    if not isinstance(diff, str) or not diff.strip() or "\x00" in diff or len(diff) > MAX_DIFF:
        return _error("diff must be a non-empty string of at most 64,000 characters.")

    changed, diff_error = _changed_paths(diff)
    if diff_error:
        return _error(diff_error)
    out_of_scope = sorted(changed - set(scope or ()))
    if out_of_scope:
        return _error("diff changes files outside approved_scope: " + ", ".join(out_of_scope)[:800])

    secrets = _secret_labels(diff)
    warnings = [] if args.get("evidence") else ["No verification evidence was supplied."]
    return json.dumps({
        "valid": not secrets,
        "errors": ["obvious secret pattern found in added diff lines"] if secrets else [],
        "warnings": warnings,
        "secrets_found": secrets,
    }, sort_keys=True)
