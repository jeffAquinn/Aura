"""Stage J, ticket J3: the project's record in a Create session (journey_block.py, hol_agent.py,
goal_chain.py, the start request). Trinity has no tools there: she writes a block the server reads
and removes, and the server itself writes what works when a cycle ships. Synthetic data only."""

from __future__ import annotations

import inspect

import pytest
from test_lineage import app, owner, sha  # noqa: F401
from test_neo_plan import plan_text
from test_neo_plan_approval import allow_all, every_ticket_passed, planning

from aura import creations as cr
from aura import journey_block as jb
from aura import lineage as lin
from aura.audit import AuditLog
from aura.creations import CreationStore, Keep
from aura.hol_agent import HolAgent
from aura.lineage import holder
from aura.neo_blueprints import Blueprint
from aura.neo_plan import PLAN_START, parse
from aura.server import journey_chat
from aura.state import StateStore

SAID = ("**What you'll get:** a word counter you can run on any note. It tells you how many words a file has.\n\n"
        "Approving this runs only its checks, in Aura's isolated check container.\n\n"
        "Here's the technical brief for Neo:\n\n")
BLOCK = "<<JOURNEY>>\nMode: make\nDecided: it counts words, not characters\nNext: should it count a hyphenated word as one?\n<<END JOURNEY>>"


# ── the block ─────────────────────────────────────────────────────────────────────────────────


def test_the_block_is_read_and_taken_out_of_the_reply():
    text, said, problem = jb.take(f"Got it: you decide what it is.\n\n{BLOCK}\n\nFirst choice: how should it look?")
    assert text == "Got it: you decide what it is.\n\nFirst choice: how should it look?" and problem == ""
    assert (said.mode, said.decided, said.next) == ("make", ["it counts words, not characters"],
                                                    "should it count a hyphenated word as one?")


def test_a_reply_with_no_block_is_left_exactly_as_it_was():
    reply = "No block here.\n\n\n\nThree blank lines stay."
    assert jb.take(reply) == (reply, None, "")


@pytest.mark.parametrize("block", [
    "<<JOURNEY>>\nDecided: five rooms\nWorks: all the tests pass\n<<END JOURNEY>>",  # she never says what works
    "<<JOURNEY>>\nMode: teach\n<<END JOURNEY>>",
    "<<JOURNEY>>\nMode: make\nMode: learn\n<<END JOURNEY>>",
    "<<JOURNEY>>\nNext: a?\nNext: b?\n<<END JOURNEY>>",
    "<<JOURNEY>>\nDecided: one\n<<END JOURNEY>>\n\n<<JOURNEY>>\nDecided: two\n<<END JOURNEY>>",
    "<<JOURNEY>>\n" + "\n".join(f"Decided: {n}" for n in range(jb.MAX_DECIDED + 1)) + "\n<<END JOURNEY>>",
])
def test_a_block_that_isnt_in_the_form_is_dropped_whole_and_still_removed(block):
    text, said, problem = jb.take(f"Before.\n\n{block}\n\nAfter.")
    assert said is None and problem == jb.DROPPED
    assert "JOURNEY" not in text and "Decided:" not in text and text.startswith("Before.") and text.endswith("After.")


def test_a_block_that_is_never_closed_ends_at_the_first_line_that_isnt_its_own_and_the_plan_survives():
    reply = "Here it is.\n<<JOURNEY>>\nDecided: five rooms\nI forgot to close it.\n" + plan_text()
    text, said, problem = jb.take(reply)
    assert said is None and problem == jb.DROPPED and "<<JOURNEY>>" not in text and "five rooms" not in text
    assert "I forgot to close it." in text
    assert parse(text).goal_check == parse(plan_text()).goal_check  # a plan written after it is not lost


def test_a_line_that_isnt_hers_takes_the_whole_block_out_closing_marker_and_all():
    # Code review, 2026-12-31: the block ended at the foreign line, and the rest of it, with its
    # closing marker, stayed in the reply the user saw.
    reply = ("Here it is.\n<<JOURNEY>>\nDecided: the dungeon is seen from above\nand played with the arrow keys\n"
             "Next: where does losing send you?\n<<END JOURNEY>>\nAnything else?")
    text, said, problem = jb.take(reply)
    assert (text, said, problem) == ("Here it is.\nAnything else?", None, jb.DROPPED)


@pytest.mark.parametrize("reply, decided, next_one", [
    ("Hi.\n`<<JOURNEY>>`\nDecided: five rooms\n`<<END JOURNEY>>`", ["five rooms"], None),
    ("Hi.\n**<<JOURNEY>>**\n- Decided: five rooms\n- **Next:** which way?\n**<<END JOURNEY>>**", ["five rooms"], "which way?"),
    ("Hi.\n```\n<<JOURNEY>>\nDecided: five rooms\n<<END JOURNEY>>\n```", ["five rooms"], None),
    ("Hi.\r\n<<JOURNEY>>\r\nDecided: five rooms\r\n<<END JOURNEY>>\r\n", ["five rooms"], None),
])
def test_markdown_around_the_markers_or_the_lines_is_still_the_block(reply, decided, next_one):
    # As first written a marker in backticks or bold wasn't seen: the block was shown to the user
    # whole, nothing was kept, and no line said so.
    text, said, problem = jb.take(reply)
    assert text == "Hi." and problem == "" and (said.decided, said.next) == (decided, next_one)


def test_an_example_of_the_block_inside_a_code_fence_with_other_text_is_left_alone():
    reply = "The form is:\n```text\nyour reply ends with\n<<JOURNEY>>\nDecided: an example\n<<END JOURNEY>>\n```\nThat is all."
    assert jb.take(reply) == (reply, None, "")


def test_a_reply_that_is_nothing_but_the_block_is_an_empty_answer():
    # Read before the empty-answer checks: as first written an empty Trinity turn was stored and a
    # server request counted as answered.
    from aura import trinity_agent

    assert jb.take(BLOCK)[0] == ""
    turn = inspect.getsource(trinity_agent.TrinityAgent)
    taken = turn.index("journey_block.take(answer)")
    assert taken < turn.index("if due and not answer:", taken) < turn.index('answer or "I have nothing to add yet."', taken)


def test_an_empty_block_says_nothing():
    text, said, problem = jb.take("Hello.\n<<JOURNEY>>\n\n<<END JOURNEY>>")
    assert (text, said, problem) == ("Hello.", None, "")


def test_the_block_is_read_from_trinitys_own_reply_and_nowhere_else():
    # Aura's condition on ruling C. take() has one caller, in Trinity's turn, on her answer, and the
    # answer is cleaned before it is put in the chat or the log.
    from aura import brain, hol_agent, server, trinity_agent

    for module in (brain, hol_agent, server):
        assert "journey_block.take" not in inspect.getsource(module)
    turn = inspect.getsource(trinity_agent.TrinityAgent)
    assert turn.count("journey_block.take(answer)") == 1
    taken = turn.index("journey_block.take(answer)")
    assert taken < turn.index("session.chatview = turns[dropped:]", taken) < turn.index("yield Text(answer)", taken)
    assert taken < turn.index('"trinity_turn"', taken)


# ── the paragraph above a plan ────────────────────────────────────────────────────────────────


def test_the_paragraph_above_the_plan_is_kept_without_its_label():
    assert jb.paragraph(SAID + plan_text(), PLAN_START) == (
        "a word counter you can run on any note. It tells you how many words a file has.")
    assert jb.paragraph("What you'll get: " + "x" * 900 + "\n\n" + plan_text(), PLAN_START) == "x" * jb.SAID_CHARS
    assert jb.paragraph(plan_text(), PLAN_START) == ""  # none
    assert jb.paragraph(plan_text() + "\n\nWhat you'll get: said too late", PLAN_START) == ""  # never after the marker
    assert jb.paragraph("What you'll get: a thing, with no plan at all", PLAN_START) == ""


# ── a session and its project ─────────────────────────────────────────────────────────────────


BUILD = Blueprint("Build", "Build wc.py; done when it counts words", ["Write the test"], ["implement_spec"])


def journeying(settings, monkeypatch, conversation="", problem="", blueprint=BUILD, said=SAID, before=None):
    """A planning session whose agent keeps project records. `said`: what stands above every plan."""
    store = CreationStore(StateStore(settings.data_dir / "creations.sqlite"), AuditLog(settings.audit_log))
    if before is not None:
        before(store)
    start, propose = HolAgent.start, HolAgent.propose_plan

    def started(self, terminal_id, *args, **kwargs):
        self.creations = store
        return start(self, terminal_id, *args, blueprint=blueprint, conversation=conversation,
                     conversation_problem=problem, **kwargs)

    monkeypatch.setattr(HolAgent, "start", started)
    monkeypatch.setattr(HolAgent, "propose_plan", lambda self, session, reply, *a, **k: propose(self, session, said + reply, *a, **k))
    return store


def test_a_session_takes_the_project_of_the_chat_that_started_it(settings, monkeypatch):
    store = journeying(settings, monkeypatch, conversation="chat-1",
                       before=lambda s: s.begin("The word counter", Keep(chat="chat-1", mode="learn")))
    agent, _, session, _ = planning(settings)
    found = store.of_session(session.root.name)
    assert (found.name, found.mode, found.chats) == ("The word counter", "learn", ["chat-1"]) and len(store.all()) == 1
    agent.stop("terminal")


def test_a_chat_with_no_project_or_no_chat_at_all_gets_one_made_from_the_blueprints_goal(settings, monkeypatch):
    store = journeying(settings, monkeypatch, conversation="chat-9")
    agent, _, session, _ = planning(settings)
    found = store.of_session(session.root.name)
    assert found.name == "Build wc.py; done when it counts words" and found.chats == ["chat-9"]
    agent.stop("terminal")


def test_a_session_with_no_chat_named_gets_a_project_with_no_chat(settings, monkeypatch):
    store = journeying(settings, monkeypatch)
    agent, _, session, _ = planning(settings)
    assert store.of_session(session.root.name).chats == []
    agent.stop("terminal")


def test_a_chat_the_server_refused_starts_the_session_with_no_project_and_says_why(settings, monkeypatch):
    store = journeying(settings, monkeypatch, problem="the chat it was started from is on hold.")
    lines = []
    start = HolAgent.start
    monkeypatch.setattr(HolAgent, "start", lambda self, *a, **k: lines.extend(out := start(self, *a, **k)) or out)
    agent, _, session, _ = planning(settings)
    assert store.all() == [] and store.of_session(session.root.name) is None
    assert "This session keeps no project record: the chat it was started from is on hold." in lines
    agent.stop("terminal")


def test_a_session_with_no_blueprint_has_no_project_and_writes_nothing(settings, monkeypatch):
    store = journeying(settings, monkeypatch, blueprint=None)
    agent, _, session, _ = planning(settings)
    assert store.all() == []
    assert agent.journey_said(session, jb.take(BLOCK)[1], "") == "" and store.all() == []
    agent.stop("terminal")


def test_what_trinitys_block_said_is_kept_in_the_sessions_project(settings, monkeypatch):
    store = journeying(settings, monkeypatch)
    agent, _, session, _ = planning(settings)
    assert agent.journey_said(session, jb.take(BLOCK)[1], "") == ""
    found = store.of_session(session.root.name)
    assert (found.mode, [e.text for e in found.decided], found.next) == (
        "make", ["it counts words, not characters"], "should it count a hyphenated word as one?")
    assert found.works == []  # she can't say what works
    assert agent.journey_said(session, None, jb.DROPPED) == jb.DROPPED  # a dropped block is said, and keeps nothing
    assert len(store.of_session(session.root.name).decided) == 1
    # Said again in the same words, as a model repeats its block: kept once, and never fills the record.
    for _ in range(12):
        assert agent.journey_said(session, jb.take(BLOCK)[1], "") == ""
    assert len(store.of_session(session.root.name).decided) == 1
    agent.stop("terminal")


def shipped(settings, monkeypatch, **kwargs):
    store = journeying(settings, monkeypatch, **kwargs)
    agent, _, session, settings = every_ticket_passed(settings, [("passed", "")] * 4)
    allow_all(agent, session)
    assert session.ledger.stage == "learn"
    return store, agent, session


def test_a_shipped_cycle_whose_goal_check_passed_is_what_works_now_in_the_plans_own_words(settings, monkeypatch):
    store, agent, session = shipped(settings, monkeypatch)
    cycle = session.goal.cycles[-1]
    assert cycle["state"] == "shipped" and cycle["goal_check"] == "passed"
    assert cycle["said"].startswith("a word counter you can run on any note")  # carried through the approval into goal.json
    import json

    assert json.loads((session.root / "goal.json").read_text())["cycles"][0]["said"] == cycle["said"]
    (works,) = store.view(store.of_session(session.root.name).id)["works"]
    assert works["evidence"] == cr.CHECK and works["ref"] == cycle["commit"]
    assert works["text"] == "a word counter you can run on any note. It tells you how many words a file has."
    assert session.proposed_said == ""  # used up with the approval
    agent.stop("terminal")


def test_a_cycle_that_shipped_with_no_goal_check_is_never_marked_as_working(settings, monkeypatch):
    # Aura's point 1 on revision 3: a cycle's record says shipped whether or not its check ran. The
    # test fails if the rule in _cycle_works is reversed or dropped.
    store, agent, session = shipped(settings, monkeypatch)
    session.goal.cycles[-1]["goal_check"] = ""
    agent._cycle_works(session, "0123abc")
    kinds = [w["evidence"] for w in store.view(store.of_session(session.root.name).id)["works"]]
    assert kinds == [cr.CHECK, cr.SHIPPED]
    session.goal.cycles[-1]["goal_check"] = "failed"
    agent._cycle_works(session, "0123abd")
    assert store.view(store.of_session(session.root.name).id)["works"][-1]["evidence"] == cr.SHIPPED
    agent.stop("terminal")


def test_a_forwarded_ticket_that_ships_after_a_cycle_never_repeats_the_cycles_entry(settings, monkeypatch):
    # Aura's finding 3 on packet 39: cycle 1 has shipped and its check passed. A forwarded ticket then
    # ships under another plan. It must not add cycle 1's words, marked "Works", against a commit that
    # check never ran on.
    store, agent, session = shipped(settings, monkeypatch)
    assert len(store.of_session(session.root.name).works) == 1
    agent._cycle_shipped(session.root.name, session.ledger, "fedcba9", [])  # the goal no longer runs: nothing
    session.plan_digest = "the-forwarded-plans-digest"  # as when a forwarded handoff's plan is the approved one
    agent._cycle_works(session, "fedcba9")
    session.plan_digest = ""
    agent._cycle_works(session, "fedcba9")
    works = store.of_session(session.root.name).works
    assert len(works) == 1 and works[0].evidence["ref"] != "fedcba9"
    agent.stop("terminal")


def test_a_plan_with_no_paragraph_gives_an_entry_that_names_only_the_part(settings, monkeypatch):
    store, agent, session = shipped(settings, monkeypatch, said="")
    (works,) = store.view(store.of_session(session.root.name).id)["works"]
    assert works["text"] == "Part 1 of this project is built." and works["evidence"] == cr.CHECK
    agent.stop("terminal")


def test_a_forwarded_handoff_is_no_cycle_and_adds_nothing(settings, monkeypatch):
    # Aura's pick (a) on revision 4.
    store = journeying(settings, monkeypatch)
    agent, _, session, _ = planning(settings)
    agent._offer_plan(session, parse(plan_text()), forwarded=True, said="must not be kept")
    assert session.proposed_said == ""
    assert not session.goal.running()
    agent._cycle_shipped(session.root.name, session.ledger, "0123abc", [])  # as when a forwarded ticket ships
    assert store.of_session(session.root.name).works == []
    agent.stop("terminal")


def test_the_record_never_fails_a_ship_a_reply_or_a_start(settings, monkeypatch):
    # Code review, 2026-12-31: only CreationError was caught. A full disk or a locked store raised
    # through the Ship after the files had landed, threw away Trinity's finished answer, and failed
    # a start after the session was registered.
    import sqlite3

    store = journeying(settings, monkeypatch)
    agent, _, session, _ = planning(settings)

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(store, "keep", full)
    monkeypatch.setattr(store, "begin", full)
    session.plan_digest = "d1"
    session.goal.cycles.append({"cycle": 1, "state": "shipped", "goal_check": "passed", "digest": "d1"})
    agent._cycle_works(session, "0123abc")  # the Ship goes on
    assert agent.journey_said(session, jb.take(BLOCK)[1], "") == "The project's record wasn't changed: it could not be saved."
    monkeypatch.setattr(store, "of_chat", lambda chat: None)
    assert agent._join_creation(session, "chat-1", "") == "This session keeps no project record: it could not be saved."
    monkeypatch.setattr(store, "of_session", full)
    agent._cycle_works(session, "0123abc")
    assert agent.journey_said(session, jb.take(BLOCK)[1], "").startswith("The project's record wasn't changed")
    session.goal.cycles.clear()
    monkeypatch.undo()
    agent.stop("terminal")


def test_an_ended_session_leaves_its_project_and_an_empty_one_made_for_it_is_removed(settings, monkeypatch):
    # Code review, 2026-12-31: nothing took an ended session out of a project, so one made for a
    # session with no chat stayed "going" for good and was named in every new chat's prompt.
    store = journeying(settings, monkeypatch)
    agent, _, session, _ = planning(settings)
    made = store.of_session(session.root.name)
    assert made is not None and made.chats == []
    agent.stop("terminal")
    assert store.all() == []  # nothing was ever written to it: it goes with the session


def test_an_ended_session_leaves_a_project_that_holds_something_set_aside_or_with_its_chat(settings, monkeypatch):
    store = journeying(settings, monkeypatch, conversation="chat-1")
    agent, _, session, _ = planning(settings)
    agent.journey_said(session, jb.take(BLOCK)[1], "")
    agent.stop("terminal")
    kept = store.of_chat("chat-1")
    assert kept.sessions == [] and kept.state == cr.ACTIVE and len(kept.decided) == 1  # its chat is still about it
    store.forget_chat("chat-1")
    assert store.get(kept.id).state == cr.SET_ASIDE


def test_the_sessions_writes_are_linked_from_the_session_in_the_lineage_records():
    source = inspect.getsource(HolAgent)
    for name in ("_join_creation", "journey_said", "_cycle_works"):
        body = inspect.getsource(getattr(HolAgent, name))
        assert "lineage.acting_for(self._session_holder(session.root.name))" in body, name
    assert "self._cycle_works(session, commit)" in source


# ── the start request's checks (Aura's small edit on revision 4: each fails if its check is removed) ──


def test_a_chat_that_isnt_the_open_conversation_isnt_used(app):  # noqa: F811
    _, aura = app
    assert journey_chat(aura, "not-the-open-chat") == ("", "the chat it was started from isn't the open conversation.")
    assert journey_chat(aura, None) == ("", "") and journey_chat(aura, "") == ("", "")
    assert journey_chat(aura, aura.thread_id) == (aura.thread_id, "")


def test_a_chat_on_hold_isnt_used(app, owner):  # noqa: F811
    _, aura = app
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    records.begin(aura._holder())
    (vault.root / "letter.md").write_text("SOURCE-MARK\n")
    records.read(aura._holder(), vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    owner.flag(vault.root / "letter.md")
    assert journey_chat(aura, aura.thread_id) == ("", "the chat it was started from is on hold.")


def test_a_chat_whose_project_is_on_hold_isnt_used(app, owner):  # noqa: F811
    _, aura = app
    vault, records, store = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.creations
    other = holder("thread", "t-other")
    for who in (other, aura._holder()):
        records.begin(who)
    (vault.root / "letter.md").write_text("SOURCE-MARK\n")
    records.read(other, vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(other):  # another conversation, which read the file, wrote into the project
        book = store.begin("The farm book", Keep(decided=("The letter goes in chapter two",)))
    store.keep(book.id, Keep(chat=aura.thread_id))  # the open conversation is about it, and read nothing held
    owner.flag(vault.root / "letter.md")
    assert not aura._held() and store.held(book.id)
    assert journey_chat(aura, aura.thread_id) == ("", "the project this chat is about is on hold.")


def test_the_start_route_checks_the_chat_before_the_session_uses_it():
    from aura import server

    route = inspect.getsource(server.create_app)
    assert "chat, chat_problem = journey_chat(aura, body.conversation)" in route
    assert '{"conversation": chat, "conversation_problem": chat_problem}' in route
