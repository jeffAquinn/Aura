"""Trinity: while a Neo session is live, Aura answers in ChatView as Trinity (neo-team-v2, T5)."""

from __future__ import annotations

from datetime import date

from conftest import make_aura
from fastapi.testclient import TestClient

import aura.server as server_module
from aura.hol import BUILTIN_NAME, HolManager
from aura.persona import (
    CONSTITUTION,
    NEO_HANDOFF_END,
    NEO_HANDOFF_START,
    TRINITY_GUIDANCE,
    system_prompt,
)
from aura.server import create_app

TOKEN = "t0ken-" + "x" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def test_trinity_is_added_beside_the_constitution_never_in_place_of_it(tmp_path):
    aura_prompt = system_prompt(date(2026, 12, 2), "test", tmp_path)
    trinity_prompt = system_prompt(date(2026, 12, 2), "test", tmp_path, trinity=True)

    assert TRINITY_GUIDANCE not in aura_prompt
    assert "labeled bar, line or pie" in aura_prompt
    assert TRINITY_GUIDANCE in trinity_prompt
    assert CONSTITUTION in trinity_prompt
    assert trinity_prompt.replace(TRINITY_GUIDANCE + "\n\n", "") == aura_prompt
    assert NEO_HANDOFF_START in TRINITY_GUIDANCE and NEO_HANDOFF_END in TRINITY_GUIDANCE


class TerminalStub:
    def __init__(self, *args, **kwargs):
        self.running: set[str] = set()

    def start(self, name):
        self.running.add("term-1")
        return {"id": "term-1", "running": True, "output": [], "next": 0}

    def status(self, terminal_id, after):
        return {"id": terminal_id, "running": terminal_id in self.running, "output": [], "next": 0}

    def stop(self, terminal_id):
        self.running.discard(terminal_id)
        return {"id": terminal_id, "running": False, "output": [], "next": 0}

    def stop_all(self):
        self.running.clear()


class AgentStub:
    def __init__(self, *args, **kwargs):
        self.sessions: dict[str, object] = {}

    def engines(self):
        return [{"name": "codex", "label": "Codex", "problem": None}]

    def measure(self):
        return {"files": 1, "bytes": 1, "within_limits": True}

    def kept(self):
        return []

    def start(self, terminal_id, skill, prompt, engine, project, belief="low", blueprint=None, adviser=None):  # 2026-12-03: Choices 5 and 1 at launch
        self.sessions[terminal_id] = object()
        return ["Codex is ready."]

    def stop(self, terminal_id):
        self.sessions.pop(terminal_id, None)

    def stop_all(self):
        self.sessions.clear()

    def neo_state(self, terminal_id):
        return None


def test_a_live_neo_session_makes_chatview_trinity_and_stop_brings_aura_back(settings, monkeypatch):
    settings.project_sandbox_dir.mkdir(parents=True)
    monkeypatch.setattr(server_module, "HolTerminal", TerminalStub)
    monkeypatch.setattr(server_module, "HolAgent", AgentStub)
    monkeypatch.setattr(HolManager, "start", lambda self, name, model, effort: {
        "session": name, "working_directory": str(settings.project_sandbox_dir), "model": model, "effort": effort,
        "prompt": "Run the Neo cycle.", "output": []})
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    snapshot = client.get("/v1/hol", headers=AUTH).json()["snapshot"]
    assert client.get("/v1/persona", headers=AUTH).json()["name"] == "Aura"

    started = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": snapshot, "engine": "codex"}, headers=AUTH)

    assert started.status_code == 200, started.text
    assert aura.trinity is True
    assert client.get("/v1/persona", headers=AUTH).json()["name"] == "Trinity"

    assert client.post("/v1/hol/terminals/term-1/stop", json={}, headers=AUTH).status_code == 200
    assert aura.trinity is False
    assert client.get("/v1/persona", headers=AUTH).json()["name"] == "Aura"


def test_trinitys_handoff_asks_for_the_check_the_server_runs():
    """W4b: the Check: line becomes the ticket's agreed check."""
    assert "  Check: one shell command, run in /work" in TRINITY_GUIDANCE
    assert "only that run counts as evidence" in TRINITY_GUIDANCE
