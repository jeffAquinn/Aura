"""One outcome log in the Vault, `Neo_Logs/outcomes.log` (ticket F6 of sop-md-audit.md).

One line per event, `date | symbol | target | reason`, so what keeps going wrong can be counted. The
first user is a check that couldn't run in the sandbox (a tool or module it lacks); microVM runs
follow when S2 is built.

Aura's ruling (2026-12-09): only the server appends. An agent may propose an entry, and it is
written only after the server validated it. A value can't make a second record or a fifth field.
The reader counts; nothing here scores or ranks anything until there is data to learn from.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from aura.audit import AuditLog
from aura.masking import PATTERNS_ONLY, Masker
from aura.tools.vault import OUTCOME_LOG

log = logging.getLogger(__name__)
SYMBOLS = ("sandbox-miss", "microvm-run", "skill-suggested")  # R11: a blueprint's suggested need
MAX_TARGET = 120
MAX_REASON = 200
_UNPRINTABLE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|[\x00-\x1f\x7f]")
_NAMED = re.compile(r"`([^`]+)`")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class Proposal:
    """An entry an agent asks for. It is a request: `OutcomeLog.propose` decides."""

    actor: str
    symbol: str
    target: str
    reason: str


def _clean(value: str, limit: int, masker: Masker) -> str:
    """One field as it is written: masked, on one line, with no delimiter and no control
    character, bounded. A `|` becomes `/`, so the line always has exactly four fields."""
    text = _UNPRINTABLE.sub(" ", masker.mask(str(value))).replace("|", "/")
    return " ".join(text.split())[:limit].strip()


def miss_from(problem: str) -> tuple[str, str] | None:
    """(target, reason) for a check that couldn't run (`container.could_not_run`'s words), or None
    when it ran. The target is the tool or module named, so the same miss counts as one thing."""
    if not problem.strip() or problem.startswith("Aura couldn't copy"):
        return None  # a copy that failed is the host's trouble, not something the sandbox lacks
    named = _NAMED.search(problem)
    return (named.group(1) if named else "check"), "check container: " + problem.replace("`", "")


def _is_date(text: str) -> bool:
    """A real calendar date written YYYY-MM-DD: the shape alone would take 2026-02-30."""
    if not _DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


class OutcomeLog:
    def __init__(self, vault_root: Path, audit: AuditLog, masker: Masker | None = None,
                 today: Callable[[], date] | None = None,
                 wrote: Callable[[str | None, Path, bytes, bytes], None] | None = None):
        # Security T4i-2: called with (holder or None, path, the log's bytes now, its bytes after)
        # before each append, for the lineage records. If it raises, no line is written.
        self.wrote = wrote
        self.root, self.audit, self.masker = vault_root, audit, masker or PATTERNS_ONLY
        self.today = today or (lambda: datetime.now(UTC).date())  # UTC, as the audit log's times are
        self.path = vault_root / OUTCOME_LOG
        self._lock = threading.Lock()

    def record(self, symbol: str, target: str, reason: str, proposed_by: str = "", holder: str | None = None) -> bool:
        """The server's own append: one line, or nothing. True exactly when the line was appended
        (Aura's review, 2026-12-09): an audit row that then can't be written doesn't make a landed
        line a refusal. Never raises: a log that can't be written must not stop the work it describes."""
        try:
            target, reason = _clean(target, MAX_TARGET, self.masker), _clean(reason, MAX_REASON, self.masker)
            if symbol not in SYMBOLS or not target:
                return False
            line = f"{self.today().isoformat()} | {symbol} | {target} | {reason}\n"
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.parent.is_symlink() or self.path.is_symlink():
                    return False  # never written through a link
                descriptor = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
                with os.fdopen(descriptor, "a+b") as handle:
                    added = line.encode("utf-8", errors="replace")
                    if self.wrote is not None:  # `holder`: the session whose event this is, if one
                        handle.seek(0)
                        before = handle.read()
                        self.wrote(holder, self.path, before, before + added)
                    handle.write(added)
        except Exception:  # noqa: BLE001 — whatever went wrong (the clock, the masker, the disk): no line, no raise
            return False
        try:
            self.audit.record("hol_outcome_recorded", symbol=symbol, target=target,
                              actor=_clean(proposed_by, 40, self.masker) or "aura")
        except Exception:  # noqa: BLE001 — the line is in the log, and that is what True reports
            log.warning("the outcome log's line was appended, but its audit row couldn't be written")
        return True

    def recorded(self, symbol: str, target: str, reason_start: str) -> bool:
        """Whether a line with this symbol and target, whose reason starts with `reason_start`, is in
        the log already (R11: a retried confirm is counted once). Read-only; an unreadable log says no."""
        target, start = _clean(target, MAX_TARGET, self.masker), _clean(reason_start, MAX_REASON, self.masker)
        try:
            if self.path.is_symlink() or not self.path.is_file():
                return False
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return False
        return any(len(fields := line.split(" | ")) == 4 and fields[1] == symbol and fields[2] == target
                   and fields[3].startswith(start) for line in lines)

    def propose(self, proposal: Proposal, validate: Callable[[Proposal], bool] | None = None) -> bool:
        """An agent's request for an entry. It is written only when the server's `validate` says the
        event happened; with no validator, or one that fails, nothing is written. `proposal.actor`
        is what the caller says it is: the server code that calls this sets it from the session,
        never from the agent's own words."""
        try:
            valid = validate is not None and validate(proposal) is True
        except Exception:  # noqa: BLE001 — a validator that breaks has validated nothing
            valid = False
        if valid and self.record(proposal.symbol, proposal.target, proposal.reason, proposed_by=proposal.actor):
            return True
        try:
            self.audit.record("hol_outcome_proposal_refused", symbol=_clean(proposal.symbol, 40, self.masker),
                              target=_clean(proposal.target, MAX_TARGET, self.masker),
                              actor=_clean(proposal.actor, 40, self.masker))
        except Exception:  # noqa: BLE001 — a refusal that can't be audited is still a refusal
            log.warning("an outcome proposal was refused, but the refusal couldn't be audited")
        return False


def counts(vault_root: Path) -> dict[tuple[str, str], int]:
    """How often each (symbol, target) was recorded. Lines that aren't records are skipped."""
    path = vault_root / OUTCOME_LOG
    found: Counter[tuple[str, str]] = Counter()
    try:  # a log that can't be read counts nothing (R11 reads it for every blueprint proposal)
        if path.is_symlink() or not path.is_file():
            return {}
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    for line in text.splitlines():
        fields = line.split(" | ")
        if len(fields) == 4 and _is_date(fields[0]) and fields[1] in SYMBOLS and fields[2].strip():
            found[(fields[1], fields[2])] += 1
    return dict(found)
