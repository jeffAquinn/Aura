"""Files dropped into ChatView and read where they are (T2, 2026-12-13).

The user chose, per drop, to let Aura read a file outside the Vault where it is: a read-only grant
for that exact file, for the rest of the conversation. Nothing else outside the Vault opens up.
"""

from __future__ import annotations

import json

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
