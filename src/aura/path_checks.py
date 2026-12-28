"""A path step's check: proof that the step did what it set out to do (the Creative Process, T1).

Spec: Aura/docs/specs/creative-process-path-design.md, decision D9 (the user, 2026-12-04). A check is
one of a few fixed kinds, and code runs it, never the model:

- `file_exists {path}`: the file or folder is in the Vault;
- `contains {path, text}`: the file holds the text (any letter case);
- `count_at_least {pattern, n}`: the step's tool result matches `pattern` at least `n` times;
- `tool_ok {}`: the step's tool returned a result that isn't a refusal or an error (the default);
- `python {code}`: an assertion in the sandbox. run_python's floor is `ask`, so it runs code only with
  the user's OK; until it has its own card (a question for Aura), a python check is unproven. Code that
  only asserts that one Vault path exists is read, not run, and becomes `file_exists`;
- `judged {says}`: nothing code can prove; `says` is what the user will look at. It is shown as unproven, never as passed.

Files are read through the Vault, so a check never reaches outside it, and work Neo asked for never
reads personal data (personal_data.py). A check never raises: a problem is a failed or unproven
result with its reason.
"""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from typing import Any

from aura import personal_data

KINDS = ("file_exists", "contains", "count_at_least", "tool_ok", "python", "judged")
FIELDS = {"file_exists": ("path",), "contains": ("path", "text"), "count_at_least": ("pattern",), "python": ("code",)}
LIMITS = {"path": 300, "text": 300, "pattern": 200, "code": 2_000, "says": 200}
MAX_N = 10_000
MAX_READ = 2_000_000  # bytes of a file a check reads
MAX_SEARCH = 50_000  # characters of a tool result a pattern searches: a plain pattern stays under a second
# How a tool's plain-text refusal or failure begins (its errors proper never reach a check: evidence() skips
# them): "Blocked: …", "Not applied: …", "Couldn't reach …", "The user declined …".
NOT_OK = re.compile(r"(?i)^(?:(?:blocked|error|refused|denied|failed|not \w+)\s*:|couldn['’]t\b|could not\b"
                    r"|can['’]t\b|cannot\b|unable to\b|the user (?:declined|denied|stopped)\b)")
# A result whose first sentence says the tool found or made nothing: "'x.md' does not exist.", "No file in
# 'Knowledge/' contains 'tides'.", "'a.md' already exists. To replace it…". Not an error, but not what a
# step set out to get either (live run, 2026-12-06: a missing file counted as "read").
NOTHING = re.compile(r"(?i)^(?:no \S[^.\n]{0,80}\b(?:matched|contains?|found)\b"
                     r"|['\"‘“][^'\"’”\n]{1,200}['\"’”] (?:does not exist|doesn['’]t exist|already exists|is not a \w+)\b"
                     r"|nothing (?:matched|found)\b)")
# A pattern that can backtrack for ever: a quantified group holding a quantifier or a choice, (a+)+ or (a|aa)*.
RUNAWAY = re.compile(r"\((?:[^()\\]|\\.)*(?:[+*}]|\|)(?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\d*,)")
PASSED, FAILED, UNPROVEN = "passed", "failed", "unproven"
ON_RESULT = frozenset({"tool_ok", "count_at_least"})  # kinds that check the step's tool result
GOAL_KINDS = tuple(k for k in KINDS if k not in ON_RESULT)  # kinds that check a state: a goal's criteria
MAX_CRITERIA = 5
MAX_SCOPE = 5  # lines of what the work includes, and of what it leaves alone
EMPTY = {"", "none", "nothing", "n/a", "na", "everything", "-", "unknown", "tbd"}  # a line that says nothing


@dataclass(frozen=True)
class CheckResult:
    status: str  # passed, failed or unproven
    why: str = ""
    # The reason without any result it quotes ("sandbox result", not "sandbox result: Exit code 1 …"). The check
    # doesn't know whose result it reads; a record that must not hold a skill's text takes this form
    # (tools/plans.recorded_reason, packet 18). Where `why` quotes nothing, it is the same.
    plain: str = ""

    def __post_init__(self) -> None:
        if not self.plain and self.why:
            object.__setattr__(self, "plain", self.why)


def _clip(text: str, limit: int) -> str:
    from aura.plans import _clip

    return _clip(text, limit)


def _only_asks_for(code: str) -> str | None:
    """The Vault path when `code` does nothing but assert that it exists; None for any other code. The code is
    parsed, never run. A local model writes this for a file it could have named in a file_exists check, and then
    nothing proved it without run_python's card (live, 2026-12-18)."""
    try:
        return _asserted_path(ast.parse(code).body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):  # e.g. a garbled reply nested a thousand deep
        return None


# What each way of asking needs imported. Without it the code ends in a NameError and proves nothing.
_ASKS = {"os.path.exists": {"import os", "import os.path"}, "pathlib.Path": {"import pathlib"}, "Path": {"from pathlib import Path"}}


def _asserted_path(body: list[ast.stmt]) -> str | None:
    if not body:
        return None
    *imports, last = body
    imported = {ast.unparse(i) for i in imports}
    if not isinstance(last, ast.Assert) or not isinstance(last.test, ast.Call) or imported - set().union(*_ASKS.values()):
        return None
    asks = last.test
    if isinstance(asks.func, ast.Attribute) and isinstance(asks.func.value, ast.Call) and not asks.args:  # Path("x").exists()
        path_call = asks.func.value
        name = ast.unparse(path_call.func) if asks.func.attr == "exists" else ""
        known = name in ("Path", "pathlib.Path")
    else:
        path_call, name = asks, ast.unparse(asks.func)
        known = name == "os.path.exists"
    if not known or not imported & _ASKS[name] or asks.keywords or path_call.keywords or len(path_call.args) != 1 or not isinstance(path_call.args[0], ast.Constant):
        return None
    path = path_call.args[0].value
    path = path.removeprefix("/vault/") if isinstance(path, str) else ""  # the Vault's place in the sandbox
    return path if path.strip() and len(path) <= LIMITS["path"] and not path.startswith(("/", "~")) and ".." not in path.split("/") else None


def validate(raw: Any, default: str = "tool_ok") -> tuple[dict | None, list[str]]:
    """The check in its normal form, or None with the reasons. No check at all means `default`."""
    if raw is None:
        return {"kind": default}, []
    if not isinstance(raw, dict):
        return None, ["a check is an object with a 'kind', such as {\"kind\": \"tool_ok\"}"]
    kind = raw.get("kind")
    if kind not in KINDS:
        return None, [f"a check's kind must be one of {', '.join(KINDS)}, not {kind!r}"]
    out: dict[str, Any] = {"kind": kind}
    reasons = []
    for key in FIELDS.get(kind, ()):
        value = raw.get(key) if isinstance(raw.get(key), str) else ""
        value = value.strip() if key == "path" else value  # a pattern's or code's spaces mean something
        if not value.strip():
            reasons.append(f"a {kind} check needs {key!r}")
        elif len(value) > LIMITS[key]:
            reasons.append(f"the check's {key!r} is {len(value)} characters; at most {LIMITS[key]}")
        out[key] = value
    if kind == "python" and not reasons and (path := _only_asks_for(out["code"])):
        return {"kind": "file_exists", "path": path}, []
    if kind == "count_at_least":
        try:
            re.compile(out["pattern"])
            if RUNAWAY.search(out["pattern"]):
                reasons.append("the check's 'pattern' repeats a group that repeats or chooses: it could run for ever")
        except (re.error, OverflowError, RecursionError) as error:
            reasons.append(f"the check's 'pattern' isn't a usable regular expression: {error}")
        n = raw.get("n")
        try:
            out["n"] = int(n) if type(n) in (int, str) or isinstance(n, float) and n.is_integer() else 0
        except (TypeError, ValueError, OverflowError):
            out["n"] = 0
        if not 1 <= out["n"] <= MAX_N:
            reasons.append(f"a count_at_least check needs 'n' from 1 to {MAX_N}")
    if kind == "judged" and isinstance(raw.get("says"), str) and (says := " ".join(raw["says"].split())):
        out["says"] = _clip(says, LIMITS["says"])
    return (None, reasons) if reasons else (out, [])


def goal_check(raw: Any) -> tuple[dict | None, list[str]]:
    """A goal criterion: a valid check of a state, never of one step's tool result (D12)."""
    check, problems = validate(raw)
    if check is not None and check["kind"] not in GOAL_KINDS:
        return None, [f"a {check['kind']} check needs a step's tool result: use {', '.join(GOAL_KINDS)}"]
    return check, problems


def _scope_lines(raw: Any) -> list[str]:
    found = [" ".join(x.split()) for x in (raw if isinstance(raw, list) else [raw]) if isinstance(x, str)]
    return list(dict.fromkeys(_clip(x, LIMITS["says"]) for x in found if x.casefold().strip(". ") not in EMPTY))[:MAX_SCOPE]


_DONE = {"goal", "task", "work", "request", "plan", "done", "complete", "completed", "finished", "reached", "achieved", "met",
         "successful", "successfully", "fulfilled", "accomplished"}


def _repeats(says: str, goal: str) -> bool:
    """Whether a criterion says nothing but the goal again (or only that it is reached)."""
    from aura.wisdom import _words

    mine, its = set(_words(says)) - _DONE, set(_words(goal)) - _DONE
    return not mine or len(mine & its) >= 0.8 * len(mine | its)


def agreement(goal: str, includes: Any, excludes: Any, criteria: list[dict], vault: Any = None) -> tuple[dict, list[str]]:
    """What complex work agrees on before it starts (resolution-design.md, S3), and why it isn't an agreement yet.
    Whether a criterion is the right one is the user's judgment, on the card."""
    agreed = {"includes": _scope_lines(includes), "excludes": _scope_lines(excludes)}
    reasons = []
    if not agreed["includes"]:
        reasons.append("name at least one thing the work covers ('includes', a list of short lines)")
    if not agreed["excludes"]:
        reasons.append("name at least one thing the work leaves alone ('excludes', a list of short lines)")
    if both := {x.casefold() for x in agreed["includes"]} & {x.casefold() for x in agreed["excludes"]}:
        reasons.append(f"{min(both)!r} is both in includes and in excludes")
    if not criteria:
        reasons.append("name at least one criterion that shows the goal is reached")
    for i, check in enumerate(criteria, 1):
        if check["kind"] == "judged" and not check.get("says"):
            reasons.append(f"criterion {i}: a judged criterion needs 'says': what the user will look at")
        elif check["kind"] == "judged" and _repeats(check["says"], goal):
            reasons.append(f"criterion {i} only repeats the goal: say what will be seen when it is reached")
        elif check["kind"] in ("file_exists", "contains") and vault is not None and evaluate(check, "", vault).status == PASSED:
            reasons.append(f"criterion {i} is already met before the work starts ({describe(check)}): it can't show a result")
    return agreed, reasons


def describe(check: dict) -> str:
    """One line for a card or the Markdown copy."""
    kind = check.get("kind")
    if kind == "judged" and check.get("says"):
        return f"you judge: {check['says']}"
    return {"file_exists": f"file exists: {check.get('path')}",
            "contains": f"{check.get('path')} contains “{check.get('text')}”",
            "count_at_least": f"at least {check.get('n')} × /{check.get('pattern')}/ in the result",
            "tool_ok": "the tool finished without an error",
            "python": "a Python assertion passes (run in the sandbox with your OK on run_python's card)",
            "judged": "judged (unproven)"}.get(kind, str(kind))


class _Unavailable(Exception):
    """The file is held, or the read couldn't be recorded: the check has no answer. Not "no"."""


def _file(vault: Any, path: str, need_text: bool) -> tuple[str | None, str]:
    """The file's text ("" when not needed) through the Vault, or None and why not. Neo is never
    shown personal data: the Vault refuses it and audits the refusal, as every read does.

    A check is another way to a file's content (Aura's ruling, 2026-12-22): asked again and again, a
    `contains` check would spell held bytes out one guess at a time. So this read passes the same
    hold check as every Vault read, over the whole file, and a held file (by its path, its bytes or
    as something written from held content) raises _Unavailable: the check is unproven, never passed
    or failed. The text that is compared is on record for the conversation first (Security T4)."""
    from aura.holds import REFUSAL
    from aura.tools.vault import VaultError

    # The user's own setting comes first (Aura's ruling, 2026-12-24): this read has no card, so while
    # `read_file` is Off or Ask a check has no answer, by the same reasoning as a held file. Before the
    # path is looked at, so the answer says nothing about the file. A question that fails counts as a refusal.
    if (refused := getattr(vault, "checks_refused", None)) is not None:
        try:
            why_not = refused()
        except Exception:  # noqa: BLE001 - fail closed
            why_not = "not checked (the permissions couldn't be read)"
        if why_not:
            raise _Unavailable(why_not)
    try:
        target = vault.resolve(path)
        if personal_data.for_neo():  # by its name and before looking: the answer never tells whether it is there
            for is_dir in (False, True):
                vault._refuse_personal(vault.rel(target), is_dir=is_dir)
        policy = vault.policy()
        # The held path decides before the file is looked at (Aura's review 3): "doesn't exist" would
        # answer a question about a held file, and so would a difference in how long the answer takes.
        if policy.restricted and policy.matches(target, "", missing_ok=True):  # the path's own hold; a missing
            raise _Unavailable(REFUSAL)                                        # file is answered below
        if target.is_dir() and not need_text:  # "Notes/Meetings exists": the folder a plan made
            return "", ""
        if not target.is_file():
            return None, f"{path} doesn't exist"
        if not (need_text or personal_data.for_neo() or policy.restricted):
            return "", ""
        with personal_data.open_plain(target) as handle:
            data = handle.read(MAX_READ + 1)
            cut = len(data) > MAX_READ
            # One read: the bytes that are hold-checked are the bytes that are recorded and compared. A
            # prefix can't show the whole file is permitted, so a longer file is hashed to its end.
            whole = hashlib.sha256(data)
            while cut and (chunk := handle.read(1 << 20)):
                whole.update(chunk)
        if policy.restricted and policy.matches(target, whole.hexdigest()):
            raise _Unavailable(REFUSAL)
        if need_text:  # recorded for the conversation, or refused for nobody: the same gate as a Vault read
            try:
                vault._record_inputs([(target, whole.hexdigest())])
            except VaultError as error:
                raise _Unavailable(str(error)) from error
        if not (need_text or personal_data.for_neo()):
            return "", ""
        data = data[:MAX_READ]
        text = None if b"\x00" in data[:8192] else data.decode("utf-8", errors="replace")
        vault._refuse_personal(vault.rel(target), text)
    except VaultError as error:
        return None, f"{path}: {error}"
    return text or "", f"only the first {MAX_READ:,} bytes of {path} were read" if cut else ""


_CUT = re.compile(r"\n(?:… \[cut by Aura(?:[: ]|$)|\[output truncated at [0-9]+ characters\])")


def output_cut(text: str) -> int | None:
    """First missing section inside the bounded evidence window, before any synthetic trailer."""
    match = _CUT.search(text, 0, MAX_SEARCH + 128)
    return match.start() if match else None


_EXIT = re.compile(r"Exit code (0|-?[1-9][0-9]*)(?: \([0-9]+(?:\.[0-9]+)?s\)\.)?(?:$|\r?\n| The process was killed,)")


def execution_status(text: str) -> str | None:
    """Classify the sandbox header only. Unknown exit codes never prove execution."""
    if text.startswith("Timed out"):
        return FAILED
    if not text.startswith("Exit code"):
        return None
    match = _EXIT.match(text)
    if not match:
        return UNPROVEN
    return PASSED if match[1] == "0" else FAILED


def evaluate(check: Any, result: str, vault: Any, runs: Any = None) -> CheckResult:
    """Run `check` against the step's tool `result` and the Vault. Never raises.

    `runs`: what run_python returned in this plan, by the exact code it ran. A `python` check never
    runs code itself (T11, Aura's ruling Q5): it is proved only by a run of exactly its code through
    run_python, whose own card shows the code and defaults to Deny, in the sandbox."""
    normal, reasons = validate(check)
    if normal is None:
        return CheckResult(FAILED, "; ".join(reasons))
    kind, result = normal["kind"], str(result or "")
    try:
        if kind == "judged":
            return CheckResult(UNPROVEN, "nothing code can prove: judged")
        if kind == "python":
            ran = (runs or {}).get(normal["code"])
            if ran is None:
                return CheckResult(UNPROVEN, "not run: a Python check needs the user's OK. Call run_python with "
                                             "exactly the check's code (its card asks them), and with files naming any Vault "
                                             "file or folder the code reads under /vault, then finish the step")
            ran = str(ran).lstrip()
            status = execution_status(ran)
            if status == PASSED:
                return CheckResult(PASSED)
            if status != FAILED:  # e.g. the sandbox is unavailable: the code never ran
                return CheckResult(UNPROVEN, "the check's code didn't run: " + _clip(" ".join(ran.split()), 200),
                                   plain="the check's code didn't run")
            return CheckResult(FAILED, "the check's code didn't pass: " + _clip(" ".join(ran.split()), 200),
                               plain="the check's code didn't pass")
        if kind in ON_RESULT:
            head = result.lstrip()[:320]
            status = execution_status(head)
            if status in (FAILED, UNPROVEN):
                return CheckResult(status, "sandbox result: " + _clip(head, 120), plain="sandbox result")
            if not head or NOT_OK.match(head):
                return CheckResult(FAILED, "the tool returned " + (f"“{_clip(result, 120)}”" if head else "nothing"),
                                   plain="the tool returned an error or a refusal" if head else "the tool returned nothing")
            if NOTHING.match(result.lstrip()[:300]):
                return CheckResult(FAILED, f"the tool found nothing: “{_clip(result, 120)}”", plain="the tool found nothing")
        if kind == "tool_ok":
            return CheckResult(PASSED)
        if kind == "count_at_least":
            marker = output_cut(result)
            end = len(result) if marker is None else marker
            truncated = marker is not None or end > MAX_SEARCH
            sample = result[:min(end, MAX_SEARCH)]
            count = sum(m.end() > m.start() and (not truncated or m.end() < len(sample))
                        for m in re.finditer(normal["pattern"], sample, re.MULTILINE))
            if count >= normal["n"]:
                return CheckResult(PASSED)
            why = f"found {count}, needed at least {normal['n']}"
            return (CheckResult(UNPROVEN, f"{why} in the first {len(sample):,} characters")
                    if truncated else CheckResult(FAILED, why))
        try:
            text, why = _file(vault, normal["path"], need_text=kind == "contains")
        except _Unavailable as held:
            return CheckResult(UNPROVEN, str(held))  # no yes and no no about held content
        if text is None:
            return CheckResult(FAILED, why)
        if kind == "file_exists" or normal["text"].casefold() in text.casefold():
            return CheckResult(PASSED)
        missing = f"{normal['path']} doesn't contain “{normal['text']}”"
        return CheckResult(UNPROVEN, f"{missing}: {why}") if why else CheckResult(FAILED, missing)
    except Exception as error:  # noqa: BLE001 (a check reports; it never breaks the turn)
        return CheckResult(FAILED, f"the check couldn't run: {type(error).__name__}")
