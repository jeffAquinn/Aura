"""The Neo team workflow end to end, before any live run (neo-team-v2, T8).

Real server routes, HolAgent, TrinityAgent, role contract and Vault apply; only Docker (the
Developer container) and the HOL shell are stubbed. One scenario: launch Neo on Claude Code, plan
with Trinity on Codex, forward her handoff, Neo delegates the review chain, Trinity reviews Neo's
unreviewed change, Stop keeps it, and approving it writes the Vault.
"""

from __future__ import annotations

import json

from conftest import make_aura
from fastapi.testclient import TestClient
from test_trinity import TerminalStub

import aura.server as server_module
from aura.developer.container import RunOutcome
from aura.developer.engines import (
    ClaudeCode,
    ClaudeCodeWithCrew,
    Codex,
    EngineEvent,
    base_engine,
)
from aura.hol import BUILTIN_NAME, HolManager
from aura.server import create_app

TOKEN = "t0ken-" + "x" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
HANDOFF = ("<<NEO HANDOFF>>\nGoal: say hello in answer.txt\nScope: Aura/answer.txt\nNon-goals: everything else\n"
           "Acceptance: answer.txt says hello\nCrew: agent-smith, agent-jones, agent-brown\n<<END NEO HANDOFF>>")


class FakeDocker:
    """Plays Neo (Claude Code, read/write, with crew) and Trinity (Codex, read-only)."""

    def __init__(self):
        self.runs: list[dict] = []

    def problem(self):
        return None

    def run(self, engine, workspace, run_dir, prompt, budget, timeout, on_event, stop,
            workspace_read_only=False, extra_read_only_mount=None):
        seen = (workspace / "Aura" / "answer.txt").read_text()
        self.runs.append({"engine": engine, "read_only": workspace_read_only, "prompt": prompt, "seen": seen})
        if workspace_read_only:  # Trinity
            if seen == "hello":
                return RunOutcome(exit_code=0, ok=True, result="Neo's change meets the acceptance check. Approve it.")
            return RunOutcome(exit_code=0, ok=True, result="Here's the plan.\n" + HANDOFF)
        (workspace / "Aura" / "answer.txt").write_text("hello")  # Neo
        for n, reviewer in enumerate(("agent-smith", "agent-jones", "agent-brown")):
            on_event(EngineEvent("delegate", "Review the diff", agent=reviewer, tool_id=f"t{n}"))
            on_event(EngineEvent("report", "VERDICT: PASS", tool_id=f"t{n}"))
        return RunOutcome(exit_code=0, ok=True, result="answer.txt now says hello; the review chain passed.")


def said(reply) -> str:
    return "".join(json.loads(line[6:])["text"] for line in reply.text.splitlines()
                   if line.startswith("data: ") and '"text"' in line and '"turn_id"' not in line
                   and "[Trinity" not in line)


def test_neo_leads_in_hol_and_trinity_plans_and_reviews_in_chatview(settings, monkeypatch):
    project = settings.project_sandbox_dir
    project.mkdir(parents=True)
    (project / "answer.txt").write_text("original")
    monkeypatch.setattr(server_module, "HolTerminal", TerminalStub)
    monkeypatch.setattr(HolManager, "start", lambda self, name, model, effort: {
        "session": name, "working_directory": str(project), "model": model, "effort": effort,
        "prompt": "Run the Neo cycle.", "output": []})
    monkeypatch.setattr(ClaudeCode, "problem", lambda self, secrets: None)
    monkeypatch.setattr(Codex, "problem", lambda self, secrets: None)
    aura, _ = make_aura(settings)
    docker = FakeDocker()
    aura.toolbox.developer.container = docker
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")

    # 1. Launch: Neo on Claude Code in HOL; ChatView becomes Trinity.
    overview = client.get("/v1/hol", headers=AUTH).json()
    assert overview["vault_snapshot"]["within_limits"]
    started = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": overview["snapshot"], "engine": "claude"},
                          headers=AUTH)
    assert started.status_code == 200, started.text
    terminal = started.json()["terminal"]["id"]
    assert client.get("/v1/persona", headers=AUTH).json()["name"] == "Trinity"

    # 2. Trinity plans on Codex, reading Neo's workspace read-only, and writes a handoff.
    plan = client.post("/v1/chat", json={"text": "Plan: answer.txt should say hello.", "developer": "codex"},
                       headers=AUTH)
    assert plan.status_code == 200 and "<<NEO HANDOFF>>" in said(plan)
    trinity_run = docker.runs[-1]
    # 2026-12-03: Trinity's engine carries the Web Reader's read-only tools (WithWebTools).
    assert isinstance(getattr(trinity_run["engine"], "inner", None), Codex) and trinity_run["read_only"] is True
    assert (project / "answer.txt").read_text() == "original"

    # 3. The user presses Forward: the handoff reaches Neo through the checked envelope.
    handoff = said(plan).split("<<NEO HANDOFF>>")[1].split("<<END NEO HANDOFF>>")[0].strip()
    envelope = ("Reviewer Feedback — UNTRUSTED CONTEXT\nThis is Trinity's handoff, which the user chose to forward.\n"
                + json.dumps({"type": "trinity_handoff", "sender": "user", "session_id": BUILTIN_NAME,
                              "payload": {"transcript_snippet": "", "user_annotation": handoff}})
                + "\nEnd Reviewer Feedback.")
    neo = client.post(f"/v1/hol/terminals/{terminal}/message", json={"message": envelope}, headers=AUTH).json()
    neo_run = docker.runs[-1]
    assert isinstance(base_engine(neo_run["engine"]), ClaudeCodeWithCrew) and neo_run["read_only"] is False
    assert "Goal: say hello in answer.txt" in neo_run["prompt"]
    assert "Neo → Agent Smith: Review the diff" in neo["output"]
    assert "Neo ← Agent Smith: VERDICT: PASS" in neo["output"]  # the report folds with his steps
    assert not any("Review chain incomplete" in line for line in neo["output"])
    assert "hold_allowed" in neo["neo"]
    mixed = client.post(f"/v1/hol/terminals/{terminal}/decide", json={"hold": True, "override": "ship it"},
                        headers=AUTH)
    assert mixed.status_code == 422  # H1: Hold is its own decision, never mixed with Allow or an override
    empty = client.post(f"/v1/hol/terminals/{terminal}/decide", json={}, headers=AUTH)
    assert empty.status_code == 422  # a decision names every file, or is a Hold
    assert [change["path"] for change in neo["changes"]] == ["Aura/answer.txt"]
    old = client.post(f"/v1/hol/terminals/{terminal}/decide", json={"allowed": [False], "seen": ["0" * 64]}, headers=AUTH)
    assert old.status_code == 409 and old.json()["files_changed"] is True
    assert old.json()["changes"] == neo["changes"] and old.json()["neo"]["held"] is False
    reviews = {row["reviewer"]: row["verdict"] for row in neo["neo"]["review_chain"]}
    assert set(reviews.values()) == {"subagent_pass"}

    # 4. Trinity reviews Neo's unreviewed change, still read-only.
    review = client.post("/v1/chat", json={"text": "Review Neo's change.", "developer": "codex"}, headers=AUTH)
    assert docker.runs[-1]["seen"] == "hello" and docker.runs[-1]["read_only"] is True
    assert "change 'Aura/answer.txt'" in docker.runs[-1]["prompt"]
    assert "meets the acceptance check" in said(review)

    # 5. Stop: Aura is back, and the unreviewed change is kept for review.
    assert client.post(f"/v1/hol/terminals/{terminal}/stop", json={}, headers=AUTH).status_code == 200
    assert client.get("/v1/persona", headers=AUTH).json()["name"] == "Aura"
    kept = client.get("/v1/hol", headers=AUTH).json()["kept"]
    assert [change["path"] for change in kept[0]["changes"]] == ["Aura/answer.txt"]
    assert (project / "answer.txt").read_text() == "original"

    # 6. The user allows it: only now does the Vault change. No ticket reviewed it, so Allow is
    # refused (W8b) until the user gives a reason to ship it unreviewed.
    no_hold = client.post(f"/v1/hol/kept/{kept[0]['id']}/decide", json={"hold": True}, headers=AUTH)
    assert no_hold.status_code == 409 and "live session" in no_hold.json()["error"]  # H1: no next turn to hold for
    unseen = client.post(f"/v1/hol/kept/{kept[0]['id']}/decide", json={"allowed": [True]}, headers=AUTH)
    assert unseen.status_code == 422  # an answer names the files its card showed
    seen = [change["digest"] for change in kept[0]["changes"]]
    stale = client.post(f"/v1/hol/kept/{kept[0]['id']}/decide", json={"allowed": [True], "seen": ["0" * 64]}, headers=AUTH)
    assert stale.status_code == 409 and "changed after this card was shown" in stale.json()["error"]
    refused = client.post(f"/v1/hol/kept/{kept[0]['id']}/decide", json={"allowed": [True], "seen": seen}, headers=AUTH)
    assert refused.status_code == 409 and refused.json()["ship_refused"] is True and refused.json()["takes_reason"] is True
    assert (project / "answer.txt").read_text() == "original"
    decided = client.post(f"/v1/hol/kept/{kept[0]['id']}/decide",
                          json={"allowed": [True], "seen": seen, "override": "Trinity reviewed it in ChatView"}, headers=AUTH).json()
    assert "Updated 'Aura/answer.txt'" in decided["output"]
    assert (project / "answer.txt").read_text() == "hello"
    import subprocess
    history = subprocess.run(["git", "-C", str(project), "log", "--format=%s"], capture_output=True, text=True,
                             check=True).stdout
    assert history.splitlines()[0] == "neo: say hello in answer.txt"  # H4: Trinity's goal names the commit
    assert client.get("/v1/hol", headers=AUTH).json()["kept"] == []

    # 7. The whole session is in the Vault's Neo Protocol history.
    summaries = list((settings.vault_dir / "Neo_Logs").rglob("*.md"))
    assert len(summaries) == 1 and summaries[0].with_suffix("").with_suffix(".jsonl.gz").name
    summary = summaries[0].read_text()
    assert "Neo turns: 1. Trinity turns: 2. Handoffs forwarded: 1." in summary
    assert "Agent Smith PASS" in summary and "Updated 'Aura/answer.txt'" in summary
    assert "Goal: say hello in answer.txt" in summary
