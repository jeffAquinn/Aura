"""Stage J, ticket J1: a record for each thing the user is making (src/aura/creations.py; the design
is journey-view-design.md, revision 5, reviewed by Aura on 2026-12-31). Synthetic data only."""

from __future__ import annotations

import threading

import pytest
from test_lineage import app, owner, sha  # noqa: F401

from aura import creations as cr
from aura import lineage as lin
from aura.audit import AuditLog
from aura.creations import CreationError, CreationHeld, CreationStore, Keep
from aura.lineage import holder
from aura.state import StateStore


@pytest.fixture
def store(tmp_path):
    return CreationStore(StateStore(tmp_path / "state.sqlite"), AuditLog(tmp_path / "audit.jsonl"))


def rows(store, event):
    import json

    return [row for row in map(json.loads, store.audit.path.read_text().splitlines()) if row["event"] == event]


def test_a_creation_keeps_its_name_mode_decisions_and_next_across_reads(store):
    book = store.begin("The farm book", Keep(mode="learn", chat="chat-1", decided=("It is for ages 8 to 12",)))
    store.keep(book.id, Keep(decided=("Ten chapters, one memory each",), next="Write in the file, or tell me in chat?"))
    again = CreationStore(store.state, store.audit).get(book.id)
    assert (again.name, again.mode, again.state) == ("The farm book", "learn", cr.ACTIVE)
    assert [e.text for e in again.decided] == ["It is for ages 8 to 12", "Ten chapters, one memory each"]
    assert again.next == "Write in the file, or tell me in chat?" and again.chats == ["chat-1"]
    assert store.of_chat("chat-1").id == book.id and store.of_chat("chat-2") is None
    assert store.named("the FARM book").id == book.id


def test_a_changed_decision_replaces_the_old_one_and_the_old_one_is_kept_on_file(store):
    # The user's ruling, 2026-12-31.
    game = store.begin("Dungeon", Keep(decided=("Seen from above, in the Terminal", "Five rooms")))
    game = store.keep(game.id, Keep(replace={1: "A small window with pictures"}))
    assert [e.text for e in game.decided] == ["A small window with pictures", "Five rooms"]
    assert [w["text"] for w in game.decided[0].was] == ["Seen from above, in the Terminal"]
    game = store.keep(game.id, Keep(take_back=(2,)))
    assert [e.text for e in game.decided] == ["A small window with pictures"]
    assert [e.text for e in game.taken_back] == ["Five rooms"]  # on file, not shown
    view = store.view(game.id)
    assert [d["text"] for d in view["decided"]] == ["A small window with pictures"] and view["decided"][0]["changed"]
    assert "Five rooms" not in str(view)


def test_a_41st_entry_is_refused_and_nothing_is_dropped_or_written(store):
    game = store.begin("Dungeon", Keep(decided=tuple(f"Decision {n}" for n in range(1, cr.MAX_ENTRIES + 1))))
    before = store.state.record(cr.KIND, game.id)
    with pytest.raises(CreationError, match="Replace or take back"):
        store.keep(game.id, Keep(decided=("One more",), next="This must not be saved either"))
    assert store.state.record(cr.KIND, game.id) == before
    game = store.keep(game.id, Keep(take_back=(1,), decided=("One more",)))  # room is made in the same change
    assert len(game.decided) == cr.MAX_ENTRIES and game.decided[-1].text == "One more"


def test_a_decision_keeps_its_number_when_another_is_taken_back(store):
    # Code review, 2026-12-31: with numbers by position, a take-back renumbered everything after it, and
    # the next "replace 5" changed what had been number 6.
    game = store.begin("Dungeon", Keep(decided=tuple(f"Decision {n}" for n in range(1, 7))))
    store.keep(game.id, Keep(take_back=(2,)))
    game = store.keep(game.id, Keep(replace={5: "The fifth, reworded"}, decided=("A seventh",)))
    assert [(e.number, e.text) for e in game.decided] == [
        (1, "Decision 1"), (3, "Decision 3"), (4, "Decision 4"), (5, "The fifth, reworded"), (6, "Decision 6"), (7, "A seventh")]
    with pytest.raises(CreationError, match="no decision number 2 in this project now"):
        store.keep(game.id, Keep(replace={2: "gone already"}))
    assert [d["number"] for d in store.view(game.id)["decided"]] == [1, 3, 4, 5, 6, 7]
    assert [n for n, _ in store.for_prompt(game.id, cloud=True)["decided"]] == [1, 3, 4, 5, 6, 7]


def test_a_decision_said_again_in_the_same_words_is_kept_once(store):
    game = store.begin("Dungeon", Keep(decided=("Five rooms", "five ROOMS", "Seen from above")))
    game = store.keep(game.id, Keep(decided=("Seen from above", "A sword to find")))
    assert [(e.number, e.text) for e in game.decided] == [(1, "Five rooms"), (2, "Seen from above"), (3, "A sword to find")]
    full = store.begin("Full", Keep(decided=tuple(f"Decision {n}" for n in range(cr.MAX_ENTRIES))))
    store.keep(full.id, Keep(decided=("Decision 3",), next="still kept"))  # nothing new: not a 41st, and not refused
    assert store.get(full.id).next == "still kept" and len(store.get(full.id).decided) == cr.MAX_ENTRIES


def test_a_41st_thing_that_works_moves_the_oldest_onto_file(store):
    # Nothing a check showed is thrown away, and a shipped cycle is never refused for want of room.
    game = store.begin("Dungeon")
    for n in range(cr.MAX_WORKS + 2):
        game = store.keep(game.id, Keep(works=((f"Part {n} works", {"kind": cr.CHECK, "ref": f"c{n}"}),)))
    assert len(game.works) == cr.MAX_WORKS and game.works[0].text == "Part 2 works"
    assert [e.text for e in game.works_before] == ["Part 0 works", "Part 1 works"]
    assert store.view(game.id)["works_before"] == 2


@pytest.mark.parametrize("keep, words", [
    (Keep(replace={9: "x"}), "no decision number 9"),
    (Keep(replace={1: "   "}), "can't be replaced with nothing"),
    (Keep(take_back=(0,)), "no decision number 0"),
    (Keep(replace={1: "x"}, take_back=(1,)), "once in a change"),
    (Keep(mode="teach"), "make or learn"),
    (Keep(state="gone"), "active, set aside or done"),
    (Keep(name="  "), "needs a name"),
    (Keep(works=(("It runs", {"kind": "trust me"}),)), "passed check"),
])
def test_a_refused_change_writes_nothing(store, keep, words):
    game = store.begin("Dungeon", Keep(decided=("Five rooms",)))
    before = store.state.record(cr.KIND, game.id)
    keep.next = "This must not be saved"
    with pytest.raises(CreationError, match=words):
        store.keep(game.id, keep)
    assert store.state.record(cr.KIND, game.id) == before
    assert rows(store, "creation_kept") == []


def test_a_refused_switch_leaves_both_projects_as_they_were(store):
    # Code review, 2026-12-31: the conversation was taken off its old project before the new one's
    # change was tried, so a refusal left it in neither and set the old one aside.
    book = store.begin("The farm book", Keep(chat="chat-1"))
    game = store.begin("Dungeon", Keep(decided=tuple(f"Decision {n}" for n in range(cr.MAX_ENTRIES))))
    with pytest.raises(CreationError, match="Replace or take back"):
        store.keep(game.id, Keep(chat="chat-1", decided=("One too many",)), switch=True)
    assert store.of_chat("chat-1").id == book.id and store.get(book.id).state == cr.ACTIVE
    assert store.get(game.id).chats == []
    with pytest.raises(CreationError, match="needs a name"):
        store.begin("   ", Keep(chat="chat-1"), switch=True)
    assert store.of_chat("chat-1").id == book.id


def test_a_project_that_was_set_aside_is_active_again_once_it_is_picked_up(store):
    book = store.begin("The farm book", Keep(chat="chat-1"))
    store.forget_chat("chat-1")
    assert store.get(book.id).state == cr.SET_ASIDE and store.names() == []
    store.keep(store.named("the farm book").id, Keep(chat="chat-2", decided=("Ten chapters",)))
    assert store.get(book.id).state == cr.ACTIVE and store.names() == ["The farm book"]
    store.keep(book.id, Keep(state=cr.DONE, chat="chat-3"))  # a state that is named stands
    assert store.get(book.id).state == cr.DONE


def test_evidence_keeps_its_kind_a_short_masked_reference_and_a_digest_and_nothing_else(tmp_path):
    store = CreationStore(StateStore(tmp_path / "s.sqlite"), AuditLog(tmp_path / "a.jsonl"),
                          mask=lambda text: text.replace("hunter2", "[hidden]"))
    game = store.begin("Dungeon", Keep(works=(
        ("It runs", {"kind": cr.FILE, "ref": "config with hunter2 " + "x" * 900, "note": "y" * 100_000,
                     "digest": "a" * 64}),
        ("It also runs", {"kind": cr.SAID, "digest": "not a digest"}),
    )))
    first, second = (e.evidence for e in game.works)
    assert set(first) == {"kind", "ref", "digest"} and "hunter2" not in first["ref"] and len(first["ref"]) == cr.REF_CHARS
    assert second == {"kind": cr.SAID}
    assert len(str(store.state.record(cr.KIND, game.id))) < 5_000


def test_a_secret_broken_across_a_line_is_still_masked(tmp_path):
    store = CreationStore(StateStore(tmp_path / "s.sqlite"), AuditLog(tmp_path / "a.jsonl"),
                          mask=lambda text: text.replace("correct horse battery", "[hidden]"))
    game = store.begin("Dungeon", Keep(decided=("the phrase is correct horse\nbattery",)))
    assert game.decided[0].text == "the phrase is [hidden]"


def test_nothing_is_masked_while_the_store_is_locked(tmp_path):
    # The mask re-reads the Keychain: inside the transaction it would hold every other writer, a Stop
    # included, for as long as that takes (code review, 2026-12-31).
    state = StateStore(tmp_path / "s.sqlite")
    inside = []
    store = CreationStore(state, AuditLog(tmp_path / "a.jsonl"),
                          mask=lambda text: inside.append(state._db.in_transaction) or text)
    game = store.begin("Dungeon", Keep(decided=("Five rooms",)))
    store.keep(game.id, Keep(decided=("Seen from above",), replace={1: "Six rooms"}, next="What then?", name="Dungeon Crawl",
                             works=(("It runs", {"kind": cr.SAID, "ref": "a note"}),)))
    assert inside and not any(inside)


def test_a_name_or_next_that_stays_on_this_mac_keeps_its_mark_when_it_is_reworded(store):
    # Code review, 2026-12-31: a rename in a later turn that read nothing private cleared the mark, and
    # the new name, made by a model that had been shown the old one, went to a cloud engine.
    book = store.begin("About the clinic letter", Keep(next="Name the doctor?", local=True))
    book = store.keep(book.id, Keep(name="Clinic letter book", next="Name the nurse?"))
    assert book.name_local and book.next_local
    assert store.for_prompt(book.id, cloud=True)["name"] == "" and store.for_prompt(book.id, cloud=True)["next"] == ""
    assert "Clinic letter book" not in store.names() and book.has_local()
    book = store.keep(book.id, Keep(next=""))  # no decision waits: nothing is left to mark
    assert not book.next_local


def test_two_writers_at_once_lose_nothing_and_neither_is_refused(store):
    # Aura's point 4 on revision 1 and point 1 on revision 2: a whole-record write would let one
    # chat's entry erase the other's.
    game = store.begin("Dungeon")
    ready, errors = threading.Barrier(2), []

    def writer(who: str):
        try:
            ready.wait(5)
            for n in range(15):
                store.keep(game.id, Keep(decided=(f"{who} decided {n}",)))
        except Exception as error:  # noqa: BLE001 - any failure fails the test below
            errors.append(error)

    threads = [threading.Thread(target=writer, args=(who,)) for who in ("the chat", "the session")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert errors == []
    kept = [e.text for e in store.get(game.id).decided]
    assert len(kept) == 30 and {f"{who} decided {n}" for who in ("the chat", "the session") for n in range(15)} == set(kept)


def test_the_change_is_one_read_and_one_write_in_a_single_transaction(store):
    game = store.begin("Dungeon")
    seen = []

    def change(state, data):
        seen.append(store.state._db.in_transaction)
        return state, {**data, "next": "changed inside"}

    store.state.change_record(cr.KIND, game.id, change)
    assert seen == [True] and store.get(game.id).next == "changed inside"
    with pytest.raises(RuntimeError):
        store.state.change_record(cr.KIND, game.id, lambda state, data: (_ for _ in ()).throw(RuntimeError("no")))
    assert store.get(game.id).next == "changed inside" and not store.state._db.in_transaction
    with pytest.raises(KeyError):
        store.state.change_record(cr.KIND, "c-none", lambda state, data: (state, data))


def test_text_is_masked_flattened_and_cut(tmp_path):
    store = CreationStore(StateStore(tmp_path / "s.sqlite"), AuditLog(tmp_path / "a.jsonl"),
                          mask=lambda text: text.replace("hunter2", "[hidden]"))
    game = store.begin("The key is hunter2", Keep(decided=("line one\nline two  hunter2", "x" * 900), next="y" * 900))
    assert game.name == "The key is [hidden]"
    assert game.decided[0].text == "line one line two [hidden]"
    assert len(game.decided[1].text) == cr.ENTRY_CHARS == len(game.next)


def test_a_conversation_is_about_one_project_at_a_time(store):
    book, game = store.begin("The farm book", Keep(chat="chat-1")), store.begin("Dungeon")
    with pytest.raises(CreationError, match="already about the project 'The farm book'"):
        store.keep(game.id, Keep(chat="chat-1"))
    assert store.of_chat("chat-1").id == book.id
    store.keep(game.id, Keep(chat="chat-1"), switch=True)
    assert store.of_chat("chat-1").id == game.id and store.get(book.id).chats == []
    assert store.get(book.id).state == cr.SET_ASIDE  # nothing is about it any more: set aside, and kept
    with pytest.raises(CreationError, match="already about"):
        store.begin("A third", Keep(chat="chat-1"))


def test_the_refusal_never_names_a_project_whose_name_stays_on_this_mac(store):
    # The words go back to whoever asked, which may be a cloud engine that was never given the name.
    store.begin("About the clinic letter", Keep(chat="chat-1", local=True))
    game = store.begin("Dungeon")
    for attempt in (lambda: store.keep(game.id, Keep(chat="chat-1")), lambda: store.begin("Letter project", Keep(chat="chat-1"))):
        with pytest.raises(CreationError) as refused:
            attempt()
        assert str(refused.value) == cr.OTHER_PROJECT and "clinic" not in str(refused.value)


def test_a_deleted_chat_loses_its_link_and_the_entries_stay(store):
    book = store.begin("The farm book", Keep(chat="chat-1", decided=("For ages 8 to 12",)))
    store.keep(book.id, Keep(chat="chat-2"))
    store.forget_chat("chat-1")
    kept = store.get(book.id)
    assert kept.chats == ["chat-2"] and kept.state == cr.ACTIVE and [e.text for e in kept.decided] == ["For ages 8 to 12"]
    store.forget_chat("chat-2")
    assert store.get(book.id).state == cr.SET_ASIDE and store.get(book.id).decided


def test_what_stays_on_this_mac_never_goes_into_a_cloud_prompt(store):
    # Aura's ruling D. The test fails if the rule is taken out of for_prompt.
    book = store.begin("The farm book", Keep(mode="learn", decided=("For ages 8 to 12",)))
    store.keep(book.id, Keep(decided=("Grandpa's diagnosis is in chapter nine",), next="Name the doctor?", local=True))
    cloud, local = store.for_prompt(book.id, cloud=True), store.for_prompt(book.id, cloud=False)
    assert [text for _, text in cloud["decided"]] == ["For ages 8 to 12"] and cloud["next"] == ""
    assert [text for _, text in local["decided"]] == ["For ages 8 to 12", "Grandpa's diagnosis is in chapter nine"]
    assert local["next"] == "Name the doctor?"
    assert cloud["decided"][0][0] == 1 and local["decided"][1][0] == 2  # the numbers are the record's, in both
    assert store.get(book.id).has_local()
    assert cloud["name"] == "The farm book" and cloud["mode"] == "learn" and cloud["decided_total"] == 2
    assert [d["local"] for d in store.view(book.id)["decided"]] == [False, True]  # the panel is the user's: both


def test_a_new_chat_is_told_of_five_active_names_most_recent_first(store):
    made = [store.begin(f"Project {n}") for n in range(7)]
    store.keep(made[0].id, Keep(next="touched last"))
    store.keep(made[3].id, Keep(state=cr.DONE))
    private = store.begin("About the clinic letter", Keep(local=True))
    names = store.names()
    assert names[0] == "Project 0" and len(names) == cr.NAMES
    assert "Project 3" not in store.names(limit=20)
    # Aura's finding 2 on packet 39: a chat that is told a name takes no mark and no link, so a name that
    # stays on this Mac is told to no chat, on any engine. It can still be picked up by saying it.
    assert "About the clinic letter" not in store.names(limit=20)
    assert private.name_local and store.named("about the clinic letter").id == private.id


def test_the_audit_rows_hold_names_and_counts_and_never_the_text(store):
    book = store.begin("The farm book", Keep(decided=("A SECRET-MARK decision",)))
    store.keep(book.id, Keep(decided=("Another SECRET-MARK",), next="SECRET-MARK?", mode="make"))
    text = store.audit.path.read_text()
    assert "SECRET-MARK" not in text and "The farm book" not in text
    kept = rows(store, "creation_kept")[-1]
    assert kept["creation"] == book.id and kept["changed"] == ["mode", "decided", "next"]
    assert (kept["decided"], kept["works"], kept["local"]) == (2, 0, False)
    assert rows(store, "creation_begun")[0]["changed"] == ["name", "decided"]


def test_works_entries_carry_what_shows_them(store):
    game = store.begin("Dungeon")
    game = store.keep(game.id, Keep(works=(
        ("You can walk through five rooms", {"kind": cr.CHECK, "ref": "abc1234"}),
        ("The combat part is in", {"kind": cr.SHIPPED, "ref": "def5678"}),
        ("Chapter one is drafted", {"kind": cr.FILE, "ref": "Books/farm/ch1.md"}),
        ("The outline is done", {"kind": cr.SAID}),
    )))
    assert [(w["evidence"], w["ref"]) for w in store.view(game.id)["works"]] == [
        (cr.CHECK, "abc1234"), (cr.SHIPPED, "def5678"), (cr.FILE, "Books/farm/ch1.md"), (cr.SAID, "")]


# ── lineage and holds (Aura's ruling E, and holds in both directions) ─────────────────────────


def links_of(records) -> set[tuple[str, str]]:
    return {tuple(row) for row in records._db.execute("SELECT parent, child FROM links")}


def test_a_creation_is_linked_from_its_writers_and_into_its_readers(app):  # noqa: F811
    _, aura = app
    records, store = aura.toolbox.lineage, aura.toolbox.creations
    writer, reader = holder("thread", "t-writes"), holder("thread", "t-reads")
    for who in (writer, reader):
        records.begin(who)
    with lin.acting_for(writer):
        book = store.begin("The farm book", Keep(decided=("For ages 8 to 12",)))
    who = holder("creation", book.id)
    assert records.known(who) and (writer, who) in links_of(records)
    with lin.acting_for(reader):
        assert store.for_prompt(book.id, cloud=True)["decided"] == [(1, "For ages 8 to 12")]
    assert (who, reader) in links_of(records)  # a prompt that carries it has read from it


def test_a_hold_on_one_chat_keeps_the_creation_out_of_another_and_reaches_what_that_one_wrote(app, owner):  # noqa: F811
    # Aura's proving test for holds in both directions: chat A read a file and wrote an entry; chat B
    # was shown the creation and wrote afterwards. A hold on the file then reaches the creation, keeps
    # it out of chat B's prompt, and reaches chat B.
    _, aura = app
    vault, records, store = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.creations
    chat_a, chat_b = holder("thread", "t-chat-a"), holder("thread", "t-chat-b")
    for who in (chat_a, chat_b):
        records.begin(who)
    (vault.root / "letter.md").write_text("SOURCE-MARK\n")
    records.read(chat_a, vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(chat_a):
        book = store.begin("The farm book", Keep(decided=("The letter goes in chapter two",)))
    with lin.acting_for(chat_b):
        assert store.for_prompt(book.id, cloud=False) is not None  # before the hold chat B is shown it
    assert not store.held(book.id)

    owner.flag(vault.root / "letter.md")

    assert store.held(book.id)
    with lin.acting_for(chat_b):
        assert store.for_prompt(book.id, cloud=False) is None
        with pytest.raises(CreationHeld):
            store.keep(book.id, Keep(decided=("Something new",)))
    assert [e.text for e in store.get(book.id).decided] == ["The letter goes in chapter two"]
    assert store.view(book.id) == {"id": book.id, "held": True, "name": "", "mode": None, "state": cr.ACTIVE,
                                   "decided": [], "works": [], "works_before": 0, "next": ""}
    assert store.names() == []
    assert records.blocks(chat_b, vault.policy())  # what chat B wrote after reading it is reached too


def test_a_held_project_is_never_named_in_a_refusal(app, owner):  # noqa: F811
    _, aura = app
    vault, records, store = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.creations
    chat = holder("thread", "t-chat-a")
    records.begin(chat)
    (vault.root / "letter.md").write_text("SOURCE-MARK\n")
    records.read(chat, vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(chat):
        store.begin("The letter book", Keep(chat="chat-a"))
    game = store.begin("Dungeon")
    owner.flag(vault.root / "letter.md")
    with pytest.raises(CreationError) as refused:
        store.keep(game.id, Keep(chat="chat-a"))
    assert str(refused.value) == cr.OTHER_PROJECT


def test_a_refused_change_leaves_no_link_and_a_change_with_no_words_links_nobody(app):  # noqa: F811
    # Code review, 2026-12-31: the writer was linked into the project before the change was tried, so
    # a refusal, or a chat that only picked a project up, made that chat a source of it. A later hold
    # on anything the chat read then put the project on hold for everyone.
    _, aura = app
    records, store = aura.toolbox.lineage, aura.toolbox.creations
    writer, other = holder("thread", "t-writes"), holder("thread", "t-other")
    for who in (writer, other):
        records.begin(who)
    with lin.acting_for(writer):
        book = store.begin("The farm book", Keep(decided=("For ages 8 to 12",)))
    before = links_of(records)
    with lin.acting_for(other):
        with pytest.raises(CreationError, match="no decision number 9"):
            store.keep(book.id, Keep(replace={9: "x"}))
        with pytest.raises(CreationError, match="isn't on record"):
            store.keep("c-typo", Keep(decided=("x",)))
        store.keep(book.id, Keep(chat="chat-other", mode="learn"))  # picked up: none of its words go in
    assert links_of(records) == before
    with lin.acting_for(other):
        store.keep(book.id, Keep(decided=("Ten chapters",)))  # now they do
    assert links_of(records) == before | {(other, holder("creation", book.id))}


def test_what_a_conversation_wrote_before_it_read_something_held_stays_clear(app, owner):  # noqa: F811
    # Code review, 2026-12-31: being shown its own project linked the project back into its only
    # writer, so a hold on a file read later reached everything that conversation had written before.
    # Plans have the same exception (PlanStore.shown).
    _, aura = app
    vault, records, store = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.creations
    chat = holder("thread", "t-chat-a")
    records.begin(chat)
    (vault.root / "ch1.md").write_text("Chapter one\n")
    records.wrote(chat, vault.root / "ch1.md", sha(b"Chapter one\n"))
    with lin.acting_for(chat):
        book = store.begin("The farm book", Keep(decided=("For ages 8 to 12",)))
        assert store.for_prompt(book.id, cloud=False) is not None  # shown its own project
    assert (holder("creation", book.id), chat) not in links_of(records)
    (vault.root / "letter.md").write_text("SOURCE-MARK\n")
    records.read(chat, vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    owner.flag(vault.root / "letter.md")
    assert vault.read("ch1.md").startswith("Chapter one")  # written before the held read: still available


def test_whether_a_reader_is_the_only_writer_is_asked_each_time_and_never_remembered(app):  # noqa: F811
    # Code review, 2026-12-31: the answer was cached, and another process (the terminal's Aura, on the
    # same records) adding an entry never cleared it. The first chat was then shown that entry with no
    # link from the project, and a hold on what the other read missed what the first wrote next.
    _, aura = app
    records, store = aura.toolbox.lineage, aura.toolbox.creations
    first, other = holder("thread", "t-first"), holder("thread", "t-other")
    for who in (first, other):
        records.begin(who)
    with lin.acting_for(first):
        book = store.begin("The farm book", Keep(decided=("For ages 8 to 12",)))
        store.for_prompt(book.id, cloud=False)
    assert (holder("creation", book.id), first) not in links_of(records)
    records.passes(other, holder("creation", book.id))  # as another process's write records it, unseen by this store
    with lin.acting_for(first):
        store.for_prompt(book.id, cloud=False)
    assert (holder("creation", book.id), first) in links_of(records)
    assert not hasattr(store, "_own")


def test_a_creation_that_cant_be_recorded_is_not_saved(app, monkeypatch):  # noqa: F811
    _, aura = app
    records, store = aura.toolbox.lineage, aura.toolbox.creations
    thread = holder("thread", "t-writes")
    records.begin(thread)

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")

    monkeypatch.setattr(records, "begin", fails)
    with lin.acting_for(thread), pytest.raises(CreationError, match="couldn't be recorded"):
        store.begin("The farm book")
    assert store.all() == []
