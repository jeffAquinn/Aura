"""Where Aura keeps its own folders on each platform.

On the Mac they are where they have always been. Off the Mac the server runs on Linux (inside WSL2 on
Windows: the Windows design, phase W0), where its data, caches and logs follow the XDG places, the
Vault's default is in the home folder (the distro has no Documents folder of the user's), and the
temporary folder is the system's own.

These are defaults and nothing more. Each can be set by its AURA_* variable (config.py), and whether
a place is allowed is decided where it is used: a Vault or data folder on the wrong disk is refused
at start, not here."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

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
