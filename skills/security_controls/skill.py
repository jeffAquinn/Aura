"""Workflow-loop W8a: the Aura security controls a diff touches (Review).

A fixed catalog, matched against the diff's added lines and paths. It lists what applies and what
evidence is missing; Smith (security and scope) and the user judge. Secrets are named by kind and
location only, never echoed."""

from __future__ import annotations

import json
import re

from difftools import parse_diff, secret_label

MAX_DIFF = 64_000
MAX_LOCATIONS = 10

# (id, name, path pattern, added-line pattern, needs Aura's architect review: CLAUDE.md's rule)
CATALOG = (
    ("shell", "Running programs (subprocess, shell)", None,
     r"\bsubprocess\b|\bos\.(?:system|popen|exec\w*|spawn\w*)\b|shell\s*=\s*True|\bProcess\(\)|\bNSTask\b", False),
    ("file_paths", "File paths and links (O_NOFOLLOW, the scope)", None,
     (r"\bO_NOFOLLOW\b|\bos\.(?:open|replace|rename|unlink|symlink|readlink|chmod)\b|\bshutil\.(?:rmtree|copytree|move)\b"
      r"|\.(?:unlink|rename|symlink_to|resolve)\(|\b(?:tarfile|zipfile)\b|\bextractall\("), False),
    ("network", "Network egress", None,
     r"\b(?:requests|httpx|urllib|aiohttp|socket)\.|https?://|\bURLSession\b|\bcurl\b|--network\b", False),
    ("secrets", "Secrets and tokens", None,
     r"(?i)\b(?:token|secret|password|api[_-]?key|credential)s?\b", False),
    ("governor", "Security Governor, approvals and the Integrity Rule", r"(?:^|/)governor/|approval|integrity",
     r"(?i)security governor|approval card|integrity rule|\bdefault(?:s)? to deny\b", True),
    ("keychain", "Keychain", r"(?i)keychain", r"(?i)\bkeychain\b|\bSecItem\w*|\bkSec\w+", True),
    ("sandbox", "Sandbox and container mounts", r"(?:^|/)(?:sandbox|container)[^/]*$|(?:^|/)developer/engines\.py$",
     r"(?i)\bmounts?\b|--mount\b|\bread_only\b|\bdocker\b|\bpodman\b|\bcontainer\.run\b", True),
    ("permissions", "Tool permissions, connections and macOS grants", r"(?:^|/)connections?[^/]*$",
     (r"\ballowedTools\b|\bdisallowedTools\b|--permission-mode\b|\bdontAsk\b|\bCG(?:Request|Preflight)\w+Access\b"
      r"|\bmcp__\w+"), True),
    ("dynamic_code", "Dynamic code and unsafe loading", None,
     r"\b(?:eval|exec)\(|\bpickle\.|\byaml\.load\(|\bmarshal\.loads?\(|\b__import__\(", False),
    ("routes", "Server routes and authentication", None,
     r"@\w+\.(?:get|post|put|delete|patch)\(|\bAPIRouter\b|(?i:\bauthorization\b)", False),
)
RULES = tuple((cid, name, re.compile(path) if path else None, re.compile(line), architect)
              for cid, name, path, line, architect in CATALOG)
DANGEROUS = re.compile(r"\b(?:eval|exec)\(|\bpickle\.loads?\(|\byaml\.load\(|\bmarshal\.loads?\(|shell\s*=\s*True")
TEST_FILE = re.compile(r"(?:^|/)(?:tests?|Tests)/|(?:^|/)test_[^/]*\.py$|_test\.py$|Tests?\.swift$")


def _invalid(message: str) -> str:
    return json.dumps({"valid": False, "errors": [message], "warnings": [], "summary": f"Not reviewed: {message}"},
                      sort_keys=True)


def run(args: dict) -> str:
    diff = args.get("diff")
    if not isinstance(diff, str) or not diff.strip() or len(diff) > MAX_DIFF:
        return _invalid(f"diff must be non-empty text of at most {MAX_DIFF} characters.")
    try:
        files, added, _ = parse_diff(diff)
    except ValueError as error:
        return _invalid(str(error))

    tests_changed = [p for p in files if TEST_FILE.search(p)]
    code_files = [p for p in files if p not in tests_changed]  # tests may mock anything; they trigger no control
    code_added = [row for row in added if row[0] not in tests_changed]
    controls, gaps = [], []
    for cid, name, path_rule, line_rule, architect in RULES:
        hits = [p for p in code_files if path_rule and path_rule.search(p)]
        hits += [f"{path}:{line}" for path, line, text in code_added if line_rule.search(text)]
        if hits:
            controls.append({"id": cid, "name": name, "locations": hits[:MAX_LOCATIONS], "architect": architect})
            if not tests_changed:
                gaps.append(f"{name}: touched, but no test file changed in this diff.")
    for path, line, text in added:
        if call := DANGEROUS.search(text):
            gaps.append(f"dangerous call at {path}:{line}: {call.group(0)}")
        if label := secret_label(text):
            gaps.append(f"possible secret value ({label}) at {path}:{line} (not shown)")

    architect = any(c["architect"] for c in controls)
    lines = ["# Security review", "", f"{len(files)} changed files; {len(tests_changed)} test files.", ""]
    lines += [f"- {c['name']}: {', '.join(c['locations'][:3])}" for c in controls] or ["- No listed control is touched."]
    if gaps:
        lines += ["", "## Gaps"] + [f"- {g}" for g in gaps[:12]]
    if architect:
        lines += ["", "Aura's architect review is required before this is tagged (CLAUDE.md)."]
    lines += ["", "A fixed catalog matched against the diff: it lists what applies; Smith and the user judge."]
    return json.dumps({"valid": True, "errors": [], "warnings": [] if controls else ["No listed control is touched."],
                       "controls": controls, "gaps": gaps, "tests_changed": tests_changed,
                       "architect_review_required": architect, "summary": "\n".join(lines[:40])}, sort_keys=True)
