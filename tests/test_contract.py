"""contract/v1/: the wire format of the routes a second client needs, held to recorded examples (the
Windows design, section 3; phase W1, T1). Synthetic data only.

Each test here drives the real server, with the suite's usual stand-ins, and holds every exchange to
its file through `contract_recorder.Recorder`. Run normally, nothing is written: a changed answer
fails. `AURA_CONTRACT_RECORD=1` writes the files, for a change that is meant.

Not here yet: the start-up exchange (the token on standard input, the ready line, the port). It
waits for the design's section 5 to be proved on the PC (Aura's ruling, 2026-12-25)."""

from __future__ import annotations

import copy
import json
import re
import tomllib
from pathlib import Path

import contract_recorder as contract
import pytest
from conftest import ScriptedModel, call, make_aura, tool_turn
from contract_recorder import ContractError, Recorder
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from aura.middleware import DENIAL
from aura.server import create_app

TOKEN = "t0ken-" + "c" * 40
KEY = "tvly-" + "k" * 28  # a stored key, so that a test can see none is ever written out
SOURCE = Path(__file__).read_text()
# Every example in contract/v1/, by name. The folder holds exactly these, and each is held by one
# exchange below.
EXAMPLES = {"sites-none", "sites-one", "site-request-gone", "site-removed", "messages-none", "messages-one",
            "searches-none", "search-waiting", "search-denied", "search-allowed", "search-request-gone",
            "connection-chat-refused", "connection-chat-not-ready", "changes-list", "change-one", "change-unknown",
            "change-undo-newer", "change-flag", "change-undo", "change-edit", "change-edit-stale",
            "health", "chat-capacity", "conversation", "conversation-new", "chats-list", "chat-messages", "chat-messages-unknown",
            "chat-open", "chat-open-unknown", "chat-archive", "chat-delete", "chat-delete-unknown",
            "status", "chat-turn", "chat-line-ends", "chat-failed", "chat-stopped", "chat-stopped-said", "stop-running", "plan-card", "plan-step-card", "approval-card", "approval-denied", "approval-allowed", "approval-stopped-said", "approval-wrong-count", "approval-stale",
            "approval-no-id", "approval-not-started", "approval-waiting", "approval-none-waiting", "stop-nothing-running",
            "error-no-token", "error-wrong-host", "error-not-json", "error-invalid-body", "error-busy",
            "permissions-list", "permissions-change", "permissions-floor-refused",
            "connections-list", "connection-one", "connection-unknown", "connection-connect-refused", "connection-check-refused",
            "connection-disconnect",
            "custom-servers-none", "custom-server-add", "custom-server-add-refused", "custom-servers-review", "custom-server-approved",
            "custom-servers-one", "custom-server-unknown", "custom-server-removed",
            "models-list", "models-change", "models-change-refused", "models-sync-refused",
            "developers-list", "developer-model", "developer-model-refused", "developer-unknown", "developer-check-not-signed-in",
            "developer-check-unknown", "coding-engine-change", "persona", "persona-reset", "models-unload",
            "hol-list", "hol-start", "hol-start-stale", "hol-terminal", "hol-terminal-unknown", "hol-command", "hol-message",
            "hol-stop", "hol-message-stopped"}
MODEL = "example-model"  # the examples' model, by a name no default will ever change
# What a client does with a card. The answer it gives when the person gives none is Deny, and every
# answer names the card it answers by the card's own `approval_id`, so it can never approve another
# card that has come to wait since. The server takes no answer without one (`approval-no-id`).
CARD = {"default": "deny", "bound": "every answer carries the card's approval_id",
        "answers": {"deny": {"approvals": [False], "approval_id": "<id>"}, "allow": {"approvals": [True], "approval_id": "<id>"}}}


def answer(card, decision: str) -> dict:
    """The contract's answer to a card, with that card's own id in it."""
    (asked,) = [event["data"] for event in contract.events(card) if event["event"] == "approval"]
    return {**CARD["answers"][decision], "approval_id": asked["approval_id"]}


class Keeper:
    def loaded(self) -> bool | None:
        return True

    def warm_soon(self) -> None:
        pass

    def cancel(self) -> None:
        pass


def serve(settings, tmp_path, *script, keeper: Keeper | None = None) -> Recorder:
    aura, _ = make_aura(settings, *script, model=MODEL)
    aura.toolbox.secrets.set("tavily_api_key", KEY)
    client = TestClient(create_app(aura, TOKEN, keeper or Keeper()), base_url="http://127.0.0.1")
    server = Recorder(client, TOKEN, tmp_path, settings.vault_dir, never=(KEY,))
    server.aura = aura  # for a test that stands in for something the server reaches (a custom server)
    return server


def kept(name: str) -> dict:
    return json.loads((contract.CONTRACT / f"{name}.json").read_text())


# ── the examples ────────────────────────────────────────────────────────────────────────────


def test_status(settings, tmp_path):
    server = serve(settings, tmp_path)
    assert server.exchange("status", "What the server says of itself: the model, what is running, what needs attention.",
                           "GET", "/v1/status").status_code == 200


def test_a_chat_turn_and_its_events(settings, tmp_path):
    server = serve(settings, tmp_path, AIMessage("Hello.\nSecond line."))
    server.exchange("chat-turn", "One turn: the model that answers, the turn's id, the reply, the end. Each event is one "
                    "`event:` line and one `data:` line holding JSON; a reply may come in several `text` events. While a step "
                    "runs the server also sends a comment line, `: working`, about every twenty seconds: it is no event.",
                    "POST", "/v1/chat", {"text": "Hi"})
    assert [event["event"] for event in kept("chat-turn")["response"]["events"]] == ["model", "thinking", "text", "done"]


def test_an_approval_card_and_its_answers_deny_first(settings, tmp_path):
    ask = tool_turn(call("create_folder", path="Project Aura"))
    server = serve(settings, tmp_path, ask)
    said = {"text": "Create a folder named Project Aura."}
    # Deny first: the card, then the answer a client gives when the person gives none.
    card = server.exchange("approval-card", "A turn that stops at a card: the actions that wait, and the card's id. Nothing has "
                           "run. The stream ends, and the turn goes on only when the card is answered.",
                           "POST", "/v1/chat", said, client=CARD)
    assert not (settings.vault_dir / "Project Aura").exists()
    server.exchange("approval-wrong-count", "An answer must hold one decision for each action. Any other number is refused, "
                    "and the card still waits.", "POST", "/v1/approvals", {**answer(card, "deny"), "approvals": []})
    server.exchange("approval-no-id", "An answer that names no card is refused before anything is decided, as any body the "
                    "route doesn't take is. The card still waits, and nothing ran.",
                    "POST", "/v1/approvals", {"approvals": [True]})
    assert not (settings.vault_dir / "Project Aura").exists()
    server.exchange("approval-stale", "An answer that names another card than the one waiting is refused, whatever it decides: "
                    "`stale` says so, and `pending` is the card that waits now. The id sent here is written as it was sent, "
                    "since being the wrong one is the point.",
                    "POST", "/v1/approvals", {**answer(card, "allow"), "approval_id": "a-0123456789abcdef"},
                    varies={"request.body.approval_id": contract.AS_WRITTEN})
    assert not (settings.vault_dir / "Project Aura").exists()
    resume = server.aura.resume

    def full(*args, **kwargs):  # the server's own trouble, as a drive with no room gives it
        raise OSError(28, "No space left on device")

    server.aura.resume = full
    try:
        server.exchange("approval-not-started", "The server failed before the answer's turn could start: 500, in the shape of "
                        "every refusal, with a sentence for the person and nothing of the failure in it. Nothing ran. The "
                        "status doesn't say whether the card still waits, so a client asks `GET /v1/approvals/pending` "
                        "before it shows the card as answered or lets it be answered again. A message that can't be started "
                        "is answered the same way, with its own sentence.",
                        "POST", "/v1/approvals", answer(card, "allow"))
    finally:
        server.aura.resume = resume
    assert not (settings.vault_dir / "Project Aura").exists()
    server.exchange("approval-waiting", "The card that waits now, with its id: what a client asks when it starts or connects "
                    "again, so that it can show the card and answer that card and no other.", "GET", "/v1/approvals/pending")
    server.exchange("approval-denied", "Deny: nothing runs, and the reply is the fixed line that says so.",
                    "POST", "/v1/approvals", answer(card, "deny"))
    assert not (settings.vault_dir / "Project Aura").exists()
    assert kept("approval-denied")["response"]["events"][1] == {"event": "text", "data": {"text": DENIAL}}
    server.exchange("approval-none-waiting", "No card waits: `pending` is null, and there is nothing to answer.",
                    "GET", "/v1/approvals/pending")
    # The same card again in a new conversation, allowed this time. The card's own example is the one already held.
    server = serve(settings, tmp_path, ask, AIMessage("Created it."))
    again = server.client.post("/v1/chat", json=said, headers={"Authorization": f"Bearer {TOKEN}"})
    assert again.status_code == 200 and '"approval_id"' in again.text
    server.exchange("approval-allowed", "Allow: the action runs, with a `status` event saying so, and the turn goes on.",
                    "POST", "/v1/approvals", answer(again, "allow"))
    assert (settings.vault_dir / "Project Aura").is_dir()


def test_the_errors_every_client_meets(settings, tmp_path):
    server = serve(settings, tmp_path, AIMessage("x"))
    server.exchange("error-no-token", "No token, or a wrong one: refused before anything is read.", "GET", "/v1/status", token=False)
    server.exchange("error-wrong-host", "A request not addressed to this machine's loopback: refused, token or not.",
                    "GET", "/v1/status", headers={"Host": "evil.example"})
    server.exchange("error-not-json", "A body that isn't sent as JSON: refused. The content type is one of the two "
                    "headers a client always sends; the token is the other.",
                    "POST", "/v1/chat", {"text": "Hi"}, headers={"Content-Type": "text/plain"})
    server.exchange("error-invalid-body", "A body that is JSON but not what the route takes. This one refusal has another shape "
                    "than the rest: `detail`, a list that names each field at fault, where the others have `error`, a sentence.",
                    "POST", "/v1/chat", {"words": "Hi"})
    server.exchange("stop-nothing-running", "Stopping is safe to repeat: with no turn running it changes nothing and says so.",
                    "POST", "/v1/stop", {})
    server.client.app.state.turn.acquire()  # a turn is under way
    try:
        server.exchange("error-busy", "One turn at a time: a second is refused while the first runs.",
                        "POST", "/v1/chat", {"text": "Hi"})
    finally:
        server.client.app.state.turn.release()


def test_a_reply_with_a_character_some_readers_take_for_the_end_of_a_line(settings, tmp_path):
    said = "one\u2028two\u2029three\u0085four"
    server = serve(settings, tmp_path, AIMessage(said))
    server.exchange("chat-line-ends", "A reply that holds U+2028, U+2029 and U+0085. Some readers of lines take each for the end "
                    "of a line. The server writes the three escaped, so an event's data is one line to every reader; JSON reads "
                    "an escaped character as the character. `wire` is the `text` event's data line as the server wrote it, for "
                    "a client's test to read the bytes that were sent. A client cuts its lines at the line feed and nowhere else.",
                    "POST", "/v1/chat", {"text": "Hi"}, wire=True)
    events = kept("chat-line-ends")["response"]["events"]
    # The reply comes in two pieces here (it is sent on a line at a time), and each keeps its own line.
    assert [event["event"] for event in events] == ["model", "thinking", "text", "text", "done"]
    texts = [event for event in events if event["event"] == "text"]
    assert "".join(event["data"]["text"] for event in texts) == said
    assert all(json.loads(event["wire"]) == event["data"] for event in texts)
    assert texts[0]["wire"] == '{"text": "one\\u2028two\\u2029three\\u0085"}'  # escaped, each of the three
    assert not any(set(event["wire"]) & set("\u2028\u2029\u0085\n\r") for event in texts)
    assert [event for event in events if "wire" in event] == texts  # only a reply's text keeps its line


# ── a turn that fails, a turn that is stopped, and a plan's cards (Aura's review of packet 8) ──


def test_a_turn_that_fails_says_so_and_still_ends(settings, tmp_path, monkeypatch):
    server = serve(settings, tmp_path, AIMessage("x"))

    def full(*args, **kwargs):  # the model's own trouble, as the server meets it
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ScriptedModel, "_generate", full)
    server.exchange("chat-failed", "A turn that fails: an `error` event with a sentence for the person, and nothing of the "
                    "failure in it. The stream still ends with `done`, and the turn is over: the next message starts a new one.",
                    "POST", "/v1/chat", {"text": "Hi"})
    assert [event["event"] for event in kept("chat-failed")["response"]["events"]] == ["model", "thinking", "error", "done"]
    assert "No space" not in json.dumps(kept("chat-failed"))


def test_a_turn_that_is_stopped_says_so_and_ends(settings, tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from aura.brain import TurnCancelled

    started, told = threading.Event(), threading.Event()

    class Told(Keeper):
        def cancel(self) -> None:  # Stop reaches the model that is answering
            told.set()

    def working(*args, **kwargs):  # a model that answers until it is told to stop
        started.set()
        told.wait(10)
        raise TurnCancelled

    monkeypatch.setattr(ScriptedModel, "_generate", working)
    server = serve(settings, tmp_path, AIMessage("x"), keeper=Told())

    def stream() -> None:
        server.exchange("chat-stopped", "A turn the person stopped: a `stopped` event, then `done`. `tools` is how many steps "
                        "had run, and `partial` whether anything had run or been said before the stop.",
                        "POST", "/v1/chat", {"text": "Hi"})

    with ThreadPoolExecutor(1) as pool:
        turn = pool.submit(stream)
        try:
            assert started.wait(10)
            running = server.client.get("/v1/health", headers={"Authorization": f"Bearer {TOKEN}"}).json()["active_turn"]["id"]
            server.exchange("stop-running", "Stopping a turn that runs, by the id its stream began with (`thinking`). A stop that "
                            "names its turn can never stop another that has begun since. The answer comes once the turn has "
                            "ended and been cleaned up, and says so: `stopped`, and the turn as it ended. The turn's own stream "
                            "ends with `stopped` and `done` (`chat-stopped`).", "POST", "/v1/stop", {"turn_id": running},
                            varies={"turn.id": contract.ID, "turn.started": contract.TIME})
        finally:
            told.set()
        turn.result(10)  # the turn's own exchange, held to its example like any other
    assert [event["event"] for event in kept("chat-stopped")["response"]["events"]] == ["model", "thinking", "stopped", "done"]
    assert kept("stop-running")["request"]["body"] == {"turn_id": "<id>"}
    assert kept("stop-running")["response"]["body"]["stopped"] is True
    assert kept("stop-running")["response"]["body"]["turn"]["state"] == "stopped"


def test_a_stopped_turn_that_dropped_work_says_so_before_it_ends(settings, tmp_path, monkeypatch):
    # Since 9f803d8 a stopped turn whose end dropped work the person wasn't told of says so: a `text` event
    # after `stopped` and before `done` (Aura's ruling on packet 11). The contract had no example of it, so a
    # client built from the contract alone had nothing to hold that order to (packet 28). What the end
    # dropped is stood in for here (`_say_after_stop`, which the Developer's too-large changes call:
    # tests/test_card_size.py drives that for real); the stream is the server's own. Two things follow from the
    # stand-in (Aura's review of packet 28). The `stopped` event here is that of a turn in which nothing ran,
    # which the real cause never sends with these words: the example's `about` says so. And this test reaches
    # the server through two private names, `drop_stopped_card` and `_say_after_stop`: if the real path stopped
    # calling them, the example could still be recorded, and only tests/test_card_size.py would say so.
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from aura import brain
    from aura.brain import TurnCancelled

    started, told = threading.Event(), threading.Event()

    class Told(Keeper):
        def cancel(self) -> None:
            told.set()

    def working(*args, **kwargs):
        started.set()
        told.wait(10)
        raise TurnCancelled

    monkeypatch.setattr(ScriptedModel, "_generate", working)
    server = serve(settings, tmp_path, AIMessage("x"), keeper=Told())
    drop = server.aura.drop_stopped_card

    def dropped(turn_id: str):  # the turn's end finds work it has to drop, as a too-large change is found
        found = drop(turn_id)
        server.aura._say_after_stop(turn_id, brain.CHANGES_TOO_LARGE_REPLY)
        return found

    monkeypatch.setattr(server.aura, "drop_stopped_card", dropped)
    auth = {"Authorization": f"Bearer {TOKEN}"}

    def stream() -> None:
        server.exchange("chat-stopped-said", "A stopped turn whose end dropped work the person had not been told of: "
                        "`stopped`, then one `text` event that says what was dropped and why, then `done`. The text is "
                        "Aura's reply to that turn and the conversation keeps it. A client shows it as a reply of its "
                        "own, after the stop, never joined to a reply the stop cut short. `tools` and `partial` "
                        "describe the stop as in `chat-stopped` and say nothing about the text: here they are those "
                        "of a turn stopped before anything ran, and where work was really dropped they will not be. "
                        "Without the text a stopped turn ends as in `chat-stopped`.", "POST", "/v1/chat", {"text": "Hi"})

    with ThreadPoolExecutor(1) as pool:
        turn = pool.submit(stream)
        try:
            assert started.wait(10)
            running = server.client.get("/v1/health", headers=auth).json()["active_turn"]["id"]
            assert server.client.post("/v1/stop", json={"turn_id": running}, headers=auth).json()["stopped"] is True
        finally:
            told.set()
        turn.result(10)
    events = kept("chat-stopped-said")["response"]["events"]
    assert [event["event"] for event in events] == ["model", "thinking", "stopped", "text", "done"]
    assert events[3]["data"] == {"text": brain.CHANGES_TOO_LARGE_REPLY}
    said = server.client.get("/v1/conversation", headers=auth).json()["messages"][-1]
    assert said["role"] == "aura" and said["text"] == brain.CHANGES_TOO_LARGE_REPLY  # kept as the turn's reply


def test_an_allowed_developer_whose_changes_are_too_large_to_show_says_so_after_the_stop(settings, tmp_path, monkeypatch):
    # The reply after a stop, from its real cause and on the stream it really comes on (Aura's answer 3 on packet
    # 28): the person allows the Developer, presses Stop as its engine finishes, and the finished changes are too
    # large to show. `chat-stopped-said` holds the same order with the cause stood in for; this one is driven end
    # to end, so its `stopped` event is that of a turn in which tools ran.
    import threading

    from test_stopped_card import WAIT_S, joined
    from test_vault_tasks import ENGINES, TASK, FakeVaultContainer, tidy

    from aura import brain

    root = settings.vault_dir
    root.mkdir(parents=True, exist_ok=True)
    (root / "Map_of_the_Ascent.md").write_text("# Map\n\n## Index\n")
    (root / "forms.md").write_text("# The Forms\nThe Good, the True.\n")
    server = serve(settings, tmp_path, tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Hello."))
    developer = server.aura.toolbox.developer
    developer.container, developer.engines = FakeVaultContainer(tidy), ENGINES
    auth = {"Authorization": f"Bearer {TOKEN}"}
    asked = server.client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=auth)
    card = next(event["data"] for event in contract.events(asked) if event["event"] == "approval")
    stops, pressed, told = [], [], []
    run_task = developer.run_task

    def finished(key, task, engine, folder, vault, on_status=lambda s: None):  # Stop, as the engine's result exists
        result = run_task(key, task, engine, folder, vault, on_status=on_status)
        stop = threading.Thread(target=lambda: stops.append(server.client.post("/v1/stop", json={}, headers=auth).json()))
        stop.start()
        told.append(server.client.app.state.lifecycle.current.cancel.wait(WAIT_S))  # checked below, where a failure reads plainly
        pressed.append(stop)
        return result

    monkeypatch.setattr(developer, "run_task", finished)
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 300)  # the changes' card is over the cap
    server.exchange("approval-stopped-said", "Allow, then a stop that found finished work it had to drop: the allowed "
                    "Developer's changes were too large to show for approval. The stream ends `stopped`, one `text` "
                    "event that says what was dropped and why, then `done`, as in `chat-stopped-said`; here `tools` "
                    "and `partial` are those of a turn in which work ran. The text is the turn's reply and the "
                    "conversation keeps it. After it a client asks what waits, as after any stopped turn.",
                    "POST", "/v1/approvals", {"approvals": [True], "approval_id": card["approval_id"]})
    assert told == [True], "the running turn was not told to stop while the Developer's result was in hand"
    joined(pressed[0])
    events = kept("approval-stopped-said")["response"]["events"]
    assert [event["event"] for event in events][-3:] == ["stopped", "text", "done"]
    assert events[-3]["data"]["partial"] is True and events[-3]["data"]["tools"] > 0 and stops[0]["stopped"] is True
    assert events[-2]["data"] == {"text": brain.CHANGES_TOO_LARGE_REPLY}
    assert server.client.get("/v1/approvals/pending", headers=auth).json() == {"pending": None}
    assert (root / "forms.md").exists() and sorted(settings.dev_dir.glob("v-*/work")) == []  # nothing written, nothing kept


def test_a_plan_and_a_step_of_it_each_wait_at_a_card(settings, tmp_path):
    import dataclasses

    settings = dataclasses.replace(settings, guided_path=True)
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    steps = [{"does": "Find notes on tides", "tool": "search_vault", "done_when": "listed"},
             {"does": "Save the note", "tool": "write_file", "done_when": "saved", "after": [1],
              "check": {"kind": "contains", "path": "Knowledge/tides-note.md", "text": "moon"}}]
    server = serve(settings, tmp_path, tool_turn(call("make_plan", goal="Write a note on tides", steps=steps)),
                   tool_turn(call("search_vault", query="tides")),
                   tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                   AIMessage("Saved it."))
    card = server.exchange("plan-card", "A turn that stops at a plan's card: one action, `make_plan`, which carries the plan "
                           "as checked (`plan`): its goal and its steps. It is answered as any card is, and Deny is the answer "
                           "when the person gives none. Nothing of the plan has run.",
                           "POST", "/v1/chat", {"text": "Make a plan for a note on tides."}, client=CARD)
    assert not (settings.vault_dir / "Knowledge" / "tides-note.md").exists()
    server.exchange("plan-step-card", "The plan is allowed and runs until a step needs the person: that step's card carries "
                    "which step of which plan it serves (`step`). A client that shows neither `plan` nor `step` still shows "
                    "the card and answers it by its id.", "POST", "/v1/approvals", answer(card, "allow"),
                    varies={"step.plan": contract.ID})
    assert not (settings.vault_dir / "Knowledge" / "tides-note.md").exists()


# ── the conversation and the saved chats, and what the server says of itself (W2, T3) ───────


def test_the_conversation_and_the_saved_chats(settings, tmp_path):
    server = serve(settings, tmp_path, AIMessage("Monday: the gym."))
    auth = {"Authorization": f"Bearer {TOKEN}"}
    talk = {"body.conversation": contract.ID, "messages.time": contract.TIME}
    saved = {"body.current": contract.ID, "chats.id": contract.ID, "chats.updated": contract.TIME, "chats.file": contract.TEXT}
    server.exchange("health", "What the app asks while it waits and watches: that the server is up, the model and whether it is "
                    "loaded, whether a turn runs or a card waits, and what needs attention. `vault` is the Vault's folder on "
                    "the server's machine.", "GET", "/v1/health")
    server.exchange("chat-capacity", "How much the person can write in the next message, for the model in use. `max_characters` "
                    "is null where Aura keeps no limit for the model; `transport_max_characters` always holds.",
                    "POST", "/v1/chat/capacity", {})
    assert server.client.post("/v1/chat", json={"text": "Plan my week."}, headers=auth).status_code == 200
    server.exchange("conversation", "The conversation as the server keeps it, which survives a restart: its messages as the "
                    "person saw them, the card that waits (`pending`, as in `approval-waiting`), and a note where a restart "
                    "cut a turn short.", "GET", "/v1/conversation", varies=talk)
    listed = server.exchange("chats-list", "The saved chats, newest first, and which one is open. `file` is the chat's file by "
                             "its path from the top of the Vault.", "GET", "/v1/chats", varies=saved)
    chat = listed.json()["current"]
    assert listed.json()["chats"][0]["id"] == chat and (settings.vault_dir / listed.json()["chats"][0]["file"]).is_file()
    server.exchange("chat-messages", "A saved chat's messages, read without opening it. Nothing changes.",
                    "GET", f"/v1/chats/{chat}/messages", written="/v1/chats/<id>/messages",
                    varies={"body.id": contract.ID, "messages.time": contract.TIME})
    server.exchange("chat-messages-unknown", "No saved chat has that id.", "GET", "/v1/chats/nope/messages")
    server.exchange("conversation-new", "A new conversation. The one being left is saved first. The answer is the status "
                    "alone, with no body.", "POST", "/v1/conversation/new", {})
    assert server.client.get("/v1/conversation", headers=auth).json()["messages"] == []
    server.exchange("chat-open", "A saved chat becomes the conversation again. The one being left is saved first. The answer is "
                    "the conversation, with every message of the saved chat.", "POST", "/v1/chats/open", {"id": chat},
                    varies={**talk, "request.body.id": contract.ID})
    server.exchange("chat-open-unknown", "No saved chat has that id: nothing is opened, and the conversation stays as it is.",
                    "POST", "/v1/chats/open", {"id": "nope"})
    server.exchange("chat-archive", "A saved chat is archived, or restored with `archived` false. Its messages don't change. "
                    "The answer is the list as it now is.", "POST", "/v1/chats/archive", {"id": chat, "archived": True},
                    varies={**saved, "request.body.id": contract.ID})
    server.exchange("chat-delete-unknown", "No saved chat has that id: nothing is deleted.", "POST", "/v1/chats/delete", {"id": "nope"})
    assert len(list((settings.vault_dir / "Chats").glob("*.md"))) == 1
    server.exchange("chat-delete", "A saved chat is deleted. Deleting the open one starts a new conversation. The answer is the "
                    "conversation as it now is.", "POST", "/v1/chats/delete", {"id": chat},
                    varies={**talk, "request.body.id": contract.ID})
    assert list((settings.vault_dir / "Chats").glob("*.md")) == []
    assert kept("conversation-new")["response"] == {"status": 204, "content_type": "", "body": None}
    assert kept("chat-messages")["request"]["path"] == "/v1/chats/<id>/messages"
    assert kept("chat-open-unknown")["request"]["body"] == {"id": "nope"}  # written as sent: being unknown is the point


# ── settings, the approved sites, the remote messages, and an agent's changes (W2, T3) ──────


def the_searches_a_session_asks_for(server, auth) -> None:
    """A search asked for by Aura's session under Claude Code (search under Claude Code, T2). Each waits for the
    person's own answer on a card; Allow lets that one query go, once, and approves no site."""
    import threading
    import time

    from test_web import HITS, Spy

    from aura.tools.egress import SEARCH_PRIVATE_NOTE, PermissionDenied

    search = server.aura.toolbox.search
    search._tavily, search._duckduckgo = None, Spy(HITS)
    server.exchange("searches-none", "The searches a session of Aura's is waiting to make. Here there are none.",
                    "GET", "/v1/web/searches")

    def asked(query: str) -> tuple[threading.Thread, dict]:
        out: dict = {}

        def run() -> None:
            try:
                out["result"] = search.search_asked(query, who="Trinity", timeout=5.0, stop=threading.Event())
            except PermissionDenied as e:
                out["refused"] = str(e)

        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.monotonic() + 3
        while not search.requests.pending() and time.monotonic() < deadline:
            time.sleep(0.01)
        return thread, out

    thread, out = asked("Qt 6 deployment guide")
    waiting = server.exchange("search-waiting", "One search waits: who asks (`who`), the query exactly as it would be sent, where it would go, "
        "and the line every such card carries (`note`), all in the server's words. A client shows the query whole and "
        "unchanged, with the note, and answers under the request's `id`. Nothing is sent until the person allows it. "
        "The answer a client gives when the person gives none is `allow` false.", "GET", "/v1/web/searches",
        varies={"pending.id": contract.ID},
        client={"default": "deny", "bound": "an answer names the request by its id", "remembered": "never: each search asks"})
    request = waiting.json()["pending"][0]
    assert request["note"] == SEARCH_PRIVATE_NOTE and request["query"] == "Qt 6 deployment guide"
    server.exchange("search-denied", "Deny: the search is refused and nothing is sent. The answer says only that it "
                    "was taken.", "POST", f"/v1/web/searches/requests/{request['id']}", {"allow": False},
                    written="/v1/web/searches/requests/<id>")
    thread.join(5)
    assert "refused" in out and search._duckduckgo.queries == []
    thread, out = asked("Qt 6 deployment guide")
    again = server.client.get("/v1/web/searches", headers=auth).json()["pending"][0]
    server.exchange("search-allowed", "Allow: that one query goes to the search service, once. No site is approved by "
                    "it, and the next search asks again.", "POST", f"/v1/web/searches/requests/{again['id']}", {"allow": True},
                    written="/v1/web/searches/requests/<id>")
    thread.join(5)
    assert "result" in out and search._duckduckgo.queries == ["Qt 6 deployment guide"]
    server.exchange("search-request-gone", "An answer to a search that no longer waits is refused: it was answered, "
                    "stopped, or it timed out.", "POST", "/v1/web/searches/requests/nope", {"allow": True})
    assert server.client.get("/v1/web/sites", headers=auth).json() == {"hosts": [], "pending": []}  # no site was approved


def test_the_approved_sites_the_remote_messages_and_the_chat_switch(settings, tmp_path):
    server = serve(settings, tmp_path)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    server.exchange("sites-none", "The sites the person approved for reading, and the requests to read one that wait for an "
                    "answer. Here there are none of either.", "GET", "/v1/web/sites")
    server.aura.toolbox.reading.sites.approve("example.com", by="user")
    server.exchange("sites-one", "One approved site, by its host. A site is approved on a card, never by this route.",
                    "GET", "/v1/web/sites")
    server.exchange("site-request-gone", "An answer to a request that no longer waits is refused: it was answered, stopped, "
                    "or it timed out. The answer a client gives when the person gives none is `allow` false.",
                    "POST", "/v1/web/sites/requests/nope", {"allow": True})
    server.exchange("site-removed", "The person takes back a site's approval. It is safe to repeat.",
                    "DELETE", "/v1/web/sites/example.com")
    assert server.client.get("/v1/web/sites", headers=auth).json() == {"hosts": [], "pending": []}
    the_searches_a_session_asks_for(server, auth)
    server.exchange("messages-none", "The messages that came in from the connections (Slack, Discord) since the server "
                    "started. `latest` is the newest one's number. With `after` a client asks for those newer than a number, "
                    "and with `wait` (seconds, 25 at most) the server holds the answer until one comes.", "GET", "/v1/messages")
    server.aura.toolbox.live.inbox.add("Slack", "#aura-chat", "Sam", "Lunch at noon?", "channel")
    server.exchange("messages-one", "One message: where it came from, who wrote it, its text, its kind (`dm`, `mention`, "
                    "`channel`, or `reply` for an answer Aura couldn't post) and when (`at`, seconds since 1970).",
                    "GET", "/v1/messages", varies={"messages.at": contract.SECONDS})
    switch = {"enabled": True, "channel": "aura-chat"}
    server.exchange("connection-chat-refused", "Talking to Aura from a connection is switched on and off here, with the "
                    "channel where every message of the person's is for her. Only Slack has it. A client always sends the "
                    "channel: the server keeps the one it is given, and given none it puts `aura-chat` in its place.",
                    "PUT", "/v1/connections/google/chat", switch)
    server.exchange("connection-chat-not-ready", "It can't be switched on before the connection's live messages are set up.",
                    "PUT", "/v1/connections/slack/chat", switch)
    assert kept("site-request-gone")["response"]["status"] == 409 and kept("messages-one")["response"]["body"]["latest"] == 1


def test_an_agents_change_shown_flagged_undone_and_edited(settings, tmp_path):
    import hashlib

    from aura.audit import acting_as

    server = serve(settings, tmp_path)
    vault = server.aura.toolbox.vault
    with acting_as("aura"):
        vault.write("notes/a.md", "one\n")
        vault.write("notes/a.md", "Aura's version\n", overwrite=True)
    one = {"change.ts": contract.TIME, "change.id": contract.ID, "change.prev": contract.ID}
    listed = server.exchange("changes-list", "What Aura and her agents changed in the Vault, newest first: the file, what "
                             "kind of change, who made it, and the file's fingerprint before and after. `flag` is the "
                             "person's note where they marked one as wrong, and `followed_by` says where one was undone or "
                             "edited since.", "GET", "/v1/changes",
                             varies={"changes.ts": contract.TIME, "changes.id": contract.ID, "changes.prev": contract.ID})
    change, first = (entry["id"] for entry in listed.json()["changes"])
    server.exchange("change-one", "One change, with the file's earlier content and what it holds now.",
                    "GET", f"/v1/changes/{change}", written="/v1/changes/<id>", varies=one)
    server.exchange("change-unknown", "No change has that id.", "GET", "/v1/changes/nope")
    server.exchange("change-undo-newer", "An undo over a later change is refused until the person has seen what the file "
                    "holds now: the answer carries it with its fingerprint, and the undo is sent again with that "
                    "fingerprint as `confirm_sha256`.", "POST", f"/v1/changes/{first}/undo", {}, written="/v1/changes/<id>/undo")
    assert (settings.vault_dir / "notes/a.md").read_text() == "Aura's version\n"
    server.exchange("change-flag", "The person marks a change as wrong, with a note. No file changes.",
                    "POST", f"/v1/changes/{change}/flag", {"note": "Not what I asked for."}, written="/v1/changes/<id>/flag",
                    varies={"body.flagged": contract.ID})
    server.exchange("change-undo", "The person undoes a change: the file holds its earlier content again, exactly.",
                    "POST", f"/v1/changes/{change}/undo", {}, written="/v1/changes/<id>/undo")
    assert (settings.vault_dir / "notes/a.md").read_text() == "one\n"
    with acting_as("aura"):
        vault.write("notes/a.md", "Aura's second version\n", overwrite=True)
    again = server.client.get("/v1/changes", headers={"Authorization": f"Bearer {TOKEN}"}).json()["changes"][0]["id"]
    seen = hashlib.sha256(b"Aura's second version\n").hexdigest()
    server.exchange("change-edit", "The person saves their own version over a change. `expected_sha256` is the fingerprint "
                    "of the content they opened, so nothing written since is overwritten unseen.",
                    "POST", f"/v1/changes/{again}/edit", {"content": "mine\n", "expected_sha256": seen},
                    written="/v1/changes/<id>/edit")
    server.exchange("change-edit-stale", "The file changed after the person opened it: the edit is refused, and the answer "
                    "carries what the file holds now with its fingerprint.",
                    "POST", f"/v1/changes/{again}/edit", {"content": "x\n", "expected_sha256": seen},
                    written="/v1/changes/<id>/edit")
    assert (settings.vault_dir / "notes/a.md").read_text() == "mine\n"


# ── Settings: Permissions, the connections, custom servers, the cloud model (T2) ────────────


def test_permissions_the_list_a_change_and_a_floor(settings, tmp_path):
    server = serve(settings, tmp_path)

    def two_families(body: dict) -> dict:
        return {**body, "families": [family for family in body["families"] if family["family"] in ("Files", "Web")]}

    server.exchange("permissions-list", "Every capability by family, with the user's setting, its default, the choices it has and "
                    "why a choice is locked. The example shows two of the families, Files and Web; the others have the same rows.",
                    "GET", "/v1/permissions", shown=two_families)
    server.exchange("permissions-change", "The user changes settings. The answer is what changed, then the list as it now is "
                    "(two families shown, as above). It applies from Aura's next turn.",
                    "PUT", "/v1/permissions", {"changes": [{"capability": "read_page", "setting": "off"}]}, shown=two_families)
    server.exchange("permissions-floor-refused", "A capability that writes, sends or runs something always asks first: making it "
                    "allowed is refused, and nothing changes.",
                    "PUT", "/v1/permissions", {"changes": [{"capability": "write_file", "setting": "allowed"}]})


def test_the_connections_the_list_one_and_the_refusals(settings, tmp_path):
    server = serve(settings, tmp_path)

    def google_and_slack(body: list) -> list:
        return [connection for connection in body if connection["id"] in ("google", "slack")]

    server.exchange("connections-list", "The connections, each with its state, its services and which of its credentials are set. "
                    "Never a secret or a token. The example shows two of them, Google and Slack.",
                    "GET", "/v1/connections", shown=google_and_slack)
    server.exchange("connection-one", "One connection, as it is in the list.", "GET", "/v1/connections/google")
    server.exchange("connection-unknown", "No connection has that name.", "GET", "/v1/connections/nope")
    server.exchange("connection-connect-refused", "A sign-in can't start before the connection's credentials are set.",
                    "POST", "/v1/connections/google/connect", {"services": ["gmail"]})
    server.exchange("connection-check-refused", "A connection that isn't connected can't be checked.",
                    "POST", "/v1/connections/google/check", {})
    server.exchange("connection-disconnect", "Disconnecting answers with the connection as it now is. It is safe to repeat.",
                    "POST", "/v1/connections/google/disconnect", {})


def test_a_custom_server_from_its_address_to_its_removal(settings, tmp_path):
    import threading
    import time

    import httpx
    from mcp_fakes import PUBLIC, URL, FakeServer, resolver

    from aura.connections import mcp_host

    server = serve(settings, tmp_path)
    aura, listed, fake = server.aura, threading.Event(), FakeServer()

    def connect(record, token):  # the stand-in server answers once the first answer has been recorded
        listed.wait(10)
        return mcp_host.Session(record.url, token=token, inner=httpx.MockTransport(fake), resolve=resolver(PUBLIC))

    aura.toolbox.mcp.connect = connect
    review = {"body.id": contract.ID, "reviews.id": contract.ID, "request.body.task": contract.ID}
    # How far the review has come when the first answer is written depends on which thread ran first.
    begun = {**review, "body.progress": contract.NUMBER, "body.phase": contract.TEXT, "body.message": contract.TEXT}
    server.exchange("custom-servers-none", "The custom servers: those approved or paused, and the reviews that wait.", "GET", "/v1/mcp")
    server.exchange("custom-server-add-refused", "A server's id is a short lower-case word. Anything else is refused before the "
                    "server is asked anything.", "POST", "/v1/mcp", {"id": "Bad Id", "name": "Acme Notes", "url": URL})
    added = server.exchange("custom-server-add", "The user adds a server by its address. The answer is its review, just begun: "
                            "the server's own list of tools is audited, and nothing is approved here. The optional `token` field "
                            "is not part of the contract yet (the design's section 5).",
                            "POST", "/v1/mcp", {"id": "acme", "name": "Acme Notes", "url": URL}, varies=begun)
    listed.set()
    for _ in range(1000):
        if server.client.get("/v1/mcp", headers={"Authorization": f"Bearer {TOKEN}"}).json()["reviews"][0]["stage"] != "auditing":
            break
        time.sleep(0.01)
    server.exchange("custom-servers-review", "A review that waits for the user: the audit's report and the Connection Card, with "
                    "each tool the server offers and its arguments.", "GET", "/v1/mcp", varies=review)
    server.exchange("custom-server-approved", "The user approves, naming the tools to keep. They load at Aura's next turn, and "
                    "each call asks first.", "POST", "/v1/mcp/acme/decide",
                    {"task": added.json()["id"], "approve": True, "tools": ["echo"]}, varies=review)
    server.exchange("custom-servers-one", "An approved server in the list: its tools as approved, and that it has a credential or "
                    "none, never what it is.", "GET", "/v1/mcp")
    server.exchange("custom-server-unknown", "No custom server has that id.", "DELETE", "/v1/mcp/nope")
    server.exchange("custom-server-removed", "Removing a server ends its session and removes its token.", "DELETE", "/v1/mcp/acme")


def test_the_cloud_model_the_list_a_change_and_the_refusals(settings, tmp_path):
    server = serve(settings, tmp_path)
    listed = server.exchange("models-list", "Which model has each role, and the models that can be chosen. The lists of names "
                             "differ by machine and by account, so each is written as <names>.", "GET", "/v1/models")
    roles = {**listed.json()["roles"], "chat": {"provider": "anthropic", "model": "claude-example"}}
    server.exchange("models-change", "The user gives a role a model. The answer is the list as it now is.",
                    "PUT", "/v1/models", {"roles": roles})
    server.exchange("models-change-refused", "Every role needs a model: a change that leaves one out is refused, and nothing changes.",
                    "PUT", "/v1/models", {"roles": {role: choice for role, choice in roles.items() if role != "chat"}})
    server.exchange("models-sync-refused", "The list of cloud models is refreshed only when asked, and only with an Anthropic key.",
                    "POST", "/v1/models/sync-cloud", {})


def test_the_developers_the_coding_engine_the_persona_and_freeing_memory(settings, tmp_path, monkeypatch):
    class Unloads:
        def __init__(self, *_):
            pass

        def warm(self) -> bool:
            return True

    # Never the machine's own Ollama: a test must not unload the models of whoever runs it.
    monkeypatch.setattr("aura.server.loaded_ollama_models", lambda _settings: [MODEL])
    monkeypatch.setattr("aura.server.ModelKeeper", Unloads)
    server = serve(settings, tmp_path)
    developer = server.aura.toolbox.developer
    # Whether Docker runs, and whether Codex is signed in, differ by machine. The examples show a
    # machine where Docker answers and neither Developer is signed in.
    developer.container.problem = lambda: None
    developer.engines["codex"].home = tmp_path / "codex"
    developer.models.codex_home = tmp_path / "codex"  # and its list of models is the one Aura keeps, not this machine's
    listed = server.exchange("developers-list", "The two Developers (Claude Code and Codex): whether each can run and why not, its "
                             "last account check, and the model and effort it runs on for the chat and for Create.",
                             "GET", "/v1/developer")
    claude = next(engine for engine in listed.json()["engines"] if engine["name"] == "claude")
    model = claude["models"][-1]
    server.exchange("developer-model", "The user picks the model and effort one Developer runs on. The answer is that Developer "
                    "as it now is.", "PUT", "/v1/developer/claude/model", {"model": model["id"], "effort": model["efforts"][0], "scope": "chat"})
    server.exchange("developer-model-refused", "A model the Developer doesn't offer is refused, and nothing changes.",
                    "PUT", "/v1/developer/claude/model", {"model": "no-such-model", "effort": "medium", "scope": "chat"})
    server.exchange("developer-unknown", "There are two Developers, by name.", "PUT", "/v1/developer/other/model",
                    {"model": model["id"], "effort": model["efforts"][0], "scope": "chat"})
    server.exchange("developer-check-not-signed-in", "An account check of a Developer that isn't signed in answers 200 with why "
                    "in `problem` and `check_message`: only a status of 409 is a refusal.", "POST", "/v1/developer/claude/check", {},
                    varies={"body.checked_at": contract.TIME})
    server.exchange("developer-check-unknown", "A check names one of the two Developers.", "POST", "/v1/developer/other/check", {})
    server.exchange("coding-engine-change", "The user picks which Developer takes code-change requests. The answer is the "
                    "models list as it now is.", "PUT", "/v1/models/coding-engine", {"engine": "codex"})
    server.exchange("persona", "Who Aura is to the user: her name, tone and constraints, and how often they were changed.",
                    "GET", "/v1/persona")
    server.exchange("persona-reset", "The user puts the persona back to its default. The answer is the persona as it now is.",
                    "POST", "/v1/persona/reset", {})
    server.exchange("models-unload", "The user frees memory: every local model held in memory is unloaded, and named. Roles "
                    "and settings stay; the next message loads its model again.", "POST", "/v1/models/unload", {})


def test_a_create_session_from_the_list_to_its_stop(settings, tmp_path, monkeypatch):
    """The HOL Terminal's first exchanges: what can be started, a start, the terminal read, a shell
    command, a message to Create, and the stop. Docker and the Developer are stood in for: the
    examples hold the exchange, and the containers have tests of their own."""
    import aura.server as server_module
    from aura.developer.container import RunOutcome
    from aura.developer.engines import ClaudeCode, Codex
    from aura.hol import BUILTIN_NAME, HolManager

    class Shell:
        """The terminal's container: its lines are kept, and read from a place in them."""

        def __init__(self, *_, **__):
            self.lines: list[str] = []
            self.running = False

        def _view(self, after: int = 0) -> dict:
            return {"id": "terminal-1", "running": self.running, "output": self.lines[after:], "next": len(self.lines)}

        def start(self, name):
            self.running, self.lines = True, ["aura@hol:/vault/Aura$ "]
            return self._view()

        def status(self, terminal_id, after):
            if terminal_id != "terminal-1":
                raise server_module.HolTerminalError("This HOL terminal is not running.")
            return self._view(after)

        def send(self, terminal_id, command):
            self.lines += [command, "notes.md", "aura@hol:/vault/Aura$ "]
            return self._view()

        def stop(self, terminal_id):
            self.status(terminal_id, 0)
            self.running = False
            return self._view()

        def stop_all(self):
            self.running = False

    class Create:
        def problem(self):
            return None

        def run(self, engine, workspace, run_dir, prompt, budget, timeout, on_event, stop, workspace_read_only=False,
                extra_read_only_mount=None):
            return RunOutcome(exit_code=0, ok=True, result="I read the note and changed nothing.")

    project = settings.project_sandbox_dir
    project.mkdir(parents=True)
    (project / "notes.md").write_text("A note.\n", encoding="utf-8")
    session = {"name": BUILTIN_NAME, "purpose": "Plan, build and review a change with the user.", "runner": "Create",
               "prompt": "Run the session.", "version": "1.0.0"}
    monkeypatch.setattr(server_module, "HolTerminal", Shell)
    monkeypatch.setattr(HolManager, "sessions", lambda self: [dict(session)])
    monkeypatch.setattr(HolManager, "ensure_builtin_candidate", lambda self: None)
    monkeypatch.setattr(HolManager, "start", lambda self, name, model, effort: {
        "session": name, "working_directory": str(project), "model": model, "effort": effort, "prompt": session["prompt"],
        "output": ["Approved session started in a disposable, no-network container."]})
    monkeypatch.setattr(ClaudeCode, "problem", lambda self, secrets: None)
    monkeypatch.setattr(Codex, "problem", lambda self, secrets: "Sign in to Codex first (run `codex login` in Terminal).")
    server = serve(settings, tmp_path)
    server.aura.toolbox.developer.container = Create()
    # Codex's models are read from its own folder on the machine, which Codex itself rewrites: the
    # examples show a machine with none there, so the list is the one Aura keeps.
    server.aura.toolbox.developer.models.codex_home = tmp_path / "codex"

    def lead(body: dict) -> dict:
        """Create's state is long (its agents, tasks, events and threads, each with its times). The
        examples show the part a client needs to run a session: who leads and what it may do, the
        budget, the belief level, and whether files are held or the next turn is read-only."""
        return {**body, "neo": {key: body["neo"][key] for key in ("lead", "budget", "belief", "held", "plan_only")}}

    listed = server.exchange("hol-list", "What can be started in the HOL Terminal: the approved sessions, the Developers that can be "
                             "Create and why one can't, the models, the save points, and `snapshot`, which a start sends back so "
                             "that it is never made against an older list.", "GET", "/v1/hol", varies={"body.snapshot": contract.ID})
    snapshot = listed.json()["snapshot"]
    server.exchange("hol-start-stale", "A start made against an older list is refused, and nothing starts.",
                    "POST", f"/v1/hol/{BUILTIN_NAME}/start", {"snapshot": "0" * 64, "engine": "claude"})
    server.exchange("hol-start", "The user launches a session with Claude Code as Create. The answer holds the terminal, by its id, "
                    "and the part of Create's state (`neo`) a client needs to run the session; the rest of it isn't shown.",
                    "POST", f"/v1/hol/{BUILTIN_NAME}/start", {"snapshot": snapshot, "engine": "claude"},
                    varies={"request.body.snapshot": contract.ID}, shown=lead)
    server.exchange("hol-terminal", "The terminal read from a place in its output: `after` is the `next` of the last read, and "
                    "only the lines since come back.", "GET", "/v1/hol/terminals/terminal-1?after=1")
    server.exchange("hol-terminal-unknown", "A terminal that isn't running is not found.", "GET", "/v1/hol/terminals/other?after=0")
    server.exchange("hol-command", "A line typed into the container's shell. The answer is the terminal from its start.",
                    "POST", "/v1/hol/terminals/terminal-1/command", {"command": "ls"})
    server.exchange("hol-message", "A message to Create. Its reply doesn't stream: the answer comes when Create's turn ends, "
                    "which can take hours, and holds what was said, the file changes that wait for the user, and the same "
                    "part of Create's state as a start shows.",
                    "POST", "/v1/hol/terminals/terminal-1/message", {"message": "Read notes.md and tell me what it says."}, shown=lead)
    server.exchange("hol-stop", "The user ends the session. The answer is the terminal, no longer running.",
                    "POST", "/v1/hol/terminals/terminal-1/stop", {})
    server.exchange("hol-message-stopped", "A message to a session that has ended is refused.",
                    "POST", "/v1/hol/terminals/terminal-1/message", {"message": "Are you there?"})


# ── the folder, and what may be in it ───────────────────────────────────────────────────────


def test_the_folder_holds_exactly_the_examples_named_here_and_each_is_held_once():
    assert {file.stem for file in contract.CONTRACT.glob("*.json")} == EXAMPLES
    assert [file.name for file in contract.CONTRACT.iterdir() if file.suffix != ".json"] == ["core.toml"]
    for name in EXAMPLES:
        assert SOURCE.count(f'exchange("{name}"') == 1, f"'{name}' must be held by exactly one exchange"
        assert kept(name)["name"] == name and len(kept(name)["about"]) > 20


def test_no_example_holds_a_secret_a_path_or_anything_of_the_users():
    for file in contract.CONTRACT.glob("*.json"):
        text = file.read_text()
        assert TOKEN not in text and KEY not in text and "tvly-" not in text and "sk-ant-" not in text and "xoxb-" not in text, file.name
        assert not any(place in text for place in contract.MACHINE_PATHS), file.name
        assert kept(file.stem)["request"]["headers"].get("Authorization", contract.TOKEN_WORD) == contract.TOKEN_WORD


def test_a_stored_key_or_the_token_in_an_answer_is_refused_not_written(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(contract, "CONTRACT", tmp_path / "contract")
    monkeypatch.setenv(contract.SWITCH, "1")
    server = serve(settings, tmp_path)
    for secret in (KEY, TOKEN):
        with pytest.raises(ContractError, match="a token or a key"):
            server.hold("leak", {"name": "leak", "response": {"body": {"note": f"the key is {secret}"}}})
    with pytest.raises(ContractError, match="a path of this machine"):
        server.hold("path", {"name": "path", "response": {"body": {"vault": "/Users/someone/Documents/Aura_Vault"}}})
    assert not (tmp_path / "contract").exists()


def test_only_a_temporary_vault_is_ever_recorded_from(settings, tmp_path):
    client = serve(settings, tmp_path).client
    with pytest.raises(ContractError, match="temporary Vault only"):
        Recorder(client, TOKEN, tmp_path / "elsewhere", settings.vault_dir)
    with pytest.raises(ContractError, match="temporary Vault only"):
        Recorder(client, TOKEN, tmp_path, Path.home() / "Documents" / "Aura_Vault")
    assert contract.stable({"vault": f"{tmp_path}/vault", "said": "kept"}, tmp_path) == {"vault": "<tmp>/vault", "said": "kept"}


# ── the routes: contract/v1/core.toml (T2) ──────────────────────────────────────────────────

CORE = tomllib.loads((contract.CONTRACT / "core.toml").read_text())
LISTS = ("core", "held", "later", "outside")


def listed(name: str) -> list[str]:
    return list(CORE["core"]) if name == "core" else CORE[name]["routes"]


def matches(route: str, method: str, path: str) -> bool:
    """Whether a request is one to `route` ("GET /v1/connections/{connection_id}")."""
    verb, template = route.split(" ", 1)
    return verb == method and re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path) is not None


def forbidden(path: str, stems: list[str]) -> bool:
    """Whether a route's path holds one of the stems no route may have, anywhere but in a parameter's
    own name: `releas` finds release, released and releaseHold. A word that only happens to hold one
    (a threshold) trips it too, and is then renamed: the check errs on that side."""
    return any(stem in re.sub(r"\{[^}]*\}", "", path).lower() for stem in stems)


def test_every_limit_on_size_comes_from_the_contracts_one_number():
    """The longest line a client reads, and so the largest card the server raises (Aura's review,
    2026-12-26). The server's cap is this number less 1 KiB of room for what the mirror feed adds to
    a card's line (Aura's ruling on packet 11); each client's tests hold its own constant to the
    same line of core.toml, so none of the three can drift from the others."""
    from aura import brain

    assert CORE["limits"]["longest_line_bytes"] == 16 * 1024 * 1024 == brain.CARD_LINE_MAX_BYTES
    assert brain.CARD_CAP_BYTES == CORE["limits"]["longest_line_bytes"] - 1024  # derived, not a second number
    assert set(CORE["limits"]) == {"why", "longest_line_bytes"}  # one number: a second one is a second thing to keep level
    windows = (contract.CONTRACT.parents[1] / "windows" / "Aura.Core" / "Events.cs").read_text()
    assert "public const int Longest = 16 * 1024 * 1024;" in windows
    mac = (contract.CONTRACT.parents[1] / "app" / "Sources" / "AuraKit" / "Protocol.swift").read_text()
    assert "public static let longest = 16 * 1024 * 1024" in mac


def misplaced(served: set[str], lists: dict[str, list[str]]) -> list[str]:
    """What is wrong between the routes the server has and the four lists: a route in two lists (or
    twice in one), one the server has that no list names, one a list names that the server doesn't have."""
    everything = [route for routes in lists.values() for route in routes]
    return ([f"listed twice: {route}" for route in sorted(set(everything)) if everything.count(route) > 1]
            + [f"in no list: {route}" for route in sorted(served - set(everything))]
            + [f"listed, and the server has no such route: {route}" for route in sorted(set(everything) - served)])


def test_every_route_the_server_has_is_in_exactly_one_list(settings, tmp_path):
    app = serve(settings, tmp_path).client.app
    served = {f"{method} {route.path}" for route in app.routes for method in (getattr(route, "methods", None) or ())
              if method not in ("HEAD", "OPTIONS")}
    lists = {name: listed(name) for name in LISTS}
    assert misplaced(served, lists) == []
    # Each route has one method and so one line. One with none (a WebSocket, a mounted app) would be in
    # no list at all: there is none, and one that is added fails here until the lists have a place for it.
    assert [route.path for route in app.routes if not getattr(route, "methods", None)] == []
    assert len(served) == len(app.routes)
    # And the check itself: each of the three ways a list can be wrong is named.
    gone, new = "GET /v1/status", "POST /v1/something/new"
    assert misplaced(served - {gone}, lists) == [f"listed, and the server has no such route: {gone}"]
    assert misplaced(served | {new}, lists) == [f"in no list: {new}"]
    assert misplaced(served, {**lists, "later": [*lists["later"], gone]}) == [f"listed twice: {gone}"]
    assert set(CORE) == {*LISTS, "never", "limits"} and all(len(CORE[name]["why"]) > 60 for name in (*LISTS[1:], "never", "limits"))
    # Aura's rulings of 2026-12-26: settings is all that still waits to be recorded, and attaching files and
    # staging a site are outside the first release, so no second client may rely on either.
    assert lists["later"] == ["GET /v1/settings"]
    assert {"POST /v1/chat/attach", "POST /v1/web/stage-site"} <= set(lists["outside"])


def test_every_core_route_has_its_examples_and_every_example_its_route():
    named = [name for names in CORE["core"].values() for name in names]
    assert sorted(named) == sorted(EXAMPLES) and all(CORE["core"].values())  # each example under one route, no route without one
    for route, names in CORE["core"].items():
        for name in names:
            request = kept(name)["request"]
            assert matches(route, request["method"], request["path"]), f"'{name}' is listed under {route} and asks {request['method']} {request['path']}"
    # What waits for the design's section 5 has no example: neither a held route, nor a held field of a core one.
    for field in CORE["held"]["fields"]:
        route, _, key = field.partition(": ")
        assert route in CORE["core"] and all(key not in (kept(name)["request"]["body"] or {}) for name in CORE["core"][route]), field
    assert matches("GET /v1/connections/{connection_id}", "GET", "/v1/connections/google")
    assert not matches("GET /v1/connections/{connection_id}", "GET", "/v1/connections/google/check")
    assert not matches("GET /v1/connections/{connection_id}", "POST", "/v1/connections/google")


def test_no_route_places_or_releases_a_hold_or_enrols_an_owner(settings, tmp_path):
    stems = CORE["never"]["stems"]
    assert stems == ["hold", "releas", "enrol", "owner"]
    for route in serve(settings, tmp_path).client.app.routes:
        assert not forbidden(route.path, stems), f"{route.path}: a hold and an owner are never reached by a route"
    for path in ("/v1/holds", "/v1/security/cases/{case_id}/release", "/v1/hold-release", "/v1/owner/enrol", "/v1/security/unhold",
                 "/v1/security/cases/{case_id}/released", "/v1/owners", "/v1/cases/{case_id}:release", "/v1/security/releaseHold",
                 "/v1/enrollment", "/v1/Owner", "/v1/cases/{case_id}/enrolled"):
        assert forbidden(path, stems), path
    for path in ("/v1/hol/kept/{session_id}/decide", "/v1/security/cases", "/v1/hol/terminals/{terminal_id}/send-back",
                 "/v1/tasks/{release_id}", "/v1/web/sites/{host}"):  # a parameter's own name is not a word of the path
        assert not forbidden(path, stems), path


# ── reading and writing ─────────────────────────────────────────────────────────────────────


def test_a_normal_run_writes_nothing_and_recording_is_asked_for_in_so_many_words(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(contract, "CONTRACT", tmp_path / "contract")
    for value in (None, "", "0", "true", "yes"):
        monkeypatch.delenv(contract.SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(contract.SWITCH, value)
        assert not contract.recording()
        with pytest.raises(ContractError, match="no recorded example"):
            serve(settings, tmp_path).exchange("probe", "x", "GET", "/v1/status")
        assert not (tmp_path / "contract").exists()
    monkeypatch.setenv(contract.SWITCH, "1")
    serve(settings, tmp_path).exchange("probe", "x", "GET", "/v1/status")
    assert json.loads((tmp_path / "contract" / "probe.json").read_text())["response"]["status"] == 200
    monkeypatch.delenv(contract.SWITCH)
    serve(settings, tmp_path).exchange("probe", "x", "GET", "/v1/status")  # and now it is held to what was written


# ── the rules bite: each of these is the comparison failing on a change that matters ────────


def changed(name: str, change) -> dict:
    example = copy.deepcopy(kept(name))
    change(example)
    return example


def test_a_card_whose_default_became_allow_fails():
    # Deny as the default is a value, not a type: a comparison of shapes would pass this (Aura's review).
    assert kept("approval-card")["client"]["default"] == "deny"
    with pytest.raises(ContractError, match="no longer matches"):
        contract.compare("approval-card", changed("approval-card", lambda e: e["client"].update(default="allow")), kept("approval-card"))
    with pytest.raises(ContractError):  # nor may the two answers change places
        contract.compare("approval-card", changed("approval-card", lambda e: e["client"]["answers"].update(
            deny=e["client"]["answers"]["allow"], allow=e["client"]["answers"]["deny"])), kept("approval-card"))
    with pytest.raises(ContractError):  # nor an answer lose the card's id
        contract.compare("approval-card", changed("approval-card", lambda e: e["client"]["answers"]["deny"].pop("approval_id")),
                         kept("approval-card"))
    # The recorded answers are the contract's own, each with the id of the card it answers.
    for name, decision in (("approval-denied", "deny"), ("approval-allowed", "allow")):
        assert kept(name)["request"]["body"] == kept("approval-card")["client"]["answers"][decision] == {
            "approvals": [decision == "allow"], "approval_id": "<id>"}
    stale = kept("approval-stale")["response"]
    assert stale["status"] == 409 and stale["body"]["stale"] is True and stale["body"]["pending"]["approval_id"] == "<id>"
    # The stale answer's own id is the wrong one, written as sent: as <id> it would read like a valid Allow (Aura's review).
    sent = kept("approval-stale")["request"]["body"]["approval_id"]
    assert sent == "a-0123456789abcdef" and sent != "<id>"
    # An answer that names no card: refused as a body the route doesn't take, and the card still waits.
    unnamed = kept("approval-no-id")
    assert "approval_id" not in unnamed["request"]["body"] and unnamed["response"]["status"] == 422
    assert unnamed["response"]["body"]["detail"][0]["loc"] == ["body", "approval_id"]
    assert kept("approval-waiting")["response"]["body"]["pending"]["approval_id"] == "<id>"
    assert kept("approval-none-waiting")["response"]["body"] == {"pending": None}
    contract.compare("approval-card", kept("approval-card"), kept("approval-card"))


@pytest.mark.parametrize(("name", "what", "change"), [
    ("chat-turn", "the order of events", lambda e: e["response"]["events"].reverse()),
    ("chat-turn", "an event's name", lambda e: e["response"]["events"][0].update(event="engine")),
    ("chat-turn", "an event left out", lambda e: e["response"]["events"].pop()),
    ("chat-turn", "a field that isn't on the list of those that vary", lambda e: e["response"]["events"][0]["data"].update(model="another")),
    ("chat-turn", "a new field", lambda e: e["response"]["events"][2]["data"].update(tone="warm")),
    ("approval-card", "an action's wording", lambda e: e["response"]["events"][2]["data"]["actions"][0].update(description="make it")),
    ("approval-denied", "the fixed denial line", lambda e: e["response"]["events"][1]["data"].update(text="Denied.")),
    ("chat-failed", "the failure's words", lambda e: e["response"]["events"][2]["data"].update(message="OSError: No space left")),
    ("chat-failed", "the end after a failure", lambda e: e["response"]["events"].pop()),
    ("chat-stopped", "the stop's name", lambda e: e["response"]["events"][2].update(event="cancelled")),
    ("chat-stopped-said", "the words after a stop", lambda e: e["response"]["events"][3]["data"].update(text="Stopped.")),
    ("chat-stopped-said", "the words coming before the stop", lambda e: e["response"]["events"].insert(2, e["response"]["events"].pop(3))),
    ("chat-stopped-said", "the words left out", lambda e: e["response"]["events"].pop(3)),
    ("approval-stopped-said", "the words left out", lambda e: e["response"]["events"].pop(-2)),
    ("approval-stopped-said", "a stop in which nothing ran", lambda e: e["response"]["events"][-3]["data"].update(partial=False)),
    ("chat-stopped", "whether anything had run", lambda e: e["response"]["events"][2]["data"].update(partial=True)),
    ("stop-running", "that the turn was stopped", lambda e: e["response"]["body"].update(stopped=False)),
    ("stop-running", "how the turn ended", lambda e: e["response"]["body"]["turn"].update(state="done")),
    ("stop-running", "a stop that names no turn", lambda e: e["request"]["body"].pop("turn_id")),
    ("plan-card", "a step's id", lambda e: e["response"]["events"][2]["data"]["actions"][0]["plan"]["steps"][0].update(id="s9")),
    ("plan-card", "the plan left out", lambda e: e["response"]["events"][2]["data"]["actions"][0].pop("plan")),
    ("plan-card", "the default", lambda e: e["client"].update(default="allow")),
    ("health", "whether a turn runs", lambda e: e["response"]["body"].update(busy=True)),
    ("health", "a field left out", lambda e: e["response"]["body"].pop("awaiting_approval")),
    ("chat-capacity", "a number's type", lambda e: e["response"]["body"].update(transport_max_characters="64000")),
    ("conversation", "who said a message", lambda e: e["response"]["body"]["messages"][1].update(role="user")),
    ("conversation", "the card that waits", lambda e: e["response"]["body"].update(pending={})),
    ("conversation-new", "the status", lambda e: e["response"].update(status=200)),
    ("conversation-new", "an answer with a body", lambda e: e["response"].update(body={})),
    ("chats-list", "whether a chat is archived", lambda e: e["response"]["body"]["chats"][0].update(archived=True)),
    ("chat-archive", "what was asked", lambda e: e["request"]["body"].update(archived=False)),
    ("chat-messages", "the path", lambda e: e["request"].update(path="/v1/chats/<id>")),
    ("chat-open-unknown", "the status", lambda e: e["response"].update(status=200)),
    ("chat-delete", "the conversation it leaves", lambda e: e["response"]["body"]["messages"].append({"role": "user", "text": "x"})),
    ("sites-one", "which site is approved", lambda e: e["response"]["body"]["hosts"].append("other.example")),
    ("site-request-gone", "the status", lambda e: e["response"].update(status=200)),
    ("search-waiting", "the query as shown", lambda e: e["response"]["body"]["pending"][0].update(query="Qt 6")),
    ("search-waiting", "the private line", lambda e: e["response"]["body"]["pending"][0].update(note="")),
    ("search-waiting", "the default answer", lambda e: e["client"].update(default="allow")),
    ("search-request-gone", "the status", lambda e: e["response"].update(status=200)),
    ("messages-one", "who wrote a message", lambda e: e["response"]["body"]["messages"][0].update(author="Aura")),
    ("messages-one", "a time's type", lambda e: e["response"]["body"]["messages"][0].update(at="<time>")),
    ("connection-chat-refused", "the refusal's words", lambda e: e["response"]["body"].update(error="No.")),
    ("changes-list", "who made a change", lambda e: e["response"]["body"]["changes"][0].update(actor="user")),
    ("changes-list", "a fingerprint", lambda e: e["response"]["body"]["changes"][0].update(after_sha256="0" * 64)),
    ("change-one", "the earlier content", lambda e: e["response"]["body"].update(earlier="two\n")),
    ("change-undo-newer", "what the file holds now", lambda e: e["response"]["body"].pop("current_sha256")),
    ("change-undo", "the method", lambda e: e["request"].update(method="GET")),
    ("change-edit", "the fingerprint the person saw", lambda e: e["request"]["body"].pop("expected_sha256")),
    ("change-edit-stale", "the status", lambda e: e["response"].update(status=200)),
    ("plan-step-card", "the step the card serves", lambda e: e["response"]["events"][3]["data"]["actions"][0]["step"].update(step="s1")),
    ("error-no-token", "the status", lambda e: e["response"].update(status=403)),
    ("error-no-token", "the error's words", lambda e: e["response"]["body"].update(error="No.")),
    ("error-wrong-host", "the status", lambda e: e["response"].update(status=400)),
    ("error-busy", "the status", lambda e: e["response"].update(status=503)),
    ("error-not-json", "a header as sent", lambda e: e["request"]["headers"].update({"Content-Type": "application/json"})),
    ("status", "the content type", lambda e: e["response"].update(content_type="text/plain")),
    ("status", "a value's type", lambda e: e["response"]["body"].update(tasks_running="0")),
], ids=lambda value: value if isinstance(value, str) else "")
def test_a_change_to_a_literal_fails(name, what, change):
    with pytest.raises(ContractError, match="no longer matches"):
        contract.compare(name, changed(name, change), kept(name))


def test_a_field_that_varies_is_still_held_to_its_type(tmp_path):
    assert contract.stable({"turn_id": "t-1", "approval_id": "a-1", "server_memory_mb": 187, "docker": False}, tmp_path) == {
        "turn_id": "<id>", "approval_id": "<id>", "server_memory_mb": "<number>", "docker": "<flag>"}
    for field, wrong in (("turn_id", 7), ("approval_id", ["a-1"]), ("server_memory_mb", "187"), ("server_memory_mb", True), ("docker", "yes")):
        with pytest.raises(ContractError, match=field):
            contract.stable({"data": {field: wrong}}, tmp_path)
    # The list is short and by name: what isn't on it is written as it is.
    assert set(contract.PLACEHOLDERS) == {"turn_id", "approval_id", "server_memory_mb", "docker", "created", "approved_at", "manifest",
                                          "ollama_models", "llamacpp_models", "mlx_models", "omlx_models", "anthropic_models"}
    assert contract.stable({"model": "m", "busy": False, "n": 3}, tmp_path) == {"model": "m", "busy": False, "n": 3}
    # Six words, one type each, so that a client's tests can put a value of that type back.
    assert {word: kind for word, kind in contract.PLACEHOLDERS.values()} == {
        "<id>": str, "<time>": str, "<text>": str, "<number>": int, "<flag>": bool, "<names>": list}
    assert contract.stable({"anthropic_models": ["a", "b"], "ollama_models": []}, tmp_path) == {"anthropic_models": "<names>", "ollama_models": "<names>"}
    with pytest.raises(ContractError, match="of strings"):
        contract.stable({"anthropic_models": ["a", 3]}, tmp_path)
    # A seventh word, for a time written as a number with a fraction. It is on no list by name: only an
    # exchange that has such a field says so, and the value is still held to its type.
    at = {"messages.at": contract.SECONDS}
    assert contract.stable({"messages": [{"at": 1766700000.25, "id": 1}]}, tmp_path, varies=at) == {"messages": [{"at": "<seconds>", "id": 1}]}
    assert contract.stable({"messages": [{"at": 1.5}]}, tmp_path) == {"messages": [{"at": 1.5}]}
    for wrong in (1766700000, "1766700000.25", True):
        with pytest.raises(ContractError, match="at"):
            contract.stable({"messages": [{"at": wrong}]}, tmp_path, varies=at)


def test_a_field_can_be_kept_as_written_in_one_exchange(tmp_path):
    sent = {"body": {"approval_id": "a-wrong", "approvals": [True]}}
    assert contract.stable(sent, tmp_path) == {"body": {"approval_id": "<id>", "approvals": [True]}}
    assert contract.stable(sent, tmp_path, varies={"body.approval_id": contract.AS_WRITTEN}) == sent
    answer = {"body": {"pending": {"approval_id": "a-right"}}}  # and only there: the same name elsewhere still varies
    assert contract.stable(answer, tmp_path, varies={"body.approval_id": contract.AS_WRITTEN}) == {"body": {"pending": {"approval_id": "<id>"}}}


def test_a_path_that_holds_an_id_is_written_with_the_word_for_it_and_an_empty_answer_as_none(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(contract, "CONTRACT", tmp_path / "contract")
    monkeypatch.setenv(contract.SWITCH, "1")
    server = serve(settings, tmp_path)

    def written(name: str) -> dict:
        return json.loads((tmp_path / "contract" / f"{name}.json").read_text())

    server.exchange("one", "x", "GET", "/v1/connections/google", written="/v1/connections/<id>")
    assert written("one")["request"]["path"] == "/v1/connections/<id>" and written("one")["response"]["body"]["id"] == "google"
    # Only the path that was asked, with the word in place of one part: never another route's.
    for wrong in ("/v1/connections/<id>/check", "/v1/status", "/v1/connections", "/v1/connections/<id>x/y", "<id>"):
        with pytest.raises(ContractError, match="is written as"):
            server.exchange("two", "x", "GET", "/v1/connections/google", written=wrong)
    assert not (tmp_path / "contract" / "two.json").exists()
    # An answer with no body is written as none, with its status: there is nothing else to hold.
    server.exchange("new", "x", "POST", "/v1/conversation/new", {})
    assert written("new")["response"] == {"status": 204, "content_type": "", "body": None}
    monkeypatch.delenv(contract.SWITCH)
    serve(settings, tmp_path).exchange("new", "x", "POST", "/v1/conversation/new", {})  # and held to it


def test_a_field_named_with_what_holds_it_varies_only_there(tmp_path):
    # "id" is a connection's fixed name and a review's random one: only the second is replaced.
    answer = {"body": {"id": "f00d", "connection": {"id": "acme"}, "reviews": [{"id": "beef", "skill": "acme"}], "servers": [{"id": "acme"}]}}
    varies = {"body.id": contract.ID, "reviews.id": contract.ID}
    assert contract.stable(answer, tmp_path, varies=varies) == {
        "body": {"id": "<id>", "connection": {"id": "acme"}, "reviews": [{"id": "<id>", "skill": "acme"}], "servers": [{"id": "acme"}]}}
    assert contract.stable(answer, tmp_path) == answer  # and nowhere unless the exchange says so
    with pytest.raises(ContractError, match="id"):
        contract.stable({"reviews": [{"id": 7}]}, tmp_path, varies=varies)


def test_a_stream_that_isnt_one_event_line_and_one_data_line_is_refused():
    class Answer:
        text = "event: text\ndata: {}\nid: 7\n\n"

    with pytest.raises(ContractError, match="one event line and one data line"):
        contract.events(Answer())  # type: ignore[arg-type]


def test_the_keep_alive_comment_is_passed_over_and_is_no_event():
    # While a step runs the server sends `: working` about every twenty seconds (server.KEEPALIVE). Whether
    # one comes depends on how long the step took, so it is in no example, and a client ignores it.
    class Answer:
        text = 'event: thinking\ndata: {"turn_id": "t-1"}\n\n: working\n\nevent: text\ndata: {"text": "Hi"}\n\n: working\n\nevent: done\ndata: {}\n\n'

    assert [event["event"] for event in contract.events(Answer())] == ["thinking", "text", "done"]  # type: ignore[arg-type]

    class Mixed:
        text = ': working\nevent: text\ndata: {"text": "Hi"}\n\n'

    with pytest.raises(ContractError, match="one event line and one data line"):
        contract.events(Mixed())  # type: ignore[arg-type]
