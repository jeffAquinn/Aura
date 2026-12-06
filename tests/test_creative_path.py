"""The Creative Process path (spec Aura/docs/specs/creative-process-path-design.md), in scripted turns.

T3: a step is done only when its evidence arrives AND its check, run by code, passes. A failed check
fails the step with its reason; every check is an audit entry (path_step_checked) for the Observer."""

import json

from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, ToolMessage

from aura.brain import ApprovalNeeded, Status
from aura.path_planner import Path


def _path(steps, goal="Read and summarize my notes"):
    return Path(goal=goal, state="", criteria=[{"kind": "judged"}], steps=steps, source="model")


def test_t6_two_or_more_steps_seed_the_existing_plan_card_and_audit(settings, monkeypatch):
    steps = [
        {"does": "Read the notes", "tool": "read_file", "done_when": "notes read", "check": {"kind": "tool_ok"}},
        {"does": "Summarize the notes", "tool": "think", "done_when": "summary drafted", "after": [1],
         "check": {"kind": "judged"}},
    ]
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args: _path(steps))
    aura, _ = make_aura(settings, creative_process=True)

    events = list(aura.stream("Read notes.txt and todo.md from my vault, then summarize both."))
    card = next(event for event in events if isinstance(event, ApprovalNeeded))

    assert isinstance(events[0], Status) and events[0].text == "Planning the path…"
    assert card.actions[0].tool == "make_plan"
    assert [step["tool"] for step in card.actions[0].plan["steps"]] == ["read_file", "think"]
    audit = [json.loads(line) for line in settings.audit_log.read_text().splitlines()]
    assert any(entry["event"] == "path_planned" and entry["source"] == "model" and entry["steps"] == 2
               for entry in audit)


def test_t6_one_step_is_inline_but_keeps_the_ordinary_turn(settings, monkeypatch):
    monkeypatch.setattr(
        "aura.brain.path_planner.propose",
        lambda *args: _path([{"does": "Read the notes", "tool": "read_file", "done_when": "read", "check": {"kind": "tool_ok"}}]),
    )
    aura, model = make_aura(settings, AIMessage("I read the notes."), creative_process=True)

    events = list(aura.stream("Read notes.txt from my vault, then report its first line."))

    assert isinstance(events[0], Status)
    assert not any(isinstance(event, ApprovalNeeded) and event.actions[0].tool == "make_plan" for event in events)
    assert not aura.toolbox.plans.active()
    assert model.agent_calls()


def test_t6_one_step_change_still_uses_the_tool_approval_card(settings, monkeypatch):
    monkeypatch.setattr(
        "aura.brain.path_planner.propose",
        lambda *args: _path([{"does": "Write the note", "tool": "write_file", "done_when": "written",
                              "check": {"kind": "tool_ok"}}], goal="Write a note"),
    )
    aura, _ = make_aura(
        settings,
        tool_turn(call("write_file", path="note.md", content="hello")),
        creative_process=True,
    )

    events = list(aura.stream("Write a note in my vault."))
    card = next(event for event in events if isinstance(event, ApprovalNeeded))

    assert card.actions[0].tool == "write_file" and card.actions[0].plan is None


def test_t6_does_not_plan_a_chat_turn(settings, monkeypatch):
    called = []

    def fail_if_planned(*args):
        called.append(True)
        raise AssertionError("chat should not invoke the path planner")

    monkeypatch.setattr("aura.brain.path_planner.propose", fail_if_planned)
    aura, _ = make_aura(settings, AIMessage("Hello."), creative_process=True)

    list(aura.stream("Thanks, that helps."))

    assert called == []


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


# ── T10: the goal's criteria, checked after every step; completion is gated on them ────────────

NOTE_STEPS = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
              {"does": "Save it", "tool": "write_file", "done_when": "saved", "after": [1]}]
MOON = [{"kind": "contains", "path": "Knowledge/tides-note.md", "text": "moon"}]


def run_with(settings, steps, criteria, *turns):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    plan = call("make_plan", goal="Write a note on tides", steps=steps, criteria=criteria)
    aura, _ = make_aura(settings, tool_turn(plan), *turns, AIMessage("Done."))
    list(aura.stream("Make a plan for a note on tides."))
    events = list(aura.resume([True]))
    while events and getattr(events[-1], "actions", None):
        events = list(aura.resume([True]))
    return aura


def criteria_entries(settings):
    log = settings.audit_log
    entries = [json.loads(line) for line in log.read_text().splitlines() if line.strip()] if log.exists() else []
    return [e for e in entries if e.get("event") == "path_criteria_checked"]


def test_criteria_are_checked_after_every_step_and_the_goal_is_reached(settings):
    aura = run_with(settings, NOTE_STEPS, MOON,
                    tool_turn(call("search_vault", query="moon")),
                    tool_turn(call("finish_step", step="s1", outcome="done", summary="found")),
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                    tool_turn(call("finish_step", step="s2", outcome="done", summary="saved")))
    plan = the_plan(aura)
    assert plan.progress == [0, 1] and plan.complete
    assert [e["passed"] for e in criteria_entries(settings)] == [0, 1]
    assert "Goal criteria: 1 of 1 pass" in results(aura, "finish_step")[-1]


def test_criteria_unmet_when_every_step_is_done_means_the_goal_isnt_reached(settings):
    aura = run_with(settings, NOTE_STEPS, MOON,
                    tool_turn(call("search_vault", query="moon")),
                    tool_turn(call("finish_step", step="s1", outcome="done", summary="found")),
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides rise and fall.")),
                    tool_turn(call("finish_step", step="s2", outcome="done", summary="saved")))
    plan = the_plan(aura)
    assert plan.ended and not plan.complete
    answer = results(aura, "finish_step")[-1]
    assert "the goal isn't reached" in answer and "moon" in answer


def test_criteria_regression_fails_the_step_that_undid_progress(settings):
    steps = [{"does": "Save it", "tool": "write_file", "done_when": "saved"},
             {"does": "Shorten it", "tool": "write_file", "done_when": "shorter", "after": [1]}]
    aura = run_with(settings, steps, MOON,
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                    tool_turn(call("finish_step", step="s1", outcome="done", summary="saved")),
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides.", overwrite=True)),
                    tool_turn(call("finish_step", step="s2", outcome="done", summary="shorter")))
    s2 = the_plan(aura).steps["s2"]
    assert s2.status == "failed" and "passed before this step" in s2.summary


def test_criteria_are_on_the_plan_card():
    from aura.tools.plans import card, is_valid, preview

    available = {"search_vault", "write_file"}
    text = card("Write a note", NOTE_STEPS, available, None, criteria=MOON)
    assert "Goal reached when: Knowledge/tides-note.md contains “moon”" in text
    shown = preview("Write a note", NOTE_STEPS, available, None, criteria=MOON)
    assert shown["criteria"] == [{"check": MOON[0], "line": "Knowledge/tides-note.md contains “moon”"}]
    assert not is_valid("Write", NOTE_STEPS, available, criteria=[{"kind": "tool_ok"}])


def test_criteria_are_checked_again_when_a_review_ends_the_plan(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    steps = [{"does": "Save it", "tool": "write_file", "done_when": "saved"},
             {"does": "Look at it", "tool": "review", "done_when": "looked at", "after": [1]}]
    plan = call("make_plan", goal="Write a note on tides", steps=steps, criteria=MOON)
    aura, _ = make_aura(settings, tool_turn(plan),
                        tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides.")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="saved")),
                        tool_turn(call("review_step", step="s2", note="Check the note")), AIMessage("Done."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))  # the plan card
    list(aura.resume([True]))  # write_file's card
    assert the_plan(aura).criteria_results[0]["status"] == "failed"
    (settings.vault_dir / "Knowledge/tides-note.md").write_text("Tides follow the moon.")  # the user fixes it
    list(aura.resume([True]))  # Continue on the review card
    plan = the_plan(aura)
    assert plan.criteria_results[0]["status"] == "passed" and plan.complete


def test_criteria_from_a_stale_view_are_refused(settings, monkeypatch):
    import aura.path_checks as pc

    real = pc.evaluate
    calls = []

    def evaluate(check, result, vault):
        if check == MOON[0] and not calls:  # another finish_step saves newer results meanwhile
            calls.append(1)
            store = aura_box[0].toolbox.plans
            pid = the_plan(aura_box[0]).id
            store.change(pid, lambda p: setattr(p, "criteria_results", [{"status": "passed", "why": ""}]))
        return real(check, result, vault)
    monkeypatch.setattr(pc, "evaluate", evaluate)
    aura_box = []
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    plan = call("make_plan", goal="Write a note on tides", steps=NOTE_STEPS, criteria=MOON)
    aura, _ = make_aura(settings, tool_turn(plan), tool_turn(call("search_vault", query="moon")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="found")), AIMessage("Done."))
    aura_box.append(aura)
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    assert "changed while" in results(aura, "finish_step")[-1]


def test_t6_triage_counts_an_action_that_starts_the_sentence():
    from aura.path_triage import needs_path_plan

    assert needs_path_plan("Read notes.txt from my vault, then report its first line.")
    assert needs_path_plan("Refactor the importer")
    assert not needs_path_plan("Read notes.txt from my vault and summarize it.")  # one source: a direct answer
