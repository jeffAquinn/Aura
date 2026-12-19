"""N6: what a check, an engine's turn or a sandbox run was missing is noted by name and place, and a report proposes."""

import importlib.util
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_create_loop import entries
from test_hol_agent import PASS, _forwarding, _handoff, _reviewing

from aura.developer.container import CheckOutcome, DevContainer, missing_names
from aura.developer.engines import ENGINES

ROOT = Path(__file__).parents[1]
NO_MODULE = "Traceback (most recent call last):\nModuleNotFoundError: No module named '{}'\n"


def missed(settings):
    return [(e["runtime"], e["name"]) for e in entries(settings, "hol_sandbox_miss")]


@pytest.mark.parametrize("code, output, names", [
    (127, "sh: 1: jq: not found\n", ["jq"]),
    (1, "/bin/bash: line 3: shellcheck: command not found\n", ["shellcheck"]),
    (1, "timeout: failed to run command 'hyperfine': No such file or directory\n", ["hyperfine"]),
    (1, "/usr/bin/python3: No module named mypy\n", ["mypy"]),
    (1, NO_MODULE.format("openpyxl") * 2, ["openpyxl"]),  # a package, once
    (1, NO_MODULE.format("openpyxl.stylez"), []),  # Python names a part only when the package itself is there
    (1, "E   ModuleNotFoundError: No module named 'docx'\n", ["docx"]),  # as pytest prints it
    (1, NO_MODULE.format("tomllib.nothing"), []),  # Python's own: nothing to install
    (1, "sh: 1: ./build/run.sh: not found\nsh: 1: /opt/secret tool: not found\n", []),  # a path isn't a tool's name
    (1, "the page said: jq: not found, sorry\n", []),
    (0, "sh: 1: jq: not found\n", []),  # tolerated by the command itself
    (None, NO_MODULE.format("openpyxl"), []),  # stopped or timed out
])
def test_only_names_are_read_from_a_command_that_failed(code, output, names):
    assert missing_names(code, output) == names


def claude_result(text, error=True, parent=None):
    return json.dumps({"type": "user", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "is_error": error, "content": text}]}})


def codex_ran(output, code):
    return json.dumps({"type": "item.completed", "item": {
        "type": "command_execution", "command": "x", "aggregated_output": output, "exit_code": code}})


@pytest.mark.parametrize("engine, lines, names", [
    ("claude", [claude_result("Exit code 127\n/bin/bash: line 1: jq: command not found"),
                claude_result("Exit code 1\n" + NO_MODULE.format("docx"), parent="crew")], ["jq", "docx"]),
    ("claude", [claude_result("/bin/bash: line 1: jq: command not found", error=False),  # a file he read
                claude_result("/bin/bash: line 1: jq: command not found")], []),  # an error that isn't a command's
    ("codex", [codex_ran("bash: line 1: jq: command not found\n", 127), codex_ran(NO_MODULE.format("docx"), 0)], ["jq"]),
])
def test_an_engines_turn_keeps_the_names_its_commands_missed(tmp_path, monkeypatch, engine, lines, names):
    played = tmp_path / "docker"
    played.write_text("#!/bin/sh\ncat <<'END'\n" + "\n".join(lines) + "\nEND\n")
    played.chmod(0o755)
    box = DevContainer(SimpleNamespace(), SimpleNamespace(get=lambda _name: "x"), SimpleNamespace(record=lambda *_a, **_k: None))
    monkeypatch.setattr(box, "argv", lambda docker, *_a, **_k: [docker])
    seen = []
    outcome = box._run_engine(str(played), "n", ENGINES[engine], tmp_path, tmp_path, "hi", 0.0, 10, seen.append, threading.Event())
    assert outcome.missed == names
    assert not [event for event in seen if event.kind == "failed_command"]  # the output goes no further


def test_a_check_and_a_turn_note_what_was_missing_once_and_never_the_goals_own_files(settings):
    agent, developer = _forwarding(settings, [])
    said = NO_MODULE.format("openpyxl") + NO_MODULE.format("make_sheet") + NO_MODULE.format("helper")
    developer.container.run_check = lambda *_a, **_k: CheckOutcome("failed", 1, said)
    real = developer.container.run
    developer.container.run = lambda *a, **k: SimpleNamespace(**{**vars(real(*a, **k)), "missed": ["shellcheck", "helper"]})
    session = agent.sessions["terminal"]
    (session.work / "Aura" / "helper.py").write_text("")  # the project's own, beside the goal's planned make_sheet.py
    agent.send("terminal", _handoff("Check: python3 Aura/test_sheet.py\n").replace("Aura/answer.txt, ", "Aura/make_sheet.py, Aura/answer.txt, "))

    assert sorted(missed(settings)) == [("Create's container", "shellcheck"), ("check container", "openpyxl")]
    agent._note_miss(CheckOutcome("failed", 1, said), "again", session.root, session.ledger)  # one a session, however often it runs
    assert len(missed(settings)) == 2
    (row, *_rest) = entries(settings, "hol_sandbox_miss")
    assert row["session"] == session.root.name and not {"output", "command"} & set(row)  # the name only
    agent.stop("terminal")


@pytest.mark.parametrize("name, own", [
    ("build", True), ("tools", True),  # a planned program, with no suffix, and its folder
    ("make_sheet", True), ("deploy", True), ("runme", True),  # named in the text; a script; in backticks in the scope
    ("pack", True), ("top", True), ("make_top", True),  # /work is the workspace
    ("lint", True),  # named in the text only, inside a folder of the scope
    ("jq", False), ("pytest", False),  # /usr/bin/jq and .venv/bin/pytest are installed, not the goal's
    ("openpyxl", False), ("xlrd", False),  # "pandas/openpyxl" is prose, and so is a word
    ("mypy", False),  # mypy.ini is its settings, not the tool
    ("sheet", False),  # part of a file's name
])
def test_what_the_goal_plans_is_never_noted_before_or_after_the_plan_opens(settings, name, own):
    """Aura's HOLD on N6: `tools/build` is missing until the goal builds it."""
    from aura.neo_plan import Plan, PlanTicket
    from aura.neo_workflow import Ticket

    check = "tools/build && bin/deploy.sh && /work/out/pack && /work/top && .venv/bin/pytest && /usr/bin/jq . x.json"
    text = ("Goal: a tool like xlrd, with make_sheet.py and /work/make_top.py; Aura/kit/lint checks it\n"
            f"Scope: `tools/build`, `runme` (new), Aura/mypy.ini, Aura/kit/\nAcceptance: opens with pandas/openpyxl.\nCheck: {check}")
    scope = ["`tools/build`", "`runme` (new)", "Aura/mypy.ini", "Aura/kit/"]
    agent, _developer = _forwarding(settings, [])
    root = agent.sessions["terminal"].root
    planned = PlanTicket(text, "t", check, scope)
    opened = SimpleNamespace(tickets={"T-1": Ticket(id="T-1", title="t", check=check, scope=scope, spec=text)})
    for place, goal in (("check container", Plan([planned], "true", "not built yet")), ("sandbox", opened)):
        agent._observe(root, place, lambda: [name], goal)
    assert missed(settings) == ([] if own else [("check container", name), ("sandbox", name)])
    agent.stop("terminal")


def test_runs_that_end_together_note_a_name_once(settings):
    """Aura's HOLD on N6: looked up and added without a lock, one name could be recorded twice."""
    agent, _developer = _forwarding(settings, [])
    root, real, start = agent.sessions["terminal"].root, agent.audit.record, threading.Barrier(8)

    def slow(event, **fields):
        time.sleep(0.02)
        return real(event, **fields)

    agent.audit.record = slow
    runs = [threading.Thread(target=lambda: (start.wait(), agent._observe(root, "sandbox", lambda: ["gcc"]))) for _ in range(8)]
    for run in runs:
        run.start()
    for run in runs:
        run.join()
    agent.audit.record = real
    assert missed(settings) == [("sandbox", "gcc")]
    agent.stop("terminal")


def test_a_reviewer_and_a_sandbox_run_note_theirs(settings, monkeypatch):
    agent, developer = _reviewing(settings, ["failed", "passed"], [PASS, PASS, PASS])
    session, real = agent.sessions["terminal"], developer.container.run

    def run(*args, **kwargs):
        outcome = real(*args, **kwargs)
        outcome.missed = ["rg"] if kwargs.get("workspace_read_only") else []
        return outcome

    developer.container.run = run
    agent.send("terminal", _handoff("Check: python3 -m unittest\n"))
    assert missed(settings) == [("Create's container", "rg")]

    ran = SimpleNamespace(ran=True, exit_code=127, stdout="", stderr="bash: line 1: gcc: command not found\n")
    agent.sandbox = SimpleNamespace(call=lambda *_a, **_k: SimpleNamespace(outcome=ran, message="", cleanup="removed"))
    monkeypatch.setattr(agent, "sandbox_on", lambda: True)
    seen = {}
    monkeypatch.setattr("aura.hol_agent.sandbox_tool.SandboxBridge",
                        lambda *_a, call, **_k: seen.update(call=call) or SimpleNamespace(start=lambda: None, stop=lambda: None))
    agent.sandbox_bridge(session)
    assert seen["call"]("gcc x.c", session.stop).outcome is ran
    assert missed(settings)[1:] == [("sandbox", "gcc")]
    agent.stop("terminal")


def test_a_note_that_cannot_be_written_never_stops_the_work(settings):
    agent, developer = _forwarding(settings, ["failed", "passed"])
    real = agent.audit.record
    agent.audit.record = lambda event, **k: (_ for _ in ()).throw(OSError("full")) if event == "hol_sandbox_miss" else real(event, **k)
    root = agent.sessions["terminal"].root
    agent._observe(root, "sandbox", lambda: ["gcc"])
    agent.audit.record = real
    agent._observe(root, "sandbox", lambda: ["gcc"])
    assert missed(settings) == [("sandbox", "gcc")]  # tried again, not lost
    agent._observe(root, "sandbox", lambda: [f"made-up-{n}" for n in range(500)])
    assert len(missed(settings)) == 1 + 20  # one run can't fill the log

    # Nor does a fault while the note is prepared: the turn and its check go on (code review).
    developer.container.run = lambda *a, real=developer.container.run, **k: SimpleNamespace(
        **{n: v for n, v in vars(real(*a, **k)).items() if n != "missed"})
    agent._planned = lambda _goal: 1 / 0
    agent.send("terminal", _handoff("Check: python3 -m unittest\n"))
    assert [t.stage for t in agent.sessions["terminal"].ledger.tickets.values()] == ["review"]
    agent.stop("terminal")


def test_the_report_counts_sessions_and_approved_goals_and_only_proposes(tmp_path, capsys, monkeypatch):
    spec = importlib.util.spec_from_file_location("needs_report", ROOT / "scripts" / "sandbox-needs-report.py")
    report = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, report)
    spec.loader.exec_module(report)

    def miss(session, runtime, name):
        return {"event": "hol_sandbox_miss", "session": session, "runtime": runtime, "name": name}

    def goal(session, *packages, approved=True):
        rows = [{"event": "hol_plan_needs_checked", "session": session, "digest": "d" + session,
                 "packages": [f"{p}==1.0 sha256:00" for p in packages]}]
        return rows + ([{"event": "hol_plan_approved", "session": session, "digest": "d" + session}] if approved else [])

    rows = [miss("a", "check container", "shellcheck"), miss("b", "Create's container", "shellcheck"),
            miss("b", "Create's container", "shellcheck"), miss("a", "check container", "jq"), miss("b", "check container", "jq"),
            miss("a", "check container", "once"), miss("a", "sandbox", "gcc"), miss("b", "sandbox", "gcc"),
            miss("a", "check container", "numpy"), miss("b", "check container", "numpy"),
            miss("c", "check container", "\x1b[31mred"), {"event": "hol_sandbox_miss"}, ["odd"],
            *goal("a", "openpyxl", "et-xmlfile"), *goal("b", "openpyxl"), *goal("c", "lxml"), *goal("d", "lxml", approved=False)]
    log = tmp_path / "actions.jsonl"
    log.write_text("\n".join(json.dumps(row) for row in rows) + "\n{broken\n")
    before = log.read_bytes()

    found = report.read(log)
    assert found.missed["shellcheck"] == {"check container": {"a"}, "Create's container": {"b"}}
    assert found.approved == {"openpyxl": {"a", "b"}, "et-xmlfile": {"a"}, "lxml": {"c"}}
    # Two sessions or goals; not the sandbox's (another image), not what the image has (jq, numpy), not one seen once.
    assert report.proposals(found) == ["openpyxl", "shellcheck"]
    assert report.main(["--log", str(log)]) == 0
    said = capsys.readouterr().out
    assert "jq" in said and "gcc" in said and "\x1b" not in said and "Nothing was changed" in said
    assert log.read_bytes() == before and report.main(["--log", str(tmp_path / "none.jsonl")]) == 1
