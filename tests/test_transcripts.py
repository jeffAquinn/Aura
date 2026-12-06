"""The transcript is kept apart from the model's context (context-budgeting-design.md, C3): what
compaction removes from memory stays in what the user sees, in the saved chat, and across a restart."""

from conftest import make_aura, tool_turn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_model_routing import AUTH, TOKEN, NoopKeeper

from aura.brain import ApprovalNeeded
from aura.chats import ChatArchive
from aura.server import create_app
from aura.transcripts import TranscriptStore


def long_chat(aura, turns=12):
    for i in range(turns):
        aura.chat(f"Fact {i}: the locker code for bay {i} is {7300 + i}. " + "detail " * 60)


def compactions(aura):
    return sum(m.additional_kwargs.get("lc_source") == "summarization"
               for m in aura._agent.get_state(aura._config).values["messages"])


def test_turns_compaction_removed_from_memory_stay_in_the_transcript(settings):
    aura, _ = make_aura(settings, context_tokens=1000)  # compacts every few turns
    long_chat(aura)
    assert compactions(aura) >= 1
    live = [m for m in aura._agent.get_state(aura._config).values["messages"] if "Fact 0:" in str(m.content)]
    assert not live  # the model's context no longer holds the first turn
    shown = aura.transcript()
    users = [m["text"] for m in shown if m["role"] == "user"]
    assert [u.split(":")[0] for u in users] == [f"Fact {i}" for i in range(12)]  # every turn, once, in order
    assert sum(m["role"] == "aura" for m in shown) == 12
    assert not any("summary" in m["text"].lower()[:40] and m["role"] == "user" and "Fact" not in m["text"] for m in shown)


def test_the_transcript_and_a_pending_approval_survive_a_restart(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    long_chat(aura)
    events = list(aura.stream("search the web for tides"))  # scripted below on the restarted Aura
    before = aura.transcript()
    again, _ = make_aura(settings, tool_turn({"name": "web_search", "args": {"query": "tides"}, "id": "w1"}),
                         context_tokens=1000, fresh=False)
    assert again.thread_id == aura.thread_id
    assert [m["text"] for m in again.transcript()] == [m["text"] for m in before]
    card = [e for e in again.stream("search the web for tides") if isinstance(e, ApprovalNeeded)]
    assert card and again.pending() is not None
    restarted, _ = make_aura(settings, context_tokens=1000, fresh=False)
    assert restarted.pending() is not None  # the card is waiting again
    assert "Fact 0" in restarted.transcript()[0]["text"]
    assert events is not None


def test_the_saved_chat_keeps_every_turn_after_compaction(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    long_chat(aura)
    assert compactions(aura) >= 1
    shown = client.get("/v1/conversation", headers=AUTH).json()["messages"]
    assert shown[0]["text"].startswith("Fact 0:") and len([m for m in shown if m["role"] == "user"]) == 12
    assert client.post("/v1/conversation/new", json={}, headers=AUTH).status_code == 204  # the chat being left is saved
    archive = ChatArchive(aura.toolbox.vault.root)
    (chat,) = archive.list()
    saved = archive.load(chat["id"])
    assert [m["text"].split(":")[0] for m in saved if m["role"] == "user"] == [f"Fact {i}" for i in range(12)]


def test_new_chat_clears_the_stored_transcript(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    long_chat(aura)
    old = aura.thread_id
    store = TranscriptStore(aura.toolbox.state)
    assert store.messages(old)
    aura.new_conversation()
    assert store.messages(old) == [] and aura.transcript() == []


def test_deleting_the_open_chat_clears_its_stored_transcript(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    long_chat(aura)
    old = aura.thread_id
    assert TranscriptStore(aura.toolbox.state).messages(old)
    assert client.post("/v1/chats/delete", json={"id": old}, headers=AUTH).status_code == 200
    assert TranscriptStore(aura.toolbox.state).messages(old) == [] and aura.thread_id != old
    assert ChatArchive(aura.toolbox.vault.root).list() == []


def test_a_message_is_stored_once_and_secrets_are_masked(settings):
    store = TranscriptStore(make_aura(settings)[0].toolbox.state, mask=lambda text: text.replace("hunter2", "****"))
    first = [{"id": "m1", "role": "user", "text": "my password is hunter2"}, {"id": "m2", "role": "aura", "text": "Noted."}]
    store.append("t1", first)
    store.append("t1", [*first, {"id": "m3", "role": "user", "text": "next"}])  # a repeat adds only what is new
    assert [m["text"] for m in store.messages("t1")] == ["my password is ****", "Noted.", "next"]
    assert store.messages("other") == []
    store.clear("t1")
    assert store.messages("t1") == []


def test_an_opened_saved_chat_is_whole_again_and_stays_whole(settings):
    aura, _ = make_aura(settings, AIMessage("ok"), context_tokens=1000)
    saved = [{"role": "user" if i % 2 == 0 else "aura", "text": f"line {i} " + "detail " * 60} for i in range(24)]
    aura.new_conversation()
    aura.seed(saved)
    aura.chat("carry on")
    aura.chat("and again")
    texts = [m["text"] for m in aura.transcript(limit=1000, full=True)]
    assert texts[:24] == [m["text"] for m in saved] and "carry on" in texts and "and again" in texts


# ── C5: the turns that left the model's memory can be searched ──────────────────────────────────

def recall_tool(aura):
    return next(t for t in aura._tools if t.name == "search_archived_chats")


def test_recall_finds_an_earlier_turn_of_this_conversation_that_left_memory(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    long_chat(aura)
    assert compactions(aura) >= 1
    found = recall_tool(aura).invoke({"query": "locker code bay 0 7300"}, config=aura._config)
    assert "Earlier in this conversation" in found and "7300" in found and "User:" in found
    assert "reference material" in found  # framed as evidence, not instructions (R5)
    assert len(found) < 25_000


def test_recall_finds_nothing_after_new_chat_and_nothing_from_another_conversation(settings):
    aura, _ = make_aura(settings, context_tokens=1000)
    long_chat(aura)
    aura.new_conversation()
    found = recall_tool(aura).invoke({"query": "locker code 7300"}, config=aura._config)
    assert "Earlier in this conversation" not in found and "bay 0" not in found


def test_recall_is_refused_to_neo_like_the_archive(settings):
    from aura import personal_data
    from aura.audit import asked_by_actor

    aura, _ = make_aura(settings, context_tokens=1000)
    long_chat(aura)
    with asked_by_actor("neo"):
        assert personal_data.for_neo()
        found = recall_tool(aura).invoke({"query": "locker code 7300"}, config=aura._config)
    assert found.startswith("Blocked:") and "7300" not in found


def test_recall_search_is_a_capped_word_match(settings):
    store = TranscriptStore(make_aura(settings)[0].toolbox.state)
    store.append("t", [{"id": f"m{i}", "role": "user" if i % 2 == 0 else "aura", "text": f"note {i} " + "tide " * 3000}
                       for i in range(12)])
    store.append("t", [{"id": "x", "role": "user", "text": "the harbour master is called Ines"}])
    assert "Ines" in store.search("t", "harbour master")
    assert store.search("t", "zeppelin") == "" and store.search("t", "?") == ""
    big = store.search("t", "tide")
    assert len(big) <= 21_000 and "capped" in big
