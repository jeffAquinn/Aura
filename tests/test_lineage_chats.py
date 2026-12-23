"""Security T4e: saved chats follow the holds (docs/security-containment-plan.md, Aura's rulings of
2026-12-22). Synthetic data only."""

from __future__ import annotations

import pytest
from test_lineage import TOKEN, USER, chat, flag, run_turn

from aura.middleware import HELD_CONTEXT


def old_chat(vault, chat_id: str, title: str, text: str, archived: bool = True):
    """A chat file as it was saved before the lineage records existed."""
    folder = vault.root / "Chats"
    folder.mkdir(exist_ok=True)
    flag_line = "archived: true\n" if archived else ""
    path = folder / f"2026-11-01 0900 {title}.md"
    path.write_text(f"---\naura-chat: {chat_id}\ntitle: {title}\ncreated: 2026-11-01T09:00:00\nupdated: 2026-11-01T09:05:00\n"
                    f"{flag_line}---\n\n# {title}\n\n<!-- aura:you -->\n**You**\n\n{title}\n\n<!-- aura:aura -->\n**Aura**\n\n{text}\n")
    return path


@pytest.fixture
def chats(settings):
    """A server on an Aura whose first conversation reads report.md and is saved as an archived chat."""
    from conftest import make_aura
    from fastapi.testclient import TestClient
    from langchain_core.messages import AIMessage

    from aura.chats import ChatArchive, guard_for
    from aura.server import create_app
    aura, model = make_aura(settings, AIMessage("", tool_calls=[
        {"name": "read_file", "args": {"path": "report.md"}, "id": "call_r", "type": "tool_call"}]),
        AIMessage("The zq3figures are up."))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("zq3figures: up\n")
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    run_turn(aura, "What does the report say about zq3figures?")
    first = client.get("/v1/chats", headers=USER).json()["current"]  # saves the open chat
    archive = ChatArchive(vault.root, guard=guard_for(aura.toolbox))
    archive.set_archived(first, True)
    old_chat(vault, "old-1", "Old budget talk", "The zq3figures were lower then.")
    return client, aura, model, archive, first


def titles(client) -> dict[str, dict]:
    return {chat["id"]: chat for chat in client.get("/v1/chats", headers=USER).json()["chats"]}


def test_the_chat_list_hides_the_title_of_a_chat_on_hold(chats, settings):
    client, aura, _, _, first = chats
    aura.new_conversation()
    aura.toolbox.state.set_meta("chat:mac", aura.thread_id)
    before = titles(client)
    assert "zq3figures" in before[first]["title"] and before["old-1"]["title"] == "Old budget talk"
    case = flag(settings, aura, "report.md")
    listed = titles(client)
    assert listed[first]["title"].startswith("Chat on hold") and "zq3figures" not in str(listed[first])
    assert listed[first]["file"] == "" and listed[first]["held"] is True  # the file's name holds the title too
    assert listed["old-1"]["title"] == "Old budget talk"  # unknown history: the user still sees their own old chat
    from aura.audit import acting_as
    from aura.holds import OwnerCases
    with acting_as("user"):
        OwnerCases(settings.data_dir, aura.toolbox.vault.root).release(case)
    assert "zq3figures" in titles(client)[first]["title"]


def test_search_of_archived_chats_leaves_out_what_is_held_and_says_nothing_of_it(chats, settings):
    _, aura, _, archive, first = chats
    aura.new_conversation()
    found = archive.search_archived("zq3figures")
    assert f"id={first}" in found and "id=old-1" in found  # no hold: both are searched
    (aura.toolbox.vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")  # any hold: a chat with no record is uncertain for reuse
    found = archive.search_archived("zq3figures")
    assert f"id={first}" in found and "old-1" not in found and "Old budget" not in found
    flag(settings, aura, "report.md")
    found = archive.search_archived("zq3figures")
    assert found == "No archived chat matched 'zq3figures'."  # no count of what was left out
    assert "hidden" not in found and "hold" not in found


def test_an_affected_chat_is_shown_to_the_user_and_a_held_chat_file_to_nobody(chats, settings):
    client, aura, model, _, first = chats
    aura.new_conversation()
    aura.toolbox.state.set_meta("chat:mac", aura.thread_id)
    flag(settings, aura, "report.md")
    shown = client.get(f"/v1/chats/{first}/messages", headers=USER)
    assert shown.status_code == 200 and "zq3figures" in shown.text  # the user's own local view
    path = old_chat(aura.toolbox.vault, "old-2", "Old plan", "PRIVATE-" + "CHAT-TEXT here.")
    flag(settings, aura, f"Chats/{path.name}")  # the chat's own file is held
    refused = client.get("/v1/chats/old-2/messages", headers=USER)
    assert refused.status_code == 403 and "PRIVATE-" + "CHAT-TEXT" not in refused.text and "unavailable" in refused.text
    assert titles(client)["old-2"]["title"].startswith("Chat on hold")
    asked = len(model.calls)
    opened = client.post("/v1/chats/open", json={"id": "old-2"}, headers=USER)
    assert opened.status_code == 403 and "PRIVATE-" + "CHAT-TEXT" not in opened.text
    assert len(model.calls) == asked


def test_a_saved_chats_file_is_a_descendant_of_what_its_conversation_read(chats, settings):
    from aura.tools.vault import VaultError
    client, aura, _, _, first = chats
    vault = aura.toolbox.vault
    name = next(chat["file"] for chat in client.get("/v1/chats", headers=USER).json()["chats"] if chat["id"] == first)
    aura.new_conversation()
    assert "zq3figures" in vault.read(name)  # no hold: the user reads their own saved chat
    flag(settings, aura, "report.md")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(name)  # written from held content: held like it, for read_file and search alike


def test_settling_a_held_conversation_gives_nothing_to_a_model_and_runs_no_tool(settings):
    # Aura's review 4: _settle loads the held thread's state as housekeeping. Nothing of it may go on.
    aura, model = chat(settings, ("read_file", {"path": "report.md"}),
                       ("write_file", {"path": "summary.md", "content": "the figures\n"}))
    vault = aura.toolbox.vault
    (vault.root / "report.md").write_text("figures\n")
    events = list(aura.stream("Summarise the report into summary.md."))
    while events and getattr(events[-1], "actions", None) and events[-1].actions[0].tool != "write_file":
        events = list(aura.resume([True] * len(events[-1].actions)))
    flag(settings, aura, "report.md")
    asked = len(model.calls)
    aura._settle("The conversation is on hold; nothing was carried out.")
    assert len(model.calls) == asked and not (vault.root / "summary.md").exists()
    said = "".join(getattr(e, "text", "") for e in aura.stream("And now?"))
    assert HELD_CONTEXT in said and len(model.calls) == asked and not (vault.root / "summary.md").exists()


# ── code review of T4e, 2026-12-22 ──────────────────────────────────────────────────────────


@pytest.fixture
def plain(settings):
    """As `chats`, but the first chat is left as its conversation last saved it: not archived."""
    from conftest import make_aura
    from fastapi.testclient import TestClient
    from langchain_core.messages import AIMessage

    from aura.server import create_app
    aura, model = make_aura(settings, AIMessage("", tool_calls=[
        {"name": "read_file", "args": {"path": "report.md"}, "id": "call_r", "type": "tool_call"}]),
        AIMessage("The zq3figures are up."))
    (aura.toolbox.vault.root / "report.md").write_text("zq3figures: up\n")
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    run_turn(aura, "What does the report say about zq3figures?")
    first = client.get("/v1/chats", headers=USER).json()["current"]
    aura.new_conversation()
    aura.toolbox.state.set_meta("chat:mac", aura.thread_id)
    return client, aura, model, first


def test_the_user_still_sees_an_affected_chat_exactly_as_it_was_last_saved(plain, settings):
    # The chat's file is itself a descendant by its bytes. That must not read as "the owner flagged it".
    client, aura, model, first = plain
    flag(settings, aura, "report.md")
    shown = client.get(f"/v1/chats/{first}/messages", headers=USER)
    assert shown.status_code == 200 and "zq3figures" in shown.text
    asked = len(model.calls)
    opened = client.post("/v1/chats/open", json={"id": first}, headers=USER)
    assert opened.status_code == 200 and "zq3figures" in opened.text  # shown to the user by the app
    said = "".join(getattr(e, "text", "") for e in run_turn(aura, "Go on."))
    assert HELD_CONTEXT in said and len(model.calls) == asked  # and not loaded for a model


def test_archiving_an_affected_chat_doesnt_take_its_file_out_of_the_hold(plain, settings):
    from aura.tools.vault import VaultError
    client, aura, _, first = plain
    vault = aura.toolbox.vault
    name = next(c["file"] for c in client.get("/v1/chats", headers=USER).json()["chats"] if c["id"] == first)
    assert client.post("/v1/chats/archive", json={"id": first, "archived": True}, headers=USER).status_code == 200
    flag(settings, aura, "report.md")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read(name)  # rewritten by the archive, still the chat's file
    assert vault.search("zq3figures", folder="Chats").startswith("No file")
    assert name.split("/")[1] not in vault.list("Chats")  # its name repeats its title


def test_a_chat_whose_own_file_is_held_is_neither_rewritten_nor_deleted(plain, settings):
    client, aura, _, _ = plain
    path = old_chat(aura.toolbox.vault, "old-3", "Old held chat", "PRIVATE-" + "TEXT.", archived=False)
    before = path.read_bytes()
    flag(settings, aura, f"Chats/{path.name}")
    for route, body in (("archive", {"id": "old-3", "archived": True}), ("delete", {"id": "old-3"})):
        reply = client.post(f"/v1/chats/{route}", json=body, headers=USER)
        assert reply.status_code == 403 and "PRIVATE-" + "TEXT" not in reply.text, route
    assert path.read_bytes() == before  # the original is left exactly as it is


def test_an_affected_chat_can_be_deleted_by_the_user(plain, settings):
    client, aura, _, first = plain
    flag(settings, aura, "report.md")
    assert client.post("/v1/chats/delete", json={"id": first}, headers=USER).status_code == 200
    assert first not in titles(client)


def test_a_reopened_chat_saved_without_its_link_is_left_out_of_search(chats, settings):
    # The note that a save lost its link is what marks it: its first conversation's link says "known".
    _, aura, _, archive, first = chats
    aura.new_conversation()
    assert f"id={first}" in archive.search_archived("zq3figures")
    aura.toolbox.state.put_record(aura.CHAT_UNLINKED, first, "unlinked", {})
    (aura.toolbox.vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")  # any hold
    assert archive.search_archived("zq3figures") == "No archived chat matched 'zq3figures'."


def test_a_title_with_a_backslash_can_be_archived(chats):
    _, aura, _, archive, _ = chats
    old_chat(aura.toolbox.vault, "old-4", "Path C-colon", "text", archived=False)
    path = next((aura.toolbox.vault.root / "Chats").glob("*Path C-colon.md"))
    path.write_text(path.read_text().replace("title: Path C-colon", "title: C:\\temp\\1"))
    assert archive.set_archived("old-4", True)
    assert "title: C:\\temp\\1" in path.read_text() and "archived: true" in path.read_text()


# ── Aura's architect review 5 (2026-12-23) ──────────────────────────────────────────────────


def test_a_flagged_chats_file_is_not_rewritten_by_a_save(plain, settings):
    # T4e finding 1: every turn, a switch of chats and the delete route save the open chat.
    import hashlib

    from aura.chats import ChatArchive, guard_for
    client, aura, _, _ = plain
    list(aura.stream("A first message in the new chat."))
    current = client.get("/v1/chats", headers=USER).json()["current"]  # saved
    archive = ChatArchive(aura.toolbox.vault.root, guard=guard_for(aura.toolbox))
    path = archive._find(current)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    same_file = (path.stat().st_ino, path.stat().st_mtime_ns)  # a rewrite replaces the file: a new inode
    flag(settings, aura, f"Chats/{path.name}")
    from aura.chats import ChatOnHold
    with pytest.raises(ChatOnHold):
        archive.save(current, [{"role": "user", "text": "Something else entirely."}])
    list(aura.stream("Another message."))  # the conversation wrote a file that is now flagged: it is on hold
    client.get("/v1/chats", headers=USER)  # saves the open chat
    assert client.post("/v1/conversation/new", json={}, headers=USER).status_code in (200, 204)  # leaving it still works
    assert client.post("/v1/chats/delete", json={"id": current}, headers=USER).status_code == 403
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before  # left exactly as it is
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == same_file  # not even rewritten with the same bytes


def test_a_chat_rewritten_every_turn_keeps_its_first_creation_time_for_the_line(chats, settings):
    # Decision 6, finding 3: a note made from a chat last week must fall inside the line of a hold on the chat.
    import os
    import time

    from aura.tools.vault import VaultError
    _, aura, _, archive, _ = chats
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    messages = [{"role": "user", "text": "What about the budget?"}, {"role": "aura", "text": "It is tight."}]
    path = archive.save("chat-week", messages)
    then = time.time() - 6000
    os.utime(path, (then, then))  # first saved 100 minutes ago
    note = vault.root / "from-the-chat.md"
    note.write_text("a note made from that chat\n")
    os.utime(note, (time.time() - 3000, time.time() - 3000))  # 50 minutes ago
    archive.save("chat-week", [*messages, {"role": "user", "text": "And now?"}])  # rewritten today
    assert abs(os.stat(path).st_birthtime - then) < 2
    flag(settings, aura, f"Chats/{path.name}")
    records.uncertain_marker.write_text("lost\n")
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("from-the-chat.md")


def test_while_records_are_uncertain_the_user_still_sees_and_deletes_their_own_recent_chat(plain, settings):
    # The window says a file may have come from held content, never that the owner flagged it.
    client, aura, _, first = plain
    (aura.toolbox.vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")
    aura.toolbox.lineage.uncertain_marker.write_text("lost\n")
    shown = client.get(f"/v1/chats/{first}/messages", headers=USER)
    assert shown.status_code == 200 and "zq3figures" in shown.text
    assert titles(client)[first]["title"].startswith("Chat on hold")  # uncertain: its title is hidden
    assert client.post("/v1/chats/delete", json={"id": first}, headers=USER).status_code == 200


def test_a_chat_is_not_counted_as_saved_while_the_holds_cant_be_read(plain, settings):
    # Aura's review 6: with the holds unreadable every file counts as held, and "nothing to save" would
    # let New Chat drop a conversation that was never written down. The user is told instead.
    client, aura, _, _ = plain
    list(aura.stream("A first message in the new chat."))
    current = client.get("/v1/chats", headers=USER).json()["current"]  # saved
    (aura.toolbox.vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")
    aura.toolbox.vault.holds.path.write_bytes(b"{}")  # the holds can't be read
    assert aura.toolbox.vault.policy().unavailable
    answer = client.post("/v1/conversation/new", json={}, headers=USER)
    assert answer.status_code == 500 and "holds can't be read" in answer.text and "disk" not in answer.text
    assert aura.thread_id and client.get("/v1/conversation", headers=USER).json()["messages"]  # still open, nothing dropped
    assert current


def test_a_chat_whose_file_cant_be_read_is_a_failed_save_not_a_held_chat(plain, settings, monkeypatch):
    # Code review, 2026-12-23: with any hold active, an unreadable chat file counted as held, so the
    # save was "nothing to save" and New Chat dropped the turns.
    from pathlib import Path

    from aura.chats import ChatArchive, guard_for
    client, aura, _, _ = plain
    list(aura.stream("A first message in the new chat."))
    current = client.get("/v1/chats", headers=USER).json()["current"]  # saved
    (aura.toolbox.vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")
    archive = ChatArchive(aura.toolbox.vault.root, guard=guard_for(aura.toolbox))
    path = archive._find(current)
    real = Path.read_bytes

    def unreadable(self):
        if self == path:
            raise PermissionError("no")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", unreadable)
    with pytest.raises(OSError):
        archive.save(current, [{"role": "user", "text": "Something else entirely."}])
    assert client.post("/v1/conversation/new", json={}, headers=USER).status_code == 500  # still in the chat
