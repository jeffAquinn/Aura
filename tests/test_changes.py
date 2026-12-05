"""The change store (Trust Ledger B1, T5; retention approved by Aura 2026-12-04): every agent write to
the Vault first keeps the file's earlier content, content-addressed in data_dir/changes/ (0600), and
records `agent_change`. Spec: Aura_Vault/Aura/docs/specs/neo-protocol-trust-ledger-design.md."""

import hashlib
import os
import stat
import time

import pytest

from aura.audit import AuditLog, acting_as
from aura.changes import ChangeStore
from aura.developer import vault_tasks as vt
from aura.tools.vault import Vault

DAY = 86400


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def setup(tmp_path, **limits):
    audit = AuditLog(tmp_path / "actions.jsonl")
    root = tmp_path / "vault"
    root.mkdir()
    vault = Vault(root, audit)
    vault.changes = ChangeStore(tmp_path / "data" / "changes", audit, **limits)
    return vault, audit


def changes(audit, event="agent_change"):
    return [e for e in audit.entries() if e["event"] == event]


def test_content_is_kept_once_by_its_hash_and_only_the_user_can_read_it(tmp_path):
    store = ChangeStore(tmp_path / "changes", AuditLog(tmp_path / "a.jsonl"))
    digest = store.keep(b"earlier\n")
    assert digest == sha(b"earlier\n") and store.keep(b"earlier\n") == digest
    blob = store.path(digest)
    assert blob.read_bytes() == b"earlier\n" and store.content(digest) == b"earlier\n"
    assert stat.S_IMODE(blob.stat().st_mode) == 0o600 and stat.S_IMODE(store.root.stat().st_mode) == 0o700


def test_auras_writes_and_deletes_keep_the_earlier_content_and_say_who_acted(tmp_path):
    vault, audit = setup(tmp_path)
    vault.write("notes/a.md", "one\n")
    vault.write("notes/a.md", "one\ntwo\n", overwrite=True)
    with acting_as("trinity"):
        vault.delete("notes/a.md")
    created, changed, deleted = changes(audit)
    assert (created["kind"], created["before_sha256"], created["after_sha256"]) == ("created", None, sha(b"one\n"))
    assert changed["kind"] == "changed" and changed["lines_before"] == 1 and changed["lines_after"] == 2
    assert vault.changes.content(changed["before_sha256"]) == b"one\n"
    assert deleted["kind"] == "deleted" and deleted["actor"] == "trinity" and deleted["after_sha256"] is None
    assert vault.changes.content(deleted["before_sha256"]) == b"one\ntwo\n"
    assert created["path"] == "notes/a.md" and len({created["id"], changed["id"], deleted["id"]}) == 3


def test_neos_applied_changes_are_his_with_who_approved_them(tmp_path):
    vault, audit = setup(tmp_path)
    (vault.root / "a.md").write_text("v1\n")
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    (work / "a.md").write_text("v2\n")
    found = vt.collect(vault, copy, work)
    vt.apply(vault, copy, work, found, [True], actor="neo", by="user", session="h-1", tickets=["T1"])
    [change] = changes(audit)
    assert (change["actor"], change["by"], change["session"], change["tickets"]) == ("neo", "user", "h-1", ["T1"])
    assert vault.changes.content(change["before_sha256"]) == b"v1\n"


def test_content_older_than_90_days_or_past_2_gb_expires_oldest_first(tmp_path):
    store = ChangeStore(tmp_path / "changes", AuditLog(tmp_path / "a.jsonl"), max_bytes=9)
    old, middle, new = store.keep(b"old!"), store.keep(b"middle"), store.keep(b"new!")
    now = time.time()
    os.utime(store.path(old), (now - 91 * DAY, now - 91 * DAY))
    os.utime(store.path(middle), (now - 5 * DAY, now - 5 * DAY))
    assert store.sweep(now) == [old, middle]  # 91 days; then 9 bytes needs the next oldest gone
    assert store.content(old) is None and store.content(new) == b"new!"
    expired = changes(store.audit, "agent_change_expired")
    assert [e["sha256"] for e in expired] == [old, middle] and expired[0]["why"] == "90 days"


def test_the_integrity_check_finds_kept_content_that_was_changed(tmp_path):
    from aura.integrity import check

    vault, audit = setup(tmp_path)
    vault.write("a.md", "one\n")
    vault.write("a.md", "two\n", overwrite=True)
    report = check(audit, None, [], vault.changes)
    assert report["intact"] and report["changes"] == {"kept": 1, "broken": []}
    vault.changes.path(sha(b"one\n")).write_bytes(b"not one\n")
    report = check(audit, None, [], vault.changes)
    assert not report["intact"] and report["changes"]["broken"][0]["sha256"] == sha(b"one\n")


def test_a_write_whose_earlier_content_cant_be_kept_changes_nothing(tmp_path, monkeypatch):
    """Code review, Phase 2: the earlier content is kept before the file is replaced or deleted."""
    audit = AuditLog(tmp_path / "actions.jsonl")
    vault = Vault(tmp_path / "vault", audit)
    vault.root.mkdir()
    vault.changes = ChangeStore(tmp_path / "changes", audit)
    vault.write("a.md", "one")

    def full(data):
        raise OSError("disk full")

    monkeypatch.setattr(vault.changes, "keep", full)
    with pytest.raises(OSError):
        vault.write("a.md", "two", overwrite=True)
    with pytest.raises(OSError):
        vault.delete("a.md")
    assert (vault.root / "a.md").read_text() == "one"
