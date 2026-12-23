"""Serialize decisions across local sessions. Commit intent before updating projections."""

import fcntl
import gzip
import io
import os
import stat
import zlib
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, model_validator

from aura.holds import keep_birth_time
from aura.moments.models import Identifier, Moment
from aura.moments.vault import FOLDERS, INDEX, render
from aura.private_places import MOMENTS

ARCHIVE = "state.json.gz"
LEGACY = "state.json"
MAX_STATE_BYTES = 128 * 1024 * 1024


def unpack(data: bytes) -> bytes:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as source:
            decoded = source.read(MAX_STATE_BYTES + 1)
    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise ValueError("Unreadable Moments archive") from exc
    if not decoded or len(decoded) > MAX_STATE_BYTES:
        raise ValueError("Invalid Moments archive size")
    return decoded


def write_state(fd: int, data: bytes):
    if len(data) > MAX_STATE_BYTES:
        raise ValueError("Moments archive exceeds the read limit")
    replace(fd, ARCHIVE, gzip.compress(data, compresslevel=9, mtime=0))


class State(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    vault: str
    records: list[Moment] = []
    removed: set[Identifier] = set()
    # Only hashes of previously published files, never paths supplied by the caller.
    published: dict[str, str] = {}

    @model_validator(mode="after")
    def unique(self):
        keys = {row.id for row in self.records}
        if len(keys) != len(self.records) or keys & self.removed:
            raise ValueError("Conflicting Moments history.")
        return self


@contextmanager
def directory(root: Path, relative: str):
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in Path(relative).parts:
            if part in ("/", ".."):
                raise ValueError("Invalid directory")
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read(fd: int, name: str) -> bytes | None:
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(handle, "rb") as stream:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Unsafe Moments file")
        return stream.read()


def replace(fd: int, name: str, content: bytes):
    temporary = f".{uuid4().hex}.tmp"
    handle = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        keep_birth_time(name, temporary, dir_fd=fd)  # decision 6: a rewritten file keeps its creation time
        os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


class Store:
    def __init__(self, data: Path, vault: Path):
        self.data, self.vault = data, vault

    @contextmanager
    def private_directory(self):
        if self.data.resolve().is_relative_to(self.vault.resolve()):
            raise ValueError("Private state must be outside the Vault.")
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        with directory(self.data, "moments") as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield fd

    @contextmanager
    def locked(self):
        with self.private_directory() as fd:
            legacy = read(fd, LEGACY)
            archive = read(fd, ARCHIVE)
            raw = unpack(archive) if archive is not None else legacy
            if legacy is not None and legacy != raw:
                raise ValueError("Conflicting Moments archives")
            state = State.model_validate_json(raw) if raw is not None else State(vault=str(self.vault.resolve()))
            if state.vault != str(self.vault.resolve()):
                raise ValueError("This review belongs to a different Vault.")
            if legacy is not None:
                # A crash can leave both formats. Only retire an identical, verified original.
                self.sync(fd, state, preflight=True)
                if archive is None:
                    write_state(fd, legacy)
                if unpack(read(fd, ARCHIVE) or b"") != legacy or read(fd, LEGACY) != legacy:
                    raise ValueError("Moments archive changed during migration")
                os.unlink(LEGACY, dir_fd=fd)
                os.fsync(fd)
            if raw:
                self.sync(fd, state)
            yield fd, state

    def initialize(self):
        """Explicitly lay out an empty library without creating a sample record."""
        with self.locked() as (fd, state):
            for folder in FOLDERS.values():
                with directory(self.vault, f"{MOMENTS}/{folder}"):
                    pass
            self.commit(fd, state)

    def commit(self, fd, state):
        self.sync(fd, state, preflight=True)
        write_state(fd, state.model_dump_json().encode())
        self.sync(fd, state)

    def sync(self, fd, state, preflight=False):
        desired = render(state.records)
        # Derive every permissible destination, including deletions, from validated IDs.
        permitted = set(desired)
        for key in state.removed:
            for folder in FOLDERS.values():
                permitted.add(f"{MOMENTS}/{folder}/{key}.md.gz")
        permitted.update({path.removesuffix(".gz") for path in permitted})
        if state.published.keys() - permitted:
            raise ValueError("Invalid publication history.")
        # Publish the new copies and index before retiring any old paths.
        obsolete = state.published.keys() - desired.keys()
        for path in [*sorted(desired.keys() - {INDEX}), INDEX, *sorted(obsolete)]:
            value = desired.get(path)
            with directory(self.vault, str(Path(path).parent)) as parent:
                name = Path(path).name
                current = read(parent, name)
                if current == value:
                    continue
                if current is not None and sha256(current).hexdigest() != state.published.get(path):
                    raise ValueError("A Moments file has local edits. Preserve it before rebuilding.")
                if preflight:
                    continue
                if value is None:
                    os.unlink(name, dir_fd=parent)
                    os.fsync(parent)
                else:
                    replace(parent, name, value)
        if preflight:
            return
        hashes = {p: sha256(data).hexdigest() for p, data in desired.items()}
        if hashes != state.published:
            state.published = hashes
            write_state(fd, state.model_dump_json().encode())
