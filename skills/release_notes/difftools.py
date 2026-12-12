"""Diff parsing and secret patterns shared by five of Aura's skills (skills-audit-plan.md Step 4a).

The one source is skills/_shared/difftools.py. release_notes, security_controls, spec_review,
diff_scope_review and handoff each carry a byte-identical copy in their own folder, inside their own
hash, and import it from there (tests/test_skill_shared_module.py keeps the copies equal). Standard
library only; nothing here reads files, runs commands or uses the network."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

# Secret values with a recognisable shape, in the order a line is labelled by.
TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("tavily_key", re.compile(r"\btvly-[A-Za-z0-9_-]{10,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("api_key", re.compile(r"(?i)\bsk-[a-z0-9_-]{8,}")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}")),
)
LABELS = (r"(api[_ -]?key|access[_-]?token|auth[_-]?token|token|password|secret|private[_-]?key|"
          r"aws[_-]?secret|gh[_-]?token)\b")
# A labelled value, for detection ("api_key = ...", "SLACK_BOT_TOKEN=..."): the label may follow an
# underscore. The value is a quoted literal of 12 or more characters, or an unquoted one (a JWT, an
# all-letters password) that isn't a call or an index ("per_token = kv_bytes_per_token(...)").
ASSIGNMENT = re.compile(
    r"(?i)(?<![A-Za-z0-9])" + LABELS + r"\s*[:=]\s*"
    r"(?:[\"']([^\"'\s]{12,})[\"']|([A-Za-z0-9_./+=-]{12,})(?![A-Za-z0-9_./+=(\[-]))")  # never shortened
# An unquoted value that reads as code, not a secret: a snake_case name or a dotted name with no digit
# ("refreshed.access_token", "os.environ"). "CorrectHorseBatteryStaple" and a JWT are not code.
CODE = re.compile(r"[A-Za-z_]+(?:\.[A-Za-z_]+)+|[a-z]+(?:_[a-z]+)+")
# A placeholder value ("example-token", "your_key", "<key>", "..."): its word stands alone, so a real
# value that only contains one ("contest-9f8e", "Latest2024") is still a secret.
PLACEHOLDER = re.compile(
    r"(?i)(?<![a-z])(example|sample|test|dummy|fake|placeholder|changeme|replace|your)(?![a-z])|<|\.\.\.")
# For redaction: any labelled value however short, the label glued to anything ("PGPASSWORD=hunter2").
LABELLED = re.compile(r"(?i)" + LABELS + r"(\s*[:=]\s*)[^\s,;]+")


def safe_path(header: str) -> str | None:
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
            old_path = safe_path(raw)
        elif raw.startswith("+++ "):
            path = safe_path(raw) or old_path
            if path and path not in files:
                files.append(path)
        elif (hunk := HUNK.match(raw)) is not None:
            old_left = int(hunk.group(1) or 1)
            line, new_left = int(hunk.group(2)), int(hunk.group(3) or 1)
    if not files:
        raise ValueError("diff must be a unified diff with file headers.")
    return files, added, removed


def secret_label(text: str) -> str | None:
    """The kind of secret value on one line ("github_token", "password", ...), or None."""
    for label, pattern in TOKENS:
        if pattern.search(text):
            return label
    for match in ASSIGNMENT.finditer(text):
        quoted, bare = match.group(2), match.group(3)
        if PLACEHOLDER.search(quoted or bare) or (bare and CODE.fullmatch(bare)):
            continue
        return re.sub(r"[ -]", "_", match.group(1).lower())
    return None


def redact(text: str) -> str:
    """The text with every secret value replaced by "[redacted]": each token shape, and each labelled
    value however short (a placeholder included: redacting too much is safe)."""
    text = LABELLED.sub(lambda m: m.group(1) + m.group(2) + "[redacted]", text)
    for _, pattern in TOKENS:
        text = pattern.sub("[redacted]", text)
    return text
