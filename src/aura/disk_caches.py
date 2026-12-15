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

Three more entries since 2026-12-15 (disk-cleanup.md): old test runs and Aura scratch in /private/tmp,
old Claude Code temp folders (both by `temp_cleanup`'s rules: unused, and untouched for a day), and Xcode
Instruments' cache (only while Instruments isn't running). uv's cache isn't offered: `uv cache prune`
waits while any uv process holds the cache, and Aura's own server runs under `uv run` (code review,
2026-12-15). The app never sends a path: a clear names the listing the user confirmed, and removes
only what was on it and may still go. The /private/tmp listing is reused for a minute, since the menu
measures on every hover.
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

from aura import temp_cleanup

DOCKER_ID = "docker"
DOCKER_SEEN_FOR = 30.0  # seconds a measurement is reused: the menu asks on every hover
DOCKER_WAIT = 2.0  # seconds the menu waits for Docker before showing the last answer
DOCKER_TIMEOUT = 60  # seconds `docker system df` may take (it runs in the background)
_docker_seen: dict[str, Any] = {}  # "at": monotonic time, "cache": the entry or None
_docker_lock = threading.Lock()
_UNITS = {"": 1, "k": 10**3, "m": 10**6, "g": 10**9, "t": 10**12, "p": 10**15}
TMP_DIR = temp_cleanup.TMP
TMP_ID, CLAUDE_ID, INSTRUMENTS_ID = "tmp", "claude-temp", "instruments"
SHOWN_ITEMS = 20  # the largest items each entry lists for the confirmation dialog
INSTRUMENTS_RECHECK_S = 0.5  # how often a clear asks again whether Instruments started
TMP_SEEN_FOR = 60.0  # seconds a /private/tmp listing is reused (the menu measures on every hover)
_tmp_seen: dict[str, Any] = {}  # "at", "items", "token"; and the listings the user may confirm, by token
_listings: dict[str, dict[str, dict[Path, temp_cleanup.Item]]] = {}  # entry id -> path -> the listed item
_tmp_lock = threading.Lock()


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


def _shown(path: Path) -> str:
    return str(path)


def _items(items: list[temp_cleanup.Item]) -> list[dict[str, Any]]:
    return [{"path": _shown(i.path), "bytes": i.bytes} for i in items[:SHOWN_ITEMS]]


def _tmp_entries(found: list[temp_cleanup.Item]) -> list[dict[str, Any]]:
    """The two /private/tmp entries, each only when it has something to clear."""
    scratch = [i for i in found if i.kind in ("tests", "scratch")]
    claude = [i for i in found if i.kind == "claude"]
    entries = [
        {"id": TMP_ID, "label": "Old test runs and Aura scratch",
         "detail": "Folders and logs in /private/tmp that nothing is using and that haven't changed in a day "
                   "(a stopped test run's folder: half an hour). Anything newer or in use stays.",
         "limit": None, "bytes": sum(i.bytes for i in scratch), "files": len(scratch), "items": _items(scratch),
         "item_count": len(scratch)},
        {"id": CLAUDE_ID, "label": "Old Claude Code temp",
         "detail": "Finished Claude Code sessions' folders in /private/tmp, untouched for a day. "
                   "A session still running stays.",
         "limit": None, "bytes": sum(i.bytes for i in claude), "files": len(claude), "items": _items(claude),
         "item_count": len(claude)},
    ]
    return [e for e in entries if e["files"]]


def _on_disk(path: Path) -> int:
    """Space a file takes on disk. Instruments' traces are sparse: their length is about twice that."""
    try:
        return 0 if path.is_symlink() else path.lstat().st_blocks * 512
    except OSError:
        return 0


def _instruments_dir() -> Path | None:
    """Xcode Instruments' cache in this user's cache folder, if it exists."""
    try:
        base = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_CACHE_DIR"], capture_output=True, text=True,
                              timeout=5, check=False).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    path = Path(base) / "com.apple.dt.Instruments" if base else None
    return path if path is not None and path.is_dir() and not path.is_symlink() else None


def _instruments_running() -> bool:
    try:
        return subprocess.run(["/usr/bin/pgrep", "-x", "Instruments"], capture_output=True, timeout=5,
                              check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return True  # unknown: treated as running, so nothing is removed


def _instruments_entry() -> dict[str, Any] | None:
    root = _instruments_dir()
    if root is None:
        return None
    running = _instruments_running()
    files = [] if running else list(_files(root))
    children = [] if running else sorted(root.iterdir())
    shown = sorted(({"path": _shown(c), "bytes": temp_cleanup._bytes(c)} for c in children),
                   key=lambda i: -i["bytes"])[:SHOWN_ITEMS]
    return {"id": INSTRUMENTS_ID, "label": "Xcode Instruments cache",
            "detail": ("Instruments is running, so its cache stays." if running else
                       "Files Xcode's Instruments cached; it makes them again when needed. Its folders stay."),
            "limit": None, "bytes": sum(_on_disk(f) for f in files), "files": len(files), "items": shown,
            # The folders and files directly in the cache: what `items` lists, and what "and N more" counts
            # (code review, 2026-12-15: `files` counts every file inside them).
            "item_count": len(children)}


def _tmp_listing(refresh: bool = False) -> tuple[list[temp_cleanup.Item], str]:
    """The /private/tmp items that may go now, and the token naming this listing. Reused for
    TMP_SEEN_FOR seconds; one reading at a time."""
    import uuid

    with _tmp_lock:
        fresh = "at" in _tmp_seen and time.monotonic() - _tmp_seen["at"] < TMP_SEEN_FOR
        if refresh or not fresh:
            items = temp_cleanup.candidates(TMP_DIR)
            token = uuid.uuid4().hex
            # Each path with the entry it named, so one put in its place later is kept (Aura's HOLD).
            _listings[token] = {TMP_ID: {i.path: i for i in items if i.kind in ("tests", "scratch")},
                                CLAUDE_ID: {i.path: i for i in items if i.kind == "claude"}}
            while len(_listings) > 8:  # only the last few listings can be confirmed
                _listings.pop(next(iter(_listings)))
            _tmp_seen.update(at=time.monotonic(), items=items, token=token)
        return _tmp_seen["items"], _tmp_seen["token"]


def listing_token() -> str | None:
    """The token of the latest /private/tmp listing, for the app to send back with a clear."""
    with _tmp_lock:
        return _tmp_seen.get("token")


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
    out += _tmp_entries(_tmp_listing()[0])
    if (instruments := _instruments_entry()) is not None:
        out.append(instruments)
    return out


def _clear_tmp(ids: list[str], listing: str | None, freed: dict[str, int], report: dict[str, Any]) -> None:
    """Remove what the confirmed listing named and may still go: `remove` reads what is in use
    afresh before each item and checks it again, keeping what changed, became busy or was replaced.
    Nothing that wasn't on the listing is removed (code review, 2026-12-15); an unknown listing
    removes nothing."""
    kinds = {TMP_ID: ("tests", "scratch"), CLAUDE_ID: ("claude",)}
    chosen = [cid for cid in (TMP_ID, CLAUDE_ID) if cid in ids]
    if not chosen:
        return
    with _tmp_lock:
        shown = _listings.get(listing or "", {})
    for cid in chosen:
        allowed = shown.get(cid, {})
        # The listed items as listed (identity and size): no second walk before the clear's budget.
        mine = [item for item in allowed.values() if item.kind in kinds[cid]]
        removed, kept = temp_cleanup.remove(mine, TMP_DIR) if mine else ([], [])
        freed[cid] = sum(i.bytes for i in removed)
        report.setdefault("removed", {})[cid] = len(removed)
        report.setdefault("kept", {})[cid] = len(kept)


def _clear_instruments(freed: dict[str, int]) -> None:
    """Remove the cache's files, keeping its folders, while Instruments isn't running: checked again
    before each file, so an Instruments that starts during the clear stops it (Aura's HOLD)."""
    root = _instruments_dir()
    total = 0
    checked = None
    for path in _files(root) if root is not None else ():
        # Before the first file, then at most every INSTRUMENTS_RECHECK_S: one pgrep per file could
        # outlast the app's request on a big cache (code review, 2026-12-15).
        if checked is None or time.monotonic() - checked >= INSTRUMENTS_RECHECK_S:
            if _instruments_running():
                break
            checked = time.monotonic()
        size = _on_disk(path)
        try:
            path.unlink()
        except OSError:
            continue
        total += size
    freed[INSTRUMENTS_ID] = total


def clear(settings: Any, ids: list[str], report: dict[str, Any] | None = None,
          listing: str | None = None) -> dict[str, int]:
    """Remove the files of the chosen caches, keeping their folders. Returns the bytes freed by each;
    an unknown id is ignored. `listing` names the /private/tmp listing the user confirmed; `report`
    gets how many of its items each entry removed and kept. Docker's prune, the one clear that can
    fail, runs last, so its failure never skips the others."""
    freed: dict[str, int] = {}
    report = {} if report is None else report
    _clear_tmp(ids, listing, freed, report)
    if TMP_ID in ids or CLAUDE_ID in ids:
        _tmp_listing(refresh=True)  # the next menu shows what is left
    if INSTRUMENTS_ID in ids:
        _clear_instruments(freed)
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
