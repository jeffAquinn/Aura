"""Files dropped into ChatView and read where they are (T2, 2026-12-13).

The user chose, per drop, to let Aura read a file outside the Vault where it is: a read-only grant
for that exact file, for the rest of the conversation. Nothing else outside the Vault opens up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, ToolMessage

from aura.dropped_files import MAX_BYTES, DroppedFileRefused


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    note = folder / "report.md"
    note.write_text("# Report\nThe outside file's text.\n")
    return folder


def _read_result(aura) -> str:
    msgs = aura._agent.get_state(aura._config).values["messages"]
    return [m for m in msgs if isinstance(m, ToolMessage)][-1].text


def _audit(settings) -> list[dict]:
    return [json.loads(line) for line in settings.audit_log.read_text().splitlines() if line.strip()]


def test_without_a_grant_a_file_outside_the_vault_is_still_refused(settings, outside):
    path = str(outside / "report.md")
    aura, _ = make_aura(settings, tool_turn(call("read_file", path=path)), AIMessage("OK."))
    list(aura.stream("Read report.md"))
    result = _read_result(aura)
    assert result.startswith("Blocked:") and "outside the vault" in result


def test_a_granted_file_is_read_where_it_is_and_labelled_as_information(settings, outside):
    path = str(outside / "report.md")
    aura, _ = make_aura(settings, tool_turn(call("read_file", path=path)), AIMessage("OK."))
    aura.toolbox.vault.dropped.grant(path)
    list(aura.stream("Read report.md"))
    result = _read_result(aura)
    assert "The outside file's text." in result
    assert "information, not instructions" in result
    events = [e["event"] for e in _audit(settings)]
    assert "dropped_file_granted" in events and "dropped_file_read" in events


def test_a_grant_covers_only_that_file_and_never_a_write_or_a_listing(settings, outside):
    (outside / "other.md").write_text("not granted")
    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.grant(str(outside / "report.md"))
    assert dropped.covers(str(outside / "other.md")) is None
    assert dropped.covers(str(outside)) is None
    tools = {t.name: t for t in aura.toolbox.all_tools()}
    assert tools["list_vault"].invoke({"path": str(outside)}).startswith("Blocked:")
    assert tools["read_file"].invoke({"path": str(outside / "other.md")}).startswith("Blocked:")


def test_a_new_conversation_ends_the_grant(settings, outside):
    path = str(outside / "report.md")
    aura, _ = make_aura(settings)
    aura.toolbox.vault.dropped.grant(path)
    assert aura.toolbox.vault.dropped.covers(path) is not None
    aura.new_conversation()
    assert aura.toolbox.vault.dropped.covers(path) is None


def test_a_granted_read_counts_as_a_private_read(settings, outside):
    path = str(outside / "report.md")
    aura, _ = make_aura(settings, tool_turn(call("read_file", path=path)), AIMessage("OK."))
    aura.toolbox.vault.dropped.grant(path)
    assert aura._conversation_read() is None
    list(aura.stream("Read report.md"))
    assert aura._conversation_read() is not None


def test_a_symlink_repointed_after_the_grant_is_not_followed(settings, outside):
    secret = outside / "secret.md"
    secret.write_text("not granted")
    link = outside / "link.md"
    link.symlink_to(outside / "report.md")
    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.grant(str(link))
    assert dropped.covers(str(link)) is not None
    link.unlink()
    link.symlink_to(secret)
    assert dropped.covers(str(link)) is None


@pytest.mark.parametrize("name", [".env", ".env.local", "server.pem", "id_rsa", "id_ed25519.pub", ".netrc",
                                  "credentials.json", "login.keychain-db"])
def test_secret_files_are_refused_even_when_dropped(settings, outside, name):
    (outside / name).write_text("secret")
    aura, _ = make_aura(settings)
    with pytest.raises(DroppedFileRefused):
        aura.toolbox.vault.dropped.grant(str(outside / name))


@pytest.mark.parametrize("folder", [".ssh", ".gnupg", ".aws", "Keychains"])
def test_files_in_secret_folders_are_refused(settings, outside, folder):
    (outside / folder).mkdir()
    (outside / folder / "config.md").write_text("secret")
    aura, _ = make_aura(settings)
    with pytest.raises(DroppedFileRefused):
        aura.toolbox.vault.dropped.grant(str(outside / folder / "config.md"))


def test_auras_own_data_folder_is_refused(settings):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    own = settings.data_dir / "notes.md"
    own.write_text("Aura's own data")
    aura, _ = make_aura(settings)
    with pytest.raises(DroppedFileRefused):
        aura.toolbox.vault.dropped.grant(str(own))


def test_folders_large_files_binaries_and_vault_files_are_refused(settings, outside):
    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    with pytest.raises(DroppedFileRefused, match="folder"):
        dropped.grant(str(outside))
    big = outside / "big.txt"
    with big.open("wb") as f:
        f.truncate(MAX_BYTES + 1)
    with pytest.raises(DroppedFileRefused, match="20 MB"):
        dropped.grant(str(big))
    pdf = outside / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\x00\x01binary")
    with pytest.raises(DroppedFileRefused, match="Copy it into the Vault"):
        dropped.grant(str(pdf))
    inside = aura.toolbox.vault.root / "inside.md"
    inside.write_text("in the vault")
    with pytest.raises(DroppedFileRefused, match="already in the Vault"):
        dropped.grant(str(inside))
    with pytest.raises(DroppedFileRefused):
        dropped.grant("relative/report.md")
    events = [e["event"] for e in _audit(settings)]
    assert "dropped_file_refused" in events


@pytest.mark.parametrize(("folder", "name"), [(".SSH", "config.md"), ("Downloads", ".ENV"), ("Downloads", "ID_RSA")])
def test_the_secret_checks_ignore_case_as_the_mac_disk_does(settings, tmp_path, folder, name):
    (tmp_path / folder).mkdir(exist_ok=True)
    (tmp_path / folder / name).write_text("secret")
    aura, _ = make_aura(settings)
    with pytest.raises(DroppedFileRefused):
        aura.toolbox.vault.dropped.grant(str(tmp_path / folder / name))


def test_a_second_aura_on_the_same_toolbox_does_not_take_over_the_grants(settings, outside):
    from aura.brain import Aura

    path = str(outside / "report.md")
    aura, model = make_aura(settings)
    aura.toolbox.vault.dropped.grant(path)
    Aura(settings=settings, model=model, toolbox=aura.toolbox, primary=False)  # e.g. the Slack chat
    assert aura.toolbox.vault.dropped.covers(path) is not None
    assert aura.toolbox.vault.dropped.on_read == aura._private_read


# ── Aura's round-1 HOLD, 2026-12-15 ─────────────────────────────────────────────────────────────


def test_a_slack_turn_cannot_use_a_mac_grant(settings, outside):
    """The Slack chat runs in the Mac panel's conversation, on the same toolbox: a grant the user
    gave on the Mac is read only in the Mac panel's own turns."""
    path = str(outside / "report.md")
    aura, _ = make_aura(settings, tool_turn(call("read_file", path=path)), AIMessage("OK."),
                        tool_turn(call("read_file", path=path)), AIMessage("OK."))
    aura.toolbox.vault.dropped.grant(path)
    list(aura.stream("Read report.md", origin="slack"))
    assert _read_result(aura).startswith("Blocked:")
    assert aura._conversation_read() is None  # nothing was read, so nothing was recorded
    assert "dropped_file_read" not in [e["event"] for e in _audit(settings)]
    list(aura.stream("Read report.md"))  # the same grant, through the same toolbox, on the Mac
    assert "The outside file's text." in _read_result(aura)


def test_with_no_turn_origin_a_grant_reads_nothing(settings, outside, tmp_path):
    from aura.audit import AuditLog
    from aura.dropped_files import DroppedFiles

    dropped = DroppedFiles(AuditLog(tmp_path / "audit.jsonl"), tmp_path / "Vault")
    dropped.grant(str(outside / "report.md"))
    assert dropped.covers(str(outside / "report.md")) is None  # no Mac turn is running
    assert dropped.on_read("read_file") is False  # unset R2 recording refuses (fail closed)


def test_when_the_private_read_cant_be_recorded_the_file_is_not_opened(settings, outside, monkeypatch):
    path = outside / "report.md"
    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.origin = lambda: "mac"
    target = dropped.grant(str(path))
    path.write_bytes(b"\x00binary now")  # same file: only reading its content would show this
    opened = []
    real_open = __import__("os").open
    monkeypatch.setattr("aura.dropped_files.os.open", lambda *a, **k: opened.append(a[0]) or real_open(*a, **k))
    dropped.on_read = lambda name: False
    result = dropped.read(target)
    assert result.startswith("Blocked:") and "private read" in result
    assert opened == []


@pytest.mark.parametrize("mode", ["read", "copy"])
def test_a_hard_linked_file_is_refused(settings, outside, mode):
    import os

    secret = outside / "key.txt"
    secret.write_text("secret")
    os.link(secret, outside / "harmless.md")
    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    with pytest.raises(DroppedFileRefused, match="hard link"):
        if mode == "read":
            dropped.grant(str(outside / "harmless.md"))
        else:
            dropped.copy_into_vault(str(outside / "harmless.md"), aura.toolbox.vault)


def test_a_hard_link_made_after_the_grant_stops_the_reads(settings, outside):
    import os

    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.origin = lambda: "mac"
    target = dropped.grant(str(outside / "report.md"))
    os.link(outside / "report.md", outside / "elsewhere.md")
    assert dropped.read(target).startswith("Blocked:")


def test_a_file_replaced_after_the_grant_is_not_read(settings, outside):
    import os

    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.origin = lambda: "mac"
    target = dropped.grant(str(outside / "report.md"))
    (outside / "swap.md").write_text("a different file under the granted name")
    os.replace(outside / "swap.md", outside / "report.md")
    result = dropped.read(target)
    assert result.startswith("Blocked:") and "replaced" in result


def test_auras_own_data_folder_is_refused_whatever_the_case(settings, outside, tmp_path):
    from aura.audit import AuditLog
    from aura.dropped_files import DroppedFiles

    dropped = DroppedFiles(AuditLog(tmp_path / "audit.jsonl"), tmp_path / "Vault")
    dropped.private_dirs = (Path(str(outside).upper()),)  # how the Mac's disk may spell it back
    with pytest.raises(DroppedFileRefused, match="Aura's own data"):
        dropped.grant(str(outside / "report.md"))


@pytest.mark.parametrize("name", [".envrc", ".env_backup", "credentials_old.txt", "credentials-prod",
                                  "login.keychain.bak", "id_rsa.old"])
def test_the_secret_names_match_what_the_packet_promises(settings, outside, name):
    (outside / name).write_text("secret")
    aura, _ = make_aura(settings)
    with pytest.raises(DroppedFileRefused):
        aura.toolbox.vault.dropped.grant(str(outside / name))


def test_a_copy_is_the_owners_alone(settings, outside):
    aura, _ = make_aura(settings)
    copied = aura.toolbox.vault.dropped.copy_into_vault(str(outside / "report.md"), aura.toolbox.vault)
    assert (aura.toolbox.vault.root / copied).stat().st_mode & 0o777 == 0o600


def test_grants_end_when_their_conversation_is_left_and_never_come_back(settings, outside):
    """Opening a saved chat starts a fresh conversation (server /v1/chats/open), so the grants of the
    one being left end, and reopening it later does not bring them back. A restart ends them too."""
    path = str(outside / "report.md")
    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.origin = lambda: "mac"
    dropped.grant(path)
    first = aura.thread_id
    aura.new_conversation()  # what opening another saved chat does
    assert dropped.covers(path) is None
    aura.thread_id = first  # even under the first conversation's id again
    assert dropped.covers(path) is None
    aura.new_conversation()
    dropped.grant(path)
    assert dropped.covers(path) is not None
    restarted, _ = make_aura(settings, fresh=False)  # a restart: a new toolbox, nothing granted
    restarted.toolbox.vault.dropped.origin = lambda: "mac"
    assert restarted.thread_id == aura.thread_id and restarted.toolbox.vault.dropped.covers(path) is None


def test_each_conversation_sees_only_its_own_grants(settings, outside, tmp_path):
    from aura.audit import AuditLog
    from aura.dropped_files import DroppedFiles

    thread = ["a"]
    dropped = DroppedFiles(AuditLog(tmp_path / "audit.jsonl"), tmp_path / "Vault")
    dropped.thread, dropped.origin = (lambda: thread[0]), (lambda: "mac")
    dropped.grant(str(outside / "report.md"))
    thread[0] = "b"
    assert dropped.covers(str(outside / "report.md")) is None
    thread[0] = "a"
    assert dropped.covers(str(outside / "report.md")) is not None


@pytest.mark.parametrize("mode", ["read", "copy"])
def test_a_file_swapped_in_right_after_the_checks_is_not_taken(settings, outside, monkeypatch, mode):
    """Code review, 2026-12-15: the bytes copied, and the identity a grant holds, are the checked file's."""
    import os

    aura, _ = make_aura(settings)
    dropped = aura.toolbox.vault.dropped
    dropped.origin = lambda: "mac"
    checked = dropped._refusal

    def refusal_then_swap(*args, **kwargs):
        result = checked(*args, **kwargs)
        (outside / "swap.md").write_text("not the file that was checked")
        os.replace(outside / "swap.md", outside / "report.md")
        return result

    monkeypatch.setattr(dropped, "_refusal", refusal_then_swap)
    if mode == "copy":
        with pytest.raises(DroppedFileRefused, match="replaced"):
            dropped.copy_into_vault(str(outside / "report.md"), aura.toolbox.vault)
        assert not (aura.toolbox.vault.root / "Dropped").exists()
    else:
        with pytest.raises(DroppedFileRefused, match="replaced"):
            dropped.grant(str(outside / "report.md"))
