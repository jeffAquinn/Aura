"""Proof of Integrity covers everything (Trust Ledger T4, Aura's ruling 5, 2026-12-04): each Neo_Logs
session file is chained entry by entry like the audit log, and each save of a session's workflow.json
puts its hash in the audit chain (`ledger_anchor`). Spec: Aura_Vault/Aura/docs/specs/
neo-protocol-trust-ledger-design.md."""

import gzip
import hashlib
import json

from aura.audit import AuditLog
from aura.neo_log import NeoLog
from aura.neo_workflow import WorkflowLedger

CREATED = "2026-12-04T18:00:00+00:00"


def rewrite(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as out:
        out.write("".join(row + "\n" for row in rows))


def raw_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [line.rstrip("\n") for line in f if line.strip()]


def test_a_neo_log_is_chained_and_an_edit_or_a_cut_is_found(tmp_path):
    heads = tmp_path / "heads"
    log = NeoLog(tmp_path / "vault", heads=heads)
    log.record("h-1", CREATED, "session_started", engine="claude")
    log.record("h-1", CREATED, "neo_turn", message="hi")
    NeoLog(tmp_path / "vault", heads=heads).record("h-1", CREATED, "held", files=["a.md"])  # Aura restarted
    log.record("h-2", CREATED, "session_started", engine="codex")
    assert log.verify() == {"files": 2, "chained": 4, "broken": []}

    path = log.path("h-1", CREATED)
    rows = raw_rows(path)
    rewrite(path, [rows[0], rows[1].replace("hi", "bye"), rows[2]])
    [broken] = log.verify()["broken"]
    assert broken["session"] == "h-1" and broken["line"] == 3

    rewrite(path, rows[:2])  # the last entry cut off
    [broken] = log.verify()["broken"]
    assert "ends before" in broken["why"]


def test_each_save_of_a_workflow_record_is_anchored_with_its_hash(tmp_path):
    anchors = []
    ledger = WorkflowLedger(tmp_path / "workflow.json", "w-1", anchor=anchors.append)
    ledger.advance("explore", "the user agreed", "user")
    ledger.advance("plan", "the files are named", "Neo")
    assert len(anchors) == 2 and anchors[-1] == hashlib.sha256((tmp_path / "workflow.json").read_bytes()).hexdigest()


def test_the_check_covers_the_audit_log_neo_logs_and_workflow_records(tmp_path):
    from aura.integrity import check

    audit = AuditLog(tmp_path / "actions.jsonl")
    log = NeoLog(tmp_path / "vault", heads=tmp_path / "heads")
    log.record("h-1", CREATED, "session_started")
    record = tmp_path / "hol-workflows" / "h-1" / "workflow.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"id": "w-1", "stage": "intake"}))
    audit.record("ledger_anchor", session="h-1", workflow="w-1", sha256=hashlib.sha256(record.read_bytes()).hexdigest())

    report = check(audit, log, [record])
    assert report["intact"] and report["chained"] == 1
    assert report["neo_logs"]["files"] == 1 and report["ledgers"] == {"anchored": 1, "broken": []}

    record.write_text(json.dumps({"id": "w-1", "stage": "ship"}))  # edited after its last save
    report = check(audit, log, [record])
    assert not report["intact"] and report["ledgers"]["broken"][0]["session"] == "h-1"


def test_a_shipped_record_is_still_checked_and_a_missing_record_or_log_is_a_break(tmp_path):
    """A shipped workflow's record (workflow-N.json) keeps its own anchor; a record or Neo_Logs file
    that is gone while its anchor or head remains is reported (code review, Phase 2)."""
    from aura.integrity import check

    audit = AuditLog(tmp_path / "actions.jsonl")
    log = NeoLog(tmp_path / "vault", heads=tmp_path / "heads")
    log.record("h-1", CREATED, "session_started")
    folder = tmp_path / "sessions" / "h-1"
    folder.mkdir(parents=True)
    shipped, live = folder / "workflow-1.json", folder / "workflow.json"
    for path, wid in ((shipped, "w-1"), (live, "w-2")):
        path.write_text(json.dumps({"id": wid, "stage": "ship"}))
        audit.record("ledger_anchor", session="h-1", workflow=wid, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    assert check(audit, log, [shipped, live])["ledgers"] == {"anchored": 2, "broken": []}

    shipped.write_text(json.dumps({"id": "w-1", "stage": "intake"}))  # the closed record, edited
    assert [b.get("file") for b in check(audit, log, [shipped, live])["ledgers"]["broken"]] == ["workflow-1.json"]

    live.unlink()
    broken = check(audit, log, [shipped])["ledgers"]["broken"]
    assert {"session": "h-1", "workflow": "w-2", "why": "the workflow record is missing"} in broken

    log.path("h-1", CREATED).unlink()
    report = check(audit, log, [])
    assert not report["intact"] and report["neo_logs"]["broken"][0]["why"] == "its log file is missing"


def test_a_log_cut_short_by_a_crash_still_records_and_reports_the_break(tmp_path):
    log = NeoLog(tmp_path / "vault", heads=tmp_path / "heads")
    log.record("h-1", CREATED, "session_started")
    path = log.path("h-1", CREATED)
    path.write_bytes(path.read_bytes()[:-6])  # a member cut off mid-write
    cut = path.stat().st_size
    fresh = NeoLog(tmp_path / "vault", heads=tmp_path / "heads")  # after a relaunch
    fresh.record("h-1", CREATED, "neo_turn", message="still logged")
    assert path.stat().st_size > cut  # the new event was appended
    assert fresh.verify()["broken"][0]["why"] == "the file can't be read to its end"


def test_a_log_read_while_it_is_written_never_breaks_a_stop(tmp_path):
    """Reading raced an append and met half a gzip member, and the error left `stop` (2026-12-18)."""
    import threading

    from aura.neo_log import NeoLog

    log, created = NeoLog(tmp_path), "2026-12-18T00:00:00"
    log.record("h-1", created, "session_started", engine="codex")
    path = log.path("h-1", created)
    whole, found = path.read_bytes(), []
    reader = threading.Thread(target=lambda: found.append(log.events("h-1", created)))
    with log._lock:  # an append is half done
        path.write_bytes(whole + whole[:-9])
        reader.start()
        reader.join(0.2)
        assert not found  # it waits for the writer
        path.write_bytes(whole)
    reader.join(5)
    assert [e["event"] for e in found[0]] == ["session_started"]
    path.write_bytes(whole + whole[:-9])  # cut short for good, by a crash
    assert log.events("h-1", created) == [] and log.summarize("h-1", created) is None
