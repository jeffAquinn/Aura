"""Stage J, ticket J2: keep_journey, Aura's one tool for the record of what the user is making
(src/aura/tools/journey.py). Synthetic data only."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_lineage import app, owner, sha  # noqa: F401

from aura import creations as cr
from aura import lineage as lin
from aura.audit import AuditLog
from aura.capabilities import BY_NAME
from aura.creations import CreationStore
from aura.lineage import holder
from aura.state import StateStore
from aura.tools import NEEDS_APPROVAL
from aura.tools.journey import NO_CONVERSATION, NONE_YET, journey_tools

CHAT = holder("thread", "chat-1")


class Flags:
    private = False
    cloud = False


@pytest.fixture
def kit(tmp_path):
    store = CreationStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "audit.jsonl"))
    flags = Flags()
    (tool,) = journey_tools(store, tmp_path / "vault", None, lambda messages: flags.private, lambda: flags.cloud)
    return store, flags, lambda **args: tool.func(state={"messages": []}, **args)


def test_it_asks_on_no_card_and_reads_nothing_private():
    row = BY_NAME["keep_journey"]
    assert "keep_journey" not in NEEDS_APPROVAL and row.floor == "none" and row.egress == "none" and not row.private


def test_the_first_answer_begins_a_project_and_later_calls_add_to_it(kit):
    store, _, call = kit
    with lin.acting_for(CHAT):
        assert call(decided=["Five rooms"]) == NONE_YET  # nothing to add to, and no name to begin one
        said = call(begin="Dungeon", mode="make")
        assert "'Dungeon'" in said and "Mode: make" in said
        said = call(decided=["Seen from above", "Five rooms"], next="Does losing send you to the start?")
    game = store.of_chat("chat-1")
    assert (game.name, game.mode, game.chats) == ("Dungeon", "make", ["chat-1"])
    assert "  1. Seen from above" in said and "  2. Five rooms" in said and "Next: Does losing" in said


def test_a_decision_is_replaced_or_taken_back_by_its_number(kit):
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Dungeon", decided=["Seen from above", "Five rooms"])
        said = call(replace={"1": "A small window with pictures"}, take_back=[2])
        assert "  1. A small window with pictures" in said and "Five rooms" not in said
        assert "no decision number 7" in call(replace={"7": "x"})
        assert "decision numbers" in call(replace={"first": "x"})
        assert 'mode is "make" or "learn"' in call(mode="teach")
    game = store.of_chat("chat-1")
    assert [w["text"] for w in game.decided[0].was] == ["Seen from above"]
    assert [e.text for e in game.taken_back] == ["Five rooms"]


def test_another_conversation_picks_a_project_up_by_its_name(kit):
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="The farm book", mode="learn", decided=["For ages 8 to 12"])
    with lin.acting_for(holder("thread", "chat-2")):
        said = call(project="the farm BOOK", decided=["Ten chapters"])
    book = store.named("The farm book")
    assert book.chats == ["chat-1", "chat-2"] and "Mode: learn" in said and "  2. Ten chapters" in said
    assert len(store.all()) == 1


def test_a_conversation_about_one_project_isnt_moved_to_another_unless_it_says_switch(kit):
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Dungeon")
    with lin.acting_for(CHAT):
        call(begin="The farm book")
        assert "already about the project 'The farm book'" in call(project="Dungeon", decided=["Five rooms"])
        assert store.named("Dungeon").decided == []
        assert "'Dungeon'" in call(project="Dungeon", decided=["Five rooms"], switch=True)
        assert store.of_chat("chat-1").name == "Dungeon"


def test_a_second_project_in_a_chat_never_writes_over_the_first(kit):
    # Code review, 2026-12-31: "A new name begins one", and with a project already there the call
    # renamed it and added the new project's mode and decisions to it.
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Dungeon", mode="make", decided=["Five rooms"])
        said = call(begin="The farm book", mode="learn", decided=["For ages 8 to 12"])
        assert "already has a project" in said and "`switch`" in said
        game = store.of_chat("chat-1")
        assert (game.name, game.mode, [e.text for e in game.decided]) == ("Dungeon", "make", ["Five rooms"])
        assert len(store.all()) == 1
        call(begin="The farm book", mode="learn", decided=["For ages 8 to 12"], switch=True)
    assert store.of_chat("chat-1").name == "The farm book" and store.named("Dungeon").mode == "make"
    assert [e.text for e in store.named("Dungeon").decided] == ["Five rooms"]  # the first is kept as it was


def test_a_project_is_renamed_only_by_rename_and_a_name_in_use_begins_nothing(kit):
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Dungeon")
        assert "'Dungeon Crawl'" in call(rename="Dungeon Crawl")
        assert store.of_chat("chat-1").name == "Dungeon Crawl" and len(store.all()) == 1
        assert "not both" in call(begin="A", project="B")
    with lin.acting_for(holder("thread", "chat-2")):
        assert "already a project called 'dungeon crawl'" in call(begin="dungeon crawl")
    assert len(store.all()) == 1


def test_a_name_that_misses_begins_nothing_and_says_which_names_there_are(kit):
    # Code review, 2026-12-31: a near miss silently began a second, empty project, and the record the
    # user meant was never found again.
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Build wc.py; done when it counts words")
    with lin.acting_for(CHAT):
        said = call(project="Build wc.py", decided=["It counts hyphenated words as one"])
    assert "No project is called 'Build wc.py'" in said and '"Build wc.py; done when it counts words"' in said
    assert len(store.all()) == 1 and store.of_chat("chat-1") is None and store.all()[0].decided == []


def test_the_answer_to_a_miss_never_lists_a_name_that_stays_on_this_mac(kit):
    # Aura's finding 1 on packet 39: on a local model the list held such names, and the answer stays in
    # the chat's history, which may go to another model.
    _, flags, call = kit
    flags.private = True
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="About the clinic letter")
    flags.private = False
    with lin.acting_for(holder("thread", "chat-3")):
        call(begin="Dungeon")
    for cloud in (False, True):
        flags.cloud = cloud
        with lin.acting_for(CHAT):
            said = call(project="The clinic book")
        assert "clinic letter" not in said and '"Dungeon"' in said


def test_outside_a_conversation_it_keeps_nothing(kit):
    store, _, call = kit
    assert call(begin="Dungeon") == NO_CONVERSATION
    with lin.acting_for(holder("plan", "p-1")):
        assert call(begin="Dungeon") == NO_CONVERSATION
    assert store.all() == []


def test_what_is_written_after_a_private_read_stays_on_this_mac(kit):
    # Aura's condition on ruling B, and ruling D. Fails if `local` is no longer set from `private`.
    store, flags, call = kit
    with lin.acting_for(CHAT):
        call(begin="The farm book", decided=["For ages 8 to 12"])
        flags.private = True
        call(decided=["The clinic letter goes in chapter nine"], next="Name the doctor?")
        flags.private, flags.cloud = False, True
        said = call(mode="learn")
    book = store.of_chat("chat-1")
    assert [e.local for e in book.decided] == [False, True] and book.next_local
    assert "clinic letter" not in said and "Name the doctor" not in said  # the answer to a cloud model leaves them out
    assert "1 more are on record" in said and "  1. For ages 8 to 12" in said
    flags.cloud = False
    with lin.acting_for(CHAT):
        # Nor to a local one: the answer stays in the history, which may go to another model later.
        assert "clinic letter" not in call(mode="learn")


def test_the_brain_counts_the_turn_and_any_earlier_private_read_of_the_conversation(app):  # noqa: F811
    # Code review, 2026-12-31: a private read with no plan running leaves the conversation's mark at
    # "read", not "tainted", and a new message begins a new turn. "Put the diagnosis in chapter nine",
    # one turn after the mail was read, was written unmarked and went into Trinity's prompt.
    _, aura = app
    box = aura.toolbox
    read = [HumanMessage("what does my mail say"), AIMessage("", tool_calls=[{"name": "gmail_read", "args": {}, "id": "1"}]),
            ToolMessage("...", name="gmail_read", tool_call_id="1")]
    assert box.journey_private(read) is True
    assert box.journey_private([HumanMessage("make me a game")]) is False
    aura._note_read("your mail")  # as an ordinary private read does, with no plan running
    assert aura._conversation_taint() is None and aura._conversation_read() == "your mail"
    assert box.journey_private([*read, AIMessage("It says..."), HumanMessage("put the diagnosis in chapter nine")]) is True
    assert "keep_journey" in {tool.name for tool in box.tools}


# ── "Written": a works entry is marked by what the records show, never by what the call says ──


def test_a_file_this_conversation_wrote_shows_a_works_entry_as_written(app):  # noqa: F811
    _, aura = app
    box = aura.toolbox
    vault, records, store = box.vault, box.lineage, box.creations
    tool = next(t for t in box.tools if t.name == "keep_journey")
    records.begin(CHAT)
    (vault.root / "Books").mkdir()
    chapter, other = vault.root / "Books/ch1.md", vault.root / "Books/ch2.md"
    chapter.write_text("Chapter one\n")
    other.write_text("Someone else's chapter\n")
    records.wrote(CHAT, chapter, sha(b"Chapter one\n"))

    def call(**args):
        return tool.func(state={"messages": []}, **args)

    with lin.acting_for(CHAT):
        call(begin="The farm book", works=[
            {"text": "Chapter one is drafted", "file": "Books/ch1.md"},
            {"text": "Chapter two is drafted", "file": "Books/ch2.md"},  # exists, but this conversation didn't write it
            {"text": "Chapter three is drafted", "file": "Books/ch3.md"},  # isn't there
            {"text": "The outline is settled"},
            {"text": "A file outside the Vault", "file": "../../etc/hosts"},
        ])
    works = store.view(store.of_chat(aura.chat_key()).id)["works"]
    assert [(w["evidence"], w["ref"]) for w in works] == [
        (cr.FILE, "Books/ch1.md"), (cr.SAID, ""), (cr.SAID, ""), (cr.SAID, ""), (cr.SAID, "")]
    # A file changed since it was written no longer counts for a new entry: the bytes aren't the ones on record.
    chapter.write_text("Chapter one, rewritten by hand\n")
    with lin.acting_for(CHAT):
        call(works=[{"text": "Chapter one is polished", "file": "Books/ch1.md"}])
    assert store.view(store.of_chat(aura.chat_key()).id)["works"][-1]["evidence"] == cr.SAID


def test_no_call_can_mark_its_own_entry_as_checked(kit):
    # The tool has no way to say "a check passed": only the server writes those (ticket J3).
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Dungeon", works=[{"text": "All tests pass and it works"}])
    assert [e.evidence for e in store.of_chat("chat-1").works] == [{"kind": cr.SAID}]
    import inspect

    from aura.tools import journey

    assert "CHECK" not in inspect.getsource(journey) and "SHIPPED" not in inspect.getsource(journey)


def test_a_held_project_takes_no_new_entry_through_the_tool(app, owner):  # noqa: F811
    _, aura = app
    box = aura.toolbox
    tool = next(t for t in box.tools if t.name == "keep_journey")
    box.lineage.begin(CHAT)
    (box.vault.root / "letter.md").write_text("SOURCE-MARK\n")
    box.lineage.read(CHAT, box.vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(CHAT):
        tool.func(state={"messages": []}, begin="The farm book", decided=["The letter goes in chapter two"])
    owner.flag(box.vault.root / "letter.md")
    with lin.acting_for(CHAT):
        assert tool.func(state={"messages": []}, decided=["Something new"]) == cr.HELD
    assert len(box.creations.of_chat(aura.chat_key()).decided) == 1


def test_a_local_model_that_was_shown_what_stays_here_writes_what_stays_here(kit):
    # Code review of the record, 2026-12-31: a model shown a private sentence in its prompt may reword
    # it in a later turn that read nothing private. Fails if the tool stops asking has_local().
    store, flags, call = kit
    with lin.acting_for(CHAT):
        call(begin="The farm book")
        flags.private = True
        call(decided=["The clinic letter goes in chapter nine"])
        flags.private = False  # a later turn, on a local model that sees that entry in its prompt
        call(decided=["Chapter nine opens at the clinic door"])
    assert [e.local for e in store.of_chat("chat-1").decided] == [True, True]
    flags.cloud = True  # a cloud model was never shown it, so what it writes isn't marked
    with lin.acting_for(CHAT):
        call(decided=["Ten chapters"])
    assert [e.local for e in store.of_chat("chat-1").decided] == [True, True, False]


# ── the calls a small model really makes (the real run on Gemma, 2026-12-31; retro candidate 2) ──


def test_the_same_name_in_begin_and_project_begins_the_project(kit):
    # Her first call, word for word in its arguments. It was refused, no record was made, and she had
    # already told the user "I have initiated the project record".
    store, _, call = kit
    with lin.acting_for(CHAT):
        said = call(begin="Farm stories, second run", project="Farm stories, second run", mode="make")
    assert "Kept for the project 'Farm stories, second run'" in said and "Mode: make" in said
    assert store.of_chat("chat-1").name == "Farm stories, second run" and len(store.all()) == 1


def test_the_same_name_in_both_picks_the_project_up_when_this_chat_was_told_of_it(kit):
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories, second run", mode="learn")
    assert "Farm stories, second run" in store.names()  # an active project, so every chat is told its name
    with lin.acting_for(CHAT):
        said = call(begin="farm stories,  second run", project="Farm stories, second run", decided=["Ten chapters"])
    assert "Mode: learn" in said and len(store.all()) == 1 and store.of_chat("chat-1").chats == ["chat-2", "chat-1"]


def test_the_same_name_in_both_changes_this_chats_own_project(kit):
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Farm stories, second run", mode="learn")
        said = call(begin="Farm stories, second run", project="Farm stories, second run", decided=["Ten chapters"])
    assert "Ten chapters" in said and len(store.all()) == 1


def test_the_same_name_in_both_never_takes_over_a_project_this_chat_was_not_told_of(kit):
    # Code review, 2026-12-31: a set-aside project of the same name would have taken this chat, a new
    # mode and new decisions, and answered "Kept". The name is taken: say so, and change nothing.
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn", decided=["Ten chapters"])
        call(begin="Something else", mode="make", switch=True)  # its only chat leaves: it is set aside
    old = store.named("Farm stories")
    assert old.state == "set aside" and "Farm stories" not in store.names()
    with lin.acting_for(CHAT):
        said = call(begin="Farm stories", project="Farm stories", mode="make", decided=["A picture book"])
    assert "Kept for the project" not in said
    kept = store.get(old.id)
    assert kept.mode == "learn" and [d.text for d in kept.decided] == ["Ten chapters"] and kept.chats == []
    assert kept.state == "set aside" and store.of_chat("chat-1") is None


def test_the_name_is_taken_answer_never_sends_the_model_on_to_the_takeover(kit):
    # Aura on packet 40, Q1: the first call was refused, but its answer said "pick it up with `project`".
    # A model that did so joined this chat to the old project one call later. The answer now says to ask
    # the user. This test does what the answer tells a model to do, and the old project must be untouched.
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn", decided=["Ten chapters"])
        call(begin="Something else", mode="make", switch=True)
    old = store.named("Farm stories")
    with lin.acting_for(CHAT):
        said = call(begin="Farm stories", project="Farm stories", mode="make", decided=["A picture book"])
        if "pick it up with `project`" in said:
            call(project="Farm stories", mode="make", decided=["A picture book"])
    assert "Ask the user now" in said and "only after they answer" in said and "Nothing was kept" in said
    assert "pick it up with `project`" not in said
    kept = store.get(old.id)
    assert kept.mode == "learn" and [d.text for d in kept.decided] == ["Ten chapters"] and kept.chats == []
    assert store.of_chat("chat-1") is None


def test_after_the_user_answers_the_way_on_works_for_either_answer(kit):
    # Code review, 2026-12-31: the refusal named no way on, so a model that repeated the double name was
    # refused for ever. The answer names both calls, and each does what the user chose.
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn", decided=["Ten chapters"])
        call(begin="Something else", mode="make", switch=True)
    with lin.acting_for(holder("thread", "chat-3")):  # this user wants a new one
        said = call(begin="Farm stories", project="Farm stories")
        assert "`project` alone" in said and "`begin` alone" in said
        assert "Farm stories, the sequel" in call(begin="Farm stories, the sequel", mode="make")
    assert store.named("Farm stories").state == "set aside"
    with lin.acting_for(CHAT):  # this user meant the earlier one
        assert "Nothing was kept" in call(begin="Farm stories", project="Farm stories")
        assert "Mode: learn" in call(project="Farm stories")
    assert store.of_chat("chat-1").name == "Farm stories" and store.of_chat("chat-3").name == "Farm stories, the sequel"


def test_a_name_that_stays_on_this_mac_is_never_confirmed_or_offered(kit):
    # Code review, 2026-12-31: the answer said a local or held project exists and offered "that earlier
    # project". The stored name is never said back; the typed one is, with nothing about why.
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn")
    old = store.named("Farm stories")
    store.state.change_record("creation", old.id, lambda state, data: (state, {**data, "name_local": True}))
    assert store.named("Farm stories").name_local
    with lin.acting_for(CHAT):
        said = call(begin="farm stories", project="farm stories", decided=["A picture book"])
    assert "earlier project" not in said and "already" not in said and "Farm stories" not in said
    assert "'farm stories' can't be used" in said and store.of_chat("chat-1") is None
    assert store.get(old.id).decided == []


def test_a_name_the_tool_itself_listed_counts_as_told(kit):
    # Code review, 2026-12-31: the near-miss answer listed 20 names while "told" meant 5, so the tool
    # could give a name and then say the chat wasn't told of it. Both use the list a chat is told.
    from aura.creations import NAMES

    store, _, call = kit
    for n in range(NAMES + 2):
        with lin.acting_for(holder("thread", f"chat-old-{n}")):
            call(begin=f"Project {n}", mode="make")
    with lin.acting_for(CHAT):
        listed = call(project="Project nine")
        assert "Project 0" not in listed and f"Project {NAMES + 1}" in listed
        for name in store.names():
            assert f'"{name}"' in listed
        assert "Kept for the project" in call(begin=f"Project {NAMES + 1}", project=f"Project {NAMES + 1}")


def test_begin_alone_for_a_project_this_chat_was_not_told_of_asks_the_user_too(kit):
    # Aura on packet 40's fix round: `begin` alone still answered "pick it up with `project`", the same
    # takeover one call later. This test does what the answer invites, and the old project must be untouched.
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn", decided=["Ten chapters"])
        call(begin="Something else", mode="make", switch=True)
    old = store.named("Farm stories")
    with lin.acting_for(CHAT):
        said = call(begin="Farm stories", mode="make", decided=["A picture book"])
        if "pick it up with `project`" in said:
            call(project="Farm stories", mode="make", decided=["A picture book"])
    assert "Ask the user now" in said and "only after they answer" in said and "Nothing was kept" in said
    kept = store.get(old.id)
    assert kept.mode == "learn" and [d.text for d in kept.decided] == ["Ten chapters"] and kept.chats == []
    assert store.of_chat("chat-1") is None


def test_begin_alone_never_confirms_a_name_that_stays_on_this_mac(kit):
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn")
    old = store.named("Farm stories")
    store.state.change_record("creation", old.id, lambda state, data: (state, {**data, "name_local": True}))
    with lin.acting_for(CHAT):
        said = call(begin="farm stories", decided=["A picture book"])
    assert "already" not in said and "earlier project" not in said and "Farm stories" not in said
    assert "'farm stories' can't be used" in said and store.of_chat("chat-1") is None


def test_begin_alone_for_a_name_this_chat_was_told_keeps_the_plain_answer(kit):
    store, _, call = kit
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Farm stories", mode="learn")
    assert "Farm stories" in store.names()
    with lin.acting_for(CHAT):
        said = call(begin="farm stories", mode="make")
    assert "There is already a project called" in said and "pick it up with `project`" in said
    assert store.of_chat("chat-1") is None


def test_was_told_its_name_means_the_names_a_chat_is_really_told(kit):
    # Aura on packet 40, Q2: a chat is told NAMES names, and the check took the 20 most recent.
    from aura.creations import NAMES

    store, _, call = kit
    for n in range(NAMES + 1):
        with lin.acting_for(holder("thread", f"chat-old-{n}")):
            call(begin=f"Project {n}", mode="make")
    assert "Project 0" not in store.names() and "Project 0" in store.names(limit=20)
    with lin.acting_for(CHAT):
        said = call(begin="Project 0", project="Project 0", decided=["Something new"])
    assert "Kept for the project" not in said and store.of_chat("chat-1") is None
    assert store.named("Project 0").decided == []


def test_two_different_names_are_still_refused(kit):
    store, _, call = kit
    with lin.acting_for(CHAT):
        assert "not both" in call(begin="The farm book", project="Dungeon")
    assert store.all() == []


def test_her_second_and_third_calls_as_she_made_them(kit):
    # project alone, for a name nobody has: refused, and told to use begin. Then begin: kept.
    store, _, call = kit
    with lin.acting_for(CHAT):
        assert "`begin` for a new one" in call(project="Farm stories, second run", mode="learn")
        assert store.all() == []
        assert "Mode: learn" in call(begin="Farm stories, second run", mode="learn")


def test_a_chat_that_wisdom_marked_writes_a_project_that_stays_on_this_mac_name_and_all(app):  # noqa: F811
    # What the real run showed and no review could: on Aura's own model, Wisdom retrieval marks a chat as
    # holding private data at its first turn, so everything keep_journey writes there stays on this Mac.
    # The name is then told to no new chat and nothing of the project reaches Trinity. This test states
    # that consequence so that it is a decision in view, not a surprise: it waits for Aura's ruling and
    # the user's on how the Wisdom mark and a project's entries should meet, and changes with it.
    _, aura = app
    store = aura.toolbox.creations
    tool = next(t for t in aura.toolbox.tools if t.name == "keep_journey")
    aura._taint_conversation("wisdom")  # as brain.persona does when a Wisdom passage is put in the prompt
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": []}, begin="Farm stories, second run", mode="learn", decided=["For ages 6 and 9"])
    made = store.of_chat(aura.chat_key())
    assert made.name_local and made.decided[0].local
    assert store.names() == []  # no new chat is told of it
    shown = store.for_prompt(made.id, cloud=True)  # as Trinity, or a cloud model, would be shown it
    assert shown["name"] == "" and shown["decided"] == [] and shown["mode"] == "learn"
