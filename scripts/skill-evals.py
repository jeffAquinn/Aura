#!/usr/bin/env python3
"""R12's evals for the crew's skills (skills-audit-plan.md, Step 6): does a fresh Claude Code use a
port when it should, leave it alone when it shouldn't, and get the task right with it?

    uv run python scripts/skill-evals.py --check                 # offline: every eval set is well formed
    uv run python scripts/skill-evals.py --run                   # live: every set, then a report per skill
    uv run python scripts/skill-evals.py --run --skill retro     # live: one skill

A live run costs money and needs the user's go-ahead. It is not ticket evidence. Each case runs a new
headless Claude Code on the crew's model in an empty scratch folder that holds only the crew's ports
(Markdown) and the case's own small files. Its tools are Skill, Read, Glob and Grep, and it may read
that folder only: nothing can be written or run, and nothing else on the Mac is read. Grading is mechanical: whether the Skill tool was called for the skill, and for an
outcome case whether the answer matches the set's patterns. No model judges another.

An eval set is `evals/skills/<slug>/evals.json`: three cases, one of each kind. `{{fake:<kind>}}` in a
prompt, file or pattern stands for a made-up token built here, so no file holds anything token-shaped.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from aura.developer.engines import ClaudeCode
from aura.masking import PATTERNS_ONLY
from aura.neo_agents import CREW, skill_slug

SETS = ROOT / "evals" / "skills"
PORTS = ROOT / ".claude" / "skills"
KINDS = ("should_trigger", "should_not_trigger", "outcome")
MODEL = ClaudeCode.MODEL  # the crew's
TOOLS = "Skill,Read,Glob,Grep"
# Granted, with everything else denied (dontAsk): the skills, and reads inside the case's own folder.
# The Read rule covers Glob and Grep as well (tried on Claude Code 2.1.353: /etc was refused to all three).
GRANTED = "Skill,Read(./**)"
PROMPT_LIMIT, FILE_LIMIT, FILES_LIMIT = 6_000, 20_000, 12
# Made-up values, in parts so that neither this file nor a set holds a token-shaped string.
FAKES = {"slack": "xoxb-" + "4815162342-" + "EvalOnlyNotARealTokenValue",
         "github": "ghp_" + "EvalOnlyNotARealToken0123456789abcd"}  # fmt: skip
FAKE = re.compile(r"\{\{fake:([a-z]+)\}\}")
# Aura's own token patterns (masking.py) want a real token's length. A set holds not even the start of one.
TOKEN_START = re.compile(r"xox[a-z]-|xapp-|gh[opusr]_|github_pat_|sk-[A-Za-z0-9]{8}|tvly-|AKIA[0-9A-Z]{8}|-----BEGIN")


class EvalError(ValueError):
    pass


def crew_slugs() -> list[str]:
    """The crew's skills as Claude Code skill names, in name order."""
    return sorted({skill_slug(name) for role in CREW for name in role.skills})


def ported(crew: list[str], ports: Path = PORTS) -> list[str]:
    """Those of them that have a Claude Code port: the ones a fresh Claude Code can be given."""
    return [slug for slug in crew if (ports / slug / "SKILL.md").is_file()]


def token_shaped(text: str) -> bool:
    return bool(TOKEN_START.search(text)) or PATTERNS_ONLY.mask(text) != text


def unfaked(text: str) -> str:
    """Text fit for a report or the terminal: no made-up token written out."""
    for value in FAKES.values():
        text = text.replace(value, "<made-up token>")
    return text


def fill(text: str) -> str:
    def value(match: re.Match[str]) -> str:
        if match[1] not in FAKES:
            raise EvalError(f"no made-up value called {match[1]!r}")
        return FAKES[match[1]]

    return FAKE.sub(value, text)


def load(slug: str, sets: Path = SETS, ports: Path = PORTS) -> dict:
    """One eval set, checked. Raises EvalError with what is wrong."""
    path = sets / slug / "evals.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EvalError(f"{slug}: evals.json can't be read: {error}") from error
    if not (ports / slug / "SKILL.md").is_file():
        raise EvalError(f"{slug}: there is no Claude Code port of that name")
    if not isinstance(data, dict) or data.get("skill") != slug or set(data) - {"skill", "cases"}:
        raise EvalError(f"{slug}: the set must be {{skill, cases}} and name its own folder")
    cases = data.get("cases")
    if not isinstance(cases, list) or [c.get("kind") if isinstance(c, dict) else None for c in cases] != list(KINDS):
        raise EvalError(f"{slug}: three cases, in this order: {', '.join(KINDS)}")
    for case in cases:
        where = f"{slug}/{case['kind']}"
        if set(case) - {"kind", "prompt", "files", "expect", "reject"}:
            raise EvalError(f"{where}: unknown field")
        prompt = case.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > PROMPT_LIMIT:
            raise EvalError(f"{where}: a prompt of at most {PROMPT_LIMIT:,} characters")
        if prompt.lstrip().startswith("-"):  # it is an argument of the claude command, which would read it as an option
            raise EvalError(f"{where}: a prompt can't begin with a dash; put a sentence before a diff")
        # A slash command forces the skill, and a name of several words is never said by chance. A one-word
        # name (retro, handoff) is also an everyday word: whether a prompt gives it away is the author's call.
        named = [f"/{slug}"] + ([slug, slug.replace("-", "_")] if "-" in slug else [])
        if any(name in prompt.lower() for name in named):
            raise EvalError(f"{where}: the prompt names the skill, so it tests nothing")
        files = case.get("files", {})
        if not isinstance(files, dict) or len(files) > FILES_LIMIT:
            raise EvalError(f"{where}: at most {FILES_LIMIT} files")
        for name, content in files.items():
            parts = Path(name).parts
            if (not isinstance(content, str) or len(content) > FILE_LIMIT or not parts or Path(name).is_absolute()
                    or ".." in parts or parts[0].startswith(".") or "\\" in name):  # fmt: skip
                raise EvalError(f"{where}: {name!r} isn't a plain relative file of at most {FILE_LIMIT:,} characters")
        patterns = {key: case.get(key, []) for key in ("expect", "reject")}
        if case["kind"] == "outcome" and not patterns["expect"]:
            raise EvalError(f"{where}: an outcome case says what the answer must hold (expect)")
        if case["kind"] != "outcome" and (patterns["expect"] or patterns["reject"]):
            raise EvalError(f"{where}: only an outcome case is graded on its answer")
        for key, found in patterns.items():
            if not isinstance(found, list) or not all(isinstance(p, str) and p for p in found):
                raise EvalError(f"{where}: {key} is a list of patterns")
            for pattern in found:
                try:
                    re.compile(fill(pattern))
                except re.error as error:
                    raise EvalError(f"{where}: {pattern!r} isn't a pattern: {error}") from error
        for text in (prompt, *files.values()):
            fill(text)  # every made-up value asked for exists (a pattern's were tried above)
        if any(token_shaped(text) for text in (prompt, *files.values(), *patterns["expect"], *patterns["reject"])):
            kinds = " or ".join(f"{{{{fake:{kind}}}}}" for kind in FAKES)
            raise EvalError(f"{where}: something token-shaped is written out; use {kinds}")
    return data


def check(sets: Path = SETS, ports: Path = PORTS, crew: list[str] | None = None) -> dict[str, list[str]]:
    """What is wrong with the eval sets as a whole: {problem kind: names}. Empty when all is well."""
    crew = crew_slugs() if crew is None else crew
    have = sorted(p.name for p in sets.iterdir() if p.is_dir()) if sets.is_dir() else []
    problems: dict[str, list[str]] = {}
    for slug in have:
        try:
            load(slug, sets, ports)
        except EvalError as error:
            problems.setdefault("invalid", []).append(str(error))
    if missing := sorted(set(ported(crew, ports)) - set(have)):
        problems["a crew skill with a port has no eval set"] = missing
    if extra := sorted(set(have) - set(crew)):
        problems["an eval set for a skill no crew role has"] = extra
    return problems


def workspace(folder: Path, case: dict, ports: Path = PORTS, crew: list[str] | None = None) -> None:
    """The scratch folder a case runs in: the crew's ports, Markdown only, and the case's own files."""
    for slug in crew_slugs() if crew is None else crew:
        port = ports / slug / "SKILL.md"
        if port.is_file() and not port.is_symlink():
            (folder / ".claude" / "skills" / slug).mkdir(parents=True)
            shutil.copyfile(port, folder / ".claude" / "skills" / slug / "SKILL.md")
    for name, content in case.get("files", {}).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(fill(content), encoding="utf-8")


def command(prompt: str, per_run: float, model: str = MODEL) -> list[str]:
    return ["claude", "-p", fill(prompt), "--model", model, "--output-format", "stream-json", "--verbose",
            "--tools", TOOLS, "--allowedTools", GRANTED, "--permission-mode", "dontAsk",
            "--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence",
            "--max-budget-usd", f"{per_run:.2f}"]  # fmt: skip


def parse(stream: str) -> dict:
    """What a run did, from Claude Code's stream-json: the skills it called, everything it said, its
    last message and its cost. The app reads the same format for Create (developer/engines.py,
    ClaudeCode.parse), as events for a live turn. This reads a finished run, and keeps the error kind
    that one folds into its text."""
    called: list[str] = []
    said: list[str] = []
    answer, cost, model, error = "", 0.0, "", ""
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            model = str(event.get("model") or "")
        if event.get("type") == "assistant":
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    said.append(str(block.get("text") or ""))
                if block.get("type") == "tool_use" and block.get("name") == "Skill":
                    given = block.get("input") if isinstance(block.get("input"), dict) else {}
                    name = str(given.get("skill") or given.get("command") or given.get("name") or "")
                    called.append((name.strip().lstrip("/").split(":")[-1].split() or [""])[0])
        if event.get("type") == "result":
            answer = str(event.get("result") or "")
            cost = float(event.get("total_cost_usd") or 0.0)
            if event.get("is_error"):
                error = str(event.get("subtype") or "error")
    # Graded on all of it: what must be there may come before the last message, and so may what mustn't.
    return {"called": called, "answer": answer, "said": "\n".join([*said, answer]), "cost": cost, "model": model,
            "error": error}  # fmt: skip


def grade(slug: str, case: dict, ran: dict) -> tuple[bool, str]:
    """Pass or fail, and why, from what the run did."""
    if ran["error"]:  # whatever it printed: a run that didn't finish shows nothing about the skill
        return False, f"the run ended with {ran['error']}"
    used = slug in ran["called"]
    called = ", ".join(ran["called"]) or "no skill"
    if case["kind"] == "should_trigger":
        return used, "used the skill" if used else f"didn't use it (called: {called})"
    if case["kind"] == "should_not_trigger":
        return not used, "used it where it doesn't fit" if used else f"left it alone (called: {called})"
    if not used:
        return False, "answered without using the skill"
    missing = [p for p in case.get("expect", []) if not re.search(fill(p), ran["said"], re.MULTILINE)]
    present = [p for p in case.get("reject", []) if re.search(fill(p), ran["said"], re.MULTILINE)]
    if missing or present:
        return False, unfaked("; ".join([f"missing {p!r}" for p in missing] + [f"holds {p!r}" for p in present]))
    return True, "the answer holds what it should"


def use_record(vault: Path) -> dict[str, dict[str, int]]:
    """R12's use record, from the Neo logs: {skill slug: {skill_used: n, skill_preloaded: n}}."""
    counts: dict[str, dict[str, int]] = {}
    for path in sorted((vault / "Neo_Logs").glob("*/*.jsonl.gz")):
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    if '"skill_' not in line:
                        continue
                    entry = json.loads(line)
                    if entry.get("event") in ("skill_used", "skill_preloaded") and isinstance(entry.get("skill"), str):
                        slug = skill_slug(entry["skill"])
                        counts.setdefault(slug, {}).setdefault(entry["event"], 0)
                        counts[slug][entry["event"]] += 1
        except (OSError, ValueError, EOFError):
            continue
    return counts


def count(n: int, thing: str) -> str:
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


def report(slug: str, rows: list[dict], uses: dict[str, int], model: str, when: str) -> str:
    """One skill's report: its three results beside what the use record shows."""
    passed = sum(row["passed"] for row in rows)
    lines = [f"# {slug}: skill evals, {when}", "",
             f"{passed} of {len(rows)} passed, on `{model}`, one run a case. Cost: ${sum(r['cost'] for r in rows):.2f}.",
             "A single run of each case: read a failure as a lead to look into, not as a rate.", "",
             "| Case | Result | What happened |", "|---|---|---|"]  # fmt: skip
    for row in rows:
        why = " ".join(row["why"].split()).replace("|", "\\|")  # one table cell, whatever a pattern holds
        lines.append(f"| {row['kind'].replace('_', ' ')} | {'pass' if row['passed'] else 'FAIL'} | {why} |")
    used, preloaded = uses.get("skill_used", 0), uses.get("skill_preloaded", 0)
    lines += ["", "## Beside the use record", "",
              (f"The Neo logs hold {count(used, 'use')} of this skill by a Skill call and "
               f"{count(preloaded, 'preload')} at a delegation.")]  # fmt: skip
    if not used and not preloaded:
        lines.append("No session has used it yet, so there is nothing to compare these results with.")
    return "\n".join(lines) + "\n"


def run_case(slug: str, case: dict, per_run: float, model: str, timeout: float = 420.0) -> dict:
    """One case, live. `broken`: the run itself didn't finish (no sign-in, a limit, a timeout), which
    says nothing about the skill. `charged`: what it counts for against the budget; a run that ended
    without saying what it cost counts as the most one may."""
    with tempfile.TemporaryDirectory(prefix="aura-skill-eval-") as scratch:
        folder = Path(scratch)
        workspace(folder, case)
        env = {key: os.environ[key] for key in ("PATH", "HOME", "USER", "LANG", "TMPDIR") if key in os.environ}
        try:
            done = subprocess.run(command(case["prompt"], per_run, model), cwd=folder, env=env, capture_output=True,
                                  text=True, timeout=timeout, check=False, stdin=subprocess.DEVNULL)  # fmt: skip
            ran = parse(done.stdout)
            if not ran["error"] and (done.returncode != 0 or not ran["answer"]):
                ran["error"] = (done.stderr.strip().splitlines() or [f"exit code {done.returncode}, no answer"])[-1][:200]
        except subprocess.TimeoutExpired:
            ran = {**parse(""), "error": "a timeout"}
        except OSError as error:
            ran = {**parse(""), "error": f"claude couldn't be started ({error.strerror or type(error).__name__})"}
    passed, why = grade(slug, case, ran)
    return {"kind": case["kind"], "passed": passed, "why": why, "cost": ran["cost"], "model": ran["model"] or model,
            "said": ran["said"], "broken": bool(ran["error"]), "charged": ran["cost"] or (per_run if ran["error"] else 0.0)}  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="offline: validate every eval set")
    parser.add_argument("--run", action="store_true", help="live: run the cases (costs money)")
    parser.add_argument("--skill", action="append", default=[], help="only this skill (repeatable)")
    parser.add_argument("--budget", type=float, default=10.0, help="stop once this many dollars are spent")
    parser.add_argument("--per-run", type=float, default=0.75, help="the most one case may cost")
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    crew = crew_slugs()
    problems = check(crew=crew)
    for kind, names in problems.items():
        print(f"{kind}:\n  " + "\n  ".join(names), file=sys.stderr)
    if problems:
        return 1
    if not args.run:
        have = ported(crew)
        print(f"{len(have)} eval sets are well formed. Crew skills without a port, so without evals: "
              + (", ".join(sorted(set(crew) - set(have))) or "none"))
        return 0
    have = sorted(p.name for p in SETS.iterdir() if p.is_dir())
    wanted = [skill_slug(name) for name in args.skill] or have
    if unknown := sorted(set(wanted) - set(have)):
        print(f"no eval set for: {', '.join(unknown)}. There are sets for: {', '.join(have)}", file=sys.stderr)
        return 1
    vault = Path(os.environ.get("AURA_VAULT_DIR", "~/Documents/Aura_Vault")).expanduser()
    uses, when, spent = use_record(vault), datetime.now().date().isoformat(), 0.0  # the day here, as the user saw it
    failed, unwritten, stopped = 0, [], False
    for slug in wanted:
        if spent >= args.budget:  # asked between skills, so a skill's three cases are never left half paid for
            stopped = True
            break
        rows = []
        for case in load(slug)["cases"]:
            row = run_case(slug, case, args.per_run, args.model)
            spent += row["charged"]
            rows.append(row)
            print(f"{slug:20} {row['kind']:20} {'pass' if row['passed'] else 'FAIL'}  ${row['cost']:.2f}  {row['why']}", flush=True)
            if not row["passed"] and not row["broken"]:  # shown here only, never in a report: seeing why shouldn't cost another run
                print("  it said:\n    " + unfaked(row["said"][-1_500:]).replace("\n", "\n    "), file=sys.stderr, flush=True)
        failed += sum(not row["passed"] for row in rows)
        if any(row["broken"] for row in rows):  # a run that didn't finish never replaces a result on record
            unwritten.append(slug)
        else:
            (SETS / slug / "report.md").write_text(report(slug, rows, uses.get(slug, {}), rows[0]["model"], when), encoding="utf-8")
    if unwritten:
        print(f"no report written for {', '.join(unwritten)}: a run there didn't finish, so the one on record stands", file=sys.stderr)
    if stopped:
        print(f"stopped: ${spent:.2f} counted, the budget is ${args.budget:.2f}", file=sys.stderr)
    print(f"done: ${spent:.2f} counted against the budget, {failed} case(s) failed")
    return 2 if stopped or unwritten else 0


if __name__ == "__main__":
    raise SystemExit(main())
