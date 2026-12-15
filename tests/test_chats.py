"""Saved chats (vault Chats/): kept after every turn, listed newest first, opened again to carry on."""

from __future__ import annotations

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from aura.chats import ChatArchive, title_of
from aura.server import create_app
from conftest import make_aura
from test_model_routing import AUTH, TOKEN, NoopKeeper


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
