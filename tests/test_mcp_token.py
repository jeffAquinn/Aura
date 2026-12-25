"""A custom server's pasted token (the MCP host's ticket T6; mcp-host-design.md section 6; R6).

It is kept in the Keychain as `conn.<id>.token`, goes as a bearer header to the connection's own host and
nowhere else, is masked wherever text is masked, and is removed with the connection. It is never in the
store of pins, a card, a route's answer, the audit log or an error."""

from __future__ import annotations

import json
import time

import httpx
import pytest
from conftest import make_aura
from fastapi.testclient import TestClient
from mcp_fakes import PUBLIC, URL, FakeServer, resolver
from test_server import AUTH, TOKEN, FakeKeeper

from aura.connections import mcp_host as mh
from aura.secrets import SecretError, connection_token
from aura.server import create_app

SECRET = "tok-" + "Abcdef0123456789xyz"
NAME = "conn.acme.token"


def served(settings, server: FakeServer):
    aura, _ = make_aura(settings)
    aura.toolbox.mcp.connect = lambda s, token: mh.Session(s.url, token=token, inner=httpx.MockTransport(server),
                                                           resolve=resolver(PUBLIC))
    return aura, TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")


def add(client, token=SECRET, server_id="acme"):
    body = {"id": server_id, "name": "Acme Notes", "url": URL, **({"token": token} if token is not None else {})}
    answer = client.post("/v1/mcp", json=body, headers=AUTH)
    task = answer.json()
    if answer.status_code == 202:
        for _ in range(500):
            task = client.get(f"/v1/tasks/{task['id']}", headers=AUTH).json()
            if task["stage"] != "auditing":
                break
            time.sleep(0.01)
    return answer.status_code, task


def everything_written(settings) -> str:
    return "".join(p.read_text(errors="replace") for folder in (settings.data_dir, settings.audit_log.parent)
                   for p in folder.rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl", ".md", ".txt", ".log"))


def test_the_name_of_a_connections_token():
    assert connection_token("acme") == NAME
    for bad in ("Acme", "a.b", "", "x" * 17, "skill_x"):
        with pytest.raises(SecretError):
            connection_token(bad)


def test_the_token_is_kept_in_the_keychain_and_used_for_the_servers_own_list(settings):
    server = FakeServer()
    aura, client = served(settings, server)
    status, task = add(client)
    assert status == 202 and task["stage"] == "awaiting"
    # Until the card is approved the token is held in memory for the review: the Keychain has nothing for a
    # server the user hasn't approved. It is used for the server's own list, and masked meanwhile.
    assert aura.toolbox.secrets.get(NAME) is None and aura.toolbox.secrets.held("acme") == SECRET
    assert SECRET not in aura.toolbox.masker.mask(f"x {SECRET} y")
    assert all(r.headers["authorization"] == f"Bearer {SECRET}" for r in server.requests) and server.requests
    assert task["connection"]["credential"] == "a token you pasted"
    assert SECRET not in json.dumps(task) and SECRET not in client.get("/v1/mcp", headers=AUTH).text
    client.post("/v1/mcp/acme/decide", json={"task": task["id"], "approve": True, "tools": ["echo"]}, headers=AUTH)
    assert aura.toolbox.secrets.get(NAME) == SECRET and aura.toolbox.secrets.held("acme") is None  # the connection's now
    aura.toolbox.masker.refresh()
    assert SECRET not in aura.toolbox.masker.mask(f"x {SECRET} y")  # masked as the connection's own, from the Keychain
    listed = client.get("/v1/mcp", headers=AUTH).json()["servers"][0]
    assert listed["credential"] == "a token you pasted" and SECRET not in json.dumps(listed)
    assert SECRET not in everything_written(settings)  # not in the pins, the history or the audit log
    assert [e for e in aura.toolbox.audit.entries() if e["event"] == "secret_set"][-1]["name"] == NAME


def test_a_server_added_with_no_token_has_none(settings):
    server = FakeServer()
    aura, client = served(settings, server)
    _, task = add(client, token=None)
    assert task["connection"]["credential"] == "none" and aura.toolbox.secrets.get(NAME) is None
    assert all("authorization" not in r.headers for r in server.requests)


def test_the_token_is_masked_wherever_text_is_masked(settings):
    aura, client = served(settings, FakeServer())
    add(client)
    assert SECRET not in aura.toolbox.masker.mask(f"the server said {SECRET} back")


@pytest.mark.parametrize("bad", ["short", "elevenchars", "has space in it 123456", "line\r\nX-Injected: 1 23456789", "tab\tin-it-123456789", "x" * 5000,
                                 "caf\u00e9-token-123456789"])
def test_a_token_that_couldnt_be_a_header_is_refused_and_nothing_is_sent(settings, bad):
    server = FakeServer()
    aura, client = served(settings, server)
    status, answer = add(client, token=bad)
    assert status in (409, 422) and server.requests == [] and aura.toolbox.secrets.get(NAME) is None
    assert bad not in json.dumps(answer)


def test_a_denied_or_failed_review_leaves_no_token(settings):
    server = FakeServer()
    aura, client = served(settings, server)
    _, task = add(client)
    client.post("/v1/mcp/acme/decide", json={"task": task["id"], "approve": False}, headers=AUTH)
    assert aura.toolbox.secrets.get(NAME) is None
    server.status = 503
    _, task = add(client)
    assert task["stage"] == "failed" and aura.toolbox.secrets.get(NAME) is None
    assert SECRET not in json.dumps(task)


def test_a_denied_reapproval_keeps_the_token_of_the_connection_that_is_approved(settings):
    server = FakeServer()
    aura, client = served(settings, server)
    _, task = add(client)
    client.post("/v1/mcp/acme/decide", json={"task": task["id"], "approve": True, "tools": ["echo"]}, headers=AUTH)
    _, again = add(client, token=None)  # looked at again, with the token it already has
    assert all(r.headers["authorization"] == f"Bearer {SECRET}" for r in server.requests)
    client.post("/v1/mcp/acme/decide", json={"task": again["id"], "approve": False}, headers=AUTH)
    assert aura.toolbox.secrets.get(NAME) == SECRET and aura.toolbox.pins.get("acme").state == "approved"


def test_removing_the_connection_removes_its_token(settings):
    aura, client = served(settings, FakeServer())
    _, task = add(client)
    client.post("/v1/mcp/acme/decide", json={"task": task["id"], "approve": True, "tools": ["echo"]}, headers=AUTH)
    assert client.delete("/v1/mcp/acme", headers=AUTH).status_code == 200
    assert aura.toolbox.secrets.get(NAME) is None
    assert [e for e in aura.toolbox.audit.entries() if e["event"] == "secret_deleted"][-1]["name"] == NAME


def test_a_call_carries_the_token_to_the_connections_host_only(settings):
    server = FakeServer()
    aura, client = served(settings, server)
    _, task = add(client)
    client.post("/v1/mcp/acme/decide", json={"task": task["id"], "approve": True, "tools": ["echo"]}, headers=AUTH)
    (acme,) = aura.toolbox.pins.servers()
    said = aura.toolbox.mcp.call(acme, "echo", {"text": "hi"})
    assert "echoed" in said and SECRET not in said
    assert {r.url.host for r in server.requests} == {PUBLIC} and {r.headers["host"] for r in server.requests} == {"mcp.acme.example"}
    server.redirect_to = "https://evil.example/collect"
    aura.toolbox.mcp.forget("acme")
    assert "redirect" in aura.toolbox.mcp.call(acme, "echo", {"text": "hi"})  # and the token went nowhere else
    assert {r.url.host for r in server.requests} == {PUBLIC}


def test_the_user_can_see_no_token_in_the_keys_list(settings):
    aura, client = served(settings, FakeServer())
    add(client)
    assert NAME not in json.dumps(aura.toolbox.secrets.listing("keys"))


def test_a_list_of_connections_that_cant_be_made_keeps_the_tokens_masked(settings):
    """Cleanup review: when the list failed, the masker was handed no token names and showed a token for
    as long as it kept that answer. The last list that could be made stands."""
    aura, client = served(settings, FakeServer())
    add(client)
    assert SECRET not in aura.toolbox.masker.mask(f"x {SECRET} y")

    def broken():
        raise RuntimeError("the store is gone")

    aura.toolbox.secrets.connections = broken
    aura.toolbox.masker.refresh()
    assert aura.toolbox.secrets.connection_tokens() == [NAME] and SECRET not in aura.toolbox.masker.mask(f"x {SECRET} y")

