"""The full evidence of each audit, kept in one small compressed file (the user, 2026-12-16; ticket T1c).

The audit log keeps a short line: the content's digest, the test and suite counts, and the hash of this
file. The file holds the whole report as the Audit Card showed it, masked like the log. It records what
was decided and takes part in no decision: if it can't be written, the audit goes on and its log entry
says so, and scripts/skill-provenance.py then refuses to vouch for the skill.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
from contextlib import suppress
from pathlib import Path
from typing import Any

from aura.governor import AuditReport, Finding
from aura.personal_data import open_plain
from aura.skills import content_digest

FOLDER = "audit-evidence"  # beside the audit log
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
MAX_BYTES = 16 * 1024 * 1024  # unpacked: far over any report, so a damaged file can't fill memory


def digest(folder: Path) -> tuple[str, bool, str]:
    """The staged content's digest, whether it can only be this content's, and why it is empty when it is."""
    return content_digest(folder)


def summary(report: AuditReport, digest: str) -> dict[str, Any]:
    """The log entry's counts. `suite_exit` is None when the suite never ran, which no count would show."""
    passed = sum(t["status"] == "passed" for t in report.tests)
    return {"digest": digest, "version": report.version, "tests_passed": passed, "tests_failed": len(report.tests) - passed,
            "suite_passed": report.suite.get("passed", 0), "suite_failed": report.suite.get("failed", 0),
            "suite_exit": report.suite.get("exit_code")}


def contradicts(entry: dict[str, Any], record: dict[str, Any]) -> list[str]:
    """What the kept evidence and its log entry disagree on, by name. The verdict and the counts are worked
    out again from the report's own findings and tests, by the rule that decided the audit, so neither is
    taken from a stored flag. ValueError when the report can't be read as one."""
    try:
        kept = record["report"]
        report = AuditReport(skill=kept["skill"], version=kept["version"], tests=kept["tests"], suite=kept["suite"],
                             findings=[Finding(check=f["check"], severity=f["severity"], message=f["message"])  # recorded, not raised
                                       for f in kept["findings"]])
        found = summary(report, entry.get("digest") or "") | {
            "task": entry.get("task"), "digest_exact": entry.get("digest_exact"), "digest_first": entry.get("digest_first"),
            "blocked": report.blocked, "risk": report.risk}
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f"its report can't be read: {type(error).__name__}") from error
    wrong = {key for key, value in found.items() if entry.get(key) != value}
    wrong |= {key for key, value in found.items() if (kept if key in ("blocked", "risk") else record).get(key) != value}
    return sorted(wrong | ({"skill"} if report.skill != entry.get("skill") else set()))


def _opened(folder: Path) -> int:
    """The evidence folder itself, held open: a link in its place, now or a moment later, could lead into the Vault."""
    return os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def write(folder: Path, name: str, record: dict[str, Any]) -> dict[str, str]:
    """Write one audit's evidence, compressed, readable only by the user. Its name and hash, for the log."""
    if not _NAME.fullmatch(name):
        raise ValueError("an evidence file's name is one plain word")
    data = gzip.compress(json.dumps(record, sort_keys=True, default=str).encode("utf-8"), mtime=0)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    file = f"{name}.json.gz"
    part = f".{file}.part"
    place = _opened(folder)
    try:
        with suppress(FileNotFoundError):
            os.unlink(part, dir_fd=place)
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=place), "wb") as out:
            out.write(data)
        os.link(part, file, src_dir_fd=place, dst_dir_fd=place)  # whole or not at all, and never over another audit's
    finally:
        with suppress(FileNotFoundError):
            os.unlink(part, dir_fd=place)
        os.close(place)
    return {"evidence": file, "evidence_sha256": hashlib.sha256(data).hexdigest()}


def read(folder: Path, entry: dict[str, Any]) -> dict[str, Any]:
    """The evidence a log entry names. ValueError or OSError unless it is the file that was written."""
    file, wanted = entry.get("evidence"), entry.get("evidence_sha256")
    if not isinstance(file, str) or not file or Path(file).name != file or not isinstance(wanted, str):
        raise ValueError("the audit recorded no evidence file")
    os.close(_opened(folder))  # OSError for a link
    with open_plain(folder / file) as packed:
        data = packed.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != wanted:
        raise ValueError("the evidence file isn't the one the audit wrote")
    with gzip.open(io.BytesIO(data)) as unpacked:
        text = unpacked.read(MAX_BYTES + 1)
    if len(text) > MAX_BYTES:
        raise ValueError("the evidence file is too large")
    record = json.loads(text)
    if isinstance(record, dict):
        return record
    raise ValueError("the evidence file holds no report")
