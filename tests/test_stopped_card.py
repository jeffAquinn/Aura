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

import pytest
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
# How long a test waits for another thread, in seconds. Only an upper bound for a slow machine: a wait
# ends as soon as what it waits for has happened, so a passing run is no slower for it.
WAIT_S = 30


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
    assert client.app.state.lifecycle.current.cancel.wait(WAIT_S), f"the running turn was not told to stop within {WAIT_S} s"
    return asked


def joined(thread: threading.Thread, step: str = "the Stop route (POST /v1/stop), asked from another thread,") -> None:
    """Wait for `thread` to end, and fail here where it has not. A join that times out returns like one
    that didn't, so a slow machine carried on with the thread still at work and failed later, in a
    place that said nothing of why (Aura's review, 2026-12-26)."""
    thread.join(WAIT_S)
    assert not thread.is_alive(), f"{step} did not finish within {WAIT_S} s"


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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    cards, at_the_card = [], threading.Event()

    def advisor(need):
        cards.append(aura.approval_id)
        at_the_card.set()
        turn.cancel.wait(WAIT_S)  # still at work when the client leaves
        return ADVICE

    aura.advisor = advisor
    events = aura.stream("Plan a note on tides.", turn_id=turn.id, cancel=turn.cancel)
    response = stream_turn(events, lifecycle, turn, Keeper(), check_cold=False, on_stop=lambda: aura.drop_stopped_card(turn.id))

    async def leave_early():
        body = response.body_iterator
        assert "thinking" in await body.__anext__()
        step = asyncio.ensure_future(body.__anext__())  # the step that registers the card is under way
        # The client leaves once that step is at its card, however long the machine took to get there. It
        # left after a fixed half second before: on a slow machine that was before the card was registered,
        # so no card was ever raised and the test failed below, on `cards`, for a reason it didn't name.
        assert await asyncio.to_thread(at_the_card.wait, WAIT_S), f"the step that registers the card did not get there within {WAIT_S} s"
        step.cancel()
        try:
            await step
        except asyncio.CancelledError:
            pass
        await body.aclose()

    asyncio.run(leave_early())
    assert turn.released.wait(WAIT_S), f"the turn was not released within {WAIT_S} s of its client leaving"
    assert cards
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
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
    joined(asked[0])
    assert seen[-2:] == ["stopped", "done"] and stops[0]["stopped"] is True
    assert wait_for(lambda: len(posted) == 2, WAIT_S), f"the rest of the turn did not reach Slack within {WAIT_S} s"
    said = posted[-1][1]
    assert said.startswith("(Answered on the Mac.)") and "Stopped from the Mac" in said and "Reply **allow**" not in said
    assert (settings.vault_dir / "Plans").is_dir() and not (settings.vault_dir / "Notes").exists()
    assert not aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "stale"


# ── a card a security hold has voided is cleared from memory (Aura's ruling on the fix, 2026-12-26) ──


def hold_at_the_card(aura, when: str):
    """A security hold reaches this conversation while its turn runs, as the turn's card is registered:
    the real stop (`Containment.stop_holder`, what a sweep of the holds calls), placed just `before`
    the card's record is written or just `after`. Returns the stops and the cards, filled as they happen."""
    stops, cards = [], []
    register = aura._register

    def registered(*args, **kwargs):
        if when == "before":  # the turn is flagged first: its card's record is void from the start
            stops.append(aura.toolbox.containment.stop_holder("thread:" + aura.thread_id, "a hold reaches this conversation"))
        card = register(*args, **kwargs)
        cards.append(card)
        if when == "after":  # the record waits, and the hold voids it
            stops.append(aura.toolbox.containment.stop_holder("thread:" + aura.thread_id, "a hold reaches this conversation"))
        return card

    aura._register = registered
    return stops, cards


def held_at_its_card(settings, when: str):
    aura, client = served(settings, tool_turn(PLAN, call("list_vault")), AIMessage("Hello."))
    stops, cards = hold_at_the_card(aura, when)
    seen = kinds(client.post("/v1/chat", json={"text": "Plan a note on tides."}, headers=AUTH))
    return aura, client, stops, cards, seen


def test_a_card_a_hold_voided_while_its_turn_ran_is_cleared_when_the_turn_ends(settings):
    # A hold stops a running turn by its name. It voids the card's record and tells the turn, and the
    # hold's own closing of the card is not run for a turn still at work (it is for a conversation with
    # no turn running). So the turn's end found a record it could no longer void and left the card in
    # memory: the app and Slack were offered a card that could only ever be refused.
    for when, reason in (("after", "a hold reaches this conversation"), ("before", "its turn was stopped by a hold")):
        aura, client, stops, cards, seen = held_at_its_card(settings, when)
        assert stops[0]["found"] == "signalled" and stops[0]["approvals"] == (1 if when == "after" else 0), stops
        assert seen[-2:] == ["stopped", "done"], seen
        record = aura.toolbox.state.approval(cards[0])
        assert record["state"] == "stale" and record["reason"] == reason  # the hold's record, as the hold wrote it
        assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}, when
        assert not aura.awaiting_approval and aura.approval_id is None
        from aura.brain import STOPPED_BY_HOLD

        # Every call of the stopped step reads the hold's note, as when the hold closes a card itself.
        assert results(aura) == {"make_plan": STOPPED_BY_HOLD, "list_vault": STOPPED_BY_HOLD}
        assert aura.toolbox.state.approval(cards[0])["reason"] == reason  # and the record keeps the hold's reason
        assert aura.toolbox.plans.active() == []  # nothing of the card was carried out
        assert aura.drop_stopped_card(record["turn_id"]) is False  # once


def test_the_holds_note_is_one_text_for_the_server_and_the_turns_end(settings):
    from aura import brain

    assert brain.STOPPED_BY_HOLD == "A security hold stopped this work; nothing was carried out."
    server = (ROOT / "src/aura/server.py").read_text()
    # The server closes such a card through the brain's own closing, which fails a waiting plan's step too.
    assert "aura.close_held_card(STOPPED_BY_HOLD)" in server and brain.STOPPED_BY_HOLD not in server
    assert "aura._settle(STOPPED_BY_HOLD)" not in server


def test_a_card_an_answer_claimed_stays_in_memory_when_its_turn_ends_stopped(settings):
    # The guard for the hold's branch: only a record that is stale is cleared. A claimed one is
    # `submitted`, its answer is being carried out, and neither the record nor the card is touched.
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Hello."))
    list(aura.stream("Make a Plans folder.", turn_id="t-0123456789ab"))
    card, state = aura.approval_id, aura.toolbox.state
    assert state.claim_approval(card)
    assert aura.drop_stopped_card("t-0123456789ab") is False
    assert aura.awaiting_approval and aura.approval_id == card and state.approval(card)["state"] == "submitted"
    assert "create_folder" not in results(aura)  # its call has no result: the answer's own run gives it one


def test_a_card_a_hold_voided_is_cleared_even_when_its_calls_cant_be_told_yet(settings):
    # As for a card the stop itself voids: the record is void, so the card never waits, whatever fails
    # while its calls are told. And a store that can't be read leaves everything as it was.
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Hello."))
    list(aura.stream("Make a Plans folder.", turn_id="t-0123456789ab"))
    card, state = aura.approval_id, aura.toolbox.state
    state.stop("thread:" + aura.thread_id, "a hold reaches this conversation")  # the hold's own write: the record is void
    read, calls = state.approval, []

    def second_read_fails(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise sqlite3.OperationalError("database is locked")
        return read(*args, **kwargs)

    state.approval = second_read_fails
    assert aura.drop_stopped_card("t-0123456789ab") is False and aura.awaiting_approval and aura.approval_id == card
    state.approval = read

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    aura._settle = full
    assert aura.drop_stopped_card("t-0123456789ab") is True
    assert not aura.awaiting_approval and aura.approval_id is None and aura.pending() is None


def test_a_slack_turn_a_hold_stopped_at_its_card_leaves_no_card_for_the_next_slack_message(settings):
    # The stopped turn's own reply never leaves for Slack: a send of stopped work is refused, and the
    # inbox says so. The card it left in memory was offered at the next message instead ("I'm still
    # waiting for your answer on the request above"), with nothing that could answer it.
    aura, _, remote, posted, ask = slack_server(settings, tool_turn(call("create_folder", path="Plans")), AIMessage("Hello."))
    stops, cards = hold_at_the_card(aura, "after")
    remote.handle(ask("Make a Plans folder."))
    assert stops[0]["found"] == "signalled" and posted == []
    assert not aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "stale"
    remote.handle(ask("allow"))  # a message like any other now, and nothing is created by it
    assert [said for _, said, _ in posted] == ["Hello."], posted
    assert not (settings.vault_dir / "Plans").exists()


# ── a Developer's finished change stays reviewable after a stop (Aura's amended rule, 2026-12-26) ──


def developer(settings, *script):
    """The server, with a Developer whose engine moves forms.md and adds a line to the Map (test_vault_tasks)."""
    from test_vault_tasks import ENGINES, TASK, FakeVaultContainer, tidy

    root = settings.vault_dir
    root.mkdir(parents=True, exist_ok=True)
    (root / "Map_of_the_Ascent.md").write_text("# Map\n\n## Index\n")
    (root / "forms.md").write_text("# The Forms\nThe Good, the True.\n")
    aura, client = served(settings, *(script or (tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Hello."))))
    container = FakeVaultContainer(tidy)
    aura.toolbox.developer.container, aura.toolbox.developer.engines = container, ENGINES
    return aura, client, container, root


def working_copies(settings) -> list[Path]:
    return sorted(settings.dev_dir.glob("v-*/work"))


def test_a_developers_finished_change_still_waits_after_its_turn_is_stopped(settings):
    # The engine has run and its changes are on the card. Dropping that card ended the task and deleted
    # its working copy for good: the work was lost to a Stop that came a moment after it finished. A card
    # whose actions are all `apply_change` keeps waiting after a stop, whether or not it was sent.
    aura, client, container, root = developer(settings)
    hand_off = kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    assert hand_off[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked, cards = stop_at_the_card(aura, client)  # the card of the changes, raised when the engine has finished
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(asked[0])
    assert seen[-3:] == ["approval", "stopped", "done"] and stops[0]["stopped"] is True and len(container.runs) == 1
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert waits is not None and waits["approval_id"] == cards[0]
    assert {a["tool"] for a in waits["actions"]} == {"apply_change"} and len(waits["actions"]) == 3
    assert aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "pending"
    assert len(aura.toolbox.developer.tasks) == 1 and len(working_copies(settings)) == 1  # the working copy is kept
    assert "ask_developer" not in results(aura)  # its call still waits for the answer
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()  # nothing is written before the answer
    # And it can still be answered: Allow for every change, and the changes reach the vault.
    answered = client.post("/v1/approvals", json={"approvals": [True] * 3, "approval_id": cards[0]}, headers=AUTH)
    assert answered.status_code == 200 and kinds(answered)[-1] == "done" and "error" not in kinds(answered), answered.text
    assert (root / "The_Absolute_R" / "forms.md").read_text() == "# The Forms\nThe Good, the True.\n" and not (root / "forms.md").exists()
    assert (root / "Map_of_the_Ascent.md").read_text().endswith("- Forms\n")
    assert "The user allowed 3 of 3 changes" in results(aura)["ask_developer"]
    assert aura.toolbox.state.approval(cards[0])["state"] == "done" and not aura.awaiting_approval
    assert working_copies(settings) == [] and len(container.runs) == 1  # the engine ran once, and its copy is gone now


def developers_change_card(settings, turn: str = "t-0123456789ab"):
    """A Developer's change card, raised by the turn named `turn`, without the server."""
    aura, _, _, root = developer(settings)
    list(aura.stream("Have Claude Code file my forms note."))
    list(aura.resume([True], turn_id=turn))
    assert {r["name"] for r in aura._pending.value["action_requests"]} == {"apply_change"}
    return aura, aura.approval_id, root


def test_a_developers_change_card_is_left_alone_by_the_drop_and_deny_still_answers_it(settings):
    aura, card, root = developers_change_card(settings)
    assert aura.toolbox.state.approval(card)["turn_id"] == "t-0123456789ab"
    for _ in range(2):  # asked again, it is left again
        assert aura.drop_stopped_card("t-0123456789ab") is False
        assert aura.awaiting_approval and aura.approval_id == card and aura.toolbox.state.approval(card)["state"] == "pending"
        assert len(working_copies(settings)) == 1 and "ask_developer" not in results(aura)
    list(aura.resume([False] * 3, approval_id=card))  # Deny for every change
    assert "The user allowed 0 of 3 changes" in results(aura)["ask_developer"]
    assert (root / "forms.md").exists() and working_copies(settings) == [] and not aura.awaiting_approval


def test_a_developers_change_card_a_hold_voided_is_cleared_all_the_same(settings):
    # The one exception: its record is stale, so no answer can ever be taken for it. It is cleared from
    # memory as any card a hold voided, and its task ends with nothing written, as the hold's own closing does.
    from aura.brain import STOPPED_BY_HOLD

    aura, card, root = developers_change_card(settings)
    aura.toolbox.state.stop("thread:" + aura.thread_id, "a hold reaches this conversation")  # the hold's own write
    assert aura.toolbox.state.approval(card)["state"] == "stale"
    assert aura.drop_stopped_card("t-0123456789ab") is True
    assert not aura.awaiting_approval and aura.pending() is None
    assert results(aura)["ask_developer"] == STOPPED_BY_HOLD
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists() and working_copies(settings) == []


def test_the_card_that_hands_a_task_to_a_developer_is_dropped_as_any_other(settings):
    # The rule is for the changes an engine has brought back (`apply_change`), which a drop would lose.
    # The card that asks whether to hand the task over has nothing to lose: nothing was sent yet.
    aura, client, container, _ = developer(settings)
    stops, asked, cards = stop_at_the_card(aura, client)
    seen = kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    joined(asked[0])
    assert seen[-3:] == ["approval", "stopped", "done"] and stops[0]["stopped"] is True
    assert results(aura)["ask_developer"] == STOPPED_UNANSWERED and container.runs == [] and working_copies(settings) == []
    nothing_waits(aura, client, cards[0])


# ── a review step whose card was dropped says so in the plan's progress text (Aura's ruling, 2026-12-26) ──

REVIEW_STEPS = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
                {"does": "Check the outline with the user", "tool": "review", "after": [1], "done_when": "approved"},
                {"does": "Save the note", "tool": "write_file", "after": [2], "done_when": "written"}]
DROPPED_REVIEW = ("s2: This review step's card was dropped when the turn was stopped. Raise it again before going on: "
                  "call review_step(step=\"s2\", note=what the user should look at).")


def review_dropped(settings, *after):
    """A plan whose s1 is done and whose review step s2 raised its card, and the turn was stopped at that
    card. `after`: what the model does in the turns that follow."""
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, client = served(settings, tool_turn(call("make_plan", goal="Write a note on tides", steps=REVIEW_STEPS)),
                          tool_turn(call("search_vault", query="tide")),
                          tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                          tool_turn(call("review_step", step="s2", note="Is a three-part outline right?")),
                          *after)
    assert kinds(client.post("/v1/chat", json={"text": "Make a plan for a note on tides."}, headers=AUTH))[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked, cards = stop_at_the_card(aura, client)  # the review step's card
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(asked[0])
    assert seen[-3:] == ["approval", "stopped", "done"] and stops[0]["stopped"] is True
    assert not aura.awaiting_approval and aura.toolbox.state.approval(cards[0])["state"] == "stale"
    assert aura.toolbox.plans.newest().steps["s2"].status == "running"  # dropped: it no longer waits for anybody
    return aura, client, cards


def test_a_review_step_whose_card_was_dropped_says_so_until_its_card_is_raised_again(settings):
    # The step is running again, and the progress text had a line for a running tool step and for a
    # waiting step, and none for this: nothing told the model to raise the review's card again.
    from aura.tools.plans import CONTINUED, progress

    aura, client, cards = review_dropped(settings, tool_turn(call("plan_status")),
                                         tool_turn(call("review_step", step="s2", note="Is a three-part outline right?")),
                                         AIMessage("The review passed."))
    store = aura.toolbox.plans
    text = progress(store.newest(), store)
    assert DROPPED_REVIEW in text.split("\n"), text
    assert "Next:" not in text and "Waiting for the user" not in text and "In progress" not in text  # nothing else is up: s3 waits for s2
    # The next turn: the model reads the line in plan_status and raises the card again. The step waits.
    seen = kinds(client.post("/v1/chat", json={"text": "Go on with the plan."}, headers=AUTH))
    assert seen[-2:] == ["approval", "done"], seen
    assert DROPPED_REVIEW in results(aura)["plan_status"].split("\n")
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert [a["tool"] for a in waits["actions"]] == ["review_step"] and waits["approval_id"] == cards[1] != cards[0]
    assert store.newest().steps["s2"].status == "waiting"
    text = progress(store.newest(), store)
    assert "was dropped" not in text and "Waiting for the user on s2" in text  # raised again: the line is gone
    # Continue on that card, and only that, ends the review done. The line never comes back.
    answered = client.post("/v1/approvals", json={"approvals": [True], "approval_id": waits["approval_id"]}, headers=AUTH)
    assert kinds(answered)[-1] == "done" and "error" not in kinds(answered)
    step = store.newest().steps["s2"]
    assert (step.status, step.outcome, step.summary) == ("done", "done", CONTINUED)
    assert results(aura)["review_step"].startswith(CONTINUED)
    text = progress(store.newest(), store)
    assert "was dropped" not in text and "Next: s3" in text


def test_a_dropped_review_step_still_ends_done_only_through_its_cards_continue(settings):
    # The rule to keep: a review step ends `done` only through its card's Continue. Running again after
    # the drop, it is not finished by the model's word, and Stop on the card raised again stops the plan.
    aura, client, _ = review_dropped(settings, tool_turn(call("finish_step", step="s2", outcome="done", summary="looks fine to me")),
                                     tool_turn(call("review_step", step="s2", note="Is a three-part outline right?")),
                                     AIMessage("Stopped."))
    store = aura.toolbox.plans
    seen = kinds(client.post("/v1/chat", json={"text": "Go on with the plan."}, headers=AUTH))
    assert seen[-2:] == ["approval", "done"], seen
    refused = results(aura)["finish_step"]
    assert refused.startswith("Not recorded: step s2 is a review: only the user ends it, with Continue on its card")
    assert DROPPED_REVIEW in refused.split("\n")  # and it is told again what to do instead
    step = store.newest().steps["s2"]
    assert (step.status, step.outcome) == ("waiting", None)  # the card raised again waits; nothing ended the step
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert [a["tool"] for a in waits["actions"]] == ["review_step"]
    client.post("/v1/approvals", json={"approvals": [False], "approval_id": waits["approval_id"]}, headers=AUTH)  # Stop
    plan = store.newest()
    assert plan.stopped and [s.status for s in plan.steps.values()] == ["done", "skipped", "skipped"]


def test_a_later_step_cant_start_while_the_review_step_it_waits_for_is_running(settings):
    # A plan's order is its steps' `after`: a step starts only when every step it names there is done.
    # So the step after a review can't start while the review is running again after a drop, by any way in.
    from aura.plans import PlanError
    from aura.tools.plans import off_path

    aura, client, _ = review_dropped(settings, tool_turn(call("finish_step", step="s3", outcome="done", summary="saved")),
                                     AIMessage("It can't go on yet."))
    store = aura.toolbox.plans
    plan = store.newest()
    assert plan.steps["s3"].after == ("s2",) and plan.ready() == []
    with pytest.raises(PlanError, match="step s3 can't start: it waits for s2"):
        plan.start("s3")
    aura._plan_steps.started("write_file")  # its tool about to run starts no step
    assert store.newest().steps["s3"].status == "pending"
    # Where the plan's path is enforced (the guided path), the step's tool is refused by name.
    assert off_path(store, "write_file").startswith("write_file belongs to step s3 of the plan, which comes after s2.")
    # And the model's own finish_step for it is refused.
    kinds(client.post("/v1/chat", json={"text": "Go on with the plan."}, headers=AUTH))
    assert "step s3 can't start: it waits for s2" in results(aura)["finish_step"]
    plan = store.newest()
    assert (plan.steps["s2"].status, plan.steps["s3"].status) == ("running", "pending")


# ── a plan's step whose card a hold voided ends failed (Aura's ruling on packet 10, 2026-12-26) ──

NOTE_STEPS = [{"does": "Find notes on tides", "tool": "search_vault", "done_when": "listed"},
              {"does": "Save the note", "tool": "write_file", "done_when": "saved", "after": [1]}]
HOLD_REASON = "a hold reaches this conversation"


def plan_at_its_steps_card(settings, *after, hold: str | None = None):
    """A running plan whose second step, write_file, raises its tool's card. `hold`: a security hold
    stops the running turn as that card is registered, just "before" or just "after" its record is
    written (the real stop, as `hold_at_the_card`); None, and the turn ends with the card waiting.
    `after`: what the model does in the turns that follow. Returns the stream of the turn that raised
    the card, and the stops and cards as `hold_at_the_card` fills them."""
    import dataclasses

    guided = dataclasses.replace(settings, guided_path=True)
    guided.vault_dir.mkdir(parents=True, exist_ok=True)
    (guided.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    aura, client = served(guided, tool_turn(call("make_plan", goal="Write a note on tides", steps=NOTE_STEPS)),
                          tool_turn(call("search_vault", query="tides")),
                          tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")),
                          *after)
    assert kinds(client.post("/v1/chat", json={"text": "Make a plan for a note on tides."}, headers=AUTH))[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, cards = hold_at_the_card(aura, hold) if hold else ([], [])
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    return aura, client, guided, seen, stops, cards


def the_held_step_failed_and_the_plan_asks(aura, guided) -> None:
    """What holds for the step once a hold has voided its card: it is failed with the hold's note, the
    plan has stopped itself and says to tell the user, and nothing takes the step up again."""
    from aura.brain import STOPPED_BY_HOLD
    from aura.plans import PlanError, Ruling
    from aura.tools.plans import focus, progress

    store = aura.toolbox.plans
    plan = store.newest()
    step = plan.steps["s2"]
    assert (step.status, step.outcome, step.summary) == ("failed", "failed", STOPPED_BY_HOLD), (step.status, step.outcome, step.summary)
    assert plan.state == "escalated" and plan.escalated == "a security hold stopped step s2" and store.active() == []
    text = progress(plan, store)
    assert "This plan stopped itself: a security hold stopped step s2." in text and "Tell the user which step failed" in text
    # Nothing retries by itself: no line says to, no tool belongs to the plan any more, a retry is
    # refused, and the step's tool about to run starts nothing.
    assert "Retry it now" not in text and "Next:" not in text and "Waiting for the user" not in text and "In progress" not in text
    assert focus(store) is None
    with pytest.raises(PlanError, match="stopped itself \\(a security hold stopped step s2\\)"):
        plan.retry("s2", Ruling("s2", "tried again", "to see", "nothing"))
    aura._plan_steps.started("write_file")
    again = store.newest().steps["s2"]
    assert (again.status, again.attempts) == ("failed", 1)
    assert not (guided.vault_dir / "Knowledge" / "tides-note.md").exists()  # nothing of the step was carried out


@pytest.mark.parametrize("when", ["after", "before"])
def test_a_plans_step_whose_card_a_hold_voided_ends_failed_and_the_plan_stops_and_asks(settings, when):
    # The step waited at its card and a hold stopped the turn. Left waiting, the plan said "ask them, then
    # finish it" for a card that was gone; set running again, the step would be taken up at the next turn
    # with nobody asking, after a security event. It ends failed with the hold's note, as a Deny ends it.
    from aura.brain import STOPPED_BY_HOLD

    aura, client, guided, seen, stops, cards = plan_at_its_steps_card(
        settings, tool_turn(call("plan_status")), AIMessage("The plan stopped itself."), hold=when)
    assert stops[0]["found"] == "signalled" and seen[-2:] == ["stopped", "done"], (stops, seen)
    assert aura.toolbox.state.approval(cards[0])["state"] == "stale" and not aura.awaiting_approval
    assert results(aura)["write_file"] == STOPPED_BY_HOLD
    the_held_step_failed_and_the_plan_asks(aura, guided)
    # The next turn is new work. The model asks how the plan stands and reads that it stopped itself.
    again = kinds(client.post("/v1/chat", json={"text": "How does the plan stand?"}, headers=AUTH))
    assert again[-1] == "done" and "approval" not in again and "error" not in again, again
    told = results(aura)["plan_status"]
    assert "This plan stopped itself: a security hold stopped step s2." in told and "Don't continue it" in told
    assert f"- s2 [failed] Save the note (write_file, after s1) — failed: {STOPPED_BY_HOLD}" in told.split("\n")
    the_held_step_failed_and_the_plan_asks(aura, guided)


def test_a_plans_step_ends_failed_too_when_a_hold_closes_its_card_with_no_turn_running(settings):
    # The same gap where the card waits between turns: the hold voids its record, and the server's own
    # closing of the card (`close_card`) gives its calls the hold's note. The step must not go on waiting.
    from aura.brain import STOPPED_BY_HOLD

    aura, client, guided, seen, _, _ = plan_at_its_steps_card(settings)
    assert seen[-2:] == ["approval", "done"]
    card = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    assert aura.toolbox.plans.newest().steps["s2"].status == "waiting"
    stop = aura.toolbox.containment.stop_holder("thread:" + aura.thread_id, HOLD_REASON)
    assert stop["found"] == "none" and stop["approvals"] == 1, stop
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    record = aura.toolbox.state.approval(card)
    assert (record["state"], record["reason"]) == ("stale", HOLD_REASON)
    assert results(aura)["write_file"] == STOPPED_BY_HOLD
    the_held_step_failed_and_the_plan_asks(aura, guided)


def test_a_review_step_whose_card_a_hold_voided_ends_failed_as_well(settings):
    # A review step ends done only through its card's Continue, so one left waiting for a card that a hold
    # voided could be ended by nothing the progress text names. It fails with the hold's note like any step.
    from aura.brain import STOPPED_BY_HOLD

    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    aura, client = served(settings, tool_turn(call("make_plan", goal="Write a note on tides", steps=REVIEW_STEPS)),
                          tool_turn(call("search_vault", query="tide")),
                          tool_turn(call("finish_step", step="s1", outcome="done", summary="none found")),
                          tool_turn(call("review_step", step="s2", note="Is a three-part outline right?")))
    assert kinds(client.post("/v1/chat", json={"text": "Make a plan for a note on tides."}, headers=AUTH))[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, cards = hold_at_the_card(aura, "after")
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    assert stops[0]["found"] == "signalled" and seen[-2:] == ["stopped", "done"], (stops, seen)
    plan = aura.toolbox.plans.newest()
    step = plan.steps["s2"]
    assert (step.status, step.outcome, step.summary) == ("failed", "failed", STOPPED_BY_HOLD), (step.status, step.outcome, step.summary)
    assert plan.state == "escalated" and [s.status for s in plan.steps.values()] == ["done", "failed", "skipped"]
    assert results(aura)["review_step"] == STOPPED_BY_HOLD and aura.toolbox.state.approval(cards[0])["state"] == "stale"


def test_a_plans_step_ends_failed_when_a_message_finds_its_conversation_held_at_the_card(settings):
    # The third place a hold closes a waiting card: a message to a conversation a hold reaches gets the one
    # answer of a held conversation, and its card is closed first. The plan is on hold then as well, and
    # its step must not be found still waiting for that card once the hold is lifted.
    import dataclasses

    from test_lineage import flag

    from aura.brain import HELD_CONTEXT, Text

    guided = dataclasses.replace(settings, guided_path=True)
    guided.vault_dir.mkdir(parents=True, exist_ok=True)
    (guided.vault_dir / "tides.md").write_text("Tides follow the moon.\n")
    aura, _ = make_aura(guided, tool_turn(call("make_plan", goal="Write a note on tides", steps=NOTE_STEPS)),
                        tool_turn(call("search_vault", query="tides")),
                        tool_turn(call("write_file", path="Knowledge/tides-note.md", content="Tides follow the moon.")))
    list(aura.stream("Make a plan for a note on tides."))
    list(aura.resume([True]))
    card, store = aura.approval_id, aura.toolbox.plans
    assert aura.awaiting_approval and store.newest().steps["s2"].status == "waiting"
    aura.toolbox.lineage.read(aura._holder(), guided.vault_dir / "tides.md", "0" * 64)
    flag(guided, aura, "tides.md")  # a hold on a file this conversation read; nothing has swept yet
    assert aura._held()
    assert list(aura.stream("Go on with the plan.")) == [Text(HELD_CONTEXT)]
    note = "This conversation used material that is now unavailable; nothing was carried out."
    assert not aura.awaiting_approval and aura.toolbox.state.approval(card)["state"] == "stale"
    plan = store.newest()
    step = plan.steps["s2"]
    assert (step.status, step.outcome, step.summary) == ("failed", "failed", note), (step.status, step.outcome, step.summary)
    assert plan.state == "escalated" and store.active() == []
    assert not (guided.vault_dir / "Knowledge" / "tides-note.md").exists()


DEVELOPER_STEPS = [{"does": "File the forms note", "tool": "ask_developer", "done_when": "filed"},
                   {"does": "Tell the user", "tool": "think", "after": [1], "done_when": "told"}]


@pytest.mark.parametrize("closed_by", ["the stopped turn's end", "the server, with no turn running", "the next message"])
def test_a_plans_developer_step_ends_failed_when_a_hold_voids_the_card_of_its_changes(settings, closed_by):
    # The card of a Developer's changes names `apply_change`, and the plan's step names `ask_developer`,
    # the call that raised it. Looked up by the card's action, no step was found: the step stayed running
    # and the plan said to finish it, after a hold had voided the card and ended the task.
    from test_vault_tasks import TASK

    from aura.brain import HELD_CONTEXT, STOPPED_BY_HOLD, Text
    from aura.tools.plans import progress

    aura, _, container, root = developer(
        settings, tool_turn(call("make_plan", goal="File my forms note", steps=DEVELOPER_STEPS)),
        tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Hello."))
    list(aura.stream("Make a plan to file my forms note."))
    list(aura.resume([True]))  # the plan's card, then the card that hands the task over
    assert [r["name"] for r in aura._pending.value["action_requests"]] == ["ask_developer"]
    list(aura.resume([True], turn_id="t-0123456789ab"))  # the engine runs, and the card of its changes is raised
    card, store = aura.approval_id, aura.toolbox.plans
    assert {r["name"] for r in aura._pending.value["action_requests"]} == {"apply_change"} and len(container.runs) == 1
    assert store.newest().steps["s1"].status == "running" and len(working_copies(settings)) == 1
    note = STOPPED_BY_HOLD
    if closed_by == "the stopped turn's end":
        aura.toolbox.state.stop("thread:" + aura.thread_id, HOLD_REASON)  # the hold's own write: the record is void
        assert aura.drop_stopped_card("t-0123456789ab") is True
    elif closed_by == "the server, with no turn running":
        stop = aura.toolbox.containment.stop_holder("thread:" + aura.thread_id, HOLD_REASON)
        assert stop["found"] == "none" and stop["approvals"] == 1, stop
    else:  # a message to a conversation a hold reaches: its card is closed first
        from test_lineage import flag

        aura.toolbox.lineage.read(aura._holder(), root / "forms.md", "0" * 64)
        flag(settings, aura, "forms.md")
        assert list(aura.stream("Go on with the plan.")) == [Text(HELD_CONTEXT)]
        note = "This conversation used material that is now unavailable; nothing was carried out."
    assert not aura.awaiting_approval and aura.toolbox.state.approval(card)["state"] == "stale"
    told = [str(m.content) for m in aura._state().values["messages"] if isinstance(m, ToolMessage) and m.name == "ask_developer"]
    assert told == [note]  # read as Aura's own housekeeping reads it: a held conversation is shown to no model
    plan = store.newest()
    step = plan.steps["s1"]
    assert (step.status, step.outcome, step.summary) == ("failed", "failed", note), (step.status, step.outcome, step.summary)
    assert plan.state == "escalated" and plan.escalated == "a security hold stopped step s1" and store.active() == []
    assert [s.status for s in plan.steps.values()] == ["failed", "skipped"]
    if closed_by != "the next message":  # that plan is on hold too, and shown to no one meanwhile
        text = progress(plan, store)
        assert "This plan stopped itself: a security hold stopped step s1." in text and "In progress" not in text
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists() and working_copies(settings) == []
    assert len(container.runs) == 1  # nothing ran the engine again


def test_a_voided_card_of_changes_fails_no_step_when_no_developer_call_waited_at_it(settings):
    # The step is found by the call that waited, not by the card alone: a card of changes with no
    # ask_developer call behind it in this conversation is no step's card.
    from types import SimpleNamespace

    from aura.brain import STOPPED_BY_HOLD

    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="File my forms note", steps=DEVELOPER_STEPS)), AIMessage("Hello."))
    list(aura.stream("Make a plan to file my forms note."))
    list(aura.resume([True]))
    store = aura.toolbox.plans
    store.change(store.active()[-1].id, lambda p: p.start("s1"))
    card = SimpleNamespace(value={"action_requests": [{"name": "apply_change", "args": {"path": "forms.md"}}]})
    aura._fail_held_steps(aura._held_requests(card), STOPPED_BY_HOLD)
    assert store.newest().steps["s1"].status == "running" and store.active() != []


# ── a Stop after a Developer's engine has finished keeps the work (Aura's ruling on packet 10, 2026-12-26) ──


def stop_when_the_engine_has_finished(aura, client, then=lambda status: None):
    """Press Stop when the Developer's engine has finished and its result exists (its changes are
    collected and the task waits for the decisions), before the tool raises the changes' card. `then`:
    what the tool does next, given its own way to say a status line. Returns the stops and the thread."""
    stops, asked = [], []
    developer = aura.toolbox.developer
    run_task = developer.run_task

    def finished(key, task, engine, folder, vault, on_status=lambda s: None):
        result = run_task(key, task, engine, folder, vault, on_status=on_status)
        assert result.changes and not result.stopped and aura.toolbox.state.record("vault_task", key)[0] == "awaiting"
        asked.append(press_stop(client, stops))
        then(on_status)
        return result

    developer.run_task = finished
    return stops, asked


def the_finished_change_waits_and_can_be_answered(settings, aura, client, container, root, allow: bool) -> None:
    """Aura's check: the working copy still exists and `pending` holds an `apply_change` card. And the
    card can be answered: Allow applies the changes, Deny drops them."""
    assert len(container.runs) == 1 and len(working_copies(settings)) == 1 and len(aura.toolbox.developer.tasks) == 1
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert waits is not None, "no card waits for the Developer's finished changes"
    assert {a["tool"] for a in waits["actions"]} == {"apply_change"} and len(waits["actions"]) == 3
    assert aura.awaiting_approval and aura.toolbox.state.approval(waits["approval_id"])["state"] == "pending"
    assert "ask_developer" not in results(aura)  # its call still waits for the answer
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()  # nothing is written before the answer
    # A message is refused while the card waits, as with any card, and the work is still there.
    assert client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH).status_code == 409
    assert len(working_copies(settings)) == 1
    answered = client.post("/v1/approvals", json={"approvals": [allow] * 3, "approval_id": waits["approval_id"]}, headers=AUTH)
    assert answered.status_code == 200 and kinds(answered)[-1] == "done" and "error" not in kinds(answered), answered.text
    if allow:
        assert (root / "The_Absolute_R" / "forms.md").read_text() == "# The Forms\nThe Good, the True.\n" and not (root / "forms.md").exists()
        assert (root / "Map_of_the_Ascent.md").read_text().endswith("- Forms\n")
    else:
        assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()
    assert f"The user allowed {3 if allow else 0} of 3 changes" in results(aura)["ask_developer"]
    assert aura.toolbox.state.approval(waits["approval_id"])["state"] == "done" and not aura.awaiting_approval
    assert working_copies(settings) == [] and len(container.runs) == 1  # the engine ran once, and its copy is gone now


@pytest.mark.parametrize("allow", [True, False])
def test_a_stop_after_the_engine_finished_and_before_its_card_keeps_the_work_and_raises_the_card(settings, allow):
    # The engine has finished and its result exists; the Stop lands before the changes' card is registered.
    # The stopped run registered no card, and the next message's settling ended the task and deleted its
    # working copy: finished work was lost to a Stop that could change nothing about it any more.
    aura, client, container, root = developer(settings)
    hand_off = kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    assert hand_off[-2:] == ["approval", "done"]
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked = stop_when_the_engine_has_finished(aura, client)
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(asked[0])
    assert seen[-2:] == ["stopped", "done"] and stops[0]["stopped"] is True, seen
    the_finished_change_waits_and_can_be_answered(settings, aura, client, container, root, allow)


def test_a_stop_seen_at_the_tools_last_status_line_keeps_the_finished_work_too(settings):
    # The same Stop, seen by the run at an event of the tool's own (a status line) and not at the run's end:
    # the run is closed there, while the tool goes on to raise its card.
    aura, client, container, root = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked = stop_when_the_engine_has_finished(aura, client, then=lambda status: status("Claude Code: collecting the changes…"))
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(asked[0])
    assert seen[-2:] == ["stopped", "done"] and stops[0]["stopped"] is True, seen
    the_finished_change_waits_and_can_be_answered(settings, aura, client, container, root, True)


def test_a_stop_while_the_engine_is_still_at_work_ends_the_task_as_before(settings):
    # The guard the other way: the rule is for a result that exists. An engine stopped at its work has
    # none, so no card is raised, nothing waits, and its working copy goes.
    from test_vault_tasks import ENGINES, FakeVaultContainer, tidy

    aura, client, _, root = developer(settings)
    container = FakeVaultContainer(tidy, delay=30.0)
    aura.toolbox.developer.container, aura.toolbox.developer.engines = container, ENGINES
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops, asked = [], []

    def stop_at_work():
        assert container.working.wait(WAIT_S), f"the engine did not start within {WAIT_S} s"
        asked.append(press_stop(client, stops))

    presser = threading.Thread(target=stop_at_work)
    presser.start()
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(presser, "the thread that presses Stop while the engine works")
    joined(asked[0])
    assert seen[-2:] == ["stopped", "done"] and stops[0]["stopped"] is True, seen
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    again = client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert again.status_code == 200 and kinds(again)[-1] == "done"
    assert working_copies(settings) == [] and aura.toolbox.developer.tasks == {} and (root / "forms.md").exists()


def test_a_finished_change_a_hold_stopped_gets_no_card(settings):
    # The rule is for the person's Stop. A turn a security hold stopped raises no card: a card of such a
    # turn is void from the start, so it could only ever be refused.
    aura, client, container, root = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    stops = []
    run_task = aura.toolbox.developer.run_task

    def finished(key, task, engine, folder, vault, on_status=lambda s: None):
        result = run_task(key, task, engine, folder, vault, on_status=on_status)
        stops.append(aura.toolbox.containment.stop_holder("thread:" + aura.thread_id, HOLD_REASON))
        return result

    aura.toolbox.developer.run_task = finished
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    assert stops[0]["found"] == "signalled" and seen[-2:] == ["stopped", "done"], (stops, seen)
    assert len(container.runs) == 1  # the engine had finished
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()


# ── work a hold stopped does not stay on disk (Aura's ruling on packet 11, 2026-12-26) ──


def held_when_the_engine_has_finished(settings, *script, the_turns_end: bool = True,
                                      said: str = "Have Claude Code file my forms note."):
    """The Developer's engine finishes, and a security hold stops the turn before the card of its
    changes is registered. `the_turns_end` False: the stopped turn's end leaves the task as it did
    before the ruling, so that what is checked is the backstop alone."""
    aura, client, container, root = developer(settings, *script)
    kinds(client.post("/v1/chat", json={"text": said}, headers=AUTH))
    for _ in script[:-2]:  # a plan's own card comes first
        plan_card = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
        kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": plan_card}, headers=AUTH))
    waits = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]
    assert [a["tool"] for a in waits["actions"]] == ["ask_developer"]
    if not the_turns_end:
        aura._raise_finished_change = lambda turn_id: False
    stops = []
    run_task = aura.toolbox.developer.run_task

    def finished(key, task, engine, folder, vault, on_status=lambda s: None):
        result = run_task(key, task, engine, folder, vault, on_status=on_status)
        assert result.changes and len(working_copies(settings)) == 1 and aura.toolbox.state.record("vault_task", key)[0] == "awaiting"
        stops.append(aura.toolbox.containment.stop_holder("thread:" + aura.thread_id, HOLD_REASON))
        return result

    aura.toolbox.developer.run_task = finished
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": waits["approval_id"]}, headers=AUTH))
    assert stops[0]["found"] == "signalled" and seen[-2:] == ["stopped", "done"] and len(container.runs) == 1, (stops, seen)
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    return aura, client, container, root


def nothing_of_the_task_is_left(settings, aura, root) -> None:
    """No working copy on disk, no task in memory, no record of a task that waits; nothing was written."""
    assert working_copies(settings) == [] and list(settings.dev_dir.glob("v-*")) == []
    assert aura.toolbox.developer.tasks == {}
    assert aura.toolbox.state.records("vault_task") == []
    assert (root / "forms.md").exists() and not (root / "The_Absolute_R").exists()


def test_a_finished_change_a_hold_stopped_leaves_no_working_copy_and_no_task(settings):
    # The stopped turn's end raised no card for a turn a hold stopped, and ended nothing either. No card
    # was in memory, so nothing that closes a held card found the task: its working copy and its record
    # stayed, through every later message of a held conversation, until someone pressed New Chat.
    from aura.brain import STOPPED_BY_HOLD

    aura, _, container, root = held_when_the_engine_has_finished(settings)
    nothing_of_the_task_is_left(settings, aura, root)
    assert results(aura)["ask_developer"] == STOPPED_BY_HOLD  # its call reads why
    events = [e["event"] for e in map(json.loads, settings.audit_log.read_text().splitlines())]
    assert events.count("vault_task_finished") == 1 and len(container.runs) == 1


def test_a_plans_developer_step_ends_failed_when_a_hold_stops_its_turn_after_the_engine_finished(settings):
    # With no card to void: the step was running in its own tool. It ends failed with the hold's note,
    # as where a hold voids the card of the changes, and the plan stops and asks.
    from test_vault_tasks import TASK

    from aura.brain import STOPPED_BY_HOLD

    aura, _, _, root = held_when_the_engine_has_finished(
        settings, tool_turn(call("make_plan", goal="File my forms note", steps=DEVELOPER_STEPS)),
        tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Hello."),
        said="Make a plan to file my forms note.")
    nothing_of_the_task_is_left(settings, aura, root)
    plan = aura.toolbox.plans.newest()
    step = plan.steps["s1"]
    assert (step.status, step.outcome, step.summary) == ("failed", "failed", STOPPED_BY_HOLD), (step.status, step.outcome, step.summary)
    assert plan.state == "escalated" and plan.escalated == "a security hold stopped step s1"


def test_a_card_of_finished_changes_a_hold_voided_as_it_was_written_leaves_no_task_either(settings):
    # The person's Stop keeps finished work by raising its card at the stopped turn's end. A hold that
    # lands as that card is written voids it from the start: it can't be answered, so its task ends there.
    from aura.brain import STOPPED_BY_HOLD

    aura, client, _, root = developer(settings)
    kinds(client.post("/v1/chat", json={"text": "Have Claude Code file my forms note."}, headers=AUTH))
    first = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    pressed, asked = stop_when_the_engine_has_finished(aura, client)
    holds, cards = hold_at_the_card(aura, "before")
    seen = kinds(client.post("/v1/approvals", json={"approvals": [True], "approval_id": first}, headers=AUTH))
    joined(asked[0])
    assert seen[-2:] == ["stopped", "done"] and pressed[0]["stopped"] is True and len(holds) == 1, (seen, holds)
    assert aura.toolbox.state.approval(cards[0])["state"] == "stale"
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None} and not aura.awaiting_approval
    nothing_of_the_task_is_left(settings, aura, root)
    assert results(aura)["ask_developer"] == STOPPED_BY_HOLD


@pytest.mark.parametrize("backstop", ["the hold's closing of the card", "the next message to a held conversation",
                                      "New Chat", "a restart"])
def test_a_task_the_stopped_turns_end_left_is_ended_by_what_comes_after(settings, backstop):
    # The stopped turn's end is where such a task ends. Each of these ends one it left all the same.
    from test_lineage import flag

    from aura.brain import HELD_CONTEXT, STOPPED_BY_HOLD, Text

    aura, client, _, root = held_when_the_engine_has_finished(settings, the_turns_end=False)
    assert len(working_copies(settings)) == 1 and len(aura.toolbox.developer.tasks) == 1  # left, as before the ruling
    assert [state for _, state, _ in aura.toolbox.state.records("vault_task")] == ["awaiting"]
    if backstop == "the hold's closing of the card":
        assert aura.close_held_card() is False  # no card waited
        assert results(aura)["ask_developer"] == STOPPED_BY_HOLD
    elif backstop == "the next message to a held conversation":
        aura.toolbox.lineage.read(aura._holder(), root / "forms.md", "0" * 64)
        flag(settings, aura, "forms.md")
        assert list(aura.stream("Go on.")) == [Text(HELD_CONTEXT)]
    elif backstop == "New Chat":
        assert client.post("/v1/conversation/new", json={}, headers=AUTH).status_code == 204
    else:
        aura, _ = make_aura(settings, AIMessage("Hello."), fresh=False)  # the server starts again
        assert not aura.awaiting_approval and aura.pending() is None
    nothing_of_the_task_is_left(settings, aura, root)
