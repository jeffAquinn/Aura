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
ASKED = [HumanMessage("Please start a project called Garden birds. Just make it for me.")]  # the user typed the name, and the mode


class Flags:
    private = False
    cloud = False
    wisdom_only = False
    # The conversation keep_journey is called in. By default the user has answered the first question,
    # so a call may give a mode (could_have_answered); the tests of that rule set their own.
    messages: tuple = (HumanMessage("Just make it for me, I don't need to learn how."),)


@pytest.fixture
def kit(tmp_path):
    store = CreationStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "audit.jsonl"))
    flags = Flags()
    (tool,) = journey_tools(store, tmp_path / "vault", None, lambda messages: flags.private, lambda: flags.cloud,
                            wisdom_only=lambda messages: flags.wisdom_only)
    def call(**args):
        # A begin says what was decided, if only that nothing was (BEGIN_WITH_DECIDED); the tests of
        # that rule call `bare`.
        if "begin" in args:
            args = {"decided": [], "next": "", **args}
        return bare(**args)

    def bare(**args):
        return tool.func(state={"messages": list(flags.messages)}, **args)

    call.bare = bare
    return store, flags, call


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
        call(begin="The farm book", decided=[], next="", works=[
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
        tool.func(state={"messages": []}, begin="The farm book", decided=["The letter goes in chapter two"], next="")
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


def _journey(aura):
    return aura.toolbox.creations, next(t for t in aura.toolbox.tools if t.name == "keep_journey")


def test_a_chat_marked_by_wisdom_alone_keeps_the_projects_name_and_mode_tellable(app):  # noqa: F811
    # The user's ruling, 2026-12-31, on Aura's recommendation (packet 40, question 3). On Aura's own
    # model Wisdom retrieval marks a chat at its first turn, and every project begun there stayed on
    # this Mac, name and all: told to no new chat, and shown to Trinity as nothing. The Wisdom mark
    # alone no longer makes the name local (the mode never was): they come from the user's message and
    # a fixed set. What the project decided and what is next still stay on this Mac.
    _, aura = app
    store, tool = _journey(aura)
    aura._taint_conversation("wisdom", own=True, first=True)  # as brain.persona does when a Wisdom passage is put in the prompt
    with lin.acting_for(aura._holder()):
        said = tool.func(state={"messages": ASKED}, begin="Garden birds", mode="make", decided=["A text log"], next="Columns?")
    made = store.of_chat(aura.chat_key())
    assert not made.name_local and made.decided[0].local and made.next_local
    assert store.names() == ["Garden birds"]  # a new chat is told of it
    assert "'Garden birds'" in said and "A text log" not in said and "Columns?" not in said  # the answer stays in the history
    shown = store.for_prompt(made.id, cloud=True)  # as Trinity, or a cloud model, is shown it
    assert shown["name"] == "Garden birds" and shown["mode"] == "make" and shown["decided"] == [] and shown["next"] == ""


def test_a_private_read_after_the_wisdom_mark_makes_the_name_local_again(app):  # noqa: F811
    # "The Wisdom mark alone": the mark keeps only its first reason, so a later private read is kept
    # beside it. A name written after one stays on this Mac, in that turn and in every later one.
    _, aura = app
    store, tool = _journey(aura)
    aura._taint_conversation("wisdom", own=True, first=True)
    assert aura.toolbox.journey_wisdom_only([]) is True
    aura._private_read("read_note")  # a private tool read, no plan running
    assert aura.toolbox.journey_wisdom_only([]) is False
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": []}, begin="The clinic letters", decided=[], next="")
    assert store.of_chat(aura.chat_key()).name_local and store.names() == []


def test_a_private_read_in_this_very_turn_makes_the_name_local(app):  # noqa: F811
    from langchain_core.messages import HumanMessage, ToolMessage

    _, aura = app
    store, tool = _journey(aura)
    aura._taint_conversation("wisdom", own=True, first=True)
    private = next(iter(aura._private_names()))
    turn = [HumanMessage("read it and start a project"), ToolMessage("the note's text", tool_call_id="c1", name=private)]
    assert aura.toolbox.journey_wisdom_only(turn) is False
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": turn}, begin="The clinic letters", decided=[], next="")
    assert store.of_chat(aura.chat_key()).name_local


def test_a_chat_marked_first_by_anything_else_keeps_the_name_local(app):  # noqa: F811
    _, aura = app
    store, tool = _journey(aura)
    aura._taint_conversation("concepts")
    aura._taint_conversation("wisdom", own=True, first=True)  # later, and not the reason on record
    assert aura.toolbox.journey_wisdom_only([]) is False
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": []}, begin="Garden birds", decided=[], next="")
    assert store.of_chat(aura.chat_key()).name_local


def test_a_reopened_chat_is_never_wisdom_only(app):  # noqa: F811
    # Security review, 2026-12-31: a chat read private mail after its Wisdom mark, was saved and opened
    # again. The mark came back as the bare reason "wisdom", the mail's text came back in Aura's replies,
    # and a project named from it would have been told to every chat. "Only Wisdom" is never restored.
    _, aura = app
    store, tool = _journey(aura)
    aura._taint_conversation("wisdom", own=True, first=True)
    aura.keep_chat_mark("chat-saved")  # saved while it was still only Wisdom
    aura._private_read("gmail_read")
    aura.keep_chat_mark("chat-saved")
    aura.open_chat("chat-saved", [{"role": "assistant", "content": "The clinic wrote about the biopsy."}])
    assert aura._conversation_taint() == "wisdom" and aura.toolbox.journey_wisdom_only([]) is False
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": []}, begin="Reply to the clinic about the biopsy", decided=[], next="")
    assert store.of_chat(aura.chat_key()).name_local and store.names() == []


def test_a_saved_chats_mark_never_says_only_wisdom(app):  # noqa: F811
    # Aura on packet 41, change 3: the saved mark is rewritten only when its level rises, so the flag
    # saved at the first turn stayed true on disk after a later private read. Nothing reads it there
    # (open_chat takes it off), but it is a claim that has stopped being true.
    _, aura = app
    aura._taint_conversation("wisdom", own=True, first=True)
    aura.keep_chat_mark("chat-saved")
    state, data = aura.toolbox.state.record(aura.CHAT_MARK, "chat-saved")
    assert state == "tainted" and data == {"by": "wisdom"}
    aura._private_read("gmail_read")
    aura.keep_chat_mark("chat-saved")
    assert "only_wisdom" not in aura.toolbox.state.record(aura.CHAT_MARK, "chat-saved")[1]
    assert aura.toolbox.state.record(aura.R2_TAINT, aura.thread_id)[1] == {"by": "wisdom"}  # the live one was cleared by the read


def test_the_audit_row_says_when_a_mark_is_only_wisdom(app):  # noqa: F811
    # Aura on packet 41, question 4: the log shows where a name_local: false came from.
    import json

    _, aura = app
    aura._taint_conversation("wisdom", own=True, first=True)
    aura.new_conversation()
    aura._taint_conversation("wisdom", own=True, first=False)
    rows = [json.loads(line) for line in aura.toolbox.audit.path.read_text().splitlines()]
    marks = [row for row in rows if row["event"] == "conversation_tainted"]
    assert [row["only_wisdom"] for row in marks] == [True, False]


def test_a_mark_carried_in_from_elsewhere_is_never_wisdom_only(app):  # noqa: F811
    # Security review, 2026-12-31: a plan's mark, or a saved chat's, arrives as its first reason alone.
    # "wisdom" from elsewhere says nothing about what that plan or chat read afterwards.
    _, aura = app
    aura._taint_conversation("wisdom")  # carried: before this conversation's own Wisdom retrieval
    aura._taint_conversation("wisdom", own=True, first=True)
    assert aura.toolbox.journey_wisdom_only([]) is False
    aura.new_conversation()
    aura._taint_conversation("wisdom", own=True, first=True)
    assert aura.toolbox.journey_wisdom_only([]) is True
    aura._taint_conversation("wisdom")  # carried: after it
    assert aura.toolbox.journey_wisdom_only([]) is False
    aura._taint_conversation("wisdom", own=True, first=True)  # the next turn's retrieval doesn't bring it back
    assert aura.toolbox.journey_wisdom_only([]) is False
    assert aura._conversation_taint() == "wisdom"  # the mark itself is as it was


def test_a_noted_read_before_the_wisdom_mark_is_never_wisdom_only(app):  # noqa: F811
    _, aura = app
    aura._private_read("gmail_read")  # no plan running: noted, not tainted
    aura._taint_conversation("wisdom", own=True, first=True)
    assert aura._conversation_taint() == "gmail_read" and aura.toolbox.journey_wisdom_only([]) is False


def test_only_a_conversations_first_turn_can_say_only_wisdom(app):  # noqa: F811
    # Code review, 2026-12-31: a live conversation's mark can be pruned (the 100 newest are kept), and the
    # next Wisdom retrieval then made a new mark that said "only Wisdom" over a history that held an
    # earlier private read. Only a first turn says it: there is no earlier history then.
    _, aura = app
    aura._taint_conversation("wisdom", own=True, first=False)  # Wisdom retrieved in a later turn, no mark on record
    assert aura._conversation_taint() == "wisdom" and aura.toolbox.journey_wisdom_only([]) is False
    aura.new_conversation()
    aura._taint_conversation("wisdom", own=True, first=True)
    aura._taint_conversation("wisdom", own=True, first=False)  # the same turn's next model call, and later turns
    assert aura.toolbox.journey_wisdom_only([]) is True


def test_the_wisdom_site_says_first_only_for_a_first_turn():
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from aura.brain import first_turn

    assert first_turn([HumanMessage("hello")])
    assert first_turn([HumanMessage("hello"), AIMessage("", tool_calls=[{"name": "t", "args": {}, "id": "1"}]),
                       ToolMessage("r", tool_call_id="1")])  # the same turn's next model call
    assert not first_turn([HumanMessage("hello"), AIMessage("hi"), HumanMessage("and now")])
    assert not first_turn([AIMessage("a seeded reply"), HumanMessage("hello")])  # an opened chat
    assert not first_turn([])
    # Aura on packet 41, question 5: a compaction that cuts inside a later turn leaves one summary (a
    # HumanMessage) followed by that turn's model and tool messages, which counted as a first turn.
    summary = HumanMessage("Earlier: the user read their mail.", additional_kwargs={"lc_source": "summarization"})
    assert not first_turn([summary, AIMessage("", tool_calls=[{"name": "t", "args": {}, "id": "1"}]), ToolMessage("r", tool_call_id="1")])
    assert not first_turn([summary])


def test_a_private_read_that_cant_be_noted_is_refused_while_the_mark_says_only_wisdom(app, monkeypatch):  # noqa: F811
    # Code review, 2026-12-31: with no plan running, a private read whose note couldn't be written went
    # ahead and was remembered in memory only. A restart forgot it, and the mark still said "only
    # Wisdom". The name's mark depends on that note now, so such a read is refused.
    _, aura = app
    aura._taint_conversation("wisdom", own=True, first=True)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(aura.toolbox.state, "put_record", broken)
    assert aura._private_read("gmail_read") is False
    assert aura.toolbox.journey_wisdom_only([]) is False  # and while this process lives, it isn't "only Wisdom" either


def test_a_private_read_that_cant_be_noted_still_goes_ahead_without_that_mark(app, monkeypatch):  # noqa: F811
    _, aura = app
    aura._taint_conversation("concepts")

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(aura.toolbox.state, "put_record", broken)
    monkeypatch.setattr(aura, "_note_read", broken)
    assert aura._private_read("gmail_read") is True  # as before: nothing asks more


def test_the_audit_row_says_whether_the_name_stays_on_this_mac(app):  # noqa: F811
    # Code review, 2026-12-31: the row said local=True beside changed=[name], though the name was told.
    import json

    _, aura = app
    _, tool = _journey(aura)
    aura._taint_conversation("wisdom", own=True, first=True)
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": ASKED}, begin="Garden birds", mode="make", decided=["A text log"], next="")
        tool.func(state={"messages": ASKED}, decided=["One line a sighting"])
    rows = [json.loads(line) for line in aura.toolbox.audit.path.read_text().splitlines()]
    begun = next(row for row in rows if row["event"] == "creation_begun")
    kept = next(row for row in rows if row["event"] == "creation_kept")
    assert begun["local"] is True and begun["name_local"] is False
    assert kept["local"] is True and kept["name_local"] is False


def test_an_unmarked_chat_is_not_wisdom_only_and_nothing_is_local(app):  # noqa: F811
    _, aura = app
    store, tool = _journey(aura)
    assert aura.toolbox.journey_wisdom_only([]) is False
    with lin.acting_for(aura._holder()):
        tool.func(state={"messages": []}, begin="Garden birds", decided=["A text log"], next="")
    made = store.of_chat(aura.chat_key())
    assert not made.name_local and not made.decided[0].local


# ── the name is told only when the user typed its words (the user's ruling on Aura's change 1, packet 41) ──
# Aura: "I got this wrong in packet 40." The name doesn't come from the user's message: the model
# writes it, with Wisdom's passages in its prompt, and could echo one to every chat.


def test_a_name_the_user_never_typed_stays_on_this_mac_in_a_wisdom_only_chat(kit):
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("I want to sort out my money this year. Keep a project for it."),)
    with lin.acting_for(CHAT):
        call(begin="Second account the bank isn't told about", mode="make")  # a phrase from a Wisdom note
    assert store.of_chat("chat-1").name_local and store.names() == []


def test_a_name_put_together_from_words_typed_here_and_there_stays_local(kit):
    # Aura on packet 41, her second answer: "every word typed somewhere" let the model rearrange the
    # user's words into an idea from a Wisdom note, and a long chat allowed almost any name.
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("i'd like a BIRD log for the garden"), AIMessage("What shall we call it?"),
                      HumanMessage("you choose, something with birds in it"))
    with lin.acting_for(CHAT):
        call(begin="Garden Birds log", mode="make")
    assert store.of_chat("chat-1").name_local and store.names() == []


def test_a_name_the_user_typed_as_one_phrase_in_one_message_is_told(kit):
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("hello"), HumanMessage('Let\'s call it "garden-birds log", and keep it simple.'))
    with lin.acting_for(CHAT):
        call(begin="Garden Birds Log", mode="make")  # the case and the punctuation differ, the words and their order don't
    assert not store.of_chat("chat-1").name_local and store.names() == ["Garden Birds Log"]


def test_a_phrase_split_across_two_messages_stays_local(kit):
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("Something about the garden"), HumanMessage("birds, mostly"))
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
    assert store.of_chat("chat-1").name_local


def test_text_the_user_didnt_type_never_counts_though_it_is_kept_as_their_message(kit):
    # Aura on packet 41, change 2. Two things are kept as the user's message and aren't their typing:
    # the server's line for an automatic request, and the choice a card appends ("[I chose …"), whose
    # wording can come from the model.
    from aura.goal_chain import asked_line

    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    automatic = asked_line("plan-2.1")
    assert automatic.startswith("Aura (automatic): ")
    flags.messages = (HumanMessage(automatic + " Garden birds"),)
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
    assert store.of_chat("chat-1").name_local
    # The name is in the tail and nowhere else, and the first call names it: without the cut it would
    # be told (Aura on packet 41: the earlier form of this half began under another name, which was
    # local already, so it could not fail).
    flags.messages = (HumanMessage("Yes, that one.\n\n[I chose Kitchen feeder]"),)
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Kitchen feeder", mode="make")
    assert store.of_chat("chat-2").name_local
    flags.messages = (HumanMessage("Yes, the Kitchen feeder one.\n\n[I chose something else]"),)  # typed before the tail: told
    with lin.acting_for(holder("thread", "chat-3")):
        call(begin="Kitchen feeder two", mode="make")
        assert store.of_chat("chat-3").name_local  # "two" was never typed
    with lin.acting_for(holder("thread", "chat-4")):
        call(begin="the Kitchen feeder one", mode="make")
    assert not store.of_chat("chat-4").name_local


def test_one_word_the_user_never_typed_keeps_the_name_local(kit):
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("Please start a project called Garden birds."),)
    with lin.acting_for(CHAT):
        call(begin="Garden birds and the biopsy", mode="make")
    assert store.of_chat("chat-1").name_local


def test_only_the_users_own_messages_count_not_auras_replies_tool_results_or_a_summary(kit):
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    summary = HumanMessage("Earlier the user discussed Garden birds.", additional_kwargs={"lc_source": "summarization"})
    flags.messages = (summary, HumanMessage("Start a project please."), AIMessage("Shall I call it Garden birds?"),
                      ToolMessage("Garden birds", tool_call_id="c1", name="search_vault"))
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
    assert store.of_chat("chat-1").name_local


def test_a_rename_is_held_to_the_same_rule(kit):
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("Please start a project called Garden birds."),)
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
        assert not store.of_chat("chat-1").name_local
        call(rename="The feeder by the clinic")
    assert store.of_chat("chat-1").name_local


def test_the_users_words_change_nothing_outside_a_wisdom_only_chat(kit):
    store, flags, call = kit
    flags.messages = (HumanMessage("Please start a project called Garden birds."),)
    flags.private, flags.wisdom_only = True, False  # the chat read something else private
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
    assert store.of_chat("chat-1").name_local
    flags.private = False  # and an unmarked chat needs no words typed
    flags.messages = ()
    with lin.acting_for(holder("thread", "chat-2")):
        call(begin="Anything at all", mode="make")
    assert not store.of_chat("chat-2").name_local


def test_typed_by_the_user_reads_text_parts_and_needs_a_word():
    from aura.tools.journey import typed_by_user

    parts = HumanMessage([{"type": "text", "text": "a log of Garden birds"}, {"type": "image_url", "image_url": {"url": "x"}}])
    assert typed_by_user("garden BIRDS", [parts])
    assert not typed_by_user("!!!", [parts]) and not typed_by_user("", [parts]) and not typed_by_user("Garden birds", [])
    assert not typed_by_user("Garden bird", [HumanMessage("gardening and birdsong")])  # whole words, not parts of them
    assert not typed_by_user("birds Garden", [parts])  # the words in the order they were typed
    assert typed_by_user("log of garden", [parts]) and not typed_by_user("log garden", [parts])  # one run, nothing skipped


def test_a_rename_by_a_local_model_that_was_shown_local_entries_stays_local(kit):
    # The name is tellable only while nothing local could have flowed into it. A local model that is
    # shown the project's local decisions may carry one into a new name.
    store, flags, call = kit
    flags.private = flags.wisdom_only = True
    flags.messages = (HumanMessage("Start Garden birds, and later call it Kitchen feeder birds."),)
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make", decided=["Seen at the feeder by the kitchen"])
        assert not store.of_chat("chat-1").name_local
        call(rename="Kitchen feeder birds")
    assert store.of_chat("chat-1").name_local


def test_wisdom_only_changes_nothing_when_the_turn_is_not_private_or_the_mark_is_wider(kit):
    store, flags, call = kit
    flags.private, flags.wisdom_only = True, False
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
    assert store.of_chat("chat-1").name_local


# ── The answer says what the record still lacks (2027-01-01) ──────────────────────────────────
# In three real turns Aura's own model began a project and recorded nothing the user had decided
# and no waiting decision (packet 39, sections 9 and 10). The answer is the one text it reads at
# the moment it could still add them.


def test_a_new_project_is_not_begun_without_what_was_said_and_what_waits(kit):
    from aura.tools.journey import BEGIN_WITH_DECIDED, NOTHING_DECIDED, NOTHING_WAITING

    store, _, call = kit
    with lin.acting_for(CHAT):
        for missing in ({}, {"next": "A list, or a table?"}):
            assert call.bare(begin="Garden birds", mode="make", **missing) == BEGIN_WITH_DECIDED, missing
        assert store.of_chat("chat-1") is None and not BEGIN_WITH_DECIDED.startswith("Kept")
        for words in ("decided=[]", 'next=""', "only what they said", "or only asks make-or-learn"):
            assert words in BEGIN_WITH_DECIDED, words
        # The call's own word that nothing was said and nothing waits is taken, once: it is never asked again.
        said = call.bare(begin="Garden birds", decided=[], next="")
        assert said.startswith("Kept for the project 'Garden birds'")
        assert NOTHING_DECIDED not in said and NOTHING_WAITING not in said


def test_a_begin_that_says_what_was_decided_is_taken_without_a_waiting_decision(kit):
    # The real turn of 2027-01-01, 19:03: Aura's own model began "Memory Game" with mode make and the one
    # thing the user had said, gave no `next`, was refused, and did not call again: no record was begun.
    # What was decided is what a record is for; the waiting decision is asked for in the kept answer.
    from aura.tools.journey import BEGIN_WITH_DECIDED, NOTHING_DECIDED, NOTHING_WAITING

    store, _, call = kit
    with lin.acting_for(CHAT):
        said = call.bare(begin="Memory Game", mode="make", decided=["The game consists of twelve animal cards."])
        assert said.startswith("Kept for the project 'Memory Game'") and BEGIN_WITH_DECIDED not in said
        assert NOTHING_WAITING in said and NOTHING_DECIDED not in said
    made = store.of_chat("chat-1")
    assert [e.text for e in made.decided] == ["The game consists of twelve animal cards."] and made.next == ""
    # The call's own word that nothing was said yet is taken the same way.
    with lin.acting_for(holder("thread", "chat-2")):
        said = call.bare(begin="Garden birds", decided=[])
        # An empty record still tells the model what it lacks (Aura on packet 43, item A).
        assert said.startswith("Kept for the project 'Garden birds'") and NOTHING_WAITING in said


def test_the_first_question_is_never_kept_as_the_decision_waiting(kit):
    from aura.tools.journey import NEXT_NOT_KEPT

    store, flags, call = kit
    flags.messages = (HumanMessage("A bird log, please"),)  # nobody has answered make-or-learn: the project has no mode
    with lin.acting_for(CHAT):
        said = call(begin="Garden birds", next="Would you like to just make it, or learn how it is made as we go?")
        assert store.of_chat("chat-1").next == "" and NEXT_NOT_KEPT in said and said.startswith("Kept")
        call(next="A plain list, or a table?")
        # Given later, it leaves the waiting decision alone, and the answer says it wasn't kept: a decision
        # is never dropped without a word (code review, 2027-01-01).
        said = call(decided=["It notes the bird"], next="Do you want to just make it, or learn as we go?")
        assert store.of_chat("chat-1").next == "A plain list, or a table?" and NEXT_NOT_KEPT in said
        # The question in the words Aura's own model used on 2027-01-01, and in a few it didn't.
        for asked in ("Would you like to focus on just creating the story, or would you like to learn how we can structure it as we go?",
                      "Would you like to simply make the crossword, or would you like to learn how it is structured as we go?",
                      "Would you prefer to just make it or would you like to learn how it is made as we build it?",
                      "Would you like to focus on making the app, or would you like to learn how it is built?",
                      "Would you like me to make it for you, or would you like to learn how it is made along the way?",
                      "Do you want me to build it, or shall I explain each step as I build it?"):
            assert NEXT_NOT_KEPT in call(next=asked), asked
            assert store.of_chat("chat-1").next == "A plain list, or a table?", asked
        # Real decisions are kept and carry no such line. Aura on packet 42, finding 1: each has "or", a
        # word for learning and a word for making.
        for real in ("Should it make a sound when kids learn a new word?",
                     "Should the game teach fractions, or make a sound when they win?",
                     "Should chapter one be written as a story, or explain the tools?",
                     "Do you want the app to explain each plant or build a watering calendar?"):
            assert NEXT_NOT_KEPT not in call(next=real), real
            assert store.of_chat("chat-1").next == real


def test_once_the_project_has_its_mode_no_waiting_decision_reads_as_the_first_question(kit):
    # Code review, 2027-01-01: once the user has answered, nobody asks it, and a decision that happens to
    # hold the question's own words ("as you go", "just build") is a real one.
    from aura.tools.journey import NEXT_NOT_KEPT

    store, _, call = kit  # the kit's conversation has answered: a mode may be given
    with lin.acting_for(CHAT):
        call(begin="Word app", mode="learn")
        for real in ("Should the app teach new words as you go, or make a list at the end?",
                     "Should the tutorial just build the house, or explain each tool first?"):
            assert NEXT_NOT_KEPT not in call(next=real)
            assert store.of_chat("chat-1").next == real
    with lin.acting_for(holder("thread", "chat-2")):  # and in the call that gives the mode
        said = call(begin="Tutorial", mode="make", next="Should the tutorial just build the house, or explain each tool first?")
        assert NEXT_NOT_KEPT not in said and store.of_chat("chat-2").next.startswith("Should the tutorial")


def test_a_begin_refused_once_is_taken_the_second_time(kit):
    # Code review, 2027-01-01: both values are optional in the schema, and a model that repeats its call,
    # or whose empty values are dropped on the way, was refused for ever.
    from aura.tools.journey import BEGIN_WITH_DECIDED

    store, flags, call = kit
    with lin.acting_for(CHAT):
        assert call.bare(begin="Garden birds") == BEGIN_WITH_DECIDED
        flags.messages += (ToolMessage(BEGIN_WITH_DECIDED, tool_call_id="1"),)  # as the graph keeps the answer
        assert call.bare(begin="Garden birds").startswith("Kept for the project 'Garden birds'")
    made = store.of_chat("chat-1")
    assert made.decided == [] and made.next == ""


def test_a_project_that_has_a_mode_is_never_told_to_ask_for_it(kit):
    # Code review, 2027-01-01: picked up in a new chat, or after the question was summarised away.
    from aura.tools.journey import MODE_NOT_YET

    store, flags, call = kit
    with lin.acting_for(CHAT):
        call(begin="Garden birds", mode="make")
    flags.messages = (HumanMessage("Let's carry on with Garden birds"),)  # nothing here answers anything
    with lin.acting_for(holder("thread", "chat-2")):
        said = call(project="Garden birds", mode="make")
        assert MODE_NOT_YET not in said and "Mode: make" in said
        assert MODE_NOT_YET not in call(mode="learn") and store.named("Garden birds").mode == "learn"
    with lin.acting_for(holder("thread", "chat-3")):  # a new project in such a chat is still checked
        assert MODE_NOT_YET in call(begin="Dungeon", mode="make")


def test_a_name_that_is_taken_is_answered_before_the_decisions_are_asked_for(kit):
    from aura.tools.journey import BEGIN_WITH_DECIDED

    _, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Dungeon")
        assert "already has a project" in call.bare(begin="Another")  # the refusal that matters comes first
    with lin.acting_for(holder("thread", "chat-2")):
        assert "There is already a project called" in call.bare(begin="Dungeon")
        assert call.bare(begin="Dungeon two", project="Dungeon two") == BEGIN_WITH_DECIDED  # the double name is a begin


def test_a_call_that_gives_them_is_asked_for_nothing_more(kit):
    from aura.tools.journey import NOTHING_DECIDED, NOTHING_WAITING

    _, _, call = kit
    with lin.acting_for(CHAT):
        said = call(begin="Garden birds", mode="make", decided=["It notes the bird, the date and the weather"],
                    next="A plain list, or a table?")
        assert NOTHING_DECIDED not in said and NOTHING_WAITING not in said
        # Later calls: a call that says no decision is waiting (next="") is taken at its word.
        assert NOTHING_DECIDED not in call(next="") and NOTHING_WAITING not in call(next="")
        said = call(decided=["Sorted by date"])  # a decision added, `next` not given, none waiting
        assert NOTHING_WAITING in said and NOTHING_DECIDED not in said


def test_what_the_record_lacks_is_said_once_and_not_to_the_call_that_answers_it(kit):
    # Code review, 2027-01-01: said at every call, a model with nothing to add was told to call again
    # for ever, or made a decision up to be let go.
    from aura.tools.journey import NOTHING_DECIDED, NOTHING_WAITING

    _, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Garden birds")
        for said in (call(), call(decided=[]), call(mode="make"), call(works=[{"text": "A first page"}])):
            assert said.startswith("Kept") and NOTHING_DECIDED not in said and NOTHING_WAITING not in said
        assert "If they have decided nothing yet, go on." in NOTHING_DECIDED
    with lin.acting_for(holder("thread", "chat-2")):  # picked up elsewhere, still empty: said once there
        assert NOTHING_DECIDED in call(project="Garden birds")
        assert NOTHING_DECIDED not in call() and NOTHING_DECIDED not in call(project="Garden birds", decided=[])


def test_a_refusal_and_a_project_that_cant_be_shown_carry_no_such_line(kit):
    from aura.tools.journey import NOTHING_DECIDED, NOTHING_WAITING, journey_text

    store, _, call = kit
    with lin.acting_for(CHAT):
        for said in (call(decided=["Five rooms"]), call(begin="A", project="B"), call(mode="teach")):
            assert NOTHING_DECIDED not in said and NOTHING_WAITING not in said and not said.startswith("Kept")
        call(begin="Dungeon")
    hidden = journey_text(store.of_chat("chat-1"), None)
    assert hidden == "Kept. This project can't be shown here."


def test_every_kept_answer_begins_with_kept_and_no_refusal_does(kit):
    # The guidance tells the model to say the record is kept only when the answer begins with "Kept".
    _, _, call = kit
    with lin.acting_for(CHAT):
        kept = [call(begin="Dungeon"), call(mode="learn"), call(decided=["Five rooms"]), call(next="Which way up?"),
                call(rename="The dungeon"), call(take_back=[1])]
        refused = [call(begin="Other"), call(project="Nothing by this name"), call(replace={"9": "x"}), call(mode="x")]
    assert all(said.startswith("Kept") for said in kept), kept
    assert not any(said.startswith("Kept") for said in refused), refused


def test_the_tools_own_description_shows_one_whole_call_and_stays_bounded(tmp_path):
    (tool,) = journey_tools(CreationStore(StateStore(tmp_path / "s.sqlite"), AuditLog(tmp_path / "a.jsonl")),
                            tmp_path, None, lambda messages: False, lambda: False)
    text = " ".join(tool.description.split())
    assert 'keep_journey(begin="Garden birds", decided=[' in text and 'next="' in text
    # Code review, 2027-01-01: an example that sets the mode in the call that begins a project teaches a
    # small model to answer the first question for the user. The mode is shown in a later call.
    first = text[text.index("keep_journey(begin="):text.index("A later one")]
    assert "mode" not in first and 'keep_journey(mode="make", decided=[' in text
    assert "`begin` always comes with `decided` and `next`" in text
    assert "Never the make-or-learn question" in text and "that the record doesn't hold yet" in text
    assert 'begins with "Kept"' in text
    assert "only once they have said which" in text  # the mode is never set before they answer
    assert len(tool.description) < 2300, len(tool.description)  # it was 1,400 before the examples


# ── The mode is the user's answer, never the model's guess (2027-01-01) ───────────────────────


def test_a_mode_is_not_kept_before_the_user_could_have_answered(kit):
    # The real turn of 2027-01-01: "I'd like to make a small game…" and the call gave mode="make".
    from aura.tools.journey import MODE_NOT_YET

    store, flags, call = kit
    flags.messages = (HumanMessage('I\'d like to make a small game for rainy days. Call it "Rainy day treasure".'),)
    with lin.acting_for(CHAT):
        said = call(begin="Rainy day treasure", mode="make", decided=["A treasure hunt around the house"])
        game = store.of_chat("chat-1")
        assert said.startswith("Kept") and MODE_NOT_YET in said and "Mode: not chosen yet" in said
        assert game.mode is None and [e.text for e in game.decided] == ["A treasure hunt around the house"]  # the rest is kept
        # Aura asks, they answer in words that name neither mode: it is an answer all the same.
        flags.messages += (AIMessage("Would you like to just make it, or learn how it is made as we go?"),
                           HumanMessage("The first one."))
        said = call(mode="make")
        assert MODE_NOT_YET not in said and store.of_chat("chat-1").mode == "make"


def test_what_counts_as_a_chance_to_answer():
    from aura.goal_chain import AUTOMATIC
    from aura.tools.journey import could_have_answered as could

    for text in ("I just want it made, I don't need to learn how.", "Teach me as we go", "Just make it.",
                 "Build it for me please", "I'd like to learn as we go"):
        assert could([HumanMessage(text)]), text
    for text in ("I'd like to make a small game", "Let's write a book about the farm", "They are 6 and 9",
                 "I'd like to make a game that teaches my kids fractions", "An app that explains the tides",
                 "I learned to knit and want a pattern book",  # about the thing, not the way of working
                 # Aura on packet 42, finding 2: each of these read as an answer, and a guessed mode was kept.
                 "I just want a small game for my kids", "I'd like to make a game for learning how to tell time",
                 "An app that helps with the lessons my daughter takes", "A quiz app, I want to learn Spanish",
                 "I want to learn how to knit, so a pattern book", "Show me how much I spent each month",
                 "A quiz for students who want lessons on grammar", "My son needs lessons in chess",
                 # Aura's re-check of packet 42: the same kind of first message still counted. Each entry now
                 # carries its object or its "as we go". Put "just make" back and the first of these fails.
                 "I'd like to just make a small game for my kids", "Can you just write a bedtime story for my son",
                 "Just create a packing list app", "A game to teach me Spanish verbs",
                 "Show me how to budget, an app for it", "Walk me through planning a garden app",
                 "Can you explain how tides work and build a tide app?", "A chess app with no lessons",
                 "I want to learn how this app idea could work",
                 # Aura's third look: the speaker isn't the user, or "made" has no "it". Put any of the three
                 # entries back as it was and one of these fails.
                 "I'd like a quilt pattern made for me", "I want a website made for me and my band",
                 "A piano app for kids who don't want lessons", "A game for kids who don't want any lessons",
                 "A language app, my kids don't need the lessons to be long",
                 "An app where you learn as you go, like Duolingo", "A cooking game where players learn along the way"):
        assert not could([HumanMessage(text)]), text
    for text in ("Walk me through it", "I don't need the lessons", "Show me how as we go", "Skip the lessons",
                 "I'd like to learn how it's made", "Just make it with me, I don't need the lessons",
                 "Let's make a game, I want to learn it as we go", "I want to learn how to build one",
                 "Explain it as we go", "Teach me how it's built",
                 "I'd like to learn along the way", "Don't need the lessons", "I want it made for me",
                 "Teach me along the way", "Just make it, please.", "Learn as we go, please.",
                 "I'd like to learn as we go, not just make it.", "I just want it made, I don't need to learn how.",
                 "Just make it for me, please. It has twelve animal cards."):
        assert could([HumanMessage(text)]), text
    # A miss the list accepts, to keep "A chess app with no lessons" out: the mode is dropped and she asks.
    assert not could([HumanMessage("Make me a crossword, no lessons please")])
    # A reply that only mentions learning asked nothing.
    assert not could([AIMessage("If you'd like to learn more about tenancy law, ask."), HumanMessage("Thanks")])
    asked = AIMessage("Just make it, or learn as we go?")
    assert could([HumanMessage("A game"), asked, HumanMessage("the second")])
    assert not could([HumanMessage("A game"), asked])  # asked, and nobody has written since
    assert not could([asked, HumanMessage(AUTOMATIC + "continue the goal")])  # the server's own request answers nothing
    assert not could([HumanMessage("Yes.\n\n[I chose learn as we go]")])  # nor the tail a card's choice appends
    summary = HumanMessage("They want to learn.", additional_kwargs={"lc_source": "summarization"})
    assert not could([summary]) and not could([])


def test_the_description_and_the_refusal_say_when_a_mode_may_be_given():
    from aura.tools.journey import MODE_NOT_YET

    assert "Ask them that in your reply" in MODE_NOT_YET and "only after they answer" in MODE_NOT_YET


def test_a_sentence_the_model_server_cut_at_its_commas_is_one_decision_again(kit):
    # The real turn of 2027-01-01, as it arrived.
    from aura.tools.journey import rejoined

    cut = ['"The app tracks which houseplants have been watered', 'showing the last water date and alerting for overdue plants."']
    whole = "The app tracks which houseplants have been watered, showing the last water date and alerting for overdue plants."
    assert rejoined(cut) == [whole]
    assert rejoined(["Five rooms", '"Seen from above', "in pixels", 'like the old games"', "No timer"]) == [
        "Five rooms", "Seen from above, in pixels, like the old games", "No timer"]
    # Left as they came: whole sentences, a sentence quoted whole, a quote that never closes, nothing.
    for given in (["Five rooms", "Seen from above"], ['"Five rooms"'], ['"Five rooms', "Seen from above"], [], None,
                  # Code review, 2027-01-01: entries that open and close their own quotes are never a run.
                  ['"Rainy day" is the title', "Five rooms", 'The hero is called "Bo"']):
        assert rejoined(given) == given
    store, _, call = kit
    with lin.acting_for(CHAT):
        call(begin="Water log", decided=cut)
    assert [e.text for e in store.of_chat("chat-1").decided] == [whole]


def test_no_text_tells_the_local_model_to_call_the_tool_before_it_replies(tmp_path):
    # The real turns of 2027-01-01: with "call keep_journey before you reply" in the guidance, a turn that
    # also carried "Begin your answer with a Synthesis block" (concepts.FORMAT) got four empty replies
    # from gemma-4-12B on oMLX, three times of three; without the phrase it answered. Two things asked
    # for first is what concepts.py records of 2026-12-22 as well.
    from aura import persona

    (tool,) = journey_tools(CreationStore(StateStore(tmp_path / "s.sqlite"), AuditLog(tmp_path / "a.jsonl")),
                            tmp_path, None, lambda messages: False, lambda: False)
    for text in (persona.CREATION_GUIDANCE, persona.KEEP_AS_YOU_GO, tool.description):
        flat = " ".join(text.split()).lower()
        assert "before you reply" not in flat and "before you answer" not in flat and "first call" not in flat
