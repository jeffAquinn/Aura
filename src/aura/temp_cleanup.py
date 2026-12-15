"""Old, unused entries in /private/tmp (disk-cleanup.md, the user, 2026-12-15).

The disk menu offers to clear three kinds, and the test suite's own sweep uses the first:

- **tests**: `aura-pytest-*` folders a stopped or killed run left. Removed only when the lock file
  beside the folder exists and no run holds it, and nothing in the folder changed for 30 minutes.
  This is the sweep `tests/conftest.py` runs before every test run (moved here unchanged).
- **scratch**: other entries whose name starts with "aura" (any case): scratch data folders, logs and
  replays from earlier runs, and `aura-pytest-*` folders with no lock file. Removed only when nothing
  in them changed for 24 hours.
- **claude**: Claude Code's per-session folders under `claude-<uid>` (`s/<id>`, and `<project>/<session>`),
  with the same 24-hour rule, and only while no Claude Code is running: an open session can sit idle
  for a day while holding nothing open in its folder (code review, 2026-12-15). Its shared folders
  (`bundled-skills`, `bash-edit-diff`) are never listed.

Nothing is listed that a running process has open, names on its command line or in its environment,
or that a running container mounts; nor anything another user owns. If what is in use can't be read,
nothing is listed. "Changed" is the later of a file's modified and changed times: `tar` or `touch`
can set the first back, never the second. `remove` reads what is in use afresh and checks every item
again just before removing it, keeping anything that changed or became busy since it was listed. Links
are removed, never followed, and an item is removed only through a path with no link in it.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import stat
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

TMP = Path("/private/tmp")
ALIASES = {"/private/tmp": "/tmp"}  # the same folder under another name, as command lines may use it
STALE_AFTER_S = 30 * 60  # a left-behind test folder must also have been quiet this long
OLD_AFTER_S = 24 * 3600  # other scratch must have been untouched this long (the user, 2026-12-15)
CLAUDE_SHARED = {"bundled-skills", "bash-edit-diff"}
READ_TIMEOUT = 60
_now = time.time  # the clock the age rules read (tests move it on)


@dataclass(frozen=True)
class Item:
    path: Path
    bytes: int
    kind: str  # "tests", "scratch" or "claude"


def _docker_mounts(run) -> list[str] | None:
    """The host folders running containers mount: [] when Docker isn't installed or isn't running
    (then no container runs), None when it answered but couldn't be read."""
    docker = shutil.which("docker") or next((d for d in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker")
                                             if os.path.isfile(d)), None)
    if docker is None:
        return []
    try:
        ids = run([docker, "ps", "-q"], capture_output=True, text=True, timeout=20, check=False)
        if ids.returncode != 0:
            return []  # the daemon isn't running: no container is
        if not ids.stdout.split():
            return []
        seen = run([docker, "inspect", "-f", "{{range .Mounts}}{{.Source}}\n{{end}}", *ids.stdout.split()],
                   capture_output=True, text=True, timeout=READ_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if seen.returncode != 0:
        return None
    return [line.strip() for line in seen.stdout.splitlines() if line.strip().startswith("/")]


@dataclass
class InUse:
    """What running processes use: the paths they have open (or a container mounts), and their
    command lines with their environments."""

    open_paths: list[str]
    commands: list[str]

    @classmethod
    def read(cls, run=subprocess.run) -> InUse | None:
        """Read now; None if any reading fails (then nothing may be removed)."""
        try:
            files = run(["/usr/sbin/lsof", "-n", "-P", "-w", "-Fn"], capture_output=True, text=True,
                        timeout=READ_TIMEOUT, check=False)
            # -E adds each process's environment, so AURA_DATA_DIR=/private/tmp/aura-x counts as in use
            procs = run(["/bin/ps", "-axwwE", "-o", "command="], capture_output=True, text=True,
                        timeout=READ_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        if procs.returncode != 0 or not files.stdout:  # lsof exits 1 when some process can't be read
            return None
        mounts = _docker_mounts(run)
        if mounts is None:
            return None
        return cls(open_paths=[line[1:] for line in files.stdout.splitlines() if line.startswith("n/")] + mounts,
                   commands=procs.stdout.splitlines())

    @property
    def claude_running(self) -> bool:
        """Whether a Claude Code process runs (its command is `claude`)."""
        return any(os.path.basename(c.split(" ", 1)[0]) == "claude" for c in self.commands if c)

    def touches(self, path: Path) -> bool:
        forms = [str(path)]
        for prefix, alias in ALIASES.items():
            if forms[0] == prefix or forms[0].startswith(prefix + "/"):
                forms.append(alias + forms[0][len(prefix):])
        for form in forms:
            if any(p == form or p.startswith(form + "/") for p in self.open_paths):
                return True
            named = re.compile(re.escape(form) + r"(?![\w.-])")
            if any(named.search(c) for c in self.commands):
                return True
        return False


# --- the test runs' lock files (moved from tests/conftest.py, unchanged) ---

def lock_path(folder: Path) -> Path:
    """The lock file beside a run's folder; the run holds it for as long as it goes on."""
    return folder.with_name(folder.name + ".lock")


def _is_file_at(fd: int, path: Path) -> bool:
    """Whether `path` still names the file `fd` has open (another run may have replaced it)."""
    try:
        here, held = os.stat(path, follow_symlinks=False), os.fstat(fd)
    except OSError:
        return False
    return (here.st_dev, here.st_ino) == (held.st_dev, held.st_ino)


def hold_run_lock(folder: Path, wait_s: float = 120.0) -> int | None:
    """Mark this run's folder as in use: the lock goes when the process ends, however it ends. A sweep
    holds a lock only while it checks or removes that folder, so this waits for it; if the lock is
    still held after `wait_s`, another live run uses this folder and None is returned. None too if
    the lock file can't be made at all."""
    lock, deadline = lock_path(folder), time.monotonic() + wait_s
    while True:
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        except OSError:
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)
            continue
        if _is_file_at(fd, lock):
            return fd
        os.close(fd)  # a sweep removed that lock file while we waited: make a new one


def newest_change(path: Path) -> float:
    """The latest change anywhere under `path` (its own, for a file or link). Anything that changes
    under the walk (an entry gone, a stat that fails) counts as a change now, since something is
    still at work there."""
    newest, pending = path.lstat().st_mtime, [path] if path.is_dir() and not path.is_symlink() else []
    while pending:
        try:
            with os.scandir(pending.pop()) as found:
                for item in found:
                    newest = max(newest, item.stat(follow_symlinks=False).st_mtime)
                    if item.is_dir(follow_symlinks=False):
                        pending.append(Path(item.path))
        except OSError:
            return time.time()
    return newest


_newest_change = newest_change  # the name the sweep has always used


def sweep_stale_basetemps(tmp: Path = TMP, now: float | None = None, quiet_s: float = STALE_AFTER_S,
                          only: set[Path] | None = None) -> list[Path]:
    """Remove the folders stopped or killed runs left behind; they never reach pytest_sessionfinish
    (the user, 2026-12-13: eight such folders held 106 GB). Only a folder whose lock file exists, is
    held by nobody and could be opened is removed, and only once nothing in it has changed for
    `quiet_s` (a server a killed test started may still be writing). A folder without a lock file,
    or whose lock another run holds or another user owns, is kept. A folder to remove is renamed to
    `<name>.trash-<id>` under its lock and deleted after every lock is released, so a run waiting for
    that lock never waits on a long removal; a `.trash-` folder an interrupted sweep left is removed
    too. A lock file left without its folder goes as well. `only` limits the sweep to those folders
    (the disk menu removes what it listed, nothing more)."""
    now = time.time() if now is None else now
    removed: list[Path] = []
    trashed = ([p for p in tmp.glob("aura-pytest-*.trash-*") if p.is_dir() and not p.is_symlink()]
               if only is None else [])
    for path in sorted(tmp.glob("aura-pytest-*")):
        if ".trash-" in path.name:
            continue  # set aside by a sweep: removed below, never used again
        if only is not None and path not in only:
            continue
        is_lock = path.name.endswith(".lock")
        if is_lock and path.with_name(path.name[: -len(".lock")]).exists():
            continue  # handled with its folder
        if path.is_symlink() or (not is_lock and not path.is_dir()):
            continue
        lock = path if is_lock else lock_path(path)
        try:
            fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
        except OSError:
            continue  # no lock file, or not ours to open: kept
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue  # its run is still going
            if not is_lock:
                # The walk can take minutes on a big folder: done without the lock, so a run starting
                # with this --basetemp isn't kept waiting. A run that starts meanwhile takes the lock,
                # and the second try below then fails.
                fcntl.flock(fd, fcntl.LOCK_UN)
                try:
                    if _newest_change(path) > now - quiet_s:
                        continue
                except OSError:
                    continue  # removed meanwhile
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    continue
            if not _is_file_at(fd, lock):
                continue  # another sweep or run replaced it meanwhile: not ours to judge
            if not is_lock:
                trash = path.with_name(f"{path.name}.trash-{uuid.uuid4().hex[:8]}")
                try:
                    path.rename(trash)  # set aside under the lock; the long removal runs after it's released
                except OSError:
                    continue
                trashed.append(trash)
                removed.append(path)
            lock.unlink(missing_ok=True)  # safe: we hold the lock on the file at this path
        finally:
            os.close(fd)
    for trash in trashed:  # outside every lock: a run waiting for one never waits on a removal
        shutil.rmtree(trash, ignore_errors=True)
    return removed


# --- what the disk menu lists and removes ---

def _bytes(path: Path) -> int:
    """Space the path takes on disk, links counted as links."""
    try:
        total = path.lstat().st_blocks * 512
    except OSError:
        return 0
    if path.is_dir() and not path.is_symlink():
        for current, dirs, files in os.walk(path, followlinks=False):
            for name in dirs + files:
                try:
                    total += os.lstat(os.path.join(current, name)).st_blocks * 512
                except OSError:
                    pass
    return total


def _changed(st: os.stat_result) -> float:
    return max(st.st_mtime, st.st_ctime)


def changed_since(path: Path, cutoff: float) -> bool:
    """Whether anything under `path` (itself included) changed after `cutoff`, by the later of its
    modified and changed times. Stops at the first such entry; anything that can't be read counts
    as a change, since something may still be at work there."""
    try:
        if _changed(path.lstat()) > cutoff:
            return True
    except OSError:
        return True
    pending = [path] if path.is_dir() and not path.is_symlink() else []
    while pending:
        try:
            with os.scandir(pending.pop()) as found:
                for item in found:
                    if _changed(item.stat(follow_symlinks=False)) > cutoff:
                        return True
                    if item.is_dir(follow_symlinks=False):
                        pending.append(Path(item.path))
        except OSError:
            return True
    return False


def _private_dir(path: Path, uid: int) -> bool:
    """A real folder (not a link) of this user that no one else may write to."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == uid and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def _lock_free(folder: Path) -> bool:
    """Whether the folder's lock file exists and no run holds it."""
    try:
        fd = os.open(lock_path(folder), os.O_RDWR | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def _places(tmp: Path, uid: int) -> list[tuple[Path, str]]:
    """Every path this module may list, with its kind, before the age and use checks."""
    out: list[tuple[Path, str]] = []
    try:
        entries = sorted(tmp.iterdir())
    except OSError:
        return out
    for path in entries:
        name = path.name
        if name == f"claude-{uid}":
            if not _private_dir(path, uid):
                continue  # someone else's, or writable by others: never walked (security review)
            for group in sorted(path.iterdir()):
                if group.name in CLAUDE_SHARED or not _private_dir(group, uid):
                    continue
                if group.name == "s" or group.name.startswith("-"):
                    out += [(p, "claude") for p in sorted(group.iterdir()) if p.is_dir() or p.is_symlink()]
            continue
        if not name.lower().startswith("aura") or name.endswith(".lock") or ".trash-" in name:
            continue
        if name.startswith("aura-pytest-") and os.path.lexists(lock_path(path)):
            out.append((path, "tests"))
        else:
            out.append((path, "scratch"))
    return out


def _eligible(path: Path, kind: str, usage: InUse, now: float, uid: int) -> bool:
    try:
        if path.lstat().st_uid != uid:
            return False
        if usage.touches(path):
            return False
        if kind == "claude" and usage.claude_running:
            return False
        if kind == "tests":
            return path.is_dir() and _lock_free(path) and not changed_since(path, now - STALE_AFTER_S)
        return not changed_since(path, now - OLD_AFTER_S)
    except OSError:
        return False


def candidates(tmp: Path = TMP, now: float | None = None, usage: InUse | None = None,
               uid: int | None = None) -> list[Item]:
    """The entries that may be removed now, largest first."""
    now = _now() if now is None else now
    uid = os.getuid() if uid is None else uid
    usage = InUse.read() if usage is None else usage
    if usage is None:
        return []
    found = [Item(path, _bytes(path), kind) for path, kind in _places(tmp, uid)
             if _eligible(path, kind, usage, now, uid)]
    return sorted(found, key=lambda i: -i.bytes)


def _no_link_above(path: Path) -> bool:
    """Whether the folders above `path` are real folders all the way up (no link to elsewhere)."""
    try:
        return os.path.realpath(path.parent) == str(path.parent)
    except OSError:
        return False


def remove(items: list[Item], tmp: Path = TMP, now: float | None = None, usage: InUse | None = None,
           uid: int | None = None) -> tuple[list[Item], list[Item]]:
    """Remove the listed items that may still be removed: (removed, kept). What is in use is read
    afresh (unless given), and each item is checked again first; one this module wouldn't list now
    (changed, busy, moved, or not one of its places) is kept."""
    now = _now() if now is None else now
    uid = os.getuid() if uid is None else uid
    usage = InUse.read() if usage is None else usage
    if usage is None:
        return [], list(items)
    places = dict(_places(tmp, uid))
    removed: list[Item] = []
    kept: list[Item] = []
    for item in items:
        kind = places.get(item.path)
        if kind != item.kind or not _no_link_above(item.path) or not _eligible(item.path, kind, usage, now, uid):
            kept.append(item)
            continue
        try:
            if kind == "tests":
                done = bool(sweep_stale_basetemps(tmp, now=now, only={item.path}))
            elif item.path.is_symlink() or not item.path.is_dir():
                item.path.unlink()
                done = True
            else:
                shutil.rmtree(item.path)
                done = True
        except OSError:
            done = not os.path.lexists(item.path)
        (removed if done else kept).append(item)
    return removed, kept
