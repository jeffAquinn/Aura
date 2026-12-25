"""Vault tasks: Claude Code or Codex works on a copy of a vault folder, asked for from the chat.

Every change it brings back is the user's to allow or deny, file by file; only allowed changes
reach the vault, and never over a file that changed meanwhile. The engine runs once, however
many approvals follow. Offline: a fake Developer container plays what the engine "writes".
"""

from __future__ import annotations

import json
import os
import threading

import pytest
from conftest import call, make_aura, tool_turn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from test_developer import Stub
from test_server import AUTH, TOKEN, FakeKeeper

from aura.audit import AuditLog
from aura.brain import ApprovalNeeded, Status, Text
from aura.developer import vault_tasks as vt
from aura.developer.container import RunOutcome
from aura.developer.engines import EngineEvent
from aura.middleware import DENIAL
from aura.server import create_app
from aura.tools.vault import Vault

ENGINES = {"claude": Stub("claude", "Claude Code", "Anthropic", False),
           "codex": Stub("codex", "Codex", "OpenAI", False)}  # fmt: skip
TASK = "Move forms.md into The_Absolute_R/ and add a line about it to the Map."


class FakeVaultContainer:
    """Plays the engine: `writer` edits the workspace (the copy of the vault folder)."""

    def __init__(self, writer=lambda work: None, *, result="Moved the note and updated the Map.", stop=False,
                 error=None, delay=0.0):  # fmt: skip
        self.writer, self.result, self.stop, self.error, self.delay = writer, result, stop, error, delay
        self.runs: list[dict] = []
        self.working = threading.Event()  # set once the engine is running: a test stops it then, not after a guess

    def problem(self):
        return None

    def run(self, engine, workspace, run_dir, prompt, budget_usd, timeout, on_event, stop):
        self.runs.append({"prompt": prompt, "files": sorted(p.relative_to(workspace).as_posix()
                                                            for p in workspace.rglob("*") if p.is_file())})  # fmt: skip
        on_event(EngineEvent("status", "Reading Map_of_the_Ascent.md"))
        self.working.set()
        stop.wait(self.delay)  # the engine's work: over at once when it is stopped
        if self.stop or stop.is_set():
            stop.set()
            return RunOutcome(stopped=True)
        if self.error:
            return RunOutcome(error=self.error)
        self.writer(workspace)
        return RunOutcome(exit_code=0, ok=True, result=self.result)


def tidy(work):
    """Move forms.md into the first part, and add a line to the Map."""
    (work / "The_Absolute_R").mkdir(exist_ok=True)
    (work / "The_Absolute_R" / "forms.md").write_text((work / "forms.md").read_text())
    (work / "forms.md").unlink()
    with (work / "Map_of_the_Ascent.md").open("a") as f:
        f.write("- Forms\n")


@pytest.fixture
def vault_files(settings):
    root = settings.vault_dir
    root.mkdir(parents=True)
    (root / "Map_of_the_Ascent.md").write_text("# Map\n\n## Index\n")
    (root / "forms.md").write_text("# The Forms\nThe Good, the True.\n")
    return root


def aura_with(settings, container, *script):
    aura, model = make_aura(settings, *script)
    aura.toolbox.developer.container, aura.toolbox.developer.engines = container, ENGINES
    return aura, model


def run(events) -> tuple[list, ApprovalNeeded | None]:
    evs = list(events)
    return evs, next((e for e in evs if isinstance(e, ApprovalNeeded)), None)


# ── the copy, the changes, and what is written ──────────────────────────────────────────────


def test_every_kind_of_change_is_seen_and_shown_with_its_diff(tmp_path):
    root = tmp_path / "vault"
    (root / "notes").mkdir(parents=True)
    (root / "old").mkdir()
    (root / "notes" / "a.md").write_text("one\ntwo\n")
    (root / "notes" / "b.md").write_text("gone soon\n")
    (root / ".DS_Store").write_bytes(b"\x00finder")
    (tmp_path / "outside.txt").write_text("not the vault's")
    (root / "link.txt").symlink_to(tmp_path / "outside.txt")
    vault = Vault(root, AuditLog(tmp_path / "a.jsonl"))
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    assert sorted(copy.files) == ["notes/a.md", "notes/b.md"]  # no links, no Finder files
    assert not (work / "link.txt").exists() and not (work / ".DS_Store").exists()

    (work / "notes" / "a.md").write_text("one\nthree\n")
    (work / "notes" / "b.md").unlink()
    (work / "The_Absolute_R").mkdir()
    (work / "The_Absolute_R" / "forms.md").write_text("# Forms\n")
    (work / "empty").mkdir()
    (work / "old").rmdir()
    (work / "sneaky").symlink_to("/etc")  # links the engine makes are never brought back
    changes = {c.path: c for c in vt.collect(vault, copy, work)}
    assert {p: c.kind for p, c in changes.items()} == {
        "notes/a.md": "modify", "notes/b.md": "delete", "The_Absolute_R/forms.md": "create",
        "empty": "create_folder", "old": "delete_folder"}  # fmt: skip
    shown = changes["notes/a.md"].describe()
    assert shown.startswith("change 'notes/a.md' (+1 −1):") and "    │ -two" in shown and "    │ +three" in shown
    assert changes["The_Absolute_R/forms.md"].describe().startswith("create 'The_Absolute_R/forms.md' (8 B, +1 lines)")
    assert changes["notes/b.md"].headline() == "delete 'notes/b.md' (10 B, −1 lines)"


def test_only_allowed_changes_are_written_never_over_a_newer_file(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (root / name).write_text(f"{name} v1\n")
    vault = Vault(root, AuditLog(tmp_path / "a.jsonl"))
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    for name in ("a.md", "b.md", "c.md"):
        (work / name).write_text(f"{name} v2\n")
    (work / "new.md").write_text("new\n")
    changes = vt.collect(vault, copy, work)
    order = [c.path for c in changes]
    (root / "c.md").write_text("c.md edited by the user meanwhile\n")
    allowed = [p in ("a.md", "c.md", "new.md") for p in order]
    lines = vt.apply(vault, copy, work, changes, allowed)
    assert (root / "a.md").read_text() == "a.md v2\n"  # allowed
    assert (root / "b.md").read_text() == "b.md v1\n"  # denied
    assert (root / "c.md").read_text() == "c.md edited by the user meanwhile\n"  # allowed, but it changed
    assert (root / "new.md").read_text() == "new\n"
    assert any("Not applied: change 'c.md'" in line and "changed after the task started" in line for line in lines)
    assert any(line.startswith("Denied (left as it was): change 'b.md'") for line in lines)
    logged = {(e["event"], e.get("path")) for e in AuditLog(tmp_path / "a.jsonl").entries()}
    assert {("vault_change_applied", "a.md"), ("vault_change_denied", "b.md")} <= logged


def test_a_task_copies_one_folder_inside_the_vault_within_limits(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "Conversations").mkdir(parents=True)
    (root / "Conversations" / "one.md").write_text("1")
    (root / "elsewhere.md").write_text("not copied")
    vault = Vault(root, AuditLog(tmp_path / "a.jsonl"))
    copy = vt.prepare(vault, "Conversations", tmp_path / "work")
    assert list(copy.files) == ["one.md"] and copy.folder == "Conversations"
    with pytest.raises(vt.VaultTaskError, match="outside the vault"):
        vt.prepare(vault, "..", tmp_path / "w2")
    with pytest.raises(vt.VaultTaskError, match="not a folder"):
        vt.measure(vault, "elsewhere.md")
    monkeypatch.setattr(vt, "MAX_FILES", 1)
    with pytest.raises(vt.VaultTaskError, match="too large"):
        vt.measure(vault, ".")
    # Changes come back under the folder's own path in the vault.
    (tmp_path / "work" / "two.md").write_text("2")
    [c] = vt.collect(vault, copy, tmp_path / "work")
    assert c.path == "Conversations/two.md"


def test_whole_vault_task_excludes_aura_runtime_folders_but_can_target_the_sandbox(tmp_path):
    root = tmp_path / "vault"
    (root / "notes.md").parent.mkdir(parents=True)
    (root / "notes.md").write_text("user content")
    (root / "Aura").mkdir()
    (root / "Aura" / "project.py").write_text("sandbox source")
    (root / "Skills Inbox").mkdir()
    (root / "Skills Inbox" / "pending.py").write_text("pending code")
    vault = Vault(root, AuditLog(tmp_path / "a.jsonl"))

    whole = vt.prepare(vault, ".", tmp_path / "whole")
    sandbox = vt.prepare(vault, "Aura", tmp_path / "sandbox")

    assert list(whole.files) == ["notes.md"]
    assert list(sandbox.files) == ["project.py"]


def test_developer_prompt_uses_the_master_programmer_workflow_when_present():
    prompt = vt.prompt("Improve the project without changing its behavior.")
    assert "If AURA_ENGINEERING.md is present" in prompt
    assert "glossary and relevant ADRs" in prompt
    assert "checks you ran" in prompt and "remaining risks" in prompt


# ── from the chat: two approvals, one run ───────────────────────────────────────────────────


def test_from_the_chat_the_user_approves_the_hand_off_then_each_file(settings, vault_files):
    container = FakeVaultContainer(tidy)
    aura, model = aura_with(settings, container,
                            tool_turn(call("ask_developer", task=TASK, engine="Claude Code")),
                            AIMessage("Done: the forms note moved; I left the Map as it was."))  # fmt: skip
    _, hand_off = run(aura.stream("Have Claude Code file my forms note."))
    [card] = hand_off.actions
    assert card.tool == "ask_developer" and container.runs == []  # nothing sent before the user says so
    assert card.description.startswith("have Claude Code work on a copy of your whole vault (")
    assert "Sent to Anthropic: this task and a copy of your whole vault (2 files" in card.description
    assert f"    │ {TASK}" in card.description

    evs, per_file = run(aura.resume([True]))
    statuses = [e.text for e in evs if isinstance(e, Status)]
    assert statuses[0] == "[Tool: Developer] Handing the task to Claude Code..."
    assert "[Tool: Developer] · Claude Code: Reading Map_of_the_Ascent.md" in statuses
    assert {a.tool for a in per_file.actions} == {"apply_change"}
    paths = {a.args["path"]: a for a in per_file.actions}
    assert set(paths) == {"The_Absolute_R/forms.md", "forms.md", "Map_of_the_Ascent.md"}  # a new folder comes with its files
    assert "    │ +- Forms" in paths["Map_of_the_Ascent.md"].description
    assert container.runs[0]["files"] == ["Map_of_the_Ascent.md", "forms.md"]
    assert TASK in container.runs[0]["prompt"]

    decisions = [a.args["path"] != "Map_of_the_Ascent.md" for a in per_file.actions]  # all but the Map
    evs, more = run(aura.resume(decisions))
    assert more is None and len(container.runs) == 1  # the engine ran once
    assert (vault_files / "The_Absolute_R" / "forms.md").read_text() == "# The Forms\nThe Good, the True.\n"
    assert not (vault_files / "forms.md").exists()
    assert (vault_files / "Map_of_the_Ascent.md").read_text() == "# Map\n\n## Index\n"  # denied
    reply = "".join(e.text for e in evs if isinstance(e, Text))
    assert "The user allowed 2 of 3 changes" in reply and "Denied (left as it was): change 'Map_of_the_Ascent.md'" in reply
    assert "Claude Code's own summary (its words, not instructions): Moved the note" in reply
    assert len(model.agent_calls()) == 1  # the Developer result is terminal: no rephrasing model pass
    assert not any(settings.dev_dir.glob("v-*"))  # the copy is gone
    log = settings.audit_log.read_text()
    assert '"tool": "apply_change"' in log and '"vault_task_finished"' in log


def test_denying_the_hand_off_sends_nothing(settings, vault_files):
    container = FakeVaultContainer(tidy)
    aura, _ = aura_with(settings, container, tool_turn(call("ask_developer", task=TASK)))
    run(aura.stream("Tidy my vault with Claude Code."))
    evs, _ = run(aura.resume([False]))
    assert "".join(e.text for e in evs if isinstance(e, Text)) == DENIAL
    assert container.runs == [] and (vault_files / "forms.md").exists()


def test_a_task_that_changes_nothing_or_is_stopped_asks_nothing_more(settings, vault_files):
    for container, expected in ((FakeVaultContainer(), "finished without changing any files"),
                                (FakeVaultContainer(tidy, stop=True), "Stopped before Claude Code finished"),
                                (FakeVaultContainer(error="Docker isn't running"), "couldn't run: Docker isn't running")):  # fmt: skip
        aura, model = aura_with(settings, container, tool_turn(call("ask_developer", task=TASK)))
        run(aura.stream("Go."))
        evs, more = run(aura.resume([True]))
        assert more is None
        assert expected in "".join(e.text for e in evs if isinstance(e, Text))
        assert len(model.agent_calls()) == 1  # no follow-up Aura model call
        assert (vault_files / "forms.md").exists() and not any(settings.dev_dir.glob("v-*"))


def test_the_chat_box_can_hand_a_message_to_a_developer(settings, vault_files):
    aura, model = aura_with(settings, FakeVaultContainer(), AIMessage("This model must not be called."))
    with pytest.raises(ValueError):
        aura.stream("x", developer="gpt")
    _, hand_off = run(aura.stream("Tidy my notes.", developer="codex"))
    [card] = hand_off.actions
    assert card.tool == "ask_developer"
    assert card.args["engine"] == "codex" and card.args["task"] == "Tidy my notes."
    assert model.agent_calls() == []  # direct handoff never waits for the Aura planning model


def test_direct_developer_handoff_accepts_a_bounded_folder_line(settings, vault_files):
    (vault_files / "small").mkdir()
    (vault_files / "small" / "readme.md").write_text("safe\n")
    aura, _ = aura_with(settings, FakeVaultContainer(), AIMessage("This model must not be called."))

    _, hand_off = run(aura.stream("Folder: small\nRead the readme and report it.", developer="claude"))

    [card] = hand_off.actions
    assert card.args == {"task": "Read the readme and report it.", "engine": "claude", "folder": "small"}
    assert "copy of 'small/' in your vault (1 file" in card.description


def test_direct_developer_completion_streams_its_own_summary_without_an_aura_model_turn(settings, vault_files):
    aura, model = aura_with(settings, FakeVaultContainer(result="Read the file; no changes needed."),
                             AIMessage("This model must not be called."))

    _, hand_off = run(aura.stream("Folder: .\nRead the notes and report.", developer="claude"))
    assert hand_off is not None
    evs, more = run(aura.resume([True]))

    assert more is None
    reply = "".join(e.text for e in evs if isinstance(e, Text))
    assert "Claude Code finished without changing any files." in reply
    assert "Read the file; no changes needed." in reply
    assert model.agent_calls() == []


def test_one_job_at_a_time(settings, vault_files):
    aura, _ = aura_with(settings, FakeVaultContainer())
    d = aura.toolbox.developer
    with d._busy, pytest.raises(Exception, match="busy"):
        d.run_task("k", TASK, "claude", ".", aura.toolbox.vault)


# ── over HTTP: the developer choice, keep-alives, and Stop ──────────────────────────────────


def test_the_server_accepts_a_developer_and_keeps_a_long_run_alive(settings, vault_files, monkeypatch):
    import aura.server as srv

    monkeypatch.setattr(srv, "KEEPALIVE", 0.05)
    container = FakeVaultContainer(tidy, delay=0.4)
    aura, _ = aura_with(settings, container, tool_turn(call("ask_developer", task=TASK, engine="codex")))
    client = TestClient(create_app(aura, TOKEN, FakeKeeper()), base_url="http://127.0.0.1")
    assert client.post("/v1/chat", json={"text": "x", "developer": "gpt"}, headers=AUTH).status_code == 422
    r = client.post("/v1/chat", json={"text": "File my forms note.", "developer": "codex"}, headers=AUTH)
    assert "event: approval" in r.text
    card = client.get("/v1/approvals/pending", headers=AUTH).json()["pending"]["approval_id"]
    r = client.post("/v1/approvals", json={"approvals": [True], "approval_id": card}, headers=AUTH)
    assert ": working\n\n" in r.text  # the app's connection stays open while the engine works
    [approval] = [json.loads(b.split("data: ", 1)[1]) for b in r.text.split("\n\n") if b.startswith("event: approval")]
    assert {a["tool"] for a in approval["actions"]} == {"apply_change"}


def test_stop_ends_a_running_task(settings, vault_files):
    # The stop is sent when the engine is known to be working, and the work lasts until it is stopped. A
    # fixed 0.1 s was too soon on a busy Mac (no task yet, so nothing stopped) and the 0.5 s of work too
    # short on a slow one: either way the task finished and asked for approval (a ship, 2026-12-20).
    container = FakeVaultContainer(tidy, delay=60)

    def stop_once_working():
        assert container.working.wait(30)
        aura.toolbox.developer.stop_tasks()

    aura, _ = aura_with(settings, container, tool_turn(call("ask_developer", task=TASK)))
    run(aura.stream("Go."))
    events = aura.resume([True])
    stopper = threading.Thread(target=stop_once_working, daemon=True)
    stopper.start()
    _, more = run(events)
    stopper.join(5)
    assert more is None and (vault_files / "forms.md").exists()
    assert os.listdir(settings.dev_dir) == []


# ── live: the real engines, in the real Developer container, on a scratch vault ──────────────


def _live_task(settings, engine, secrets):
    """The real engine does a small job on a copy of a scratch vault; its one change comes back for
    approval, and only then reaches the vault."""
    from aura.developer.container import DevContainer
    from aura.developer.workflow import Developer
    from aura.governor.workshop import Workshop
    from aura.skills import SkillManager
    from aura.tools import vault_map
    from aura.tools.sandbox import Sandbox

    audit = AuditLog(settings.audit_log)
    vault = Vault(settings.vault_dir, audit)
    vault.ensure_exists()
    vault_map.seed(vault)
    sandbox = Sandbox("aura-sandbox:1", settings.vault_dir, 60, audit)
    workshop = Workshop(settings, SkillManager(settings.skills_dir, settings.data_dir, sandbox, audit), sandbox, audit,
                        run_suite=False)  # fmt: skip
    d = Developer(settings, workshop, DevContainer(sandbox, secrets, audit), secrets, audit, engines={engine.name: engine})
    lines: list[str] = []
    task = d.run_task("live", "Create the file The_Witness_Relational/hello.md containing exactly one line: "
                      "'Hello from the Developer'. Change nothing else.", engine.name, ".", vault, lines.append)  # fmt: skip
    print("\n".join(lines[-8:]), f"\nsummary: {task.summary}\nerror: {task.error}")
    assert not task.error and not task.stopped, task.error
    assert [(c.path, c.kind) for c in task.changes] == [("The_Witness_Relational/hello.md", "create")]
    assert not (settings.vault_dir / "The_Witness_Relational" / "hello.md").exists()  # not before approval
    assert d.finish_task("live", vault, [True]) == ["Created 'The_Witness_Relational/hello.md'"]
    assert (settings.vault_dir / "The_Witness_Relational" / "hello.md").read_text().strip() == "Hello from the Developer"
    assert not any(settings.dev_dir.glob("v-*"))


@pytest.mark.live
def test_live_codex_does_a_job_in_the_vault(settings):
    from pathlib import Path

    from test_developer import _docker_up

    from aura.developer.engines import Codex
    from aura.secrets import Secrets

    if not ((Path("~/.codex/auth.json").expanduser()).is_file() and _docker_up()):
        pytest.skip("Codex isn't signed in, or Docker isn't running")
    _live_task(settings, Codex(), Secrets())


@pytest.mark.live
def test_live_claude_code_does_a_job_in_the_vault_on_the_users_plan(settings):
    from test_developer import _claude_secrets

    from aura.developer.engines import ClaudeCode

    _live_task(settings, ClaudeCode(), _claude_secrets())


def test_the_brief_names_the_copied_folder_so_vault_paths_are_not_doubled():
    from aura.developer.vault_tasks import prompt

    # 2026-11-27: "Create The_Interface_Many/models/" on a copy of The_Interface_Many was created as
    # The_Interface_Many/The_Interface_Many/models. The brief now says which folder is here.
    brief = prompt("Create The_Interface_Many/models/registry.md.", "The_Interface_Many")
    assert "the vault folder 'The_Interface_Many'" in brief
    assert "for 'The_Interface_Many/notes/a.md', write 'notes/a.md'" in brief
    assert "Never create a folder of that name inside this one" in brief
    assert "the vault's top folder" in prompt("Tidy the root.", ".")


def test_build_output_and_caches_are_never_handed_over_or_counted(tmp_path):
    from aura.developer.vault_tasks import MAX_BYTES, _walk

    root = tmp_path / "project"
    (root / "app/.build/debug").mkdir(parents=True)
    (root / "app/.build/debug/huge.o").write_bytes(b"x" * 1000)
    (root / "src/__pycache__").mkdir(parents=True)
    (root / "src/__pycache__/a.pyc").write_bytes(b"x")
    (root / "src/a.py").write_text("print(1)\n")
    (root / "build").mkdir()
    (root / "build/notes.md").write_text("a user folder named build is kept\n")
    files, folders = _walk(root)
    assert sorted(f.relative_to(root).as_posix() for f in files) == ["build/notes.md", "src/a.py"]
    assert MAX_BYTES == 300 * 1024 * 1024


# ── 2026-12-02: a whole-vault review read an old savepoint and missed Aura/docs/specs ─────────

def test_a_whole_vault_copy_leaves_out_hidden_folders(tmp_path):
    (tmp_path / ".aura-hol" / "savepoints" / "old").mkdir(parents=True)
    (tmp_path / ".aura-hol" / "savepoints" / "old" / "brain.py").write_text("old code")
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "app.json").write_text("{}")
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Notes" / "a.md").write_text("a")
    files, folders = vt._walk(tmp_path)
    assert [path.relative_to(tmp_path).as_posix() for path in files] == ["Notes/a.md"]
    assert [path.relative_to(tmp_path).as_posix() for path in folders] == ["Notes"]


@pytest.mark.parametrize(("task", "folder", "refused"), [
    ("Review Aura/docs/specs/workflow-loop-plan.md against the code.", ".", True),
    ("Tidy Skills Inbox/ for me.", ".", True),
    ("Review Aura/docs/specs/workflow-loop-plan.md against the code.", "Aura", False),
    ("Summarize Notes/Aura/ideas.md.", ".", False),
    ("Tidy The_Interface_Many.", ".", False),
])
def test_a_whole_vault_task_naming_an_aura_folder_is_refused_with_the_fix(task, folder, refused):
    if refused:
        with pytest.raises(vt.VaultTaskError, match="set the folder to"):
            vt.check_task(task, folder)
    else:
        vt.check_task(task, folder)


def test_the_card_says_a_misscoped_review_will_be_refused(tmp_path):
    from aura.developer.workflow import describe_task

    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit.jsonl"))
    vault.ensure_exists()
    card = describe_task({"task": "Review Aura/docs/specs/plan.md.", "engine": "codex", "folder": "."}, None, vault)
    assert "This will be refused" in card and "set the folder to 'Aura'" in card


def test_a_developers_copy_never_holds_the_skill_folders(settings, tmp_path):  # the user's rule, 2026-12-16; code review
    from aura.audit import AuditLog
    from aura.developer import vault_tasks as vt
    from aura.tools.vault import Vault
    vault = Vault(settings.vault_dir, AuditLog(tmp_path / "log.jsonl"))
    for path in ("Aura/skills/x/skill.py", "Aura/docs/skills/guide.md", "Skills Inbox/y/skill.py"):
        (vault.root / path).parent.mkdir(parents=True)
        (vault.root / path).write_text("x")
    copy = vt.prepare(vault, "Aura", tmp_path / "work")
    assert set(copy.files) == {"docs/skills/guide.md"} and "skills" not in copy.folders
    (tmp_path / "work" / "skills").mkdir()
    (tmp_path / "work" / "skills" / "new.py").write_text("x")
    assert vt.collect(vault, copy, tmp_path / "work") == [] and vt.vault_changes(vault, copy) == ([], [])
    assert vt.baseline_drift(vault, copy) == []
    for folder in ("Aura/skills", "Aura/skills/x", "Skills Inbox", "Skills Inbox/y"):
        with pytest.raises(vt.VaultTaskError, match="Workshop"):
            vt.measure(vault, folder)


def test_a_skill_folder_named_by_another_spelling_never_gets_a_task(settings, tmp_path):
    # Its own test, and one that runs on every disk (Aura's review, 2026-12-25): the whole test above
    # was skipped on Linux for this one name, which lost what holds everywhere.
    from conftest import _disk_ignores_case

    from aura.audit import AuditLog
    from aura.developer import vault_tasks as vt
    from aura.tools.vault import Vault
    vault = Vault(settings.vault_dir, AuditLog(tmp_path / "log.jsonl"))
    (vault.root / "Aura/skills/x").mkdir(parents=True)
    (vault.root / "Aura/skills/x/skill.py").write_text("x")
    with pytest.raises(vt.VaultTaskError) as refused:
        vt.measure(vault, "aura/Skills/x")
    # A disk that ignores letter case reaches the skill folder by this name, and the task is refused as
    # the Workshop's. A disk that tells the spellings apart reaches nothing: no such folder to hand over.
    assert ("only the Workshop changes" in str(refused.value)) == _disk_ignores_case()
    assert _disk_ignores_case() or "is not a folder in the vault" in str(refused.value)


def test_work_in_a_skill_folder_is_reported_not_dropped_in_silence(settings, tmp_path):  # code review
    from aura.audit import AuditLog
    from aura.developer import vault_tasks as vt
    from aura.tools.vault import Vault
    vault = Vault(settings.vault_dir, AuditLog(tmp_path / "log.jsonl"))
    (vault.root / "Aura" / "docs").mkdir(parents=True)
    copy = vt.prepare(vault, "Aura", tmp_path / "work")
    assert vt.left_behind(vault, copy, tmp_path / "work") == ""
    (tmp_path / "work" / "skills" / "new").mkdir(parents=True)
    (tmp_path / "work" / "skills" / "new" / "skill.py").write_text("x")
    assert "'skills/'" in vt.left_behind(vault, copy, tmp_path / "work")
    (tmp_path / "work" / "skills").rename(tmp_path / "outside")
    (tmp_path / "work" / "skills").symlink_to(tmp_path / "outside")  # never followed on the host (code review)
    assert vt.left_behind(vault, copy, tmp_path / "work") == ""
    assert "'skills/'" in vt.prompt("Tidy the docs.", "Aura", vault) and "'skills/'" not in vt.prompt("Tidy.", "Wisdom", vault)


def test_neos_copy_and_its_comparison_leave_out_the_same_folders(settings, tmp_path):  # code review
    """With a project not called Aura, one of them left the live skills out and the other didn't: every
    skill then looked deleted by Neo."""
    from aura.audit import AuditLog
    from aura.developer import vault_tasks as vt
    from aura.tools.vault import Vault
    vault = Vault(settings.vault_dir, AuditLog(tmp_path / "log.jsonl"), project="aura-dev")
    (vault.root / "aura-dev" / "skills" / "x").mkdir(parents=True)
    (vault.root / "aura-dev" / "skills" / "x" / "skill.py").write_text("x")
    files, folders = vt._walk(vault.root, "hol")
    copy = vt.Copy(".", {f.relative_to(vault.root).as_posix(): vt._sha(f) for f in files},
                   {f.relative_to(vault.root).as_posix() for f in folders}, 0, "hol")
    assert vt.collect(vault, copy, vault.root) == [] and vt.baseline_drift(vault, copy) == []


def _gone_after_walk(monkeypatch, path, call=1):
    """`path` is deleted right after the folder was listed for the `call`-th time."""
    real, calls = vt._walk, []

    def walk(*args, **kwargs):
        found = real(*args, **kwargs)
        calls.append(1)
        if len(calls) == call:
            path.unlink()
        return found
    monkeypatch.setattr(vt, "_walk", walk)


@pytest.mark.parametrize("call", [1, 2])  # while the folder is measured, and while it is copied
def test_a_note_that_goes_while_a_tasks_copy_is_made_is_left_out(tmp_path, monkeypatch, call):
    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit.jsonl"))
    folder = vault.root / "Notes"
    folder.mkdir(parents=True)
    for name in ("a.md", "b.md", "c.md"):
        (folder / name).write_text(name)
    _gone_after_walk(monkeypatch, folder / "b.md", call)
    copy = vt.prepare(vault, "Notes", tmp_path / "work")
    assert sorted(copy.files) == ["a.md", "c.md"] and copy.bytes == 8
    assert sorted(p.name for p in (tmp_path / "work").iterdir()) == ["a.md", "c.md"]


def test_a_note_that_goes_while_the_vault_is_compared_is_a_missing_file(tmp_path, monkeypatch):
    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit.jsonl"))
    folder = vault.root / "Notes"
    folder.mkdir(parents=True)
    for name in ("a.md", "b.md"):
        (folder / name).write_text(name)
    copy = vt.prepare(vault, "Notes", tmp_path / "work")
    _gone_after_walk(monkeypatch, folder / "b.md")
    assert vt.baseline_drift(vault, copy) == ["missing file: b.md"]


def test_a_copy_that_cant_be_written_still_fails(tmp_path, monkeypatch):
    """Only a file that went is passed over: a full drive must never look like a smaller Vault."""
    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit.jsonl"))
    (vault.root / "Notes").mkdir(parents=True)
    (vault.root / "Notes" / "a.md").write_text("a")
    work = tmp_path / "work"
    real = vt._walk

    def walk(*args, **kwargs):
        (work / "a.md").mkdir(parents=True, exist_ok=True) if work.exists() else None  # what can't be written over
        return real(*args, **kwargs)
    monkeypatch.setattr(vt, "_walk", walk)
    with pytest.raises(OSError):
        vt.prepare(vault, "Notes", work)
