"""A card is never larger than a line both clients read (Aura's ruling on packet 10, 2026-12-26).

A card reaches the app as one `approval` event, which the server writes as one `data:` line. The Mac
app and the Windows library each take a line of at most 16 MiB (`StreamLines.longest`): a longer one
is unreadable to them, so a larger card waited where nobody could see it or answer it, and every later
message was refused. The server now measures the card as it would write it, and one over the limit is
not raised: its calls are told it was too large to show and that nothing was carried out, no approval
record is left pending, and the turn ends saying so. That defaults to Deny.

The server's cap is that number less 1 KiB (Aura's ruling on packet 11, 2026-12-26): the mirror feed
writes the same line with the frame's `seq`, `turn_id` and `origin` added, so a card at the cap is
still a line both clients read there."""

from __future__ import annotations

import json

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, ToolMessage
from test_stopped_card import AUTH, developer, kinds, results, served, working_copies

from aura import brain
from aura.brain import (
    CARD_CAP_BYTES,
    CARD_LINE_MAX_BYTES,
    CARD_TOO_LARGE,
    Action,
    ApprovalNeeded,
    card_line_bytes,
)
from aura.broadcast import frame
from aura.server import sse

NOTE = "Tides follow the moon.\n" * 40
WRITE = call("write_file", path="Knowledge/tides.md", content=NOTE)


def data_line(card: ApprovalNeeded) -> bytes:
    """The card's `approval` event's data line as the server writes it, without its line feed."""
    event, data, *_ = sse(*frame(card)).split("\n")
    assert event == "event: approval" and data.startswith("data: ")
    return data.encode("utf-8")


def texts(response) -> str:
    """The reply's text as the app read it from the stream."""
    blocks = [block.split("\n") for block in response.text.split("\n\n") if block.startswith("event: text")]
    return "".join(json.loads(lines[1].removeprefix("data: "))["text"] for lines in blocks)


def raised(events) -> ApprovalNeeded:
    """The card a run ends at, once the run has ended."""
    return next(event for event in list(events) if isinstance(event, ApprovalNeeded))


def approvals(aura) -> list[dict]:
    """Every approval record of this conversation, whatever its state."""
    return aura.toolbox.state._query("SELECT id, state FROM approvals WHERE conversation = ?", (aura.thread_id,))


def size_of_the_card(settings, *calls) -> int:
    """How long the card of these calls is, measured on a card that was raised: with the limit as it
    is, by the line the server writes for it. The card is then denied, so nothing of it is left."""
    aura, _ = make_aura(settings, tool_turn(*calls), AIMessage("Not done."))
    card = raised(aura.stream("Write the note."))
    size = len(data_line(card))
    assert card_line_bytes(card.actions) == size  # the brain's own measure, taken before the card has its id
    list(aura.resume([False] * len(card.actions)))
    return size


def test_the_limit_is_the_contracts_number_and_the_note_is_one_text():
    assert CARD_LINE_MAX_BYTES == 16 * 1024 * 1024
    assert CARD_CAP_BYTES == CARD_LINE_MAX_BYTES - 1024 == brain.CARD_LINE_MAX_BYTES - brain.CARD_LINE_ROOM_BYTES
    assert CARD_TOO_LARGE == "This request was too large to show for approval, so nothing was carried out."
    assert brain.CARD_TOO_LARGE_NOTE.startswith(CARD_TOO_LARGE) and brain.CHANGES_TOO_LARGE.startswith(CARD_TOO_LARGE)


def test_a_card_is_measured_as_the_server_writes_its_approval_line():
    # The brain can't import the server, which imports it, so it encodes the line the same way itself.
    # This holds the two together: the line's bytes, with the three line-ending characters escaped.
    for text in ("plain", "naïve café ☕ 𝄞", "one\u2028two\u2029three\u0085four", 'quotes " and \\ and \n and \t', ""):
        actions = (Action("write_file", {"path": "Knowledge/a.md", "content": text, "overwrite": False}, f"create file ({text})"),
                   Action("make_plan", {"goal": text}, "Start this plan?", plan={"goal": text, "steps": []},
                          step={"plan": "p-1", "step": "s1", "does": text}))
        card = ApprovalNeeded(actions, "a-0123456789abcdef")
        assert card_line_bytes(actions) == len(data_line(card)), text
        assert card_line_bytes(actions, "a-" + "f" * 16) == len(data_line(card))  # every id is as long as every other
    assert card_line_bytes(()) == len(data_line(ApprovalNeeded((), "a-0123456789abcdef")))


def test_a_card_exactly_at_the_limit_is_raised_as_before(settings, monkeypatch):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    size = size_of_the_card(settings, WRITE)
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", size)  # at most the limit: this card is exactly that long
    aura, client = served(settings, tool_turn(WRITE), AIMessage("Saved."))
    response = client.post("/v1/chat", json={"text": "Write the note."}, headers=AUTH)
    assert kinds(response)[-2:] == ["approval", "done"]
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert waits["actions"][0]["tool"] == "write_file" and aura.awaiting_approval
    assert [row["state"] for row in approvals(aura)] == ["pending"]
    answered = client.post("/v1/approvals", json={"approvals": [True], "approval_id": waits["approval_id"]}, headers=AUTH)
    assert kinds(answered)[-1] == "done" and (settings.vault_dir / "Knowledge" / "tides.md").read_text() == NOTE


def test_a_card_one_byte_over_the_limit_is_not_raised_and_nothing_is_carried_out(settings, monkeypatch):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    calls = (WRITE, call("list_vault"))  # the second is on no card: it is not carried out either
    size = size_of_the_card(settings, *calls)
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", size - 1)
    aura, client = served(settings, tool_turn(*calls), AIMessage("Hello."))
    response = client.post("/v1/chat", json={"text": "Write the note."}, headers=AUTH)
    seen = kinds(response)
    # No card is raised: the stream carries none, nothing waits, and no approval record was written.
    assert "approval" not in seen and "error" not in seen and seen[-1] == "done", seen
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    assert approvals(aura) == [] and aura.toolbox.state.pending_conversations() == []
    # The person is told, in the turn's reply, and the conversation keeps that reply.
    assert texts(response) == brain.CARD_TOO_LARGE_REPLY
    assert aura.transcript()[-1]["text"] == brain.CARD_TOO_LARGE_REPLY
    # Its call is told, and so is the other call of the same step. Nothing ran.
    told = {m.name: m for m in aura._agent.get_state(aura._config).values["messages"] if isinstance(m, ToolMessage)}
    assert told["write_file"].content == brain.CARD_TOO_LARGE_NOTE and told["write_file"].status == "error"
    assert told["list_vault"].content == brain.BESIDE_TOO_LARGE and told["list_vault"].status == "error"
    assert not (settings.vault_dir / "Knowledge").exists()
    entry = [e for e in map(json.loads, settings.audit_log.read_text().splitlines()) if e["event"] == "approval_too_large"]
    assert len(entry) == 1 and entry[0]["tools"] == ["write_file"] and (entry[0]["bytes"], entry[0]["limit"]) == (size, size - 1)
    # The next message is taken, and the model reads what happened to its calls.
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200 and kinds(again)[-1] == "done" and texts(again) == "Hello."
    assert results(aura)["write_file"] == brain.CARD_TOO_LARGE_NOTE


def test_a_plans_step_whose_card_is_too_large_is_not_left_waiting(settings, monkeypatch):
    import dataclasses

    guided = dataclasses.replace(settings, guided_path=True)
    guided.vault_dir.mkdir(parents=True, exist_ok=True)
    (guided.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    steps = [{"does": "Find notes on tides", "tool": "search_vault", "done_when": "listed"},
             {"does": "Save the note", "tool": "write_file", "done_when": "saved", "after": [1]}]
    aura, client = served(guided, tool_turn(call("make_plan", goal="Write a note on tides", steps=steps)),
                          tool_turn(call("search_vault", query="tides")), tool_turn(WRITE), AIMessage("Hello."))
    assert kinds(client.post("/v1/chat", json={"text": "Make a plan for a note on tides."}, headers=AUTH))[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 600)  # the plan's card was shown; the note's card is longer than this
    response = client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH)
    assert "approval" not in kinds(response) and kinds(response)[-1] == "done" and texts(response).endswith(brain.CARD_TOO_LARGE_REPLY)
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    plan = aura.toolbox.plans.newest()
    assert (plan.steps["s1"].status, plan.steps["s2"].status) == ("done", "pending") and plan.state == "running"
    assert results(aura)["write_file"] == brain.CARD_TOO_LARGE_NOTE and not (guided.vault_dir / "Knowledge").exists()
    assert aura.toolbox.state.approval(first)["state"] == "done"  # the plan card's own answer ran to its end


def test_a_developers_changes_too_large_to_show_are_not_written_and_the_person_is_told(settings, monkeypatch):
    # The card of a Developer's finished changes. Nothing is written to the vault, the task ends, and its
    # working copy is dropped, as when it brings back more changes than can be reviewed at once: the
    # call's result and the reply both say so, so finished work is never dropped in silence.
    aura, client, container, root = developer(settings)
    assert kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 300)  # three changes with their diffs are longer than this
    response = client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH)
    seen = kinds(response)
    assert "approval" not in seen and "error" not in seen and seen[-1] == "done" and len(container.runs) == 1, seen
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    assert texts(response).endswith(brain.CHANGES_TOO_LARGE_REPLY) and "working copy was dropped" in brain.CHANGES_TOO_LARGE_REPLY
    assert results(aura)["ask_developer"] == brain.CHANGES_TOO_LARGE and "working copy was dropped" in brain.CHANGES_TOO_LARGE
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()  # nothing was written
    assert working_copies(settings) == [] and aura.toolbox.developer.tasks == {}
    assert [row["state"] for row in approvals(aura)] == ["done"]  # only the hand-off's own card, answered
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200 and kinds(again)[-1] == "done"


def test_a_card_found_too_large_at_a_restart_is_not_shown_again(settings, monkeypatch):
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(WRITE), AIMessage("Hello."))
    card = raised(aura.stream("Write the note."))
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", len(data_line(card)) - 1)
    again, _ = make_aura(settings, AIMessage("Hello."), fresh=False)  # a restart: the card would be shown again
    assert not again.awaiting_approval and again.pending() is None
    assert again.toolbox.state.approval(card.approval_id)["state"] == "unrecoverable"
    assert again.recovery_note == CARD_TOO_LARGE and results(again)["write_file"] == CARD_TOO_LARGE
    assert not (settings.vault_dir / "Knowledge").exists()


def test_a_card_exactly_at_the_cap_fits_the_longest_line_in_the_mirror_feed_and_in_pending(settings):
    # The cap as it is, with no stand-in. The card is measured as its turn's stream writes it; the
    # mirror feed adds the frame's `seq`, `turn_id` and `origin` to that line, and `pending` wraps the
    # card with its origin. Raised at the contract's number itself, the feed's line was longer than a
    # line the clients read: the card was shown in the turn's stream and unreadable in the feed.
    settings.vault_dir.mkdir(parents=True, exist_ok=True)

    def write(length: int):
        return call("write_file", path="Knowledge/large.md", content="x" * length)

    # What the card's line holds beside the content. Measured near the cap: the description names the
    # file's size ("16.0 MB"), which is a character longer than a small file's.
    near = CARD_CAP_BYTES - 4096
    around = size_of_the_card(settings, write(near)) - near
    aura, client = served(settings, tool_turn(write(CARD_CAP_BYTES - around)), AIMessage("Not done."))
    response = client.post("/v1/chat", json={"text": "Write the large note."}, headers=AUTH)
    assert kinds(response)[-2:] == ["approval", "done"], kinds(response)
    assert card_line_bytes(aura._actions(aura._pending)) == CARD_CAP_BYTES  # exactly at the cap, and raised
    sent = next(block for block in response.text.split("\n\n") if block.startswith("event: approval"))
    assert len(sent.split("\n")[1].encode("utf-8")) == CARD_CAP_BYTES
    # The mirror feed, as GET /v1/turns/live writes the same frame.
    live = client.get("/v1/turns/live?after=0&hold=0.3", headers=AUTH)
    mirrored = next(block for block in live.text.split("\n\n") if block.startswith("event: approval")).split("\n")
    assert len(mirrored) == 2 and mirrored[1].startswith("data: ")
    assert {"seq", "turn_id", "origin"} <= set(json.loads(mirrored[1].removeprefix("data: ")))
    assert CARD_CAP_BYTES < len(mirrored[1].encode("utf-8")) <= CARD_LINE_MAX_BYTES
    # And what waits, as GET /v1/approvals/pending returns it.
    waits = client.get("/v1/approvals/pending", headers=AUTH)
    assert waits.json()["pending"]["approval_id"] == aura.approval_id
    assert len(waits.content) <= CARD_LINE_MAX_BYTES
    answered = client.post("/v1/approvals", json={"approvals": [False], "approval_id": aura.approval_id}, headers=AUTH)
    assert kinds(answered)[-1] == "done" and not (settings.vault_dir / "Knowledge").exists()


@pytest.mark.parametrize("size, raised", [(8 * 1024 * 1024, True), (CARD_CAP_BYTES, False), (CARD_LINE_MAX_BYTES, False)])
def test_at_the_real_limit_a_large_card_is_raised_and_one_over_it_is_not(settings, size, raised):
    # The limit as it is, with no stand-in: a file of 8 MiB is on a card the clients can read, and one
    # whose content alone is as long as the longest line is on none.
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, _ = make_aura(settings, tool_turn(call("write_file", path="Knowledge/large.md", content="x" * size)), AIMessage("Hello."))
    events = list(aura.stream("Write the large note."))
    cards = [event for event in events if isinstance(event, ApprovalNeeded)]
    assert bool(cards) is raised and aura.awaiting_approval is raised
    if raised:
        assert len(data_line(cards[0])) <= CARD_LINE_MAX_BYTES and card_line_bytes(cards[0].actions) == len(data_line(cards[0]))
        list(aura.resume([False]))
    else:
        assert results(aura)["write_file"] == brain.CARD_TOO_LARGE_NOTE and approvals(aura) == []
    assert not (settings.vault_dir / "Knowledge").exists()


def test_finished_changes_too_large_to_show_get_no_card_after_a_stop_either(settings, monkeypatch):
    # A Stop after the engine has finished keeps the work by raising its card at the stopped turn's end
    # (test_stopped_card). Changes too large for a card get none there either, and the call reads why:
    # they are not left for the next message's settling, which would say only that the work was cut short.
    from test_stopped_card import joined, stop_when_the_engine_has_finished

    aura, client, container, root = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked = stop_when_the_engine_has_finished(aura, client)
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 300)
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(asked[0])
    assert seen[-3:] == ["stopped", "text", "done"] and stops[0]["stopped"] is True and len(container.runs) == 1, seen
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    assert results(aura)["ask_developer"] == brain.CHANGES_TOO_LARGE
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists() and working_copies(settings) == []


def test_a_stop_that_finds_finished_changes_too_large_says_the_work_was_dropped_and_why(settings, monkeypatch):
    # The settling's reply was discarded at a stopped turn's end, so the person read only "stopped": the
    # Developer's work was gone and nothing said so (Aura's ruling on packet 11, 2026-12-26). The reply is
    # sent in the stopped turn's stream before it ends, and the conversation keeps it.
    from test_stopped_card import joined, stop_when_the_engine_has_finished

    aura, client, _, _ = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked = stop_when_the_engine_has_finished(aura, client)
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 300)
    response = client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH)
    joined(asked[0])
    seen = kinds(response)
    assert seen[-3:] == ["stopped", "text", "done"] and "error" not in seen and stops[0]["stopped"] is True, seen
    assert texts(response).endswith(brain.CHANGES_TOO_LARGE_REPLY)
    assert "too large to show" in brain.CHANGES_TOO_LARGE_REPLY and "working copy was dropped" in brain.CHANGES_TOO_LARGE_REPLY
    # The conversation keeps it as Aura's reply, so a client that didn't show the stream's text reads it at its next load.
    kept = client.get("/v1/conversation", headers=AUTH).json()
    assert kept["messages"][-1]["role"] == "aura" and kept["messages"][-1]["text"] == brain.CHANGES_TOO_LARGE_REPLY
    assert kept["pending"] is None and aura.transcript()[-1]["text"] == brain.CHANGES_TOO_LARGE_REPLY
    # The mirror feed carries it too, and it is said once.
    live = client.get("/v1/turns/live?after=0&hold=0.3", headers=AUTH).text
    assert live.count(json.dumps(brain.CHANGES_TOO_LARGE_REPLY)) == 1 and aura.stopped_reply(stops[0]["turn"]["id"]) is None
    assert results(aura)["ask_developer"] == brain.CHANGES_TOO_LARGE and working_copies(settings) == []
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200 and kinds(again)[-1] == "done" and "error" not in kinds(again)  # the next message is taken


def test_a_stopped_turn_that_dropped_nothing_says_nothing_more(settings):
    # The guard the other way: a Stop that keeps the finished work adds no line to the stream or the conversation.
    from test_stopped_card import joined, stop_when_the_engine_has_finished

    aura, client, _, _ = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked = stop_when_the_engine_has_finished(aura, client)
    response = client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH)
    joined(asked[0])
    assert kinds(response)[-2:] == ["stopped", "done"] and aura.awaiting_approval and len(working_copies(settings)) == 1
    assert aura.stopped_reply(stops[0]["turn"]["id"]) is None
    assert all(m["text"] != brain.CHANGES_TOO_LARGE_REPLY for m in aura.transcript())
    list(aura.resume([False] * 3))


def test_a_slack_turn_stopped_at_finished_changes_too_large_says_so_in_its_reply(settings, monkeypatch):
    # The same end of a stopped turn, for a turn that runs in Slack: its reply there says it was stopped
    # from the Mac, and that the Developer's work was dropped and why.
    from test_stopped_card import (
        joined,
        slack_server,
        stop_when_the_engine_has_finished,
    )
    from test_vault_tasks import ENGINES, TASK, FakeVaultContainer, tidy

    root = settings.vault_dir
    root.mkdir(parents=True, exist_ok=True)
    (root / "Map_of_the_Ascent.md").write_text("# Map\n\n## Index\n")
    (root / "forms.md").write_text("# The Forms\nThe Good, the True.\n")
    aura, client, remote, posted, ask = slack_server(settings, tool_turn(call("ask_developer", task=TASK, engine="Claude Code")),
                                                     AIMessage("Hello."))
    aura.toolbox.developer.container, aura.toolbox.developer.engines = FakeVaultContainer(tidy), ENGINES
    remote.handle(ask("Have Claude Code file my forms note."))
    assert posted[-1][1].endswith("Reply **allow** or **deny**.") and aura.awaiting_approval
    stops, asked = stop_when_the_engine_has_finished(aura, client)
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 300)
    remote.handle(ask("allow"))
    joined(asked[0])
    said = posted[-1][1]
    assert stops[0]["stopped"] is True and "Stopped from the Mac" in said and said.endswith(brain.CHANGES_TOO_LARGE_REPLY), said
    assert "Reply **allow**" not in said and not aura.awaiting_approval and working_copies(settings) == []
    assert aura.transcript()[-1]["text"] == brain.CHANGES_TOO_LARGE_REPLY and (root / "forms.md").exists()


def test_a_client_that_leaves_as_finished_changes_prove_too_large_still_has_the_reason_on_the_feed(settings, monkeypatch):
    # The same end of a turn with no Stop pressed: the app's connection drops once the Developer's engine
    # has finished. The server ends such a turn as it ends a stopped one, and what that end has to say was
    # thrown away there, because nobody reads the stream any more. The mirror feed still carries it, once.
    import threading

    import anyio
    from starlette.testclient import TestClient
    from test_stopped_card import WAIT_S

    aura, client, container, root = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    gone, turns = threading.Event(), []
    run_task = aura.toolbox.developer.run_task

    def finished(key, task, engine, folder, vault, on_status=lambda s: None):
        result = run_task(key, task, engine, folder, vault, on_status=on_status)
        assert result.changes and not result.stopped and aura.toolbox.state.record("vault_task", key)[0] == "awaiting"
        turns.append(client.app.state.lifecycle.current)
        gone.set()  # the client leaves now, and the tool goes on once the server has seen it go
        assert turns[0].cancel.wait(WAIT_S), f"the server did not see its client leave within {WAIT_S} s"
        return result

    async def leaving(scope, receive, send):
        """The server, to a client whose connection drops when `gone` is set: once the request has been
        read, the next thing the server hears from it is that it has disconnected."""
        read = False

        async def hear():
            nonlocal read
            if not read:
                message = await receive()
                read = not message.get("more_body", False)
                return message
            while not gone.is_set():
                await anyio.sleep(0.01)
            return {"type": "http.disconnect"}

        await client.app(scope, hear, send)

    aura.toolbox.developer.run_task = finished
    monkeypatch.setattr(brain, "CARD_CAP_BYTES", 300)
    leaver = TestClient(leaving, base_url="http://127.0.0.1")
    seen = kinds(leaver.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    assert turns and turns[0].released.wait(WAIT_S), f"the turn was not released within {WAIT_S} s of its client leaving"
    # The client's going ended the turn, not a Stop: the stream it had read holds no end, and the turn's record says abandoned.
    assert "stopped" not in seen and "done" not in seen and len(container.runs) == 1, seen
    assert aura.toolbox.state.turn(turns[0].id)["state"] == "abandoned"
    live = client.get("/v1/turns/live?after=0&hold=0.3", headers=AUTH).text
    assert live.count(json.dumps(brain.CHANGES_TOO_LARGE_REPLY)) == 1, live
    assert aura.stopped_reply(turns[0].id) is None  # it was taken at the turn's end, and is said once
    kept = client.get("/v1/conversation", headers=AUTH).json()
    assert kept["messages"][-1]["role"] == "aura" and kept["messages"][-1]["text"] == brain.CHANGES_TOO_LARGE_REPLY
    assert kept["pending"] is None and not aura.awaiting_approval
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    assert results(aura)["ask_developer"] == brain.CHANGES_TOO_LARGE and working_copies(settings) == []
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()  # nothing was written to the vault
