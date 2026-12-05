"""The local models' disk caches (2026-12-04): what each takes on disk, and clearing it.

A cache here is data a model runtime rebuilds by itself, never a model:

- oMLX's prompt cache (`omlx_cache_dir`): the attention state of earlier prompts, so a long prompt
  isn't computed twice. oMLX treats a missing file as a miss, so its files can be removed while it
  runs; its folders stay, since it writes into them. Its size limit is `omlx_cache_max_size`.
- Hugging Face's download cache (`huggingface_dir/xet`): chunks kept to speed up later downloads.
  The models themselves, in `hub/`, are never touched.

Nothing is compressed: these are binary model data the runtimes read back as they are, so the
limit, not compression, keeps them small. Links are removed, never followed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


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
    return freed
