"""T2 content holds. The server gets a reader. Only the separate owner command changes cases."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aura import owner_check, personal_data
from aura.audit import AuditLog, acting_as, asked_by, current_actor
from aura.first_seen import FirstSeen

REFUSAL = "This material is unavailable."
ROW = {"id", "path", "digest", "created", "released"}  # a case in the ledger; "since" as well from decision 6 on
WINDOW_MARGIN_NS = 2_000_000_000  # timestamps on mounts, iCloud and HFS+ aren't precise to the nanosecond
MAX_LEDGER = 4 * 1024 * 1024


def _key(path: Path) -> str:
    # Conservative on case-sensitive volumes too. Do not record names in the case ledger.
    # Resolved, as OwnerCases.flag keys it: a caller whose Vault root goes through a link (/tmp is
    # /private/tmp on macOS) would otherwise miss a path hold (code review, 2026-12-22).
    name = unicodedata.normalize("NFD", str(path.resolve())).casefold()
    return hashlib.sha256(os.fsencode(name)).hexdigest()


@dataclass(frozen=True)
class Policy:
    revision: str
    paths: frozenset[str]
    digests: frozenset[str]
    unavailable: bool = False
    # Set only while the records of file use are uncertain and a hold is active (Aura's decision 6,
    # 2026-12-22): a time in nanoseconds. Any file modified at or after it is withheld too, because it
    # may have been written from held content and no record can show otherwise. 0 withholds every file.
    after: int | None = None
    # The digests the owner's own holds name, when `digests` also holds what was written from held
    # content (None: `digests` is only the owner's). A saved chat asks this apart (T4e): the user may
    # look at their own chat that drew on a held file, but not at a chat whose file they flagged.
    flagged: frozenset[str] | None = None

    def owner_held(self, path: Path, data: bytes) -> bool:
        """Held by the owner's own flag (its path or its bytes), or are the holds unreadable? Not the
        window: that says a file may have come from held content, never that the owner flagged it."""
        if self.unavailable:
            return True
        own = self.digests if self.flagged is None else self.flagged
        return bool(own) and (_key(path) in self.paths or hashlib.sha256(data).hexdigest() in own)

    @property
    def restricted(self) -> bool:
        return self.unavailable or bool(self.digests) or self.after is not None

    def in_window(self, path: Path, handle: Any = None, missing_ok: bool = False) -> bool:
        """Was the file modified at or after `after`? The file that is actually read decides: the open
        handle when there is one, else what `path` leads to through any link. "At or after": a copy made
        in the Finder keeps the original's modification time. A file whose time can't be read is
        withheld, and so is one that isn't there (Aura's reviews 4 and 5: this check never fails open;
        a file written inside the window and then deleted still has earlier bytes in the change
        history). `missing_ok` is for the one question where nothing at the path means nothing to
        withhold: may a new file be written here."""
        if self.after is None:
            return False
        try:
            found = os.fstat(handle.fileno()) if handle is not None else os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            return not missing_ok
        except (OSError, ValueError, AttributeError):
            return True
        return found.st_mtime_ns >= self.after

    def blocks(self, path: Path, data: bytes, missing_ok: bool = False) -> bool:
        return self.unavailable or bool(self.digests and (
            _key(path) in self.paths or hashlib.sha256(data).hexdigest() in self.digests
        )) or self.in_window(path, missing_ok=missing_ok)

    def blocks_long(self, path: Path, prefix: bytes, handle) -> bool:
        """For a file longer than the caller reads: the whole file's digest, from the rest of the same
        open handle, so a prefix that is used never stands in for a file that wasn't checked. Without
        an active hold nothing more is read (code review, 2026-12-22: large files were dropped)."""
        if self.unavailable or self.in_window(path, handle):
            return True
        if not self.digests:
            return False
        if _key(path) in self.paths:
            return True
        digest = hashlib.sha256(prefix)
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
        return digest.hexdigest() in self.digests

    def matches(self, path: Path, digest: str, handle: Any = None, missing_ok: bool = False,
                modified: int | None = None) -> bool:
        """`handle`: the open file whose digest this is (a copy keeps its source's times), so the
        window is judged by the bytes in hand and not by whatever is at `path` now. `modified`: the
        modification time (ns) those bytes had when they were copied, recorded then: a job's copy is
        judged by it, whatever has happened at `path` since (Aura's ruling on T4i-2)."""
        if self.unavailable or digest in self.digests or _key(path) in self.paths:
            return True
        if modified is not None:
            return self.after is not None and modified >= self.after
        return self.in_window(path, handle, missing_ok)


def in_folder(path: Path, folder: Path) -> bool:
    """Is `path` directly inside `folder`? Asked of the folders themselves, not of how the path was
    spelled: on a case-insensitive volume the same file is reached in any letter case, and a check
    that compared the spelling was passed by writing the folder's name differently (code review,
    2026-12-23)."""
    try:
        return os.path.samefile(path.parent, folder)
    except OSError:
        def fold(p: Path) -> str:
            return unicodedata.normalize("NFD", str(p)).casefold()
        return fold(path.parent) == fold(folder)


# Whether the file system carries a file's creation time over a save (below). macOS does. Linux can't
# set one, so there the server keeps its own record of where each file it wrote began (first_seen.py):
# the hold store's, which the server installs for its writers as it does its other stores.
CARRIES_BIRTH = sys.platform == "darwin"
_seen: FirstSeen | None = None


def install(seen: FirstSeen | None) -> None:
    global _seen
    _seen = seen


def line_since(held: os.stat_result, seen: int | None, carries_birth: bool | None = None) -> int:
    """Where a hold's line starts for a file with this stat (decision 6): from when the held content
    could first have been read. Where the file system carries a creation time over a save, that is the
    file's creation or its last change, whichever is earlier (an edit today doesn't hide a summary made
    last month). Where it can't, the server's own record of the file (`seen`, first_seen.py) stands in
    for the creation time, and the line starts at 0 where there is none or the file's last change is
    earlier than it (Aura's rulings on the Windows design, 2026-12-24): a file Aura didn't see from its
    beginning. A later line could only hide more. `carries_birth`: which of the two, for a caller that
    shows the rule of another platform (the PC's proof script); a hold itself never passes it."""
    if CARRIES_BIRTH if carries_birth is None else carries_birth:
        born = getattr(held, "st_birthtime", None)
        return min(held.st_mtime_ns, int(born * 1_000_000_000)) if born else held.st_mtime_ns
    return seen if seen is not None and seen <= held.st_mtime_ns else 0


def keep_birth_time(old: Path | str, new: Path | str, dir_fd: int | None = None) -> None:
    """Before `new` replaces `old` (or with nothing at `old`: before `new` is published there). The
    one step every save by replacing goes through, so it is called for a new file too. It carries
    over where the file began: the creation time here, or the server's own record where the file
    system can't carry one. A save by replacing a file gives it a
    new creation time, and a hold's line (decision 6) starts at the held file's creation, so without
    this an edit today would hide what was made from the file last month. On APFS, setting a file's
    modification time back moves its creation time back with it, and setting it forward again does
    not. Best effort where the first step fails (another file system: the new time stays, a documented
    limit). But never the dangerous half: if the modification time was set back and can't be set to
    now again, this raises OSError and the caller must not publish `new`, which would look older than
    it is and fall before the line (Aura's review 5). `dir_fd`: both names are in that open folder
    (the Moments store writes by folder handle)."""
    if not CARRIES_BIRTH:
        if _seen is not None:
            _seen.follows(old, new, dir_fd)
        return
    births = []
    for follow in (False, True):  # a link and what it leads to: the earlier of the two
        try:
            births.append(getattr(os.stat(old, dir_fd=dir_fd, follow_symlinks=follow), "st_birthtime", None))
        except OSError:
            pass
    born = min((b for b in births if b), default=None)
    if not born:
        return
    try:
        os.utime(new, (born, born), dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return
    os.utime(new, None, dir_fd=dir_fd, follow_symlinks=False)


def fresh_copy(source: Path | str, target: Path | str) -> Path | str:
    """The one way a file is copied into the Vault (and shutil.copytree's `copy_function` there): its
    bytes and mode, the source's creation time, and a modification time of now. Decision 6 needs both
    times. A copy that kept the source's old modification time would sit before a hold's line though
    it arrived after it (Aura's ruling D), and one that arrived with a new creation time would start
    the line too late if it is flagged later: a restored savepoint must not make every file in it
    look born today (code review, 2026-12-23). Raises OSError where keep_birth_time does."""
    shutil.copy(source, target)
    keep_birth_time(source, target)
    return target


EMPTY = Policy("empty", frozenset(), frozenset())
CLOSED = Policy("unavailable", frozenset(), frozenset(), True)


def _plain(path: Path, limit: int) -> bytes:
    with personal_data.open_plain(path) as handle:
        info = os.fstat(handle.fileno())
        if info.st_nlink != 1 or info.st_mode & 0o077 or info.st_uid != os.getuid() or info.st_size > limit:
            raise ValueError(REFUSAL)
        return handle.read(limit + 1)


class HoldStore:
    """Read an atomic, checksummed ledger on use, including after a different process changes it.

    A separate initialization marker detects loss of the ledger. Same-user tampering with
    both files is outside the server boundary. Errors never implicitly clear a hold.
    """

    def __init__(self, data_dir: Path, vault: Path):
        self.root = vault.resolve()
        self.directory = data_dir.resolve() / "security-holds"
        self.marker = self.directory.parent / ".security-holds-initialized"
        self.path = self.directory / "cases.json"
        if self.directory.is_relative_to(self.root) or self.directory.is_relative_to(Path.home() / "Documents"):
            raise ValueError("Security storage must be outside the Vault and Documents.")
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        if not self.marker.exists():
            self._initialize()
        self.seen = FirstSeen(self.directory)
        # Security T4: the lineage records, when the server has them. snapshot() then also blocks what
        # was written from held content, by its bytes, so every check that asks this store sees it.
        self.lineage = None

    def _initialize(self) -> None:
        """First start. The marker is written last, so a missing marker means setup never finished: it
        resumes when the folder holds no ledger or only an empty, valid one (a start stopped between
        the two writes). A ledger with cases and no marker stays CLOSED (code review, 2026-12-22)."""
        if not self.directory.exists():
            self.directory.mkdir(mode=0o700)
        elif self.path.exists():
            try:
                raw = _plain(self.path, MAX_LEDGER)
            except OSError:
                return
            checksum, _, payload = raw.partition(b"\n")
            if checksum != hashlib.sha256(payload).hexdigest().encode() or payload != b"[]":
                return
        if not self.path.exists():
            self._save([])
        fd = os.open(self.marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as mark:
            mark.write(b"1\n")
            mark.flush()
            os.fsync(fd)

    def _load(self) -> tuple[str, list[dict]]:
        info = self.directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid()
                or _plain(self.marker, 2) != b"1\n"):
            raise ValueError(REFUSAL)
        raw = _plain(self.path, MAX_LEDGER)
        checksum, _, payload = raw.partition(b"\n")
        revision = hashlib.sha256(payload).hexdigest()
        if checksum != revision.encode():
            raise ValueError(REFUSAL)
        cases = json.loads(payload)
        if not isinstance(cases, list):
            raise TypeError(REFUSAL)
        for row in cases:
            since = row.get("since", 0) if isinstance(row, dict) else 0
            if (not isinstance(row, dict) or set(row) - {"since"} != ROW
                    or not all(isinstance(row[k], str) and len(row[k]) == 64
                               for k in ("path", "digest"))
                    or not isinstance(row["released"], int)
                    or not isinstance(since, int) or isinstance(since, bool) or since < 0):
                raise ValueError(REFUSAL)
        return revision, cases

    def snapshot(self) -> Policy:
        try:
            revision, rows = self._load()
            active = [row for row in rows if not row["released"]]
            policy = Policy(revision, frozenset(row["path"] for row in active),
                            frozenset(row["digest"] for row in active))
        except (OSError, TypeError, ValueError, RecursionError):
            return CLOSED
        lineage = getattr(self, "lineage", None)
        if lineage is None or not (policy.digests or policy.paths):  # Aura's L3: a hold by path alone counts
            return policy
        found = lineage.affected(policy)
        if found.uncertain:
            # The records can't show which files were written from held content. The whole Vault isn't
            # closed for that (decision 6): files modified since the held content could first have been
            # read are withheld, and older ones stay readable. That line is the held file's creation or
            # its last change, whichever is earlier, stored when it was flagged, or an earlier use of it
            # that the records still show. A hold made before that was stored gives no line (the ledger
            # keeps no readable path to look the file up by), so for it every file is withheld until the
            # user flags the file again or trusts the records.
            times = [row.get("since") for row in active]
            first_use = None
            try:
                first_use = lineage.earliest_use(policy)
            except OSError:  # the records can't even be asked: no line can be trusted
                times = [None]
            if any(time is None for time in times):
                after = 0
            else:
                after = max(0, min([*times, *([first_use] if first_use is not None else [])]) - WINDOW_MARGIN_NS)
            return Policy(f"{policy.revision}+uncertain-{after}", policy.paths, policy.digests, after=after)
        made = found.digests - policy.digests
        if not made:
            return policy
        # A new revision whenever the set of descendants changes: caches keyed by it rebuild.
        mark = hashlib.sha256("".join(sorted(made)).encode()).hexdigest()[:16]
        return Policy(f"{policy.revision}+{mark}", policy.paths, policy.digests | made, flagged=policy.digests)

    def cases(self) -> list[dict] | None:
        """The active cases as they are in the ledger, for the user's own read-only view (Security
        T6: security_case.py): id, path key, content digest, when. None when the holds can't be
        read. Never for a tool or an agent, and nothing here can change a case."""
        try:
            return [dict(row) for row in self._load()[1] if not row["released"]]
        except (OSError, TypeError, ValueError, RecursionError):
            return None

    def _save(self, cases: list[dict]) -> None:
        payload = json.dumps(cases, sort_keys=True).encode()
        raw = hashlib.sha256(payload).hexdigest().encode() + b"\n" + payload
        if len(raw) > MAX_LEDGER:
            raise ValueError("Security storage is full. No change was made.")
        fd, name = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(fd)
            os.replace(name, self.path)
            folder = os.open(self.directory, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        finally:
            Path(name).unlink(missing_ok=True)


class OwnerCases(HoldStore):
    """Local owner command only. Never register this class with a tool, HTTP route or computer bridge.

    The one thing a route may read is on the base class: `HoldStore.cases()`, read-only, for the
    owner's own case card (`GET /v1/security/cases`, refused to Neo; Aura's ruling, 2026-12-23).
    Flagging and releasing stay here, with the owner."""

    @staticmethod
    def _owner() -> None:
        if asked_by() != "user" or current_actor() != "user":
            raise PermissionError(REFUSAL)

    def active(self) -> list[dict]:
        self._owner()
        return [row for row in self._load()[1] if not row["released"]]

    def flag(self, path: Path) -> str:
        self._owner()
        target = path.resolve(strict=True)
        if not target.is_relative_to(self.root) or path.is_symlink():
            raise ValueError(REFUSAL)
        with personal_data.open_plain(target) as source:
            before = os.fstat(source.fileno())
            seen = None if CARRIES_BIRTH else self.seen.first(source.fileno())  # of this very file, while it is open
            digest = hashlib.file_digest(source, "sha256").hexdigest()
            after = target.stat(follow_symlinks=False)
            if (not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
                    or before.st_size != after.st_size):
                raise ValueError(REFUSAL)
        case = uuid.uuid4().hex
        with personal_data.open_plain(self.marker) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rows = self._load()[1]
            since = line_since(before, seen)  # decision 6: from when the held content could first have been read
            for row in rows:
                # The same file, unchanged, flagged before the time was stored: the time goes onto that
                # hold. Nothing is released in between, so the hold never lapses (code review, 2026-12-22).
                if not row["released"] and "since" not in row and row["path"] == _key(target) and row["digest"] == digest:
                    row["since"] = max(0, since)
                    self._save(rows)
                    return row["id"]
            rows.append({"id": case, "path": _key(target), "digest": digest, "created": time.time_ns(), "released": 0,
                         "since": max(0, since)})
            self._save(rows)
        return case

    def release(self, case: str) -> None:
        self._owner()
        with personal_data.open_plain(self.marker) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rows = self._load()[1]
            for row in rows:
                if row["id"] == case and not row["released"]:
                    row["released"] = time.time_ns()
                    self._save(rows)
                    return
            raise ValueError("No such active case.")


def main() -> int:
    """Run only from the owner's terminal, on the machine. Never accept a remote confirmation.

    On the Mac macOS authenticates the owner. Off the Mac the owner's key answers a challenge
    (owner_check: the Windows design, section 7): the key is one Windows Hello protects, held by the
    Windows app, and its public half is enrolled here with `enrol`. With no key enrolled every
    action is refused."""
    import argparse

    from aura.config import Settings

    parser = argparse.ArgumentParser(description="Manage local Aura holds without changing the original files.")
    action = parser.add_subparsers(dest="action", required=True)
    action.add_parser("list")
    action.add_parser("flag").add_argument("file", type=Path, help="Vault-relative file")
    action.add_parser("release").add_argument("case", type=lambda text: uuid.UUID(text).hex)
    # Security T4: after the records of file use were lost or damaged, every answer is "scope uncertain"
    # while a hold is active. This is the user's recorded decision to take them as complete again.
    action.add_parser("trust-records")
    # Off the Mac: enrol the owner's key, from the line the Windows app shows. Never a route.
    action.add_parser("enrol")
    # Off the Mac: a code that can enrol a new key when the enrolled one is lost, and its use.
    action.add_parser("recovery-code")
    action.add_parser("recover")
    args = parser.parse_args()
    key_actions = ("enrol", "recovery-code", "recover")
    if not sys.stdin.isatty() or not sys.stdout.isatty() or asked_by() != "user" or current_actor() != "aura":
        return 1
    helper = Path(__file__).resolve().parents[2] / "scripts/security-holds.swift"
    try:
        if sys.platform != "darwin":
            settings = Settings.from_env()
            if problem := settings.places_problem():  # the same disks the server asks for, before anything is read
                print(f"aura.holds: {problem}", file=sys.stderr)
                return 1
            if args.action in key_actions:  # about the owner's key itself: each asks its own questions
                about_key = {"enrol": owner_check.enrol, "recovery-code": owner_check.recovery_code, "recover": owner_check.recover}
                with acting_as("user"):
                    return 0 if about_key[args.action](settings.data_dir, record=AuditLog(settings.audit_log).record) else 1
            if not owner_check.confirm(settings.data_dir, args.action, args.case if args.action == "release" else "-"):
                return 1
        else:
            if args.action in key_actions:
                print("On the Mac, macOS asks who you are: there is no key to enrol.", file=sys.stderr)
                return 1
            if subprocess.run(["/usr/bin/swift", str(helper), args.action], timeout=120, check=False).returncode:
                return 1
            settings = Settings.from_env()
        store = OwnerCases(settings.data_dir, settings.vault_dir)
        with acting_as("user"):
            # The audit entry names the case only: no path or digest leaves the private ledger (T2).
            if args.action == "flag":
                case = store.flag(store.root / args.file)
                AuditLog(settings.audit_log).record("vault_hold_flagged", case=case, by="user")
                print("Hold ID", case)
                from aura.lineage import (
                    Lineage,  # here, not at the top: lineage imports this module
                )

                # Which records of file use this hold was made against (Aura's L1): a database that was
                # lost or restored from an older backup is then known to be missing records.
                try:
                    anchored = Lineage(settings.data_dir, settings.vault_dir).write_anchor()
                except (OSError, sqlite3.Error, ValueError):
                    anchored = False
                    marker = settings.data_dir.resolve() / ".lineage-uncertain"
                    if not marker.exists():  # without an anchor nothing could show missing records later
                        marker.write_text(f"{time.time_ns()} the hold's anchor couldn't be written\n")
                if not anchored:
                    print("The hold is in place. Aura's records of file use could not be confirmed, so their "
                          "scope is uncertain until you run: python -m aura.holds trust-records")
            elif args.action == "trust-records":
                from aura.lineage import Lineage

                cleared = Lineage(settings.data_dir, settings.vault_dir).clear_uncertain()
                AuditLog(settings.audit_log).record("vault_hold_records_trusted", cleared=cleared, by="user")
                print("The records of file use are taken as complete from now on." if cleared else "Nothing was uncertain.")
            elif args.action == "list":
                for row in store.active():
                    print(row["id"], row["digest"], row["created"])
            else:
                store.release(args.case)
                AuditLog(settings.audit_log).record("vault_hold_released", case=args.case, by="user")
                print("Released one case. Stopped work has not resumed.")
        return 0
    except (OSError, subprocess.TimeoutExpired, TypeError, ValueError, RecursionError):
        print("Unable to confirm the operation. Check the private hold list.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
