import json
from pathlib import Path

import pytest

from aura.audit import AuditLog
from aura.intent_store import IntentStore


def record():
    return {
        "resolution": json.loads((Path(__file__).parent / "fixtures/intent/read.json").read_text()),
        "sources": {"target": "Read notes.md so that edits are traceable", "context": ""},
    }


def test_revision_is_immutable_and_replay_is_idempotent(tmp_path):
    store = IntentStore(tmp_path, "local", AuditLog(tmp_path / "audit"))
    first = store.save(record())
    assert store.save(record()) == first
    second = record()
    second["resolution"]["revision"] = 2
    newer = store.save(second, first["digest"])
    assert store.current(newer) == second
    for bad in [first, dict(newer, project="other"), dict(newer, trace="../escape")]:
        with pytest.raises(ValueError):
            store.current(bad)
    (tmp_path / "intent/local" / first["trace"] / "1.json").write_text("{}")
    with pytest.raises(ValueError):
        store.current(newer)


def test_missing_anchor_blocks_recovery(tmp_path, monkeypatch):
    audit = AuditLog(tmp_path / "audit")
    store = IntentStore(tmp_path, "local", audit)
    monkeypatch.setattr(audit, "record", lambda *a, **kw: None)
    with pytest.raises(ValueError):
        store.save(record())
    with pytest.raises(ValueError):
        store.save(record())
