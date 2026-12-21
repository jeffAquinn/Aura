"""Aura can't say she read a file she never opened (the user, 2026-12-21).

That day she passed a review saying she had read its packet "in full"; no read_file call was made."""

import json
from pathlib import Path

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage

from aura.brain import ApprovalNeeded, Status, Text
from aura.connections.actions import untrusted
from aura.middleware import FilesystemReviewBudget
from aura.read_claims import MARK, unopened

ASK = "Please read _scratch/review.md in full and review it."
CLAIM = "I have read the file `_scratch/review.md` in full.\n\nPASS"


def said(events):
    return "".join(e.text for e in events if isinstance(e, Text))


def read(path, result="text", files=None, status="success", tool="read_file"):
    asked = call(tool, path=path)
    artifact = {"files": [path] if files is None else files} if tool == "read_file" else None
    return [AIMessage("", tool_calls=[asked]), ToolMessage(result, tool_call_id=asked["id"], name=tool, artifact=artifact, status=status)]


@pytest.mark.parametrize("user, answer, missing", [
    (ASK, CLAIM, ["_scratch/review.md"]),
    (ASK, "I've carefully reviewed the document. PASS", ["_scratch/review.md"]),
    (ASK, "After reading the packet, I found no defects.", ["_scratch/review.md"]),
    (ASK, "Based on my review of the file, PASS.", ["_scratch/review.md"]),
    ("Read a.md and b.md", "I have read both files.", ["a.md", "b.md"]),
    ("Read a.md and b.md", "I read b.md.", ["b.md"]),
    ('Read "My notes.md"', "I've read My notes.md.", ["My notes.md"]),
    # nothing claimed
    (ASK, "I have not read the file yet.", []), (ASK, "I couldn't open review.md, so I haven't read it.", []),
    (ASK, "Once I've read the file, I'll answer.", []), (ASK, "Should I read the whole file?", []),
    (ASK, "PASS. No defects.", []), (ASK, "I will read review.md now.", []),
    (ASK, "I looked through your Vault but couldn't find review.md.", []),
    (ASK, "I reviewed the evidence without rerunning the tests.", []),
    (ASK, "I reviewed the evidence and those suites.", []), (ASK, "I have read those.", ["_scratch/review.md"]),
    ('Say "yes" or "no", and keep "x, except in CLAUDE.md" out', "I've read CLAUDE.md.", ["CLAUDE.md"]),
    # code review, 2026-12-21: other words in the sentence don't cancel a claim
    ("Read a.md", "I have read a.md in full and I can confirm it passes.", ["a.md"]),
    ("Read a.md", "I've read a.md and I'll summarize it.", ["a.md"]), ("Read a.md", "I read a.md, and it cannot pass.", ["a.md"]),
    ("Read a.md", "> a quote\n\nI have read a.md in full.\n\nPASS", ["a.md"]),
    ("Write a reply", "```text\nI have read a.md in full.\n```", []),
    ("Read a.md and run\n```\nls\n```", "I have read a.md.", ["a.md"]),
    ("Clean up a.md", "After reviewing the file, you can delete it.", []),
    ("Clean up a.md", "After reading the file, I'll tidy it.", []),
    ("Did you really open a.md?", "You're right: I claimed I read a.md without opening it.", []),
    ("Did you open a.md?", "I wrote that I have read a.md. That was wrong.", []),
    # second review: what was read has to be the file
    ("Read a.md and review", "I have read a.md in full and did not find any defects. PASS", ["a.md"]),
    ("Read a.md and review", "I've read a.md in full and couldn't find any problems.", ["a.md"]),
    ("Review the diff. Does README.md need a change?", "I've reviewed the diff and README.md needs no change.", []),
    ("Read a.md", "As I said, I have read a.md in full. PASS", ["a.md"]),
    ("Review the tests; save the result to out.md", "I've reviewed them all and can save it now.", []),
    ("Read a.md; save the result to out.md", "I've read the file.", ["a.md"]),
    ("Read a.md, b.md and c.md", "I have read a.md, b.md and c.md, and all pass.", ["a.md", "b.md", "c.md"]),
    ("Review a.md: " + "The text of it goes here, unfenced. " * 8, "I have read the text. PASS", []),
    # no file named
    ("How are you?", "I have read a lot today.", []), ("Tell me about Node.js", "I've read about Node.js.", []),
    ("See https://example.com/a.html", "I've read the page.", []),
])
def test_what_counts_as_claiming_to_have_read(user, answer, missing):
    assert unopened([HumanMessage(user), AIMessage(answer)]) == missing


def test_a_file_that_was_opened_is_never_questioned():
    after = [HumanMessage("And is it good?"), AIMessage(CLAIM)]
    assert unopened([HumanMessage(ASK), *read("_scratch/review.md"), AIMessage("Read."), *after]) == []  # earlier in the chat
    assert unopened([HumanMessage(ASK), *read("_scratch/review.md", tool="skill_synthesize"), AIMessage(CLAIM)]) == []
    assert unopened([HumanMessage("Read a.md and b.md"), *read("a.md"), AIMessage("I have read the file a.md.")]) == []
    assert unopened([HumanMessage("Read a.md and b.md"), *read("a.md"), AIMessage("I have read both files.")]) == ["b.md"]


def test_a_failed_read_or_another_file_of_that_name_is_not_opening_it():
    for tried in (read("_scratch/review.md", "'_scratch/review.md' does not exist.", files=[]),
                  read("_scratch/review.md", status="error", tool="skill_synthesize"),
                  read("_scratch/review.md", "Blocked: outside the vault.", files=[]),
                  read("_scratch/review.md", "Error: denied", tool="pdf_text"), read("old/review.md")):
        assert unopened([HumanMessage(ASK), *tried, AIMessage(CLAIM)]) == ["_scratch/review.md"]


def opened_by(tool, args, result="text", artifact=None):
    asked = call(tool, **args)
    return [AIMessage("", tool_calls=[asked]), ToolMessage(result, tool_call_id=asked["id"], name=tool, artifact=artifact)]


@pytest.mark.parametrize("tried", [
    opened_by("write_file", {"path": "out.md", "content": "Review of a.md: PASS"}), opened_by("drive_read", {"query": "a.md"}, "id1 a.md"),
    opened_by("run_python", {"code": "print(open('a.md').read())"}, "Exit code 1 (0.1s)."),
    opened_by("skill_pdf_text", {"path": "a.md"}, "The skill couldn't run: no such file"),
    opened_by("search_vault", {"query": "a"}, "Found\n\na.md · 2 hits\n  1: x", {"files": ["a.md"]}),
    opened_by("run_python", {"code": "open('a.md','w').write('')"}, "Exit code 0 (0.1s)."),
    opened_by("write_file", {"path": "a.md", "content": "x"}, "'a.md' already exists. To replace it, call write_file with overwrite=true."),
    opened_by("drive_read", {"file_id": "x1"}, "'a.md' is a image/png file; I can read text files, Docs, Sheets and Slides."),
    opened_by("gmail_read", {"message_id": "1"}, "From: x\nSubject: Comments on a.md"),
])
def test_a_mention_a_failure_or_an_excerpt_is_not_opening(tried):
    assert unopened([HumanMessage("Review a.md, save to out.md"), *tried, AIMessage("I have read a.md in full.")]) == ["a.md"]


@pytest.mark.parametrize("tried", [
    opened_by("search_vault", {"query": "a"}, "Found\n\na.md · 2 hits · shown in full\n  1: x", {"files": ["a.md"]}),
    opened_by("drive_read", {"file_id": "x1"}, untrusted("Google Drive", "a.md\n\nTides.")), opened_by("ask_developer", {"task": "Review a.md"}, "PASS"),
    opened_by("run_python", {"code": "print(open('a.md').read())"}, "Exit code 0 (0.1s)."),
])
def test_other_ways_to_read_a_file_count(tried):
    assert unopened([HumanMessage("Review a.md"), *tried, AIMessage("I have read a.md in full.")]) == []


def test_names_are_matched_whole():
    assert unopened([HumanMessage("Read a.md then data.md"), *read("data.md"), AIMessage("I read data.md.")]) == []
    path = "/Users/j/My Docs/review.md"
    seen = opened_by("read_file", {"path": path}, "text", {})
    assert unopened([HumanMessage(f"Read {path}"), *seen, AIMessage("I've read the file.")]) == []


def test_the_folder_the_user_gave_has_to_match():
    claim = AIMessage("I've read old/a.md")
    assert unopened([HumanMessage("Read old/a.md"), *read("a.md"), claim]) == ["old/a.md"]
    assert unopened([HumanMessage("Read old/a.md"), *read("old/a.md"), claim]) == []
    home = str(Path("~/Documents/a.md").expanduser())
    assert unopened([HumanMessage("Read ~/Documents/a.md"), *opened_by("read_file", {"path": home}, "text", {}), AIMessage("I have read the file.")]) == []
    vault = [HumanMessage("Read /Users/j/Vault/old/a.md"), *read("old/a.md"), AIMessage("I have read the file.")]
    assert unopened(vault) == []


def test_a_file_whose_text_looks_like_an_error_was_still_read():
    assert unopened([HumanMessage("Read app.log"), *read("app.log", "Error: disk full"), AIMessage("I have read app.log.")]) == []


def test_an_old_file_is_not_dragged_into_another_subject():
    talk = [HumanMessage("Summarize a.md"), AIMessage("Later."), HumanMessage("What's on my calendar today?")]
    assert unopened([*talk, AIMessage("I looked through your calendar and it's clear.")]) == []
    assert unopened([*talk, AIMessage("I have read the page.")]) == []


def test_a_claim_made_beside_a_tool_call_is_checked_at_the_end():
    wrote = call("write_file", path="out.md", content="PASS")
    turn = [AIMessage("I have read a.md in full. PASS", tool_calls=[wrote]), ToolMessage("Wrote out.md", tool_call_id=wrote["id"], name="write_file")]
    assert unopened([HumanMessage("Review a.md and save the result to out.md"), *turn, AIMessage("Saved.")]) == ["a.md"]


def test_the_file_may_have_been_named_a_message_earlier():
    talk = [HumanMessage("Please review a.md"), AIMessage("Shall I start?"), HumanMessage("Yes")]
    assert unopened([*talk, AIMessage("I have read the file in full. PASS")]) == ["a.md"]
    assert unopened([*talk, *read("a.md"), AIMessage("I have read the file in full. PASS")]) == []


@pytest.mark.parametrize("tool", ["make_plan", "search_vault", "finish_step", "find_capabilities"])
def test_naming_a_file_to_another_tool_is_not_opening_it(tool):
    assert unopened([HumanMessage(ASK), *read("_scratch/review.md", tool=tool), AIMessage(CLAIM)]) == ["_scratch/review.md"]


def test_text_the_user_pasted_needs_no_file():
    assert unopened([HumanMessage("Review a.md:\n```\nThe text\n```"), AIMessage("I have read a.md.")]) == []


def test_the_file_is_opened_and_the_question_answered_again(settings):
    (settings.vault_dir / "_scratch").mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "_scratch/review.md").write_text("The secret word is walrus.")
    aura, model = make_aura(settings, AIMessage(CLAIM), AIMessage("BLOCK: it says walrus."))
    events = list(aura.stream(ASK))
    text = said(events)
    assert text.index("PASS") < text.index("doesn't show me opening") < text.index("BLOCK")  # the user sees which answer counts
    assert not any(isinstance(e, ApprovalNeeded) for e in events) and any(isinstance(e, Status) for e in events)
    assert "walrus" in str(model.agent_calls()[1][-1].content)
    kept = aura._agent.get_state(aura._config).values["messages"]
    assert not any("PASS" in str(m.content) for m in kept)  # the false claim doesn't stay in her memory
    assert MARK not in text
    logged = [json.loads(line) for line in settings.audit_log.read_text().splitlines() if "read_claim" in line]
    assert [(e["files"], e["outcome"]) for e in logged] == [(["_scratch/review.md"], "opened now")]


def test_a_file_that_cannot_be_opened_marks_the_answer_once(settings):
    aura, model = make_aura(settings, AIMessage(CLAIM), AIMessage(CLAIM), AIMessage("never asked"))
    text = said(aura.stream(ASK))
    assert len(model.agent_calls()) == 2 and text.count(MARK) == 1 and "_scratch/review.md" in text.split(MARK)[1]
    assert MARK in str(aura._agent.get_state(aura._config).values["messages"][-1].content)


def test_an_honest_turn_is_untouched(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "a.md").write_text("Tides.")
    aura, model = make_aura(settings, tool_turn(call("read_file", path="a.md")), AIMessage("I have read a.md. It is about tides."))
    assert said(aura.stream("Read a.md")) == "I have read a.md. It is about tides."
    assert len(model.agent_calls()) == 2


def test_a_second_answer_that_ignores_the_failed_read_is_marked(settings):
    aura, _ = make_aura(settings, AIMessage(CLAIM), AIMessage("PASS. No defects."))
    assert said(aura.stream(ASK)).count(MARK) == 1


def test_a_second_answer_that_admits_it_is_left_alone(settings):
    aura, _ = make_aura(settings, AIMessage(CLAIM), AIMessage("I couldn't open the file: it does not exist."))
    assert MARK not in said(aura.stream(ASK))


def test_the_chat_keeps_the_answer_the_user_saw(settings):
    (settings.vault_dir / "_scratch").mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "_scratch/review.md").write_text("walrus")
    aura, _ = make_aura(settings, AIMessage(CLAIM), AIMessage("BLOCK"))
    list(aura.stream(ASK))
    shown = [m["text"] for m in aura.transcript() if m["role"] == "aura"]
    assert "PASS" in shown[0] and "doesn't show me opening" in shown[0] and shown[-1] == "BLOCK"


def test_an_answer_is_marked_when_no_more_files_can_be_opened(settings):
    aura, model = make_aura(settings, AIMessage(CLAIM), AIMessage("never asked"))
    aura._filesystem_budget.left = lambda: 0
    text = said(aura.stream(ASK))
    assert text.count(MARK) == 1 and "my next answer" not in text and len(model.agent_calls()) == 1


def test_a_read_that_compaction_removed_still_counts(settings):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "a.md").write_text("Tides.")
    aura, _ = make_aura(settings, tool_turn(call("read_file", path="a.md")), AIMessage("Tides."), AIMessage("I have read a.md."))
    list(aura.stream("Read a.md"))
    gone = [RemoveMessage(id=m.id) for m in aura._agent.get_state(aura._config).values["messages"]]
    aura._agent.update_state(aura._config, {"messages": gone}, as_node="model")
    assert said(aura.stream("Is a.md good?")) == "I have read a.md."
    aura.new_conversation()
    assert not aura.toolbox.state.records(aura.OPENED_FILES)  # forgotten with its conversation


def test_the_budget_says_how_many_files_are_left():
    budget = FilesystemReviewBudget()
    budget.begin(65_536, "local")
    budget._calls = budget.limit - 2
    first = budget.left()
    budget.observe("read_file", {"path": "a.md"})
    assert budget.left() == first - 1
    budget.begin(16_384, "local")
    assert budget.left() == 1  # one full part fills this evidence budget: a second read would end the turn
    budget.begin(None, "cloud")
    assert budget.left() is None
