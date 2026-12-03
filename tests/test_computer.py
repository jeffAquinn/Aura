"""HOL Phase 5: Neo's computer use, server side (Aura/docs/specs/phase5-neo-computer-use-design.md)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from aura.developer import computer_mcp
from aura.developer.computer import (
    EXCLUDED,
    PER_SECOND,
    ActionQueue,
    ComputerBridge,
    ComputerError,
    ComputerGrant,
    GrantedApp,
)
from aura.developer.engines import ClaudeCodeWithCrew

XCODE = GrantedApp("com.apple.dt.Xcode", "Xcode")


def approved(*apps: GrantedApp) -> ComputerGrant:
    grant = ComputerGrant()
    grant.move("requested")
    grant.move("approved", list(apps or [XCODE]))
    return grant


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def bridge_for(tmp_path, grant, answer=None):
    """A bridge whose 'Aura.app' answers every action at once with `answer`."""
    queue, rows, clock = ActionQueue(), [], Clock()
    bridge = ComputerBridge(grant, queue, tmp_path / "computer", rows.append, clock)
    bridge.prepare()
    seen = []
    if answer is not None:
        def app():
            while True:
                action = queue.next(2.0)
                if action is None:
                    return
                seen.append(action)
                queue.complete(action["action_id"], answer)
        threading.Thread(target=app, daemon=True).start()
    return bridge, rows, clock, seen


# ── the grant ────────────────────────────────────────────────────────────────────────────────


def test_the_grant_moves_only_by_the_users_explicit_steps():
    grant = ComputerGrant()
    with pytest.raises(ComputerError):
        grant.move("approved", [XCODE])  # never straight from unavailable
    grant.move("requested")
    with pytest.raises(ComputerError, match="at least one app"):
        grant.move("approved", [])
    grant.move("approved", [XCODE])
    assert grant.allows("com.apple.dt.Xcode") and not grant.allows("com.apple.Notes")
    grant.move("revoked")
    assert not grant.allows("com.apple.dt.Xcode")
    with pytest.raises(ComputerError):
        grant.move("approved", [XCODE])  # a revoked grant is reset before it can be asked for again
    grant.move("unavailable")
    assert grant.apps == [] and grant.state == "unavailable"


@pytest.mark.parametrize("bundle", ["com.apple.Safari", "com.google.Chrome", "local.aura.Aura",
                                    "com.apple.systempreferences", "com.apple.Terminal", "com.1password.1password"])
def test_browsers_aura_settings_terminals_and_password_managers_cant_be_granted(bundle):
    grant = ComputerGrant()
    grant.move("requested")
    with pytest.raises(ComputerError, match="can't use"):
        grant.move("approved", [XCODE, GrantedApp(bundle, "x")])
    assert grant.state == "requested" and bundle in EXCLUDED


# ── the bridge's checks ──────────────────────────────────────────────────────────────────────


def test_without_an_approved_grant_every_action_is_refused(tmp_path):
    grant = ComputerGrant()
    bridge, rows, _clock, seen = bridge_for(tmp_path, grant, {"ok": True})
    result = bridge.handle({"tool": "screenshot", "args": {"app": "com.apple.dt.Xcode"}})
    assert result == {"ok": False, "error": "Phase 5 isn't approved for this session, so Neo has no computer use."}
    assert rows[-1]["allowed"] is False and seen == [] and grant.refused == 1


def test_an_app_the_user_didnt_name_is_refused(tmp_path):
    bridge, _rows, _clock, seen = bridge_for(tmp_path, approved(), {"ok": True})
    result = bridge.handle({"tool": "click", "args": {"app": "com.apple.Notes", "x": 1, "y": 1}})
    assert not result["ok"] and "isn't one of the apps the user named" in result["error"] and seen == []


def test_an_allowed_action_reaches_the_app_checked_and_typed_text_is_never_logged(tmp_path):
    bridge, rows, _clock, seen = bridge_for(tmp_path, approved(), {"ok": True, "text": "typed"})
    result = bridge.handle({"tool": "type_text", "args": {"app": "com.apple.dt.Xcode", "text": "secret words"}})
    assert result == {"ok": True, "text": "typed"}
    assert seen[0]["text"] == "secret words" and seen[0]["apps"] == ["com.apple.dt.Xcode"]
    assert rows == [{"tool": "type_text", "app": "com.apple.dt.Xcode", "allowed": True, "detail": "12 characters"}]
    assert "secret" not in json.dumps(rows)


@pytest.mark.parametrize(("tool", "args", "error"), [
    ("click", {"x": -1, "y": 5}, "Coordinates"),
    ("click", {"x": 1, "y": 5, "button": "middle"}, "left, right or double"),
    ("scroll", {"x": 1, "y": 1, "dy": 500}, "Scroll"),
    ("type_text", {"text": "x" * 2_001}, "Type 1 to"),
    ("key", {"combo": "cmd+shift+opt+ctrl+fn+q"}, "isn't a key"),
    ("format_disk", {}, "Unknown computer tool"),
])
def test_malformed_actions_are_refused_before_the_app_sees_them(tmp_path, tool, args, error):
    bridge, _rows, _clock, seen = bridge_for(tmp_path, approved(), {"ok": True})
    result = bridge.handle({"tool": tool, "args": {"app": "com.apple.dt.Xcode", **args}})
    assert not result["ok"] and error in result["error"] and seen == []


def test_the_rate_cap_refuses_a_burst(tmp_path):
    bridge, _rows, clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    for _ in range(PER_SECOND):
        assert bridge.handle({"tool": "list_windows", "args": {}})["ok"]
    assert "Too fast" in bridge.handle({"tool": "list_windows", "args": {}})["error"]
    clock.now += 1.1
    assert bridge.handle({"tool": "list_windows", "args": {}})["ok"]


def test_revoking_refuses_an_action_already_waiting_for_the_app(tmp_path):
    grant = approved()
    bridge, _rows, _clock, _seen = bridge_for(tmp_path, grant)  # no app answers
    result = {}
    worker = threading.Thread(target=lambda: result.update(bridge.handle(
        {"tool": "screenshot", "args": {"app": "com.apple.dt.Xcode"}})))
    worker.start()
    action = bridge.queue.next(2.0)  # the app picked it up...
    grant.move("revoked")  # ...and the user pressed Revoke
    worker.join(3)
    assert result == {"ok": False, "error": "Phase 5 was revoked."}
    assert bridge.queue.complete(action["action_id"], {"ok": True}) is False  # a late answer is dropped


# ── the container side: the MCP tool and the mailbox ────────────────────────────────────────


def test_the_mcp_tool_speaks_json_rpc_over_stdio_through_the_mailbox(tmp_path):
    bridge, _rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True, "png": "iVBORw0KGgo="})
    bridge.start()
    try:
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "screenshot", "arguments": {"app": "com.apple.dt.Xcode"}}},
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                     "params": {"name": "click", "arguments": {"app": "com.apple.Notes", "x": 1, "y": 1}}}]
        run = subprocess.run([sys.executable, "-I", computer_mcp.__file__],
                             input="\n".join(json.dumps(m) for m in messages) + "\n", capture_output=True,
                             text=True, timeout=30, check=True,
                             env={**os.environ, "AURA_COMPUTER_MAILBOX": str(tmp_path / "computer")})
    finally:
        bridge.stop()
    replies = {r["id"]: r for r in map(json.loads, run.stdout.splitlines())}
    assert replies[1]["result"]["serverInfo"]["name"] == "aura-computer"
    assert {t["name"] for t in replies[2]["result"]["tools"]} == {
        "list_windows", "screenshot", "click", "type_text", "key", "scroll"}
    assert replies[3]["result"] == {"content": [{"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}],
                                    "isError": False}
    assert replies[4]["result"]["isError"] is True and "isn't one of the apps" in replies[4]["result"]["content"][0]["text"]
    assert not list((tmp_path / "computer" / "requests").iterdir())  # every request was answered


def test_only_an_approved_session_gets_the_tool_and_its_mailbox(tmp_path):
    plain, granted = ClaudeCodeWithCrew({}), ClaudeCodeWithCrew({}, computer=True)
    assert "mcp__aura-computer" not in plain.command("x", 0.0)
    assert plain.command("x", 0.0)[plain.command("x", 0.0).index("--mcp-config") + 1] == '{"mcpServers": {}}'
    assert not any(inside == "/aura-computer" for _host, inside in plain.mounts(tmp_path))

    argv = granted.command("x", 0.0)
    assert "mcp__aura-computer" in argv[argv.index("--allowedTools"):argv.index("--disallowedTools")]
    assert json.loads(argv[argv.index("--mcp-config") + 1]) == {"mcpServers": {"aura-computer": {
        "command": "python3", "args": ["/etc/claude-code/computer_mcp.py"]}}}
    mounts = granted.mounts(tmp_path)
    assert (tmp_path / "computer" / "requests", "/aura-computer/requests") in mounts
    assert (tmp_path / "computer" / "responses", "/aura-computer/responses:ro") in mounts  # the server writes here
    granted.prepare(tmp_path)
    assert (tmp_path / "claude-managed" / "computer_mcp.py").read_text() == Path(computer_mcp.__file__).read_text()
    granted.finish(tmp_path)


# ── end to end through the server's routes (Docker, the shell and Aura.app are stubbed) ─────────


class ComputerDocker:
    """Plays Neo on Claude Code: one screenshot request through the mailbox, as computer_mcp.py would."""

    def __init__(self):
        self.runs = []

    def problem(self):
        return None

    def run(self, engine, workspace, run_dir, prompt, budget, timeout, on_event, stop,
            workspace_read_only=False, extra_read_only_mount=None):
        import time

        from aura.developer.container import RunOutcome

        self.runs.append(engine)
        if not getattr(engine, "computer", False):
            return RunOutcome(exit_code=0, ok=True, result="No computer tools this turn.")
        mailbox = run_dir / "computer"
        (mailbox / "requests" / "abcdef0123.json").write_text(json.dumps(
            {"tool": "screenshot", "args": {"app": "com.apple.dt.Xcode"}}))
        answer = mailbox / "responses" / "abcdef0123.json"
        for _ in range(200):
            if answer.exists():
                return RunOutcome(exit_code=0, ok=True, result="Saw Xcode: " + json.loads(answer.read_text())["text"])
            time.sleep(0.05)
        return RunOutcome(exit_code=0, ok=True, result="no answer")


def test_phase_5_end_to_end_approve_act_and_revoke(settings, monkeypatch):
    from conftest import make_aura
    from fastapi.testclient import TestClient
    from test_trinity import TerminalStub

    import aura.server as server_module
    from aura.developer.engines import ClaudeCode
    from aura.hol import BUILTIN_NAME, HolManager
    from aura.server import create_app

    token = "t0ken-" + "y" * 40
    auth = {"Authorization": f"Bearer {token}"}
    project = settings.project_sandbox_dir
    project.mkdir(parents=True)
    (project / "answer.txt").write_text("original")
    monkeypatch.setattr(server_module, "HolTerminal", TerminalStub)
    monkeypatch.setattr(HolManager, "start", lambda self, name, model, effort: {
        "session": name, "working_directory": str(project), "model": model, "effort": effort,
        "prompt": "Run.", "output": []})
    monkeypatch.setattr(ClaudeCode, "problem", lambda self, secrets: None)
    aura, _ = make_aura(settings)
    docker = ComputerDocker()
    aura.toolbox.developer.container = docker
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    overview = client.get("/v1/hol", headers=auth).json()
    terminal = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": overview["snapshot"], "engine": "claude"},
                           headers=auth).json()["terminal"]["id"]
    route = f"/v1/hol/terminals/{terminal}/computer"

    # Before approval: no tools, no mailbox.
    client.post(f"/v1/hol/terminals/{terminal}/message", json={"message": "Look at Xcode."}, headers=auth)
    assert docker.runs[-1].computer is False

    # A browser can't be granted; Xcode can.
    assert client.post(route, json={"action": "request"}, headers=auth).json()["state"] == "requested"
    refused = client.post(route, json={"action": "approve", "apps": [{"bundle_id": "com.apple.Safari"}]}, headers=auth)
    assert refused.status_code == 409 and "browser use stays in ChatView" in refused.json()["error"]
    granted = client.post(route, json={"action": "approve", "apps": [{"bundle_id": "com.apple.dt.Xcode",
                                                                      "name": "Xcode"}]}, headers=auth).json()
    assert granted["state"] == "approved" and granted["apps"] == [{"bundle_id": "com.apple.dt.Xcode", "name": "Xcode"}]

    # Aura.app long-polls, acts, and answers.
    acted = []

    def app():
        action = client.get("/v1/computer/next", headers=auth).json()
        acted.append(action)
        client.post("/v1/computer/result", json={"action_id": action["action_id"], "ok": True, "text": "1 window"},
                    headers=auth)

    worker = threading.Thread(target=app, daemon=True)
    worker.start()
    reply = client.post(f"/v1/hol/terminals/{terminal}/message", json={"message": "Look at Xcode."}, headers=auth)
    worker.join(10)
    output = reply.json()["output"]
    assert docker.runs[-1].computer is True
    assert acted[0]["tool"] == "screenshot" and acted[0]["apps"] == ["com.apple.dt.Xcode"]
    assert "Neo → screenshot in com.apple.dt.Xcode" in output and any("Saw Xcode: 1 window" in line for line in output)
    assert reply.json()["neo"]["computer"]["actions"] == 1

    # Revoke: the next turn has no tools again, and a stale result is refused.
    assert client.post(route, json={"action": "revoke"}, headers=auth).json()["state"] == "revoked"
    client.post(f"/v1/hol/terminals/{terminal}/message", json={"message": "Again."}, headers=auth)
    assert docker.runs[-1].computer is False
    late = client.post("/v1/computer/result", json={"action_id": acted[0]["action_id"], "ok": True}, headers=auth)
    assert late.status_code == 409
    audit = settings.audit_log.read_text()
    assert '"hol_computer_grant"' in audit and '"hol_computer_action"' in audit
    client.post(f"/v1/hol/terminals/{terminal}/stop", json={}, headers=auth)


# ── security review (Phase 5): the mailbox never follows a link, and system shortcuts are refused ─


def test_a_request_file_that_is_a_link_is_never_read_and_its_target_survives(tmp_path):
    bridge, rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    secret = tmp_path / "secret.json"
    secret.write_text('{"tool": "list_windows", "args": {}}')
    (tmp_path / "computer" / "requests" / "abcdef0123.json").symlink_to(secret)

    bridge.poll_once()

    assert secret.read_text() == '{"tool": "list_windows", "args": {}}' and rows == []  # not read, not deleted
    assert not (tmp_path / "computer" / "requests" / "abcdef0123.json").exists()  # the link itself is gone


def test_a_requests_folder_swapped_for_a_link_is_not_followed(tmp_path):
    bridge, rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "abcdef0123.json").write_text('{"tool": "list_windows", "args": {}}')
    (elsewhere / "settings.json").write_text("{}")
    requests = tmp_path / "computer" / "requests"
    requests.rmdir()
    requests.symlink_to(elsewhere)

    assert bridge.poll_once() is False
    assert sorted(p.name for p in elsewhere.iterdir()) == ["abcdef0123.json", "settings.json"] and rows == []

    bridge.prepare()  # the next run: the link is removed, never followed, and real folders return
    assert sorted(p.name for p in elsewhere.iterdir()) == ["abcdef0123.json", "settings.json"]
    assert requests.is_dir() and not requests.is_symlink()


def test_a_response_name_planted_as_a_link_is_replaced_not_written_through(tmp_path):
    bridge, _rows, _clock, _seen = bridge_for(tmp_path, approved(), {"ok": True, "text": "1 window"})
    target = tmp_path / "zshrc"
    target.write_text("# the user's file\n")
    (tmp_path / "computer" / "responses" / "abcdef0123.json").symlink_to(target)
    (tmp_path / "computer" / "requests" / "abcdef0123.json").write_text('{"tool": "list_windows", "args": {}}')

    bridge.poll_once()

    assert target.read_text() == "# the user's file\n"
    answer = tmp_path / "computer" / "responses" / "abcdef0123.json"
    assert not answer.is_symlink() and json.loads(answer.read_text())["text"] == "1 window"


@pytest.mark.parametrize("combo", ["cmd+space", "ctrl+space", "cmd+tab", "cmd+shift+4", "cmd+option+escape",
                                   "ctrl+left", "f11", "fn+f", "cmd+h"])
def test_system_shortcuts_that_act_outside_the_named_apps_are_refused(tmp_path, combo):
    bridge, _rows, _clock, seen = bridge_for(tmp_path, approved(), {"ok": True})
    result = bridge.handle({"tool": "key", "args": {"app": "com.apple.dt.Xcode", "combo": combo}})
    assert not result["ok"] and seen == []


def test_revoking_one_session_leaves_another_sessions_actions_waiting():
    queue = ActionQueue()
    queue._waiting = [{"action_id": "a", "session": "t1"}, {"action_id": "b", "session": "t2"}]
    queue.cancel_all("t1")
    assert [a["action_id"] for a in queue._waiting] == ["b"]
