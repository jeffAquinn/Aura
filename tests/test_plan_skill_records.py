"""A running plan's records of a skill step's result (packet 18).

Aura's ruling on packet 17, question 3, with the user's word (2026-12-27): the audit rows a plan writes about
a step keep a skill's text out, recording what happened in fixed words and how long the result was, as the
halt record does. The plan's own status, which the user reads, keeps the text.
"""

from __future__ import annotations

import dataclasses

from conftest import make_aura

from aura import path_checks
from aura.plans import make

SECRET = "account 12-3456, code plum"
CRASH = f"Exit code 1 (0.3s).\nstderr:\nTraceback: {SECRET}"
STEP = {"does": "Tidy the note", "tool": "skill_tidy", "done_when": "tidied"}
SEARCH = {"does": "Find the note", "tool": "search_vault", "done_when": "listed"}
JUDGED = [{"kind": "judged"}]


def running(settings, step, tools):
    aura, _ = make_aura(dataclasses.replace(settings, guided_path=True))
    aura.toolbox.plans.create(make("Tidy my note", [step], tools, criteria=JUDGED))
    return aura


def rows(aura, event):
    return [row for row in aura.toolbox.audit.entries() if row["event"] == event]


def test_a_check_gives_its_reason_with_and_without_the_result_it_quotes(tmp_path):
    """The check doesn't know which tool's result it reads, so it gives both forms and the caller chooses."""
    ok = {"kind": "tool_ok"}
    for result, plain in ((CRASH, "sandbox result"),
                          (f"Error: couldn't tidy {SECRET}", "the tool returned an error or a refusal"),
                          (f"No lines matched {SECRET}", "the tool found nothing"),
                          ("", "the tool returned nothing")):
        checked = path_checks.evaluate(ok, result, None)
        assert checked.status == path_checks.FAILED and checked.plain == plain, result[:30]
        assert "12-3456" not in checked.plain and (not result or "12-3456" in checked.why), result[:30]
    code = {"kind": "python", "code": "print(1)"}
    failed = path_checks.evaluate(code, "", None, {"print(1)": f"Exit code 1 (0.1s).\nstderr:\n{SECRET}"})
    assert failed.plain == "the check's code didn't pass" and "12-3456" in failed.why
    # A reason that quotes no result is the same in both forms.
    counted = path_checks.evaluate({"kind": "count_at_least", "pattern": "x", "n": 3}, "x x", None)
    assert counted.plain == counted.why == "found 2, needed at least 3"
    assert path_checks.evaluate(ok, "All good.", None).plain == ""


def test_a_skill_steps_check_is_recorded_as_an_outcome_and_a_length(settings):
    aura = running(settings, STEP, {"skill_tidy"})
    aura._plan_steps.advance("skill_tidy", "call-1", CRASH)
    (checked,) = rows(aura, "path_step_checked")
    assert checked["status"] == "failed"
    assert checked["why"] == f"sandbox result: exit code 1, {len(CRASH)} characters"
    for row in aura.toolbox.audit.entries():
        if row["event"].startswith("path_"):
            assert "12-3456" not in str(row) and "plum" not in str(row) and "Traceback" not in str(row), row["event"]
    # The plan's own status, which the user reads, keeps what the step returned.
    step = aura.toolbox.plans.newest().steps["s1"]
    assert "12-3456" in step.check_why and step.check_why.startswith("sandbox result: Exit code 1")


def test_a_skill_steps_retry_is_recorded_from_its_check_not_its_summary(settings):
    """Code review, packet 18: the first build read the stored summary back and guessed which part was the
    result, so a skill that couldn't run, or a step that failed in Aura's own words, was recorded as "returned".
    What the audit may keep is now decided when the step fails, with the check and the result at hand, and kept
    on the step."""
    aura = running(settings, STEP, {"skill_tidy"})
    aura._plan_steps.advance("skill_tidy", "call-1", CRASH)
    (row,) = rows(aura, "path_self_corrected")
    assert row["why"] == f"check failed: sandbox result: exit code 1, {len(CRASH)} characters"
    assert "12-3456" not in str(row) and "plum" not in str(row)
    step = aura.toolbox.plans.newest().steps["s1"]
    assert step.recorded == row["why"] and "12-3456" in step.summary  # the status keeps the text; the record doesn't


def test_a_skill_that_couldnt_run_is_not_recorded_as_having_returned(settings):
    blocked = f"Couldn't run the skill: its files couldn't be made ready ({SECRET})"
    aura = running(settings, STEP, {"skill_tidy"})
    aura._plan_steps.advance("skill_tidy", "call-1", blocked)
    (row,) = rows(aura, "path_self_corrected")
    assert row["why"] == f"check failed: the tool returned an error or a refusal: couldn't run, {len(blocked)} characters"
    assert "12-3456" not in str(row)


def test_a_skill_step_that_makes_no_progress_keeps_auras_own_words(settings):
    from aura.plans import STEP_DETOURS
    from aura.tools.plans import off_path

    # No progress: the model called other tools instead. The reason is Aura's sentence and holds no result.
    aura = running(settings, STEP, {"skill_tidy"})
    for _ in range(STEP_DETOURS + 1):
        off_path(aura.toolbox.plans, "list_vault")
    step = aura.toolbox.plans.newest().steps["s1"]
    assert step.status == "failed" and step.recorded == step.summary == f"no progress: {STEP_DETOURS + 1} calls that weren't skill_tidy"


def test_a_skill_step_whose_tool_keeps_erroring_records_the_count_not_the_words(settings):
    """Whatever the error text begins with (the framework's own begins "Error invoking tool")."""
    from aura.plans import STEP_ERRORS

    aura = running(settings, STEP, {"skill_tidy"})
    for n in range(STEP_ERRORS):
        aura._plan_steps.advance("skill_tidy", f"call-{n}", f"Error invoking tool 'skill_tidy' with kwargs {SECRET}", errored=True)
    step = aura.toolbox.plans.newest().steps["s1"]
    assert step.status == "failed" and step.recorded == f"skill_tidy failed {STEP_ERRORS} times: error"
    assert "12-3456" in step.summary
    for row in aura.toolbox.audit.entries():
        if row["event"].startswith("path_"):
            assert "12-3456" not in str(row) and "plum" not in str(row), row


def test_what_the_audit_keeps_of_a_failed_step_is_saved_with_the_plan(settings):
    from aura.plans import Plan
    from aura.tools.plans import recorded_summary

    aura = running(settings, STEP, {"skill_tidy"})
    aura._plan_steps.advance("skill_tidy", "call-1", CRASH)
    plan = aura.toolbox.plans.newest()
    again = Plan.from_dict(plan.to_dict())
    assert again.steps["s1"].recorded == plan.steps["s1"].recorded != ""
    # A plan saved before this field existed: its failed skill step is recorded in fixed words, never its summary.
    old = plan.to_dict()
    for step in old["steps"]:
        step.pop("recorded")
    before = Plan.from_dict(old).steps["s1"]
    assert before.recorded == "" and recorded_summary(before) == "the step failed" and "12-3456" in before.summary


def test_a_passing_skill_step_records_nothing_of_its_result(settings):
    aura = running(settings, STEP, {"skill_tidy"})
    aura._plan_steps.advance("skill_tidy", "call-1", f"Exit code 0 (0.2s).\nstdout:\nTidied: {SECRET}")
    (checked,) = rows(aura, "path_step_checked")
    assert checked["status"] in ("passed", "unproven") and "12-3456" not in str(checked)
    assert "12-3456" in aura.toolbox.plans.newest().steps["s1"].summary  # the status keeps the summary


def test_any_other_tools_step_is_recorded_as_before(settings):
    aura = running(settings, SEARCH, {"search_vault"})
    aura._plan_steps.advance("search_vault", "call-1", "No notes matched 'tides'.")
    (checked,) = rows(aura, "path_step_checked")
    assert checked["status"] == "failed" and "No notes matched 'tides'" in checked["why"]
    from aura.tools.plans import recorded_summary

    found = aura.toolbox.plans.newest().steps["s1"]  # the retry row takes its summary, as before
    assert found.recorded == "" and recorded_summary(found) == found.summary and "No notes matched" in found.summary


def test_the_recorded_reason_for_each_kind_of_step():
    from aura.tools.plans import recorded_reason

    failed = path_checks.evaluate({"kind": "tool_ok"}, CRASH, None)
    assert recorded_reason("skill_tidy", failed, CRASH) == f"sandbox result: exit code 1, {len(CRASH)} characters"
    assert recorded_reason("search_vault", failed, CRASH) == failed.why
    assert recorded_reason(None, failed, CRASH) == failed.why  # a step with no tool
    counted = path_checks.evaluate({"kind": "count_at_least", "pattern": "x", "n": 3}, "x x", None)
    assert recorded_reason("skill_tidy", counted, "x x") == "found 2, needed at least 3: returned, 3 characters"
    passed = path_checks.evaluate({"kind": "tool_ok"}, "All good.", None)
    assert recorded_reason("skill_tidy", passed, "All good.") == "returned, 9 characters"
    # With no result at hand (the model finished the step itself), the outcome and length can't be said.
    assert recorded_reason("skill_tidy", failed, None) == "sandbox result"


def test_a_skill_step_stopped_by_a_security_hold_records_no_result_text(settings):
    """Aura on packet 18: a hold is a seventh way a step fails (Plan.fail_held). It stops the plan with a fixed
    sentence, so the retry row never falls back to the summary; this keeps it so if that changes."""
    from aura.tools.plans import _note_self_correction, recorded_summary

    aura = running(settings, STEP, {"skill_tidy"})
    aura._plan_steps.advance("skill_tidy", "call-1", CRASH)  # failed once: its retry is what a card would hold
    store = aura.toolbox.plans
    held = store.change(store.newest().id, lambda p: p.fail_held("s1", "A security hold closed this step's card."))
    step = held.steps["s1"]
    assert step.status == "failed" and step.recorded == recorded_summary(step) == "a security hold stopped the step"
    _note_self_correction(store, held, "s1")
    for row in aura.toolbox.audit.entries():
        if row["event"].startswith("path_"):
            assert "12-3456" not in str(row) and "plum" not in str(row) and "Traceback" not in str(row), row
    assert rows(aura, "path_self_corrected")[-1]["why"] == "a security hold stopped step s1"
