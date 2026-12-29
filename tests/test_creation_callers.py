"""Offline checks for direct answers outside HTTP. Every scripted answer is a denial."""
import ast
from pathlib import Path

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage
from test_slack_chat import remote_chat

from aura import main as terminal
from aura.brain import ApprovalNeeded


def test_resume_call_inventory():
    root = Path(__file__).parents[1] / "src/aura"
    sites = []
    for path in root.rglob("*.py"):
        source = path.read_text()
        if "resume" not in source and "answer_displayed" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Attribute) and node.attr in {"resume", "answer_displayed"}:
                sites.append((path.relative_to(root).as_posix(), ast.unparse(node)))
    # Include the three unrelated plan-step calls so another receiver cannot silently slip through.
    assert sorted(sites) == [
        ("brain.py", "self.answer_displayed"), ("brain.py", "self.resume"),
        ("connections/remote.py", "aura.resume"), ("main.py", "aura.answer_displayed"),
        ("server.py", "aura.resume"), ("tools/plans.py", "p.resume"),
        ("tools/plans.py", "p.resume"), ("tools/plans.py", "p.resume"),
    ]


def scripted(settings):
    return make_aura(settings, *(tool_turn(call("create_folder", path=name))
                                 for name in ("First", "Second")), AIMessage("Finished."))[0]


def ask(aura, name):
    events = list(aura.stream(f"Create {name}."))
    card, = [event for event in events if isinstance(event, ApprovalNeeded)]
    assert card.approval_id == aura.approval_id and card.approval_id
    return card


def decisions(aura):
    return [row for row in aura.toolbox.audit.entries() if row["event"] == "approval"]


def test_no_pending_and_replay_do_not_change_the_decision_log(settings):
    aura = scripted(settings)
    with pytest.raises(RuntimeError, match="Nothing is waiting"):
        list(aura.resume([False], approval_id="unsolicited"))
    assert not decisions(aura)
    first = ask(aura, "First")
    list(aura.resume([False], approval_id=first.approval_id))
    before = decisions(aura)
    assert len(before) == 1 and not aura.awaiting_approval
    with pytest.raises(RuntimeError, match="Nothing is waiting"):
        list(aura.resume([False], approval_id=first.approval_id))
    assert decisions(aura) == before


@pytest.mark.parametrize("surface", ["terminal", "chat"])
@pytest.mark.parametrize("mode", [
    "match", "multi", "interrupt", "replace", "withdraw", "withdraw_multi", "race", "fault", "prompt_fault",
])
def test_local_answer_stays_with_the_displayed_request(settings, monkeypatch, capsys, surface, mode):
    multi = mode in {"multi", "interrupt", "withdraw_multi"}
    if multi:
        aura, _ = make_aura(settings, tool_turn(call("create_folder", path="First"),
                                                call("create_folder", path="Another")))
    else:
        aura = scripted(settings)
    shown = []
    withdrawn = []
    cards = []
    stream = aura.stream

    def remember(*args, **kwargs):
        for event in stream(*args, **kwargs):
            if isinstance(event, ApprovalNeeded):
                cards.append(event)
            yield event

    monkeypatch.setattr(aura, "stream", remember)

    def withdraw():
        old = aura.approval_id
        assert old
        aura.new_conversation()
        withdrawn.append(aura.toolbox.state.approval(old))

    if mode in {"race", "fault"}:
        resume = aura.resume

        def during_resume(*args, **kwargs):
            withdraw()
            if mode == "fault":
                raise RuntimeError("unrelated fault")
            return resume(*args, **kwargs)

        monkeypatch.setattr(aura, "resume", during_resume)

    def answer(_):
        shown.append(aura.approval_id)
        if mode == "interrupt" and len(shown) == 1:
            raise KeyboardInterrupt
        if mode == "prompt_fault":
            withdraw()
            raise RuntimeError("Nothing is waiting for approval.")
        if mode == "replace":
            aura.new_conversation()
            ask(aura, "Second")
        elif mode.startswith("withdraw"):
            if mode == "withdraw_multi":
                assert len(aura.pending()["actions"]) == 2
            withdraw()
        return False

    def run():
        if surface == "chat":
            return aura.chat("Create First.", approve=answer)
        else:
            monkeypatch.setattr(terminal.Settings, "from_env", lambda: settings)
            monkeypatch.setattr(terminal.Settings, "start_problem", lambda self: None)
            monkeypatch.setattr(terminal, "Aura", lambda **kwargs: aura)
            monkeypatch.setattr(terminal.vault_map, "seed", lambda _: None)
            prompts = iter(["Create First.", "/exit"])

            def respond(prompt):
                if "Allow?" in prompt:
                    answer(prompt)
                    return "n"
                return next(prompts)

            monkeypatch.setattr("builtins.input", respond)
            terminal.main()
            return capsys.readouterr().out

    if mode in {"fault", "prompt_fault"}:
        message = "unrelated fault" if mode == "fault" else "Nothing is waiting for approval"
        with pytest.raises(RuntimeError, match=message):
            run()
        return
    if mode == "interrupt" and surface == "chat":
        # A Python caller owns its cancellation. It can still see the original pending request.
        with pytest.raises(KeyboardInterrupt):
            run()
        assert shown == [aura.approval_id] and aura.awaiting_approval and not decisions(aura)
        assert not any((settings.vault_dir / path).exists() for path in ("First", "Another"))
        return
    result = run()
    if mode == "replace":
        assert aura.awaiting_approval and aura.approval_id != shown[0]
        assert "Your answer was not applied." in result
        assert "Second" not in result and aura.approval_id not in result
        assert aura.toolbox.state.approval(aura.approval_id)["state"] == "pending"
        assert not decisions(aura)
    elif mode not in {"match", "multi", "interrupt"}:
        assert len(withdrawn) == 1
        assert "Your answer was not applied." in result
        assert not aura.awaiting_approval and not decisions(aura)
        assert shown[0] not in result and "Another" not in result
        assert aura.toolbox.state.approval(shown[0]) == withdrawn[0]
    else:
        card, = cards
        # Ctrl-C at a terminal question denies that question. The next one gets an explicit n.
        paths = ["First", "Another"] if multi else ["First"]
        assert not aura.awaiting_approval
        before = decisions(aura)
        assert [(row["args"]["path"], row["decision"]) for row in before] == [(p, "denied") for p in paths]
        record = aura.toolbox.state.approval(card.approval_id)
        assert aura.answer_displayed(card, lambda _: pytest.fail("Prompted again on replay")) is None
        assert decisions(aura) == before and aura.toolbox.state.approval(card.approval_id) == record
    assert shown == [cards[0].approval_id] * (2 if mode in {"multi", "interrupt"} else 1)
    assert not any((settings.vault_dir / name).exists() for name in ("First", "Second", "Another"))


def test_slack_reply_to_a_replaced_card_cannot_answer_the_next_one(settings, tmp_path):
    aura = scripted(settings)
    remote, _, dm = remote_chat(aura, None, tmp_path)
    remote.handle(dm("Create First."))
    first = aura.approval_id
    stale = dm("deny")
    aura.new_conversation()
    remote.handle(dm("Create Second."))
    second = aura.approval_id
    assert first and second and first != second
    remote.handle(stale)
    assert aura.awaiting_approval and aura.approval_id == second and not decisions(aura)
    remote.handle(dm("deny"))
    assert not aura.awaiting_approval and len(decisions(aura)) == 1
    assert not any((settings.vault_dir / name).exists() for name in ("First", "Second"))
