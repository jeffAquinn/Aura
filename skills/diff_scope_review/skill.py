"""Review a bounded unified diff for scope drift and obvious secret leakage."""

from __future__ import annotations

import json
from pathlib import PurePosixPath

from difftools import parse_diff, secret_label

MAX_DIFF = 64_000
MAX_SCOPE_ITEMS = 100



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


def _secret_labels(added: list[tuple[str, int, str]]) -> list[str]:
    """Each added line holding a secret, as "path:line: kind" (the value is never shown)."""
    return [f"{path}:{line}: {label}" for path, line, text in added if (label := secret_label(text))]


def run(args: dict) -> str:
    """Return JSON evidence; never read files, execute a diff, or mutate state."""
    scope, scope_error = _parse_scope(args.get("approved_scope"))
    if scope_error:
        return _error(scope_error)
    diff = args.get("diff")
    if not isinstance(diff, str) or not diff.strip() or "\x00" in diff or len(diff) > MAX_DIFF:
        return _error("diff must be a non-empty string of at most 64,000 characters.")

    try:  # the shared parser counts hunk lines, so a removed "-- note" is never read as a header
        files, added, _ = parse_diff(diff)
    except ValueError as exc:
        return _error(str(exc))
    changed = set(files)
    out_of_scope = sorted(changed - set(scope or ()))
    if out_of_scope:
        return _error("diff changes files outside approved_scope: " + ", ".join(out_of_scope)[:800])

    secrets = _secret_labels(added)
    warnings = [] if args.get("evidence") else ["No verification evidence was supplied."]
    return json.dumps({
        "valid": not secrets,
        "errors": ["obvious secret pattern found in added diff lines"] if secrets else [],
        "warnings": warnings,
        "secrets_found": secrets,
    }, sort_keys=True)
