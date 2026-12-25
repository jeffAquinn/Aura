"""Where each file Aura wrote began, for a file system that can't carry that over a save: decision 6
off the Mac.

A hold's line starts where the held content could first have been read. On the Mac that is the file's
creation time: APFS lets `holds.keep_birth_time` carry it over each save by replacing, so the newest
copy of a note still says when the note began. Linux keeps a creation time too (ext4, read with
`statx`), but nothing can set it. Every save by replacing makes a file born now, and without this
record an edit today would hide what was made from the note last month (the Windows design, phase W0:
the server runs in WSL2).

What it holds: for a file Aura itself made, when that was; and for a file that replaced or copied
one, the time of the file it continues. A file is named by its inode and its creation time together.
That pair goes with the file through a rename and stays the same over a restart. A later file that
is given the same inode number was born at another moment, so it is not named. (Linux stamps creation
times a few milliseconds apart, so a file made in the very instant a recorded one was freed could
match its row. The time it would get is no later than that instant, which is its own creation: what
the Mac would say of it, or earlier.)

What it answers: that time, for a file it names. For any other file it answers None, and the hold's
line then starts at 0, the cautious side (Aura's rulings on the Windows design, 2026-12-24): a file
that arrived by an import, a restore or an editor that saves by replacing, or an old note moved onto
a path Aura once wrote. The record never says more than Aura saw.

Limits, recorded for the tickets that follow (Aura's review, 2026-12-24). A file made in place, with
no temporary file, never passes the step that records (the seeds, the logs that are appended to):
it is unknown, and its line starts at 0. The row of a file that a save replaced is not removed, so
the record grows by a row for every save. And the key can't travel to another machine: an export has
to carry the times by path, and the restore that sets them again is a writer of its own.

Nothing here can open anything. A record that can't be written leaves a file unknown, and one that
can't be read answers None. It lives in the security storage beside the hold ledger, outside the
Vault, and no tool or route writes it. On the Mac it isn't used at all."""

from __future__ import annotations

import ctypes
import os
import sqlite3
import struct
import time
from contextlib import closing
from pathlib import Path

NAME = "first-seen.db"
SCHEMA = "CREATE TABLE IF NOT EXISTS seen (file TEXT PRIMARY KEY, first INTEGER NOT NULL) WITHOUT ROWID"
WAIT_SECONDS = 2
# statx(2): the one call that gives a creation time on Linux (os.stat has none before Python 3.15).
AT_FDCWD, AT_SYMLINK_NOFOLLOW, AT_EMPTY_PATH, STATX_BTIME = -100, 0x100, 0x1000, 0x800
STATX_SIZE, STATX_BTIME_AT = 256, 80  # struct statx: stx_mask first, stx_btime (seconds, nanoseconds) at 80


def born_ns(target: int | str | Path, dir_fd: int | None = None) -> int | None:
    """When the file system says the file was created, in nanoseconds, or None where it doesn't say.
    `target` is an open file, or a name (in the folder `dir_fd`, if given); a link is not followed."""
    try:
        if isinstance(target, int):
            info = os.fstat(target)
        else:
            info = os.stat(target, dir_fd=dir_fd, follow_symlinks=False)
        born = getattr(info, "st_birthtime", None)  # macOS
        if born is not None:
            return int(born * 1_000_000_000) or None
        call = ctypes.CDLL(None, use_errno=True).statx
        call.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_char_p]
        found = ctypes.create_string_buffer(STATX_SIZE)
        if isinstance(target, int):
            failed = call(target, b"", AT_EMPTY_PATH, STATX_BTIME, found)
        else:
            failed = call(AT_FDCWD if dir_fd is None else dir_fd, os.fsencode(target), AT_SYMLINK_NOFOLLOW, STATX_BTIME, found)
        if failed or not struct.unpack_from("=I", found, 0)[0] & STATX_BTIME:
            return None
        seconds, nanoseconds = struct.unpack_from("=qI", found, STATX_BTIME_AT)
        return seconds * 1_000_000_000 + nanoseconds or None
    except (OSError, AttributeError, ValueError):
        return None


def _missing(name: str | Path, dir_fd: int | None) -> bool:
    """Nothing is there. An error that leaves it unsure counts as something there."""
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def _file(target: int | str | Path, dir_fd: int | None = None) -> tuple[str, int] | None:
    """The file itself, as the record names it, and its last change. None for no file there, or one
    whose creation time the file system doesn't give."""
    try:
        info = os.fstat(target) if isinstance(target, int) else os.stat(target, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return None
    born = born_ns(target, dir_fd)
    return (f"{info.st_ino}:{born}", info.st_mtime_ns) if born else None


class FirstSeen:
    def __init__(self, directory: Path):
        self.path = directory / NAME

    def _open(self) -> sqlite3.Connection:
        # Its own file, readable by the owner only, as the ledger beside it is.
        os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
        db = sqlite3.connect(self.path, isolation_level=None, timeout=WAIT_SECONDS)
        db.execute(SCHEMA)
        return db

    def follows(self, old: str | Path, new: str | Path, dir_fd: int | None = None) -> None:
        """The file `new`, which Aura has just written, is about to replace the one at `old`, or is a
        copy of it. With nothing at `old`, `new` begins here: at its last change or now, whichever is
        earlier. Otherwise it began when the file at `old` did, where the record says and that file
        hasn't been set back to before it, and is left unknown where it doesn't: what Aura saves over
        a file it never saw begin was made from that file."""
        after = _file(new, dir_fd)
        if after is None:
            return
        try:
            with closing(self._open()) as db:
                before = _file(old, dir_fd)
                if before is not None:
                    # The same rule a hold applies (OwnerCases.flag): a file whose last change is earlier
                    # than its record was set back or restored in place, so Aura didn't see where its
                    # content began, and what replaces it is as unknown as it is (code review, 2026-12-24).
                    row = db.execute("SELECT first FROM seen WHERE file = ?", (before[0],)).fetchone()
                    first = row[0] if row and row[0] <= before[1] else None
                else:
                    first = min(time.time_ns(), after[1]) if _missing(old, dir_fd) else None
                if first is None:
                    db.execute("DELETE FROM seen WHERE file = ?", (after[0],))
                else:
                    db.execute("INSERT INTO seen (file, first) VALUES (?, ?) ON CONFLICT(file) DO UPDATE SET first = excluded.first",
                               (after[0], first))
        except (OSError, sqlite3.Error):
            pass

    def first(self, target: int | str | Path) -> int | None:
        """When the file began, in nanoseconds, or None where the record doesn't name it or can't be
        read. `target` is an open file or a path."""
        file = _file(target)
        if file is None:
            return None
        try:
            with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=WAIT_SECONDS)) as db:
                row = db.execute("SELECT first FROM seen WHERE file = ?", (file[0],)).fetchone()
        except (OSError, sqlite3.Error):
            return None
        return row[0] if row and isinstance(row[0], int) and row[0] > 0 else None
