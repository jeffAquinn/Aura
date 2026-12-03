"""Trinity on Codex/Claude Code in ChatView during a Neo session (neo-team-v2, T6)."""

from __future__ import annotations

import threading

import pytest
from conftest import make_aura
from fastapi.testclient import TestClient
from test_hol_agent import DeveloperStub

import aura.server as server_module
from aura.audit import AuditLog
from aura.brain import Status, Text
from aura.developer.container import RunOutcome
from aura.developer.engines import EngineEvent
from aura.hol_agent import HolAgent
from aura.persona import TRINITY_GUIDANCE
from aura.server import create_app
from aura.tools.vault import Vault
from aura.trinity_agent import TrinityAgent, TrinityError

TOKEN = "t0ken-" + "x" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def live_neo(settings):
    project = settings.vault_dir / "Aura"
    project.mkdir(parents=True)
    (project / "answer.txt").write_text("original")
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    hol_agent = HolAgent(developer, Vault(settings.vault_dir, audit), audit)
    hol_agent.start("terminal", "neo_session_protocol", "Work.", "codex", project)
    hol_agent.send("terminal", "Change answer.txt.")  # Neo leaves one change pending
    return developer, hol_agent, audit


@pytest.mark.usefixtures("editing_turns")
def test_trinity_reads_neos_workspace_read_only_and_answers_while_neo_is_busy(settings):
    developer, hol_agent, audit = live_neo(settings)
    session = hol_agent.sessions["terminal"]
    calls = []

    def run(engine, workspace, run_dir, prompt, budget, timeout, on_event, stop, workspace_read_only=False, **kwargs):
        calls.append({"workspace": workspace, "read_only": workspace_read_only, "prompt": prompt, "engine": engine.name})
        on_event(EngineEvent("status", "Reading Aura/answer.txt"))
        return RunOutcome(exit_code=0, ok=True, result="Plan: keep the change; Smith should review it.")

    developer.container.run = run
    trinity = TrinityAgent(developer, hol_agent, audit)
    assert developer._busy.acquire(blocking=False)  # Neo is mid-turn
    try:
        events = list(trinity.turn("Review Neo's change.", "codex", threading.Event()))
    finally:
        developer._busy.release()

    assert calls[0]["workspace"] == session.work and calls[0]["read_only"] is True
    assert TRINITY_GUIDANCE in calls[0]["prompt"]
    assert "change 'Aura/answer.txt'" in calls[0]["prompt"]  # Neo's pending change is in view
    assert "Review Neo's change." in calls[0]["prompt"]
    assert any(isinstance(e, Status) and "Reading Aura/answer.txt" in e.text for e in events)
    assert events[-1] == Text("Plan: keep the change; Smith should review it.")
    # The next turn carries the conversation.
    list(trinity.turn("And then?", "codex", threading.Event()))
    assert "Trinity: Plan: keep the change" in calls[-1]["prompt"]
    hol_agent.stop("terminal")


def test_trinity_refuses_without_a_live_neo_session(settings):
    audit = AuditLog(settings.audit_log)
    developer = DeveloperStub(settings)
    trinity = TrinityAgent(developer, HolAgent(developer, Vault(settings.vault_dir, audit), audit), audit)
    with pytest.raises(TrinityError, match="Neo session"):
        trinity.turn("Plan it.", "codex", threading.Event())


class TrinityStub:
    def __init__(self, *args, **kwargs):
        self.turns = []

    def turn(self, text, engine, cancel):
        self.turns.append((text, engine))
        return iter([Status("[Trinity · Codex] Reading"), Text("Trinity's plan.")])


def test_chatview_codex_goes_to_trinity_only_while_a_neo_session_is_live(settings, monkeypatch):
    monkeypatch.setattr(server_module, "TrinityAgent", TrinityStub)
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")

    aura.trinity = True
    reply = client.post("/v1/chat", json={"text": "Plan the slice.", "developer": "codex"}, headers=AUTH)

    assert reply.status_code == 200
    import json
    said = "".join(json.loads(line[6:])["text"] for line in reply.text.splitlines()
                   if line.startswith("data: ") and '"text"' in line and "Trinity ·" not in line)
    assert said == "Trinity's plan."
    # H3: the exchange joins Aura's conversation and survives a restart.
    assert aura.transcript()[-2:] == [{"role": "user", "text": "Plan the slice."},
                                      {"role": "aura", "text": "Trinity's plan."}]
    restarted, _ = make_aura(settings, fresh=False)
    assert restarted.transcript()[-1] == {"role": "aura", "text": "Trinity's plan."}
    assert "Ollama" not in reply.text  # never routed through the Developer-handoff model choice
