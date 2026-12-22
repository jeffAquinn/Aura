"""The ONE (2026-12-04, approved by Aura): Neo may use the Aura app and approve its cards, except the
core. Spec: Aura_Vault/Aura/docs/specs/neo-protocol-trust-ledger-design.md, Part A (with
neo-the-one-and-moral-code-design.md)."""

import threading
from types import SimpleNamespace

import pytest

from aura.developer.computer import (
    ActionQueue,
    ComputerError,
    ComputerGrant,
    GrantedApp,
    StandingGrant,
)
from aura.neo_belief import neo_refusal

AURA = GrantedApp("local.aura.Aura", "Aura")
XCODE = GrantedApp("com.apple.dt.Xcode", "Xcode")


# Code and security review (2026-12-04): a list of core routes leaked, so Neo's marked requests are
# refused everywhere except an allowlist, and the two cards he may answer are checked themselves.
@pytest.mark.parametrize("path", [
    "/v1/hol/terminals/t1/belief", "/v1/hol/terminals/t1/computer", "/v1/hol/terminals/t1/override",
    "/v1/hol/terminals/t1/return", "/v1/hol/terminals/t1/send-back",
    "/v1/hol/history/push", "/v1/hol/restore-original", "/v1/hol/savepoints/s1/restore", "/v1/hol/savepoints",
    "/v1/hol/kept/k1/decide", "/v1/hol/builtin/start", "/v1/hol/terminals/t1/skills", "/v1/persona/reset",
    "/v1/secrets/github", "/v1/connections/slack/connect", "/v1/skills/x", "/v1/tasks/t1/decision", "/v1/builds",
    "/v1/web/sites/requests/r1", "/v1/models", "/v1/models/settings", "/v1/voice", "/v1/corrections",
    "/v1/changes/c1/undo", "/v1/anything-added-later",
])
def test_neo_is_refused_everywhere_but_the_allowlist(path):
    assert neo_refusal("POST", path)


@pytest.mark.parametrize("path", [
    "/v1/approvals", "/v1/chat", "/v1/chat/capacity", "/v1/hol/terminals/t1/decide", "/v1/hol/terminals/t1/message",
    "/v1/computer/result", "/v1/stop", "/v1/plans/stop",
])
def test_neo_may_answer_cards_talk_and_stop(path):
    assert neo_refusal("POST", path) is None
    assert neo_refusal("GET", "/v1/hol/terminals/t1/belief") is None  # reading is never refused


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "POST"])
@pytest.mark.parametrize("path", ["/v1/chats/c-1/messages", "/v1/chats/c-1/messages/"])
def test_neo_may_not_read_a_saved_chat(method, path):
    # The user's decision 2026-12-22, after Aura's review of read aloud: a saved chat is a private place (R2), and
    # the route that returns one whole is closed to Create, though other reading stays open.
    assert "private" in neo_refusal(method, path)
    assert neo_refusal("GET", "/v1/chats") is None  # the list of saved chats is not closed by this


def test_neo_may_approve_only_safe_chat_cards():
    from aura.neo_belief import neo_card_refusal

    card = lambda *actions: [{"tool": tool, "args": args} for tool, args in actions]
    assert neo_card_refusal(card(("write_file", {"path": "Wisdom/notes.md"}), ("make_plan", {}))) is None
    for tool, args in (("update_persona", {}), ("slack_send", {"text": "hi"}), ("ask_developer", {}),
                       ("develop_skill", {}), ("delete_path", {"path": "Wisdom/notes.md"}),
                       ("write_file", {"path": "Aura/src/aura/neo_belief.py"}), ("write_file", {"path": "aura/x.md"}),
                       ("write_file", {"path": "notes/constitution.md"})):
        assert neo_card_refusal(card((tool, args))), tool
    assert neo_card_refusal([]) is None


def test_the_server_refuses_neos_header_on_the_core(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "n" * 40
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    neo = {"Authorization": f"Bearer {token}", "X-Aura-Actor": "neo"}
    reply = client.post("/v1/hol/terminals/t1/belief", json={"level": "the_one"}, headers=neo)
    assert reply.status_code == 403 and "core" in reply.json()["error"]
    reply = client.post("/v1/hol/terminals/t1/belief", json={"level": "the_one"},
                        headers={"Authorization": f"Bearer {token}"})
    assert reply.status_code != 403  # the user's own request goes on to the route
    reply = client.get("/v1/chats/c-1/messages", headers=neo)
    assert reply.status_code == 403 and "private" in reply.json()["error"]  # the user's decision 2026-12-22
    assert client.get("/v1/chats/c-1/messages", headers={"Authorization": f"Bearer {token}"}).status_code == 404
    # Two actor headers: the Guard would read the last and the route the first (security review).
    reply = client.post("/v1/approvals", json={"approvals": []},
                        headers=[("Authorization", f"Bearer {token}"), ("X-Aura-Actor", "user"), ("X-Aura-Actor", "neo")])
    assert reply.status_code == 400


def test_aura_is_grantable_only_at_the_one(tmp_path):
    high, the_one = ComputerGrant(state="requested"), ComputerGrant(state="requested")
    with pytest.raises(ComputerError, match="Aura"):
        high.move("approved", [AURA], belief="high")
    the_one.move("approved", [AURA, XCODE], belief="the_one")
    assert the_one.allows(AURA.bundle_id)
    standing = StandingGrant(tmp_path / "computer_grant.json")
    standing.save([AURA, XCODE])
    assert standing.load("high") == [XCODE] and standing.load("the_one") == [AURA, XCODE]
    assert "local.aura.Aura" not in the_one.view("the_one")["excluded"]
    assert "local.aura.Aura" in the_one.view("high")["excluded"]


def _agent(tmp_path, session):
    from aura.hol_agent import HolAgent

    agent = object.__new__(HolAgent)
    agent.computer_actions = ActionQueue()
    agent.standing_computer = StandingGrant(tmp_path / "computer_grant.json")
    agent.audit = SimpleNamespace(record=lambda *a, **k: None)
    agent.log = SimpleNamespace(record=lambda *a, **k: None)
    agent._lock = threading.RLock()
    agent.sessions = {"t1": session}
    agent._session = lambda terminal_id: session
    return agent


def test_raising_to_the_one_makes_a_save_point_and_lowering_drops_aura(tmp_path):
    session = SimpleNamespace(terminal_id="t1", root=tmp_path / "t1", created="now", belief="low",
                              computer=ComputerGrant(state="approved", apps=[XCODE]))
    agent = _agent(tmp_path, session)
    made = []
    agent.savepoint = made.append
    agent.set_belief("t1", "the_one")
    assert len(made) == 1 and "The ONE" in made[0]
    session.computer.apps = [AURA, XCODE]
    agent.set_belief("t1", "high")
    assert session.computer.apps == [XCODE] and session.computer.state == "approved"
    session.computer.apps = [AURA]
    agent.set_belief("t1", "the_one")
    agent.set_belief("t1", "low")
    assert session.computer.state == "revoked"  # Aura was the only app: nothing is left to allow


def _decidable(tmp_path, belief):
    session = SimpleNamespace(terminal_id="t1", root=tmp_path / "t1", created="now", belief=belief, working=False, deciding=False, user_files=False,
                              pending=[SimpleNamespace(path="Wisdom/a.md"), SimpleNamespace(path="Wisdom/b.md")])
    agent = _agent(tmp_path, session)
    agent.decided = []
    agent.user_held = []

    def decides(s, decision, reason, user_held=False):
        agent.decided.append(decision)
        agent.user_held.append(user_held)
        return [f"Neo → {decision}"]

    agent._neo_decides = decides
    return agent


def test_neos_click_on_the_decide_card_goes_through_his_own_belief_rules(tmp_path):
    from aura.hol_agent import HolAgentError

    agent = _decidable(tmp_path, "the_one")
    assert agent.decide_for_neo("t1", [True, True], hold=False, override="")["output"] == ["Neo → allow"]
    agent.decide_for_neo("t1", [False, False], hold=False, override="")
    agent.decide_for_neo("t1", [], hold=True, override="")
    assert agent.decided == ["allow", "deny", "hold"] and agent.user_held == [False] * 3
    agent.sessions["t1"].user_files = True  # files the user held: his rules are told, so they refuse him
    agent.decide_for_neo("t1", [True, True], hold=False, override="")
    assert agent.user_held[-1] is True
    with pytest.raises(HolAgentError, match="review"):
        agent.decide_for_neo("t1", [True, True], hold=False, override="ship it anyway")
    with pytest.raises(HolAgentError, match="every file"):
        agent.decide_for_neo("t1", [True, False], hold=False, override="")
    with pytest.raises(HolAgentError, match="The ONE"):
        _decidable(tmp_path, "high").decide_for_neo("t1", [True, True], hold=False, override="")


def test_leaving_the_one_cancels_aura_actions_already_waiting(tmp_path):
    session = SimpleNamespace(terminal_id="t1", root=tmp_path / "t1", created="now", belief="the_one",
                              computer=ComputerGrant(state="approved", apps=[AURA, XCODE]))
    agent = _agent(tmp_path, session)
    agent.savepoint = lambda label: None
    cancelled = []
    agent.computer_actions.cancel_all = cancelled.append
    agent.set_belief("t1", "high")
    assert cancelled == ["t1"] and session.computer.apps == [XCODE]


def test_the_one_isnt_turned_on_without_its_save_point(tmp_path):
    from aura.hol_agent import HolAgentError

    session = SimpleNamespace(terminal_id="t1", root=tmp_path / "t1", created="now", belief="high",
                              computer=ComputerGrant())
    agent = _agent(tmp_path, session)

    def fail(label):
        raise OSError("disk full")

    agent.savepoint = fail
    with pytest.raises(HolAgentError, match="save point"):
        agent.set_belief("t1", "the_one")
    assert session.belief == "high"
