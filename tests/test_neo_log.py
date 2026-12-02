"""The Neo Protocol history in Aura_Vault/Neo_Logs (neo-team-v2, H2)."""

from __future__ import annotations

import gzip

from aura.developer import vault_tasks as vt
from aura.neo_log import NeoLog


def test_events_append_as_gzip_members_masked_and_summarized(tmp_path):
    log = NeoLog(tmp_path)
    token = "sk-ant-" + "api03-" + "a" * 40
    log.record("h-1", "2026-12-02T18:00:00+00:00", "session_started", engine="claude", files=3, bytes=10)
    log.record("h-1", "2026-12-02T18:00:00+00:00", "neo_turn", message=f"use {token}", answer="done",
               crew=["Neo → Agent Smith: review"], verdicts={"Agent Smith": "PASS"},
               handoff="Goal: say hello", changes=["change 'Aura/answer.txt'"])
    log.record("h-1", "2026-12-02T18:00:00+00:00", "trinity_turn", engine="codex", message="plan", answer="ok")
    log.record("h-1", "2026-12-02T18:00:00+00:00", "decision", lines=["Updated 'Aura/answer.txt'"])
    log.record("h-1", "2026-12-02T18:00:00+00:00", "session_stopped", kept=False)

    path = tmp_path / "Neo_Logs" / "2026-12" / "h-1.jsonl.gz"
    with gzip.open(path, "rt") as handle:
        raw = handle.read()
    assert token not in raw and raw.count("\n") == 5
    assert [e["event"] for e in log.events("h-1", "2026-12-02T18:00:00+00:00")][-1] == "session_stopped"

    summary = log.summarize("h-1", "2026-12-02T18:00:00+00:00").read_text()
    assert "on Claude Code" in summary
    assert "Neo turns: 1. Trinity turns: 1. Handoffs forwarded: 1." in summary
    assert "Agent Smith PASS" in summary and "Updated 'Aura/answer.txt'" in summary
    assert "Goal: say hello" in summary


def test_neo_logs_never_enter_a_developer_workspace(tmp_path):
    (tmp_path / "Neo_Logs" / "2026-12").mkdir(parents=True)
    (tmp_path / "Neo_Logs" / "2026-12" / "h-1.md").write_text("summary")
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Notes" / "a.md").write_text("a")
    for profile in ("hol", "task"):
        files, _ = vt._walk(tmp_path, profile)
        assert not any("Neo_Logs" in path.parts for path in files)
