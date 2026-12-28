"""T1 of docs/orchestration.md: a plan's checks, its IDs, what runs next, and how failure spreads."""

import json
import sqlite3

import pytest

from aura.audit import AuditLog, category
from aura.plans import MAX_STEPS, Plan, PlanError, PlanStore, Ruling, Step, make
from aura.state import StateStore

TOOLS = {"search_vault", "read_file", "write_file", "web_search", "run_python", "ask_developer"}


def step(does="Do it", tool="think", done_when="it's done", **extra):
    return {"does": does, "tool": tool, "done_when": done_when, **extra}


def reasons(goal, steps, available=TOOLS, criteria=None):
    with pytest.raises(PlanError) as caught:
        make(goal, steps, available, criteria=criteria)
    return caught.value.reasons


def five_tasks() -> Plan:
    """Aura's own example: A; B and C after A; D after B and C; E after B."""
    return make("Ship the change", [
        step("Analyze intent", id="A"),
        step("Generate plan", after=["A"], id="B"),
        step("Fetch resources", tool="search_vault", after=["A"], id="C"),
        step("Implement", tool="write_file", after=["B", "C"], id="D"),
        step("Document", after=["B"], id="E"),
    ], TOOLS, plan_id="p-test")


def test_a_valid_plan_gets_ids_assigned_by_the_code_in_order():
    plan = five_tasks()
    assert plan.id == "p-test" and list(plan.steps) == ["s1", "s2", "s3", "s4", "s5"]
    assert plan.steps["s4"].after == ("s2", "s3") and plan.steps["s5"].after == ("s2",)
    assert [s.id for s in plan.ready()] == ["s1"]
    assert make("x", [step()], TOOLS).id.startswith("p-")


def test_positions_work_as_names_and_a_steps_own_name_wins():
    plan = make("x", [step(), step(after=[1]), step(after=["1", "2"])], TOOLS)
    assert plan.steps["s3"].after == ("s1", "s2")
    named = make("x", [step(id="2"), step(id="b", after=["2"])], TOOLS)  # "2" is step 1's own name
    assert named.steps["s2"].after == ("s1",)


def test_every_problem_is_reported_at_once():
    found = reasons("", [
        step(does=""),
        step(tool="teleport"),
        step(done_when=""),
        step(after=["nope"]),
        step(tool="make_plan"),
        step(after=["6"], id="6"),
        step(id="6"),
    ])
    assert "the plan needs a goal" in found
    assert any("step 1 needs 'does'" in r for r in found)
    assert any("no tool 'teleport'" in r for r in found)
    assert any("step 3 needs 'done_when': one checkable result" in r for r in found)
    assert any("waits for 'nope'" in r for r in found)
    assert any("make_plan can't be a step" in r for r in found)
    assert any("step 6 can't wait for itself" in r for r in found)
    assert any("'6' is already used by step 6" in r for r in found)


def test_a_tool_that_isnt_available_now_is_refused_but_think_and_review_always_work():
    assert any("no tool 'web_search'" in r for r in reasons("x", [step(tool="web_search")], {"read_file"}))
    assert make("x", [step(tool="think"), step(tool="review")], set()).steps["s2"].tool == "review"


def test_cycles_are_refused_with_their_path():
    found = reasons("x", [step(after=["3"]), step(after=["1"]), step(after=["2"])])
    assert len(found) == 1 and found[0].startswith("steps wait for each other in a circle: step")


def test_limits():
    assert any(f"at most {MAX_STEPS}" in r for r in reasons("x", [step() for _ in range(MAX_STEPS + 1)]))
    assert any("one line" in r for r in reasons("x", [step(does="x" * 301)]))
    assert any("keep it under 500" in r for r in reasons("g" * 501, [step()]))
    assert reasons("x", []) == ["the plan needs a list of steps"]
    assert reasons("x", "not a list") == ["the plan needs a list of steps"]
    assert any("isn't an object" in r for r in reasons("x", ["just text"]))


def test_a_failure_blocks_only_what_depends_on_it():
    plan = five_tasks()
    plan.start("s1"); plan.finish("s1", "done", "intent is clear")
    assert [s.id for s in plan.ready()] == ["s2", "s3"]  # independent: either may go first
    plan.start("s2"); plan.finish("s2", "done", "plan written")
    plan.start("s3"); plan.finish("s3", "failed", "the vault search found nothing")
    assert plan.steps["s4"].status == "blocked"  # D: waits for the failed C
    assert [s.id for s in plan.ready()] == ["s5"]  # E: only waits for B
    plan.start("s5"); plan.finish("s5", "done", "documented")
    assert not plan.complete and not plan.ended  # C may still be retried once


def test_failure_spreads_to_every_descendant_and_a_retry_clears_it():
    plan = make("x", [step(tool="search_vault"), step(after=[1]), step(after=[2])], TOOLS)
    plan.start("s1"); plan.finish("s1", "failed", "no index")
    assert [plan.steps[s].status for s in ("s2", "s3")] == ["blocked", "blocked"]
    plan.retry("s1", Ruling("s1", "search by title instead", "the index is missing", "slower"))
    assert [plan.steps[s].status for s in ("s1", "s2", "s3")] == ["pending", "pending", "pending"]
    assert plan.rulings[0].line() == "Ruling (s1): search by title instead — the index is missing — slower"
    plan.start("s1"); plan.finish("s1", "failed", "still nothing")
    # T4: the retry is spent and nothing code can check fixes the goal, so the path stops itself.
    assert plan.state == "escalated" and "no goal criterion" in plan.escalated
    with pytest.raises(PlanError, match="stopped itself"):
        plan.retry("s1", Ruling("s1", "again", "why not", "time"))
    assert plan.ended and not plan.complete


def test_a_tool_step_is_done_only_with_evidence():
    plan = make("x", [step(tool="write_file"), step()], TOOLS)
    plan.start("s1")
    with pytest.raises(PlanError, match="write_file hasn't returned a result"):
        plan.finish("s1", "done", "I wrote it")  # a claim alone
    plan.finish("s1", "done_with_concerns", "written; the title may be wrong", evidence=True)
    assert plan.steps["s1"].status == "done" and plan.steps["s1"].outcome == "done_with_concerns"
    plan.start("s2"); plan.finish("s2", "done", "thought it through")  # think: no tool, no evidence needed
    assert plan.complete and plan.ended


def test_transitions_that_dont_fit_are_refused():
    plan = make("x", [step(), step(after=[1])], TOOLS)
    with pytest.raises(PlanError, match="s2 can't start: it waits for s1"):
        plan.start("s2")
    with pytest.raises(PlanError, match="no step 's9'"):
        plan.start("s9")
    with pytest.raises(PlanError, match="s1 is pending, not running or waiting"):
        plan.finish("s1", "done", "")
    plan.start("s1")
    with pytest.raises(PlanError, match="s1 can't start: it is running"):
        plan.start("s1")
    with pytest.raises(PlanError, match="outcome must be one of"):
        plan.finish("s1", "great", "")


def test_waiting_needs_input_skip_and_stop():
    plan = make("x", [step(tool="write_file"), step(after=[1]), step()], TOOLS)
    plan.start("s1"); plan.wait("s1")  # an approval card is open
    plan.resume("s1"); plan.finish("s1", "needs_input", "which folder?")
    assert plan.steps["s1"].status == "waiting" and plan.ready()[0].id == "s3"
    plan.skip("s1", Ruling("s1", "leave it out", "the user said so", "no note saved"))
    assert plan.steps["s2"].status == "blocked"
    assert plan.stop() == ["s2", "s3"] and plan.ended
    with pytest.raises(PlanError, match="was stopped"):
        plan.start("s3")


def test_a_plan_round_trips_through_its_storage_shape():
    plan = five_tasks()
    plan.start("s1"); plan.finish("s1", "done", "ok")
    plan.rulings.append(Ruling("s3", "what", "why", "cost"))
    again = Plan.from_dict(plan.to_dict())
    assert again == plan and again.to_dict() == plan.to_dict()


# ── T2: plans kept in state.sqlite, every change in the audit log ─────────────────────────────



@pytest.fixture
def store(tmp_path):
    state = StateStore(tmp_path / "state.sqlite")
    audit = AuditLog(tmp_path / "actions.jsonl")
    yield PlanStore(state, audit), state, tmp_path / "actions.jsonl"
    state.close()


def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_plan_and_each_change_survive_a_restart(store, tmp_path):
    plans, state, _ = store
    plan = plans.create(five_tasks())
    plans.change(plan.id, lambda p: (p.start("s1"), p.finish("s1", "done", "intent is clear")))
    state.close()
    reopened = PlanStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "actions.jsonl"))
    again = reopened.get(plan.id)
    assert again.steps["s1"].status == "done" and [s.id for s in again.ready()] == ["s2", "s3"]
    assert [p.id for p in reopened.active()] == [plan.id]


def test_a_stale_change_is_refused(store):
    plans, _, _ = store
    plan = plans.create(five_tasks())
    first, second = plans.get(plan.id), plans.get(plan.id)  # two readers of the same version
    first.start("s1")
    plans.save(first)
    second.start("s1")
    with pytest.raises(PlanError, match="changed since it was read"):
        plans.save(second)
    assert plans.get(plan.id).steps["s1"].attempts == 1  # the stale write changed nothing


def test_a_refused_transition_saves_nothing(store):
    plans, _, log = store
    plan = plans.create(five_tasks())
    before = len(events(log))
    with pytest.raises(PlanError, match="can't start"):
        plans.change(plan.id, lambda p: p.start("s4"))
    assert plans.get(plan.id).version == plan.version and len(events(log)) == before


def test_every_change_is_an_audit_event_the_observer_shows(store):
    plans, _, log = store
    plan = plans.create(make("Tidy Ideas", [step(tool="search_vault"), step(after=[1])], TOOLS))
    plans.change(plan.id, lambda p: p.start("s1"))
    plans.change(plan.id, lambda p: p.finish("s1", "failed", "no notes"))  # retryable, but…
    plans.change(plan.id, lambda p: p.stop())  # …Stop ends the plan anyway
    recorded = [(e["event"], e.get("step"), e.get("status")) for e in events(log)]
    assert recorded == [("plan_created", None, None), ("plan_step", "s1", "running"), ("plan_step", "s1", "failed"),
                        ("plan_step", "s2", "blocked"), ("plan_step", "s2", "skipped"), ("plan_ended", None, None)]
    assert {category(e["event"]) for e in events(log)} == {"actions"}
    created = events(log)[0]
    assert created["plan"] == plan.id and created["steps"] == 2 and created["goal"] == "Tidy Ideas"
    assert plans.active() == [] and plans.get(plan.id).ended


def test_results_are_kept_short(store):
    plans, _, _ = store
    plan = plans.create(make("x", [step()], TOOLS))
    plans.change(plan.id, lambda p: (p.start("s1"), p.finish("s1", "done", "word " * 1000)))
    assert len(plans.get(plan.id).steps["s1"].summary) <= 600


def test_plans_work_in_todays_database_without_a_migration_of_their_own(tmp_path):
    from aura.state import SCHEMA_VERSION
    path = tmp_path / "state.sqlite"
    StateStore(path).close()
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION  # plans are records: no table of their own
    state = StateStore(path)
    plans = PlanStore(state, AuditLog(tmp_path / "a.jsonl"))
    assert plans.get(plans.create(five_tasks()).id).goal == "Ship the change"
    state.close()


def test_an_unknown_plan_is_reported(store):
    plans, _, _ = store
    with pytest.raises(PlanError, match="no plan 'p-nope'"):
        plans.get("p-nope")


# ── T3: a Markdown copy in _scratch/Plans/, for reading only ──────────────────────────────────


@pytest.fixture
def copied(tmp_path):
    state = StateStore(tmp_path / "state.sqlite")
    folder = tmp_path / "vault" / "_scratch" / "Plans"
    plans = PlanStore(state, AuditLog(tmp_path / "a.jsonl"), copy_dir=folder, mask=lambda s: s.replace("sk-" + "secret", "[masked]"))
    yield plans, folder
    state.close()


def test_the_copy_is_written_when_a_plan_starts_and_after_every_change(copied):
    plans, folder = copied
    plan = plans.create(make("Write a research note on Quantum Computing!", [
        step("Search the vault", tool="search_vault", done_when="notes listed"),
        step("Draft it", after=[1], done_when="a draft"),
    ], TOOLS))
    (copy,) = folder.iterdir()
    assert copy.name == f"{plan.created[:10]}-write-a-research-note-on-quantum-{plan.id}.md"
    text = copy.read_text()
    assert text.startswith("# Plan: Write a research note on Quantum Computing!\n")
    assert "Aura never reads it back" in text and "| s2 | Draft it | pending | think | s1 | a draft |" in text
    plans.change(plan.id, lambda p: p.start("s1"))
    plans.change(plan.id, lambda p: p.finish("s1", "failed", "no index"))
    plans.change(plan.id, lambda p: p.retry("s1", Ruling("s1", "search titles", "no index", "slower")))
    text = copy.read_text()
    assert "| s1 | Search the vault | pending | search_vault |  | notes listed |" in text
    assert "- Ruling (s1): search titles — no index — slower" in text


def test_editing_or_deleting_the_copy_changes_nothing(copied):
    plans, folder = copied
    plan = plans.create(make("x", [step(), step(after=[1])], TOOLS))
    (copy,) = folder.iterdir()
    copy.write_text("| s1 | done |\n| s2 | done |\n")  # a hand edit claiming everything is done
    assert plans.get(plan.id).steps["s1"].status == "pending" and not plans.get(plan.id).complete
    copy.unlink()
    plans.change(plan.id, lambda p: p.start("s1"))
    assert "| s1 | Do it | running |" in copy.read_text()  # rewritten from the stored plan


def test_the_copy_masks_secrets_and_keeps_a_summary_on_one_line(copied):
    plans, folder = copied
    plan = plans.create(make("x", [step()], TOOLS))
    plans.change(plan.id, lambda p: p.start("s1"))
    plans.change(plan.id, lambda p: p.finish("s1", "done", "key sk-" + "secret\nsecond | line"))
    text = next(folder.iterdir()).read_text()
    assert "sk-" + "secret" not in text and "[masked]" in text
    assert "key [masked] second \\| line" in text  # one table row, its pipes escaped


def test_a_copy_that_cant_be_written_never_stops_the_plan(tmp_path):
    state = StateStore(tmp_path / "state.sqlite")
    blocker = tmp_path / "file-not-folder"
    blocker.write_text("x")
    plans = PlanStore(state, AuditLog(tmp_path / "a.jsonl"), copy_dir=blocker / "Plans")
    plan = plans.create(make("x", [step()], TOOLS))
    plans.change(plan.id, lambda p: p.start("s1"))
    assert plans.get(plan.id).steps["s1"].status == "running"
    state.close()


def test_a_name_with_nothing_usable_still_gets_a_file(copied):
    plans, folder = copied
    plan = plans.create(make("!!! ???", [step()], TOOLS))
    assert next(folder.iterdir()).name == f"{plan.created[:10]}-plan-{plan.id}.md"


def test_copies_live_in_the_temporary_folder_and_are_swept_like_any_scratch_file(tmp_path):
    import time

    from aura.plans import copy_folder
    from aura.tools.vault import Vault

    vault_root = tmp_path / "vault"
    vault_root.mkdir()
    audit = AuditLog(tmp_path / "a.jsonl")
    state = StateStore(tmp_path / "state.sqlite")
    plans = PlanStore(state, audit, copy_dir=copy_folder(vault_root))
    plans.create(make("x", [step()], TOOLS))
    folder = vault_root / "_scratch" / "Plans"
    assert copy_folder(vault_root) == folder and len(list(folder.iterdir())) == 1
    vault = Vault(vault_root, audit)
    assert vault.sweep_scratch(trash_dir=tmp_path / "trash") == []  # just written: kept
    swept = vault.sweep_scratch(now=time.time() + 8 * 86_400, trash_dir=tmp_path / "trash")
    assert swept == ["_scratch/Plans"] and not folder.exists()
    state.close()


# ── The Creative Process, T2: each step carries a check (creative-process-path-design.md, D9) ─────


def test_check_defaults_to_tool_ok_for_tool_steps_and_judged_for_think_and_review():
    plan = make("Report", [step("Find notes", tool="search_vault"), step("Draft"), step("Look", tool="review")], TOOLS)
    assert [s.check for s in plan.steps.values()] == [{"kind": "tool_ok"}, {"kind": "judged"}, {"kind": "judged"}]


def test_check_is_validated_with_the_other_reasons():
    got = reasons("Report", [step("Save", tool="write_file", check={"kind": "contains", "path": "r.md"}),
                             step("Count", tool="web_search", check={"kind": "vibes"})])
    assert any("step 1" in r and "'text'" in r for r in got)
    assert any("step 2" in r and "kind" in r for r in got)


def test_check_is_kept_and_stored(tmp_path):
    from aura.plans import render

    plan = make("Report", [step("Save it", tool="write_file", check={"kind": "file_exists", "path": "Reports/r.md"})],
                TOOLS)
    assert plan.steps["s1"].check == {"kind": "file_exists", "path": "Reports/r.md"}
    store = PlanStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "audit.jsonl"))
    saved = store.create(plan)
    assert store.get(saved.id).steps["s1"].check == {"kind": "file_exists", "path": "Reports/r.md"}
    assert "file exists: Reports/r.md" in render(store.get(saved.id))


def test_a_plan_stored_before_checks_reads_back_with_the_default():
    from aura.plans import Plan

    data = make("Old", [step("Find", tool="search_vault")], TOOLS).to_dict()
    for s in data["steps"]:
        s.pop("check"), s.pop("check_status", None), s.pop("check_why", None)
    assert Plan.from_dict(data).steps["s1"].check == {"kind": "tool_ok"}


def test_check_is_on_the_plan_card():
    from aura.tools.plans import preview

    card = preview("Report", [step("Save", tool="write_file", check={"kind": "file_exists", "path": "r.md"})], TOOLS, None)
    assert card["steps"][0]["check"] == {"kind": "file_exists", "path": "r.md"}
    assert card["steps"][0]["check_line"] == "file exists: r.md"


def test_a_check_the_model_left_out_is_the_default():
    plan = make("Report", [step("Draft", check=None), step("Find", tool="search_vault", check=None)], TOOLS)
    assert [s.check["kind"] for s in plan.steps.values()] == ["judged", "tool_ok"]


def test_an_old_think_step_reads_back_judged():
    from aura.plans import Plan

    data = make("Old", [step("Draft")], TOOLS).to_dict()
    for s in data["steps"]:
        s.pop("check")
    assert Plan.from_dict(data).steps["s1"].check == {"kind": "judged"}


def test_a_think_step_cant_have_a_check_on_a_tool_result():
    got = reasons("Report", [step("Outline", check={"kind": "tool_ok"}),
                             step("List", tool="review", check={"kind": "count_at_least", "pattern": "x", "n": 1})])
    assert any("step 1" in r and "no tool result" in r for r in got)
    assert any("step 2" in r and "no tool result" in r for r in got)


def test_a_retry_clears_the_last_check():
    from aura.path_checks import CheckResult

    plan = make("R", [step("Save", tool="write_file")], TOOLS)
    plan.start("s1")
    plan.finish("s1", "done", "saved", evidence="c1", check=CheckResult("failed", "no file"))
    assert plan.steps["s1"].status == "failed"
    plan.retry("s1", Ruling("s1", "write again", "missing", "time"))
    assert plan.steps["s1"].check_status == "" and plan.steps["s1"].check_why == ""


# ── The Creative Process, T10: the goal's criteria (D12) ───────────────────────────────────────


def test_criteria_are_validated_with_the_plan():
    from aura.path_checks import CheckResult  # noqa: F401  (the results Plan.finish takes)

    plan = make("Note", [step("Save", tool="write_file")], TOOLS,
                criteria=[{"kind": "file_exists", "path": "Knowledge/n.md"}])
    assert plan.criteria == [{"kind": "file_exists", "path": "Knowledge/n.md"}]
    got = reasons("Note", [step("Save", tool="write_file")], criteria=[{"kind": "tool_ok"}] + [{"kind": "file_exists", "path": f"{i}.md"} for i in range(6)])
    assert any("criteria" in r and "tool_ok" in r for r in got) and any("at most 5" in r for r in got)
    assert make("Note", [step()], TOOLS).criteria == []  # a plan without criteria: nothing to gate


def criteria_plan():
    from aura.path_checks import CheckResult

    plan = make("Note", [step("Save", tool="write_file"), step("Edit", tool="write_file", after=[1])], TOOLS,
                criteria=[{"kind": "contains", "path": "n.md", "text": "moon"}, {"kind": "judged"}])
    return plan, CheckResult


def test_criteria_results_and_progress_are_recorded_after_each_step():
    plan, R = criteria_plan()
    plan.start("s1")
    plan.finish("s1", "done", "saved", evidence="c1", criteria=[R("passed"), R("unproven", "judged")])
    assert [r["status"] for r in plan.criteria_results] == ["passed", "unproven"] and plan.progress == [1]


def test_criteria_check_a_step_that_undoes_progress_fails():
    plan, R = criteria_plan()
    plan.start("s1")
    plan.finish("s1", "done", "saved", evidence="c1", criteria=[R("passed"), R("unproven")])
    plan.start("s2")
    plan.finish("s2", "done", "edited", evidence="c2", criteria=[R("failed", "n.md doesn't contain “moon”"), R("unproven")])
    s2 = plan.steps["s2"]
    assert s2.status == "failed" and "passed before this step" in s2.summary and "moon" in s2.summary
    assert plan.progress == [1]  # the baseline stays (code-review fix)


def test_criteria_gate_completion_when_every_step_is_done():
    plan, R = criteria_plan()
    for sid, call_id in (("s1", "c1"), ("s2", "c2")):
        plan.start(sid)
        plan.finish(sid, "done", "ok", evidence=call_id, criteria=[R("failed", "no moon"), R("unproven")])
    assert all(s.status == "done" for s in plan.steps.values())
    assert plan.ended and not plan.complete and plan.goal_unmet == ["n.md contains “moon”: no moon"]


def test_criteria_old_plans_read_back_without_criteria():
    from aura.plans import Plan

    data = make("Old", [step()], TOOLS).to_dict()
    for key in ("criteria", "criteria_results", "progress"):
        data.pop(key)
    old = Plan.from_dict(data)
    assert old.criteria == [] and old.progress == []


def test_criteria_are_in_the_markdown_copy():
    from aura.plans import render

    plan, R = criteria_plan()
    plan.start("s1")
    plan.finish("s1", "done", "saved", evidence="c1", criteria=[R("passed"), R("unproven", "judged")])
    text = render(plan)
    assert "## Goal criteria" in text and "n.md contains “moon”: passed" in text and "1 of 2 pass" in text


def test_criteria_unproven_is_never_complete():
    plan, R = criteria_plan()
    for sid, call_id in (("s1", "c1"), ("s2", "c2")):
        plan.start(sid)
        plan.finish(sid, "done", "ok", evidence=call_id, criteria=[R("passed"), R("unproven", "judged")])
    assert plan.steps_done and not plan.complete and plan.ended
    assert plan.state == "goal_unproven" and plan.goal_unproven == ["judged (unproven): judged"]


def test_criteria_regression_keeps_its_baseline_so_a_retry_cant_slip_through():
    plan, R = criteria_plan()
    plan.start("s1")
    plan.finish("s1", "done", "saved", evidence="c1", criteria=[R("passed"), R("unproven")])
    plan.start("s2")
    plan.finish("s2", "done", "edited", evidence="c2", criteria=[R("failed", "gone"), R("unproven")])
    assert plan.criteria_results[0]["status"] == "passed" and plan.progress == [1]
    plan.retry("s2", Ruling("s2", "same again", "x", "y"))
    plan.start("s2")
    plan.finish("s2", "done", "edited", evidence="c3", criteria=[R("failed", "gone"), R("unproven")])
    assert plan.steps["s2"].status == "failed"


def test_criteria_duplicates_count_once():
    plan = make("Note", [step()], TOOLS, criteria=[{"kind": "file_exists", "path": "a.md"}] * 6)
    assert plan.criteria == [{"kind": "file_exists", "path": "a.md"}]


def test_criteria_plan_ended_records_its_state(store):
    from aura.path_checks import CheckResult

    plans, _, log = store
    plan = plans.create(make("Note", [step("Save", tool="write_file")], TOOLS,
                             criteria=[{"kind": "file_exists", "path": "a.md"}]))

    def finish(p):
        p.start("s1")
        p.finish("s1", "done", "ok", evidence="c1", criteria=[CheckResult("failed", "missing")])
    plans.change(plan.id, finish)
    ended = [json.loads(line) for line in log.read_text().splitlines() if '"plan_ended"' in line]
    assert ended[-1]["state"] == "goal_unmet" and ended[-1]["criteria_passed"] == 0


def test_bound_plan_roundtrip_and_material_changes():
    p = five_tasks()
    p.intent = {"mode": "enforce", "coverage": {"s1": ["C1"]}}
    assert Plan.from_dict(p.to_dict()).intent == p.intent
    assert Plan.from_dict({k:v for k,v in p.to_dict().items() if k!="intent"}).intent is None
    with pytest.raises(PlanError, match="approval"):
        p.skip("s1", Ruling("s1","skip","reason","cost"))
    with pytest.raises(PlanError, match="approval"):
        p.resolve_gap("unknown", "skip", [])
    with pytest.raises(PlanError, match="approval"):
        p.replan(five_tasks(), Ruling("s1","change","reason","cost"))
    assert p.stop()


def test_a_copy_that_cant_keep_its_creation_time_is_not_published_and_leaves_nothing_behind(copied, monkeypatch):
    # Code review, 2026-12-23: the temporary file stayed in the folder, with the new text and a
    # modification time set back, where a search could reach it.
    import aura.plans as plans_module
    plans, folder = copied
    plan = plans.create(make("Write a research note", [step("Search the vault", tool="search_vault", done_when="notes listed")], TOOLS))
    before = {p.name: p.read_bytes() for p in folder.iterdir()}

    def fails(old, new):
        raise OSError("the time couldn't be set forward again")
    monkeypatch.setattr(plans_module, "keep_birth_time", fails)
    plan.objective = "Write a different note"
    plans._write_copy(plan)
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before  # the old copy, and no .tmp


# ── a review step holds back every later step (Aura's ruling on packet 10, 2026-12-26) ──


def reviewed() -> Plan:
    """s1; s2, a review after s1; s3, a later step that names nothing in `after`; s4 after s3."""
    return make("Write a note", [
        step("Find notes", tool="search_vault"),
        step("Check the outline with the user", tool="review", after=[1]),
        step("Fetch a source", tool="web_search"),
        step("Save the note", tool="write_file", after=[3]),
    ], TOOLS, plan_id="p-test")


def test_a_later_step_cant_start_while_a_review_step_is_ready_waits_or_runs_again_after_a_drop():
    # The review's Stop ends the whole plan, so a step that starts while the review is up does work the
    # person might have stopped. "Later" is the plan's own order: s3 names nothing in `after`.
    plan = reviewed()
    assert [s.id for s in plan.ready()] == ["s1", "s3"]  # the review isn't up yet: s1 isn't done
    plan.start("s1")
    plan.finish("s1", "done", "three notes", evidence="call-1")
    refused = "step s3 can't start: it comes after the review step s2, which the user hasn't passed yet"
    assert [s.id for s in plan.ready()] == ["s2"]  # ready to be raised: only the review is next
    with pytest.raises(PlanError, match=refused):
        plan.start("s3")
    plan.start("s2")
    plan.wait("s2")  # its card waits
    assert plan.ready() == []
    with pytest.raises(PlanError, match=refused):
        plan.start("s3")
    plan.resume("s2")  # its card was dropped with a stopped turn: running again
    assert plan.steps["s2"].status == "running" and plan.ready() == []
    with pytest.raises(PlanError, match=refused):
        plan.start("s3")
    assert plan.steps["s3"].status == "pending" and plan.steps["s3"].attempts == 0
    plan.wait("s2")  # raised again
    plan.finish("s2", "done", "The user pressed Continue on the review card.")
    assert [s.id for s in plan.ready()] == ["s3"]  # Continued: the later step starts
    assert plan.start("s3").status == "running"


def test_a_step_that_was_running_before_the_review_came_up_is_left_alone():
    plan = reviewed()
    plan.start("s1")
    plan.start("s3")  # started while the review was not up
    plan.finish("s1", "done", "three notes", evidence="call-1")
    assert [s.id for s in plan.ready()] == ["s2"] and plan.steps["s3"].status == "running"
    plan.wait("s3")  # it goes on as any running step: its own card, the answer, its result
    plan.resume("s3")
    plan.start("s2")
    plan.wait("s2")
    assert plan.finish("s3", "done", "a source", evidence="call-2").status == "done"
    # What comes after it is a start, and waits for the review like every later step.
    assert plan.ready() == []
    with pytest.raises(PlanError, match="step s4 can't start: it comes after the review step s2"):
        plan.start("s4")
    plan.finish("s2", "done", "The user pressed Continue on the review card.")
    assert [s.id for s in plan.ready()] == ["s4"]


def test_a_review_holds_back_a_later_review_and_nothing_that_comes_before_it():
    plan = make("Write a note", [
        step("Find notes", tool="search_vault"),
        step("Check the outline with the user", tool="review"),
        step("Check the sources with the user", tool="review"),
    ], TOOLS, plan_id="p-test")
    assert [s.id for s in plan.ready()] == ["s1", "s2"]  # s1 comes before the review; the second review waits its turn
    assert plan.start("s1").status == "running"
    with pytest.raises(PlanError, match="step s3 can't start: it comes after the review step s2"):
        plan.start("s3")
    plan.start("s2")
    plan.wait("s2")
    plan.finish("s2", "done", "The user pressed Continue on the review card.")
    assert [s.id for s in plan.ready()] == ["s3"]
    # A review that failed, was skipped or is blocked holds nothing back: it isn't up.
    blocked = reviewed()
    blocked.start("s1")
    blocked.finish("s1", "failed", "no notes")
    assert blocked.steps["s2"].status == "blocked" and [s.id for s in blocked.ready()] == ["s3"]


def test_a_hold_fails_a_step_whose_retry_was_at_its_card_and_the_plan_stops_itself():
    # The card a retry raises leaves its step failed. A hold that voids that card ends it as a Deny on
    # that card does: no further attempt, and the plan stops and asks, here with the hold's note.
    note = "A security hold stopped this work; nothing was carried out."
    plan = reviewed()
    plan.start("s3")
    plan.finish("s3", "failed", "the site was down")
    assert plan.state == "running" and plan.verdict(plan.steps["s3"])[0] == "retry"
    held = plan.fail_held("s3", note)
    assert (held.status, held.outcome, held.summary, held.attempts) == ("failed", "failed", note, 1)
    assert plan.state == "escalated" and plan.escalated == "a security hold stopped step s3"
    assert [s.status for s in plan.steps.values()] == ["skipped", "skipped", "failed", "skipped"]
    with pytest.raises(PlanError, match="stopped itself"):
        plan.retry("s3", Ruling("s3", "tried again", "to see", "nothing"))
    # A step that is done, or hasn't started, was at no card: it is refused.
    other = reviewed()
    with pytest.raises(PlanError, match="step s1 is pending, not running or waiting or failed"):
        other.fail_held("s1", note)


# ── a re-plan puts a review that is up first (Aura's ruling on packet 11, 2026-12-26) ──

REVIEW_FIRST = ("the review step s3 is up and the user hasn't passed it yet: put a review step first in the new steps, "
                "waiting for nothing")


def failed_its_retry(review_after: list[int]) -> Plan:
    """s1; s2, which has failed its retry, so the plan may be re-planned; s3, a review after `review_after`."""
    plan = make("Write a note", [
        step("Find notes", tool="search_vault"),
        step("Fetch a source", tool="web_search"),
        step("Check the outline with the user", tool="review", after=review_after),
    ], TOOLS, plan_id="p-test", criteria=[{"kind": "file_exists", "path": "a.md"}])
    plan.start("s1")
    plan.finish("s1", "done", "three notes", evidence="call-1")
    plan.start("s2")  # before the review is raised: s2 comes before it in the plan
    plan.finish("s2", "failed", "the site was down")
    plan.retry("s2", Ruling("s2", "another site", "the first was down", "a weaker source"))
    plan.start("s2")
    plan.finish("s2", "failed", "the page was empty")
    assert plan.verdict(plan.steps["s2"])[0] == "replan"
    return plan


def new_steps(*steps) -> Plan:
    return make("Write a note", list(steps), TOOLS)


@pytest.mark.parametrize("up", ["ready", "waiting", "running after a drop"])
def test_a_replan_that_doesnt_start_with_a_review_is_refused_while_a_review_is_up(up):
    # Counting the reviews owed let a re-plan move the review behind new work: the person's review was
    # up, and the new steps before it started without it.
    plan = failed_its_retry(review_after=[1])
    if up != "ready":
        plan.start("s3")
        plan.wait("s3")  # its card waits
    if up == "running after a drop":
        plan.resume("s3")
    assert plan.held_back(Step(id="s9", does="", tool="think", done_when="")) is plan.steps["s3"]  # the review is up
    before = plan.to_dict()
    later = new_steps(step("Fetch another source", tool="web_search"), step("Check the outline with the user", tool="review"))
    with pytest.raises(PlanError, match=REVIEW_FIRST) as refused:
        plan.replan(later, Ruling("s2", "another source", "two sites failed", "a weaker note"))
    assert len(refused.value.reasons) == 1 and plan.to_dict() == before  # one sentence to act on, and nothing changed
    # A review first in the list that waits for a later step is not first in the work either.
    waits = new_steps(step("Check the outline with the user", tool="review", after=[2]), step("Fetch another source", tool="web_search"))
    with pytest.raises(PlanError, match=REVIEW_FIRST):
        plan.replan(waits, Ruling("s2", "another source", "two sites failed", "a weaker note"))
    assert plan.to_dict() == before


def test_a_replan_that_starts_with_a_review_is_accepted_while_a_review_is_up():
    plan = failed_its_retry(review_after=[1])
    first = new_steps(step("Check the outline with the user", tool="review"), step("Fetch another source", tool="web_search"))
    added = plan.replan(first, Ruling("s2", "another source", "two sites failed", "a weaker note"))
    assert added == ["s3", "s4"] and [plan.steps[i].tool for i in added] == ["review", "web_search"]  # s3: the review kept
    assert [s.id for s in plan.ready()] == ["s3"]  # the review is still up, and holds back the step after it
    with pytest.raises(PlanError, match="step s4 can't start: it comes after the review step s3"):
        plan.start("s4")


def test_a_replan_takes_the_models_order_when_no_review_is_up():
    # The review waits for the failed step, so it is blocked, not up: the plan's own order holds a
    # later step back once the review comes up (`held_back`), wherever the re-plan puts it.
    plan = failed_its_retry(review_after=[2])
    assert plan.steps["s3"].status == "blocked"
    later = new_steps(step("Fetch another source", tool="web_search"), step("Check the outline with the user", tool="review", after=[1]))
    assert plan.replan(later, Ruling("s2", "another source", "two sites failed", "a weaker note")) == ["s4", "s5"]
    assert [plan.steps[i].tool for i in ("s4", "s5")] == ["web_search", "review"] and [s.id for s in plan.ready()] == ["s4"]
    # The review still owed must be there, as before.
    again = failed_its_retry(review_after=[2])
    with pytest.raises(PlanError, match="the plan still owes the user 1 review"):
        again.replan(new_steps(step("Fetch another source", tool="web_search")), Ruling("s2", "another source", "two failed", "weaker"))


@pytest.mark.parametrize("up", ["ready", "waiting", "running after a drop"])
def test_a_replan_keeps_the_review_that_is_up_itself_id_and_all(up):
    """Aura on packets 13 and 26: the first new step had to be a review, not the review the person was about
    to be asked, so a re-plan could swap that question for an emptier one, and a card already shown for it
    matched nothing afterwards. The review that is up is kept as it is; the model's leading review stands for it."""
    plan = failed_its_retry(review_after=[1])
    if up != "ready":
        plan.start("s3")
        plan.wait("s3")
    if up == "running after a drop":
        plan.resume("s3")
    review = plan.steps["s3"]
    was = (review.does, review.done_when, review.status, review.after)
    other = new_steps(step("Tell the user it went fine", tool="review"), step("Fetch another source", tool="web_search", after=[1]))
    added = plan.replan(other, Ruling("s2", "another source", "two sites failed", "a weaker note"))
    assert added == ["s3", "s4"]  # the model's first step is the review that was up; the rest are new
    kept = plan.steps["s3"]
    assert (kept.does, kept.done_when, kept.status, kept.after) == was and kept.does == "Check the outline with the user"
    assert plan.steps["s4"].after == ("s3",) and "s2" not in plan.steps
    assert list(plan.steps) == ["s1", "s3", "s4"]  # the review before the new work, in the plan's own order
    assert plan.held_back(plan.steps["s4"]) is kept
