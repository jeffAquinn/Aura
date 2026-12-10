"""The outcome log (ticket F6 of sop-md-audit.md), with Aura's conditions of 2026-12-09: only the
server appends; an agent may propose; one clean line per event; the reader counts and never scores."""

from datetime import date

import pytest

from aura import outcomes
from aura.audit import AuditLog
from aura.outcomes import OutcomeLog, Proposal
from aura.tools.vault import OUTCOME_LOG, Vault, VaultError

DAY = date(2026, 12, 9)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    return Vault(root, AuditLog(tmp_path / "audit.jsonl"))


def _log(vault):
    return OutcomeLog(vault.root, vault.audit, today=lambda: DAY)


def _lines(vault):
    path = vault.root / OUTCOME_LOG
    return path.read_text().splitlines() if path.exists() else []


def test_the_server_appends_one_line_per_event_in_the_agreed_form(vault):
    log = _log(vault)
    assert log.record("sandbox-miss", "pytest", "check container: isn't installed where checks run")
    assert log.record("microvm-run", "aura-s1", "completed, exit 0")
    assert _lines(vault) == ["2026-12-09 | sandbox-miss | pytest | check container: isn't installed where checks run",
                             "2026-12-09 | microvm-run | aura-s1 | completed, exit 0"]


def test_newlines_and_delimiters_in_a_value_cannot_make_extra_records_or_fields(vault):
    log = _log(vault)
    log.record("sandbox-miss", "py|test\n2026-12-09 | microvm-run | forged | line", "a\r\nb | c\x00\x1b[31m" + "x" * 500)
    (line,) = _lines(vault)
    assert line.count("|") == 3 and len(line.split(" | ")) == 4
    assert "\x00" not in line and "\x1b" not in line and len(line) < 400
    assert outcomes.counts(vault.root) == {("sandbox-miss", "py/test 2026-12-09 / microvm-run / forged / line"): 1}


def test_an_unknown_symbol_or_an_empty_target_is_refused(vault):
    log = _log(vault)
    assert not log.record("praise", "neo", "did well")
    assert not log.record("sandbox-miss", "  \n ", "no name")
    assert _lines(vault) == []


def test_an_agents_proposal_adds_a_line_only_after_the_server_validated_it(vault):
    log = _log(vault)
    proposal = Proposal("neo", "sandbox-miss", "jq", "the turn printed: jq: not found")
    assert not log.propose(proposal)  # nothing validated it
    assert not log.propose(proposal, validate=lambda p: False)
    assert not log.propose(proposal, validate=lambda p: 1 / 0)  # a validator that breaks validates nothing
    assert _lines(vault) == []
    assert log.propose(proposal, validate=lambda p: p.target == "jq")
    assert _lines(vault) == ["2026-12-09 | sandbox-miss | jq | the turn printed: jq: not found"]
    events = [e["event"] for e in vault.audit.entries()]
    assert events.count("hol_outcome_proposal_refused") == 3 and events.count("hol_outcome_recorded") == 1


def test_an_agents_own_write_append_or_delete_leaves_the_log_unchanged(vault):
    """Through the Vault's tools, the only way an agent writes a Vault file."""
    log = _log(vault)
    log.record("sandbox-miss", "pytest", "check container")
    before = (vault.root / OUTCOME_LOG).read_bytes()
    for attempt in (lambda: vault.write(OUTCOME_LOG, "2026-12-09 | sandbox-miss | forged | x\n", overwrite=True),
                    lambda: vault.write_atomic(OUTCOME_LOG, before.decode() + "forged\n", overwrite=True),
                    lambda: vault.delete(OUTCOME_LOG),
                    lambda: vault.writable(OUTCOME_LOG.upper())):  # the volume ignores case
        with pytest.raises(VaultError, match="only Aura's server writes"):
            attempt()
    assert (vault.root / OUTCOME_LOG).read_bytes() == before
    assert "pytest" in vault.read(OUTCOME_LOG)  # reading it stays open


def test_the_log_is_not_written_through_a_link(vault, tmp_path):
    outside = tmp_path / "outside.log"
    outside.write_text("mine\n")
    (vault.root / "Neo_Logs").mkdir()
    (vault.root / OUTCOME_LOG).symlink_to(outside)
    assert not _log(vault).record("sandbox-miss", "pytest", "check container")
    assert outside.read_text() == "mine\n"


def test_the_reader_returns_counts_and_nothing_else(vault):
    log = _log(vault)
    for _ in range(3):
        log.record("sandbox-miss", "pytest", "check container")
    log.record("sandbox-miss", "jq", "check container")
    with (vault.root / OUTCOME_LOG).open("a") as handle:
        handle.write("not a record\n2026-12-09 | praise | neo | unknown symbol\n\n")
    found = outcomes.counts(vault.root)
    assert found == {("sandbox-miss", "pytest"): 3, ("sandbox-miss", "jq"): 1}
    assert all(type(value) is int for value in found.values())
    assert outcomes.counts(vault.root / "nowhere") == {}
    assert not [name for name in dir(outcomes) if "score" in name.lower() or "rank" in name.lower()]


def test_a_check_that_cannot_run_is_one_sandbox_miss():
    assert outcomes.miss_from("`pytest` isn't installed where checks run") == (
        "pytest", "check container: pytest isn't installed where checks run")
    assert outcomes.miss_from("Python has no `pytest` where checks run") == (
        "pytest", "check container: Python has no pytest where checks run")
    assert outcomes.miss_from("its command couldn't be started (exit status 127)") == (
        "check", "check container: its command couldn't be started (exit status 127)")
    assert outcomes.miss_from("") is None
    assert outcomes.miss_from("Aura couldn't copy the workspace into the check's container") is None  # not a gap


def test_recording_never_raises_and_the_date_is_utc(vault):
    """Code review, 2026-12-09: the audit row was outside the guard, and the date was local."""
    from datetime import UTC, datetime

    class Broken:
        def record(self, *args, **kwargs):
            raise OSError("disk full")

    log = OutcomeLog(vault.root, Broken())
    # Aura's review: the line landed, so the answer is True even though the audit row couldn't be written
    assert log.record("sandbox-miss", "pytest", "check container") is True
    assert log.propose(Proposal("neo", "sandbox-miss", "jq", "x"), validate=lambda p: True) is True
    assert log.propose(Proposal("neo", "sandbox-miss", "yq", "x")) is False  # unvalidated: refused, no raise
    assert len(_lines(vault)) == 2 and _lines(vault)[0].startswith(datetime.now(UTC).date().isoformat())

    # Aura's second review: any exception, not only OSError and ValueError
    class Worse:
        def record(self, *args, **kwargs):
            raise RuntimeError("audit lock poisoned")

    def no_clock():
        raise RuntimeError("no clock")

    after_append = OutcomeLog(vault.root, Worse())
    assert after_append.record("sandbox-miss", "rg", "check container") is True  # it landed
    assert after_append.propose(Proposal("neo", "sandbox-miss", "fd", "x"), validate=lambda p: True) is True
    assert after_append.propose(Proposal("neo", "sandbox-miss", "bat", "x")) is False
    before_append = OutcomeLog(vault.root, vault.audit, today=no_clock)
    assert before_append.record("sandbox-miss", "never", "x") is False
    assert len(_lines(vault)) == 4 and not any("never" in line for line in _lines(vault))


def test_the_reader_skips_a_row_whose_date_is_not_a_date(vault):
    """Aura's review, 2026-12-09: any first field was accepted, an empty one included."""
    (vault.root / "Neo_Logs").mkdir()
    (vault.root / OUTCOME_LOG).write_text(" | sandbox-miss | a | x\nyesterday | sandbox-miss | b | x\n"
                                          "2026-12-09T10:00 | sandbox-miss | c | x\n2026-12-09 | sandbox-miss |   | x\n"
                                          "2026-02-30 | sandbox-miss | d | x\n2026-13-01 | sandbox-miss | e | x\n"
                                          "2026-12-09 | sandbox-miss | real | x\n")
    assert outcomes.counts(vault.root) == {("sandbox-miss", "real"): 1}
