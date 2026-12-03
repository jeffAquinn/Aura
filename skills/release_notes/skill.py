"""Workflow-loop W8a: release notes drafted from the reviewed diff (Ship).

It drafts text only. It never commits, pushes, or adds attribution lines, and it says nothing about
review or verification unless that evidence was supplied."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

MAX_DIFF = 64_000
MAX_TITLE = 300
MAX_SUBJECT = 72
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
TEST_FILE = re.compile(r"(?:^|/)(?:tests?|Tests)/|(?:^|/)test_[^/]*\.py$|_test\.py$|Tests?\.swift$")
AREAS = (("Docs", re.compile(r"^docs/|\.md$")), ("App", re.compile(r"^app/")), ("Skills", re.compile(r"^skills/")),
         ("Scripts", re.compile(r"^scripts/")), ("Code", re.compile(r"^src/")))
NOT_IMPERATIVE = re.compile(r"^(?:\w+ed|\w+ing|\w+[^su]s)$")
IMPERATIVE_ANYWAY = frozenset({"embed", "need", "feed", "seed", "speed", "proceed", "exceed", "succeed", "shed",
                               "bring", "string", "ping", "ring", "sing", "swing", "spring", "wing"})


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


def counts(diff: str) -> list[dict]:
    """Each changed file with its added and removed lines, in diff order."""
    files, added, removed = parse_diff(diff)
    table = {path: {"path": path, "added": 0, "removed": 0} for path in files}
    for path, _, _ in added:
        table[path]["added"] += 1
    for path, _ in removed:
        table[path]["removed"] += 1
    return list(table.values())


def _verdicts(value: object) -> dict[str, str] | None:
    if value in (None, ""):
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        return None
    return {k.strip(): v.strip().upper() for k, v in value.items()}


def _subject(title: str) -> str:
    text = re.sub(r"\s+", " ", title).strip().rstrip(".")
    text = text[:1].upper() + text[1:]
    if len(text) > MAX_SUBJECT:
        head = text[:MAX_SUBJECT + 1]
        clause = max(head.rfind(", "), head.rfind("; "), head.rfind(" — "), head.rfind(" - "))
        text = head[:clause] if clause >= 20 else head[:MAX_SUBJECT].rsplit(" ", 1)[0]  # a whole clause, else words
    return text


def _invalid(message: str) -> str:
    return json.dumps({"valid": False, "errors": [message], "warnings": [], "summary": f"Not drafted: {message}"},
                      sort_keys=True)


def run(args: dict) -> str:
    diff, title = args.get("diff"), args.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        return _invalid(f"title must be non-empty text of at most {MAX_TITLE} characters.")
    if not isinstance(diff, str) or not diff.strip() or len(diff) > MAX_DIFF:
        return _invalid(f"diff must be non-empty text of at most {MAX_DIFF} characters.")
    verdicts = _verdicts(args.get("verdicts"))
    if verdicts is None:
        return _invalid("verdicts must be a JSON object such as {\"Smith\": \"PASS\"}.")
    evidence = args.get("check_evidence") or ""
    if not isinstance(evidence, str):
        return _invalid("check_evidence must be text.")
    evidence = evidence.strip()
    try:
        files = counts(diff)
    except ValueError as error:
        return _invalid(str(error))

    subject = _subject(title)
    warnings: list[str] = []
    first = subject.split(" ", 1)[0].lower()
    if NOT_IMPERATIVE.match(first) and first not in IMPERATIVE_ANYWAY:
        warnings.append("Write the subject in the imperative (\"Fix\", not \"Fixed\" or \"Fixes\").")
    blocked = sorted(name for name, verdict in verdicts.items() if verdict != "PASS")
    if blocked:
        warnings.append("Not ready to ship: " + ", ".join(f"{n} {verdicts[n]}" for n in blocked) + ".")
    if not verdicts:
        warnings.append("No reviewer verdicts were supplied.")
    if not evidence:
        warnings.append("No check evidence was supplied.")
    draft = bool(blocked) or not verdicts or not evidence

    tests: list[dict] = []
    grouped: dict[str, list[dict]] = {}
    for f in files:
        if TEST_FILE.search(f["path"]):
            tests.append(f)
        else:
            area = next((name for name, rule in AREAS if rule.search(f["path"])), "Other")
            grouped.setdefault(area, []).append(f)

    def listing(items: list[dict]) -> str:
        return ", ".join(f"{f['path']} (+{f['added']} −{f['removed']})" for f in items)

    body = [f"- {area}: {listing(items)}" for area, items in grouped.items()]
    if tests:
        body.append(f"- Tests: {listing(tests)}")
    body.append("")
    if draft:
        body.append("Draft: not reviewed. Confirm the verdicts and the check before using these notes.")
    else:
        body.append("Reviewed: " + ", ".join(f"{name} {verdicts[name]}" for name in sorted(verdicts)))
        body.append("Verified: " + evidence.splitlines()[0][:200])
    added, removed = sum(f["added"] for f in files), sum(f["removed"] for f in files)
    changelog = f"- {subject} ({len(files)} files, +{added} −{removed})"
    summary = "\n".join(["# Release notes", "", subject, "", *body, "", "## Changelog", changelog][:40])
    return json.dumps({"valid": True, "errors": [], "warnings": warnings, "draft": draft, "subject": subject,
                       "files": files, "body": "\n".join(body), "changelog": changelog, "summary": summary},
                      sort_keys=True)
