"""The Creative Process path (spec Aura/docs/specs/creative-process-path-design.md), in scripted turns.

T3: a step is done only when its evidence arrives AND its check, run by code, passes. A failed check
fails the step with its reason; every check is an audit entry (path_step_checked) for the Observer."""

import json

from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, ToolMessage


def plan_call(steps, goal="Write a note on tides"):
    return call("make_plan", goal=goal, steps=steps)


def results(aura, name):
    messages = aura._agent.get_state(aura._config).values["messages"]
    return [str(m.content) for m in messages if isinstance(m, ToolMessage) and m.name == name]


def the_plan(aura):
    (pid,) = {r[0] for r in aura.toolbox.plans.state.records("plan")}
    return aura.toolbox.plans.get(pid)


def checked_entries(settings):
    log = settings.audit_log
    entries = [json.loads(line) for line in log.read_text().splitlines() if line.strip()] if log.exists() else []
    return [e for e in entries if e.get("event") == "path_step_checked"]


def run(settings, steps, *turns):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    aura, _ = make_aura(settings, tool_turn(plan_call(steps)), *turns, AIMessage("Done."))
    list(aura.stream("Make a plan for a note on tides."))
    events = list(aura.resume([True]))  # the plan card
    while events and getattr(events[-1], "actions", None):
        events = list(aura.resume([True]))  # each tool's own card
    return aura


def test_check_runs_and_a_passing_check_finishes_the_step(settings):
    steps = [{"does": "Save it", "tool": "write_file", "done_when": "written",
              "check": {"kind": "contains", "path": "Knowledge/tides-note.md", "text": "moon"}}]
    aura = run(settings, steps,
               tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
               tool_turn(call("finish_step", step="s1", outcome="done", summary="written")))
    step = the_plan(aura).steps["s1"]
    assert step.status == "done" and step.check_status == "passed"
    (entry,) = checked_entries(settings)
    assert entry["plan"] and entry["step"] == "s1" and entry["status"] == "passed" and entry["kind"] == "contains"


def test_check_runs_and_a_failed_check_fails_the_step_with_its_reason(settings):
    steps = [{"does": "Save it", "tool": "write_file", "done_when": "written",
              "check": {"kind": "contains", "path": "Knowledge/tides-note.md", "text": "Sources"}}]
    aura = run(settings, steps,
               tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
               tool_turn(call("finish_step", step="s1", outcome="done", summary="written")))
    step = the_plan(aura).steps["s1"]
    assert step.status == "failed" and step.check_status == "failed"
    assert "doesn't contain" in step.check_why and step.evidence  # the attempt is claimed: a retry needs a new result
    answer = results(aura, "finish_step")[-1]
    assert "check failed" in answer and "Sources" in answer
    (entry,) = checked_entries(settings)
    assert entry["status"] == "failed" and "Sources" in entry["why"]


def test_check_runs_on_the_steps_own_tool_result(settings):
    steps = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed",
              "check": {"kind": "count_at_least", "pattern": "zebra-crossing", "n": 5}}]
    aura = run(settings, steps, tool_turn(call("search_vault", query="moon")),
               tool_turn(call("finish_step", step="s1", outcome="done", summary="found")))
    step = the_plan(aura).steps["s1"]
    assert step.status == "failed" and "needed at least 5" in step.check_why


def test_check_runs_and_judged_is_done_but_unproven(settings):
    steps = [{"does": "Draft", "tool": "think", "done_when": "a draft"}]
    aura = run(settings, steps, tool_turn(call("finish_step", step="s1", outcome="done", summary="drafted")))
    step = the_plan(aura).steps["s1"]
    assert step.status == "done" and step.check_status == "unproven"
    assert checked_entries(settings)[0]["status"] == "unproven"


def test_check_runs_only_for_a_finished_step_not_needs_input_or_failed(settings):
    steps = [{"does": "Ask", "tool": "think", "done_when": "answered"}]
    aura = run(settings, steps, tool_turn(call("finish_step", step="s1", outcome="needs_input", summary="which?")))
    assert the_plan(aura).steps["s1"].check_status == "" and checked_entries(settings) == []


def test_check_runs_no_python_without_the_users_ok(settings, monkeypatch):
    from aura.tools.sandbox import Sandbox

    monkeypatch.setattr(Sandbox, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran code without a card")))
    steps = [{"does": "Find", "tool": "search_vault", "done_when": "listed",
              "check": {"kind": "python", "code": "assert 'moon' in RESULT"}}]
    aura = run(settings, steps, tool_turn(call("search_vault", query="moon")),
               tool_turn(call("finish_step", step="s1", outcome="done", summary="found")))
    step = the_plan(aura).steps["s1"]
    assert step.status == "done" and step.check_status == "unproven" and "OK" in step.check_why


def test_check_runs_on_content_blocks_as_text():
    from aura.tools.plans import _result

    m = ToolMessage(content=[{"type": "text", "text": "1. a\n2. b"}, {"type": "text", "text": "3. c"}],
                    tool_call_id="c1", name="x")
    assert _result([m], "c1") == "1. a\n2. b\n3. c"


def test_check_runs_and_an_audit_failure_still_reports_the_saved_step(settings, monkeypatch):
    from aura.audit import AuditLog

    real = AuditLog.record

    def record(self, event, **kw):
        if event == "path_step_checked":
            raise OSError("disk full")
        return real(self, event, **kw)
    monkeypatch.setattr(AuditLog, "record", record)
    steps = [{"does": "Draft", "tool": "think", "done_when": "a draft"}]
    aura = run(settings, steps, tool_turn(call("finish_step", step="s1", outcome="done", summary="drafted")))
    assert the_plan(aura).steps["s1"].status == "done"
    assert not results(aura, "finish_step")[-1].startswith("Not recorded")


def test_check_python_is_described_as_not_run_yet():
    from aura.tools.plans import StepIn

    assert "not run yet" in StepIn.model_fields["check"].description
