"""Permissions (Sprint 7, phase 1), T3: the two routes. permissions-design.md revision 2, section 2,
with Aura's rulings of 2026-12-24. Only the user changes a setting, through the app."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

from conftest import make_aura
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_server import AUTH, TOKEN, FakeKeeper

from aura import permissions as pm
from aura.capabilities import CAPABILITIES
from aura.server import create_app


def served(settings, *script):
    aura, _ = make_aura(settings, *script)
    return aura, TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")


def put(client, changes=None, reset=None, headers=AUTH):
    body = {key: value for key, value in (("changes", changes), ("reset", reset)) if value is not None}
    return client.put("/v1/permissions", json=body, headers=headers)


def events(aura, name):
    return [row for row in aura.toolbox.audit.entries() if row["event"] == name]


def test_get_lists_the_rows_by_family_with_their_settings(settings):
    """Every row of Aura's own, and a connection's only while its account is connected (none is here)."""
    _, client = served(settings)
    view = client.get("/v1/permissions", headers=AUTH).json()
    listed = {row["capability"]: row for family in view["families"] for row in family["rows"]}
    own = {row.name for row in CAPABILITIES if row.owner != "connection"}
    assert set(listed) >= own | {"list_connections"} and view["state"] == "ok" and view["held"] is False
    assert not {"gmail_read", "slack_send", "discord_read"} & set(listed)
    assert listed["read_file"]["setting"] == "allowed" and listed["read_file"]["choices"] == ["off", "ask", "allowed"]
    assert listed["write_file"]["choices"] == ["off", "ask"] and listed["write_file"]["locked"]
    assert client.get("/v1/permissions").status_code == 401  # the app's token, like every route


def test_put_changes_settings_and_answers_with_the_new_view(settings):
    aura, client = served(settings)
    answer = put(client, [{"capability": "read_file", "setting": "off"}, {"capability": "list_vault", "setting": "ask"}])
    assert answer.status_code == 200
    body = answer.json()
    assert body["changed"] == [{"capability": "read_file", "old": "allowed", "new": "off"},
                               {"capability": "list_vault", "old": "allowed", "new": "ask"}]
    listed = {row["capability"]: row["setting"] for family in body["families"] for row in family["rows"]}
    assert listed["read_file"] == "off" and listed["list_vault"] == "ask"
    assert aura.toolbox.permissions.off() == {"read_file"}
    assert [e["capability"] for e in events(aura, "permission_changed")] == ["read_file", "list_vault"]
    assert json.loads((settings.data_dir / pm.FILE).read_text())["settings"] == {"list_vault": "ask", "read_file": "off"}


def test_the_next_turn_is_built_from_the_new_settings(settings):
    aura, client = served(settings, AIMessage("ok"))
    put(client, [{"capability": "read_file", "setting": "off"}, {"capability": "list_vault", "setting": "ask"}])
    assert "read_file" not in {tool.name for tool in aura._tools}  # rebuilt under the turn lock, at once
    assert "list_vault" in aura._interrupt_on and "read_file" not in aura.toolbox.registered


def test_a_floor_cant_be_lowered(settings):
    aura, client = served(settings)
    for name in ("write_file", "run_python", "web_search", "slack_send", "make_plan"):
        answer = put(client, [{"capability": name, "setting": "allowed"}])
        assert answer.status_code == 409 and "always asks first" in answer.json()["error"], name
    answer = put(client, [{"capability": "read_file", "setting": "off"}, {"capability": "write_file", "setting": "allowed"}])
    assert answer.status_code == 409 and aura.toolbox.permissions.off() == frozenset()  # whole or not at all
    assert not events(aura, "permission_changed") and not (settings.data_dir / pm.FILE).exists()


def test_what_isnt_a_row_a_setting_or_a_change_is_refused(settings):
    aura, client = served(settings)
    assert put(client, [{"capability": "no_such_tool", "setting": "off"}]).status_code == 404
    assert put(client, [{"capability": "read_file", "setting": "sometimes"}]).status_code == 422
    assert put(client, [{"capability": "find_capabilities", "setting": "off"}]).status_code == 409
    assert put(client, [{"capability": "read_file"}]).status_code == 422
    assert put(client, [{"capability": "read_file", "setting": "off", "by": "Aura"}]).status_code == 422  # no extra fields
    assert put(client).status_code == 422 and put(client, []).status_code == 422  # nothing to do
    assert put(client, [{"capability": "read_file", "setting": "off"}], reset="all").status_code == 422  # one or the other
    assert put(client, reset="No such family").status_code == 404
    assert client.put("/v1/permissions", json={"changes": [{"capability": "x", "setting": "off"}] * 201},
                      headers=AUTH).status_code == 422
    assert aura.toolbox.permissions.off() == frozenset()


def test_reset_puts_a_family_or_everything_back(settings):
    aura, client = served(settings)
    put(client, [{"capability": "read_file", "setting": "off"}, {"capability": "web_search", "setting": "off"}])
    answer = put(client, reset="Files")
    assert answer.status_code == 200 and [c["capability"] for c in answer.json()["changed"]] == ["read_file"]
    assert aura.toolbox.permissions.off() == {"web_search"}
    assert put(client, reset="all").status_code == 200 and aura.toolbox.permissions.off() == frozenset()
    assert put(client, reset="all").json()["changed"] == []


def test_neo_cant_change_a_setting_through_the_app(settings):
    """The ONE: Create may use the Aura app, never Aura's core. Aura can't change her own permissions either:
    no tool reads or writes the store."""
    aura, client = served(settings)
    answer = put(client, [{"capability": "read_file", "setting": "off"}], headers={**AUTH, "x-aura-actor": "neo"})
    assert answer.status_code == 403 and aura.toolbox.permissions.off() == frozenset()
    assert put(client, reset="all", headers={**AUTH, "x-aura-actor": "neo"}).status_code == 403
    tools = {tool.name for tool in aura.toolbox.all_tools()}
    assert not [name for name in tools if "permission" in name]


def test_under_a_hold_a_setting_is_tightened_and_never_loosened(settings, monkeypatch):
    """Aura's P1 and answer 5 (2026-12-24)."""
    aura, client = served(settings)
    put(client, [{"capability": "read_file", "setting": "ask"}])
    monkeypatch.setattr(aura.toolbox.vault, "policy", lambda: SimpleNamespace(restricted=True))
    assert client.get("/v1/permissions", headers=AUTH).json()["held"] is True
    assert put(client, [{"capability": "read_file", "setting": "off"}]).status_code == 200
    for change in ([{"capability": "read_file", "setting": "ask"}], [{"capability": "read_file", "setting": "allowed"}]):
        answer = put(client, change)
        assert answer.status_code == 409 and "security hold" in answer.json()["error"]
    assert put(client, reset="all").status_code == 409 and put(client, reset="Files").status_code == 409
    assert put(client, reset="Web").json()["changed"] == []  # nothing to loosen there
    assert aura.toolbox.permissions.off() == {"read_file"}


def test_a_change_waits_for_a_turn_to_end_and_says_so_when_it_cant(settings, monkeypatch):
    """Aura's P2 (2026-12-24): the agent is never rebuilt under a turn in flight."""
    from aura import server

    monkeypatch.setattr(server, "PERMISSIONS_WAIT_S", 0.2)
    aura, client = served(settings)
    app_turn = client.app.state.turn
    assert app_turn.acquire(blocking=False)  # a turn is running
    try:
        answer = put(client, [{"capability": "read_file", "setting": "off"}])
        assert answer.status_code == 409 and "answering" in answer.json()["error"]
        assert aura.toolbox.permissions.off() == frozenset()
        released = threading.Timer(0.05, app_turn.release)
        monkeypatch.setattr(server, "PERMISSIONS_WAIT_S", 5.0)
        released.start()
        assert put(client, [{"capability": "read_file", "setting": "off"}]).status_code == 200  # it ended meanwhile
        released.join()
    finally:
        if app_turn.locked():
            app_turn.release()
    assert aura.toolbox.permissions.off() == {"read_file"}
