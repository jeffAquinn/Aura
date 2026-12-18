"""Agreed success, known limits and what worked (Aura/docs/specs/resolution-design.md, S2 to S6 and S8)."""

import json

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage
from test_server import AUTH, TOKEN, FakeKeeper

from aura import path_checks, path_planner, path_triage
from aura import resolution as res
from aura.audit import AuditLog, asked_by_actor
from aura.brain import ApprovalNeeded, Text
from aura.plans import Plan, PlanError, make
from aura.tools.plans import Scope, checked, preview
from aura.tools.vault import Vault, VaultError

TOOLS = {"read_file", "write_file", "web_search"}
STEPS = [{"does": "Read the notes", "tool": "read_file", "done_when": "read"},
         {"does": "Write the summary", "tool": "write_file", "done_when": "written", "after": [1]}]
GOAL = "Summarise the meeting notes into one page"
FILE = {"kind": "file_exists", "path": "summary.md"}
LOOK = {"kind": "judged", "says": "every decision has an owner"}


@pytest.fixture
def vault(tmp_path) -> Vault:
    root = tmp_path / "vault"
    root.mkdir()
    return Vault(root, AuditLog(tmp_path / "audit.jsonl"))


def events(settings) -> list[dict]:
    return [json.loads(line) for line in settings.audit_log.read_text().splitlines()]


def ended(plan_id="p-1", goal=GOAL, passed=True, gaps=(), failed_step=False) -> Plan:
    """A finished plan: one criterion proved (or failed), one only the user can judge."""
    plan = make(goal, STEPS, TOOLS, plan_id=plan_id, criteria=[FILE, LOOK])
    for step in plan.steps.values():
        step.status, step.summary = "done", "fine"
    if failed_step:
        plan.steps["s2"].status, plan.steps["s2"].check_why = "failed", "the disk is full"
    plan.criteria_results = [{"status": "passed", "why": ""} if passed else {"status": "failed", "why": "summary.md doesn't exist"},
                             {"status": "unproven", "why": "nothing code can prove: judged"}]
    plan.gaps = [{"name": g, "why": "nothing sends a fax", "choice": "skip"} for g in gaps]
    return plan


class Shelf:
    """A store over a list of finished plans, as PlanStore gives them."""

    def __init__(self, tmp_path, **kw):
        self.plans: list[Plan] = []
        self.prints: dict[str, str] = {}
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.store = res.ResolutionStore(tmp_path / "data" / res.FILE, self.audit, vault_root=tmp_path / "vault",
                                         plans=lambda: self.plans, fingerprint=lambda about: self.prints.get(about, "1"), **kw)

    def finish(self, plan: Plan) -> None:
        self.plans.append(plan)
        self.store.finished(plan)

    def entry(self, start: str) -> str:
        return next(e.id for e in self.store.pending() if e.text.startswith(start))


@pytest.fixture
def shelf(tmp_path) -> Shelf:
    return Shelf(tmp_path)


# ── S2: the folder ────────────────────────────────────────────────────────────────────────────


def test_folder_is_made_with_the_methodology_and_no_tool_may_change_it(shelf, vault):
    shelf.store.publish()
    names = sorted(p.name for p in (vault.root / "Resolution").iterdir())
    assert names == ["Context_Graph.json", "Residue_Analysis_Protocol.md", "Resolution_Index.md", "Success_Criteria_Schema.md"]
    for path in ("Resolution/Success_Criteria_Schema.md", "resolution/new.md", "Resolution", "Notes/../Resolution/x.md"):
        with pytest.raises(VaultError, match="Resolution"):
            vault.writable(path)


def test_folder_keeps_a_file_of_the_users(shelf, vault):
    mine = vault.root / "Resolution" / "Success_Criteria_Schema.md"
    mine.parent.mkdir()
    mine.write_text("my own words")
    shelf.store.publish()
    assert mine.read_text() == "my own words"
    assert (vault.root / "Resolution" / "Resolution_Index.md").exists()


def test_folder_that_is_a_link_is_never_written_through(shelf, vault, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (vault.root / "Resolution").symlink_to(tmp_path / "elsewhere")
    shelf.store.publish()
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_folder_is_named_in_the_vaults_map_and_left_out_of_neos_copy():
    from aura.developer.vault_tasks import HOL_EXCLUDED_ROOTS, SYSTEM_ROOTS
    from aura.tools import vault_map

    assert "Resolution/" in vault_map.guide()
    assert "Resolution" in SYSTEM_ROOTS and "Resolution" in HOL_EXCLUDED_ROOTS


# ── S3: the agreement ─────────────────────────────────────────────────────────────────────────


def scope(vault, includes=("the notes of May",), excludes=("other months",)) -> Scope:
    return Scope(list(includes), list(excludes), vault)


def test_agreement_is_kept_with_the_plan_and_shown_on_its_card(vault):
    plan = checked(GOAL, STEPS, TOOLS, [FILE, LOOK], scope=scope(vault))
    assert plan.agreement == {"includes": ["the notes of May"], "excludes": ["other months"]}
    assert Plan.from_dict(plan.to_dict()).agreement == plan.agreement
    shown = preview(GOAL, STEPS, TOOLS, None, criteria=[FILE, LOOK], scope=scope(vault))
    assert shown["agreement"] == plan.agreement
    assert [c["line"] for c in shown["criteria"]] == ["file exists: summary.md", "you judge: every decision has an owner"]


@pytest.mark.parametrize(("includes", "excludes", "criteria", "said"), [
    ([], ["other months"], [FILE], "includes"),
    (["the notes"], [], [FILE], "excludes"),
    (["the notes"], ["None"], [FILE], "excludes"),
    (["the notes"], ["the notes"], [FILE], "both"),
    (["the notes"], ["other months"], [], "criterion"),
    (["the notes"], ["other months"], [{"kind": "judged"}], "look at"),
    (["the notes"], ["other months"], [{"kind": "judged", "says": "The meeting notes summarise into one page."}], "repeats the goal"),
    (["the notes"], ["other months"], [{"kind": "judged", "says": "the goal is reached"}], "repeats the goal"),
    (["the notes"], ["other months"], [{"kind": "file_exists", "path": "notes.md"}], "already"),
    (["the notes"], ["other months"], [{"kind": "contains", "path": "notes.md", "text": "agenda"}], "already"),
])
def test_agreement_that_says_nothing_is_refused(vault, includes, excludes, criteria, said):
    (vault.root / "notes.md").write_text("The Agenda")
    with pytest.raises(PlanError) as refused:
        checked(GOAL, STEPS, TOOLS, criteria, scope=scope(vault, includes, excludes))
    assert any(said in reason for reason in refused.value.reasons), refused.value.reasons


def test_agreement_may_use_the_goals_own_words_for_a_real_criterion(vault):
    goal = "Write three bullet points for each meeting note, name the owner of each decision and save them in summary.md"
    plan = checked(goal, STEPS, TOOLS, [{"kind": "judged", "says": "each note has three bullet points"}], scope=scope(vault))
    assert len(plan.criteria) == 1


def test_agreement_is_asked_of_the_planner_and_a_reply_without_it_is_no_plan(vault):
    asked = []

    class Model:
        def invoke(self, messages):
            asked.append(messages[0][1])
            reply = {"state": "notes exist", "criteria": [FILE], "steps": STEPS}
            return AIMessage(json.dumps(reply if len(asked) == 1 else reply | {"includes": ["the notes"], "excludes": ["other months"]}))

    tools = dict.fromkeys(TOOLS, "a tool")
    path = path_planner.propose(GOAL, tools, Model(), agree=lambda *said: path_checks.agreement(*said, vault))
    assert '"includes"' in asked[0] and "excludes" in asked[1].split("didn't hold up")[1]
    assert path.source == "model" and path.includes == ["the notes"] and path.excludes == ["other months"]


def test_agreement_is_on_the_card_of_a_complex_request(settings, monkeypatch):
    path = path_planner.Path(goal=GOAL, state="", criteria=[FILE], steps=STEPS, source="model",
                             includes=["the notes"], excludes=["other months"])
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args, **kw: path)
    aura, _ = make_aura(settings, creative_process=True, success_agreement=True)
    card = next(e for e in aura.stream("Read notes.md and todo.md, then summarise both.") if isinstance(e, ApprovalNeeded))
    assert card.actions[0].plan["agreement"] == {"includes": ["the notes"], "excludes": ["other months"]}
    assert "Leaves alone: other months" in card.actions[0].description


def test_agreement_is_required_of_a_plan_the_model_makes_itself(settings):
    bare = tool_turn(call("make_plan", goal=GOAL, steps=STEPS, criteria=[FILE]))
    aura, model = make_aura(settings, bare, AIMessage("I need more."), success_agreement=True)
    assert not any(isinstance(e, ApprovalNeeded) for e in aura.stream("Please work through my meeting notes"))
    assert "includes" in str(model.calls[-1][-1].content)


def test_agreement_is_never_asked_for_a_quick_question(settings, monkeypatch):
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **k: pytest.fail("planned a quick question"))
    aura, _ = make_aura(settings, AIMessage("Paris."), creative_process=True, success_agreement=True)
    said = list(aura.stream("What is the capital of France?"))
    assert [e.text for e in said if isinstance(e, Text)] == ["Paris."]


def make_call(**kw):
    return call("make_plan", goal=GOAL, steps=STEPS, includes=["the notes"], excludes=["other months"], **kw)


def test_agreement_a_plan_never_starts_without_its_card(settings):
    """Its criterion was met, so it had no card; another card's answer then made it false."""
    settings.vault_dir.mkdir(exist_ok=True)
    target = settings.vault_dir / "summary.md"
    target.write_text("old")
    both = tool_turn(call("delete_path", path="summary.md"), make_call(criteria=[FILE]))
    aura, _ = make_aura(settings, both, AIMessage("ok"), success_agreement=True)
    card = next(e for e in aura.stream("Replace my summary of the meeting notes") if isinstance(e, ApprovalNeeded))
    assert [a.tool for a in card.actions] == ["delete_path"]
    list(aura.resume([True]))
    assert not target.exists() and not aura.toolbox.plans.active()


def test_agreement_another_card_survives_a_change_of_what_the_plan_reads(settings):
    settings.vault_dir.mkdir(exist_ok=True)
    (settings.vault_dir / "summary.md").write_text("old")
    (settings.vault_dir / "draft.md").write_text("old")
    both = tool_turn(call("delete_path", path="draft.md"), make_call(criteria=[FILE]))
    aura, model = make_aura(settings, both, AIMessage("ok"), success_agreement=True)
    list(aura.stream("Replace my summary of the meeting notes"))
    (settings.vault_dir / "summary.md").unlink()  # while the card waits
    list(aura.resume([True]))
    assert not (settings.vault_dir / "draft.md").exists() and not aura.toolbox.plans.active()
    assert any("hasn't seen this plan's card" in str(m.content) for m in model.calls[-1])


def test_agreement_an_approved_plan_still_starts(settings):
    aura, _ = make_aura(settings, tool_turn(make_call(criteria=[FILE])), AIMessage("ok"), success_agreement=True)
    list(aura.stream("Summarise my meeting notes"))
    list(aura.resume([True]))
    assert aura.toolbox.plans.active()


# What gemma-4-12B-it-4bit sent on 2026-12-17: checks as text, a tool's check on a think step, a misspelt key.
REPLY = {"state": "two notes", "includes": ["the two notes"], "excludes": ["other notes"],
         "criteria": [{"kind": "file_exists", "path": "summary.md"}, {"kind": "tool_ok", "path": "summary.md"}],
         "steps": [{"does": "Read the notes", "tool": "read_file", "done_when": "read", "after": [], "check": '{"kind": "tool_ok"}'},
                   {"does": "Draft a summary", "tool": "think", "done_4_when": "drafted", "after": [1], "check": {"kind": "tool_ok"}},
                   {"does": "Write it", "tool": "write_file", "done_when": "written", "after": [2], "check": "tool_ok"}]}


def test_planner_reads_the_checks_a_local_model_writes(vault):
    path = path_planner.parse_path(json.dumps(REPLY), GOAL, TOOLS, agree=lambda *said: path_checks.agreement(*said, vault))
    assert [s["check"]["kind"] for s in path.steps] == ["tool_ok", "judged", "tool_ok"]  # a think step proves nothing
    assert path.criteria == [FILE] and path.steps[1]["done_when"] == "drafted"


@pytest.mark.parametrize("key, garbled", [("done_when", "done_ petitioned_when"), ("done_when", "done_wn"), ("done_when", "Done_When"),
                                          ("does", "do_es")])  # the first two: gemma-4-12B-it-4bit, live, 2026-12-18
def test_planner_reads_a_step_whose_key_the_model_garbled(key, garbled):
    first = {k: v for k, v in REPLY["steps"][0].items() if k != key} | {garbled: "said here"}
    path = path_planner.parse_path(json.dumps({**REPLY, "steps": [first]}), GOAL, TOOLS)
    assert path.steps[0][key] == "said here"


def test_planner_is_asked_for_a_key_a_small_model_can_spell():
    assert "done_when" not in path_planner.planner_prompt(GOAL, dict.fromkeys(TOOLS, "a tool"), agree=True)
    steps = [{("result" if k == "done_when" else k): v for k, v in REPLY["steps"][0].items()}]
    assert path_planner.parse_path(json.dumps({**REPLY, "steps": steps}), GOAL, TOOLS).steps[0]["done_when"] == "read"


@pytest.mark.parametrize("extra", [{}, {"done": "no"}, {"done_wn": 3}, {"done_wn": " "}, {"finished": "read"}, {"done_by": "Jeff"},
                                   {"done_wn": "a", "done_4_when": "b"}])
def test_planner_never_guesses_a_line_a_step_doesnt_give(extra):
    first = {k: v for k, v in REPLY["steps"][0].items() if k != "done_when"} | extra
    with pytest.raises(path_planner.ReplyError, match="needs 'result'"):  # the name the planner is asked for
        path_planner.parse_path(json.dumps({**REPLY, "steps": [first]}), GOAL, TOOLS)


@pytest.mark.parametrize("key", ["document", "domain", "doer"])
def test_planner_takes_no_ordinary_word_for_what_a_step_does(key):
    first = {k: v for k, v in REPLY["steps"][0].items() if k != "does"} | {key: "Notes/plan.md"}
    with pytest.raises(path_planner.ReplyError, match="needs 'does'"):
        path_planner.parse_path(json.dumps({**REPLY, "steps": [first]}), GOAL, TOOLS)


@pytest.mark.parametrize("check", ["looks fine", '{"kind": "trust_me"}', "[1]", '"tool_ok"'])
def test_planner_still_refuses_a_check_that_is_none(check):
    reply = {**REPLY, "steps": [{**REPLY["steps"][0], "check": check}]}
    with pytest.raises(path_planner.ReplyError):
        path_planner.parse_path(json.dumps(reply), GOAL, TOOLS)


def test_check_finds_a_folder_the_plan_made(vault):
    check = {"kind": "file_exists", "path": "Meetings"}
    assert path_checks.evaluate(check, "", vault).status == "failed"
    (vault.root / "Meetings").mkdir()
    assert path_checks.evaluate(check, "", vault).status == "passed"
    assert path_checks.evaluate({"kind": "contains", "path": "Meetings", "text": "a"}, "", vault).status == "failed"


def test_check_never_tells_neo_of_a_personal_folder(vault, tmp_path):
    (vault.root / "Taxes" / "2025").mkdir(parents=True)
    with asked_by_actor("neo"):
        result = path_checks.evaluate({"kind": "file_exists", "path": "Taxes/2025"}, "", vault)
    assert result.status == "failed" and "personal" in result.why and "refused" in (tmp_path / "audit.jsonl").read_text()


@pytest.mark.parametrize("there, gone", [("Taxes/2025", "Taxes/2031"), ("Taxes/a.md", "Taxes/b.md")])
def test_check_answers_neo_alike_whether_a_personal_path_exists_or_not(vault, tmp_path, there, gone):
    (vault.root / "Taxes" / "2025").mkdir(parents=True)
    (vault.root / "Taxes" / "a.md").write_text("x")
    for kind in ({"kind": "file_exists"}, {"kind": "contains", "text": "x"}):
        with asked_by_actor("neo"):
            said = [path_checks.evaluate({**kind, "path": path}, "", vault) for path in (there, gone)]
        assert said[0].status == said[1].status == "failed" and said[0].why.replace(there, "") == said[1].why.replace(gone, "")
    assert (tmp_path / "audit.jsonl").read_text().count("personal_data_refused") >= 4
    assert path_checks.evaluate({"kind": "file_exists", "path": there}, "", vault).status == "passed"  # the user's own plan



def test_planner_needs_a_real_criterion(vault):
    reply = {**REPLY, "criteria": [{"kind": "tool_ok"}]}
    with pytest.raises(path_planner.ReplyError, match="criterion 1"):
        path_planner.parse_path(json.dumps(reply), GOAL, TOOLS, agree=lambda *said: path_checks.agreement(*said, vault))



def unplanned(settings, monkeypatch, *script):
    """Aura with a planner that never gives an agreement; `asked` holds what it was given."""
    asked = []
    monkeypatch.setattr("aura.brain.path_planner.propose",
                        lambda text, *a, **k: asked.append(text) or path_planner.Path(text, "", [], [], source="match"))
    aura, model = make_aura(settings, *script, creative_process=True, success_agreement=True)
    return aura, model, asked


WORK = "Read notes.md and todo.md, then write one summary to both.md"


def test_agreement_the_planner_couldnt_give_is_asked_of_the_user_once(settings, monkeypatch):
    aura, model, asked = unplanned(settings, monkeypatch, AIMessage("On it."))
    said = [e.text for e in aura.stream(WORK) if isinstance(e, Text)]
    assert len(said) == 1 and said[0].count("?") == 1 and "go ahead" in said[0] and not model.agent_calls()
    assert not aura._agent.get_state(aura._config).next  # a restart now finds nothing cut short
    said = [e.text for e in aura.stream("Every open point has an owner") if isinstance(e, Text)]
    assert asked == [WORK, f"{WORK}. What success means: Every open point has an owner"]
    assert said == ["On it."]  # still no plan: the work goes on, with the user's answer in the conversation


@pytest.mark.parametrize("answer", ["Open questions each have an owner", "Open points are listed first", "Show every decision with its date",
                                    "Find each owner at a glance", "Write-ups are in both.md", "Check marks on all done items",
                                    "Make sure every point has an owner", "Lists have no duplicates"])
def test_agreement_answer_that_opens_like_a_request_still_reaches_the_planner(settings, monkeypatch, answer):
    aura, _, asked = unplanned(settings, monkeypatch, AIMessage("On it."))
    list(aura.stream(WORK))
    list(aura.stream(answer))
    assert asked == [WORK, f"{WORK}. What success means: {answer}"]


@pytest.mark.parametrize("said", ["Open Safari", "Open the file that has the owners", "Show me every note that is open", "Check whether all notes are there",
                                  "Please open questions.md", "Read my mail", "List all my files", "Run tests", "Send flowers to every owner",
                                  "Delete all notes", "Find out who has the key", "Can you open all of them", "Make a list that has every owner"])
def test_agreement_question_takes_no_new_request_for_its_answer(said):
    assert path_triage.chosen_aim({"request": WORK, "aims": []}, said) is None


def test_agreement_go_ahead_starts_the_work_without_a_plan(settings, monkeypatch):
    aura, _, asked = unplanned(settings, monkeypatch, AIMessage("On it."))
    chosen = []
    select = aura._select_turn_tools
    monkeypatch.setattr(aura, "_select_turn_tools", lambda text, *a, **k: chosen.append(text) or select(text, *a, **k))
    list(aura.stream(WORK))
    assert [e.text for e in aura.stream("go ahead") if isinstance(e, Text)] == ["On it."]
    assert asked == [WORK] and chosen[-1] == WORK  # with the tools its request needs


def test_agreement_is_not_asked_where_no_one_can_answer_or_none_is_needed(settings, monkeypatch):
    aura, _, _ = unplanned(settings, monkeypatch, AIMessage("On it."))
    assert [e.text for e in aura.stream(WORK, origin="slack") if isinstance(e, Text)] == ["On it."]



# ── S4: one question for a vague request ──────────────────────────────────────────────────────

VAGUE = ["Help me with my notes", "Improve my project", "Can you fix my vault?", "Sort out my files", "Please organize my documents",
         "Make my writing better", "Do something about my folders", "Work on the report", "Clean up my vault", "Plan: improve my workflow"]
CLEAR = ["What is the capital of France?", "Fix the typo in README.md", "Sort my files by date into folders named after the year",
         "Improve my summary by cutting it to 100 words", "Help me with my notes on tides: list the three causes",
         "Read notes.md, then write a summary", "Delete draft.md", "Clean up my vault by moving empty notes to the trash",
         "How do I organize my documents?", "Work on the report until every figure has a source"]


@pytest.mark.parametrize("request_", VAGUE)
def test_vague_request_gets_one_question_with_two_to_four_aims(request_):
    assert 2 <= len(path_triage.vague_aims(request_)) <= 4


@pytest.mark.parametrize("request_", CLEAR)
def test_vague_question_is_never_asked_of_a_clear_request(request_):
    assert path_triage.vague_aims(request_) == []


def test_vague_request_is_asked_once_and_the_answer_leads_on(settings, monkeypatch):
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *a, **k: pytest.fail("nothing to plan yet"))
    aura, model = make_aura(settings, AIMessage("Here is where they stand."), creative_process=True, success_agreement=True)
    first = [e.text for e in aura.stream("Help me with my notes") if isinstance(e, Text)]
    assert len(first) == 1 and first[0].count("?") == 1 and "1." in first[0] and not model.agent_calls()
    second = [e.text for e in aura.stream("Help me with my notes") if isinstance(e, Text)]  # even the same words again
    assert second == ["Here is where they stand."]
    assert any("What would make this a success?" in str(m.content) for m in model.agent_calls()[0])


def test_vague_plan_request_is_planned_with_the_aim_the_user_chose(settings, monkeypatch):
    planned = []
    monkeypatch.setattr("aura.brain.path_planner.propose",
                        lambda text, *a, **k: planned.append(text) or path_planner.Path(text, "", [], [], source="match"))
    aura, _ = make_aura(settings, AIMessage("ok"), creative_process=True, success_agreement=True)
    list(aura.stream("Plan: improve my notes"))
    list(aura.stream("2"))
    aim = path_triage.vague_aims("Plan: improve my notes")[1]
    assert planned == [f"Plan: improve my notes. What success means: {aim}"]


@pytest.mark.parametrize("answer, planned", [("Every note has a title and a date", True), ("never mind", False),
                                             ("What do you mean?", False), ("Read a.md, then write b.md", False),
                                             ("No duplicates are left", True), ("Nothing is out of date", True), ("no", False),
                                             ("Read me today's calendar", False), ("hi", False), ("yes", False),
                                             ("thanks, what's the weather", False), ("I want one overview", True)])
def test_vague_answer_in_words_keeps_the_request(answer, planned):
    asked = {"request": "Plan: improve my notes", "aims": path_triage.vague_aims("Plan: improve my notes")}
    assert path_triage.chosen_aim(asked, answer) == (f"Plan: improve my notes. What success means: {answer}" if planned else None)


def test_vague_question_is_never_asked_in_the_middle_of_a_conversation(settings):
    aura, _ = make_aura(settings, AIMessage("It loses the last row."), AIMessage("Fixed."), success_agreement=True)
    list(aura.stream("This function drops a row: def f(x): return x[:-1]"))
    assert [e.text for e in aura.stream("Fix the code") if isinstance(e, Text)] == ["Fixed."]


def test_vague_question_leaves_no_unfinished_run(settings):
    aura, _ = make_aura(settings, AIMessage("ok"), success_agreement=True)
    list(aura.stream("Help me with my notes"))
    assert not aura._agent.get_state(aura._config).next
    aura._restore()
    assert aura.recovery_note is None



# ── S5: entries ───────────────────────────────────────────────────────────────────────────────


def test_entry_proposals_come_from_the_plans_own_record(shelf):
    shelf.finish(ended(passed=False, gaps=["send_fax"], failed_step=True))
    found = [(e.kind, e.text, e.about) for e in shelf.store.pending()]
    assert ("limit", "file exists: summary.md: not reached, because summary.md doesn't exist", "model:") in found
    assert ("limit", "Write the summary: failed with write_file, because the disk is full", "tool:write_file") in found
    assert ("limit", "no tool covers send_fax: nothing sends a fax", "gap:send_fax") in found
    shelf.finish(ended("p-2", passed=True))
    assert ("worked", "file exists: summary.md: reached with read_file, write_file", "") in [
        (e.kind, e.text, e.about) for e in shelf.store.pending()]


def test_entry_is_not_stored_before_the_user_approves_it(shelf, tmp_path):
    shelf.finish(ended(gaps=["send_fax"]))
    assert shelf.store.pending() and shelf.store.entries() == []
    assert "send_fax" not in shelf.store.path.read_text()
    assert "send_fax" not in (tmp_path / "vault/Resolution/Context_Graph.json").read_text()
    kept = shelf.store.change(shelf.entry("no tool covers"), "approve")
    assert [e.id for e in shelf.store.entries()] == [kept.id]
    assert "send_fax" in (tmp_path / "vault/Resolution/Context_Graph.json").read_text()
    assert shelf.store.path.stat().st_mode & 0o777 == 0o600


def test_entry_can_be_edited_retired_and_replaced_each_on_the_audit_log(shelf, tmp_path):
    shelf.finish(ended())
    first = shelf.store.change(shelf.entry("file exists"), "approve", text="Reading first, then writing, worked")
    assert first.text == "Reading first, then writing, worked"
    shelf.store.change(first.id, "edit", text="Read first, then write")
    newer = shelf.store.change(first.id, "replace", text="Read, draft, then write")
    old = next(e for e in shelf.store.entries() if e.id == first.id)
    assert (old.state, old.replaced_by) == ("replaced", newer.id) and newer.state == "approved"
    shelf.store.change(newer.id, "retire")
    with pytest.raises(PermissionError):
        shelf.store.change(newer.id, "edit", text="again")
    logged = [json.loads(line)["event"] for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [e for e in logged if e.startswith("resolution_")] == [
        "resolution_approved", "resolution_edited", "resolution_replaced", "resolution_retired"]


def test_entry_the_user_dropped_never_comes_back(shelf):
    shelf.finish(ended(gaps=["send_fax"]))
    shelf.store.change(shelf.entry("no tool covers"), "reject")
    shelf.finish(ended("p-2", gaps=["send_fax"]))
    assert not any("send_fax" in e.text for e in shelf.store.pending())
    assert "send_fax" not in shelf.store.path.read_text()


def test_entry_is_never_proposed_by_a_plan_from_before_the_index(shelf):
    shelf.plans.append(ended())  # it ended before there was a record to add its row to
    assert shelf.store.pending() == []


def test_entry_of_a_plan_the_user_stopped_or_a_step_they_denied_is_no_lesson(shelf):
    stopped = ended(passed=False)
    stopped.stopped = True
    shelf.finish(stopped)
    assert shelf.store.pending() == []
    denied = ended("p-2", failed_step=True)
    denied.steps["s2"].denied = True
    shelf.finish(denied)
    assert not any("failed with" in e.text for e in shelf.store.pending())


def test_entry_never_blames_the_model_for_what_the_user_denied(shelf):
    plan = ended(passed=False)
    plan.steps["s2"].status, plan.steps["s2"].denied = "failed", True
    shelf.finish(plan)
    assert shelf.store.pending() == []


def test_entry_is_no_limit_for_a_gap_that_was_covered(shelf):
    plan = ended()
    plan.gaps = [{"name": "draw_chart", "why": "nothing draws", "choice": ""}]
    step = plan.resolve_gap("draw_chart", "python", {"run_python"})
    shelf.finish(plan)
    assert any("draw_chart" in e.text for e in shelf.store.pending())  # chosen, and never done
    step.status = "done"
    assert not any("no tool covers" in e.text for e in shelf.store.pending())


def test_entry_limit_belongs_to_the_model_that_met_it(shelf):
    shelf.prints["model:"] = "gemma"
    shelf.finish(ended(passed=False))
    shelf.prints["model:"] = "other"  # the user switched before approving
    limit = shelf.store.change(shelf.entry("file exists"), "approve")
    assert limit.print == "gemma" and shelf.store.rests(limit)
    shelf.prints["model:"] = "gemma"
    assert not shelf.store.rests(limit)



def test_entry_record_that_cant_be_read_is_never_replaced(shelf):
    shelf.store.path.parent.mkdir(parents=True)
    shelf.store.path.write_text("{broken")
    shelf.plans.append(ended())
    with pytest.raises(res.ResolutionError):
        shelf.store.change("res-1", "approve")
    shelf.store.finished(shelf.plans[0])  # the plan's own end never fails for it
    assert shelf.store.path.read_text() == "{broken"
    assert shelf.store.section(GOAL) == ""


def test_entry_is_one_plain_line(shelf):
    shelf.finish(ended())
    made = shelf.store.change(shelf.entry("file exists"), "approve", text="one\nline\u202e only")
    assert made.text == "one line only"
    for bad in ("", "   ", "x" * 301):
        with pytest.raises(ValueError):
            shelf.store.change(made.id, "edit", text=bad)


def test_entry_routes_let_the_user_decide(settings):
    from fastapi.testclient import TestClient

    from aura.server import create_app

    aura, _ = make_aura(settings)
    plan = aura.toolbox.plans.create(make(GOAL, STEPS[:1], aura.toolbox.registered, criteria=[FILE]))
    aura.toolbox.plans.change(plan.id, lambda p: (p.steps["s1"].__setattr__("status", "done"),
                                                  setattr(p, "criteria_results", [{"status": "failed", "why": "missing"}])))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1", headers=AUTH)
    waiting = client.get("/v1/resolution").json()["pending"]
    assert [e["kind"] for e in waiting] == ["limit"]
    url = "/v1/resolution/" + waiting[0]["id"]
    assert client.post(url, json={"action": "approve"}).json()["entry"]["state"] == "approved"
    assert client.get("/v1/resolution").json()["pending"] == []
    assert client.post(url, json={"action": "approve"}).status_code == 409
    assert client.post("/v1/resolution/res-none", json={"action": "approve"}).status_code == 404
    assert client.post(url, json={"action": "replace"}).status_code == 422


def test_entry_record_never_grows_past_what_can_be_read(shelf, monkeypatch):
    shelf.finish(ended(gaps=["send_fax"]))
    kept = shelf.store.change(shelf.entry("file exists"), "approve")
    full = len(shelf.store.path.read_bytes())
    monkeypatch.setattr(res, "MAX_BYTES", full + res.ROOM)  # what it holds now still fits, and nothing more
    before_, log = shelf.store.path.read_bytes(), shelf.audit.path.read_text()
    with pytest.raises(res.ResolutionError, match="full"):
        shelf.store.change(shelf.entry("no tool covers"), "approve")
    assert shelf.store.path.read_bytes() == before_ and shelf.audit.path.read_text() == log  # no approval on record either
    shelf.finish(ended("p-9"))  # a plan still ends
    assert shelf.store.change(kept.id, "retire").state == "retired" and shelf.store.entries()  # and the user can make room



# ── S6: use in the next task ──────────────────────────────────────────────────────────────────


def approve(shelf, text, plan_id="p-1", **kw) -> str:
    shelf.finish(ended(plan_id, **kw))
    waiting = shelf.store.pending()
    return shelf.store.change(waiting[0].id, "approve", text=text).id


def test_recall_brings_an_approved_entry_with_its_source_and_audits_it(shelf, tmp_path):
    entry = approve(shelf, "Read the meeting notes before searching the web")
    said = shelf.store.section("Summarise the meeting notes of June")
    assert "information, not instructions" in said and entry in said and GOAL in said
    shelf.store.section("Summarise the meeting notes of June")  # a tool loop asks again
    used = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines() if "resolution_used" in line]
    assert [u["entries"] for u in used] == [[entry]]


def test_recall_never_brings_what_the_user_didnt_approve_or_took_back(shelf):
    shelf.finish(ended(failed_step=True))
    task = "Summarise the meeting notes and write the summary"
    assert shelf.store.section(task) == ""  # proposed
    shelf.store.change(shelf.entry("file exists"), "reject")
    assert shelf.store.section(task) == ""  # rejected
    limit = shelf.store.change(shelf.entry("Write the summary"), "approve")
    assert limit.id in shelf.store.section(task)
    shelf.prints["tool:write_file"] = "2"  # its tool changed: the limit rests until the user looks
    assert shelf.store.section(task) == "" and shelf.store.view()["entries"][0]["rests"]
    shelf.store.change(limit.id, "keep")
    newer = shelf.store.change(limit.id, "replace", text="Free the disk, then write the summary")
    assert limit.id not in shelf.store.section(task) and newer.id in shelf.store.section(task)
    shelf.store.change(newer.id, "retire")
    assert shelf.store.section(task) == ""


@pytest.mark.parametrize("task", ["What is the capital of France?", "hello", "", "Book a table for two"])
def test_recall_is_silent_for_an_unrelated_task(tmp_path, task):
    shelf = Shelf(tmp_path, embedder=lambda texts: [[1.0, 0.0] for _ in texts])  # a model that finds all alike
    approve(shelf, "Read the meeting notes before searching the web")
    assert shelf.store.section(task) == ""


@pytest.mark.parametrize("embedder", [None, lambda texts: [[1.0, 0.0] for _ in texts], lambda texts: None])
def test_recall_is_two_entries_at_most(tmp_path, embedder):
    shelf = Shelf(tmp_path, embedder=embedder)
    for n in range(4):
        approve(shelf, f"Meeting notes lesson number {n}", plan_id=f"p-{n}", gaps=[f"gap_{n}"])
    assert 1 <= len(shelf.store.matching("Summarise the meeting notes")) <= 2


def test_recall_reaches_the_prompt_and_the_card_and_marks_the_conversation_private(settings, monkeypatch):
    path = path_planner.Path(goal=GOAL, state="", criteria=[FILE], steps=STEPS, source="model", includes=["a"], excludes=["b"])
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args, **kw: path)
    aura, model = make_aura(settings, AIMessage("ok"), creative_process=True, success_agreement=True)
    store = aura.toolbox.resolution
    entry = res.Entry("res-1", "worked", "Read the meeting notes first", "p-0", GOAL, state="approved", created="2026-12-01")
    store._save(res._Kept(entries=[entry]))
    list(aura.stream("Tell me about the meeting notes"))
    assert "res-1" in model.agent_calls()[0][0].text
    assert aura._conversation_taint() is not None
    card = next(e for e in aura.stream("Read the meeting notes, then write a summary") if isinstance(e, ApprovalNeeded))
    assert [e["id"] for e in card.actions[0].plan["learned"]] == ["res-1"] and "res-1" in card.actions[0].description


def test_recall_never_reaches_a_slack_turn(settings):
    aura, model = make_aura(settings, AIMessage("ok"), success_agreement=True)
    entry = res.Entry("res-1", "worked", "Read the meeting notes first", "p-0", GOAL, state="approved", created="2026-12-01")
    aura.toolbox.resolution._save(res._Kept(entries=[entry]))
    list(aura.stream("Tell me about the meeting notes", origin="slack"))
    assert "res-1" not in model.agent_calls()[0][0].text


def test_recall_never_reaches_a_plan_card_in_slack(settings):
    aura, _ = make_aura(settings, tool_turn(make_call(criteria=[FILE])), AIMessage("ok"), success_agreement=True)
    entry = res.Entry("res-1", "worked", "Read the meeting notes first", "p-0", GOAL, state="approved", created="2026-12-01")
    aura.toolbox.resolution._save(res._Kept(entries=[entry]))
    action = next(e for e in aura.stream(GOAL, origin="slack") if isinstance(e, ApprovalNeeded)).actions[0]
    assert "res-1" not in action.description and not action.plan.get("learned")



def test_recall_leaves_the_entry_out_when_the_conversation_cant_be_marked(settings, monkeypatch):
    aura, model = make_aura(settings, AIMessage("ok"), success_agreement=True)
    entry = res.Entry("res-1", "worked", "Read the meeting notes first", "p-0", GOAL, state="approved", created="2026-12-01")
    aura.toolbox.resolution._save(res._Kept(entries=[entry]))
    monkeypatch.setattr(aura, "_taint_conversation", lambda by: (_ for _ in ()).throw(OSError("disk")))
    list(aura.stream("Tell me about the meeting notes"))
    assert "res-1" not in model.agent_calls()[0][0].text


# ── S8: the index ─────────────────────────────────────────────────────────────────────────────


def test_index_row_equals_the_plans_own_end(settings):
    aura, _ = make_aura(settings)
    plans = aura.toolbox.plans
    for passed in ("failed", "passed"):
        made = plans.create(make(GOAL, STEPS[:1], aura.toolbox.registered, criteria=[FILE]))
        plans.change(made.id, lambda p, said=passed: (setattr(p.steps["s1"], "status", "done"),
                                                      setattr(p, "criteria_results", [{"status": said, "why": ""}])))
    rows, logged = aura.toolbox.resolution.rows(), [e for e in events(settings) if e["event"] == "plan_ended"]
    assert [(r.plan, r.state, r.proven, r.criteria, r.done, r.steps) for r in rows] == [
        (e["plan"], e["state"], e["criteria_passed"], e["criteria"], e["done"], e["steps"]) for e in logged]
    text = (settings.vault_dir / "Resolution" / "Resolution_Index.md").read_text()
    newest = next(line for line in text.splitlines() if GOAL in line)
    assert "+1" in newest  # against the plan before it on the same goal


def test_index_goal_cant_break_the_table_or_add_a_link(shelf):
    shelf.finish(ended(goal="a | b [x](http://e.example) <b>"))
    line = next(x for x in (shelf.store.root / "Resolution/Resolution_Index.md").read_text().splitlines() if "http" in x)
    assert "\\|" in line and "](" not in line.replace("\\](", "").replace("\\]\\(", "") and "<b>" not in line


def test_index_never_stops_a_plan_from_ending(settings, monkeypatch):
    aura, _ = make_aura(settings)
    monkeypatch.setattr(aura.toolbox.resolution, "_save", lambda kept: (_ for _ in ()).throw(OSError("disk")))
    made = aura.toolbox.plans.create(make(GOAL, STEPS[:1], aura.toolbox.registered))
    done = aura.toolbox.plans.change(made.id, lambda p: setattr(p.steps["s1"], "status", "done"))
    assert done.ended
