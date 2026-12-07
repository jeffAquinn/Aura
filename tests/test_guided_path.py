"""The path guides itself, whatever the model (guided-path-design.md, 2026-12-06).

A live run on Mellum showed the path depending on the model: it never called finish_step, wandered
through tools that weren't the step's, and searched into the plan's own copy. So: code finishes a
step when its tool returns and its check passes; while a plan runs only the current step's tools are
shown; a step whose tool keeps failing fails; and search leaves out the request's own traces.
"""

import dataclasses
import json

from conftest import make_aura, tool_turn
from langchain_core.messages import AIMessage, ToolMessage

from aura.path_checks import evaluate


def call(name, **args):
    return {"name": name, "args": args, "id": f"{name}-{len(args)}-{abs(hash(json.dumps(args, sort_keys=True))) % 10_000}"}


def guided(settings):
    return dataclasses.replace(settings, guided_path=True)


SEARCH = {"does": "Find notes on tides", "tool": "search_vault", "done_when": "listed"}
WRITE = {"does": "Save the note", "tool": "write_file", "done_when": "saved", "after": [1],
         "check": {"kind": "contains", "path": "Knowledge/tides-note.md", "text": "moon"}}
MOON = [{"kind": "contains", "path": "Knowledge/tides-note.md", "text": "moon"}]


def start(settings, steps, *turns, criteria=None):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    plan = call("make_plan", goal="Write a note on tides", steps=steps, **({"criteria": criteria} if criteria else {}))
    aura, model = make_aura(guided(settings), tool_turn(plan), *turns, AIMessage("Done."))
    list(aura.stream("Make a plan for a note on tides."))
    events = list(aura.resume([True]))
    while events and getattr(events[-1], "actions", None):
        events = list(aura.resume([True]))
    return aura, model


def results(aura, name):
    messages = aura._agent.get_state(aura._config).values["messages"]
    return [str(m.content) for m in messages if isinstance(m, ToolMessage) and m.name == name]


def plan_of(aura):
    return aura.toolbox.plans.newest()


def test_code_finishes_a_step_when_its_tool_returns_and_its_check_passes(settings):
    """The model here never calls finish_step, as Mellum didn't."""
    aura, _ = start(settings, [SEARCH, WRITE],
                    tool_turn(call("search_vault", query="moon")),
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                    criteria=MOON)
    plan = plan_of(aura)
    assert [s.status for s in plan.steps.values()] == ["done", "done"] and plan.complete
    assert plan.steps["s1"].evidence and plan.steps["s2"].check_status == "passed"
    found = results(aura, "search_vault")[-1]
    assert "tides.md" in found  # the tool's own result is still there
    assert "[Plan] Step s1 is done" in found and "Next: s2" in found and "call write_file" in found
    assert "Every step is done" in results(aura, "write_file")[-1]
    entries = [json.loads(line) for line in aura.settings.audit_log.read_text().splitlines() if line.strip()]
    assert [e["step"] for e in entries if e["event"] == "path_step_checked"] == ["s1", "s2"]


def test_a_failed_check_fails_the_step_and_calling_the_tool_again_is_the_retry(settings):
    aura, _ = start(settings, [{**WRITE, "after": []}],
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides rise and fall.")),
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.", overwrite=True)),
                    criteria=MOON)
    first, second = results(aura, "write_file")
    assert "[Plan] Step s1 failed its check" in first and "Retry it now" in first
    assert "[Plan] Step s1 is done" in second
    step = plan_of(aura).steps["s1"]
    assert step.status == "done" and step.attempts == 2 and plan_of(aura).complete


def test_while_a_plan_runs_only_the_current_steps_tools_are_shown(settings):
    aura, _ = start(settings, [SEARCH, WRITE],
                    tool_turn(call("list_vault", path=".")),  # not the step's tool: Mellum's wandering
                    tool_turn(call("write_file", path="Knowledge/tides-note.md", content="x")),  # s2's tool, before s1 is done
                    tool_turn(call("search_vault", query="moon")))
    refused = results(aura, "list_vault")[-1]
    assert "isn't part of the plan's current step" in refused and "search_vault" in refused
    assert "isn't part of the plan's current step" in results(aura, "write_file")[-1]
    assert not (aura.settings.vault_dir / "Knowledge" / "tides-note.md").exists()
    plan = plan_of(aura)
    assert plan.steps["s1"].status == "done"
    assert aura._selection._shown() == frozenset({"plan_status", "finish_step", "write_file"})  # now s2's turn


def test_with_no_plan_running_the_tools_are_as_before(settings):
    aura, _ = make_aura(guided(settings), AIMessage("hi"))
    list(aura.stream("hello"))
    assert aura._selection.only() is None


def test_a_step_that_keeps_finding_nothing_stops_the_plan_instead_of_looping(settings):
    """The live run's case: the note the plan wanted didn't exist, and the model went looking for 13 calls."""
    read = {"does": "Read the note", "tool": "read_file", "done_when": "read"}
    aura, _ = start(settings, [read], *[tool_turn(call("read_file", path=f"missing-{n}.md")) for n in range(2)],
                    criteria=[{"kind": "file_exists", "path": "tides.md"}])
    plan = plan_of(aura)
    step = plan.steps["s1"]
    assert step.status == "failed" and step.attempts == 2 and "found nothing" in step.summary
    assert plan.state == "escalated" and "twice for the same reason" in plan.escalated
    first, second = results(aura, "read_file")
    assert "Retry it now" in first and "This plan stopped itself" in second


def test_a_step_whose_tool_errors_three_times_fails(settings):
    from aura.plans import STEP_ERRORS, make
    from aura.tools.plans import PlanSteps

    aura, _ = make_aura(guided(settings))
    store = aura.toolbox.plans
    store.create(make("g", [{"does": "Search", "tool": "search_vault", "done_when": "x"}], {"search_vault"},
                      criteria=[{"kind": "file_exists", "path": "a.md"}]))
    steps = PlanSteps(store, aura.toolbox.vault)
    notes = []
    for n in range(STEP_ERRORS):
        steps.started("search_vault")
        notes.append(steps.advance("search_vault", f"c{n}", "Error: the index is locked", errored=True))
    assert "1 of 3 before the step fails" in notes[0] and "failed its check" in notes[-1]
    step = store.newest().steps["s1"]
    assert step.status == "failed" and step.errors == 3 and "failed 3 times" in step.summary


def test_a_result_that_found_nothing_does_not_pass_the_default_check():
    for nothing in ("'Knowledge/tides.md' does not exist.", "No file in 'Knowledge/' contains 'tides'.",
                    "No Knowledge sources matched 'tides'.", "'a.md' already exists. To replace it, call write_file with overwrite=true.",
                    "No archived chat matched 'tides'."):
        assert evaluate({"kind": "tool_ok"}, nothing, None).status == "failed", nothing
    for fine in ("7 file(s) for 'tides', best first", "Created 'Knowledge/tides-note.md' (22 B).", "Tides follow the moon.",
                 "The note says the file does not exist in the old layout, but that is history."):
        assert evaluate({"kind": "tool_ok"}, fine, None).status == "passed", fine


def test_a_python_check_is_not_finished_by_code_and_says_what_proves_it(settings):
    check = {"kind": "python", "code": "assert True"}
    aura, _ = start(settings, [{**SEARCH, "check": check}], tool_turn(call("search_vault", query="moon")))
    assert plan_of(aura).steps["s1"].status == "running"
    assert "call run_python with exactly the step's check code" in results(aura, "search_vault")[-1]


def test_search_leaves_out_the_plans_own_copy_and_the_open_chat(settings):
    from aura.chats import ChatArchive

    aura, _ = make_aura(settings)
    vault = aura.toolbox.vault
    word = "zebra" + "fish"  # split, so this file (the scratch vault holds a copy of the project) doesn't match
    (vault.root / "Knowledge").mkdir(parents=True, exist_ok=True)
    (vault.root / "Knowledge" / "harbour.md").write_text(f"The {word} at the harbour follow the moon.\n")
    plans = vault.root / "_scratch" / "Plans"
    plans.mkdir(parents=True, exist_ok=True)
    copy = plans / "2026-12-07-plan-p-1.md"
    copy.write_text(f"# Plan: search my vault for notes about {word}\n")
    open_chat = ChatArchive(vault.root).save(aura.thread_id, [{"role": "user", "text": f"Plan: search my vault for notes about {word}"}])
    other = ChatArchive(vault.root).save("another-chat", [{"role": "user", "text": f"an older talk about {word}"}])
    found = vault.search(word)
    assert "Knowledge/harbour.md" in found and other.name in found  # real notes, and other chats
    assert copy.name not in found and open_chat.name not in found  # never the request's own traces
    assert copy.name in vault.search(word, folder="_scratch/Plans")  # aimed at the folder, it is still searchable


def test_a_reply_of_only_whitespace_is_not_a_message(settings):
    """Each tool call of that run carried two newlines as its text, and the app drew an empty bubble."""
    from aura.brain import Text

    aura, _ = make_aura(settings, AIMessage("\n\n", tool_calls=[call("list_vault", path=".")]), AIMessage("Here it is."))
    events = list(aura.stream("list my vault"))
    texts = [e.text for e in events if isinstance(e, Text)]
    assert texts and all(t.strip() for t in texts)
    assert [m["text"] for m in aura.transcript() if m["role"] == "aura"] == ["Here it is."]
