"""Where Aura keeps its own folders on each platform.

On the Mac they are where they have always been. Off the Mac the server runs on Linux (inside WSL2 on
Windows: the Windows design, phase W0), where its data, caches and logs follow the XDG places, the
Vault's default is in the home folder (the distro has no Documents folder of the user's), and the
temporary folder is the system's own.

These are defaults and nothing more. Each can be set by its AURA_* variable (config.py), and whether
a place is allowed is decided where it is used: a Vault or data folder on the wrong disk is refused
at start, not here."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import stat
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MAC = sys.platform == "darwin"


def _xdg(env: Mapping[str, str], name: str, default: str, home: Path | None) -> Path:
    """An XDG base folder. By its rule a value that isn't a full path is invalid and the default
    stands: a relative one would move with the folder the server was started in."""
    value = env.get(name, "")
    return Path(value) if value.startswith("/") else (home or Path.home()) / default


def data_dir(mac: bool = MAC, home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path:
    """Aura's own settings and records."""
    if mac:
        return (home or Path.home()) / "Library/Application Support/Aura"
    return _xdg(env, "XDG_DATA_HOME", ".local/share", home) / "aura"


def cache_dir(mac: bool = MAC, home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path:
    """What can be made again: the Developer's scratch workspaces, copies of bundled data."""
    if mac:
        return (home or Path.home()) / "Library/Caches/Aura"
    return _xdg(env, "XDG_CACHE_HOME", ".cache", home) / "aura"


def log_dir(mac: bool = MAC, home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path:
    """The audit log's folder: kept, and never inside the Vault."""
    if mac:
        return (home or Path.home()) / "Library/Logs/Aura"
    return _xdg(env, "XDG_STATE_HOME", ".local/state", home) / "aura"


def vault_dir(mac: bool = MAC, home: Path | None = None) -> Path:
    return (home or Path.home()) / ("Documents/Aura_Vault" if mac else "Aura_Vault")


def temp_dir(mac: bool = MAC) -> Path:
    """The system's temporary folder under its real name (on the Mac /tmp is a link to it)."""
    return Path("/private/tmp" if mac else "/tmp")


def temp_aliases(mac: bool = MAC) -> dict[str, str]:
    """The temporary folder's other names, as a command line may spell it."""
    return {"/private/tmp": "/tmp"} if mac else {}


def _mounts() -> str:
    """This process's mount table (Linux), read as the kernel writes it: lines end in a newline and
    nothing else, and fields are parted by one space and nothing else."""
    return Path("/proc/self/mountinfo").read_bytes().decode("utf-8", errors="surrogateescape")


def _device(path: Path) -> str | None:
    """The device that holds `path`, as the mount table names it ("8:32"): that of the nearest folder
    above it that exists, since the place itself may not be made yet. None when it can't be read."""
    for place in (path, *path.parents):
        try:
            found = os.stat(place).st_dev
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return None
        return f"{os.major(found)}:{os.minor(found)}"
    return None


def disk_problem(path: Path, what: str, mounts: str | None = None, mac: bool | None = None,
                 device: str | None = None) -> str | None:
    """Why `path` can't hold the Vault or Aura's data on Linux, in words for the person starting
    Aura, or None. On Windows the server runs inside WSL2 and both live on the distro's own ext4
    disk (Aura's ruling, 2026-12-24): a Windows drive mounted into the distro (/mnt/c, as drvfs or
    9p) doesn't keep the file rules the Vault's writers rely on (no-clobber publishing, modes, locks,
    creation times). The place is judged where it really is, links followed, and by the device that
    holds it: every mount of that device must be ext4, wherever it is mounted and whatever its mount
    point is called. What can't be told is refused. Nothing is asked on the Mac."""
    if MAC if mac is None else mac:
        return None
    fix = "On Windows, Aura keeps it on WSL's own disk: choose a folder in your Linux home."
    try:
        real = path.resolve()
    except (OSError, RuntimeError):  # a link that leads back to itself
        return f"{what} is at {path}, and where that really is couldn't be followed. {fix}"
    here = f"{what} is at {real}"
    if real == Path("/mnt") or Path("/mnt") in real.parents:
        return f"{here}, under /mnt, where Windows drives are mounted. {fix}"
    try:
        table = _mounts() if mounts is None else mounts
    except OSError:
        table = ""
    device = device or _device(real)
    kinds = set()
    for line in table.split("\n"):  # never splitlines() or split(): a folder's name may hold other kinds of space
        fields = line.split(" ")
        # id, parent, major:minor, root, mount point, options, optional fields, "-", kind, source, options
        if "-" in fields[6:] and fields.index("-", 6) + 1 < len(fields) and fields[2] == device:
            kinds.add(fields[fields.index("-", 6) + 1])
    if device is None or not kinds:
        return f"{here}, and which disk that is couldn't be read. {fix}"
    if other := sorted(kinds - {"ext4"}):
        return f"{here}, on a {other[0]} file system. Aura keeps it on ext4. {fix}"
    return None


REMOVED = "Aura Removed"
REMOVED_RECORD = " (record).txt"  # after the folder's own name, beside it: "Aura Removed (record).txt"


def removed_dir(vault: Path, mac: bool | None = None, home: Path | None = None) -> Path:
    """Where what Aura removes from the Vault goes, so that the user can get it back. On the Mac, the
    Trash. Linux has none, so there it is a folder beside the Vault and outside it (the user's
    ruling, 2026-12-25, on Aura's recommendation): on the Vault's own disk, so the move is one rename
    and the wrong-disk rule covers it; visible in Explorer through \\\\wsl$; and out of reach of
    Aura's file tools, which see only the Vault, so a removed file can't be read back."""
    if MAC if mac is None else mac:
        return (home or Path.home()) / ".Trash"
    try:
        real = vault.resolve()
    except (OSError, RuntimeError):  # a link that leads back to itself: the Vault's own check says so
        real = vault
    return real.parent / REMOVED


def removed_name(mac: bool | None = None) -> str:
    """What to call that place when telling the user where something went."""
    return "the Trash" if (MAC if mac is None else mac) else f"'{REMOVED}', the folder beside your Vault"


def _own_folder(found: os.stat_result) -> bool:
    """The user's own folder and nobody else's: one made by another account, or that others can write
    in, could have its contents or an item's name swapped under a move, and one that others can read
    shows them what was removed (Aura's review, 2026-12-25)."""
    return stat.S_ISDIR(found.st_mode) and found.st_uid == os.getuid() and not found.st_mode & 0o077


def _own_record(found: os.stat_result) -> bool:
    """The record as Aura keeps it: one plain file of the user's, under one name, for the owner alone.
    Its lines hold the paths of files that were private."""
    return stat.S_ISREG(found.st_mode) and found.st_nlink == 1 and found.st_uid == os.getuid() and not found.st_mode & 0o077


def removed_ready(folder: Path, mac: bool | None = None) -> bool:
    """Whether things can be moved to the place for removed things. The Mac's Trash is there or it
    isn't. Off the Mac the folder is Aura's to make, for the owner only; one that is a link, or that
    others could read or write in, isn't it."""
    if MAC if mac is None else mac:
        return folder.is_dir()
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        return _own_folder(folder.lstat())  # the entry itself: a link to a folder isn't one
    except OSError:
        return False


def removed_problem(vault: Path, mac: bool | None = None) -> str | None:
    """Why what Aura removes would have nowhere to go, in words for the person starting Aura, or None.
    Asked at start without making anything: off the Mac the folder beside the Vault must be on the
    Vault's own disk (a removal is one rename, never a copy), and either be there already as the
    user's own folder or be something its parent folder lets Aura make. Nothing is asked on the Mac."""
    if MAC if mac is None else mac:
        return None
    folder = removed_dir(vault, mac=False)
    here = f"What Aura removes from the Vault goes to {folder}"
    try:
        found = folder.lstat()
    except FileNotFoundError:
        above = next((place for place in folder.parents if place.exists()), None)  # the Vault's own folders may not be made yet
        if above is None or not os.access(above, os.W_OK | os.X_OK):
            return f"{here}, and that folder can't be made there. Put the Vault in a folder of your own."
    except OSError:
        return f"{here}, and that place couldn't be read."
    else:
        if not _own_folder(found):
            return f"{here}, and what is there now is a link, or not yours alone. Move it away, and Aura makes the folder."
    try:  # the record beside it: asked now, so a bad one isn't found in the middle of a tidy (Aura's review, 2026-12-25)
        if not _own_record(removed_record(folder).lstat()):
            return (f"{here}, and the record kept beside it ({removed_record(folder).name}) is a link, or not a plain file of "
                    "yours alone. Move it away, and Aura starts a new one.")
    except FileNotFoundError:
        pass
    except OSError:
        return f"{here}, and the record kept beside it couldn't be read."
    if _no_replace_rename() is None:
        return f"{here} by a rename that refuses to replace, and this system's C library has none (renameat2). Use the distro Aura names."
    if (theirs := _device(folder)) is None or theirs != _device(vault.resolve() if vault.exists() else vault):
        return f"{here}, which is on another disk than the Vault. A removal is a rename, never a copy: keep the Vault in a folder on its own disk."
    return None


def written(text: str) -> str:
    """A name as it is written in the record, the audit log or an answer: every character that isn't printable (a tab, a line
    break of any kind, a mark that reorders text, a byte that isn't a letter in any encoding) and the
    backslash itself as \\uNNNN. A file or folder may be named anything, and the name is whatever a
    model or a page talked it into: it must not be able to end the line and begin another that looks
    like a removal Aura made (security review, 2026-12-25)."""
    return "".join(ch if ch.isprintable() and ch != "\\" else (f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
                   for ch in text)


def removed_record(folder: Path) -> Path:
    """The record of what was moved into `folder`: a text file beside it, not in it, so that it stays
    when the user empties the folder and a look inside shows only what was removed."""
    return folder.with_name(folder.name + REMOVED_RECORD)


def _no_replace_rename() -> tuple[Any, int, int] | None:
    """The C library's rename that refuses to replace, with its "this folder" number and its flag:
    Linux's renameat2 (RENAME_NOREPLACE), macOS's renameatx_np (RENAME_EXCL). None where it has neither
    (a C library older than the distro Aura names): asked at start, so that isn't found out mid-removal."""
    libc = ctypes.CDLL(None, use_errno=True)
    for call, here, flag in (("renameat2", -100, 0x1), ("renameatx_np", -2, 0x4)):
        rename = getattr(libc, call, None)
        if rename is not None:
            return rename, here, flag
    return None


def _rename_new(source: Path, folder: int, name: str) -> None:
    """Rename `source` to `name` in the open folder `folder`: never onto something that is there
    (FileExistsError), and never by copying, so a source on another disk, or one the system won't
    let go of, fails with nothing moved. Linux's renameat2 with RENAME_NOREPLACE, macOS's
    renameatx_np with RENAME_EXCL; where the C library has neither, it fails."""
    found = _no_replace_rename()
    if found is None:
        raise OSError(errno.ENOSYS, "this system has no rename that refuses to replace", str(source))
    rename, here, flag = found
    if rename(here, os.fsencode(source), folder, os.fsencode(name), flag) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(source))


def remove_to(source: Path, destination: Path, was: str, mac: bool | None = None) -> None:
    """Move `source` to `destination`, a free name in the place for removed things. On the Mac that is
    all (the Trash is the system's). Off it the folder is Aura's to keep: made if it isn't there, for
    the owner only, and refused if it is a link or open to others. Each item gets a line in the
    folder's record first (`removed_record`), saying when it came and where it was, so an item is
    never there without its line. The move is one rename that refuses to replace, through the opened
    folder: nothing already there is ever lost, nothing is copied, and nothing in the folder is ever
    removed by Aura. Raises OSError with nothing moved when any of that fails: FileExistsError when
    the name was taken meanwhile, for the caller to choose another."""
    if MAC if mac is None else mac:
        shutil.move(str(source), str(destination))
        return
    folder = destination.parent
    if not removed_ready(folder, mac=False):
        raise OSError(f"'{folder.name}' can't be used (a link, not yours alone, or it couldn't be made), so nothing was moved there")
    held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not _own_folder(os.fstat(held)):  # the folder now open, not the name it was found by
            raise OSError(f"'{folder.name}' changed while it was being used, so nothing was moved there")
        when = time.strftime("%Y-%m-%d %H:%M:%S %z")
        record = os.open(removed_record(folder), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            kept = os.fstat(record)
            if not _own_record(kept):
                raise OSError(f"the record beside '{folder.name}' isn't a plain file of yours alone, so nothing was moved")
            os.write(record, f"{when}\t{written(destination.name)}\twas\t{written(was)}\n".encode())
            os.fsync(record)
            try:
                _rename_new(source, held, destination.name)
            except OSError:
                os.write(record, f"{when}\t{written(destination.name)}\twas not moved after all\n".encode())
                raise
        finally:
            os.close(record)
    finally:
        os.close(held)
