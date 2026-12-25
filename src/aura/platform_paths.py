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
