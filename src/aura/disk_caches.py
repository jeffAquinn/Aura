"""The local models' disk caches (2026-12-04): what each takes on disk, and clearing it.

A cache here is data a model runtime rebuilds by itself, never a model:

- oMLX's prompt cache (`omlx_cache_dir`): the attention state of earlier prompts, so a long prompt
  isn't computed twice. oMLX treats a missing file as a miss, so its files can be removed while it
  runs; its folders stay, since it writes into them. Its size limit is `omlx_cache_max_size`.
- Hugging Face's download cache (`huggingface_dir/xet`): chunks kept to speed up later downloads.
  The models themselves, in `hub/`, are never touched.

Nothing is compressed: these are binary model data the runtimes read back as they are, so the
limit, not compression, keeps them small. Links are removed, never followed.

Docker's build cache (the user, 2026-12-12) sits in the same menu: the steps Docker keeps from earlier
image builds. It is shared by every project that builds with Docker on this Mac, so it is measured
and cleared only when the user asks, never by Aura on its own (`cleanup_aura_docker` never prunes).
Clearing runs `docker builder prune -f`, which removes only build cache no image uses; images, Aura's
included, stay, and the next build of one may take longer.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

DOCKER_ID = "docker"
DOCKER_SEEN_FOR = 30.0  # seconds a measurement is reused: the menu asks on every hover
DOCKER_WAIT = 2.0  # seconds the menu waits for Docker before showing the last answer
DOCKER_TIMEOUT = 60  # seconds `docker system df` may take (it runs in the background)
_docker_seen: dict[str, Any] = {}  # "at": monotonic time, "cache": the entry or None
_docker_lock = threading.Lock()
_UNITS = {"": 1, "k": 10**3, "m": 10**6, "g": 10**9, "t": 10**12, "p": 10**15}


def _docker() -> str | None:
    """The docker command, or None when Docker isn't installed."""
    from aura.tools.sandbox import SandboxUnavailable, find_docker

    try:
        return find_docker()
    except SandboxUnavailable:
        return None


def _docker_bytes(text: str) -> int:
    """Docker's size text ("2.381GB", "512.5MB (76%)", "0B") in bytes; Docker counts in powers of 1000."""
    found = re.match(r"\s*([\d.]+)\s*([kKmMgGtTpP]?)i?B", text)
    if not found:
        return 0
    try:
        return round(float(found[1]) * _UNITS[found[2].lower()])
    except ValueError:
        return 0


class DiskCacheError(RuntimeError):
    """A clear that didn't happen (Docker's prune failed); `freed` holds what the other caches freed."""

    def __init__(self, message: str, freed: dict[str, int]):
        super().__init__(message)
        self.freed = freed


def _read_docker() -> dict[str, Any] | None:
    """Ask Docker now (never under the lock): its build cache as a menu entry, or None."""
    docker = _docker()
    if docker is None:
        return None
    try:
        df = subprocess.run([docker, "system", "df", "--format", "{{json .}}"], capture_output=True, text=True,
                            timeout=DOCKER_TIMEOUT, check=False)  # fmt: skip
        for line in df.stdout.splitlines() if df.returncode == 0 else []:
            row = json.loads(line)
            if isinstance(row, dict) and row.get("Type") == "Build Cache":
                return {"id": DOCKER_ID, "label": "Docker build cache",
                        "detail": "Steps Docker kept from earlier image builds, for every project on this Mac. "
                                  "Clearing removes only what no image uses; images stay, and the next build "
                                  "may take longer.",
                        "limit": None, "bytes": _docker_bytes(str(row.get("Reclaimable", ""))),
                        "total": _docker_bytes(str(row.get("Size", ""))), "files": 0}
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def _ask_docker() -> threading.Event:
    """Start one background reading (call under the lock). Readings are numbered: an older one
    finishing late never replaces a newer one."""
    asking = threading.Event()
    number = _docker_seen.get("asked", 0) + 1
    _docker_seen.update(asking=asking, asked=number)

    def ask() -> None:
        cache = _read_docker()
        with _docker_lock:
            if number > _docker_seen.get("number", 0):
                _docker_seen.update(at=time.monotonic(), cache=cache, number=number)
            if _docker_seen.get("asking") is asking:
                _docker_seen["asking"] = None
        asking.set()

    threading.Thread(target=ask, daemon=True, name="docker-build-cache").start()
    return asking


def _docker_cache(refresh: bool = False, wait: float | None = None) -> dict[str, Any] | None:
    """Docker's build cache as a menu entry: `bytes` is what clearing frees (the cache no image uses),
    `total` the whole cache; None when Docker isn't installed or isn't answering. Docker is asked in
    the background at most every half minute; the menu waits up to `wait` seconds for an answer and
    otherwise shows the last one, so the model caches never wait on a slow Docker. `refresh` asks
    again even so, with a reading that begins after this call (after a prune, an earlier one is stale)."""
    limit = DOCKER_WAIT if wait is None else wait
    with _docker_lock:
        fresh = "at" in _docker_seen and time.monotonic() - _docker_seen["at"] < DOCKER_SEEN_FOR
        if fresh and not refresh:
            return _docker_seen["cache"]
        asking = _ask_docker() if refresh or not _docker_seen.get("asking") else _docker_seen["asking"]
    asking.wait(limit)
    with _docker_lock:
        return _docker_seen.get("cache")


def _engine_builder(docker: str) -> str | None:
    """The builder of Docker's own engine, the one `docker system df` measures: named after the
    current context. Pruning names it, so another project's builder (`docker buildx use`) is never pruned."""
    try:
        shown = subprocess.run([docker, "context", "show"], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    name = shown.stdout.strip()
    return name if shown.returncode == 0 and re.fullmatch(r"[\w.-]+", name) else None


def _known(settings: Any) -> list[dict[str, Any]]:
    return [
        {"id": "omlx", "label": "oMLX prompt cache", "path": Path(settings.omlx_cache_dir),
         "detail": "Saved attention state of earlier prompts. oMLX rebuilds it as you chat.",
         "limit": str(settings.omlx_cache_max_size)},
        {"id": "huggingface", "label": "Hugging Face download cache", "path": Path(settings.huggingface_dir) / "xet",
         "detail": "Pieces kept to speed up later downloads. Your models stay.", "limit": None},
    ]


def _files(root: Path):
    """Every file and link under `root`, without following links."""
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(current, d))]:
            yield Path(current) / name


def _size(path: Path) -> int:
    try:
        return 0 if path.is_symlink() else path.stat().st_size
    except OSError:
        return 0  # removed meanwhile


def measure(settings: Any) -> list[dict[str, Any]]:
    """Each cache that exists, with its size in bytes and its number of files."""
    out = []
    for cache in _known(settings):
        root = cache.pop("path")
        if not root.is_dir() or root.is_symlink():
            continue
        files = list(_files(root))
        out.append({**cache, "bytes": sum(_size(f) for f in files), "files": len(files)})
    if (docker := _docker_cache()) is not None:
        out.append(dict(docker))
    return out


def clear(settings: Any, ids: list[str]) -> dict[str, int]:
    """Remove the files of the chosen caches, keeping their folders. Returns the bytes freed by each;
    an unknown id is ignored."""
    freed: dict[str, int] = {}
    for cache in _known(settings):
        root = cache["path"]
        if cache["id"] not in ids or not root.is_dir() or root.is_symlink():
            continue
        total = 0
        for path in _files(root):
            size = _size(path)
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            total += size
        freed[cache["id"]] = total
    if DOCKER_ID in ids:
        docker = _docker()
        before = _docker_cache(wait=DOCKER_TIMEOUT) if docker is not None else None
        if docker is None or before is None:
            raise DiskCacheError("Docker's build cache wasn't cleared: Docker isn't running.", freed)
        builder = _engine_builder(docker)
        if builder is None:
            raise DiskCacheError("Docker's build cache wasn't cleared: Docker didn't say which builder is its own.",
                                 freed)
        try:
            pruned = subprocess.run([docker, "builder", "prune", "-f", "--builder", builder], capture_output=True,
                                    text=True, timeout=600, check=False)  # fmt: skip
        except (OSError, subprocess.SubprocessError) as error:
            raise DiskCacheError(f"Docker's build cache wasn't cleared: {type(error).__name__}.", freed) from error
        after = _docker_cache(refresh=True, wait=DOCKER_TIMEOUT)
        if pruned.returncode != 0:
            why = (pruned.stderr or pruned.stdout).strip().splitlines()[-1:] or ["Docker gave no reason"]
            raise DiskCacheError(f"Docker's build cache wasn't cleared: {why[0][:300]}", freed)
        said = re.search(r"Total:\s*(\S+)", pruned.stdout)
        gone = before["bytes"] - (after["bytes"] if after else 0)
        freed[DOCKER_ID] = _docker_bytes(said[1]) if said else max(gone, 0)
    return freed
