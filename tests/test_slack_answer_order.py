"""An answer given in Slack counts only if it was written after its card was shown there (Aura's
ruling, 2026-12-26): "ok" sent while the turn still ran said nothing about a card the owner hadn't
seen. Slack's own `ts` of the two messages decides, and when the order isn't known the message is
not an answer. (The Slack chat itself: test_slack_chat.py and test_command_stream.py.)"""

from __future__ import annotations

import threading

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage
from test_command_stream import mac_and_slack, wait_for
from test_slack_chat import OWNER, hear, listening, message, remote_chat  # noqa: F401 (listening: a fixture)

from aura.connections import ConnectionsError
from aura.connections.remote import MAX_REPLY, Ask, RemoteChat

ASKS = "Reply **allow** or **deny**."
EARLY_ALLOWS = ("ok", "yes", "👍", "Go ahead!")
EARLY_DENIES = ("no", "deny", "👎")


def plans_folder(settings, tmp_path, *after):
    """A Slack chat whose first turn ends at a card to create Plans: (aura, remote, posted, dm)."""
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Plans")), *after)
    return aura, *remote_chat(aura, None, tmp_path)


def still_pending(aura, settings) -> bool:
    record = aura.toolbox.state.approval(aura.approval_id) if aura.approval_id else None
    return bool(aura.awaiting_approval and record and record["state"] == "pending"
                and not (settings.vault_dir / "Plans").exists())  # fmt: skip


def test_an_ok_queued_while_the_turn_runs_leaves_the_card_pending(settings, tmp_path):
    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Created it."))
    stream = aura.stream

    def running(*args, **kwargs):
        remote.submit(dm("ok"))  # the owner writes it while the turn runs: it waits in the queue
        yield from stream(*args, **kwargs)

    aura.stream = running
    remote.submit(dm("Make a Plans folder."))
    assert wait_for(lambda: len(posted) == 2), posted
    card, reply = posted[0][1], posted[1][1]
    assert card.endswith(ASKS) and "create folder" in card
    assert "still waiting for your answer" in reply and "before I showed you" in reply
    assert still_pending(aura, settings)  # nothing was decided, and nothing ran
    assert not wait_for(lambda: len(posted) > 2, 0.2)


def test_an_ok_written_after_the_card_was_shown_allows_it(settings, tmp_path):
    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Created it."))
    remote.handle(dm("Make a Plans folder."))
    card = aura.approval_id
    remote.handle(dm("ok"))
    assert (settings.vault_dir / "Plans").is_dir() and posted[-1][1] == "Created it."
    assert aura.toolbox.state.approval(card)["state"] != "pending" and not aura.awaiting_approval


@pytest.mark.parametrize("word", [*EARLY_ALLOWS, *EARLY_DENIES])
def test_an_answer_word_written_before_the_card_was_shown_is_not_an_answer(settings, tmp_path, word):
    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Done."))
    asked, early = dm("Make a Plans folder."), dm(word)  # both written before the turn ran
    remote.handle(asked)
    remote.handle(early)
    assert "before I showed you" in posted[-1][1] and posted[-1][1].endswith(ASKS)
    assert still_pending(aura, settings)  # an early "no" decides nothing either
    remote.handle(dm(word))  # the same word, written after the card: an answer, as before
    allowed = word in EARLY_ALLOWS
    assert not aura.awaiting_approval and (posted[-1][1] == "Done.") == allowed  # a deny gets Aura's fixed refusal
    assert ("Denied by User" in posted[-1][1]) != allowed and (settings.vault_dir / "Plans").is_dir() == allowed


def test_a_second_ok_sent_with_the_first_doesnt_answer_the_next_card(settings, tmp_path):
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Plans")),
                        tool_turn(call("create_folder", path="Notes")), AIMessage("Both made."))  # fmt: skip
    remote, posted, dm = remote_chat(aura, None, tmp_path)
    remote.handle(dm("Make two folders."))
    first, second = dm("ok"), dm("ok")  # sent twice, after the first card
    remote.handle(first)
    assert (settings.vault_dir / "Plans").is_dir() and "Notes" in posted[-1][1] and posted[-1][1].endswith(ASKS)
    remote.handle(second)  # written before the card for Notes was shown
    assert "before I showed you" in posted[-1][1]
    assert aura.awaiting_approval and not (settings.vault_dir / "Notes").exists()
    remote.handle(dm("ok"))
    assert (settings.vault_dir / "Notes").is_dir() and posted[-1][1] == "Both made."


def test_an_ok_from_before_the_mac_answered_doesnt_answer_the_card_that_followed(settings):
    from test_server import post

    aura, client, remote, posted, ask = mac_and_slack(
        settings, tool_turn(call("create_folder", path="Plans")), tool_turn(call("create_folder", path="Notes")),
        AIMessage("Both made."))  # fmt: skip
    remote.handle(ask("Make two folders."))
    early = ask("ok")  # written in Slack as the Mac answered the first card
    post(client, "/v1/approvals", {"approvals": [True], "approval_id": aura.approval_id})
    assert wait_for(lambda: len(posted) == 2) and "Notes" in posted[-1][1] and posted[-1][1].endswith(ASKS)
    remote.handle(early)
    assert "before I showed you" in posted[-1][1]
    assert aura.awaiting_approval and not (settings.vault_dir / "Notes").exists()
    remote.handle(ask("ok"))  # after the card the Mac's answer led to was shown in Slack
    assert (settings.vault_dir / "Notes").is_dir() and posted[-1][1] == "Both made."


@pytest.mark.parametrize("ts", ["", "None", "soon", "1e99", "Infinity", "-1.5", "the card's own"])
def test_a_message_whose_time_cant_be_placed_after_the_card_is_not_an_answer(settings, tmp_path, ts):
    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Created it."))
    remote.handle(dm("Make a Plans folder."))
    if ts == "the card's own":
        ts = remote._shown[1]
    remote.handle(Ask(channel="D1", ts=str(ts), thread_ts=None, text="ok", place="a direct message"))
    assert "still waiting for your answer" in posted[-1][1] and still_pending(aura, settings)


def test_after_a_restart_the_card_is_shown_again_before_anything_answers_it(settings, tmp_path):
    aura, remote, posted, dm = plans_folder(settings, tmp_path)
    remote.handle(dm("Make a Plans folder."))
    card = aura.approval_id
    again, _ = make_aura(settings, AIMessage("Created it."), fresh=False)  # the server starts again
    assert again.approval_id == card and again.pending_origin()[0] == "slack"  # the card still waits, and is Slack's
    restarted = RemoteChat(aura=again, turn=threading.Lock(), post=remote._post, inbox=again.toolbox.live.inbox,
                           settings_path=tmp_path / "slack_chat.json")  # fmt: skip
    # Written somewhere else than where the card was asked: the card is not posted there, and nothing is decided.
    import dataclasses

    from aura.connections.remote import ELSEWHERE

    restarted.handle(dataclasses.replace(dm("ok"), channel="C9", place="#general"))
    assert posted[-1][0] == "C9" and posted[-1][1] == ELSEWHERE and "create folder" not in posted[-1][1]
    assert still_pending(again, settings)
    restarted.handle(dm("ok"))  # when Slack showed the card is no longer known: not an answer
    shown = posted[-1][1]
    assert "still waiting for your answer" in shown and "create folder" in shown and shown.endswith(ASKS)
    assert still_pending(again, settings)
    restarted.handle(dm("ok"))  # written after the card was shown again
    assert (settings.vault_dir / "Plans").is_dir() and posted[-1][1] == "Created it."


# ── an answer counts only in the channel where its card was shown (Aura's ruling on packet 11, 2026-12-26) ──


@pytest.mark.parametrize("word, allows", [("allow", True), ("ok", True), ("deny", False), ("no", False)])
def test_an_answer_word_written_in_another_channel_than_the_cards_decides_nothing(settings, tmp_path, word, allows):
    # The card is shown where it was asked, and is shown again only there. A word written after it in
    # another channel was taken as its answer all the same: an "ok" to something else, said where the
    # card had never been.
    import dataclasses

    from aura.connections.remote import ELSEWHERE_SHOWN

    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Created it."))
    remote.handle(dm("Make a Plans folder."))
    card = aura.approval_id
    assert posted[-1][0] == "D1" and posted[-1][1].endswith(ASKS) and aura.pending_origin()[1]["channel"] == "D1"
    remote.handle(dataclasses.replace(dm(word), channel="C9", place="#general"))  # written after the card, somewhere else
    assert posted[-1][0] == "C9" and posted[-1][1] == ELSEWHERE_SHOWN and "create folder" not in posted[-1][1]
    assert still_pending(aura, settings) and aura.approval_id == card  # nothing was decided, and nothing ran
    remote.handle(dataclasses.replace(dm(word), channel="D1", thread_ts="1766700000.000100"))  # the card's channel, in a thread
    assert not aura.awaiting_approval and aura.toolbox.state.approval(card)["state"] != "pending"
    assert (settings.vault_dir / "Plans").is_dir() == allows and (posted[-1][1] == "Created it.") == allows
    assert ("Denied by User" in posted[-1][1]) != allows


def test_a_message_in_another_channel_is_told_where_the_card_waits_and_not_of_a_request_above(settings, tmp_path):
    import dataclasses

    from aura.connections.remote import ELSEWHERE, ELSEWHERE_SHOWN

    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Created it."))
    remote.handle(dm("Make a Plans folder."))
    remote.handle(dataclasses.replace(dm("what's the weather?"), channel="C9", place="#general"))
    assert posted[-1][0] == "C9" and posted[-1][1] == ELSEWHERE_SHOWN and "above" not in ELSEWHERE_SHOWN
    assert ELSEWHERE_SHOWN != ELSEWHERE and "where I asked it" in ELSEWHERE_SHOWN and still_pending(aura, settings)
    remote.handle(dm("ok"))  # in the card's channel, as before
    assert (settings.vault_dir / "Plans").is_dir() and posted[-1][1] == "Created it."


@pytest.mark.parametrize("gone", ["the post failed", "no ts came back", "an empty ts came back"])
def test_a_card_slack_isnt_known_to_have_shown_is_shown_again_and_not_answered(settings, tmp_path, gone):
    aura, remote, posted, dm = plans_folder(settings, tmp_path, AIMessage("Created it."))
    post = remote._post

    def lost(*message):
        if gone == "the post failed":
            raise ConnectionsError("Slack said channel_not_found")
        post(*message)
        return None if gone == "no ts came back" else ""

    remote._post = lost
    remote.handle(dm("Make a Plans folder."))
    assert aura.awaiting_approval
    remote._post = post
    remote.handle(dm("ok"))  # written after the card was raised, but Slack never showed it
    assert "create folder" in posted[-1][1] and posted[-1][1].endswith(ASKS) and still_pending(aura, settings)
    remote.handle(dm("what's the weather?"))  # now it is shown: an ordinary message gets the reminder
    assert posted[-1][1] == "I'm still waiting for your answer on the request above. Reply **allow** or **deny**."
    remote.handle(dm("ok"))
    assert (settings.vault_dir / "Plans").is_dir() and posted[-1][1] == "Created it."


def test_a_card_cut_off_the_end_of_a_long_reply_was_not_shown(settings, tmp_path):
    long = "Here is everything. " * (MAX_REPLY // 20 + 1)
    aura, _ = make_aura(settings, AIMessage(content=long, tool_calls=[call("create_folder", path="Plans")]),
                        AIMessage("Created it."))  # fmt: skip
    remote, posted, dm = remote_chat(aura, None, tmp_path)
    remote.handle(dm("Tell me everything, then make a Plans folder."))
    assert "cut: it was too long" in posted[-1][1] and ASKS not in posted[-1][1] and aura.awaiting_approval
    remote.handle(dm("ok"))  # to the long reply: its card never reached Slack
    assert "create folder" in posted[-1][1] and posted[-1][1].endswith(ASKS) and still_pending(aura, settings)
    remote.handle(dm("ok"))
    assert (settings.vault_dir / "Plans").is_dir() and posted[-1][1] == "Created it."


def test_a_card_too_long_for_one_slack_message_can_be_denied_there_and_allowed_only_on_the_mac(settings, tmp_path):
    from aura.connections.remote import MAC_ONLY

    folders = [call("create_folder", path=f"Plans/a-folder-with-quite-a-long-name-for-its-card-number-{n:03d}") for n in range(190)]
    aura, _ = make_aura(settings, AIMessage(content="", tool_calls=folders), AIMessage("Done."))
    remote, posted, dm = remote_chat(aura, None, tmp_path)
    remote.handle(dm("Make them all."))
    assert "cut: it was too long" in posted[-1][1] and aura.awaiting_approval  # the first post didn't show it whole
    remote.handle(dm("ok"))  # not an answer: the card is shown again, as a count, since it can't be shown whole
    assert "190 actions" in posted[-1][1] and "too long to show whole" in posted[-1][1] and "cut:" not in posted[-1][1]
    remote.handle(dm("allow"))  # never from Slack: nobody read it here
    assert posted[-1][1] == MAC_ONLY and aura.awaiting_approval and not (settings.vault_dir / "Plans").exists()
    remote.handle(dm("deny"))  # and a deny is taken, so the conversation isn't held up for ever
    assert not aura.awaiting_approval and not (settings.vault_dir / "Plans").exists()


def test_the_listener_gives_each_message_slacks_own_time(listening):  # noqa: F811
    socket, _, sockets = listening
    hear(socket, sockets,
         message(OWNER, "make a Plans folder", "1766700000.000100", channel="D1", channel_type="im"),
         message(OWNER, "ok", "1766700001.000200", channel="D1", channel_type="im"))  # fmt: skip
    assert [(a.text, a.ts) for a in socket.chat.asks] == [("make a Plans folder", "1766700000.000100"),
                                                          ("ok", "1766700001.000200")]  # fmt: skip
