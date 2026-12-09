"""A read-only mirror of Aura's committed source inside the Vault (ticket F4 of sop-md-audit.md).

Aura reviews with tools that reach only the Vault, and her copy of the source under `Aura/src` had
drifted, so her audits stated things about files that had changed. `Aura_Source/` holds the tracked
files of one commit, exactly, with that commit named in `MIRROR.md`. `scripts/source-mirror.py`
writes it; with `--check` it compares every mirrored file with the commit at HEAD.

Aura's ruling on F4 (2026-12-09): the mirror is read-only to her tools, it shows its source commit,
and it stays out of Neo's copy of the Vault and out of check snapshots. The Vault's tools refuse to
write under it (tools/vault.py) and a HOL session never copies it (developer/vault_tasks.py).
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import shutil
import tempfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from aura.tools.vault import SOURCE_MIRROR

NOTE = "MIRROR.md"
MAX_BYTES = 2_000_000  # larger tracked files (vendored code, images) are listed, not copied
# Staging and the lock live at the Vault's root under dot-names: no Vault walk enters a top-level
# dot-folder (not Neo's copy, not a task's, not a search), so a half-written mirror is never seen.
STAGING = ".aura-source-"
LOCK = ".aura-source.lock"
IGNORED = frozenset({".DS_Store"})  # Finder's own file: the user may browse the mirror


class MirrorError(ValueError):
    pass


@dataclass(frozen=True)
class Tracked:
    path: str  # as git names it, relative to the repository
    blob: str  # git's hash of the file's content at the commit
    size: int


def blob_hash(data: bytes) -> str:
    """Git's own hash of a file's content, so a mirrored file is compared with the commit without
    asking git for the file again."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def parse_tree(listing: str) -> tuple[list[Tracked], list[str]]:
    """(the regular files, the paths left out) of `git ls-tree -r -l -z <commit>`. Links and
    submodules are left out and named: a mirror holds plain files only, and nothing in it points
    anywhere else."""
    found, left_out = [], []
    for entry in listing.split("\0"):
        if not entry:
            continue
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) != 4 or not path:
            raise MirrorError("The commit's file list couldn't be read.")
        mode, kind, blob, size = parts
        pure = PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts:
            raise MirrorError(f"The commit names a path outside the repository: {path[:80]}")
        if path == NOTE:
            raise MirrorError(f"The repository has a file named {NOTE} at its root, which the mirror's own note needs.")
        if kind == "blob" and mode in ("100644", "100755") and size.isdigit():
            found.append(Tracked(path, blob, int(size)))
        else:
            left_out.append(path)
    return found, left_out


def note(commit: str, date: str, copied: int, skipped: list[Tracked], links: Iterable[str] = ()) -> str:
    status = (f"Status: generated mirror of the repository at commit `{commit}` ({date}). Made by "
              "`scripts/source-mirror.py`; read-only, and rewritten whole after each commit.")
    holds = (f"This folder holds {copied:,} tracked files of that commit, at the paths they have in the "
             "repository (`src/aura/...`, `app/Sources/...`, `tests/...`, `docs/...`). It is for reading and "
             "searching. Nothing here is written by a tool, and a Create session's copy of the Vault leaves this "
             "folder out.")
    search = ("`search_vault` looks here only when its folder is this one or inside it (a search of the whole "
              "Vault leaves the source out), and it skips names that start with a dot, such as `.github` and "
              "`.claude`: read those by their path.")
    lines = ["# Aura's source, as committed", "", status, "", holds, "", search, "",
             "The older copy under `Aura/src` is what Create ships to; it is not the current source."]
    if skipped:
        lines += ["", f"Not copied, being over {MAX_BYTES // 1_000_000} MB each:", ""]
        lines += [f"- `{item.path}` ({item.size:,} bytes)" for item in skipped]
    links = sorted(links)
    if links:
        lines += ["", "Not copied, being links or submodules in the repository:", ""]
        lines += [f"- `{path}`" for path in links]
    return "\n".join(lines) + "\n"


@contextlib.contextmanager
def _locked(vault: Path) -> Iterator[None]:
    """One writer at a time: two commits seconds apart (this tree is shared with another agent) must
    not write over each other's staging."""
    with (vault / LOCK).open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write(target: Path, tracked: Iterable[Tracked], read: Callable[[Tracked], bytes], commit: str, date: str,
          links: Iterable[str] = ()) -> tuple[int, int]:
    """Write the mirror whole in a hidden staging folder and swap it in, so a reader never finds half
    of one. Returns (files copied, files left out for size). Every copied file is checked against
    its hash. Whatever goes wrong, no staging folder is left, and the mirror that was there stays."""
    if target.name != SOURCE_MIRROR:
        raise MirrorError(f"The mirror's folder is named {SOURCE_MIRROR}.")
    vault = target.parent
    with _locked(vault):
        for leftover in vault.glob(STAGING + "*"):  # a run that was killed: nothing of it is kept
            if leftover.is_dir():
                _remove(leftover)
        fresh = Path(tempfile.mkdtemp(prefix=STAGING, dir=vault))
        old = Path(tempfile.mkdtemp(prefix=STAGING, dir=vault)) / "previous"
        try:
            copied, skipped = 0, []
            for item in tracked:
                if item.size > MAX_BYTES:
                    skipped.append(item)
                    continue
                data = read(item)
                if blob_hash(data) != item.blob:
                    raise MirrorError(f"{item.path} didn't come out of the commit as its hash says.")
                path = fresh / item.path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o444)
                copied += 1
            (fresh / NOTE).write_text(note(commit, date, copied, skipped, links), encoding="utf-8")
            fresh.chmod(0o755)
            had = target.exists()
            if had:
                target.rename(old)
            try:
                fresh.rename(target)
            except OSError:
                if had:
                    old.rename(target)  # put the mirror that was there back
                raise
            return copied, len(skipped)
        finally:
            _remove(fresh)
            _remove(old.parent)


def _remove(folder: Path) -> None:
    """Delete a mirror folder whose files are read-only."""
    if not folder.exists():
        return
    for path in folder.rglob("*"):
        if path.is_file() and not path.is_symlink():
            path.chmod(0o644)
    shutil.rmtree(folder)


def check(target: Path, tracked: Iterable[Tracked], commit: str) -> list[str]:
    """What differs between the mirror and the commit: empty when every tracked file within the size
    limit is there with the commit's content, nothing else is there, and the note names the commit."""
    if not target.is_dir():
        return [f"There is no mirror at {target}."]
    problems = []
    expected = {item.path: item for item in tracked if item.size <= MAX_BYTES}
    present = {path.relative_to(target).as_posix() for path in target.rglob("*")
               if path.is_file() and path.name not in IGNORED} - {NOTE}
    for path in sorted(expected.keys() - present)[:20]:
        problems.append(f"missing: {path}")
    for path in sorted(present - expected.keys())[:20]:
        problems.append(f"not in the commit: {path}")
    for path in sorted(expected.keys() & present):
        if blob_hash((target / path).read_bytes()) != expected[path].blob:
            problems.append(f"differs from the commit: {path}")
            if len(problems) >= 40:
                break
    stamp = (target / NOTE).read_text(encoding="utf-8") if (target / NOTE).is_file() else ""
    if f"at commit `{commit}`" not in stamp:
        problems.append(f"{NOTE} doesn't name commit {commit}.")
    if any(path.is_dir() for path in target.parent.glob(STAGING + "*")):
        problems.append("A staging folder of an unfinished write is still in the Vault.")
    return problems
