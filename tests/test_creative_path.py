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


PY_CHECK = {"kind": "python", "code": "assert 'moon' in open('/vault/tides.md').read()"}


def test_python_check_is_proved_by_running_exactly_its_code_through_run_pythons_own_card(settings, monkeypatch):
    """T11 (Aura's ruling Q5): the check's code is shown on a card that defaults to Deny, and runs in
    the sandbox only on Allow. That card is run_python's own."""
    from aura.brain import ApprovalNeeded
    from aura.tools.sandbox import RunResult, Sandbox

    ran = []
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **k: ran.append(code) or RunResult("", "", 0, False, 0.1, "c"))
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    steps = [{"does": "Find", "tool": "search_vault", "done_when": "listed", "check": PY_CHECK}]
    aura, _ = make_aura(settings, tool_turn(plan_call(steps)), tool_turn(call("search_vault", query="moon")),
                        tool_turn(call("run_python", code=PY_CHECK["code"], files=["tides.md"])),  # T3: it names its file
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="found")), AIMessage("Done."))
    list(aura.stream("Make a plan for a note on tides."))
    events = list(aura.resume([True]))  # the plan card; the plan's text names the check
    (card,) = [e for e in events if isinstance(e, ApprovalNeeded)]
    assert card.actions[0].tool == "run_python" and PY_CHECK["code"][:30] in card.actions[0].description
    assert ran == []  # nothing ran before the user's answer
    list(aura.resume([True]))
    step = the_plan(aura).steps["s1"]
    assert ran == [PY_CHECK["code"]] and step.status == "done" and step.check_status == "passed"
    assert "run_python with exactly the step's check code" in results(aura, "make_plan")[-1]


def test_python_check_fails_the_step_when_its_code_fails_and_other_code_proves_nothing(settings, monkeypatch):
    from aura.path_checks import evaluate

    code = PY_CHECK["code"]
    assert evaluate(PY_CHECK, "", None, {code: "Exit code 1 (0.1s).\nstderr:\nAssertionError"}).status == "failed"
    assert evaluate(PY_CHECK, "", None, {code: "Exit code 0 (0.1s)."}).status == "passed"
    assert evaluate(PY_CHECK, "", None, {"assert True": "Exit code 0 (0.1s)."}).status == "unproven"  # not its code
    assert evaluate(PY_CHECK, "", None, {code: "Timed out after 30s; the sandbox was stopped."}).status == "failed"


def test_python_check_a_denied_card_proves_nothing(settings, monkeypatch):
    from aura.tools.sandbox import Sandbox

    monkeypatch.setattr(Sandbox, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran code after a Deny")))
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    steps = [{"does": "Find", "tool": "search_vault", "done_when": "listed", "check": PY_CHECK}]
    aura, _ = make_aura(settings, tool_turn(plan_call(steps)), tool_turn(call("search_vault", query="moon")),
                        tool_turn(call("run_python", code=PY_CHECK["code"])),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="found")), AIMessage("Done."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    list(aura.resume([False]))  # Deny on run_python's card: the turn ends there
    list(aura.stream("finish it anyway"))
    step = the_plan(aura).steps["s1"]
    assert step.status == "done" and step.check_status == "unproven" and "not run" in step.check_why


def test_python_check_keeps_run_python_in_view_while_it_is_unproved(settings):
    from aura.plans import make
    from aura.tools.plans import python_runs, steps_in_use  # noqa: F401

    class Store:
        def __init__(self, plan):
            self.plan = plan

        def active(self):
            return [self.plan]

    tools = {"search_vault", "run_python"}
    plan = make("g", [{"does": "a", "tool": "search_vault", "done_when": "x", "check": PY_CHECK}], tools)
    assert "run_python" in steps_in_use(Store(plan))
    plain = make("g", [{"does": "a", "tool": "search_vault", "done_when": "x"}], tools)
    assert "run_python" not in steps_in_use(Store(plain))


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

    assert "run_python with exactly that code" in StepIn.model_fields["check"].description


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

    def evaluate(check, result, vault, runs=None):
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


# ── T4: a failed step corrects itself, then asks (creative-process-t4-design.md) ────────────────

SOURCES = {"kind": "contains", "path": "Knowledge/tides-note.md", "text": "Sources"}
WRITE = {"does": "Save it", "tool": "write_file", "done_when": "written", "check": SOURCES}
REVIEW_STEP = {"does": "Show the note", "tool": "review", "done_when": "the user has seen it", "after": [1]}


def write(content, path="Knowledge/tides-note.md", **more):
    return tool_turn(call("write_file", path=path, content=content, **more))


def finish(step="s1", ruling=""):
    return tool_turn(call("finish_step", step=step, outcome="done", summary="written", **({"ruling": ruling} if ruling else {})))


def corrections(settings):
    log = settings.audit_log
    entries = [json.loads(line) for line in log.read_text().splitlines() if line.strip()] if log.exists() else []
    return [e for e in entries if e.get("event") == "path_self_corrected"]


def test_failed_check_says_to_retry_without_asking_and_a_retry_that_passes_goes_on(settings):
    aura = run_with(settings, [WRITE], MOON, write("Tides follow the moon."), finish(),
                    write("Tides follow the moon.\n\nSources: none yet.", overwrite=True),
                    finish(ruling="added the sources line — the check wants it — none"))
    answers = results(aura, "finish_step")
    assert "Retry it now, without asking the user" in answers[0] and "ruling=" in answers[0]
    plan = the_plan(aura)
    assert plan.steps["s1"].status == "done" and plan.steps["s1"].attempts == 2 and plan.complete
    assert [c["kind"] for c in corrections(settings)] == ["retry"]


def test_failed_check_a_denied_card_escalates_and_cant_be_retried(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="Write a note on tides", steps=[WRITE], criteria=MOON)),
                        write("Tides follow the moon."), finish(ruling="again — why not — none"), AIMessage("Stopped."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))  # the plan card
    list(aura.resume([False]))  # Deny on write_file's card
    plan = the_plan(aura)
    assert plan.state == "escalated" and "you denied write_file" in plan.escalated
    assert plan.steps["s1"].denied and plan.ended
    import pytest

    from aura.plans import PlanError, Ruling
    with pytest.raises(PlanError, match="stopped itself"):  # a Deny is an answer: no retry, by anyone
        plan.retry("s1", Ruling("s1", "again", "why not", "none"))
    assert [c["kind"] for c in corrections(settings)] == []  # recorded as the plan's own steps, not a correction


def test_failed_check_the_same_reason_twice_escalates_with_no_replan(settings):
    aura = run_with(settings, [WRITE], MOON, write("Tides follow the moon."), finish(),
                    write("Tides follow the moon. Again.", overwrite=True), finish(ruling="tried again — hoping — none"),
                    tool_turn(call("replan", steps=[WRITE], ruling="new steps — the retry failed — none")))
    plan = the_plan(aura)
    assert plan.state == "escalated" and "twice for the same reason" in plan.escalated and plan.replans == 0
    assert "Tell the user which step failed" in results(aura, "finish_step")[-1]
    assert "This plan stopped itself" in results(aura, "replan")[-1]  # no re-plan once it has escalated
    assert [c["kind"] for c in corrections(settings)] == ["retry", "escalate"]


def two_reasons(*more, step="s1"):
    """A step that fails its check (the file isn't there), then fails its retry for another reason
    (the file is there, without the text)."""
    return (write("Tides follow the moon.", path="Knowledge/elsewhere.md"), finish(step),
            write("Tides follow the moon."), finish(step, ruling="the right file — the check names it — none"), *more)


def test_failed_check_a_different_reason_allows_a_replan_that_keeps_what_is_fixed(settings):
    steps = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"}, {**WRITE, "after": [1]},
             {**REVIEW_STEP, "after": [2]}]
    new = [{"does": "Draft with sources", "tool": "write_file", "done_when": "written", "check": SOURCES},
           {"does": "Show the note", "tool": "review", "done_when": "seen", "after": [1]}]
    aura = run_with(settings, steps, MOON, tool_turn(call("search_vault", query="moon")), finish("s1"),
                    *two_reasons(tool_turn(call("replan", steps=new, ruling="draft with a sources line — the check wants it — one more write")),
                                 step="s2"))
    plan = the_plan(aura)
    assert "Re-plan the rest now, without asking the user" in results(aura, "finish_step")[-1]
    assert results(aura, "replan")[-1].startswith("Re-planned (1 of 2).")
    assert plan.replans == 1 and plan.goal == "Write a note on tides" and plan.criteria == MOON
    assert plan.steps["s1"].status == "done" and plan.steps["s1"].evidence  # finished work stays, with its evidence
    assert [(s.id, s.tool, s.status) for s in plan.steps.values()][1:] == [("s4", "write_file", "pending"), ("s5", "review", "pending")]
    assert plan.steps["s4"].attempts == 2  # the step is the failed one again: it keeps its attempts (one more, D14)
    assert plan.rulings[-1].step == "re-plan" and not plan.ended
    assert [c["kind"] for c in corrections(settings)] == ["retry", "replan", "replan"]


def test_failed_check_a_replan_that_drops_a_review_or_names_no_real_tool_is_refused(settings):
    steps = [WRITE, REVIEW_STEP]
    aura = run_with(settings, steps, MOON, *two_reasons(
        tool_turn(call("replan", steps=[WRITE], ruling="no review — faster — the user doesn't see it")),
        tool_turn(call("replan", steps=[{**WRITE, "tool": "teleport"}, REVIEW_STEP], ruling="x — y — z")),
        tool_turn(call("replan", steps=[WRITE, REVIEW_STEP], ruling=""))))
    refused = results(aura, "replan")
    assert "still owes the user 1 review step" in refused[0]
    assert "no tool 'teleport'" in refused[1] and "pass ruling" in refused[2]
    assert the_plan(aura).replans == 0 and all(r.startswith("Not re-planned") for r in refused)


def test_failed_check_with_no_criterion_code_can_prove_escalates_instead_of_replanning(settings):
    aura = run_with(settings, [WRITE], [{"kind": "judged"}], *two_reasons())
    plan = the_plan(aura)
    assert plan.state == "escalated" and "no goal criterion is one code can check" in plan.escalated


def test_failed_check_replans_are_budgeted_and_must_bring_the_goal_closer():
    from aura.plans import ESCALATE, REPLAN, Ruling, make

    tools = {"write_file", "search_vault"}
    spec = [{"does": "a", "tool": "write_file", "done_when": "x"}]
    criteria = [{"kind": "file_exists", "path": "a.md"}, {"kind": "file_exists", "path": "b.md"}]

    def fail_twice(plan, step, first="no room", second="no file"):
        plan.start(step); plan.finish(step, "failed", first)
        if plan.steps[step].attempts < 2:
            plan.retry(step, Ruling(step, "w", "y", "c"))
            plan.start(step); plan.finish(step, "failed", second)

    plan = make("g", spec, tools, criteria=criteria)
    fail_twice(plan, "s1")
    assert plan.verdict(plan.steps["s1"])[0] == REPLAN and not plan.ended
    (new,) = plan.replan(make("g", [{"does": "b", "tool": "search_vault", "done_when": "x"}], tools), Ruling("re-plan", "w", "y", "c"))
    assert plan.replans == 1 and plan.replan_baseline == 0
    fail_twice(plan, new)
    assert plan.state == "escalated" and "didn't bring the goal closer" in plan.escalated  # no criterion gained since

    plan = make("g", spec, tools, criteria=criteria)
    fail_twice(plan, "s1")
    (new,) = plan.replan(make("g", [{"does": "b", "tool": "search_vault", "done_when": "x"}], tools), Ruling("re-plan", "w", "y", "c"))
    plan.criteria_results = [{"status": "passed", "why": ""}, {"status": "failed", "why": "missing"}]  # one more passes now
    fail_twice(plan, new)
    assert plan.verdict(plan.steps[new])[0] == REPLAN
    another = [{"does": "c", "tool": "search_vault", "done_when": "y", "check": {"kind": "count_at_least", "pattern": "tide", "n": 1}}]
    (newer,) = plan.replan(make("g", another, tools), Ruling("re-plan", "w", "y", "c"))
    plan.criteria_results = [{"status": "passed", "why": ""}, {"status": "passed", "why": ""}]
    fail_twice(plan, newer)
    assert plan.verdict(plan.steps[newer]) == (ESCALATE, f"step {newer} failed after 2 re-plans") and plan.state == "escalated"

    twenty = make("g", [{"does": "s", "tool": "write_file", "done_when": "x"}] * 20, tools, criteria=criteria)
    for i in range(1, 20):
        twenty.start(f"s{i}"); twenty.finish(f"s{i}", "done", "ok", evidence=f"c{i}")
    fail_twice(twenty, "s20")
    import pytest

    from aura.plans import PlanError

    with pytest.raises(PlanError, match="pass 20"):
        twenty.replan(make("g", spec * 2, tools), Ruling("re-plan", "w", "y", "c"))


def test_failed_check_an_escalated_plan_starts_nothing_shows_why_and_lets_the_planner_run(settings):
    from fastapi.testclient import TestClient
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura = run_with(settings, [WRITE, {"does": "Tidy", "tool": "search_vault", "done_when": "x"}], [{"kind": "judged"}],
                    *two_reasons(tool_turn(call("search_vault", query="moon")), finish("s2")))
    plan = the_plan(aura)
    assert plan.state == "escalated" and plan.steps["s2"].status == "skipped"  # nothing else started
    assert "stopped itself" in results(aura, "finish_step")[-1]
    assert not aura._plan_running()  # T6's planner may propose its replacement
    shown = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1").get("/v1/plans/active", headers=AUTH).json()
    assert shown["plan"] is None and shown["escalated"]["state"] == "escalated"
    assert "no goal criterion" in shown["escalated"]["escalated"]
    copy = next(aura.toolbox.plans.copy_dir.glob("*.md")).read_text()
    assert "escalated (step s1 failed twice" in copy


# ── T7: what no tool covers is shown, and the user chooses (D11) ────────────────────────────────

GAPS = [{"name": "Chart Maker", "why": "draw the tide chart"}, {"name": "search_vault", "why": "a tool Aura has"}]


def test_gap_is_on_the_plan_card_and_never_named_after_a_tool_aura_has():
    from aura.tools.plans import card, preview

    tools = {"search_vault", "write_file", "run_python", "develop_skill"}
    text = card("Write a note on tides", NOTE_STEPS, tools, None, MOON, GAPS)
    assert "Not covered by any of Aura's tools:" in text and "- chart_maker: draw the tide chart" in text
    assert "search_vault: a tool Aura has" not in text
    assert "each ask you again" in text  # choosing grants nothing
    assert preview("Write a note on tides", NOTE_STEPS, tools, None, MOON, GAPS)["gaps"] == [
        {"name": "chart_maker", "why": "draw the tide chart"}]
    assert "Not covered" not in card("Write a note on tides", NOTE_STEPS, tools, None, MOON)


def gap_plan(choice=None):
    from aura.plans import make

    tools = {"search_vault", "write_file", "run_python", "develop_skill"}
    plan = make("Write a note on tides", NOTE_STEPS, tools, criteria=MOON, gaps=GAPS)
    return plan, tools


def test_gap_choices_add_a_carded_step_or_a_ruling_and_install_nothing():
    import pytest

    from aura.plans import PlanError

    plan, tools = gap_plan()
    assert [g["name"] for g in plan.open_gaps] == ["chart_maker"] and not plan.ended
    step = plan.resolve_gap("chart_maker", "python", tools)
    assert (step.id, step.tool, step.status) == ("s3", "run_python", "pending") and "draw the tide chart" in step.does
    assert plan.open_gaps == [] and plan.gaps[0]["choice"] == "python"
    with pytest.raises(PlanError, match="already answered"):
        plan.resolve_gap("chart_maker", "skip", tools)

    plan, tools = gap_plan()
    assert plan.resolve_gap("chart_maker", "workshop", tools).tool == "develop_skill"  # its own card: the usual build and audit

    plan, tools = gap_plan()
    assert plan.resolve_gap("chart_maker", "skip", tools) is None and len(plan.steps) == 2
    assert plan.rulings[-1].step == "chart_maker" and "skipped" in plan.rulings[-1].what

    plan, tools = gap_plan()
    with pytest.raises(PlanError, match="run_python isn't available"):
        plan.resolve_gap("chart_maker", "python", tools - {"run_python"})
    with pytest.raises(PlanError, match="no gap 'teleport'"):
        plan.resolve_gap("teleport", "skip", tools)
    with pytest.raises(PlanError, match="choice must be one of"):
        plan.resolve_gap("chart_maker", "install", tools)


def test_gap_keeps_the_plan_open_until_the_user_chooses(settings):
    from fastapi.testclient import TestClient
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    plan_args = call("make_plan", goal="Write a note on tides", steps=NOTE_STEPS, criteria=MOON, gaps=GAPS)
    aura, _ = make_aura(settings, tool_turn(plan_args), tool_turn(call("search_vault", query="moon")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="found")),
                        tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                        tool_turn(call("finish_step", step="s2", outcome="done", summary="saved")), AIMessage("Waiting on your choice."))
    list(aura.stream("Make a plan for a note on tides."))
    events = list(aura.resume([True]))
    while events and getattr(events[-1], "actions", None):
        events = list(aura.resume([True]))
    plan = the_plan(aura)
    assert plan.steps_done and not plan.complete and not plan.ended  # the goal is reached, a choice is owed
    assert "waiting for the user's choice" in results(aura, "finish_step")[-1]
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    shown = client.get("/v1/plans/active", headers=AUTH).json()["plan"]
    assert shown["gaps"] == [{"name": "chart_maker", "why": "draw the tide chart", "choice": ""}]
    assert client.post("/v1/plans/gap", json={"name": "chart_maker", "choice": "install"}, headers=AUTH).status_code == 422
    assert client.post("/v1/plans/gap", json={"name": "nope", "choice": "skip"}, headers=AUTH).status_code == 409
    answered = client.post("/v1/plans/gap", json={"name": "chart_maker", "choice": "skip"}, headers=AUTH)
    assert answered.status_code == 200 and answered.json()["plan"]["gaps"][0]["choice"] == "skip"
    assert the_plan(aura).complete
    entries = [json.loads(line) for line in settings.audit_log.read_text().splitlines() if line.strip()]
    assert [(e["gap"], e["choice"]) for e in entries if e.get("event") == "path_gap_answered"] == [("chart_maker", "skip")]


def test_gap_from_the_planner_reaches_the_plan_card(settings, monkeypatch):
    steps = [{"does": "Read the notes", "tool": "read_file", "done_when": "notes read", "check": {"kind": "tool_ok"}},
             {"does": "Summarize the notes", "tool": "think", "done_when": "summary drafted", "after": [1], "check": {"kind": "judged"}}]
    import dataclasses

    path = dataclasses.replace(_path(steps), gaps=[{"name": "chart_maker", "why": "draw the tide chart"}])
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args: path)
    aura, _ = make_aura(settings, creative_process=True)
    events = list(aura.stream("Read notes.txt and todo.md from my vault, then summarize both."))
    card = next(event for event in events if isinstance(event, ApprovalNeeded))
    assert "chart_maker: draw the tide chart" in card.actions[0].description


# ── code review, 2026-12-06 (T4 and T11) ────────────────────────────────────────────────────────

def test_review_a_deny_on_the_card_a_retry_raised_is_an_answer(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="Write a note on tides", steps=[WRITE], criteria=MOON)),
                        write("Tides follow the moon."), finish(),
                        write("Tides follow the moon. Sources: none.", overwrite=True), AIMessage("Stopped."))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))  # the plan card
    list(aura.resume([True]))  # the first write: it fails its check, and the model retries
    list(aura.resume([False]))  # Deny on the retry's card
    plan = the_plan(aura)
    assert plan.steps["s1"].denied and plan.state == "escalated" and "you denied write_file" in plan.escalated


def test_review_one_new_step_at_most_takes_over_a_failed_steps_attempts():
    from aura.plans import Ruling, make

    tools = {"write_file"}
    spec = {"does": "a", "tool": "write_file", "done_when": "x"}
    plan = make("g", [spec], tools, criteria=[{"kind": "file_exists", "path": "a.md"}])
    plan.start("s1"); plan.finish("s1", "failed", "no room")
    plan.retry("s1", Ruling("s1", "w", "y", "c"))
    plan.start("s1"); plan.finish("s1", "failed", "no file")
    plan.replan(make("g", [dict(spec, does="one"), dict(spec, does="two"), dict(spec, does="three")], tools),
                Ruling("re-plan", "w", "y", "c"))
    assert [s.attempts for s in plan.steps.values()] == [2, 0, 0]  # three writes of three files aren't three repeats


def test_review_a_python_check_that_failed_cant_be_waved_through_and_an_unavailable_sandbox_isnt_a_failure(settings, monkeypatch):
    from aura.path_checks import evaluate
    from aura.tools.sandbox import RunResult, Sandbox

    code = PY_CHECK["code"]
    assert evaluate(PY_CHECK, "", None, {code: "Couldn't run the code: the sandbox is unavailable. Docker isn't running"}).status == "unproven"

    monkeypatch.setattr(Sandbox, "run", lambda self, c, **k: RunResult("", "AssertionError", 1, False, 0.1, "c"))
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    steps = [{"does": "Find", "tool": "search_vault", "done_when": "listed", "check": PY_CHECK}]
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="g", steps=steps, criteria=MOON)),
                        tool_turn(call("search_vault", query="moon")), tool_turn(call("run_python", code=code)),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="found")),
                        tool_turn(call("search_vault", query="tide")),
                        tool_turn(call("finish_step", step="s1", outcome="done", summary="again", ruling="w — y — c")),
                        AIMessage("Done."))
    list(aura.stream("Make a plan."))
    events = list(aura.resume([True]))
    while events and getattr(events[-1], "actions", None):
        events = list(aura.resume([True]))
    step = the_plan(aura).steps["s1"]
    assert step.status == "failed"  # not done: its only proof failed and wasn't run again
    assert "Python check failed before" in results(aura, "finish_step")[-1]
    assert "then run_python with exactly the step's check code" in results(aura, "finish_step")[0]


def test_review_a_python_criterion_that_passed_stays_passed_until_its_code_fails():
    from aura.path_checks import PASSED
    from aura.plans import make
    from aura.tools.plans import _unproved_python, goal_results, progress

    criterion = {"kind": "python", "code": "assert 1 + 1 == 2"}
    plan = make("g", [{"does": "a", "tool": "think", "done_when": "x"}, {"does": "b", "tool": "think", "done_when": "y", "after": [1]}],
                {"run_python"}, criteria=[criterion])
    assert _unproved_python(plan) == [criterion["code"]] and "A goal criterion needs proof" in progress(plan)
    first = goal_results(plan, None, {criterion["code"]: "Exit code 0 (0.1s)."})
    assert first[0].status == PASSED
    plan.criteria_results = [{"status": first[0].status, "why": ""}]
    assert goal_results(plan, None, {})[0].status == PASSED  # the next step, or a review's Continue: still proved
    assert goal_results(plan, None, {criterion["code"]: "Exit code 1 (0.1s)."})[0].status == "failed"
    assert _unproved_python(plan) == []


def test_review_a_failed_think_step_isnt_told_to_call_a_tool_named_think():
    from aura.plans import make
    from aura.tools.plans import progress

    plan = make("g", [{"does": "Draft", "tool": "think", "done_when": "x", "check": {"kind": "file_exists", "path": "a.md"}}], set(),
                criteria=[{"kind": "file_exists", "path": "a.md"}])
    plan.start("s1"); plan.finish("s1", "failed", "a.md isn't there")
    text = progress(plan)
    assert "work it out again" in text and "call think" not in text


def test_the_running_plans_summary_carries_what_each_check_proved():
    """T8: the app marks each step proved, failed or done without proof."""
    from aura.plans import make
    from aura.tools.plans import summary

    plan = make("g", [{"does": "a", "tool": "think", "done_when": "x"}], set())
    plan.start("s1"); plan.finish("s1", "done", "thought")
    plan.steps["s1"].check_status = "unproven"
    shown = summary(plan)
    assert shown["steps"] == [{"id": "s1", "does": "a", "status": "done", "check": "unproven"}]
    assert shown["gaps"] == [] and shown["escalated"] == "" and shown["replans"] == 0


def test_t6_the_word_match_fallback_never_reaches_a_plan_card(settings, monkeypatch):
    """Live run in the app, 2026-12-06: the planner's reply didn't hold up, and the fallback (one
    "Use <tool>" step per matched tool, delete_path and tidy_vault among them) was put on the card."""
    from aura import path_planner

    fallback = path_planner.match("Plan: search my vault for notes about tides, then write a summary and delete the old one",
                                  ["search_vault", "write_file", "delete_path", "tidy_vault", "read_file"])
    assert fallback.source == "match" and len(fallback.steps) >= 2
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args: fallback)
    aura, model = make_aura(settings, AIMessage("Here is what I found."), creative_process=True)
    events = list(aura.stream("Plan: search my vault for notes about tides, then write a summary and delete the old one."))
    assert not any(isinstance(e, ApprovalNeeded) for e in events)  # no plan card: an ordinary turn
    assert len(model.agent_calls()) == 1
    planned = [json.loads(line) for line in settings.audit_log.read_text().splitlines() if '"path_planned"' in line]
    assert planned[-1]["source"] == "match"  # still recorded, so the Observer shows the planner fell back

def _enforced(settings, monkeypatch, *script, covers=None):
    from pathlib import Path as File
    from types import SimpleNamespace

    goal = "Plan: Read notes.md so that edits are traceable"
    aura, _ = make_aura(settings, *script, creative_process=True, intent_mode="enforce", guided_path=False)
    (settings.vault_dir / "notes.md").write_text("input")
    manager = aura.toolbox.skills
    original = manager.loaded

    def resolve(name, args):
        result = json.loads((File(__file__).parent/"fixtures/intent/read.json").read_text())
        result["Trace_ID"] = json.loads(args["trace_log"])["Trace_ID"]
        result["Nested_Whys"][0]["text"] = result["Resolution_Matrix"][0]["proof"] = "Plan: Read notes.md"
        return result

    def plan(text, *args, intent):
        assert "edits are traceable" in intent
        return _path([{"does":"Read notes.md", "tool":"read_file", "done_when":"Notes read",
                       "check":{"kind":"tool_ok"}, "covers": ["C1"] if covers is None else covers}], goal)

    monkeypatch.setattr(manager, "run_json", resolve)
    # Only the policy's skill check needs the synthetic loaded entry.
    policy = aura.toolbox.plans.intent_policy
    policy.manager = SimpleNamespace(run_json=resolve, loaded=lambda: [*original(), SimpleNamespace(name="resolve_why")])
    monkeypatch.setattr("aura.brain.path_planner.propose", plan)
    return aura, goal


def test_enforced_intent_approval_and_wrong_file(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, tool_turn(call("read_file", path="other.md")), AIMessage("Stopped"))
    events = list(aura.stream(goal))
    card = events[-1]
    assert isinstance(card, ApprovalNeeded), events
    assert card.actions[0].plan["intent"]["coverage"] == {"s1":["C1"]}
    list(aura.resume([True]))
    plan = aura.toolbox.plans.active()[-1]
    assert plan.intent["reference"] == card.actions[0].plan["intent"]["reference"]
    msgs = aura._agent.get_state(aura._config).values["messages"]
    assert any(isinstance(m, ToolMessage) and "file differs" in m.text for m in msgs)
    assert plan.steps["s1"].status == "pending"


def test_intent_busy_missing_coverage_and_fallback_do_not_act(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, covers=[])
    assert "held" in list(aura.stream(goal))[-1].text.lower()
    with aura._planner_lock:
        assert "busy" in list(aura.stream(goal))[-1].text
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: None)
    assert "No actions started" in list(aura.stream(goal))[-1].text
    assert not aura.toolbox.plans.active()


def test_intent_positive_read_and_preview_survive_reload(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, tool_turn(call("read_file", path="notes.md")), AIMessage("Read."))
    (settings.vault_dir / "notes.md").write_text("approved contents")
    card = list(aura.stream(goal))[-1]
    summary = card.actions[0].plan["intent"]["summary"]
    assert "edits are traceable" in summary and "s1" in summary
    assert aura.pending()["actions"][0]["plan"]["intent"]["summary"] == summary
    list(aura.resume([True]))
    assert aura.toolbox.plans.active()[-1].steps["s1"].status == "running"
    messages = aura._agent.get_state(aura._config).values["messages"]
    assert any(isinstance(m, ToolMessage) and "approved contents" in m.text for m in messages)


def test_changed_input_before_approval_opens_nothing(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, AIMessage("Waiting"))
    source = settings.vault_dir / "notes.md"
    source.write_text("first")
    assert isinstance(list(aura.stream(goal))[-1], ApprovalNeeded)
    source.write_text("replaced")
    list(aura.resume([True]))
    assert not aura.toolbox.plans.active()


def test_changed_input_holds_the_affected_step_after_approval(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, AIMessage("Waiting"))
    source = settings.vault_dir / "notes.md"
    source.write_text("first")
    assert isinstance(list(aura.stream(goal))[-1], ApprovalNeeded)
    list(aura.resume([True]))
    check = aura._plan_steps.intent_problem
    (settings.vault_dir / "unrelated.md").write_text("change")
    assert check("read_file", {"path": "notes.md"}) is None
    source.unlink()
    assert "s1" in check("read_file", {"path": "notes.md"})
    assert check("plan_status", {}) is None


def test_stale_intent_before_approval_opens_nothing(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, AIMessage("Stopped"))
    card = list(aura.stream(goal))[-1]
    ref = card.actions[0].plan["intent"]["reference"]
    records = aura.toolbox.plans.intent_policy.records
    revised = records.current(ref)
    revised["resolution"]["revision"] += 1
    records.save(revised, ref["digest"])
    list(aura.resume([True]))
    assert not aura.toolbox.plans.active()


def test_explicit_purpose_reply_is_bound_to_this_question(settings, monkeypatch):
    import re
    from pathlib import Path as File

    aura, _ = _enforced(settings, monkeypatch)
    goal = "Plan: Read notes.md"

    def resolver(name, args):
        r = json.loads((File(__file__).parent / "fixtures/intent/read.json").read_text())
        r.update(json.loads(args["trace_log"]))
        r.pop("previous")
        node = r["Nested_Whys"][0]
        row = r["Resolution_Matrix"][0]
        node["text"] = row["proof"] = goal
        if args["user_context"]:
            assert args["user_context"] == "edits are traceable"
            r["Nested_Whys"][1].update(id="Outcome", source="context")
            r["Root_Intent_Map"][0].update(id="Outcome", source="context")
            node["serves"] = row["roots"] = ["Outcome"]
        else:
            r["status"] = "needs_clarification"
            node.update(serves=[], stop="missing_evidence")
            r["Nested_Whys"].pop()
            r["Root_Intent_Map"] = []
            row.update(roots=[], state="open")
            r["Conflict_Report"] = [{"kind":"ambiguous", "ids":["C1"], "evidence":"Purpose unconfirmed.",
                                     "blocking":True, "proposal":"Explain.", "question":"Why?"}]
        return r

    def propose(text, *args, **kwargs):
        return _path([{"does":"Read notes.md", "tool":"read_file", "done_when":"Read", "covers":["C1"]}], text)

    monkeypatch.setattr(aura.toolbox.plans.intent_policy.manager, "run_json", resolver)
    monkeypatch.setattr("aura.brain.path_planner.propose", propose)
    question = list(aura.stream(goal))[-1].text
    prefix = re.search(r"Purpose [a-f0-9]{10}:", question).group()
    assert "No actions started" in list(aura.stream("Purpose 0000000000: guessed"))[-1].text
    card = list(aura.stream(prefix + " edits are traceable"))[-1]
    assert card.actions[0].plan["intent"]["reference"]["revision"] == 2


def test_missing_binding_cannot_silently_restore_legacy_behavior(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, AIMessage("Waiting"))
    list(aura.stream(goal))
    list(aura.resume([True]))
    store = aura.toolbox.plans
    plan = store.active()[-1]
    data = plan.to_dict()
    data.pop("intent")
    store.state.put_record("plan", plan.id, "active", data)
    assert aura._plan_steps.intent_problem("read_file", {"path":"notes.md"})
    assert store.change(plan.id, lambda p: p.stop()).stopped


def test_ordinary_summary_does_not_call_the_skill(settings, monkeypatch):
    aura, _ = make_aura(settings, AIMessage("Summary."), creative_process=True, intent_mode="enforce")
    monkeypatch.setattr(aura.toolbox.plans.intent_policy, "intake", lambda text: 1/0)
    assert aura.chat("Summarize notes.md") == "Summary."


def test_intent_advisory_failure_keeps_existing_planner(settings, monkeypatch):
    aura, _ = make_aura(settings, creative_process=True, intent_mode="advisory")
    monkeypatch.setattr("aura.brain.path_planner.propose",
                        lambda *args: _path([{"does":"Read notes.md","tool":"read_file","done_when":"Notes read"}]))
    events = list(aura.stream("Plan: Read notes.md"))
    assert "unavailable" in events[0].text
    assert isinstance(events[-1], ApprovalNeeded) and "intent" not in events[-1].actions[0].plan


def test_intent_routes_rank_before_card_and_reconsider_failure(settings, monkeypatch):
    from aura.path_planner import parse_routes

    aura, goal = _enforced(settings, monkeypatch, AIMessage("Waiting"))
    step = {"does": "Read notes.md", "tool": "read_file", "done_when": "Read", "covers": ["C1"]}
    strong = {**step, "check": {"kind": "contains", "path": "notes.md", "text": "approved"}}
    raw = {"steps": [step], "alternatives": [
        {"steps": [strong]},
        {"steps": [{**step, "tool": "external"}, step]},
        {"steps": [{**step, "does": "Read other.md"}]},
    ]}
    path = parse_routes(json.dumps(raw), goal, {"read_file": "read"})
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: path)
    card = list(aura.stream(goal))[-1].actions[0].plan["intent"]
    assert "stronger checks" in card["summary"]
    assert sum(bool(c["blockers"]) for c in card["routing"]["candidates"]) == 2
    list(aura.resume([True]))
    store = aura.toolbox.plans
    plan = store.active()[-1]
    assert plan.steps["s1"].check == strong["check"]
    plan.start("s1")
    plan.finish("s1", "failed", "missing text")
    store.save(plan)
    assert "Route failed" in aura._plan_steps.intent_problem("read_file", {"path": "notes.md"})
    next_card = list(aura.stream(goal))[-1].actions[0].plan["intent"]
    assert next_card["routing"]["winner"] != card["routing"]["winner"]
    assert "This route failed" in next_card["summary"]
    assert store.active()[-1].intent["ticket"] == plan.intent["ticket"]


def test_intent_missing_first_input_holds_plan(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch)
    (settings.vault_dir / "notes.md").unlink()
    assert "Missing prerequisite" in list(aura.stream(goal))[-1].text
    assert not aura.toolbox.plans.active()


def test_rejected_routes_are_audited_without_a_card(settings, monkeypatch):
    from aura.path_planner import parse_routes

    aura, goal = _enforced(settings, monkeypatch)
    rejected = parse_routes('{"steps":[{"tool":"external"}]}', goal, {})
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: rejected)
    assert "unavailable steps" in list(aura.stream(goal))[-1].text
    entries = [json.loads(line) for line in settings.audit_log.read_text().splitlines()]
    event = next(e for e in entries if e["event"] == "plan_intent_routing")
    assert event["routing"]["winner"] is None and event["routing"]["candidates"][0]["blockers"]
    assert not aura.toolbox.plans.active()


def test_denied_intent_step_cannot_be_routed_around(settings, monkeypatch):
    aura, goal = _enforced(settings, monkeypatch, AIMessage("Waiting"))
    list(aura.stream(goal))
    list(aura.resume([True]))
    store = aura.toolbox.plans
    plan = store.active()[-1]
    plan.start("s1")
    plan.deny("s1", "Denied")
    store.save(plan)
    other = _path([{"does": "Read notes.md", "tool": "read_file", "done_when": "Read",
                    "covers": ["C1"], "check": {"kind": "file_exists", "path": "notes.md"}}], goal)
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **kw: other)
    assert "step was denied" in list(aura.stream(goal))[-1].text
    assert not store.active()
