"""The audit log holds every text it is given to one length (packet 21, Aura's ruling 2).

Each writer cut its own fields, and about ten wrote an error's own words whole (`str(error)`): an exception's
text can quote what it was reading, and nothing bounded it. The log now cuts after it masks, so a credential
across the cut leaves nothing, and says that it cut. A writer's own shorter cut is unchanged.
"""

from __future__ import annotations

import json

from aura.audit import FIELD_LIMIT, AuditLog


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_a_long_text_is_cut_and_says_so(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    long = "e" * (FIELD_LIMIT * 5)
    log.record("probe", reason=long, short="kept as it is", exact="x" * FIELD_LIMIT, count=7,
               nested={"why": [long, "small"], long[:3000]: 1})
    row = rows(tmp_path / "audit.jsonl")[-1]
    assert row["reason"] == "e" * FIELD_LIMIT + f"... ({len(long):,} characters, cut by the audit log)"
    assert row["short"] == "kept as it is" and row["exact"] == "x" * FIELD_LIMIT and row["count"] == 7
    assert row["nested"]["why"][0] == row["reason"] and row["nested"]["why"][1] == "small"
    assert all(len(key) < FIELD_LIMIT + 60 for key in row["nested"])  # a key is text too
    assert len(json.dumps(row)) < FIELD_LIMIT * 5


def test_the_cut_comes_after_the_mask(tmp_path):
    token = "sk-ant-" + "A1b2C3d4E5f6G7h8I9j0"
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("probe", reason="y" * (FIELD_LIMIT - 10) + token + " tail " * 50)
    row = rows(tmp_path / "audit.jsonl")[-1]
    assert "sk-ant" not in str(row) and "A1b2" not in str(row)


def test_the_chain_still_verifies_after_a_cut(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("probe", reason="z" * (FIELD_LIMIT * 2))
    log.record("probe", reason="after")
    assert [row["reason"][-5:] for row in log.entries()[-2:]] == [" log)", "after"]
    assert log.verify()["intact"]


def test_a_value_that_isnt_plain_data_is_masked_and_cut_like_text(tmp_path):
    """Aura on packet 21: the row was written with `default=str`, so an exception or a path became text after
    the mask and the cut had run, and skipped both."""
    from pathlib import Path

    token = "sk-ant-" + "A1b2C3d4E5f6G7h8I9j0"
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("probe", error=ValueError("bad " + token + " " + "w" * (FIELD_LIMIT * 3)), path=Path("/tmp") / token,
               nested={"errors": [OSError("deep " + token)], 3: {"a", "b"}})
    row = rows(tmp_path / "audit.jsonl")[-1]
    assert "sk-ant" not in str(row) and "A1b2" not in str(row)
    assert row["error"].endswith("cut by the audit log)") and len(row["error"]) < FIELD_LIMIT + 60
    assert row["path"].startswith("/tmp/") and row["nested"]["errors"][0].startswith("deep ")
    assert log.verify()["intact"]


def test_the_actor_is_masked_and_cut_too(tmp_path):
    """Code review, packet 21: the actor was taken out of the fields before the mask and the cut."""
    token = "sk-ant-" + "A1b2C3d4E5f6G7h8I9j0"
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("probe", actor="neo " + token + " " + "n " * FIELD_LIMIT)
    row = rows(tmp_path / "audit.jsonl")[-1]
    assert "sk-ant" not in row["actor"] and row["actor"].endswith("cut by the audit log)")
    log.record("probe", actor="neo")
    assert rows(tmp_path / "audit.jsonl")[-1]["actor"] == "neo"


def test_text_that_cant_be_written_is_written_as_a_question_mark_not_lost(tmp_path):
    """Code review, packet 22: a lone surrogate in a field made the write raise, so the row was never written."""
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("probe", app="bad \ud800 text", nested={"k\udfff": ["\ud800"]})
    row = rows(tmp_path / "audit.jsonl")[-1]
    assert row["app"] == "bad ? text" and row["nested"] == {"k?": ["?"]} and log.verify()["intact"]


def test_a_field_named_like_the_rows_own_cant_replace_it(tmp_path):
    """Code review, packet 21: a field named `ts`, as a spread mapping could hold, replaced the row's own time,
    and one named `prev` was lost to the chain's."""
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("probe", ts="1999-01-01T00:00:00+00:00", prev="x", kept=1)
    row = rows(tmp_path / "audit.jsonl")[-1]
    assert row["event"] == "probe" and not row["ts"].startswith("1999") and row["kept"] == 1
    assert row["field_ts"] == "1999-01-01T00:00:00+00:00" and row["field_prev"] == "x" and row["prev"] != "x"
    assert log.verify()["intact"]
    # Aura: nor may a field already named `field_ts` be lost to one named `ts`, whichever comes first.
    log.record("probe", field_ts="mine", ts="theirs")
    log.record("probe", ts="theirs", field_ts="mine")
    for row in rows(tmp_path / "audit.jsonl")[-2:]:
        assert sorted(v for k, v in row.items() if k.startswith("field_")) == ["mine", "theirs"], row
