"""Undo and Edit (Trust Ledger B2, T6; the user's actions accepted by Aura 2026-12-04): the user can undo
any agent change, restoring its earlier content exactly, or save their own version of it. Nothing is
overwritten silently, and Neo is refused at every Belief level. Spec: Aura_Vault/Aura/docs/specs/
neo-protocol-trust-ledger-design.md."""

import hashlib
import subprocess

import pytest
from conftest import make_aura
from fastapi.testclient import TestClient

from aura.audit import acting_as
from aura.server import create_app
from aura.vault_git import VaultRepo

TOKEN = "t0ken-" + "u" * 40
USER = {"Authorization": f"Bearer {TOKEN}"}
NEO = {**USER, "X-Aura-Actor": "neo"}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def app(settings):
    aura, _ = make_aura(settings)
    return TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1"), aura


def last_change(aura):
    return [e for e in aura.toolbox.audit.entries() if e["event"] == "agent_change"][-1]


def test_undo_restores_the_earlier_content_exactly_and_is_the_users_own_change(app):
    client, aura = app
    vault = aura.toolbox.vault
    vault.write("notes/a.md", "one\n")
    with acting_as("aura"):
        vault.write("notes/a.md", "agent's version\n", overwrite=True)
    changed = last_change(aura)

    shown = client.get(f"/v1/changes/{changed['id']}", headers=USER).json()
    assert shown["earlier"] == "one\n" and shown["current"] == "agent's version\n"

    reply = client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=USER)
    assert reply.status_code == 200
    assert (vault.root / "notes/a.md").read_text() == "one\n"
    undo = last_change(aura)
    assert (undo["actor"], undo["by"], undo["undoes"]) == ("user", "user", changed["id"])


def test_undo_removes_a_created_file_and_recreates_a_deleted_one(app):
    client, aura = app
    vault = aura.toolbox.vault
    vault.write("made.md", "new\n")
    created = last_change(aura)
    assert client.post(f"/v1/changes/{created['id']}/undo", json={}, headers=USER).status_code == 200
    assert not (vault.root / "made.md").exists()

    vault.write("kept.md", "keep me\n")
    vault.delete("kept.md")
    deleted = last_change(aura)
    assert client.post(f"/v1/changes/{deleted['id']}/undo", json={}, headers=USER).status_code == 200
    assert (vault.root / "kept.md").read_text() == "keep me\n"


def test_an_undo_over_a_later_change_asks_first_and_never_overwrites_silently(app):
    client, aura = app
    vault = aura.toolbox.vault
    vault.write("a.md", "one\n")
    vault.write("a.md", "agent\n", overwrite=True)
    changed = last_change(aura)
    (vault.root / "a.md").write_text("the user edited it since\n")

    reply = client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=USER)
    assert reply.status_code == 409 and reply.json()["current"] == "the user edited it since\n"
    assert (vault.root / "a.md").read_text() == "the user edited it since\n"
    stale = client.post(f"/v1/changes/{changed['id']}/undo", json={"confirm_sha256": sha("agent\n")}, headers=USER)
    assert stale.status_code == 409  # confirmed against a state that isn't there

    confirmed = {"confirm_sha256": reply.json()["current_sha256"]}
    assert client.post(f"/v1/changes/{changed['id']}/undo", json=confirmed, headers=USER).status_code == 200
    assert (vault.root / "a.md").read_text() == "one\n"


def test_expired_earlier_content_says_so(app):
    client, aura = app
    vault = aura.toolbox.vault
    vault.write("a.md", "one\n")
    vault.write("a.md", "two\n", overwrite=True)
    changed = last_change(aura)
    vault.changes.path(changed["before_sha256"]).unlink()
    reply = client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=USER)
    assert reply.status_code == 410 and "expired" in reply.json()["error"]
    assert client.post("/v1/changes/c-nothere/undo", json={}, headers=USER).status_code == 404


def test_edit_saves_the_users_own_version_against_what_they_saw(app):
    client, aura = app
    vault = aura.toolbox.vault
    vault.write("a.md", "agent\n")
    changed = last_change(aura)
    body = {"content": "mine\n", "expected_sha256": sha("agent\n")}
    assert client.post(f"/v1/changes/{changed['id']}/edit", json=body, headers=USER).status_code == 200
    assert (vault.root / "a.md").read_text() == "mine\n"
    edit = last_change(aura)
    assert (edit["by"], edit["edits"]) == ("user", changed["id"])
    stale = client.post(f"/v1/changes/{changed['id']}/edit", json=body, headers=USER)  # it's "mine" now
    assert stale.status_code == 409 and (vault.root / "a.md").read_text() == "mine\n"


def test_neo_is_refused_on_undo_and_edit_at_every_level(app):
    client, aura = app
    aura.toolbox.vault.write("a.md", "agent\n")
    changed = last_change(aura)
    assert client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=NEO).status_code == 403
    body = {"content": "x", "expected_sha256": sha("agent\n")}
    assert client.post(f"/v1/changes/{changed['id']}/edit", json=body, headers=NEO).status_code == 403
    assert (aura.toolbox.vault.root / "a.md").read_text() == "agent\n"


def test_undoing_a_change_inside_auras_project_is_a_commit_in_its_history(app):
    client, aura = app
    vault, project = aura.toolbox.vault, aura.settings.project_sandbox_dir
    rel = project.relative_to(vault.root).as_posix() + "/notes.md"
    vault.write(rel, "one\n")
    repo = VaultRepo(project, aura.toolbox.audit)
    repo.ensure()  # its history exists before Neo's first session
    vault.write(rel, "neo's\n", overwrite=True)
    repo.commit("neo: change the notes")  # as his Ship commits it
    changed = last_change(aura)
    assert client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=USER).status_code == 200
    subjects = subprocess.run(["git", "-C", str(project), "log", "--format=%s"], capture_output=True, text=True, check=True).stdout
    assert f"undo {changed['id']}" in subjects


def test_the_changes_view_lists_filters_and_shows_flags_expiry_and_what_followed(app):
    client, aura = app
    vault = aura.toolbox.vault
    with acting_as("aura"):
        vault.write("notes/a.md", "one\n")
        vault.write("notes/a.md", "two\n", overwrite=True)
    with acting_as("trinity"):
        vault.write("other/b.md", "b\n")
    first, second, third = [e for e in aura.toolbox.audit.entries() if e["event"] == "agent_change"]
    assert client.post(f"/v1/changes/{second['id']}/flag", json={"note": "wrong file"}, headers=USER).status_code == 200
    assert client.post(f"/v1/changes/{second['id']}/undo", json={}, headers=USER).status_code == 200

    listed = client.get("/v1/changes", headers=USER).json()["changes"]
    assert [c["id"] for c in listed[1:]] == [third["id"], second["id"], first["id"]]  # newest first, the undo on top
    flagged = next(c for c in listed if c["id"] == second["id"])
    assert flagged["flag"] == "wrong file" and flagged["followed_by"].startswith("undone by")
    assert [c["id"] for c in client.get("/v1/changes?actor=trinity", headers=USER).json()["changes"]] == [third["id"]]
    assert {c["path"] for c in client.get("/v1/changes?path=notes/", headers=USER).json()["changes"]} == {"notes/a.md"}
    vault.changes.path(second["before_sha256"]).unlink()
    gone = next(c for c in client.get("/v1/changes", headers=USER).json()["changes"] if c["id"] == second["id"])
    assert gone["earlier_expired"] is True
    flag = {**USER, "X-Aura-Actor": "neo"}
    assert client.post(f"/v1/changes/{second['id']}/flag", json={"note": "x"}, headers=flag).status_code == 403


def test_undo_after_the_file_was_deleted_waits_for_the_user_to_confirm_it_is_gone(app):
    """Code review, Phase 2: the absence is a state the user confirms, like any other."""
    client, aura = app
    vault = aura.toolbox.vault
    vault.write("notes/b.md", "one\n")
    with acting_as("aura"):
        vault.write("notes/b.md", "agent's\n", overwrite=True)
    changed = last_change(aura)
    (vault.root / "notes/b.md").unlink()  # the user deleted it by hand
    first = client.post(f"/v1/changes/{changed['id']}/undo", json={}, headers=USER)
    assert first.status_code == 409 and first.json()["current_sha256"] == "absent"
    confirmed = client.post(f"/v1/changes/{changed['id']}/undo", json={"confirm_sha256": "absent"}, headers=USER)
    assert confirmed.status_code == 200 and (vault.root / "notes/b.md").read_text() == "one\n"

    with acting_as("aura"):
        vault.write("gone.md", "made\n")
    created = last_change(aura)
    (vault.root / "gone.md").unlink()
    assert "already gone" in client.post(f"/v1/changes/{created['id']}/undo", json={}, headers=USER).json()["output"]


def test_edit_never_replaces_a_binary_file_with_text(app):
    client, aura = app
    vault = aura.toolbox.vault
    with acting_as("aura"):
        vault.write_atomic("img.png", b"\x89PNG\x00\x01")
    changed = last_change(aura)
    shown = client.get(f"/v1/changes/{changed['id']}", headers=USER).json()
    assert shown["current"] is None
    reply = client.post(f"/v1/changes/{changed['id']}/edit", json={"content": "", "expected_sha256": shown["current_sha256"]},
                        headers=USER)
    assert reply.status_code == 400 and (vault.root / "img.png").read_bytes() == b"\x89PNG\x00\x01"


def test_an_undo_commit_takes_a_file_named_star_as_itself(tmp_path):
    """Security review, Phase 2: git reads a path as a pattern unless told otherwise; an Undo of a file
    named '*' commits that file alone, never the project's other pending changes."""
    from aura.audit import AuditLog

    project = tmp_path / "Aura"
    project.mkdir()
    (project / "keep.md").write_text("v1\n")
    repo = VaultRepo(project, AuditLog(tmp_path / "actions.jsonl"))
    assert repo.ensure()
    (project / "keep.md").write_text("pending, not the user's undo\n")
    (project / "*").write_text("undone\n")
    assert repo.commit("user: undo c-1 (Aura/*)", ["*"])
    committed = subprocess.run(["git", "-C", str(project), "show", "--name-only", "--format=", "HEAD"],
                               capture_output=True, text=True, check=True).stdout.split()
    assert committed == ["*"]
