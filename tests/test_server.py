"""Aura Server: SSE wire format, security, turn control, approvals over HTTP, Smart-Warm."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time

import httpx
import openai
import pytest
from conftest import ScriptedModel, call, make_aura, tool_turn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from aura.middleware import DENIAL
from aura.brain import Changed
from aura.model_routing import ModelChoice
from aura.server import (ANSWER_NOT_STARTED, CHAT_INPUT_TRANSPORT_MAX_CHARS, MESSAGE_NOT_STARTED, ActiveModelKeeper, ModelKeeper,
                         create_app, encode, hol_start_diagnostic)

TOKEN = "t0ken-" + "x" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeKeeper:
    def __init__(self, loaded: bool | None = True):
        self._loaded, self.warms, self.cancels = loaded, 0, 0

    def loaded(self) -> bool | None:
        return self._loaded

    def warm_soon(self) -> None:
        self.warms += 1

    def cancel(self) -> None:
        self.cancels += 1


def test_active_model_keeper_cancels_only_the_active_llamacpp_server(settings):
    aura, _ = make_aura(settings)

    class Llama:
        def __init__(self):
            self.reasons = []

        def stop(self, reason):
            self.reasons.append(reason)

    class Local:
        def __init__(self):
            self.llama = Llama()

    local = Local()
    aura.toolbox.local_server = local
    aura.active_model = ModelChoice("llamacpp", "Ternary-Bonsai-2.5-27B-Q2_0")

    ActiveModelKeeper(aura).cancel()

    assert local.llama.reasons == ["turn cancelled"]


def server(settings, *script, loaded: bool | None = True):
    aura, model = make_aura(settings, *script)
    keeper = FakeKeeper(loaded)
    client = TestClient(create_app(aura, TOKEN, keeper), base_url="http://127.0.0.1")
    return client, aura, keeper


def test_hol_overview_discloses_the_vault_snapshot_and_lists_kept_reviews(settings):
    """R2: the Launch card can say how much of the Vault a Neo session copies to the engine."""
    settings.project_sandbox_dir.mkdir(parents=True)
    (settings.vault_dir / "Notes").mkdir()
    (settings.vault_dir / "Notes" / "todo.md").write_text("- one")
    client, _, _ = server(settings)

    current = client.get("/v1/hol", headers=AUTH).json()

    assert current["vault_snapshot"]["files"] >= 1 and current["vault_snapshot"]["within_limits"] is True
    assert current["kept"] == []
    assert post(client, "/v1/hol/kept/h-missing/decide", {"allowed": [True], "seen": ["0" * 64]}).status_code == 409
    assert post(client, "/v1/hol/kept/h-missing/discard", {}).status_code == 409


def test_hol_start_requires_a_current_snapshot_and_an_advertised_model(settings):
    """The server, not the native client, binds a HOL start to one availability snapshot."""
    settings.project_sandbox_dir.mkdir(parents=True)
    client, _, _ = server(settings)
    overview = client.get("/v1/hol", headers=AUTH)
    assert overview.status_code == 200
    current = overview.json()
    assert len(current["snapshot"]) == 64 and "catalog" in current

    changed_roles = dict(current["catalog"]["roles"])
    changed_roles["chat"] = {"provider": "ollama", "model": "new-hol-choice:latest"}
    assert client.put("/v1/models", json={"roles": changed_roles}, headers=AUTH).status_code == 200

    stale = post(client, "/v1/hol/neo_session_protocol/start", {
        "snapshot": current["snapshot"],
        "model": current["defaults"]["model"],
    })
    assert stale.status_code == 409 and "Refresh the HOL Terminal" in stale.json()["error"]

    current = client.get("/v1/hol", headers=AUTH).json()

    unavailable = post(client, "/v1/hol/neo_session_protocol/start", {
        "snapshot": current["snapshot"],
        "model": {"provider": "ollama", "model": "not-in-this-snapshot:latest"},
    })
    assert unavailable.status_code == 409 and "not available in this HOL snapshot" in unavailable.json()["error"]

    allowed = post(client, "/v1/hol/neo_session_protocol/start", {
        "snapshot": current["snapshot"],
        "model": current["defaults"]["model"],
    })
    assert allowed.status_code == 409 and "not approved" in allowed.json()["error"]


def test_hol_snapshot_ignores_non_start_metadata(settings):
    settings.project_sandbox_dir.mkdir(parents=True)
    client, _, _ = server(settings)
    before = client.get("/v1/hol", headers=AUTH).json()["snapshot"]

    saved = post(client, "/v1/hol/savepoints", {"label": "Unrelated display metadata"})
    assert saved.status_code == 201

    assert client.get("/v1/hol", headers=AUTH).json()["snapshot"] == before


def test_hol_snapshot_binds_connected_engine_readiness(settings, monkeypatch):
    settings.project_sandbox_dir.mkdir(parents=True)
    client, aura, _ = server(settings)
    current = client.get("/v1/hol", headers=AUTH).json()
    changed_engines = [dict(engine) for engine in current["developers"]]
    assert changed_engines
    changed_engines[0]["problem"] = ("Connection is unavailable."
                                     if changed_engines[0]["problem"] is None else None)
    monkeypatch.setattr(aura.toolbox.developer, "engines_status", lambda: changed_engines)

    stale = post(client, "/v1/hol/neo_session_protocol/start", {
        "snapshot": current["snapshot"],
        "model": current["defaults"]["model"],
        "engine": changed_engines[0]["name"],
    })
    assert stale.status_code == 409 and "HOL availability changed" in stale.json()["error"]


def post(client: TestClient, path: str, body: dict | None = None, **headers: str) -> httpx.Response:
    return client.post(path, json=body if body is not None else {}, headers={**AUTH, **headers})


def events(r: httpx.Response) -> list[tuple[str, dict]]:
    """Parse an SSE body, enforcing exactly one event line and one data line per event."""
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    out = []
    for block in r.text.split("\n\n"):
        if not block:
            continue
        lines = block.split("\n")
        assert len(lines) == 2 and lines[0].startswith("event: ") and lines[1].startswith("data: "), block
        out.append((lines[0][7:], json.loads(lines[1][6:])))
    return out


def kinds(evs: list[tuple[str, dict]]) -> list[str]:
    """Event kinds in order; consecutive text pieces count as one (a reply may arrive in any
    number of pieces: the secret masker holds back a token until it's whole)."""
    out: list[str] = []
    for k, _ in evs:
        if not (k == "text" and out and out[-1] == "text"):
            out.append(k)
    return out


def said(evs: list[tuple[str, dict]]) -> str:
    return "".join(d["text"] for k, d in evs if k == "text")


def waiting(client: TestClient) -> str:
    """The id of the card that waits now: every answer names it (the route takes none without)."""
    return client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]


# ── the streaming protocol ──────────────────────────────────────────────────────────────────


def test_a_turn_streams_thinking_text_done(settings):
    client, _, _ = server(settings, AIMessage("Hello.\nSecond line."))
    evs = events(post(client, "/v1/chat", {"text": "Hi"}))
    assert kinds(evs) == ["model", "thinking", "text", "done"]
    assert said(evs) == "Hello.\nSecond line."  # newlines travel inside the one JSON data line


def test_an_automatic_chat_turn_has_one_model_call_and_one_matching_model_event(settings):
    aura, model = make_aura(settings, AIMessage("Hello."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")

    evs = events(post(client, "/v1/chat", {"text": "Hi"}))

    assert len(model.agent_calls()) == 1
    assert [data for kind, data in evs if kind == "model"] == [
        {"provider": "ollama", "model": settings.model},
    ]


def test_a_local_performance_event_preserves_measured_counts_and_duration():
    data = json.loads(encode(Changed("performance", {
        "total_duration": 57.810607375,
        "prompt_duration": 0.13364725,
        "prompt_tokens": 34,
        "prompt_tokens_per_second": 254.40,
        "generation_duration": 57.674586333,
        "output_tokens": 1657,
        "output_tokens_per_second": 28.73,
    })).split("\n")[1][6:])

    assert data == {
        "total_duration": 57.810607375,
        "prompt_duration": 0.13364725,
        "prompt_tokens": 34,
        "prompt_tokens_per_second": 254.40,
        "generation_duration": 57.674586333,
        "output_tokens": 1657,
        "output_tokens_per_second": 28.73,
    }


def test_a_cold_model_announces_waking(settings):
    client, _, _ = server(settings, AIMessage("Morning."), loaded=False)
    assert kinds(events(post(client, "/v1/chat", {"text": "Hi"}))) == ["model", "thinking", "waking", "text", "done"]


def test_stream_turn_appends_a_warning_for_an_unverified_knowledge_citation(settings):
    client, _, _ = server(settings, AIMessage("Claim. [Source: Knowledge/missing.md]"))
    reply = said(events(post(client, "/v1/chat", {"text": "Hi"})))

    assert "Claim. [Source: Knowledge/missing.md]" in reply
    assert "Local citation check: 1 citation could not be verified" in reply


def test_tool_status_then_approval_then_continuation(settings):
    client, aura, _ = server(
        settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it.")
    )
    evs = events(post(client, "/v1/chat", {"text": "Create a folder named Project Aura."}))
    assert kinds(evs) == ["model", "thinking", "approval", "done"]
    (action,) = evs[2][1]["actions"]
    assert action == {
        "tool": "create_folder",
        "args": {"path": "Project Aura"},
        "description": "create folder 'Project Aura/'",
    }
    assert client.get("/v1/health", headers=AUTH).json()["awaiting_approval"] is True
    assert not (settings.vault_dir / "Project Aura").exists()

    evs = events(post(client, "/v1/approvals", {"approvals": [True], "approval_id": evs[2][1]["approval_id"]}))
    assert kinds(evs) == ["thinking", "status", "text", "done"]
    assert evs[1][1]["text"] == "[Tool: File_System_Tool] Creating folder 'Project Aura'..."
    assert (settings.vault_dir / "Project Aura").is_dir()


def test_denial_over_http_is_the_exact_line(settings):
    client, _, _ = server(settings, tool_turn(call("delete_path", path="keep.txt")))
    post(client, "/v1/chat", {"text": "Delete keep.txt"})
    evs = events(post(client, "/v1/approvals", {"approvals": [False], "approval_id": waiting(client)}))
    assert said(evs) == DENIAL


def test_an_answer_that_names_no_card_is_refused_and_the_card_still_waits(settings):
    # Aura's ruling, 2026-12-25: without the card's id an answer was taken for whichever card waited, so a
    # late Allow could approve another request. Refused before anything is decided, in each way of leaving it out.
    client, aura, _ = server(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it."))
    post(client, "/v1/chat", {"text": "Create a folder named Project Aura."})
    card = waiting(client)
    for body in ({"approvals": [True]}, {"approvals": [True], "approval_id": None}, {"approvals": [True], "approval_id": ""},
                 {"approvals": [True], "approval_id": "a" * 65}):
        refused = post(client, "/v1/approvals", body)
        assert refused.status_code == 422 and refused.json()["detail"][0]["loc"] == ["body", "approval_id"], body
        assert waiting(client) == card and client.get("/v1/health", headers=AUTH).json()["awaiting_approval"] is True
        assert not (settings.vault_dir / "Project Aura").exists() and client.get("/v1/health", headers=AUTH).json()["busy"] is False
    assert not [row for row in aura.toolbox.audit.entries() if row["event"] == "approval"]  # nothing was decided, either way
    assert kinds(events(post(client, "/v1/approvals", {"approvals": [True], "approval_id": card})))[-1] == "done"
    assert (settings.vault_dir / "Project Aura").is_dir()
    assert [row["decision"] for row in aura.toolbox.audit.entries() if row["event"] == "approval"] == ["approved"]


class Unreachable(ScriptedModel):
    def _generate(self, *a, **kw):
        raise openai.APIConnectionError(request=httpx.Request("POST", "http://localhost:11434"))


def test_model_unreachable_becomes_an_error_event(settings):
    aura, _ = make_aura(settings)
    aura2 = type(aura)(settings=aura.settings, model=Unreachable(), toolbox=aura.toolbox)
    client = TestClient(create_app(aura2, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    evs = events(post(client, "/v1/chat", {"text": "Hi"}))
    assert kinds(evs) == ["model", "thinking", "error", "done"]
    assert "Ollama" in evs[2][1]["message"]
    assert client.get("/v1/health", headers=AUTH).json()["busy"] is False  # turn released


# ── security ────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 401),
        ({"Authorization": "Bearer wrong"}, 401),
        ({"Authorization": TOKEN}, 401),  # no "Bearer"
        ({**AUTH, "Host": "evil.example"}, 421),  # DNS rebinding
        ({**AUTH, "Host": "evil.example:8080"}, 421),
    ],
    ids=["no-token", "wrong-token", "no-bearer", "foreign-host", "foreign-host-port"],
)
def test_requests_are_refused_without_token_or_from_foreign_hosts(settings, headers, status):
    client, _, _ = server(settings, AIMessage("x"))
    assert client.get("/v1/health", headers=headers).status_code == status
    assert client.post("/v1/chat", json={"text": "hi"}, headers=headers).status_code == status


@pytest.mark.parametrize(
    "content",
    [
        {"content": "text=hi", "headers": {"Content-Type": "application/x-www-form-urlencoded"}},
        {"content": '{"text": "hi"}', "headers": {"Content-Type": "text/plain"}},
        {"content": '{"text": "hi"}', "headers": {}},
    ],
    ids=["form", "text-plain", "no-content-type"],
)
def test_cross_site_style_posts_are_refused(settings, content):
    # The "simple" requests a web page can send without a CORS preflight.
    client, _, _ = server(settings, AIMessage("x"))
    r = client.post("/v1/chat", content=content["content"], headers={**AUTH, **content["headers"]})
    assert r.status_code == 415


def test_no_cors_headers_are_ever_sent(settings):
    client, _, _ = server(settings, AIMessage("x"))
    origin = {"Origin": "https://evil.example"}
    responses = [
        client.get("/v1/health", headers={**AUTH, **origin}),
        client.options("/v1/chat", headers={**origin, "Access-Control-Request-Method": "POST"}),
    ]
    for r in responses:
        assert not any(h.lower().startswith("access-control-") for h in r.headers)
    assert responses[1].status_code == 401  # preflights carry no token: always refused


def test_docs_and_schema_are_not_exposed(settings):
    client, _, _ = server(settings)
    for path in ["/docs", "/redoc", "/openapi.json"]:
        assert client.get(path, headers=AUTH).status_code == 404


def test_short_tokens_are_rejected(settings):
    aura, _ = make_aura(settings)
    with pytest.raises(ValueError):
        create_app(aura, "short")


@pytest.mark.parametrize("stage", ["container-start", "developer-start", "agent-enumeration", "session-start"])
def test_hol_start_diagnostic_is_fixed_and_actionable(stage):
    message = hol_start_diagnostic(stage)
    assert message.startswith(f"HOL preparation failed at {stage}.")
    assert "refresh the hol terminal" in message.lower()
    assert "traceback" not in message.lower()
    assert "/" not in message


# ── turn control ────────────────────────────────────────────────────────────────────────────


# Requests that raise a card, by what asks: files, the tidy, the web, the sandbox, a Developer. Each goes
# through the one step that gives a card its id (the end of a turn in brain.py).
CARDS = {
    "create_folder": {"path": "X"}, "write_file": {"path": "note.md", "content": "x"}, "delete_path": {"path": "keep.txt"},
    "tidy_vault": {"paths": ["_scratch/old.md"]}, "web_search": {"query": "aura"}, "read_page": {"url": "https://example.com/"},
    "crawl_site": {"url": "https://example.com/"}, "run_python": {"code": "print(1)"}, "ask_developer": {"task": "Tidy docs", "engine": "codex"},
}


@pytest.mark.parametrize("tool", sorted(CARDS))
def test_every_kind_of_card_has_its_id_and_takes_its_answer(settings, tool):
    # Aura's regression check, 2026-12-25: now that an answer must name its card, a card with no id could
    # never be answered. Every card has one, the same in its event and in what waits, and its answer is taken.
    import re
    client, _, _ = server(settings, tool_turn(call(tool, **CARDS[tool])), AIMessage("Understood."))
    (settings.vault_dir / "keep.txt").write_text("x")
    evs = events(post(client, "/v1/chat", {"text": "Do it."}))
    (card,) = [data for kind, data in evs if kind == "approval"]
    assert re.fullmatch(r"a-[0-9a-f]{16}", card["approval_id"]) and [action["tool"] for action in card["actions"]] == [tool]
    assert waiting(client) == card["approval_id"]
    answered = post(client, "/v1/approvals", {"approvals": [False], "approval_id": card["approval_id"]})
    assert answered.status_code == 200 and said(events(answered)) == DENIAL
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    assert (settings.vault_dir / "keep.txt").read_text() == "x"


def test_a_wrong_id_is_refused_and_the_card_still_waits(settings):
    client, aura, _ = server(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it."))
    post(client, "/v1/chat", {"text": "Create a folder named Project Aura."})
    card = waiting(client)
    refused = post(client, "/v1/approvals", {"approvals": [True], "approval_id": "a-0123456789abcdef"})
    assert refused.status_code == 409 and refused.json()["stale"] is True and refused.json()["pending"]["approval_id"] == card
    assert waiting(client) == card and not (settings.vault_dir / "Project Aura").exists()
    assert not [row for row in aura.toolbox.audit.entries() if row["event"] == "approval"]
    assert kinds(events(post(client, "/v1/approvals", {"approvals": [True], "approval_id": card})))[-1] == "done"
    assert (settings.vault_dir / "Project Aura").is_dir()


def test_a_card_that_cant_be_given_an_id_never_waits(settings):
    # Code review, 2026-12-25: a card is given its id by a write to the state store. Where that write
    # failed, the card waited with no id. No answer names such a card, so nothing could answer it, and
    # it refused every later message until a restart. Now it doesn't wait: nothing runs, the turn says
    # that it failed, and the next message is taken.
    import sqlite3
    client, aura, _ = server(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("I couldn't ask you that."),
                             AIMessage("Hello again."))
    real = aura.toolbox.state.add_approval

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    aura.toolbox.state.add_approval = full
    evs = events(post(client, "/v1/chat", {"text": "Create a folder named Project Aura."}))
    assert "approval" not in kinds(evs) and kinds(evs)[-2:] == ["error", "done"]
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["awaiting_approval"] is False and health["busy"] is False
    assert not (settings.vault_dir / "Project Aura").exists()
    assert not [row for row in aura.toolbox.audit.entries() if row["event"] == "approval"]
    aura.toolbox.state.add_approval = real
    evs = events(post(client, "/v1/chat", {"text": "Hello?"}))  # not refused for a card that waits
    assert kinds(evs)[-1] == "done" and said(evs)
    # The model was told the request was never asked and never carried out.
    from langchain_core.messages import ToolMessage
    told = [m for m in aura._state().values["messages"] if isinstance(m, ToolMessage)]
    assert told and "not asked and not carried out" in told[0].content and told[0].status == "error"
    assert not (settings.vault_dir / "Project Aura").exists()


def test_a_card_with_no_id_is_dropped_even_when_that_cant_be_written_down_either(settings):
    # The same store may refuse both writes. The card still doesn't wait: the next message settles what was left.
    import sqlite3
    client, aura, _ = server(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Hello again."))
    real_add, real_settle, settled = aura.toolbox.state.add_approval, aura._settle, []

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    def failing(*args, **kwargs):  # the settling of this card fails; a new message's own settling is the real one
        from aura.brain import NOT_RECORDED
        if args != (NOT_RECORDED,):
            return real_settle(*args, **kwargs)
        settled.append(args)
        raise sqlite3.OperationalError("database or disk is full")

    aura.toolbox.state.add_approval, aura._settle = full, failing
    evs = events(post(client, "/v1/chat", {"text": "Create a folder named Project Aura."}))
    assert "approval" not in kinds(evs) and "error" in kinds(evs) and len(settled) == 1
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    assert client.get("/v1/health", headers=AUTH).json()["awaiting_approval"] is False
    aura.toolbox.state.add_approval, aura._settle = real_add, real_settle
    evs = events(post(client, "/v1/chat", {"text": "Hello?"}))
    assert kinds(evs)[-1] == "done" and said(evs) == "Hello again." and not (settings.vault_dir / "Project Aura").exists()


@pytest.mark.parametrize("breaks", ["stream", "validate_chat_input", "_holder"])
def test_a_message_that_fails_while_its_turn_is_set_up_doesnt_leave_the_server_busy(settings, breaks):
    # Found by code review on 2026-12-25: /v1/chat begins a turn, which takes the turn lock, and only some
    # errors of the set-up ended it. Any other (the state store refusing a write) left the lock held, and
    # every later message was refused as busy until the server was restarted.
    import sqlite3
    aura, _ = make_aura(settings, AIMessage("Hello again."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1", raise_server_exceptions=False)
    real = getattr(aura, breaks)

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    setattr(aura, breaks, full)
    refused = post(client, "/v1/chat", {"text": "Hi"})
    setattr(aura, breaks, real)
    # In Aura's words, not the framework's, and with nothing of the error in it (Aura's review, 2026-12-25).
    assert refused.status_code == 500 and refused.json() == {"error": MESSAGE_NOT_STARTED}
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["busy"] is False and health["active_turn"] is None
    assert "OperationalError" in health["last_failure"]  # the turn is on record as failed, with why
    evs = events(post(client, "/v1/chat", {"text": "Hi"}))  # and the next message is taken
    assert kinds(evs)[-1] == "done" and said(evs) == "Hello again."


@pytest.mark.parametrize("breaks", ["resume", "pending_origin", "_holder"])
def test_an_answer_that_fails_while_its_turn_is_set_up_doesnt_leave_the_server_busy(settings, breaks):
    import sqlite3
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1", raise_server_exceptions=False)
    post(client, "/v1/chat", {"text": "Create a folder named Project Aura."})
    card, real = waiting(client), getattr(aura, breaks)

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    setattr(aura, breaks, full)
    refused = post(client, "/v1/approvals", {"approvals": [True], "approval_id": card})
    setattr(aura, breaks, real)
    assert refused.status_code == 500 and refused.json() == {"error": ANSWER_NOT_STARTED}
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["busy"] is False and "OperationalError" in health["last_failure"]
    assert waiting(client) == card and not (settings.vault_dir / "Project Aura").exists()  # the card still waits; nothing ran
    assert kinds(events(post(client, "/v1/approvals", {"approvals": [True], "approval_id": card})))[-1] == "done"
    assert (settings.vault_dir / "Project Aura").is_dir()


def test_an_answer_that_fails_after_it_was_claimed_is_settled_as_not_carried_out(settings):
    # Code review, 2026-12-25: an answer is claimed (so it can't be given again) before its grants and its
    # audit entry are written. Where one of those failed, the card was gone, the approval used up, nothing
    # had run and nothing said so. Now it is settled: marked stale, and the model is told it never ran.
    from langchain_core.messages import ToolMessage

    from aura.brain import NOT_CARRIED_OUT
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("I couldn't do that."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1", raise_server_exceptions=False)
    post(client, "/v1/chat", {"text": "Create a folder named Project Aura."})
    card, real = waiting(client), aura.toolbox.audit.record

    def full(event, *args, **kwargs):
        if event == "approval":
            raise OSError(28, "No space left on device")
        return real(event, *args, **kwargs)

    aura.toolbox.audit.record = full
    assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": card}).status_code == 500
    aura.toolbox.audit.record = real
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["busy"] is False and health["awaiting_approval"] is False and "OSError" in health["last_failure"]
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    # Not left claimed with nothing run, and not "stale" either: that is a card overtaken or cancelled, and
    # this one was answered (Aura's review, 2026-12-25).
    assert aura.toolbox.state.approval(card)["state"] == "not_carried_out"
    assert not (settings.vault_dir / "Project Aura").exists()
    assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": card}).status_code == 409  # it can't be given again
    evs = events(post(client, "/v1/chat", {"text": "What happened?"}))
    assert kinds(evs)[-1] == "done" and not (settings.vault_dir / "Project Aura").exists()
    told = [m for m in aura._state().values["messages"] if isinstance(m, ToolMessage)]
    assert told and told[0].content == NOT_CARRIED_OUT and told[0].status == "error"


def test_a_failed_turn_is_named_in_health_even_when_the_store_itself_refuses_writes(settings):
    # Aura's review of the busy-server fix, 2026-12-25: the tests above fail the route and leave the store
    # working. Where the store itself refuses writes (a full drive), ending the turn fails too. The lock was
    # freed, but the failure was named only after the store's write, so health named nothing, and the store's
    # error took the place of the turn's own.
    import sqlite3
    aura, _ = make_aura(settings, AIMessage("Hello again."))
    app = create_app(aura, TOKEN, FakeKeeper())
    client = TestClient(app, base_url="http://127.0.0.1")
    store, stream = app.state.lifecycle.store, aura.stream
    finish = store.finish_turn

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    def read_only(*args, **kwargs):
        raise sqlite3.OperationalError("attempt to write a readonly database")

    aura.stream, store.finish_turn = full, read_only
    refused = post(client, "/v1/chat", {"text": "Hi"})
    aura.stream, store.finish_turn = stream, finish
    assert refused.status_code == 500 and refused.json() == {"error": MESSAGE_NOT_STARTED}
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["busy"] is False and "database or disk is full" in health["last_failure"]  # the turn's own error
    assert kinds(events(post(client, "/v1/chat", {"text": "Hi"})))[-1] == "done"


def test_an_answer_that_couldnt_be_settled_is_settled_by_the_next_message(settings):
    # Aura's review, 2026-12-25: where settling a failed answer fails too, its approval stayed "submitted"
    # for good. The next message's settling had no id to mark, and told the model only that it was cut short.
    import sqlite3

    from langchain_core.messages import ToolMessage

    from aura.brain import NOT_CARRIED_OUT
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("I couldn't do that."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    post(client, "/v1/chat", {"text": "Create a folder named Project Aura."})
    card, record, update = waiting(client), aura.toolbox.audit.record, aura._update_state

    def full(event, *args, **kwargs):
        if event == "approval":
            raise OSError(28, "No space left on device")
        return record(event, *args, **kwargs)

    def cant(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    aura.toolbox.audit.record, aura._update_state = full, cant
    refused = post(client, "/v1/approvals", {"approvals": [True], "approval_id": card})
    aura.toolbox.audit.record, aura._update_state = record, update
    assert refused.status_code == 500 and refused.json() == {"error": ANSWER_NOT_STARTED}
    health = client.get("/v1/health", headers=AUTH).json()
    assert health["busy"] is False and "No space left" in health["last_failure"]  # the answer's own error, not the settling's
    assert aura.toolbox.state.approval(card)["state"] == "submitted"  # it couldn't be written then
    assert client.get("/v1/approvals/pending", headers=AUTH).json() == {"pending": None}
    assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": card}).status_code == 409
    evs = events(post(client, "/v1/chat", {"text": "What happened?"}))
    assert kinds(evs)[-1] == "done" and not (settings.vault_dir / "Project Aura").exists()
    assert aura.toolbox.state.approval(card)["state"] == "not_carried_out"
    told = [m for m in aura._state().values["messages"] if isinstance(m, ToolMessage)]
    assert told and told[0].content == NOT_CARRIED_OUT and told[0].status == "error"


def test_a_site_isnt_left_approved_by_an_answer_that_failed(settings):
    # Aura's review, 2026-12-25: a new site on a card was approved, for good, before the answer's audit
    # entry was written. Where that write failed, the read never happened and the site stayed approved:
    # more access than was used. A site is now approved last, after everything else the answer writes.
    aura, _ = make_aura(settings, tool_turn(call("read_page", url="https://example.com/")), AIMessage("I couldn't read it."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    post(client, "/v1/chat", {"text": "Read example.com."})
    card, record, sites = waiting(client), aura.toolbox.audit.record, aura.toolbox.reading.sites
    assert not sites.approved("example.com")

    def full(event, *args, **kwargs):
        if event == "approval":
            raise OSError(28, "No space left on device")
        return record(event, *args, **kwargs)

    aura.toolbox.audit.record = full
    assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": card}).status_code == 500
    aura.toolbox.audit.record = record
    assert not sites.approved("example.com") and aura.toolbox.state.approval(card)["state"] == "not_carried_out"


def test_a_site_saved_and_then_failing_its_audit_entry_is_taken_back(settings):
    # Code review, 2026-12-25: an approval is saved and then written to the audit log. Where that entry
    # failed, the site was approved on disk, and it wasn't among those this answer knew it had added.
    aura, _ = make_aura(settings, tool_turn(call("read_page", url="https://example.com/")), AIMessage("I couldn't read it."))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    post(client, "/v1/chat", {"text": "Read example.com."})
    card, sites = waiting(client), aura.toolbox.reading.sites
    record = sites._record

    def full(event, **said):
        if event == "site_approved":
            raise OSError(28, "No space left on device")
        return record(event, **said)

    sites._record = full
    assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": card}).status_code == 500
    sites._record = record
    assert not sites.approved("example.com") and aura.toolbox.state.approval(card)["state"] == "not_carried_out"


def test_sites_this_answer_added_are_taken_back_when_a_later_one_cant_be_approved(settings):
    # Two new sites on one card: the second can't be saved. The first, which this answer added, is taken
    # back; a site the user had approved before stays.
    aura, _ = make_aura(settings, tool_turn(call("read_page", url="https://example.com/"), call("read_page", url="https://example.org/")),
                        AIMessage("I couldn't read them."))  # fmt: skip
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    sites = aura.toolbox.reading.sites
    sites.approve("example.net", by="user")
    post(client, "/v1/chat", {"text": "Read both."})
    card, approve = waiting(client), sites.approve

    def second_fails(host, by):
        if host == "example.org":
            raise OSError(28, "No space left on device")
        return approve(host, by)

    sites.approve = second_fails
    assert post(client, "/v1/approvals", {"approvals": [True, True], "approval_id": card}).status_code == 500
    sites.approve = approve
    assert sites.hosts() == ["example.net"]


def test_a_site_that_cant_be_saved_isnt_approved_in_memory_either(settings):
    # The store wrote the host into memory before the file: a failed save left it approved until a restart.
    aura, _ = make_aura(settings)
    sites, save = aura.toolbox.reading.sites, aura.toolbox.reading.sites._save

    def full():
        raise OSError(28, "No space left on device")

    sites._save = full
    with pytest.raises(OSError):
        sites.approve("example.com", by="user")
    sites._save = save
    assert not sites.approved("example.com")
    sites.approve("example.com", by="user")
    sites._save = full
    with pytest.raises(OSError):
        sites.remove("example.com")
    sites._save = save
    assert sites.approved("example.com")  # and one that couldn't be removed is still what the file says


def test_a_model_switch_that_fails_leaves_aura_on_the_model_her_agent_still_runs(settings):
    # Code review, 2026-12-25: the choice was recorded before the agent was rebuilt. Where the rebuild failed,
    # Aura said she was on the new model while her turns still went to the old one, so a message meant for
    # a local model could go to a cloud one with the records naming the local.
    from aura.model_routing import ModelChoice
    aura, _ = make_aura(settings)
    before, llm, budget, choice = aura.active_model, aura.llm, aura._budget, ModelChoice("ollama", "another-model:latest")
    real = aura.reload_tools

    def full():
        raise OSError(28, "No space left on device")

    aura.reload_tools = full
    with pytest.raises(OSError):
        aura.select_model(choice)
    assert aura.active_model == before and aura.llm is llm and aura._budget == budget
    assert aura.fit.model == f"{before.provider}:{before.model}"
    # The same where Aura builds the model's client herself (not a model a test handed her).
    aura._injected_model, built, other = False, [], ScriptedModel()
    aura._build_llm = lambda picked: (built.append(picked), setattr(aura, "llm", other))
    with pytest.raises(OSError):
        aura.select_model(choice)
    assert built == [choice] and aura.active_model == before and aura.llm is llm and aura._budget == budget
    aura.reload_tools = real
    # The rebuild fails after it has already put the new agent in place (the step right after the build):
    # the agent goes back too, or the name would be the old model's and the turns the new one's.
    agent, signed = aura._agent, aura._signature

    def after_the_build(tools):
        assert aura._agent is not agent  # the new agent was in place when it failed
        raise OSError(28, "No space left on device")

    aura._signature = after_the_build
    with pytest.raises(OSError):
        aura.select_model(choice)
    assert aura._agent is agent and aura.active_model == before and aura.llm is llm and aura._tool_signature is None
    aura._signature = signed  # and the next choice starts again: it isn't taken for already made
    aura.select_model(choice)
    assert aura.active_model == choice and built == [choice, choice, choice] and aura.llm is other and aura._agent is not agent


def test_one_turn_at_a_time(settings):
    client, _, _ = server(settings, AIMessage("x"))
    client.app.state.turn.acquire()
    try:
        assert post(client, "/v1/chat", {"text": "hi"}).status_code == 409
        assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": "a-any"}).status_code == 409
        assert post(client, "/v1/conversation/new").status_code == 409
        assert client.get("/v1/health", headers=AUTH).json()["busy"] is True
    finally:
        client.app.state.turn.release()


def test_a_pending_approval_must_be_answered_before_a_new_message(settings):
    client, _, _ = server(settings, tool_turn(call("create_folder", path="X")))
    post(client, "/v1/chat", {"text": "Create X"})
    r = post(client, "/v1/chat", {"text": "Something else"})
    assert r.status_code == 409 and "approval is pending" in r.json()["error"]


def test_approvals_need_something_pending_and_the_right_count(settings):
    client, _, _ = server(settings, tool_turn(call("create_folder", path="X")))
    assert post(client, "/v1/approvals", {"approvals": [True], "approval_id": "a-none"}).status_code == 409

    post(client, "/v1/chat", {"text": "Create X"})
    assert post(client, "/v1/approvals", {"approvals": [True, False], "approval_id": waiting(client)}).status_code == 422
    # A malformed answer must not lose the pending approval.
    assert client.get("/v1/health", headers=AUTH).json()["awaiting_approval"] is True
    assert kinds(events(post(client, "/v1/approvals", {"approvals": [True], "approval_id": waiting(client)})))[-1] == "done"


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "x" * (CHAT_INPUT_TRANSPORT_MAX_CHARS + 1)}, {}, {"text": 5}])
def test_invalid_messages_are_rejected(settings, body):
    client, _, _ = server(settings)
    assert post(client, "/v1/chat", body).status_code == 422


def test_chat_capacity_is_model_aware_and_oversized_input_is_not_truncated(settings):
    client, _, _ = server(settings)
    capacity = post(client, "/v1/chat/capacity", {}).json()

    assert capacity["context_tokens"] == settings.context_tokens
    assert capacity["available_input_tokens"] > 0
    assert capacity["max_characters"] < capacity["transport_max_characters"]

    text = "x " * (capacity["available_input_tokens"] * 5)
    refused = post(client, "/v1/chat", {"text": text})
    assert refused.status_code == 422
    assert "Shorten or split" in refused.json()["error"]


def test_new_conversation_forgets(settings):
    client, aura, _ = server(settings, AIMessage("a"), AIMessage("b"))
    events(post(client, "/v1/chat", {"text": "My name is Ada."}))
    thread = aura.thread_id
    assert post(client, "/v1/conversation/new").status_code == 204
    assert aura.thread_id != thread


def test_health_reports_state(settings):
    client, _, _ = server(settings, loaded=False)
    h = client.get("/v1/health", headers=AUTH).json()
    assert h == {
        "status": "ok",
        "model": "gemma4:26b",
        "model_loaded": False,
        "search_mode": "DuckDuckGo (fallback mode: no Tavily key)",
        "vault": str(settings.vault_dir.resolve()),
        "busy": False,
        "awaiting_approval": False,
        "active_turn": None,
        "last_failure": None,
        "interrupted_at_start": 0,
        "recoverable": 0,
        "recovery_note": None,
        "runtime_health": {"state": "idle", "provider": "ollama", "model": "gemma4:26b",
                           "detail": "Model will load on the next turn."},
        "governance_health": {"state": "healthy", "agent": {"state": "healthy",
                               "agents": {"active": 0, "suspended": 0, "expired": 0, "due": 0, "unaudited": 0},
                               "detail": "No agent lifecycle action is due."},
                              "optional_connection_attention": []},
    }


# ── Smart-Warm ──────────────────────────────────────────────────────────────────────────────


def test_every_turn_and_warmup_restart_the_keep_alive_timer(settings):
    client, _, keeper = server(settings, AIMessage("x"))
    events(post(client, "/v1/chat", {"text": "hi"}))
    assert keeper.warms == 1
    assert post(client, "/v1/warmup").status_code == 202
    assert keeper.warms == 2


def test_keeper_talks_to_ollamas_native_api():
    k = ModelKeeper("http://localhost:11434/v1/", "gemma4:26b")
    assert (k.url, k.keep_alive) == ("http://localhost:11434", "10m")
    assert ModelKeeper("http://127.0.0.1:9/v1", "m").loaded() is None  # unreachable: unknown


def test_keeper_coalesces_overlapping_native_warmups(monkeypatch):
    keeper = ModelKeeper("http://localhost:11434/v1", "gemma4:26b")
    started, release = threading.Event(), threading.Event()
    calls = []

    def warm() -> bool:
        calls.append(True)
        started.set()
        assert release.wait(1)
        return True

    monkeypatch.setattr(keeper, "warm", warm)
    keeper.warm_soon()
    assert started.wait(1)
    keeper.warm_soon()
    assert calls == [True]

    release.set()
    deadline = time.monotonic() + 1
    key = (keeper.url, keeper.model, keeper.keep_alive)
    while key in ModelKeeper._warming and time.monotonic() < deadline:
        time.sleep(0.01)
    assert key not in ModelKeeper._warming


def test_keeper_does_not_coalesce_different_residency_policies(monkeypatch):
    normal = ModelKeeper("http://localhost:11434/v1", "gemma4:26b", "5m")
    resident = ModelKeeper("http://localhost:11434/v1", "gemma4:26b", -1)
    normal_started, resident_started, release = threading.Event(), threading.Event(), threading.Event()

    def warm(started: threading.Event) -> bool:
        started.set()
        assert release.wait(1)
        return True

    monkeypatch.setattr(normal, "warm", lambda: warm(normal_started))
    monkeypatch.setattr(resident, "warm", lambda: warm(resident_started))
    normal.warm_soon()
    assert normal_started.wait(1)
    resident.warm_soon()
    assert resident_started.wait(1)
    release.set()


def _ollama_up() -> bool:
    try:
        return httpx.get("http://localhost:11434/api/ps", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.mark.live
@pytest.mark.skipif(not _ollama_up(), reason="Ollama isn't running")
def test_live_warm_sets_a_ten_minute_keep_alive():
    k = ModelKeeper("http://localhost:11434/v1", "gemma4:26b")
    assert k.warm() is True and k.loaded() is True
    out = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout
    line = next(row for row in out.splitlines() if row.startswith("gemma4:26b"))
    assert any(f"{m} minutes from now" in line for m in (9, 10)), line


# ── the real process ────────────────────────────────────────────────────────────────────────


@pytest.mark.live
def test_server_process_announces_port_serves_and_exits_with_its_parent(tmp_path):
    """A real ``uv`` child process is an integration check, not an offline audit check.

    Running it from an audit shadow project makes uv create a second virtual environment in that
    worktree.  It is intentionally kept out of the bounded, offline Governor suite; developers
    can still run it explicitly with the rest of the live integration checks.
    """
    proc = subprocess.Popen(
        ["uv", "run", "aura-server"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={k: v for k, v in os.environ.items() if k != "AURA_SERVER_TOKEN"},
    )  # fmt: skip
    try:
        proc.stdin.write(TOKEN + "\n")
        proc.stdin.flush()
        ready = proc.stdout.readline().strip()
        assert ready.startswith("AURA_READY port="), (ready, proc.stderr.read() if proc.poll() else "")
        base = f"http://127.0.0.1:{int(ready.split('=')[1])}"

        assert httpx.get(f"{base}/v1/health", headers=AUTH).json()["status"] == "ok"
        assert httpx.get(f"{base}/v1/health").status_code == 401

        proc.stdin.close()  # the app quits or crashes
        start = time.monotonic()
        proc.wait(timeout=15)
        assert time.monotonic() - start < 10
    finally:
        if proc.poll() is None:
            proc.kill()


class OmlxOutOfMemory(ScriptedModel):
    def _generate(self, *a, **kw):
        text = ("oMLX prefill memory guard rejected this prompt: Prefill would require ~17.01 GB peak (current "
                "16.69 GB + KV+SDPA 330.41 MB) but the prefill limit is 16.80 GB")
        request = httpx.Request("POST", "http://127.0.0.1:8000/v1/chat/completions")
        raise openai.BadRequestError(text, response=httpx.Response(400, request=request), body=None)


def test_an_omlx_memory_refusal_says_why_instead_of_something_went_wrong(settings):
    aura, _ = make_aura(settings)
    aura2 = type(aura)(settings=aura.settings, model=OmlxOutOfMemory(), toolbox=aura.toolbox)
    client = TestClient(create_app(aura2, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    evs = events(post(client, "/v1/chat", {"text": "Hi"}))
    [error] = [data for kind, data in evs if kind == "error"]
    assert error["message"].startswith("oMLX doesn't have enough free memory")
    assert "short by about 0.21 GB" in error["message"]
    assert client.get("/v1/health", headers=AUTH).json()["busy"] is False


# T3 (2026-12-13): a file dropped into ChatView is copied into the Vault or granted a read where it is.
def test_attach_copies_dropped_files_into_the_vault_by_date(settings, tmp_path):
    from datetime import date

    outside = tmp_path / "Downloads"
    outside.mkdir()
    (outside / "report.md").write_text("first")
    (outside / "paper.pdf").write_bytes(b"%PDF-1.7\x00binary")
    client, _, _ = server(settings)
    reply = post(client, "/v1/chat/attach", {"paths": [str(outside / "report.md"), str(outside / "paper.pdf")],
                                             "mode": "copy"})
    assert reply.status_code == 200
    day = date.today().isoformat()
    got = reply.json()["files"]
    assert [f["status"] for f in got] == ["copied", "copied"]
    assert got[0]["vault_path"] == f"Dropped/{day}/report.md"
    assert (settings.vault_dir / "Dropped" / day / "paper.pdf").read_bytes().startswith(b"%PDF")
    (outside / "report.md").write_text("second")  # the same name again: kept beside, never replaced
    again = post(client, "/v1/chat/attach", {"paths": [str(outside / "report.md")], "mode": "copy"}).json()
    assert again["files"][0]["vault_path"] == f"Dropped/{day}/report-2.md"
    assert (settings.vault_dir / "Dropped" / day / "report.md").read_text() == "first"
    assert (outside / "report.md").read_text() == "second"  # the original is never touched


def test_attach_grants_a_read_where_it_is_for_this_conversation(settings, tmp_path):
    note = tmp_path / "report.md"
    note.write_text("text")
    client, aura, _ = server(settings)
    reply = post(client, "/v1/chat/attach", {"paths": [str(note)], "mode": "read"}).json()
    assert reply["files"][0]["status"] == "granted"
    assert aura.toolbox.vault.dropped.covers(str(note)) is not None
    assert not (settings.vault_dir / "Dropped").exists()
    assert post(client, "/v1/conversation/new").status_code == 204
    assert aura.toolbox.vault.dropped.covers(str(note)) is None


def test_attach_refuses_secrets_and_folders_and_returns_vault_files_as_they_are(settings, tmp_path):
    (tmp_path / ".env").write_text("TOKEN=x")
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "inside.md").write_text("in the vault")
    client, _, _ = server(settings)
    for mode in ("copy", "read"):
        got = post(client, "/v1/chat/attach", {"paths": [str(tmp_path / ".env"), str(tmp_path),
                                                         str(settings.vault_dir / "inside.md")], "mode": mode}).json()
        assert [f["status"] for f in got["files"]] == ["refused", "refused", "vault"], mode
        assert got["files"][2]["vault_path"] == "inside.md"
        assert "key or credentials" in got["files"][0]["reason"]
    assert not (settings.vault_dir / "Dropped").exists()
    assert post(client, "/v1/chat/attach", {"paths": [], "mode": "copy"}).status_code == 422
    assert post(client, "/v1/chat/attach", {"paths": ["/x"], "mode": "write"}).status_code == 422
