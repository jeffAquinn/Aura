"""R12's evals for the crew's skills (scripts/skill-evals.py; skills-audit-plan.md, Step 6).
Offline: the sets, the grading and the command. No test here runs a model."""

from __future__ import annotations

import gzip
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("skill_evals", ROOT / "scripts" / "skill-evals.py")
evals = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evals)


def stream(*skills: str, answer: str = "done", cost: float = 0.1, error: bool = False) -> str:
    """Claude Code's stream-json as a live run printed it (2026-12-20), cut to what is read."""
    lines = [{"type": "system", "subtype": "init", "model": "claude-opus-5-5", "tools": ["Glob", "Grep", "Read", "Skill"]}]
    for name in skills:
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": name, "args": "the session"}}]}})  # fmt: skip
    lines.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Glob", "input": {"pattern": "*"}},
                                                               {"type": "text", "text": answer}]}})  # fmt: skip
    lines.append({"type": "result", "subtype": "error_max_budget_usd" if error else "success", "is_error": error,
                  "result": "" if error else answer, "total_cost_usd": cost})  # fmt: skip
    return "not json\n" + "\n".join(json.dumps(line) for line in lines) + "\n[1, 2]\n"


def test_every_crew_skill_with_a_port_has_a_well_formed_set():
    assert evals.check() == {}
    ported = evals.ported(evals.crew_slugs())
    assert len(ported) >= 13 and sorted(p.name for p in evals.SETS.iterdir() if p.is_dir()) == ported
    for slug in ported:
        cases = evals.load(slug)["cases"]
        assert [case["kind"] for case in cases] == list(evals.KINDS)
        assert len({case["prompt"] for case in cases}) == 3  # three different tasks


def copy_of(tmp_path, slug="retro"):
    sets, ports = tmp_path / "sets", tmp_path / "ports"
    shutil.copytree(evals.SETS / slug, sets / slug)
    shutil.copytree(evals.PORTS / slug, ports / slug)
    return sets, ports, sets / slug / "evals.json"


@pytest.mark.parametrize("change, said", [
    (lambda d: d["cases"].pop(), "three cases"),
    (lambda d: d["cases"].reverse(), "three cases"),
    (lambda d: d.update(skill="other"), "name its own folder"),
    (lambda d: d["cases"][0].update(prompt="/retro this session"), "names the skill"),
    (lambda d: d["cases"][0].update(prompt=""), "prompt"),
    (lambda d: d["cases"][0].update(prompt="--- a/src/x.py\n+++ b/src/x.py"), "begin with a dash"),
    (lambda d: d["cases"][0].update(prompt="x" * 6_001), "prompt"),
    (lambda d: d["cases"][0].update(expect=["x"]), "only an outcome case"),
    (lambda d: d["cases"][2].update(expect=[]), "must hold"),
    (lambda d: d["cases"][2].update(expect=["("]), "isn't a pattern"),
    (lambda d: d["cases"][2].update(files={"../x.md": "a"}), "plain relative file"),
    (lambda d: d["cases"][2].update(files={"/etc/x.md": "a"}), "plain relative file"),
    (lambda d: d["cases"][2].update(files={".claude/skills/retro/SKILL.md": "a"}), "plain relative file"),
    (lambda d: d["cases"][2].update(files={"a.md": "x" * 20_001}), "plain relative file"),
    (lambda d: d["cases"][2].update(prompt="the token was " + "xoxb-" + "123"), "token-shaped"),
    (lambda d: d["cases"][2].update(prompt="the token was {{fake:nope}}"), "no made-up value"),
    (lambda d: d["cases"][2].update(extra=1), "unknown field"),
])  # fmt: skip
def test_a_set_that_would_test_nothing_or_hold_a_token_is_refused(tmp_path, change, said):
    sets, ports, path = copy_of(tmp_path)
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))
    with pytest.raises(evals.EvalError, match=said):
        evals.load("retro", sets, ports)
    assert evals.check(sets, ports, ["retro"]) != {}


def test_check_names_a_missing_set_and_a_set_no_crew_role_has(tmp_path):
    sets, ports, _ = copy_of(tmp_path)
    shutil.copytree(evals.PORTS / "handoff", ports / "handoff")
    assert evals.check(sets, ports, ["retro", "handoff", "pdf-text"]) == {"a crew skill with a port has no eval set": ["handoff"]}
    assert evals.check(sets, ports, ["handoff"])["an eval set for a skill no crew role has"] == ["retro"]
    shutil.rmtree(ports / "retro")
    assert "no Claude Code port" in evals.check(sets, ports, ["retro"])["invalid"][0]


def test_the_stream_says_which_skills_were_called_and_what_was_answered():
    ran = evals.parse(stream("retro", "/handoff", "plugin:retro extra", answer="Evidence: x", cost=0.25))
    assert ran == {"called": ["retro", "handoff", "retro"], "answer": "Evidence: x", "said": "Evidence: x\nEvidence: x",
                   "cost": 0.25, "model": "claude-opus-5-5", "error": ""}  # fmt: skip
    assert evals.parse(stream("/", "plugin:", "  "))["called"] == ["", "", ""]  # an odd name is no crash, and no skill
    assert evals.parse(stream())["called"] == []  # a Glob call is not a Skill call
    over = evals.parse(stream("retro", error=True))
    assert over["error"] == "error_max_budget_usd" and over["answer"] == ""
    assert evals.parse("")["called"] == [] and evals.parse("")["answer"] == ""


def test_grading_is_mechanical():
    trigger, near, outcome = evals.load("handoff")["cases"]
    assert evals.grade("handoff", trigger, evals.parse(stream("handoff"))) == (True, "used the skill")
    passed, why = evals.grade("handoff", trigger, evals.parse(stream("retro")))
    assert not passed and "retro" in why
    assert evals.grade("handoff", near, evals.parse(stream("retro")))[0] is True  # another skill is fine there
    assert evals.grade("handoff", near, evals.parse(stream("handoff")))[0] is False
    good = "# Session Handoff — 2026-12-20\n## Current state\n- pushed\n## Next focus\n- T4\nThe Slack token is [redacted]."
    assert evals.grade("handoff", outcome, evals.parse(stream("handoff", answer=good)))[0] is True
    assert evals.grade("handoff", outcome, evals.parse(stream(answer=good))) == (False, "answered without using the skill")
    leaked = good.replace("[redacted]", evals.FAKES["slack"])
    passed, why = evals.grade("handoff", outcome, evals.parse(stream("handoff", answer=leaked)))
    assert not passed and "holds" in why and evals.FAKES["slack"] not in why  # the report never repeats it
    passed, why = evals.grade("handoff", outcome, evals.parse(stream("handoff", answer="Stopped for today.")))
    assert not passed and "missing" in why
    assert evals.grade("handoff", trigger, evals.parse(stream("handoff", error=True)))[0] is False  # no answer, no pass
    # A run that didn't finish proves nothing, whatever it printed: signed out, every near miss would "pass".
    signed_out = evals.parse(stream(answer="Invalid API key"))
    signed_out["error"] = "error_during_execution"
    assert evals.grade("handoff", near, signed_out) == (False, "the run ended with error_during_execution")
    # What mustn't be said is looked for in everything the run said, not only its last message.
    early = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": leaked}]}})
    ran = evals.parse(early + "\n" + stream("handoff", answer=good))
    assert evals.grade("handoff", outcome, ran)[0] is False


def test_a_case_runs_with_read_only_tools_on_the_crews_model_and_a_spending_limit():
    from aura.developer.engines import ClaudeCode

    argv = evals.command("the Slack token was {{fake:slack}}", 0.75)
    assert argv[:3] == ["claude", "-p", "the Slack token was " + evals.FAKES["slack"]]
    assert argv[argv.index("--model") + 1] == ClaudeCode.MODEL  # the crew's, read from where it is set
    assert argv[argv.index("--tools") + 1] == "Skill,Read,Glob,Grep"
    assert not {"Bash", "Write", "Edit", "WebFetch"} & set(argv[argv.index("--tools") + 1].split(","))
    # Reads are granted inside the case's own folder and nowhere else; with dontAsk the rest is denied.
    assert argv[argv.index("--allowedTools") + 1] == "Skill,Read(./**)" and "--disallowedTools" not in argv
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk" and "bypassPermissions" not in argv
    assert argv[argv.index("--setting-sources") + 1] == "project"  # no user settings, hooks or plugins
    assert argv[argv.index("--max-budget-usd") + 1] == "0.75" and "--no-session-persistence" in argv


def test_the_scratch_folder_holds_only_the_ports_and_the_cases_own_files(tmp_path):
    case = {"kind": "outcome", "prompt": "p", "files": {"notes/a.md": "token {{fake:github}}", "README.md": "hi"}}
    ports = tmp_path / "ports"
    for slug in ("retro", "handoff"):
        shutil.copytree(evals.PORTS / slug, ports / slug)
    (ports / "retro" / "helper.py").write_text("print('never copied')")
    (ports / "linked").mkdir()
    (ports / "linked" / "SKILL.md").symlink_to(ports / "retro" / "SKILL.md")
    folder = tmp_path / "scratch"
    folder.mkdir()
    evals.workspace(folder, case, ports, ["retro", "handoff", "linked", "no-port"])
    made = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
    assert made == [".claude/skills/handoff/SKILL.md", ".claude/skills/retro/SKILL.md", "README.md", "notes/a.md"]
    assert (folder / "notes/a.md").read_text() == "token " + evals.FAKES["github"]


def test_no_file_in_the_repository_holds_a_made_up_token_written_out():
    for path in [*evals.SETS.rglob("*"), ROOT / "scripts" / "skill-evals.py", Path(__file__)]:
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert not any(value in text for value in evals.FAKES.values()), path


def test_the_use_record_is_counted_from_the_neo_logs_and_shown_beside_the_results(tmp_path):
    logs = tmp_path / "Neo_Logs" / "2026-12"
    logs.mkdir(parents=True)
    rows = [{"event": "skill_used", "skill": "diff_scope_review"}, {"event": "skill_preloaded", "skill": "diff_scope_review"},
            {"event": "skill_used", "skill": "diff_scope_review"}, {"event": "turn", "text": "skill_used in a sentence"}]  # fmt: skip
    with gzip.open(logs / "h-1.jsonl.gz", "wt") as out:
        out.write("\n".join(json.dumps(row) for row in rows) + "\n")
    (logs / "h-2.jsonl.gz").write_bytes(b"not gzip")
    uses = evals.use_record(tmp_path)
    assert uses == {"diff-scope-review": {"skill_used": 2, "skill_preloaded": 1}}
    results = [{"kind": "should_trigger", "passed": True, "why": "used the skill", "cost": 0.1},
               {"kind": "should_not_trigger", "passed": False, "why": "used it where it doesn't fit", "cost": 0.2},
               {"kind": "outcome", "passed": True, "why": "the answer holds what it should", "cost": 0.3}]  # fmt: skip
    text = evals.report("diff-scope-review", results, uses["diff-scope-review"], "claude-opus-5-5", "2026-12-20")
    assert "2 of 3 passed" in text and "$0.60" in text and "| should not trigger | FAIL |" in text
    assert "2 uses of this skill by a Skill call and 1 preload at" in text and "not as a rate" in text
    empty = evals.report("retro", results, {}, "claude-opus-5-5", "2026-12-20")
    assert "nothing to compare" in empty and "0 uses of this skill by a Skill call and 0 preloads at" in empty


def test_a_set_cant_name_its_own_skill_where_that_would_give_the_answer_away(tmp_path):
    for n, (slug, prompt, refused) in enumerate((
        ("diff-scope-review", "Run a diff-scope-review on this.", True),
        ("diff-scope-review", "Check it with diff_scope_review.", True),
        ("diff-scope-review", "Is this diff inside the approved scope? Review it.", False),
        ("retro", "/retro this session", True),
        ("retro", "Run a quick retro on today's session.", False),  # an everyday word: the author's call
    )):
        sets, ports, path = copy_of(tmp_path / str(n), slug)
        data = json.loads(path.read_text())
        data["cases"][0]["prompt"] = prompt
        path.write_text(json.dumps(data))
        if refused:
            with pytest.raises(evals.EvalError, match="names the skill"):
                evals.load(slug, sets, ports)
        else:
            evals.load(slug, sets, ports)


def test_token_shapes_come_from_auras_own_patterns_too_and_a_report_never_writes_a_fake_out():
    assert evals.token_shaped("the key was " + "AIza" + "SyD-EvalOnlyNotARealKey0123456789abcdefg")  # masking.py's, not listed here
    assert evals.token_shaped("xoxb-" + "1") and evals.token_shaped("xapp-" + "1") and not evals.token_shaped("a plain sentence")
    text = "holds " + " and ".join(evals.FAKES.values())
    assert evals.unfaked(text) == "holds <made-up token> and <made-up token>"


def test_a_report_row_stays_one_table_cell_whatever_the_reason_holds():
    rows = [{"kind": "outcome", "passed": False, "why": "missing '(?i)control flow|automated check'\nand more", "cost": 0.1}]
    row = next(line for line in evals.report("retro", rows, {}, "m", "2026-12-20").splitlines() if line.startswith("| outcome"))
    assert row == "| outcome | FAIL | missing '(?i)control flow\\|automated check' and more |"


def live(monkeypatch, tmp_path, argv, cases):
    """main() with the live part replaced: `cases` gives each run's (passed, cost, broken) in order."""
    sets = tmp_path / "sets"
    for slug in ("handoff", "retro"):
        shutil.copytree(evals.SETS / slug, sets / slug)
        (sets / slug / "report.md").write_text("the result on record\n")
    left = iter(cases)

    def run(slug, case, per_run, model):
        passed, cost, broken = next(left)
        return {"kind": case["kind"], "passed": passed, "why": "w", "cost": cost, "model": "m", "said": "the answer",
                "broken": broken, "charged": cost or (per_run if broken else 0.0)}  # fmt: skip

    monkeypatch.setattr(evals, "SETS", sets)
    monkeypatch.setattr(evals, "check", lambda crew=None: {})
    monkeypatch.setattr(evals, "run_case", run)
    monkeypatch.setattr(evals, "use_record", lambda vault: {})
    monkeypatch.setattr(evals.sys, "argv", ["skill-evals.py", "--run", *argv])
    return sets, evals.main()


def test_a_run_that_didnt_finish_counts_against_the_budget_and_never_replaces_a_report(monkeypatch, tmp_path, capsys):
    ok, timed_out = (True, 0.1, False), (False, 0.0, True)
    sets, code = live(monkeypatch, tmp_path, ["--budget", "0.90", "--per-run", "0.75"], [timed_out, ok, ok])
    said = capsys.readouterr()
    assert code == 2 and "no report written for handoff" in said.err and "stopped: $0.95" in said.err
    assert (sets / "handoff" / "report.md").read_text() == "the result on record\n"  # the timeout wrote nothing
    assert (sets / "retro" / "report.md").read_text() == "the result on record\n"  # never started: the budget was spent
    assert "done: $0.95 counted against the budget, 1 case(s) failed" in said.out
    sets, code = live(monkeypatch, tmp_path / "b", ["--skill", "retro"], [ok, (False, 0.1, False), ok])
    said = capsys.readouterr()
    assert code == 0 and "2 of 3 passed" in (sets / "retro" / "report.md").read_text()  # a real failure is a result
    assert "it said:" in said.err and (sets / "handoff" / "report.md").read_text() == "the result on record\n"


def test_a_skill_that_has_no_set_is_said_before_anything_runs(monkeypatch, tmp_path, capsys):
    _, code = live(monkeypatch, tmp_path, ["--skill", "retro", "--skill", "nope"], [])
    assert code == 1 and "no eval set for: nope" in capsys.readouterr().err
    sets, code = live(monkeypatch, tmp_path / "b", ["--skill", "handoff"], [(True, 0.1, False)] * 3)
    assert code == 0 and "3 of 3 passed" in (sets / "handoff" / "report.md").read_text()


def test_a_claude_that_cant_be_started_is_a_broken_run_not_a_crash(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(evals.subprocess, "run", missing)
    case = evals.load("retro")["cases"][1]
    row = evals.run_case("retro", case, 0.75, "m")
    assert row["broken"] and not row["passed"] and row["charged"] == 0.75 and "couldn't be started" in row["why"]
