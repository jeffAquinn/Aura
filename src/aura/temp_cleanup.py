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
again just before removing each item, keeping anything that changed, became busy, or was replaced (a
different entry at the same path) since it was listed. Links are removed, never followed, and an item
is removed through its folder opened part by part without following links.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from aura import platform_paths

TMP = platform_paths.temp_dir()  # /private/tmp on the Mac
ALIASES = platform_paths.temp_aliases()  # the same folder under another name, as command lines may use it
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
    ident: tuple[int, int] | None = None  # (device, inode) when listed: an entry put in its place is kept


def _ident(path: Path) -> tuple[int, int]:
    st = path.lstat()
    return st.st_dev, st.st_ino


# Docker's own words when no daemon listens on its socket: then no container can be running.
# Any other failure means the containers couldn't be read (Aura's HOLD, 2026-12-15).
# Docker counts as having no containers only on a diagnostic that names why the connection failed:
# no socket, or nothing listening on it. "Cannot connect to the Docker daemon" alone doesn't say why,
# and a permission error or a timeout can carry it too (Aura's HOLD, round 2): those keep everything.
DOCKER_ABSENT = ("connect: no such file or directory", "connect: connection refused")
DOCKER_UNCLEAR = ("permission denied", "timeout", "timed out", "deadline exceeded")
REMOVE_BUDGET_S = 120.0  # a clear stops here and keeps the rest, well inside the app's 300 s request
ASIDE = "aura-removing-"  # an entry set aside to be removed; a leftover is listed and judged again
KEPT = "aura-kept-"  # (hidden, with a leading dot) a swapped-in entry whose name was taken again: never removed
# Whether this system has a reading of what is in use that can be trusted: who has a file open, and
# every process's command line with its environment. The Mac's lsof and ps give one. Linux's don't
# as they stand (code review, 2026-12-24): lsof leaves out a process it can't read and still exits 0,
# names a socket with a suffix, and can't see a file a Windows program holds open through \\wsl$; ps
# masks bytes outside the locale and cuts a long environment, both silently. So off the Mac there is
# no reading, and nothing is ever listed or removed, until one is built from /proc and proved on a PC.
READS_IN_USE = platform_paths.MAC
RENAME_EXCL = 0x00000004  # macOS renameatx_np: fail if the destination exists
RENAME_NOREPLACE = 0x00000001  # Linux renameat2: the same


def _docker_mounts(run, left=lambda cap: cap) -> list[str] | None:
    """The host folders running containers mount: [] when Docker isn't installed or no daemon
    listens on its socket (then no container runs), None when it couldn't be read."""
    docker = shutil.which("docker") or next((d for d in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker")
                                             if os.path.isfile(d)), None)
    if docker is None:
        return []
    try:
        ids = run([docker, "ps", "-q"], capture_output=True, text=True, timeout=left(20), check=False)
        if ids.returncode != 0:
            said = f"{ids.stdout}\n{ids.stderr}".lower()
            absent = any(w in said for w in DOCKER_ABSENT) and not any(w in said for w in DOCKER_UNCLEAR)
            return [] if absent else None
        if not ids.stdout.split():
            return []
        # Each container's mounts as Docker's own JSON, one line per container, never a trimmed text
        # template: a mount path is kept exactly as Docker has it, with spaces at either end or a line
        # break inside (Aura's HOLD, round 4: trimming each line missed a folder named "aura-old ").
        # Only the mounts are asked for, never the rest (environments can hold secrets).
        wanted = ids.stdout.split()
        seen = run([docker, "inspect", "--type", "container", "-f", "{{json .Mounts}}", *wanted],
                   capture_output=True, text=True, timeout=left(READ_TIMEOUT), check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if seen.returncode != 0:
        return None
    return _mount_sources(seen.stdout, len(wanted))


HOSTLESS_MOUNTS = frozenset({"tmpfs"})  # the only mounts skipped for having no host path


def _mount_sources(inspected: str, containers: int) -> list[str] | None:
    """The host paths in `docker inspect -f '{{json .Mounts}}'` output, exactly as given. None,
    so nothing may be removed, unless there is one JSON list of mounts for each of the `containers`
    asked about, every mount is an object, and every host path is absolute (code review,
    2026-12-15: a partial answer, an odd entry or a relative path is never read as "no mounts").
    Only a tmpfs may have no host path; any other mount without one is incomplete, never skipped
    (Aura's HOLD, round 5)."""
    # Docker ends each container's line with "\n" and escapes it inside JSON strings; splitlines()
    # would also split on characters JSON leaves as they are (U+0085, U+001C...).
    lines = inspected.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) != containers:
        return None
    sources: list[str] = []
    for line in lines:
        try:
            mounts = json.loads(line)
        except ValueError:
            return None
        if mounts is None:
            mounts = []  # a container with no mounts at all
        if not isinstance(mounts, list):
            return None
        for mount in mounts:
            if not isinstance(mount, dict):
                return None
            kind = mount.get("Type")
            if "Type" in mount and not isinstance(kind, str):
                # A Type Docker never prints, whatever the Source: a list, a number, or an explicit
                # null, which isn't a missing key (Aura's HOLD, rounds 6 and 7).
                return None
            source = mount.get("Source")
            if source is None or source == "":
                if kind in HOSTLESS_MOUNTS:
                    continue  # a mount Docker documents as having no host folder
                return None  # a bind or volume without its path: incomplete (Aura's HOLD, round 5)
            if not isinstance(source, str) or not source.startswith("/"):
                return None
            sources.append(source)
    return sources


HOST_SHARE_PREFIXES = ("/host_mnt",)  # where Docker Desktop's VM shows host folders


def _mount_names(mount: str) -> set[str]:
    """The names a container's mount source may stand for on this Mac, case-folded: as given, without
    a host-share prefix, and with links resolved (a link to /private/tmp is /private/tmp)."""
    given = os.path.normpath(mount)
    plain = {given}
    for prefix in HOST_SHARE_PREFIXES:
        if given == prefix or given.startswith(prefix + "/"):
            plain.add(given[len(prefix):] or "/")
    return {n.casefold() for n in plain} | {os.path.realpath(n).casefold() for n in plain}


@dataclass
class InUse:
    """What running processes use: the paths they have open, their command lines with their
    environments, and the host folders running containers mount."""

    open_paths: list[str]
    commands: list[str]
    mounts: list[str] = field(default_factory=list)

    @classmethod
    def read(cls, run=subprocess.run, timeout: float = READ_TIMEOUT) -> InUse | None:
        """Read now; None if any reading fails or is incomplete (then nothing may be removed). The
        whole reading, every command in it, ends within `timeout` seconds (code review, 2026-12-15).
        None, with nothing run, on a system that has no reading to trust (READS_IN_USE)."""
        if not READS_IN_USE:
            return None
        end = time.monotonic() + timeout

        def left(cap: float) -> float:
            rest = end - time.monotonic()
            if rest <= 0:
                raise subprocess.TimeoutExpired("in-use reading", timeout)
            return min(cap, rest)

        try:
            # lsof exits 1 when it couldn't read some process; its list is then partial, and nothing
            # may be removed on it (Aura's HOLD, 2026-12-15). A non-root reading never shows another
            # user's processes, root's included: the one gap left, stated in the review packet.
            files = run(["/usr/sbin/lsof", "-n", "-P", "-w", "-Fn"], capture_output=True, text=True,
                        timeout=left(READ_TIMEOUT), check=False)
            # -E adds each process's environment, so AURA_DATA_DIR=/private/tmp/aura-x counts as in use
            procs = run(["/bin/ps", "-axwwE", "-o", "command="], capture_output=True, text=True,
                        timeout=left(READ_TIMEOUT), check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        if procs.returncode != 0 or files.returncode != 0 or not files.stdout:
            return None
        try:
            mounts = _docker_mounts(run, left)
        except subprocess.TimeoutExpired:
            return None
        if mounts is None:
            return None
        return cls(open_paths=[line[1:] for line in files.stdout.splitlines() if line.startswith("n/")],
                   commands=procs.stdout.splitlines(), mounts=mounts)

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
        # A container sees everything under the folder it mounts: a mount of the item, of anything
        # inside it, or of any folder above it (/private/tmp, /private, /) keeps it (Aura's HOLD,
        # round 3). Compared by every name the path may go by (code review, 2026-12-15): with links
        # resolved, without Docker Desktop's /host_mnt prefix, and ignoring case, as APFS does.
        if self.mounts:
            mine = {f.casefold() for f in forms} | {os.path.realpath(f).casefold() for f in forms}
            for mount in self.mounts:
                for m in _mount_names(mount):
                    if any(m == "/" or m == f or f.startswith(m + "/") or m.startswith(f + "/") for f in mine):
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


def changed_since(path: Path, cutoff: float, deadline: float | None = None) -> bool:
    """Whether anything under `path` (itself included) changed after `cutoff`, by the later of its
    modified and changed times. Stops at the first such entry; anything that can't be read counts
    as a change, since something may still be at work there, and so does a walk still going at
    `deadline` (a time.monotonic() value): unfinished means not shown to be old."""
    try:
        if _changed(path.lstat()) > cutoff:
            return True
    except OSError:
        return True
    pending = [path] if path.is_dir() and not path.is_symlink() else []
    while pending:
        if deadline is not None and time.monotonic() >= deadline:
            return True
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


def _eligible(path: Path, kind: str, usage: InUse, now: float, uid: int, deadline: float | None = None) -> bool:
    try:
        if path.lstat().st_uid != uid:
            return False
        if usage.touches(path):
            return False
        if kind == "claude" and usage.claude_running:
            return False
        if kind == "tests":
            return path.is_dir() and _lock_free(path) and not changed_since(path, now - STALE_AFTER_S, deadline)
        return not changed_since(path, now - OLD_AFTER_S, deadline)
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
    found = []
    for path, kind in _places(tmp, uid):
        if _eligible(path, kind, usage, now, uid):
            try:
                found.append(Item(path, _bytes(path), kind, _ident(path)))
            except OSError:
                continue
    return sorted(found, key=lambda i: -i.bytes)


def _open_folder(folder: Path) -> int:
    """A descriptor for `folder`, opened one part at a time from / without following any link, so
    nothing above an item can be swapped for a link between the check and the removal."""
    if not folder.is_absolute():
        raise OSError(f"not an absolute path: {folder}")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in folder.parts[1:]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError:
        os.close(fd)
        raise
    return fd


def _rename_exclusive(fd: int, src: str, dst: str) -> None:
    """Rename within the opened folder, failing if `dst` exists: never replaces anything (macOS
    renameatx_np with RENAME_EXCL, Linux renameat2 with RENAME_NOREPLACE). Where the system has
    neither it fails: an ordinary rename would replace, so there is no fallback."""
    libc = ctypes.CDLL(None, use_errno=True)
    name, flag = ("renameatx_np", RENAME_EXCL) if platform_paths.MAC else ("renameat2", RENAME_NOREPLACE)
    call = getattr(libc, name, None)
    if call is None:
        raise OSError(errno.ENOSYS, "this system has no rename that refuses to replace", dst)
    if call(fd, os.fsencode(src), fd, os.fsencode(dst), flag) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), dst)


def _set_aside(item: Item) -> tuple[int, str, tuple[int, int] | None] | None:
    """Move the listed entry aside under a random `aura-removing-` name in its folder (opened part by
    part without following links), and check that what moved is the listed entry. An entry swapped in
    meanwhile is put back, or, if its name was taken again, kept under a hidden name and never
    removed. Returns the folder's descriptor, the new name and the verified identity, for `_delete_aside`; None if nothing
    of ours was moved (Aura's HOLD and code review, 2026-12-15)."""
    fd = _open_folder(item.path.parent)
    try:
        st = os.stat(item.path.name, dir_fd=fd, follow_symlinks=False)
        if (st.st_dev, st.st_ino) != item.ident:
            os.close(fd)
            return None  # replaced since it was listed
        aside = f"{ASIDE}{uuid.uuid4().hex}"
        _rename_exclusive(fd, item.path.name, aside)
        moved = os.stat(aside, dir_fd=fd, follow_symlinks=False)
        if (moved.st_dev, moved.st_ino) != item.ident:  # swapped in between the check and the move
            try:
                _rename_exclusive(fd, aside, item.path.name)
            except OSError:
                _rename_exclusive(fd, aside, f".{KEPT}{uuid.uuid4().hex}")  # hidden, never removed
            os.close(fd)
            return None
    except BaseException:
        os.close(fd)
        raise
    return fd, aside, item.ident


def _same(st: os.stat_result, ident: tuple[int, int] | None) -> bool:
    return (st.st_dev, st.st_ino) == ident


def _delete_aside(fd: int, aside: str, ident: tuple[int, int] | None) -> None:
    """Remove what `_set_aside` moved, through the folder's descriptor, and close it. The entry at the
    set-aside name must still be the one verified there (`ident`), or nothing is removed (Aura's HOLD,
    round 2). A folder is opened without following links and checked on that descriptor, and its
    contents are removed through it, so only what is inside the verified folder goes; the empty
    folder's name is removed last, after one more check. A leftover (a file that can't be removed,
    a stop midway) keeps its `aura-removing-` name, so it is listed again and judged by the same rules."""
    try:
        if not _same(os.stat(aside, dir_fd=fd, follow_symlinks=False), ident):
            return  # replaced since it was set aside: not ours
        try:
            inner = os.open(aside, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError:
            inner = None  # not a folder (a file or a link): removed by name below
        if inner is not None:
            try:
                if not _same(os.fstat(inner), ident):
                    return
                for name in os.listdir(inner):
                    try:
                        if stat.S_ISDIR(os.stat(name, dir_fd=inner, follow_symlinks=False).st_mode):
                            shutil.rmtree(name, dir_fd=inner, ignore_errors=True)  # never follows links
                        else:
                            os.unlink(name, dir_fd=inner)
                    except OSError:
                        pass
            finally:
                os.close(inner)
        if _same(os.stat(aside, dir_fd=fd, follow_symlinks=False), ident):
            if inner is not None:
                os.rmdir(aside, dir_fd=fd)  # only ever an empty folder
            else:
                os.unlink(aside, dir_fd=fd)  # a link itself, never what it points to
    except OSError:
        pass
    finally:
        os.close(fd)


def _remove_one(item: Item) -> bool:
    """Set the item aside and remove it now."""
    moved = _set_aside(item)
    if moved is None:
        return False
    _delete_aside(*moved)
    return True


def _set_aside_test_run(item: Item, now: float, uid: int, read,
                        deadline: float) -> tuple[int, str, tuple[int, int] | None] | None:
    """A stopped test run's folder, set aside the way the sweep does it: its lock is held only for
    the quick checks and the move, never during the walk, the reading or the removal, so a run
    waiting for that lock never waits long (code review, 2026-12-15)."""
    lock = lock_path(item.path)
    try:
        fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None  # a run holds it
        fcntl.flock(fd, fcntl.LOCK_UN)
        if item.path.lstat().st_uid != uid or changed_since(item.path, now - STALE_AFTER_S, deadline):
            return None
        usage = read()
        if usage is None or usage.touches(item.path):
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None  # a run took it during the walk
        if not _is_file_at(fd, lock):
            return None
        moved = _set_aside(item)
        if moved is not None:
            lock.unlink(missing_ok=True)  # safe: we hold the lock on the file at this path
        return moved
    finally:
        os.close(fd)


def remove(items: list[Item], tmp: Path = TMP, now: float | None = None, uid: int | None = None,
           read=None, budget_s: float = REMOVE_BUDGET_S) -> tuple[list[Item], list[Item]]:
    """Remove the listed items that may still be removed: (removed, kept). Just before each one,
    what is in use is read afresh (`read`, default `InUse.read`), and the item is checked again; one
    this module wouldn't list now (changed, busy, replaced, moved, or not one of its places), or any
    item while the reading fails, is kept. Each item that passes is set aside at once: moved to an
    `aura-removing-` name, where nothing can find it by its old path. "Removed" means set aside; the
    slow part, deleting it, runs on a background thread after the answer, and anything that thread
    leaves (a file it can't remove, a quit midway) keeps its `aura-removing-` name and is listed
    again. Every check is bounded by `budget_s`, the reading included: past it the rest is kept
    (code review, 2026-12-15)."""
    now = _now() if now is None else now
    uid = os.getuid() if uid is None else uid
    stop_at = time.monotonic() + budget_s
    if read is None:
        def read() -> InUse | None:
            left = stop_at - time.monotonic()
            return InUse.read(timeout=min(READ_TIMEOUT, left)) if left > 1 else None
    places = dict(_places(tmp, uid))
    removed: list[Item] = []
    kept: list[Item] = []
    aside: list[tuple[int, str, tuple[int, int] | None]] = []
    for item in items:
        kind = places.get(item.path)
        moved = None
        if time.monotonic() < stop_at and kind == item.kind and item.ident is not None:
            try:
                if kind == "tests":
                    moved = _set_aside_test_run(item, now, uid, read, stop_at)
                else:
                    usage = read()
                    if (usage is not None and _ident(item.path) == item.ident
                            and _eligible(item.path, kind, usage, now, uid, stop_at)):
                        moved = _set_aside(item)
            except (OSError, ValueError):  # ValueError: a name the system can't take back
                moved = None
        if moved is None:
            kept.append(item)
        else:
            aside.append(moved)
            removed.append(item)
    if aside:  # set aside already, so nothing can use them: deleted after the answer
        threading.Thread(target=lambda: [_delete_aside(*a) for a in aside], daemon=True,
                         name="temp-cleanup-delete").start()
    return removed, kept
