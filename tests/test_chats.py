"""Saved chats (vault Chats/): kept after every turn, listed newest first, opened again to carry on."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from conftest import make_aura
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_model_routing import AUTH, TOKEN, NoopKeeper

from aura.chats import ChatArchive, title_of
from aura.developer import vault_tasks as vt
from aura.holds import EMPTY as EMPTY_HOLDS
from aura.server import create_app
from aura.tools.sandbox import RunResult, Sandbox


def test_a_chat_round_trips_through_a_readable_markdown_file(tmp_path):
    archive = ChatArchive(tmp_path, mask=lambda t: t.replace("sk-" + "secret", "[redacted]"))
    messages = [{"role": "user", "text": "Plan my week.\nThanks!"},
                {"role": "aura", "text": "## Monday\n- gym\n\n<!-- aura:you --> not a real marker"},
                {"role": "user", "text": "My key is sk-" + "secret"}]
    path = archive.save("c1", messages)
    text = path.read_text()
    assert path.parent.name == "Chats" and "Plan my week" in path.name
    assert text.startswith("---\naura-chat: c1\ntitle: Plan my week.\n") and "**You**" in text and "**Aura**" in text
    assert "[redacted]" in text and "sk-" + "secret" not in text
    loaded = archive.load("c1")
    assert [m["role"] for m in loaded] == ["user", "aura", "user"]
    assert loaded[0]["text"] == "Plan my week.\nThanks!" and loaded[1]["text"].startswith("## Monday\n- gym")
    assert "<!-- aura :you -->" in loaded[1]["text"]  # a message can't fake a marker


def test_saving_again_updates_the_same_file_and_the_list_is_newest_first(tmp_path):
    archive = ChatArchive(tmp_path)
    first = archive.save("a", [{"role": "user", "text": "First chat"}])
    archive.save("b", [{"role": "user", "text": "Second chat"}])
    again = archive.save("a", [{"role": "user", "text": "First chat"}, {"role": "aura", "text": "Reply"}])
    assert again == first and len(list((tmp_path / "Chats").glob("*.md"))) == 2
    assert [c["id"] for c in archive.list()] == ["a", "b"]
    assert archive.save("empty", [{"role": "aura", "text": "Hello"}]) is None  # nothing from the user: not saved
    assert archive.load("missing") is None


def test_titles_are_the_first_line_shortened():
    assert title_of([{"role": "user", "text": "  Hello   there\nmore"}]) == "Hello there"
    assert len(title_of([{"role": "user", "text": "x" * 200}])) == 60


def test_archiving_preserves_transcript_and_search_returns_role_labelled_evidence(tmp_path):
    archive = ChatArchive(tmp_path)
    archive.save("c1", [{"role": "user", "text": "Plan the garden irrigation."},
                         {"role": "aura", "text": "Use a timer for the south bed."}])
    assert archive.set_archived("c1")
    listed = archive.list()
    assert listed[0]["archived"] is True
    assert archive.load("c1")[1]["text"] == "Use a timer for the south bed."
    result = archive.search_archived("south bed")
    assert "You: Plan the garden irrigation." not in result
    assert "Aura: Use a timer for the south bed." in result
    assert archive.set_archived("c1", archived=False)
    assert archive.search_archived("south bed").startswith("No archived chat")
    assert archive.delete("c1") and archive.load("c1") is None


def test_new_chat_keeps_the_old_one_and_opening_it_carries_on(settings):
    aura, model = make_aura(settings, AIMessage("Sunny in London."), AIMessage("Noted."), AIMessage("It was sunny."))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    assert client.post("/v1/chat", json={"text": "Weather in London?"}, headers=AUTH).status_code == 200
    listed = client.get("/v1/chats", headers=AUTH).json()
    [weather] = listed["chats"]
    assert weather["title"] == "Weather in London?" and listed["current"] == weather["id"]

    assert client.post("/v1/conversation/new", json={}, headers=AUTH).status_code == 204
    client.post("/v1/chat", json={"text": "Remember milk."}, headers=AUTH)
    titles = [c["title"] for c in client.get("/v1/chats", headers=AUTH).json()["chats"]]
    assert titles == ["Remember milk.", "Weather in London?"]  # the old chat wasn't forgotten

    opened = client.post("/v1/chats/open", json={"id": weather["id"]}, headers=AUTH)
    assert opened.status_code == 200
    assert [m["text"] for m in opened.json()["messages"]] == ["Weather in London?", "Sunny in London."]
    client.post("/v1/chat", json={"text": "What did you say about it?"}, headers=AUTH)
    seen = [m.content for m in model.calls[-1] if hasattr(m, "content")]
    assert "Weather in London?" in seen and "Sunny in London." in seen  # the model carries on from it
    assert client.get("/v1/chats", headers=AUTH).json()["current"] == weather["id"]
    assert client.post("/v1/chats/open", json={"id": "nope"}, headers=AUTH).status_code == 404
    assert client.post("/v1/chats/open", json={"id": "../x"}, headers=AUTH).status_code == 422


def test_opening_a_saved_chat_returns_the_complete_archived_transcript(settings):
    aura, _ = make_aura(settings, AIMessage("unused"))
    messages = [{"role": "user" if i % 2 == 0 else "aura", "text": f"message-{i}"}
                for i in range(250)]
    messages[249]["text"] = ("message-249 " + ("long text " * 4_000)).strip()
    aura.seed(messages)
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")

    saved = client.get("/v1/chats", headers=AUTH).json()["chats"][0]
    opened = client.post("/v1/chats/open", json={"id": saved["id"]}, headers=AUTH)

    assert opened.status_code == 200
    assert opened.json()["messages"] == messages


def test_chat_archive_and_delete_endpoints(settings):
    aura, _ = make_aura(settings, AIMessage("Reply."))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    client.post("/v1/chat", json={"text": "Keep this transcript."}, headers=AUTH)
    chat = client.get("/v1/chats", headers=AUTH).json()["chats"][0]

    archived = client.post("/v1/chats/archive", json={"id": chat["id"], "archived": True}, headers=AUTH)
    assert archived.status_code == 200 and archived.json()["chats"][0]["archived"] is True
    deleted = client.post("/v1/chats/delete", json={"id": chat["id"]}, headers=AUTH)
    assert deleted.status_code == 200
    assert all(item["id"] != chat["id"] for item in client.get("/v1/chats", headers=AUTH).json()["chats"])


def test_leaving_the_conversation_forgets_the_create_chat_kept_for_trinity(settings):
    """Code review, 2026-12-07: only New Chat forgot the last Create session's ChatView turns, so
    deleting the open chat or opening another left them as Trinity's background for a week."""
    aura, _model = make_aura(settings, AIMessage("One."), AIMessage("Two."))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    kept = settings.data_dir / "trinity-earlier.json"

    client.post("/v1/chat", json={"text": "First chat."}, headers=AUTH)
    first = client.get("/v1/chats", headers=AUTH).json()["current"]
    client.post("/v1/conversation/new", headers=AUTH)
    client.post("/v1/chat", json={"text": "Second chat."}, headers=AUTH)
    kept.write_text("{}")
    assert client.post("/v1/chats/open", json={"id": first}, headers=AUTH).status_code == 200
    assert not kept.exists()  # another conversation is open now

    kept.write_text("{}")
    assert client.post("/v1/chats/delete", json={"id": first}, headers=AUTH).status_code == 200
    assert not kept.exists()  # the open chat was deleted: a fresh conversation


def test_a_dropped_file_grant_ends_when_another_saved_chat_is_opened_and_stays_ended(settings, tmp_path):
    """Aura's review of ChatView dropped files, round 2 (2026-12-15): through the real endpoints, a
    grant given in one chat is refused after another saved chat is opened from it, and still refused
    when the first chat is opened again, through the read_file tool itself."""
    outside = tmp_path / "Downloads"
    outside.mkdir()
    report = outside / "report.md"
    report.write_text("The outside file's text.")
    aura, _model = make_aura(settings, AIMessage("Chat B."), AIMessage("Chat A."))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    dropped = aura.toolbox.vault.dropped

    client.post("/v1/chat", json={"text": "Chat B."}, headers=AUTH)
    chat_b = client.get("/v1/chats", headers=AUTH).json()["current"]
    client.post("/v1/conversation/new", headers=AUTH)
    client.post("/v1/chat", json={"text": "Chat A."}, headers=AUTH)
    chat_a = client.get("/v1/chats", headers=AUTH).json()["current"]
    granted = client.post("/v1/chat/attach", json={"paths": [str(report)], "mode": "read"}, headers=AUTH).json()
    assert granted["files"][0]["status"] == "granted"
    assert dropped.covers(str(report)) is not None  # granted in chat A, on the Mac
    thread_a = aura.thread_id

    assert client.post("/v1/chats/open", json={"id": chat_b}, headers=AUTH).status_code == 200  # straight from A
    assert dropped.covers(str(report)) is None
    assert thread_a not in dropped._grants  # the grant itself is gone, not only out of sight
    assert client.post("/v1/chats/open", json={"id": chat_a}, headers=AUTH).status_code == 200  # A again
    assert dropped.covers(str(report)) is None
    assert aura.thread_id != thread_a and not any(dropped._grants.values())  # nothing granted anywhere

    assert aura.origin == "mac"  # a Mac turn, where a live grant would be honoured
    read_file = {tool.name: tool for tool in aura.toolbox.all_tools()}["read_file"]
    result = read_file.invoke({"path": str(report)})  # the same tool a model's read_file call runs
    assert result.startswith("Blocked:") and "The outside file's text." not in result


# ── a reopened chat keeps its private mark (code review, 2026-12-19) ────────────────────────


def _two_chats(settings, mark=None):
    """A first chat, marked as `mark` says, then a second one that is open now."""
    aura, _ = make_aura(settings, AIMessage("One."), AIMessage("Two."), AIMessage("Three."))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1", raise_server_exceptions=False)
    client.post("/v1/chat", json={"text": "First chat."}, headers=AUTH)
    if mark:
        mark(aura)
    first = client.get("/v1/chats", headers=AUTH).json()["current"]
    assert client.post("/v1/conversation/new", json={}, headers=AUTH).status_code == 204
    client.post("/v1/chat", json={"text": "Second chat."}, headers=AUTH)
    assert aura._conversation_taint() is None
    return aura, client, first


def _open(client, chat):
    return client.post("/v1/chats/open", json={"id": chat}, headers=AUTH)


def test_a_reopened_private_chat_still_asks_before_a_send(settings):
    aura, client, first = _two_chats(settings, lambda a: a._taint_conversation("onion"))
    assert _open(client, first).status_code == 200
    assert aura._conversation_taint() == "onion" and aura._r2_card("call-1") is True


def test_a_reopened_chat_remembers_a_private_read_a_later_plan_counts(settings):
    aura, client, first = _two_chats(settings, lambda a: a._note_read("gmail_read"))
    assert _open(client, first).status_code == 200
    assert aura._conversation_read() == "gmail_read" and aura._conversation_taint() is None


def test_a_reopened_ordinary_chat_asks_no_more_than_before(settings):
    aura, client, first = _two_chats(settings)
    assert _open(client, first).status_code == 200
    assert aura._conversation_read() is None and aura._r2_card("call-1") is False


def test_a_saved_chat_with_no_record_counts_as_private(settings):
    """Chats saved before this, or copied into the folder: nothing says they held nothing private."""
    aura, client, first = _two_chats(settings)
    aura.toolbox.state.delete_record(aura.CHAT_MARK, first)
    assert _open(client, first).status_code == 200
    assert aura._conversation_taint() == "an older chat with no record"


def test_a_chat_whose_mark_cant_be_restored_doesnt_open(settings, monkeypatch):
    aura, client, first = _two_chats(settings, lambda a: a._taint_conversation("onion"))
    second, put = client.get("/v1/chats", headers=AUTH).json()["current"], aura.toolbox.state.put_record

    def broken(kind, *rest):
        if kind == aura.R2_TAINT:
            raise OSError("disk full")
        return put(kind, *rest)
    monkeypatch.setattr(aura.toolbox.state, "put_record", broken)
    assert _open(client, first).status_code == 500
    assert aura.transcript() == []  # none of its text reached the model's context
    monkeypatch.undo()
    client.post("/v1/chat", json={"text": "Carry on."}, headers=AUTH)  # in a chat of its own
    kept = {c["id"]: c["title"] for c in client.get("/v1/chats", headers=AUTH).json()["chats"]}
    assert kept[first] == "First chat." and kept[second] == "Second chat." and len(kept) == 3


def test_a_chats_mark_is_saved_before_its_text_and_never_lowered(settings, monkeypatch):
    aura, client, first = _two_chats(settings, lambda a: a._taint_conversation("onion"))
    aura.keep_chat_mark(first)  # an unmarked conversation saved under the same id
    assert aura.toolbox.state.record(aura.CHAT_MARK, first)[0] == "tainted"

    def broken(_chat):
        raise OSError("disk full")
    monkeypatch.setattr(aura, "keep_chat_mark", broken)
    client.post("/v1/chat", json={"text": "Newer text."}, headers=AUTH)
    assert "Newer text." not in "".join(f.read_text() for f in (settings.vault_dir / "Chats").glob("*.md"))


def test_deleting_a_chat_deletes_its_mark(settings):
    aura, client, first = _two_chats(settings)
    assert client.post("/v1/chats/delete", json={"id": first}, headers=AUTH).status_code == 200
    assert aura.toolbox.state.record(aura.CHAT_MARK, first) is None


def _saved(settings, title):
    [file] = [f for f in (settings.vault_dir / "Chats").glob("*.md") if f"title: {title}" in f.read_text()]
    return file.read_text()


def test_a_chat_reopened_before_the_update_counts_as_private(settings):
    """It is still the open chat, its text came back without a mark, and nothing was on record for it."""
    aura, _client, first = _two_chats(settings, lambda a: a._taint_conversation("onion"))
    aura.toolbox.state.delete_record(aura.CHAT_MARK, first)
    aura.new_conversation()  # as the old code opened it
    aura.seed([{"role": "user", "text": "First chat."}, {"role": "aura", "text": "One."}])
    aura.toolbox.state.set_meta("chat:mac", first)
    create_app(aura, TOKEN, NoopKeeper())  # the update's first start, before any message
    assert aura._conversation_taint() and aura.toolbox.state.record(aura.CHAT_MARK, first)[0] == "tainted"


def test_listing_chats_while_another_opens_never_mixes_the_two(settings, monkeypatch):
    aura, client, first = _two_chats(settings, lambda a: a._taint_conversation("onion"))
    inside, read = threading.Event(), aura.transcript

    def slow(*args, **kwargs):
        if not inside.is_set():
            inside.set()
            time.sleep(0.5)  # the list knows which chat it saves, and the other one opens before it reads the text
        return read(*args, **kwargs)
    monkeypatch.setattr(aura, "transcript", slow)
    listing = threading.Thread(target=lambda: client.get("/v1/chats", headers=AUTH))
    listing.start()
    assert inside.wait(5) and _open(client, first).status_code == 200
    listing.join(10)
    second = _saved(settings, "Second chat.")
    assert "Two." in second and "One." not in second and aura._conversation_taint() == "onion"


def test_a_chat_that_cant_be_saved_isnt_left(settings, monkeypatch):
    aura, client, first = _two_chats(settings)

    def broken(_chat):
        raise OSError("disk full")
    monkeypatch.setattr(aura, "keep_chat_mark", broken)
    for path, body in (("/v1/conversation/new", {}), ("/v1/chats/open", {"id": first})):
        assert client.post(path, json=body, headers=AUTH).status_code == 500
        assert [m["text"] for m in aura.transcript()] == ["Second chat.", "Two."]


def test_a_failed_open_never_writes_over_the_chat_that_was_left(settings, monkeypatch):
    """Even when every later write fails too: the old chat was let go of before anything was deleted."""
    aura, client, first = _two_chats(settings, lambda a: a._taint_conversation("onion"))
    before = _saved(settings, "Second chat.")
    state, put, set_meta, gone = aura.toolbox.state, aura.toolbox.state.put_record, aura.toolbox.state.set_meta, []

    def no_mark(kind, *rest):
        if kind == aura.R2_TAINT:
            gone.append(True)
            raise OSError("disk full")
        return put(kind, *rest)

    def no_meta(*args):
        if gone:
            raise OSError("disk full")
        return set_meta(*args)
    monkeypatch.setattr(state, "put_record", no_mark)
    monkeypatch.setattr(state, "set_meta", no_meta)
    assert _open(client, first).status_code == 500 and gone
    monkeypatch.undo()
    client.post("/v1/chat", json={"text": "Carry on."}, headers=AUTH)
    assert "Two." in _saved(settings, "Second chat.") and "Two." in before


def test_a_deleted_open_chat_stays_deleted_when_its_mark_cant_be(settings, monkeypatch):
    aura, client, _first = _two_chats(settings)
    second, delete = client.get("/v1/chats", headers=AUTH).json()["current"], aura.toolbox.state.delete_record

    def broken(kind, ref):
        if kind == aura.CHAT_MARK:
            raise OSError("disk full")
        return delete(kind, ref)
    monkeypatch.setattr(aura.toolbox.state, "delete_record", broken)
    assert client.post("/v1/chats/delete", json={"id": second}, headers=AUTH).status_code == 200
    assert aura.transcript() == []
    assert second not in [c["id"] for c in client.get("/v1/chats", headers=AUTH).json()["chats"]]


# ── private text that arrives from another chat or plan brings its mark (2026-12-19) ────────


def _search_archive(settings, mark):
    """A conversation that searches an archived chat whose mark on record is `mark`; `prepare` may break things."""
    aura, model = make_aura(settings, AIMessage("", tool_calls=[
        {"name": "search_archived_chats", "args": {"query": "harbour"}, "id": "call_s", "type": "tool_call"}]), AIMessage("ok"))
    archive = ChatArchive(settings.vault_dir)
    archive.save("old-chat", [{"role": "user", "text": "Where is the harbour?"}, {"role": "aura", "text": "PRIVATE harbour."}])
    archive.set_archived("old-chat")
    if mark:
        aura.toolbox.state.put_record(aura.CHAT_MARK, "old-chat", *mark)
    return aura, model


@pytest.mark.parametrize(("mark", "tainted", "read"), [
    (("tainted", {"by": "onion"}), "onion", "onion"), (None, "an older chat with no record", "an older chat with no record"),
    (("read", {"by": "gmail_read"}), None, "gmail_read"), (("clean", {}), None, None)])
def test_searching_archived_chats_brings_their_private_mark(settings, mark, tainted, read):
    aura, model = _search_archive(settings, mark)
    list(aura.stream("What did we say about the harbour?"))
    assert "PRIVATE harbour." in str(model.calls[-1])
    assert aura._conversation_taint() == tainted and aura._conversation_read() == read


def test_a_search_that_finds_nothing_marks_nothing(settings):
    aura, _ = _search_archive(settings, ("tainted", {"by": "onion"}))
    ChatArchive(settings.vault_dir).set_archived("old-chat", False)
    list(aura.stream("What did we say about the harbour?"))
    assert aura._conversation_read() is None


def test_an_archived_chat_isnt_shown_when_its_mark_cant_be_recorded(settings, monkeypatch):
    aura, model = _search_archive(settings, ("tainted", {"by": "onion"}))

    def broken(_by):
        raise OSError("disk full")
    monkeypatch.setattr(aura, "_taint_conversation", broken)
    list(aura.stream("What did we say about the harbour?"))
    assert "PRIVATE harbour." not in str(model.calls[-1]) and "isn't shown" in str(model.calls[-1])


def _reads(settings, mark, name, **args):
    """A conversation that opens a saved chat (not archived) as an ordinary Vault file."""
    aura, model = make_aura(settings, AIMessage("", tool_calls=[{"name": name, "args": args, "id": "call_r", "type": "tool_call"}]),
                            AIMessage("ok"))
    path = ChatArchive(settings.vault_dir).save("old-chat", [{"role": "user", "text": "Where is the harbour?"},
                                                              {"role": "aura", "text": "PRIVATE harbour."}])
    if mark:
        aura.toolbox.state.put_record(aura.CHAT_MARK, "old-chat", *mark)
    return aura, model, path


@pytest.mark.parametrize("name", ["read_file", "search_vault"])
@pytest.mark.parametrize(("mark", "tainted", "read"), [
    (("tainted", {"by": "onion"}), "onion", "onion"), (None, "an older chat with no record", "an older chat with no record"),
    (("read", {"by": "gmail_read"}), None, "gmail_read"), (("clean", {}), None, None)])
def test_a_saved_chat_read_as_a_vault_file_brings_its_private_mark(settings, name, mark, tainted, read):
    args = {"query": "PRIVATE harbour"}
    if name == "read_file":  # the Mac's disk ignores letter case, so a different spelling is the same file
        path = ChatArchive(settings.vault_dir).save("old-chat", [{"role": "user", "text": "Where is the harbour?"}])
        args = {"path": f"chats/{path.name}"}
    aura, model, _ = _reads(settings, mark, name, **args)
    list(aura.stream("Open the note about the harbour in my vault."))
    assert "PRIVATE harbour." in str(model.calls[-1])
    assert aura._conversation_taint() == tainted and aura._conversation_read() == read


def test_an_ordinary_note_marks_nothing_and_a_chat_file_without_an_id_is_private(settings):
    (settings.vault_dir / "Chats").mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "harbour.md").write_text("Chats about the harbour.")
    aura, _, _ = _reads(settings, ("clean", {}), "read_file", path="harbour.md")
    list(aura.stream("Open harbour.md in my vault."))
    assert aura._conversation_read() is None
    (settings.vault_dir / "Chats" / "loose.md").write_text("pasted")
    aura, _, _ = _reads(settings, ("clean", {}), "read_file", path="Chats/loose.md")
    list(aura.stream("Open Chats/loose.md in my vault."))
    assert aura._conversation_taint() == "an older chat with no record"


def test_a_saved_chats_file_isnt_shown_when_its_mark_cant_be_recorded(settings, monkeypatch):
    aura, model, _ = _reads(settings, ("tainted", {"by": "onion"}), "search_vault", query="PRIVATE harbour")

    def broken(_by):
        raise OSError("disk full")
    monkeypatch.setattr(aura, "_taint_conversation", broken)
    list(aura.stream("Search my vault for the harbour."))
    assert "PRIVATE harbour." not in str(model.calls[-1]) and "isn't shown" in str(model.calls[-1])


@pytest.mark.parametrize(("code", "private"), [
    ("print(open('/vault/Chats/a.md').read())", True), ("import os\nprint(os.listdir('/vault/chats'))", True),
    ("open('/vault/_scratch/Plans/p.md')", True), ("open('/vault/budget.csv')", False),
    ("plans = 3  # the chatsworth plans", False)])
def test_code_gets_the_private_folders_only_when_it_names_them_and_then_marks_the_conversation(settings, code, private):
    aura, _ = make_aura(settings, AIMessage("", tool_calls=[
        {"name": "run_python", "args": {"code": code}, "id": "call_p", "type": "tool_call"}]), AIMessage("ok"))
    ran = []

    def run(code, on_status=None, **how):
        ran.append(how)
        return RunResult("", "", 0, False, 0.1, "c")
    aura.toolbox.sandbox.run = run
    list(aura.stream("Run this Python code in the sandbox."))
    if not ran:  # the tool waits for a card
        list(aura.resume([True]))
    assert [how["private"] for how in ran] == [private] and ran[0]["staged"]  # T3: a staged copy, never the Vault
    assert (aura._conversation_taint() == "saved chats or plans") is private


@pytest.mark.parametrize(("name", "args", "opens"), [
    ("run_python", {"code": "open('/vault/Chats/a.md')"}, True), ("skill_synthesize", {"scope": "Chats"}, True),
    ("ask_developer", {"task": "tidy", "folder": "Chats"}, True), ("ask_developer", {"task": "tidy", "folder": "Old talks"}, True),
    ("ask_developer", {"task": "mention chats", "folder": "."}, False),
    ("write_file", {"path": "Chats/a.md"}, False)])
def test_a_call_that_opens_a_private_folder_needs_the_mark_saved_first(settings, monkeypatch, name, args, opens):
    aura, _ = make_aura(settings, AIMessage("ok"))
    (settings.vault_dir / "Chats").mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "Old talks").symlink_to("Chats")
    assert aura._may_open(name, args) is True
    assert (aura._conversation_taint() is not None) is opens
    aura.new_conversation()

    def broken(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(aura.toolbox.state, "put_record", broken)
    assert aura._may_open(name, args) is not opens  # refused when it can't be recorded


def test_a_developer_job_gets_the_private_folders_only_when_aimed_at_one(settings, tmp_path):
    aura, _ = make_aura(settings, AIMessage("ok"))
    vault = aura.toolbox.vault
    for path in ("Chats/a.md", "_scratch/Plans/p.md", "_scratch/draft.md", "Notes/n.md"):
        (vault.root / path).parent.mkdir(parents=True, exist_ok=True)
        (vault.root / path).write_text("text")
    whole = vt.prepare(vault, ".", tmp_path / "work")
    assert {"Notes/n.md", "_scratch/draft.md"} <= set(whole.files)
    assert not any(f.startswith(("Chats/", "_scratch/Plans/")) for f in whole.files)
    assert vt.collect(vault, whole, tmp_path / "work") == []  # what was left out never looks deleted
    assert set(vt.prepare(vault, "_scratch", tmp_path / "work").files) == {"draft.md"}
    for task, folder in (("Fix Chats/a.md", "."), ("Read _scratch/Plans/p.md", "_scratch"), ("Tidy _scratch/Plans", ".")):
        with pytest.raises(vt.VaultTaskError, match="set the folder to"):  # never a silent run without them
            vt.check_scope(task, folder)
    for task, folder in (("Fix a.md in Chats/", "Chats"), ("Chats about the harbour: tidy them", "Notes"), ("Read plans/p.md", ".")):
        vt.check_scope(task, folder)
    copy = vt.prepare(vault, ".", tmp_path / "work")
    (tmp_path / "work" / "Chats").mkdir()
    (tmp_path / "work" / "Chats" / "new.md").write_text("x")
    note = vt.left_behind(vault, copy, tmp_path / "work")
    assert "saved chats" in note and "Workshop" not in note
    assert "Never put anything in" not in vt.prompt("tidy", "_scratch", vault)  # that line is about skill folders only
    assert set(vt.prepare(vault, "Chats", tmp_path / "work").files) == {"a.md"}


def test_the_sandbox_hides_the_private_folders_unless_it_is_told_otherwise(tmp_path):
    (tmp_path / "vault").mkdir()
    tmp_path = tmp_path / "a-copy"  # a copy mounted at /vault (T3: the Vault itself never is)
    for folder in ("Chats", "_scratch/Plans", "Notes"):
        (tmp_path / folder).mkdir(parents=True)
    sandbox = Sandbox("image", tmp_path.parent / "vault", 30, None)
    sandbox.holds = SimpleNamespace(snapshot=lambda: EMPTY_HOLDS)  # wired, nothing held
    copy = ((tmp_path, "/vault"),)
    hidden = [arg for arg in sandbox.command("docker", "n", mounts=copy) if arg.startswith("/vault/")]
    assert hidden == ["/vault/Chats:ro,size=4k", "/vault/_scratch/Plans:ro,size=4k"]
    assert not any(arg.startswith("/vault/") for arg in sandbox.command("docker", "n", mounts=copy, private=True))
    assert not any("/vault" in arg for arg in sandbox.command("docker", "n"))  # no mount: nothing to hide
    (tmp_path / "Chats").rmdir()  # nothing to hide: Docker can't make the folder in a read-only vault
    assert "/vault/Chats:ro,size=4k" not in sandbox.command("docker", "n", mounts=copy)


def test_a_private_read_whose_note_failed_is_still_saved_with_the_chat(settings, monkeypatch):
    aura, _ = make_aura(settings, AIMessage("ok"))

    def broken(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(aura.toolbox.state, "put_record", broken)
    assert aura._private_read("gmail_read") is True  # with no plan running, the read goes ahead as before
    monkeypatch.undo()
    aura.keep_chat_mark(aura.thread_id)
    assert aura.toolbox.state.record(aura.CHAT_MARK, aura.thread_id) == ("read", {"by": "gmail_read"})
    assert aura.toolbox.state.record(aura.R2_TAINT, aura.thread_id) == ("read", {"by": "gmail_read"})  # a restart keeps it
    aura.new_conversation()
    assert aura._conversation_read() is None  # it belongs to that conversation only
