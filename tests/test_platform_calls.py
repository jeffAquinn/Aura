"""The calls only one system has (the Windows design, phase W0, T3). Synthetic data only.

Three things the server asked of macOS alone: a rename that refuses to replace, a file's flags, and
who is using a folder. Each has its Linux form here, and where a system has no safe form the answer
is a refusal, never a quieter call that does less."""

import errno
import os

import pytest

from aura import personal_data, platform_paths
from aura import temp_cleanup as tc


def test_the_rename_that_refuses_to_replace_works_on_this_system(tmp_path):
    # macOS renameatx_np, Linux renameat2: the real call, on whichever this is.
    (tmp_path / "a").write_text("a")
    (tmp_path / "b").write_text("b")
    folder = os.open(tmp_path, os.O_RDONLY)
    try:
        with pytest.raises(OSError) as refused:
            tc._rename_exclusive(folder, "a", "b")
        assert refused.value.errno == errno.EEXIST
        assert (tmp_path / "a").read_text() == "a" and (tmp_path / "b").read_text() == "b"  # nothing replaced
        tc._rename_exclusive(folder, "a", "c")
        assert not (tmp_path / "a").exists() and (tmp_path / "c").read_text() == "a"
        with pytest.raises(OSError) as missing:
            tc._rename_exclusive(folder, "gone", "d")
        assert missing.value.errno == errno.ENOENT
    finally:
        os.close(folder)


def test_a_system_with_no_such_rename_refuses_and_never_falls_back(tmp_path, monkeypatch):
    class Bare:  # a C library with neither call
        pass

    monkeypatch.setattr(tc.ctypes, "CDLL", lambda *args, **kwargs: Bare())
    (tmp_path / "a").write_text("a")
    (tmp_path / "b").write_text("b")
    folder = os.open(tmp_path, os.O_RDONLY)
    try:
        for target in ("b", "c"):
            with pytest.raises(OSError) as refused:
                tc._rename_exclusive(folder, "a", target)
            assert refused.value.errno == errno.ENOSYS
    finally:
        os.close(folder)
    assert (tmp_path / "a").read_text() == "a" and (tmp_path / "b").read_text() == "b" and not (tmp_path / "c").exists()


@pytest.mark.parametrize("mac", [True, False])
def test_each_system_is_asked_for_its_own_rename(tmp_path, monkeypatch, mac):
    asked = []

    class Library:
        def renameatx_np(self, *args):
            asked.append(("renameatx_np", args[-1]))
            return 0

        def renameat2(self, *args):
            asked.append(("renameat2", args[-1]))
            return 0

    monkeypatch.setattr(tc.ctypes, "CDLL", lambda *args, **kwargs: Library())
    monkeypatch.setattr(platform_paths, "MAC", mac)
    tc._rename_exclusive(3, "a", "b")
    assert asked == [("renameatx_np", tc.RENAME_EXCL) if mac else ("renameat2", tc.RENAME_NOREPLACE)]


def test_a_file_is_copied_where_there_are_no_clones_and_no_flags(tmp_path, monkeypatch):
    # Linux: no fclonefileat, and a file's stat has no st_flags. The copy is made from the bytes, and
    # the flags are never asked for (this failed 70 tests on the first run on Linux).
    real = os.fstat

    class NoFlags:
        def __init__(self, info):
            self._info = info

        def __getattr__(self, name):
            if name == "st_flags":
                raise AttributeError("'os.stat_result' object has no attribute 'st_flags'")
            return getattr(self._info, name)

    monkeypatch.setattr(personal_data.os, "fstat", lambda fd: NoFlags(real(fd)))
    (tmp_path / "from").mkdir()
    (tmp_path / "to").mkdir()
    (tmp_path / "from" / "note.md").write_text("the bytes")
    source, target = os.open(tmp_path / "from", os.O_RDONLY), os.open(tmp_path / "to", os.O_RDONLY)
    try:
        assert personal_data._snapshot_file(source, target, "note.md") is True
    finally:
        os.close(source)
        os.close(target)
    assert (tmp_path / "to" / "note.md").read_text() == "the bytes"


@pytest.mark.parametrize("clone", [False, lambda fd, target, name, flags: -1])
def test_with_no_flags_in_a_files_stat_the_copy_is_still_made(tmp_path, monkeypatch, clone):
    # Whether there is no clone at all (Linux) or one that can't be made here: the bytes are copied.
    monkeypatch.setattr(personal_data, "_CLONE", clone)
    real = os.fstat

    class NoFlags:
        def __init__(self, info):
            self._info = info

        def __getattr__(self, name):
            if name == "st_flags":
                raise AttributeError("'os.stat_result' object has no attribute 'st_flags'")
            return getattr(self._info, name)

    monkeypatch.setattr(personal_data.os, "fstat", lambda fd: NoFlags(real(fd)))
    (tmp_path / "from").mkdir()
    (tmp_path / "to").mkdir()
    (tmp_path / "from" / "note.md").write_text("the bytes")
    source, target = os.open(tmp_path / "from", os.O_RDONLY), os.open(tmp_path / "to", os.O_RDONLY)
    try:
        assert personal_data._snapshot_file(source, target, "note.md") is True
    finally:
        os.close(source)
        os.close(target)
    assert (tmp_path / "to" / "note.md").read_text() == "the bytes"


def test_off_the_mac_there_is_no_reading_of_what_is_in_use_and_nothing_is_run(monkeypatch):
    # Linux's lsof and ps can miss an open file or a process's environment without saying so (code
    # review, 2026-12-24). Until a reading is built that can be trusted there, there is none, and
    # the cleanup removes nothing on a reading it doesn't have.
    assert tc.READS_IN_USE is platform_paths.MAC

    def run(*args, **kwargs):
        raise AssertionError("no command may be run for a reading this system doesn't have")

    monkeypatch.setattr(tc, "READS_IN_USE", False)
    assert tc.InUse.read(run=run) is None
