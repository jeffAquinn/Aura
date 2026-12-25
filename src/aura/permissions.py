"""Permissions (Sprint 7, phase 1; permissions-design.md revision 2, with Aura's rulings of 2026-12-24).

The user's own setting for each of Aura's capabilities: Off (the tool isn't loaded), Ask (a card before
each call) or Allowed. The Capability Registry gives every row its floor and its default, and the
defaults are today's behaviour. This store keeps only the user's differences from them.

- Tighten-only. A row with a floor can never be Allowed, so nothing can be set looser than it is
  today. `find_capabilities` is how the others are found and can't be turned off. A skill's row is
  read-only here: a skill is enabled, disabled and audited in the Workshop.
- Only the user changes it, through the app's routes. No tool reads or writes this store, and it is
  in Aura's data folder, not in the Vault, so no approved file write can change it.
- A failure never loosens. A file that can't be read is put aside and the newest readable version in
  the history is used. With none, every row without a floor is Ask until the user sets it again. A
  marker in the state store tells a store that was lost from a new install.
- Under an active security hold a change that tightens the current setting is applied and one that
  loosens it is refused, Reset included, until the hold is released.
- Every change is audited, and each replaced file is kept in a history of KEEP versions.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aura.audit import AuditLog
from aura.capabilities import FAMILIES, FAMILY_SUMMARY, Capability
from aura.capabilities import families as listed_families
from aura.developer.computer import read_json_nofollow

log = logging.getLogger(__name__)
ALLOWED, ASK, OFF = "allowed", "ask", "off"
SETTINGS = (OFF, ASK, ALLOWED)  # as the screen shows them
TIGHTNESS = {ALLOWED: 0, ASK: 1, OFF: 2}  # a higher number is tighter
FIXED = frozenset({"find_capabilities"})  # not a permission: the way the other rows are found
FILE, HISTORY, MARKER = "permissions.json", "permissions-history", "permissions_store"
KEEP = 50  # replaced versions kept
KEEP_ASIDE = 5  # unreadable files put aside for the user to look at
LATER = re.compile(r"[a-z][a-z0-9]{0,15}__[a-z][a-z0-9_]{0,60}")  # the name of a tool that arrives at run time: <connection>__<tool>
MAX_WAITING = 200  # settings kept for rows that aren't there now
# What a plan's file check says while Aura's code may not read files (path_checks._file).
NOT_CHECKED = "not checked (read_file is Off or Ask in Settings, Permissions)"
MAX_FILE = 200_000  # bytes of a settings file read
REASONS = {
    "ask": "It writes, sends, creates, deletes or runs something, so it always asks first.",
    "egress": "It sends your words off this Mac, so each use always asks first.",
    "fixed": "It is how Aura finds her other capabilities, so it stays on.",
    "skill": "A skill is enabled, disabled and audited in the Workshop.",
}
HELD = "A security hold is active. A setting can be tightened now, and loosened again once the hold is released."


@dataclass(frozen=True)
class Seen:
    """The settings as one reading found them (PermissionStore.snapshot)."""

    version: str
    off: frozenset[str]
    asking: frozenset[str]


class Refused(Exception):
    """A change the store won't make. `status` is the route's answer: 404 for a capability the Registry
    doesn't hold, 422 for a setting that isn't one, 409 for one this row may not have now."""

    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status


def choices(row: Capability) -> tuple[str, ...]:
    """The settings the user may give this row, as the screen orders them."""
    if row.owner == "skill" or row.name in FIXED:
        return (row.default,)
    return SETTINGS if row.floor == "none" else (OFF, ASK)


def locked(row: Capability) -> str:
    """Why this row has fewer than three choices, in words for the screen; "" when it has all three."""
    if row.owner == "skill":
        return REASONS["skill"]
    if row.name in FIXED:
        return REASONS["fixed"]
    return REASONS.get(row.floor, "")


class PermissionStore:
    """`rows()` gives the Registry's rows now (the core rows and each installed skill's). `state` is the
    state store (`get_meta`/`set_meta`) for the marker. `held()` says whether a security hold is active;
    a question that fails counts as yes."""

    def __init__(self, data_dir: Path, audit: AuditLog, rows: Callable[[], dict[str, Capability]], state: Any = None,
                 held: Callable[[], bool] = lambda: False, connected: Callable[[], Iterable[str]] | None = None):
        self.path, self.history = Path(data_dir) / FILE, Path(data_dir) / HISTORY
        self.connected = connected  # the names of the connection tools loaded now; None: the page lists every row
        self.audit, self.rows, self.state, self._held = audit, rows, state, held
        self._lock = threading.RLock()
        self._changes: dict[str, str] | None = None  # the user's differences from the defaults; None: not read yet
        self._unreadable = False  # no readable version at all: every row without a floor is Ask
        self._restored = False  # the file couldn't be read and the last saved version in the history is in use
        self._seen: tuple[int, int, int] | None = None  # the file as it was when read: another process may change it

    # ── reading ──────────────────────────────────────────────────────────────────────────────

    def held(self) -> bool:
        try:
            return bool(self._held())
        except Exception:  # noqa: BLE001 - a hold that can't be asked is a hold
            return True

    def _existed(self) -> bool:
        try:
            return self.state is not None and bool(self.state.get_meta(MARKER))
        except Exception:  # noqa: BLE001 - if the marker can't be read, don't take a lost store for a new install
            return True

    def _versions(self) -> list[Path]:
        """The history's files, the newest first."""
        try:
            return sorted((p for p in self.history.iterdir() if p.name.endswith(".json")), reverse=True)
        except OSError:
            return []

    def _valid(self, found: Any, where: str) -> dict[str, str] | None:
        """A file's settings with everything this Registry doesn't allow left out (and audited); None
        when it isn't a settings file at all."""
        if not isinstance(found, dict) or not isinstance(found.get("settings"), dict):
            return None
        rows, kept, ignored, waiting = self.rows(), {}, [], 0
        for name, setting in found["settings"].items():
            row = rows.get(name) if isinstance(name, str) else None
            if row is not None and isinstance(setting, str) and setting in choices(row):
                if setting != row.default:
                    kept[name] = setting
            elif (row is None and isinstance(name, str) and LATER.fullmatch(name) and setting in (OFF, ASK)
                  and waiting < MAX_WAITING):
                # Not a row now: a tool that arrives at run time and isn't loaded at this moment (its
                # connection is paused or not gathered yet). Kept, applied when its row is there, and never
                # dropped: forgetting an Off would loosen it. Only a tightening is kept this way.
                kept[name] = setting
                waiting += 1
            else:  # a setting this row may not have, or nothing that could be a row: never applied
                ignored.append(str(name)[:60])
        if ignored:
            self.audit.record("permission_ignored", where=where, capabilities=sorted(ignored)[:20])
        return kept

    def _stat(self) -> tuple[int, int, int] | None:
        try:
            found = os.lstat(self.path)
        except OSError:
            return None
        return found.st_mtime_ns, found.st_size, found.st_ino

    def _load(self) -> dict[str, str]:
        """The user's differences, read when first asked for and again whenever the file has changed
        (the app's server and a terminal session each have a store on the same folder). Never looser
        than what was last saved: every saved version is also in the history, so the newest one
        there is what the file said."""
        now = self._stat()
        if self._changes is not None and now == self._seen:
            return self._changes
        self._changes, self._unreadable, self._restored = None, False, False
        found = read_json_nofollow(self.path, MAX_FILE)
        if found is None and not self._versions() and not self._existed():
            self._changes, self._seen = {}, self._stat()  # a new install: the defaults
            return self._changes
        changes = self._valid(found, FILE) if found is not None else None
        if changes is None:
            why = "missing" if found is None else "not a settings file"
            if found is not None:  # put aside for the user to look at, not deleted (the newest KEEP_ASIDE are kept)
                aside = self.path.with_name(f"{FILE}.unreadable-{_stamp()}")
                try:
                    os.replace(self.path, aside)
                except OSError:
                    log.warning("the unreadable permissions file couldn't be put aside")
                try:  # the newest few are enough to look at (Aura's review); one that stays is no reason to stop
                    for older in sorted(self.path.parent.glob(f"{FILE}.unreadable-*"), reverse=True)[KEEP_ASIDE:]:
                        older.unlink(missing_ok=True)
                except OSError:
                    log.warning("an older unreadable permissions file couldn't be removed")
            for version in self._versions():
                changes = self._valid(read_json_nofollow(version, MAX_FILE), f"{HISTORY}/{version.name}")
                if changes is not None:
                    self._restored = True
                    self.audit.record("permissions_unreadable", why=why, used=version.name)
                    break
            else:
                self._unreadable = True
                changes = {}
                self.audit.record("permissions_unreadable", why=why, used="")
        self._changes, self._seen = changes, self._stat()
        return self._changes

    def _setting(self, row: Capability, changes: dict[str, str]) -> str:
        allowed = choices(row)
        if len(allowed) == 1:
            return allowed[0]
        if row.name in changes and changes[row.name] in allowed:
            return changes[row.name]
        return ASK if self._unreadable and row.default == ALLOWED else row.default

    def effective(self) -> dict[str, str]:
        """Every row's setting now."""
        with self._lock:
            changes = self._load()
            return {name: self._setting(row, changes) for name, row in self.rows().items()}

    def setting(self, name: str) -> str:
        return self.effective().get(name, ASK)

    def snapshot(self) -> Seen:
        """What Aura's agent is built from, from one reading: the tools left out, the rows that ask by the
        user's setting, and the version. Taken once per rebuild and passed through (Aura's review,
        2026-12-24): three readings could straddle another process's change, and give an agent with the
        older cards under the newer version, which is then never rebuilt."""
        with self._lock:
            changes, rows = self._load(), self.rows()
            settings = {name: self._setting(row, changes) for name, row in rows.items()}
        text = json.dumps(sorted((name, setting) for name, setting in settings.items() if setting != ALLOWED))
        return Seen(version=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
                    off=frozenset(name for name, setting in settings.items() if setting == OFF),
                    asking=frozenset(name for name, setting in settings.items()
                                     if setting == ASK and rows[name].floor == "none"))

    def off(self) -> frozenset[str]:
        """The tools that aren't loaded."""
        return self.snapshot().off

    def asking(self) -> frozenset[str]:
        """The rows with no floor that the user set to Ask (or that an unreadable store made so): each
        call waits for one plain card."""
        return self.snapshot().asking

    def version(self) -> str:
        """Changes whenever a setting does: part of what Aura's agent is built from."""
        return self.snapshot().version

    def _shown(self, rows: dict[str, Capability]) -> list[Capability]:
        """The rows the screen lists. A connection's rows only while its tools are loaded (design section 4):
        an account that isn't connected has nothing to set, and is set up on the Connections page. A
        setting made while it was connected is kept. If what is connected can't be asked, every row shows."""
        if self.connected is None:
            return list(rows.values())
        try:
            loaded = set(self.connected())
        except Exception:  # a page with a row too many, never a row that can't be reached
            log.warning("what is connected couldn't be asked: the page lists every row", exc_info=True)
            return list(rows.values())
        return [row for row in rows.values() if row.owner != "connection" or row.name in loaded]

    def view(self) -> dict[str, Any]:
        """What the screen shows: the families in the Registry's order, each row with its setting."""
        with self._lock:
            changes, shown = self._load(), self._shown(self.rows())
            families = []
            for family in listed_families(shown):
                members = [row for row in shown if row.family == family]
                # the words Capabilities.md uses for a family (capabilities.render)
                families.append({"family": family, "summary": FAMILY_SUMMARY.get(family, "Aura's own tools"), "rows": [
                    {"capability": row.name, "setting": self._setting(row, changes), "default": row.default,
                     "choices": list(choices(row)), "floor": row.floor, "locked": locked(row), "owner": row.owner}
                    for row in members]})
            state = "unreadable" if self._unreadable else "restored" if self._restored else "ok"
            return {"state": state, "held": self.held(), "families": families,
                    "note": "Changes apply from Aura's next turn."}

    # ── changing ─────────────────────────────────────────────────────────────────────────────

    def _base(self, rows: dict[str, Capability]) -> dict[str, str]:
        """The differences a change starts from. When no version could be read, the rows the failure
        made Ask are written down as Ask, so each stays so until the user sets it again."""
        changes = dict(self._load())
        if self._unreadable:
            changes = {**{name: ASK for name, row in rows.items() if row.default == ALLOWED and len(choices(row)) > 1},
                       **changes}
        return changes

    def _set(self, rows: dict[str, Capability], changes: dict[str, str],
             wanted: Iterable[tuple[str, str]]) -> list[dict[str, str]]:
        """Check every (capability, setting) and put it into `changes`. Raises Refused before the caller
        saves anything. Returns what changes, each as capability, old and new."""
        held, done = None, []
        for name, setting in wanted:
            row = rows.get(name) if isinstance(name, str) else None
            if row is None:
                raise Refused(404, f"There is no capability named {str(name)[:60]}.")
            if not isinstance(setting, str) or setting not in SETTINGS:
                raise Refused(422, "A setting is one of off, ask and allowed.")
            if setting not in choices(row):
                raise Refused(409, locked(row) or f"{name} can't be set to {setting}.")
            old = self._setting(row, changes)
            if TIGHTNESS[setting] < TIGHTNESS[old]:  # looser than it is now
                held = self.held() if held is None else held
                if held:
                    raise Refused(409, HELD)
            if setting != old:
                done.append({"capability": name, "old": old, "new": setting})
            if setting == row.default:
                changes.pop(name, None)
            else:
                changes[name] = setting
        return done

    def _apply(self, rows: dict[str, Capability], changes: dict[str, str],
               wanted: Iterable[tuple[str, str]]) -> list[dict[str, str]]:
        """Check, audit, then save: all of `wanted` or none of it. The audit lines come first, so a change
        is never in force without them; if the save then fails, that is audited too and nothing changed."""
        done = self._set(rows, changes, wanted)
        if done:
            for item in done:
                self.audit.record("permission_changed", **item)
            try:
                self._save(changes)
            except Exception as error:
                try:
                    self.audit.record("permission_not_saved", capabilities=[item["capability"] for item in done],
                                      error=type(error).__name__)
                except Exception:  # noqa: BLE001 - the failure the caller hears of is the save's
                    log.warning("a permission change wasn't saved (%s) and that couldn't be audited", type(error).__name__)
                raise
        return done

    def change(self, wanted: Iterable[tuple[str, str]]) -> list[dict[str, str]]:
        """Apply every (capability, setting) or none. Returns what changed. Raises Refused."""
        with self._lock:
            rows = self.rows()
            return self._apply(rows, self._base(rows), wanted)

    def reset(self, family: str | None = None) -> list[dict[str, str]]:
        """Back to the defaults, for one family or for everything. A reset only ever loosens, so under a
        hold it is refused when it would change anything. Returns what changed. Raises Refused."""
        with self._lock:
            if family is not None and family not in FAMILIES:
                raise Refused(404, "There is no such family.")
            rows = self.rows()
            changes = self._base(rows)
            done = self._apply(rows, changes, [(name, row.default) for name, row in rows.items()
                                               if (family is None or row.family == family)
                                               and self._setting(row, changes) != row.default])
            if done:
                self.audit.record("permissions_reset", family=family or "", rows=len(done))
            return done

    def _save(self, changes: dict[str, str]) -> None:
        """Write the settings whole, with a copy in the history. The copy goes first and the file last:
        the newest version in the history is then always what the file says, so falling back to it
        can never undo the last change (security review, 2026-12-24). If the file can't be written the
        copy is taken out again. The marker is set once a store really exists."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.history.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": 1, "changed": datetime.now(UTC).isoformat(timespec="seconds"),
                           "settings": dict(sorted(changes.items()))}, indent=2) + "\n"
        kept = self.history / f"{_stamp()}-{uuid.uuid4().hex[:8]}.json"
        temporary = self.path.with_name(f".{FILE}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(text, encoding="utf-8")
            os.chmod(temporary, 0o600)  # the user's alone, as Aura's other stores in the data folder are
            shutil.copyfile(temporary, kept)
            os.chmod(kept, 0o600)
            try:
                os.replace(temporary, self.path)
            except BaseException:
                kept.unlink(missing_ok=True)
                raise
        finally:
            temporary.unlink(missing_ok=True)
        for old in self._versions()[KEEP:]:
            old.unlink(missing_ok=True)
        self._changes, self._unreadable, self._restored, self._seen = changes, False, False, self._stat()
        if self.state is not None:
            try:
                self.state.set_meta(MARKER, "1")
            except Exception:  # noqa: BLE001 - the file and its history are there: they say a store exists
                log.warning("the permissions marker couldn't be saved")


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
