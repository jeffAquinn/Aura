"""Proof of Integrity (Trust Ledger B4/B5, approved by Aura 2026-12-04): every audit entry is linked to
the one before it by hash, and says who acted. Spec: Aura_Vault/Aura/docs/specs/
neo-protocol-trust-ledger-design.md."""

import json

from aura.audit import AuditLog, acting_as


def lines(path):
    return path.read_text().splitlines()


def test_each_entry_links_to_the_one_before_and_a_restart_continues_the_chain(tmp_path):
    path = tmp_path / "actions.jsonl"
    log = AuditLog(path)
    log.record("first")
    log.record("second")
    AuditLog(path).record("third")  # Aura restarted
    assert log.verify()["intact"] and log.verify()["chained"] == 3
    entries = [json.loads(line) for line in lines(path)]
    assert all("prev" in entry for entry in entries) and len({e["prev"] for e in entries}) == 3


def test_an_edited_or_removed_entry_is_found(tmp_path):
    path = tmp_path / "actions.jsonl"
    log = AuditLog(path)
    for n in range(5):
        log.record("step", n=n)
    rows = lines(path)
    rows[2] = rows[2].replace('"n": 2', '"n": 9')
    path.write_text("\n".join(rows) + "\n")
    result = log.verify()
    assert not result["intact"] and result["broken_at"]["line"] == 4  # the entry after the edit no longer links
    path.write_text("\n".join(lines(path)[:2]) + "\n")  # the newest entries cut off
    result = AuditLog(path).verify()
    assert not result["intact"] and "ends before" in result["broken_at"]["why"]


def test_entries_from_before_the_chain_are_counted_not_failed(tmp_path):
    path = tmp_path / "actions.jsonl"
    path.write_text('{"ts": "t", "event": "old"}\n{"ts": "t", "event": "older"}\n')
    log = AuditLog(path)
    log.record("new")
    result = log.verify()
    assert result["intact"] and result["before_chain"] == 2 and result["chained"] == 1


def test_every_entry_says_who_acted(tmp_path):
    log = AuditLog(tmp_path / "actions.jsonl")
    log.record("by_default")
    with acting_as("neo"):
        log.record("in_neos_turn")
        log.record("named", actor="user")
    actors = [json.loads(line)["actor"] for line in lines(tmp_path / "actions.jsonl")]
    assert actors == ["aura", "neo", "user"]


def test_the_server_reports_the_ledger(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "c" * 40
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    aura.toolbox.audit.record("something")
    reply = client.get("/v1/activity/integrity", headers={"Authorization": f"Bearer {token}"}).json()
    assert reply["intact"] is True and reply["chained"] >= 1
    assert {"neo_logs", "ledgers", "changes"} <= reply.keys()  # T4, T5: Neo_Logs, workflow records, change store


def test_a_request_is_the_users_or_neos_and_a_turns_work_is_auras(tmp_path):
    """B5 at the server: the Guard attributes what a request records, through the worker thread a sync
    route runs in; a chat turn's own steps are Aura's even though the user's request started them."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aura.server import Guard, turn_step

    log = AuditLog(tmp_path / "actions.jsonl")

    def turn():
        log.record("tool_ran")
        yield "event"

    app = FastAPI()

    @app.post("/v1/chat")
    def chat() -> dict:
        log.record("asked")
        turn_step(turn(), "aura")
        return {}

    app.add_middleware(Guard, token="tok")
    client = TestClient(app, base_url="http://127.0.0.1")
    auth = {"Authorization": "Bearer tok"}
    assert client.post("/v1/chat", json={}, headers=auth).status_code == 200
    assert client.post("/v1/chat", json={}, headers={**auth, "X-Aura-Actor": "neo"}).status_code == 200
    log.record("idle_sweep")  # outside any request: Aura's own
    actors = [(e["event"], e["actor"]) for e in log.entries()]
    assert actors == [("asked", "user"), ("tool_ran", "aura"), ("asked", "neo"), ("tool_ran", "aura"),
                      ("idle_sweep", "aura")]


def test_neos_decisions_and_computer_actions_are_recorded_as_his(tmp_path):
    from aura.audit import attributed_to
    from aura.hol_agent import HolAgent

    log = AuditLog(tmp_path / "actions.jsonl")
    attributed_to("neo")(lambda: log.record("vault_change_applied"))()
    log.record("after")
    assert [e["actor"] for e in log.entries()] == ["neo", "aura"]
    assert all(hasattr(getattr(HolAgent, name), "__wrapped__") for name in ("_neo_decides", "_computer_action"))


def test_the_chain_continues_across_a_restart_when_an_entry_holds_a_line_separator(tmp_path):
    path = tmp_path / "actions.jsonl"
    AuditLog(path).record("note", text="one\u2028two")  # written raw (ensure_ascii=False)
    AuditLog(path).record("next")  # restarted: the newest line is read back whole
    assert AuditLog(path).verify()["intact"]


def test_two_writers_on_one_log_keep_one_chain(tmp_path):
    """The server and a `uv run aura` process share the log (code review, 2026-12-04)."""
    path = tmp_path / "actions.jsonl"
    server, cli = AuditLog(path), AuditLog(path)
    server.record("a")
    cli.record("b")
    server.record("c")
    cli.record("d")
    assert AuditLog(path).verify() == {"intact": True, "chained": 4, "before_chain": 0, "broken_at": None}


def test_an_entry_cut_off_by_a_crash_is_dropped_and_noted_not_reported_as_tampering(tmp_path):
    path = tmp_path / "actions.jsonl"
    AuditLog(path).record("whole")
    with path.open("ab") as f:
        f.write(b'{"ts": "2026-12-04", "event": "half')  # Aura stopped mid-write
    AuditLog(path).record("after the restart")
    events = [e["event"] for e in AuditLog(path).entries()]
    assert events == ["whole", "audit_partial_entry_dropped", "after the restart"]
    assert AuditLog(path).verify()["intact"]


def test_a_head_one_entry_behind_is_a_stop_between_writes_not_a_cut(tmp_path):
    path = tmp_path / "actions.jsonl"
    log = AuditLog(path)
    log.record("one")
    behind = log.head_path.read_text()
    log.record("two")
    log.head_path.write_text(behind)  # Aura stopped after the entry, before its head
    assert log.verify()["intact"]


def test_an_emptied_log_a_missing_head_and_a_line_that_isnt_an_object_are_found(tmp_path):
    path = tmp_path / "actions.jsonl"
    log = AuditLog(path)
    log.record("one")
    log.record("two")
    rows = lines(path)
    path.write_text(rows[0] + "\n[]\n")
    assert log.verify()["broken_at"]["why"] == "this entry isn't valid"  # not a crash
    path.write_text("")
    assert not log.verify()["intact"]
    path.unlink()
    assert not log.verify()["intact"]
    path.write_text("\n".join(rows) + "\n")
    log.head_path.unlink()
    assert "head" in log.verify()["broken_at"]["why"]
