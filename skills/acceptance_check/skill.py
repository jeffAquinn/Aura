"""Workflow-loop W8a: the agreed check as a defined record (Plan and Check first).

The skill never runs the check. It says what kind of check it is, what Verify must record about
it, and what would make it unusable; Aura's server runs the check itself (W4)."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

MAX_TEXT = 2_000  # the goal and the check each
MAX_SCOPE = 100

# A runner word must stand alone: "Shows…" is not `sh`, and "make sure" is prose, not `make`.
RUNNERS = re.compile(r"^(?:(?:uv|uvx|pytest|python3?|npm|npx|pnpm|yarn|node|swift|xcodebuild|make|cargo|go|bash|sh|zsh"
                     r"|ruff|mypy)(?=\s|$)(?!\s+sure\b)|scripts/|\./|bin/)")
VAGUE = re.compile(r"(?i)\b(works?|working|looks? (?:good|right|fine|ok)|is fine|seems? (?:to work|fine|ok)"
                   r"|no (?:errors|issues|problems)|should work|done)\b")
OBSERVABLE = re.compile(r"(?i)\b(shows?|appears?|returns?|exits?|prints?|logs?|records?|opens?|greys? out|refuses?"
                        r"|blocks?|within \d+|equals?|contains?|reads?)\b")
COMMIT = re.compile(r"(?:\||&&|;)\s*git\s+(?:commit|push)\b")
LIVE = re.compile(r"(?i)(?:-m\s+[\"']?live\b|--live\b|https?://(?!(?:localhost|127\.0\.0\.1)\b))")
PATHLIKE = re.compile(r"[\w./-]*(?:/|\.py\b|\.swift\b|\.sh\b)[\w./-]*")


def _scope(value: object) -> tuple[list[str], str | None]:
    if value in (None, ""):
        return [], None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return [], "scope must be a JSON array of relative file paths."
    if not isinstance(value, list) or len(value) > MAX_SCOPE or not all(isinstance(p, str) and p.strip() for p in value):
        return [], "scope must be a JSON array of at most 100 relative file paths."
    return [p.strip() for p in value], None


def _names(path: str) -> set[str]:
    """What a check may call a scoped file: its path, its name, its stem, or its test's stem."""
    pure = PurePosixPath(path)
    stem = pure.stem.removeprefix("test_")
    return {path, pure.name, stem, f"test_{stem}"} - {""}


def _summary(record: dict) -> str:
    lines = ["# Acceptance check", "", f"- Kind: {record['kind']}", f"- Ready: {'yes' if record['ready'] else 'no'}"]
    if record["command"]:
        lines.append(f"- Command: `{record['command']}`")
    lines += ["", "## Verify must record"] + [f"- {item}" for item in record["evidence_required"]]
    if record["problems"]:
        lines += ["", "## Problems"] + [f"- {p}" for p in record["problems"]]
    if record["warnings"]:
        lines += ["", "## Warnings"] + [f"- {w}" for w in record["warnings"]]
    lines += ["", "This describes the check; it doesn't run it or judge the work."]
    return "\n".join(lines[:40])


def _invalid(message: str) -> str:
    return json.dumps({"valid": False, "errors": [message], "warnings": [], "summary": f"Not checked: {message}"},
                      sort_keys=True)


def run(args: dict) -> str:
    goal, check = args.get("goal", ""), args.get("check", "")
    if not isinstance(goal, str) or not isinstance(check, str):
        return _invalid("goal and check must be text.")
    if len(check) > MAX_TEXT or len(goal) > MAX_TEXT:
        return _invalid(f"goal and check must each be at most {MAX_TEXT} characters.")
    scope, error = _scope(args.get("scope"))
    if error:
        return _invalid(error)

    text = re.sub(r"(?i)^\s*check\s*:\s*", "", check).strip()
    ticked = re.findall(r"`([^`]+)`", text)
    candidate = ticked[0].strip() if ticked else text  # a backticked command, else the whole line
    command = candidate if RUNNERS.match(candidate) else text if RUNNERS.match(text) else ""
    kind = "missing" if not text else "command" if command else "scenario"
    problems: list[str] = []
    warnings: list[str] = [] if goal.strip() else ["No goal was given; say what the check proves."]

    if kind == "missing":
        problems.append("No check was given, so Verify can never complete (A1).")
    elif kind == "scenario":
        if VAGUE.search(text) and not OBSERVABLE.search(text):
            problems.append("The check is vague: name what is seen, returned or recorded, not that it 'works'.")
    else:
        if COMMIT.search(command):
            problems.append("A test command must not be chained into a commit or push.")
        paths = [p for p in PATHLIKE.findall(command) if not RUNNERS.fullmatch(p)]
        named = [p for p in paths if "test" in p or p.endswith((".py", ".swift"))]
        if scope and named and not any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", command)
                                       for path in scope for name in _names(path)):
            problems.append("The command names no file or test in the ticket's scope.")
        if not named:
            warnings.append("The command runs a broad suite; name the focused test too, so a failure points somewhere.")
    if LIVE.search(text):
        problems.append("The check uses live services or the network; it needs the user's go-ahead first.")

    evidence = (["the command's exit code (0 to pass)", "an excerpt of its output",
                 "a first run that fails for the right reason (Check first)", "the revision it ran against"]
                if kind == "command" else
                ["what was observed, step by step", "a first observation showing it absent (Check first)",
                 "the revision it was observed on"])
    record = {"valid": True, "errors": [], "kind": kind, "command": command, "evidence_required": evidence,
              "problems": problems, "warnings": warnings, "ready": kind != "missing" and not problems}
    record["summary"] = _summary(record)
    return json.dumps(record, sort_keys=True)
