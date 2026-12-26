"""A turn that is stopped leaves no card waiting (the reviews of 2026-12-26; Aura's ruling on packet 9).

A run's last step registers its card, then yields a plan's model advice, then yields the card
(`brain._run_once`). The server looks for a stop after every event (`server.stream_turn`). So a Stop
that lands while the advice is worked out ends the stream with `stopped` and `done`: the card is
registered and was never sent. `GET /v1/approvals/pending` holds it, and every later message is
refused until it is answered. The run's own words are that "no approval is raised by a stopped run".

Aura's ruling: a turn that ends stopped leaves no card pending, whether or not the card was sent, and
a card somebody has already answered is never voided by that."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from conftest import call, make_aura, tool_turn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from aura.brain import CUT_SHORT, STOPPED_UNANSWERED
from aura.model_advice import Advice
from aura.model_settings import ModelChoice
from aura.server import create_app

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "t0ken-" + "x" * 40  # the token of test_server's server too, which the Slack tests below use
AUTH = {"Authorization": f"Bearer {TOKEN}"}
STEPS = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
         {"does": "Draft", "tool": "think", "after": [1], "done_when": "a draft"},
         {"does": "Save it", "tool": "write_file", "after": [2], "done_when": "written"}]
ADVICE = Advice("This task needs more memory.", ModelChoice("ollama", "gemma4:26b"), 65_536, {"effort": "low"},
                summaries_now=3, summaries_after=0, leaves_mac=False)


class Keeper:
    def loaded(self) -> bool | None:
        return True

    def warm_soon(self) -> None:
        pass

    def cancel(self) -> None:
        pass


PLAN = call("make_plan", goal="A tides note", steps=STEPS)


def served(settings, *script):
    aura, _ = make_aura(settings, *(script or (tool_turn(PLAN), AIMessage("Hello."))))
    return aura, TestClient(create_app(aura, TOKEN, Keeper()), base_url="http://127.0.0.1")


def results(aura) -> dict[str, str]:
    """What each tool call of the conversation was told, by the tool's name."""
    return {m.name: str(m.content) for m in aura._agent.get_state(aura._config).values["messages"] if isinstance(m, ToolMessage)}


def kinds(response) -> list[str]:
    return [block.split("\n")[0].removeprefix("event: ") for block in response.text.split("\n\n") if block.startswith("event: ")]


def press_stop(client: TestClient, answers: list) -> threading.Thread:
    """The person presses Stop. The route is asked from another thread, as the app asks it, and this
    returns once the running turn has been told; the route itself answers when the turn has ended."""
    asked = threading.Thread(target=lambda: answers.append(client.post("/v1/stop", json={}, headers=AUTH).json()))
    asked.start()
    assert client.app.state.lifecycle.current.cancel.wait(10)
    return asked


def nothing_waits(aura, client: TestClient, card: str) -> None:
    """What holds after a stopped turn: no card waits, the one it registered is void, and the next
    message is taken."""
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    assert not aura.awaiting_approval
    assert aura.toolbox.state.approval(card)["state"] == "stale"
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200, again.text
    assert kinds(again)[-1] == "done" and "error" not in kinds(again)


def test_a_stop_while_a_plan_cards_advice_is_worked_out_leaves_no_card_the_person_never_saw(settings):
    aura, client = served(settings)
    cards, stops, asked = [], [], []

    def advisor(need):  # the card is registered by now; the Stop lands while the advice is worked out
        cards.append(aura.approval_id)
        asked.append(press_stop(client, stops))
        return ADVICE

    aura.advisor = advisor
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert stops and stops[0]["stopped"] is True
    # The stream as the person's app read it: the advice, the stop, the end. No card.
    assert seen[-3:] == ["advice", "stopped", "done"] and "approval" not in seen
    nothing_waits(aura, client, cards[0])


def test_a_stop_as_the_card_is_sent_leaves_no_card_waiting_either(settings):
    aura, client = served(settings)
    cards, stops, asked = [], [], []
    register = aura._register

    def registered(*args, **kwargs):  # after the run's last look for a stop, before the card's event
        card = register(*args, **kwargs)
        cards.append(card)
        asked.append(press_stop(client, stops))
        return card

    aura._register = registered
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert stops and stops[0]["stopped"] is True
    assert seen[-3:] == ["approval", "stopped", "done"]  # the card was sent, and then the turn was stopped
    nothing_waits(aura, client, cards[0])


def test_a_card_that_was_answered_before_the_stop_is_not_voided_by_it(settings):
    # The guard for the fix, which passes before it: settling only what still waits. A card's id can be
    # read as soon as it is registered, so an answer may have claimed it before the stop is seen.
    aura, client = served(settings)
    cards, stops, asked = [], [], []

    def advisor(need):
        cards.append(aura.approval_id)
        assert aura.toolbox.state.claim_approval(aura.approval_id)  # an answer got there first
        asked.append(press_stop(client, stops))
        return ADVICE

    aura.advisor = advisor
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert seen[-2:] == ["stopped", "done"]
    assert aura.toolbox.state.approval(cards[0])["state"] == "submitted", json.dumps(aura.toolbox.state.approval(cards[0]), default=str)


# ── what the fix must not do, and what it must say (Aura's answers, 2026-12-26) ─────────────


def test_a_card_whose_turn_was_not_stopped_still_waits(settings):
    # The guard the other way: only a stopped turn's card is dropped, never every card.
    aura, client = served(settings)
    aura.advisor = lambda need: ADVICE
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    assert seen[-3:] == ["advice", "approval", "done"]
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert waits["actions"][0]["tool"] == "make_plan" and aura.awaiting_approval
    assert aura.toolbox.state.approval(waits["approval_id"])["state"] == "pending"
    assert "make_plan" not in results(aura)  # its call has no result yet: it waits for the answer
    # And a Stop with no turn running changes nothing: the card is as it was.
    assert client.post("/v1/stop", json={}, headers=AUTH).json()["stopped"] is False
    assert client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"] == waits["approval_id"]


def test_the_cards_calls_are_told_they_were_not_carried_out_and_another_call_keeps_its_own_note(settings):
    # A call on the card stopped at the card and never ran, so it is told exactly that. Another call
    # of the same message was on no card, and keeps the note for a step that was cut short.
    aura, client = served(settings, tool_turn(PLAN, call("list_vault")), AIMessage("Hello."))
    cards, stops, asked = [], [], []
    register = aura._register

    def registered(*args, **kwargs):
        card = register(*args, **kwargs)
        cards.append(card)
        asked.append(press_stop(client, stops))
        return card

    aura._register = registered
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert seen[-2:] == ["stopped", "done"]
    told = results(aura)
    assert told["make_plan"] == STOPPED_UNANSWERED and "not carried out" in STOPPED_UNANSWERED and "partly" not in STOPPED_UNANSWERED
    assert "The user stopped" not in STOPPED_UNANSWERED  # a client that went away ends a turn the same way: nobody pressed Stop
    assert told["list_vault"] == CUT_SHORT and STOPPED_UNANSWERED != CUT_SHORT
    record = aura.toolbox.state.approval(cards[0])
    assert record["state"] == "stale" and record["reason"] == "its turn was stopped"
    nothing_waits(aura, client, cards[0])


def test_a_run_closed_late_never_drops_the_card_of_the_turn_after_it(settings):
    # A run's generator may be closed late, when another turn owns the conversation. Closing a run
    # drops nothing: a card is dropped by its own turn's driver, as that turn ends, and by nothing else.
    aura, _ = make_aura(settings, AIMessage("A reply on its way."), tool_turn(call("create_folder", path="Plans")))
    cancel = threading.Event()
    late = aura.stream("Say something.", cancel=cancel)
    next(late)  # under way, and left open
    list(aura.stream("Make a Plans folder."))
    card = aura.approval_id
    assert aura.awaiting_approval and card
    cancel.set()
    late.close()
    assert aura.awaiting_approval and aura.approval_id == card
    assert aura.toolbox.state.approval(card)["state"] == "pending"
    # Nor is it dropped for a turn that isn't its own, or for none.
    assert aura.drop_stopped_card("t-another-turn") is False and aura.drop_stopped_card(None) is False
    assert aura.awaiting_approval and aura.toolbox.state.approval(card)["state"] == "pending"


def test_a_store_that_cant_be_written_never_keeps_a_stopped_turn_from_ending(settings):
    # Dropping the card is a write. Where it fails, the turn still ends and is released, the failure is
    # logged, and the card waits as it did before the fix: shown again when the app asks what waits.
    aura, client = served(settings)
    stops, asked = [], []

    def advisor(need):
        asked.append(press_stop(client, stops))
        return ADVICE

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    aura.advisor = advisor
    aura.toolbox.state.void_pending = full
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert seen[-2:] == ["stopped", "done"] and stops[0]["stopped"] is True
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["busy"] is False and health["active_turn"] is None
    assert client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["actions"][0]["tool"] == "make_plan"


def test_a_card_whose_record_is_void_never_waits_even_when_its_calls_cant_be_told_yet(settings):
    # The record is voided first. Where telling the calls then fails (a checkpoint that can't be written),
    # the card must not be left waiting in memory with a void record: it could only ever be refused, and it
    # would refuse every message. The next message's own settling tells the calls.
    aura, client = served(settings)
    cards, stops, asked = [], [], []
    settle, failed = aura._settle, []

    def advisor(need):
        cards.append(aura.approval_id)
        asked.append(press_stop(client, stops))
        return ADVICE

    def once(*args, **kwargs):
        if kwargs.get("on_card") and not failed:
            failed.append(True)
            raise OSError(28, "No space left on device")
        return settle(*args, **kwargs)

    aura.advisor, aura._settle = advisor, once
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert seen[-2:] == ["stopped", "done"] and failed == [True]
    assert "make_plan" not in results(aura)  # not told yet
    nothing_waits(aura, client, cards[0])  # and still nothing waits, and the next message is taken
    assert results(aura)["make_plan"] == CUT_SHORT  # told by that message's own settling


def test_a_stop_after_the_runs_last_step_still_leaves_no_card(settings, monkeypatch):
    # The run has ended at its card when the Stop lands, before the turn's end is decided. The turn ends
    # stopped, the stream says so, and no card is left: whether a turn ends stopped is read once, at its end.
    import aura.server as server_module

    aura, client = served(settings)
    stops, asked = [], []
    step = server_module.turn_step

    def last_step(events, actor, holder=None):
        got = step(events, actor, holder)
        if got is server_module._END and not asked:
            asked.append(press_stop(client, stops))
        return got

    monkeypatch.setattr(server_module, "turn_step", last_step)
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert seen[-3:] == ["approval", "stopped", "done"] and stops[0] == {**stops[0], "stopped": True}
    assert stops[0]["turn"]["state"] == "stopped"
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200 and kinds(again)[-1] == "done"


def test_a_stop_while_the_run_is_being_closed_still_leaves_no_card(settings, monkeypatch):
    # Later still: the run has ended at its card, the server has looked for a stop and found none, and the
    # Stop lands while the run is closed. Whether the turn ends stopped is read once more, last of all.
    import aura.server as server_module

    aura, client = served(settings)
    stops = []
    close = server_module._close

    async def closed(*args, **kwargs):
        await close(*args, **kwargs)
        if not stops:
            stops.append(client.app.state.lifecycle.stop(wait=0))  # the stop's own work, without the route's wait

    monkeypatch.setattr(server_module, "_close", closed)
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    assert seen[-3:] == ["approval", "stopped", "done"] and len(stops) == 1
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    assert client.app.state.lifecycle.current is None
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200 and kinds(again)[-1] == "done"


def test_dropping_a_card_never_raises_whatever_the_store_does(settings):
    # The drop itself answers no where the store can't be read or written, and the card waits as it did:
    # nothing in it may keep a turn from ending, whoever calls it.
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Hello."))
    list(aura.stream("Make a Plans folder.", turn_id="t-0123456789ab"))
    card, state = aura.approval_id, aura.toolbox.state

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    for name in ("approval", "void_pending"):
        real = getattr(state, name)
        setattr(state, name, full)
        try:
            assert aura.drop_stopped_card("t-0123456789ab") is False
        finally:
            setattr(state, name, real)
        assert aura.awaiting_approval and aura.approval_id == card and state.approval(card)["state"] == "pending"
    def lost(*args, **kwargs):  # the plan's own bookkeeping fails: the card is dropped all the same
        raise RuntimeError("the plans can't be read")

    aura._plan_steps.dropped = lost
    assert aura.drop_stopped_card("t-0123456789ab") is True  # and with the store back, it is dropped
    assert not aura.awaiting_approval and state.approval(card)["state"] == "stale"
    assert aura.drop_stopped_card("t-0123456789ab") is False  # once


def test_a_run_behind_a_notice_is_closed_with_its_turn(settings, monkeypatch):
    # A turn that starts with a routing notice wraps its run. The wrapper must close the run when the turn's
    # driver closes it: one that can't be closed leaves the run to be closed later, after the turn's release.
    import aura.server as server_module
    from aura.brain import Status

    closed = []

    def run():
        try:
            yield "first"
            yield "second"
        finally:
            closed.append(True)

    wrapped = server_module.noticed("Aura chose another model.", run())
    assert next(wrapped) == Status("Aura chose another model.") and next(wrapped) == "first" and closed == []
    wrapped.close()
    assert closed == [True]
    # Closed before the run began: nothing of it ran, and closing is still safe.
    early = server_module.noticed("A notice.", run())
    next(early)
    early.close()
    assert list(server_module.noticed("A notice.", iter(["only"]))) == [Status("A notice."), "only"]
    assert "chain(" not in (ROOT / "src/aura/server.py").read_text()
    # And through the route: a stop at the card of a turn that began with a notice leaves no card.
    choose = server_module.automatic_model_choice
    monkeypatch.setattr(server_module, "automatic_model_choice", lambda *a, **k: (choose(*a, **k)[0], "Aura chose another model."))
    aura, client = served(settings)
    stops, asked, cards = stop_at_the_card(aura, client)
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    asked[0].join(10)
    assert seen[-3:] == ["approval", "stopped", "done"] and stops[0]["stopped"] is True
    assert "status" in seen and seen.index("status") < seen.index("approval")  # the notice came first: the run was wrapped
    nothing_waits(aura, client, cards[0])


def test_a_client_that_goes_away_as_a_card_is_raised_leaves_no_card_either(settings):
    # The app's connection drops while the plan's advice is worked out: the server ends such a turn as it
    # ends a stopped one, and the card it had registered goes with it.
    import asyncio

    from aura.lifecycle import Lifecycle
    from aura.server import stream_turn

    aura, _ = make_aura(settings, tool_turn(PLAN), AIMessage("Hello."))
    lifecycle = Lifecycle(aura.toolbox.state, threading.Lock())
    turn = lifecycle.begin("chat", "mac", aura.thread_id)
    cards = []

    def advisor(need):
        cards.append(aura.approval_id)
        turn.cancel.wait(5)  # still at work when the client leaves
        return ADVICE

    aura.advisor = advisor
    events = aura.stream("Plan a note on tides.", turn_id=turn.id, cancel=turn.cancel)
    response = stream_turn(events, lifecycle, turn, Keeper(), check_cold=False, on_stop=lambda: aura.drop_stopped_card(turn.id))

    async def leave_early():
        body = response.body_iterator
        assert "thinking" in await body.__anext__()
        await asyncio.wait_for(body.__anext__(), 0.5)  # the step that registers the card is under way
        await body.aclose()

    try:
        asyncio.run(leave_early())
    except TimeoutError:
        pass
    assert turn.released.wait(5) and cards
    assert aura.toolbox.state.turn(turn.id)["state"] == "abandoned"
    assert not aura.awaiting_approval and aura.pending() is None
    assert aura.toolbox.state.approval(cards[0])["state"] == "stale"
    assert results(aura)["make_plan"] == STOPPED_UNANSWERED


def test_a_running_plans_step_no_longer_waits_once_its_card_is_dropped(settings):
    # A plan runs and its step raises a card. Dropped with its stopped turn, the card is gone, and the step
    # must not go on saying it waits for the person: it is running again, to be taken up at the next turn.
    import dataclasses

    guided = dataclasses.replace(settings, guided_path=True)
    guided.vault_dir.mkdir(parents=True, exist_ok=True)
    (guided.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    steps = [{"does": "Find notes on tides", "tool": "search_vault", "done_when": "listed"},
             {"does": "Save the note", "tool": "write_file", "done_when": "saved", "after": [1]}]
    aura, client = served(guided, tool_turn(call("make_plan", goal="Write a note on tides", steps=steps)),
                          tool_turn(call("search_vault", query="tides")),
                          tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                          AIMessage("Hello."))
    plan = kinds(client.post("/v1/chat", json={"text": "Make a plan for a note on tides."}, headers=AUTH))
    assert plan[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked, cards = stop_at_the_card(aura, client)  # the card the plan's second step raises
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    asked[0].join(10)
    assert seen[-3:] == ["approval", "stopped", "done"] and stops[0]["stopped"] is True
    step = aura.toolbox.plans.newest().steps["s2"]
    assert step.status == "running", step.status
    assert not aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "stale"
    assert results(aura)["write_file"] == STOPPED_UNANSWERED and not (guided.vault_dir / "Knowledge" / "tides-note.md").exists()


# ── Slack: a reply offers "allow or deny" only for a card that waits ────────────────────────


def slack_server(settings, *script):
    from test_command_stream import mac_and_slack

    return mac_and_slack(settings, *script)


def stop_at_the_card(aura, client, which: int = 1):
    """Press Stop as the `which`-th card of this conversation is registered."""
    stops, asked, count = [], [], []
    register = aura._register

    def registered(*args, **kwargs):
        card = register(*args, **kwargs)
        count.append(card)
        if len(count) == which:
            asked.append(press_stop(client, stops))
        return card

    aura._register = registered
    return stops, asked, count


def test_a_slack_turn_stopped_at_its_card_doesnt_ask_for_an_answer_to_it(settings):
    aura, client, remote, posted, ask = slack_server(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Hello."))
    stops, asked, cards = stop_at_the_card(aura, client)
    remote.handle(ask("Make a Plans folder."))
    asked[0].join(10)
    assert stops[0]["stopped"] is True
    said = posted[-1][1]
    assert "Stopped from the Mac" in said and "Reply **allow**" not in said and "I need your OK" not in said
    assert not aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "stale"
    assert not (settings.vault_dir / "Plans").exists()
    # An "allow" now answers nothing: it is a message like any other, and nothing is created by it.
    remote.handle(ask("allow"))
    assert posted[-1][1] == "Hello." and not (settings.vault_dir / "Plans").exists()


def test_a_slack_turn_stopped_after_its_runs_last_step_doesnt_ask_either(settings):
    # The Stop lands when the run has ended at its card and the reply isn't written yet. The turn ends
    # stopped, so its reply shows no card: an "allow" would otherwise answer a turn recorded as stopped.
    aura, client, remote, posted, ask = slack_server(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Hello."))
    stops, asked = [], []
    stream = aura.stream

    def ended(*args, **kwargs):
        yield from stream(*args, **kwargs)
        asked.append(press_stop(client, stops))

    aura.stream = ended
    remote.handle(ask("Make a Plans folder."))
    asked[0].join(10)
    said = posted[-1][1]
    assert "Stopped from the Mac" in said and "Reply **allow**" not in said
    assert not aura.awaiting_approval and stops[0]["turn"]["state"] == "stopped"
    assert not (settings.vault_dir / "Plans").exists()


def test_a_slack_card_that_waits_is_still_shown_with_its_question(settings):
    aura, _, remote, posted, ask = slack_server(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Created it."))
    remote.handle(ask("Make a Plans folder."))
    assert posted[-1][1].endswith("Reply **allow** or **deny**.") and aura.awaiting_approval
    remote.handle(ask("allow"))
    assert (settings.vault_dir / "Plans").is_dir() and posted[-1][1] == "Created it."


def test_the_rest_of_a_slack_turn_answered_on_the_mac_and_then_stopped_shows_no_card(settings):
    from test_command_stream import wait_for

    aura, client, remote, posted, ask = slack_server(
        settings, tool_turn(call("create_folder", path="Plans")), tool_turn(call("create_folder", path="Notes")), AIMessage("Hello."))
    remote.handle(ask("Make two folders."))
    assert posted[-1][1].endswith("Reply **allow** or **deny**.")
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked, cards = stop_at_the_card(aura, client)  # the card the continuation raises
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    asked[0].join(10)
    assert seen[-2:] == ["stopped", "done"] and stops[0]["stopped"] is True
    assert wait_for(lambda: len(posted) == 2)
    said = posted[-1][1]
    assert said.startswith("(Answered on the Mac.)") and "Stopped from the Mac" in said and "Reply **allow**" not in said
    assert (settings.vault_dir / "Plans").is_dir() and not (settings.vault_dir / "Notes").exists()
    assert not aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "stale"
