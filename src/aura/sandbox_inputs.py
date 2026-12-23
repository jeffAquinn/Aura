"""Security T3: the files a sandbox run may read, copied into a fresh private folder.

A run names Vault-relative files or folders. Only those are copied, at the same relative paths, into
a new folder outside the Vault that is mounted read-only at /vault and removed after the run. No
list means an empty folder. The Vault itself is never mounted.

- A named file is required: if it is missing, held, personal (when screened), a link, a special
  file or outside the Vault, the whole run is refused. Nothing partial is ever supplied for it.
- A member of a named folder that can't be supplied is left out and counted, never copied.
- Holds and the personal screen read the copy's own bytes, so what was checked is what is mounted.
- Saved chats and plan copies (private_places) are supplied only to a call that names them, and the
  Moments folder never.

The manifest (relative path -> SHA-256 of the copy) is what an approval is bound to: a changed
version, a changed folder or a broadened list gives another digest.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from aura import personal_data, private_places
from aura.holds import REFUSAL, Policy

PREFIX = "aura-inputs-"  # then the owning process's id: reconcile() removes what a dead one left
MAX_FILES = 20_000
MAX_ENTRIES = 30  # named entries in one call: the approval card lists every one
MAX_TOTAL = 2 << 30  # bytes, counted from what was copied
MOUNTED_AT = "/vault"
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class InputRefused(Exception):
    """A named input can't be supplied, so the run doesn't start. The text is for the agent: it never
    names a hold's case or says why content is held."""


class _Missing(Exception):
    pass


@dataclass(frozen=True)
class Staged:
    home: Path  # the private folder made for this run; removed whole
    folder: Path  # what is mounted at /vault
    manifest: dict[str, str]
    left_out: int  # members of named folders that weren't supplied

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(sorted(self.manifest.items())).encode()).hexdigest()

    def remove(self) -> None:
        shutil.rmtree(self.home, ignore_errors=True)


def _parts(entry: object, root_ok: bool = False) -> tuple[str, ...]:
    """A named entry as Vault-relative parts. '/vault/x' is read as 'x'; the Vault itself, another
    absolute path, '..' and hidden names are refused."""
    if not isinstance(entry, str) or not entry.isprintable():  # the card shows it: no line breaks or hidden marks
        raise InputRefused("Each entry in files is a Vault-relative path, for example 'notes/plan.md'.")
    text = entry.strip()
    if text == MOUNTED_AT or text.startswith(MOUNTED_AT + "/"):
        text = text[len(MOUNTED_AT):].lstrip("/")
    elif text.startswith(("/", "~")):
        raise InputRefused(f"'{entry}' isn't inside the Vault. Name files by their Vault-relative path.")
    parts = tuple(part for part in PurePosixPath(text).parts if part != ".")
    if any(part == ".." or part.startswith(".") for part in parts) or len(parts) > personal_data.MAX_DEPTH:
        raise InputRefused(f"'{entry}' can't be supplied: no '..' and no hidden names in a Vault-relative path.")
    if not parts and not root_ok:
        raise InputRefused("The whole Vault can't be supplied. Name the files or folders the run needs.")
    return parts


class _Job:
    def __init__(self, root: Path, folder: Path, policy: Policy, screen: bool, private: bool,
                 skip_dirs: frozenset[str] | set[str]):
        self.root, self.folder, self.policy, self.screen, self.private = root, folder, policy, screen, private
        self.skip_dirs = skip_dirs
        self.manifest: dict[str, str] = {}
        self.left_out = 0
        self.total = 0
        self.in_place = False  # is the entry being added itself inside saved chats or plan copies?

    def _shown(self, rel: str) -> bool:
        """May something at `rel` (a folder ends in '/') be supplied, as far as private places go?"""
        if private_places.place_of(rel) is None:
            return True
        return self.private and self.in_place

    def _descend(self, source: int, target: int, parts: tuple[str, ...], opened: list[int]) -> tuple[int, int]:
        """Open the folder `parts` under both trees, never through a link, making it in the copy."""
        for index, part in enumerate(parts):
            rel = "/".join(parts[: index + 1])
            if self.screen and (why := personal_data.personal_path(rel, is_dir=True)):
                raise InputRefused(personal_data.refusal(why))
            try:
                source = os.open(part, _DIR, dir_fd=source)
            except FileNotFoundError:
                raise _Missing from None
            except OSError:
                raise InputRefused(f"'{rel}' is a link or isn't a folder, so nothing under it can be supplied.") from None
            opened.append(source)
            try:
                os.mkdir(part, 0o755, dir_fd=target)
            except FileExistsError:
                pass
            target = os.open(part, _DIR, dir_fd=target)
            opened.append(target)
        return source, target

    def add(self, source: int, target: int, parts: tuple[str, ...], flat: bool) -> None:
        rel = "/".join(parts)
        # A folder this actor's copies leave out (Neo: build output, the source mirror) can't be named
        # either, at any depth. Folded, as the Mac's disk ignores case (security review, 2026-12-22).
        left_out = {name.casefold() for name in self.skip_dirs}
        if (parts and private_places.is_moment(rel)) or any(part.casefold() in left_out for part in parts):
            raise InputRefused(f"'{rel}' can't be supplied to the sandbox.")
        self.in_place = bool(parts) and private_places.place_of(rel + "/") is not None
        if self.in_place and not self.private:
            raise InputRefused(f"'{rel}' is in saved chats or plan copies, which this call wasn't shown.")
        opened: list[int] = []
        try:
            if flat:
                src, dst = self._descend(source, target, parts, opened)
                self._members(src, dst, parts, deep=False)
                return
            src, dst = self._descend(source, target, parts[:-1], opened)
            name = parts[-1]
            try:
                found = os.stat(name, dir_fd=src, follow_symlinks=False)
            except FileNotFoundError:
                raise _Missing from None
            if stat.S_ISDIR(found.st_mode):
                src, dst = self._descend(src, dst, (name,), opened)
                self._members(src, dst, parts, deep=True)
            elif stat.S_ISREG(found.st_mode):
                self._file(src, dst, name, rel, required=True)
            else:
                raise InputRefused(f"'{rel}' is a link or a special file, so it can't be supplied.")
        finally:
            for fd in reversed(opened):
                os.close(fd)

    def _members(self, source: int, target: int, parts: tuple[str, ...], deep: bool) -> None:
        for name in sorted(os.listdir(source)):
            if name.startswith("."):
                continue
            rel = "/".join((*parts, name))
            try:
                found = os.stat(name, dir_fd=source, follow_symlinks=False)
            except OSError:  # removed meanwhile
                continue
            if stat.S_ISREG(found.st_mode):
                self._file(source, target, name, rel, required=False)
            elif not stat.S_ISDIR(found.st_mode):
                self.left_out += 1  # a link or a special file is never copied
            elif deep and name.casefold() not in {skip.casefold() for skip in self.skip_dirs} and not private_places.is_moment(rel) and self._shown(rel + "/"):
                if len(parts) >= personal_data.MAX_DEPTH or (self.screen and personal_data.personal_path(rel, is_dir=True)):
                    self.left_out += 1
                    continue
                opened: list[int] = []
                try:
                    try:
                        inner, inner_target = self._descend(source, target, (name,), opened)
                    except (OSError, InputRefused, _Missing):  # swapped for a link, or removed, since it was seen
                        self.left_out += 1
                        continue
                    self._members(inner, inner_target, (*parts, name), deep=True)
                finally:
                    for fd in reversed(opened):
                        os.close(fd)

    def _file(self, source: int, target: int, name: str, rel: str, required: bool) -> None:
        def refuse(reason: str) -> None:
            if required:
                raise InputRefused(reason)
            self.left_out += 1

        if rel in self.manifest:
            return  # named twice, or inside a folder that was named too
        if not self._shown(rel):
            return  # a private neighbour: as if it weren't there
        if len(self.manifest) >= MAX_FILES:
            raise InputRefused(f"That is more than {MAX_FILES} files. Name fewer files or a smaller folder.")
        try:
            ahead = os.stat(name, dir_fd=source, follow_symlinks=False).st_size
        except OSError:
            ahead = 0
        if self.total + ahead > MAX_TOTAL:
            raise InputRefused("Those files are too large together. Name fewer files or a smaller folder.")
        if not personal_data._snapshot_file(source, target, name, linked_ok=not self.screen):
            return refuse(f"'{rel}' can't be copied as a plain file right now (it is a link, has another name, "
                          "or is being synced). Try again shortly.")
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=target)
            with os.fdopen(fd, "rb") as copy:
                size = os.fstat(copy.fileno()).st_size
                digest = hashlib.file_digest(copy, "sha256").hexdigest()
                # The copy in hand is what is judged, its time included (a copy keeps its source's):
                # the Vault file may have been moved or deleted since it was copied (Aura's review 5).
                held = self.policy.restricted and self.policy.matches(self.root / rel, digest, handle=copy)
        except OSError:
            os.unlink(name, dir_fd=target)
            return refuse(f"'{rel}' couldn't be read.")
        why = None if held or not self.screen else personal_data.personal_file(self.folder / rel, rel)
        if held or why:
            os.unlink(name, dir_fd=target)  # a copy that can't be removed raises: nothing unscreened is mounted
            return refuse(REFUSAL if held else personal_data.refusal(why or ""))
        self.manifest[rel] = digest
        self.total += size


def is_staged(source: Path) -> bool:
    """Is `source` the /vault folder of an input folder this process made (stage's `folder`)?"""
    real = Path(source).resolve()
    return (real.name == "vault" and real.parent.name.startswith(f"{PREFIX}{os.getpid()}-")
            and real.parent.parent == Path(tempfile.gettempdir()).resolve())


def stage(root: Path, files: Iterable[object], *, policy: Policy, screen: bool = False,
          private: bool = False, missing_ok: bool = False, shallow: Iterable[object] = (),
          skip_dirs: frozenset[str] | set[str] = frozenset()) -> Staged:
    """Copy the named `files` (files or whole folders) and the `shallow` folders (their own plain files
    only; '.' is the Vault's top level) of the Vault `root` into a fresh private folder.

    `policy`: the active holds, always given (holds.EMPTY says there are none; Aura's F3: a missing
    hold store must never read as "no holds"). `screen`: leave personal files out (work Neo asked for). `private`: the
    call names saved chats or plan copies, and its conversation was marked. `missing_ok`: a named input
    that isn't there supplies nothing instead of refusing (a skill reports that itself).
    Raises InputRefused, with nothing left behind, when a named input can't be supplied."""
    wanted = [(_parts(entry), False) for entry in files] + [(_parts(entry, root_ok=True), True) for entry in shallow]
    if len(wanted) > MAX_ENTRIES:
        raise InputRefused(f"That names more than {MAX_ENTRIES} entries. Name a folder, or fewer files.")
    if wanted and policy.unavailable:
        raise InputRefused(REFUSAL)  # hold state can't be read: nothing from the Vault is supplied
    home = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-"))
    try:
        folder = home / "vault"
        folder.mkdir(mode=0o755)
        job = _Job(root, folder, policy, screen, private, skip_dirs)
        if wanted:
            source = os.open(root, _DIR)
            try:
                target = os.open(folder, _DIR)
                try:
                    for parts, flat in wanted:
                        try:
                            job.add(source, target, parts, flat)
                        except _Missing:
                            if not missing_ok:
                                raise InputRefused(f"'{'/'.join(parts)}' isn't in the Vault. Check the path.") from None
                finally:
                    os.close(target)
            finally:
                os.close(source)
    except BaseException:
        shutil.rmtree(home, ignore_errors=True)
        raise
    return Staged(home, folder, job.manifest, job.left_out)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # another user's process: it exists
    return True


def reconcile() -> int:
    """Remove the input folders an earlier run abandoned (a crash, a kill, a power cut). Call once at
    startup, before any run: this process's own id counts as abandoned too (an earlier process had it).
    Another live process's folders are kept. Returns how many were removed."""
    removed = 0
    for path in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        pid = path.name[len(PREFIX):].split("-")[0]
        try:
            info = path.lstat()
        except OSError:
            continue
        if not pid.isdigit() or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            continue
        if int(pid) != os.getpid() and _alive(int(pid)):
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed += not path.exists()
    return removed
