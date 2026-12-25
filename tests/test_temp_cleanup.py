"""temp_cleanup (disk-cleanup.md T1): old, unused /private/tmp entries are listed and removed;
anything in use, changed recently, or not ours stays."""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from pathlib import Path

import pytest

from aura import temp_cleanup as tc

DAY = 24 * 3600
# "Changed" is the later of mtime and ctime, and no test can set ctime back: the module's clock is
# moved two days on instead, and each file's mtime is set relative to it.
NOW = time.time() + 2 * DAY


@pytest.fixture(autouse=True)
def later_clock(monkeypatch):
    monkeypatch.setattr(tc, "_now", lambda: NOW)


def _age(path: Path, seconds: float) -> None:
    """Set the path and everything under it to `seconds` before the module's clock."""
    when = NOW - seconds
    for current, dirs, files in os.walk(path):
        for name in dirs + files:
            os.utime(Path(current) / name, (when, when), follow_symlinks=False)
    os.utime(path, (when, when), follow_symlinks=False)


def _folder(root: Path, name: str, age: float, size: int = 1000) -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "data.bin").write_bytes(b"x" * size)
    _age(path, age)
    return path


def _idle() -> tc.InUse:
    return tc.InUse(open_paths=[], commands=[])



@pytest.fixture(autouse=True)
def _a_system_with_a_reading(monkeypatch):
    # These tests feed the Mac's lsof and ps output to the reading. Off the Mac there is none
    # (tc.READS_IN_USE): tests/test_platform_calls.py says what happens then.
    monkeypatch.setattr(tc, "READS_IN_USE", True)


@pytest.fixture
def tmp(tmp_path) -> Path:
    root = tmp_path / "tmp"
    root.mkdir()
    return root.resolve()  # removal refuses a path with a link above it


def _paths(items) -> set[str]:
    return {i.path.name for i in items}


def test_old_aura_scratch_is_listed_and_recent_or_foreign_names_are_not(tmp):
    _folder(tmp, "aura-reason-focus", 25 * 3600)
    _folder(tmp, "Aura-Old-Log", 25 * 3600)
    _folder(tmp, "aura-fresh", 3600)
    _folder(tmp, "someone-else", 30 * 3600)
    stale = _folder(tmp, "aura-inner-fresh", 30 * 3600)
    (stale / "new.txt").write_text("written just now")
    os.utime(stale / "new.txt", (NOW, NOW))

    items = tc.candidates(tmp, usage=_idle())

    assert _paths(items) == {"aura-reason-focus", "Aura-Old-Log"}
    assert all(i.kind == "scratch" and i.bytes > 0 for i in items)


def test_anything_in_use_is_kept_whether_open_or_named_on_a_command_line(tmp):
    _folder(tmp, "aura-open", 30 * 3600)
    _folder(tmp, "aura-named", 30 * 3600)
    _folder(tmp, "aura-named2", 30 * 3600)
    usage = tc.InUse(open_paths=[str(tmp / "aura-open" / "data.bin")],
                     commands=[f"python run.py --data {tmp / 'aura-named'}/x"])

    assert _paths(tc.candidates(tmp, usage=usage)) == {"aura-named2"}


def test_a_command_line_naming_the_tmp_alias_counts_as_in_use(tmp, monkeypatch):
    _folder(tmp, "aura-alias", 30 * 3600)
    monkeypatch.setattr(tc, "ALIASES", {str(tmp): "/tmp-alias"})
    usage = tc.InUse(open_paths=[], commands=["tail -f /tmp-alias/aura-alias/log"])

    assert tc.candidates(tmp, usage=usage) == []


def test_an_unreadable_usage_lists_nothing(tmp, monkeypatch):
    _folder(tmp, "aura-old", 30 * 3600)
    monkeypatch.setattr(tc.InUse, "read", classmethod(lambda cls, run=None: None))

    assert tc.candidates(tmp) == []


def test_on_a_system_with_no_reading_nothing_is_listed_or_removed(tmp, monkeypatch):
    # Off the Mac (tc.READS_IN_USE): an old folder nothing is using is still not listed, and an item
    # someone listed with a reading is kept when the removal asks again and gets none.
    old = _folder(tmp, "aura-old", 30 * 3600)
    items = tc.candidates(tmp, usage=_idle())
    assert _paths(items) == {"aura-old"}
    monkeypatch.setattr(tc, "READS_IN_USE", False)
    assert tc.candidates(tmp) == []
    result = tc.remove(items, tmp)
    assert old.is_dir() and any(old.iterdir()), result


def test_entries_owned_by_another_user_are_never_listed(tmp):
    _folder(tmp, "aura-old", 30 * 3600)

    assert tc.candidates(tmp, usage=_idle(), uid=os.getuid() + 1) == []


def test_claude_code_temp_lists_old_sessions_only(tmp):
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    _folder(claude / "s", "222222222222", 600)
    _folder(claude / "-Users-me-code-Proj", "old-session-uuid", 30 * 3600)
    _folder(claude / "-Users-me-code-Proj", "live-session-uuid", 60)
    _folder(claude, "bundled-skills", 30 * 3600)
    _folder(claude, "bash-edit-diff", 30 * 3600)

    items = tc.candidates(tmp, usage=_idle())

    assert _paths(items) == {"111111111111", "old-session-uuid"}
    assert {i.kind for i in items} == {"claude"}


def test_a_pytest_leftover_follows_the_lock_rule(tmp):
    quiet = _folder(tmp, "aura-pytest-quiet", 3600)
    (tmp / "aura-pytest-quiet.lock").touch()
    held = _folder(tmp, "aura-pytest-held", 3600)
    (tmp / "aura-pytest-held.lock").touch()
    lockless = _folder(tmp, "aura-pytest-lockless", 25 * 3600)
    _folder(tmp, "aura-pytest-young", 60).with_name("aura-pytest-young.lock").touch()
    fd = os.open(tmp / "aura-pytest-held.lock", os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        items = {i.path.name: i.kind for i in tc.candidates(tmp, usage=_idle())}
    finally:
        os.close(fd)

    assert items == {quiet.name: "tests", lockless.name: "scratch"}
    assert held.exists()


def test_remove_rechecks_each_item_and_keeps_what_changed_or_became_busy(tmp, monkeypatch):
    gone = _folder(tmp, "aura-gone", 30 * 3600)
    touched = _folder(tmp, "aura-touched", 30 * 3600)
    busy = _folder(tmp, "aura-busy", 30 * 3600)
    items = tc.candidates(tmp, usage=_idle())
    assert _paths(items) == {"aura-gone", "aura-touched", "aura-busy"}

    (touched / "new.txt").write_text("the user came back to it")
    os.utime(touched / "new.txt", (NOW, NOW))
    later = tc.InUse(open_paths=[str(busy / "data.bin")], commands=[])
    removed, kept = tc.remove(items, tmp, read=lambda: later)

    assert _paths(removed) == {"aura-gone"} and not gone.exists()
    assert _paths(kept) == {"aura-touched", "aura-busy"}
    assert touched.exists() and busy.exists()


def test_remove_takes_a_link_away_without_following_it(tmp, tmp_path):
    target = tmp_path / "precious"
    target.mkdir()
    (target / "keep.txt").write_text("never removed")
    link = tmp / "aura-link"
    link.symlink_to(target)
    _age(link, 30 * 3600)

    items = tc.candidates(tmp, usage=_idle())
    removed, _ = tc.remove(items, tmp, read=lambda: _idle())

    assert _paths(removed) == {"aura-link"}
    assert not os.path.lexists(link) and (target / "keep.txt").read_text() == "never removed"


def test_remove_never_touches_a_path_it_did_not_list(tmp, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _age(outside, 30 * 3600)
    fake = tc.Item(path=outside, bytes=1, kind="scratch")

    removed, kept = tc.remove([fake], tmp, read=lambda: _idle())

    assert removed == [] and kept == [fake] and outside.exists()


def test_remove_of_a_pytest_leftover_takes_its_lock_file_too(tmp):
    quiet = _folder(tmp, "aura-pytest-quiet", 3600)
    lock = tmp / "aura-pytest-quiet.lock"
    lock.touch()

    removed, _ = tc.remove(tc.candidates(tmp, usage=_idle()), tmp, read=lambda: _idle())

    assert _paths(removed) == {"aura-pytest-quiet"}
    assert not quiet.exists() and not lock.exists()


def test_an_old_mtime_set_by_tar_or_touch_does_not_make_new_files_old(tmp, monkeypatch):
    # Code review, 2026-12-15: an extracted or copied tree keeps old mtimes; its ctime is now.
    monkeypatch.setattr(tc, "_now", time.time)
    extracted = tmp / "aura-review"
    extracted.mkdir()
    (extracted / "repo.txt").write_text("just extracted")
    when = time.time() - 30 * 24 * 3600
    for path in (extracted / "repo.txt", extracted):
        os.utime(path, (when, when))
    assert tc.candidates(tmp, usage=_idle()) == []


def test_claude_temp_stays_while_any_claude_code_runs(tmp):
    # Code review, 2026-12-15: an open session may sit idle for a day holding nothing open.
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    _folder(tmp, "aura-old", 30 * 3600)
    for running in (["claude"], ["/usr/local/bin/claude --resume x"]):
        usage = tc.InUse(open_paths=[], commands=running)
        assert _paths(tc.candidates(tmp, usage=usage)) == {"aura-old"}
    assert usage.claude_running and not tc.InUse([], ["claudette", "vim claude.md"]).claude_running


def test_a_claude_folder_others_may_write_or_a_linked_group_is_never_walked(tmp, tmp_path):
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    claude.chmod(0o777)
    assert tc.candidates(tmp, usage=_idle()) == []
    claude.chmod(0o755)
    elsewhere = tmp_path / "elsewhere"
    _folder(elsewhere, "222222222222", 30 * 3600)
    _age(claude, 30 * 3600)
    (claude / "-Users-me-Proj").symlink_to(elsewhere)
    assert _paths(tc.candidates(tmp, usage=_idle())) == {"111111111111"}


def test_remove_refuses_a_path_reached_through_a_link(tmp, tmp_path):
    item = _folder(tmp, "aura-old", 30 * 3600)
    linked = tmp_path / "linked-tmp"
    linked.symlink_to(tmp)
    via_link = tc.Item(path=linked / "aura-old", bytes=1, kind="scratch")

    removed, kept = tc.remove([via_link], linked, read=lambda: _idle())

    assert removed == [] and kept == [via_link] and item.exists()


def _inspected(*sources: str) -> str:
    """What `docker inspect -f '{{json .Mounts}}'` prints for one container with these bind mounts
    (and a tmpfs): one line of JSON."""
    mounts = [{"Type": "bind", "Source": s, "Destination": f"/m{i}", "RW": True} for i, s in enumerate(sources)]
    return json.dumps(mounts + [{"Type": "tmpfs", "Source": "", "Destination": "/run"}]) + "\n"


def test_in_use_is_read_from_open_files_environments_and_container_mounts(monkeypatch):
    def run(argv, **kw):
        out = {"lsof": "p1\nn/private/tmp/aura-open/f\n", "ps": "claude\nAURA_DATA_DIR=/private/tmp/aura-env x\n"}
        name = os.path.basename(argv[0])
        if name == "docker":
            out = "abc\n" if argv[1] == "ps" else _inspected("/private/tmp/aura-mounted")
            return tc.subprocess.CompletedProcess(argv, 0, out, "")
        return tc.subprocess.CompletedProcess(argv, 0, out[name], "")

    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    usage = tc.InUse.read(run=run)
    assert usage is not None and usage.claude_running
    assert all(usage.touches(Path(f"/private/tmp/aura-{n}")) for n in ("open", "env", "mounted"))

    def broken_docker(argv, **kw):
        if os.path.basename(argv[0]) == "docker" and argv[1] == "inspect":
            return tc.subprocess.CompletedProcess(argv, 1, "", "error")
        return run(argv, **kw)

    assert tc.InUse.read(run=broken_docker) is None


# ── Aura's HOLD, 2026-12-15: an unreadable scan never counts as "nothing in use", what is in use is
# read again before each removal, and a path whose entry was replaced is kept. ──

def _reader(lsof=(0, "p1\nn/private/tmp/aura-open/f\n"), docker_ps=(0, "", "")):
    def run(argv, **kw):
        name = os.path.basename(argv[0])
        if name == "lsof":
            return tc.subprocess.CompletedProcess(argv, lsof[0], lsof[1], "")
        if name == "ps":
            return tc.subprocess.CompletedProcess(argv, 0, "zsh\n", "")
        if argv[1] == "ps":
            return tc.subprocess.CompletedProcess(argv, *docker_ps)
        return tc.subprocess.CompletedProcess(argv, 0, "", "")
    return run


def test_a_container_mounting_a_folder_above_an_item_keeps_it(tmp, monkeypatch):
    # Aura's HOLD, round 3: a container mounting /private/tmp can use /private/tmp/aura-old.
    monkeypatch.setattr(tc, "ALIASES", {"/private/tmp": "/tmp"})  # the Mac's names below, whichever platform runs this
    item = Path("/private/tmp/aura-old")
    for mount in ("/private/tmp", "/tmp", "/private/tmp/", "/private", "/", "/private/tmp/aura-old",
                  "/private/tmp/aura-old/inner", "/tmp/aura-old/inner"):
        assert tc.InUse([], [], mounts=[mount]).touches(item), mount
    for mount in ("/private/tmp/aura-older", "/private/tmp/other", "/Users/me/project", "/private/var"):
        assert not tc.InUse([], [], mounts=[mount]).touches(item), mount
    # Every name the mount may go by (code review): Docker Desktop's VM prefix, another case (APFS
    # ignores case), and a link that leads to the item or above it.
    for mount in ("/host_mnt/private/tmp", "/host_mnt/tmp/aura-old", "/Private/Tmp", "/TMP", "/private/TMP/aura-old"):
        assert tc.InUse([], [], mounts=[mount]).touches(item), mount
    _folder(tmp, "aura-linked", 30 * 3600)
    os.symlink(tmp / "aura-linked", tmp / "scratch-link")
    os.symlink(tmp, tmp.parent / "tmp-link")
    for mount in (tmp / "scratch-link", tmp.parent / "tmp-link"):
        assert tc.InUse([], [], mounts=[str(mount)]).touches(tmp / "aura-linked"), mount
    assert not tc.InUse([], [], mounts=[str(tmp / "scratch-link")]).touches(tmp / "aura-other")
    (tmp / "scratch-link").unlink()
    (tmp.parent / "tmp-link").unlink()

    # Read from docker, through to a clear: a container mounting the item's parent keeps it.
    old = _folder(tmp, "aura-old", 30 * 3600)
    [listed] = [i for i in tc.candidates(tmp, usage=_idle()) if i.path == old]
    parent = tc.InUse(open_paths=[], commands=[], mounts=[str(tmp)])
    assert tc.candidates(tmp, usage=parent) == []
    assert tc.remove([listed], tmp, read=lambda: parent)[0] == [] and old.exists()

    def run(argv, **kw):
        name = os.path.basename(argv[0])
        if name == "lsof":
            return tc.subprocess.CompletedProcess(argv, 0, "p1\nn/dev/null\n", "")
        if name == "ps":
            return tc.subprocess.CompletedProcess(argv, 0, "zsh\n", "")
        out = "abc\n" if argv[1] == "ps" else _inspected("/tmp")
        return tc.subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    usage = tc.InUse.read(run=run)
    assert usage is not None and usage.mounts == ["/tmp"] and usage.touches(item)


def test_a_mounted_folder_is_named_exactly_as_docker_has_it(tmp, monkeypatch):
    # Aura's HOLD, round 4: a mounted folder named "aura-old " (a trailing space) was read as
    # "aura-old" and its own folder counted as unused.
    spaced = _folder(tmp, "aura-old ", 30 * 3600)
    [listed] = tc.candidates(tmp, usage=_idle())
    assert listed.path == spaced

    def run(argv, **kw):
        name = os.path.basename(argv[0])
        if name == "lsof":
            return tc.subprocess.CompletedProcess(argv, 0, "p1\nn/dev/null\n", "")
        if name == "ps":
            return tc.subprocess.CompletedProcess(argv, 0, "zsh\n", "")
        out = "abc\n" if argv[1] == "ps" else _inspected(str(spaced), "/private/tmp/two\nlines")
        return tc.subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    usage = tc.InUse.read(run=run)
    assert usage is not None and usage.mounts == [str(spaced), "/private/tmp/two\nlines"]
    assert tc.candidates(tmp, usage=usage) == []  # not listed
    assert tc.remove([listed], tmp, read=lambda: usage)[0] == [] and spaced.exists()  # nor removed after
    assert not usage.touches(tmp / "aura-old")  # a folder without the space isn't the mounted one
    assert tc._mount_sources("null\n", 1) == []  # a container with no mounts
    # Lines end only at "\n": a name holding U+0085 or U+2028, which JSON may leave as they are, is one path.
    odd = "/private/tmp/aura-\u0085x\u2028y"
    assert tc._mount_sources(json.dumps([{"Type": "bind", "Source": odd}], ensure_ascii=False) + "\n", 1) == [odd]
    # Anything else isn't Docker's answer, and can't be read: nothing may be removed (code review).
    for bad, asked in (("/private/tmp/x\n", 1), ("{}\n", 1), ('["/private/tmp/x"]\n', 1),
                       ('[{"Source": 5}]\n', 1), ('[{"Source": " /private/tmp/lead"}]\n', 1),
                       ('[{"Source": "private/tmp/x"}]\n', 1), ("", 1), ("[]\n", 2), ("[]\n[]\n", 1)):
        assert tc._mount_sources(bad, asked) is None, (bad, asked)


def test_a_bind_mount_without_its_path_keeps_everything(tmp, monkeypatch):
    # Aura's HOLD, round 5: only a mount with no host side by its nature (a tmpfs) is skipped; a bind
    # mount without its path is an incomplete answer, never "no mount".
    for answer, expected in (('[{"Type":"bind"}]', None), ('[{"Type":"bind","Source":null}]', None),
                             ('[{"Type":"bind","Source":""}]', None), ('[{"Type":"volume","Source":""}]', None),
                             ('[{"Source":""}]', None), ('[{"Type":"tmpfs","Source":""}]', []),
                             ('[{"Type":"tmpfs"}]', []), ('[{"Type":["tmpfs"],"Source":""}]', None),
                             ('[{"Type":{"t":"tmpfs"},"Source":""}]', None),
                             # Aura's round 6: a Type that isn't a string is unreadable with a path too.
                             ('[{"Type":["tmpfs"],"Source":"/private/tmp/aura-old"}]', None),
                             ('[{"Type":5,"Source":"/private/tmp/aura-old"}]', None),
                             # Aura's round 7: an explicit null Type isn't a missing one.
                             ('[{"Type":null,"Source":"/private/tmp/aura-old"}]', None),
                             ('[{"Type":null,"Source":""}]', None),
                             ('[{"Type":"bind","Source":"/private/tmp/aura-old"}]', ["/private/tmp/aura-old"]),
                             ('[{"Source":"/private/tmp/aura-old"}]', ["/private/tmp/aura-old"])):
        assert tc._mount_sources(answer + "\n", 1) == expected, answer

    old = _folder(tmp, "aura-old", 30 * 3600)
    [listed] = tc.candidates(tmp, usage=_idle())

    def run(argv, **kw):
        name = os.path.basename(argv[0])
        if name == "lsof":
            return tc.subprocess.CompletedProcess(argv, 0, "p1\nn/dev/null\n", "")
        if name == "ps":
            return tc.subprocess.CompletedProcess(argv, 0, "zsh\n", "")
        out = "abc\n" if argv[1] == "ps" else '[{"Type":"bind","Source":null,"Destination":"/data"}]\n'
        return tc.subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    assert tc.InUse.read(run=run) is None
    # The listing and the clear take their own readings: both see this Docker answer.
    real_read = tc.InUse.read
    monkeypatch.setattr(tc.InUse, "read", lambda run=None, timeout=60: real_read(run=fake_run, timeout=timeout))
    fake_run = run
    assert tc.candidates(tmp) == []  # not listed
    assert tc.remove([listed], tmp)[0] == [] and old.exists()  # nor removed after it was listed


def test_lsof_that_fails_partway_counts_as_unreadable(monkeypatch):
    monkeypatch.setattr(tc.shutil, "which", lambda name: None)
    assert tc.InUse.read(run=_reader()) is not None
    # Exit 1 with partial output: some process wasn't read, so it may be using a candidate.
    assert tc.InUse.read(run=_reader(lsof=(1, "p1\nn/private/tmp/aura-open/f\n"))) is None


def test_docker_is_read_as_idle_only_when_its_daemon_is_not_there(monkeypatch):
    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    down = "failed to connect to the docker API at unix:///x.sock; check if the path is correct and if the daemon is running: dial unix /x.sock: connect: no such file or directory"
    assert tc.InUse.read(run=_reader(docker_ps=(1, "", down))) is not None
    refused = "Cannot connect to the Docker daemon at unix:///x.sock: connect: connection refused"
    assert tc.InUse.read(run=_reader(docker_ps=(1, "", refused))) is not None
    # The generic prefix alone says nothing about why (Aura's HOLD, round 2): unreadable.
    generic = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"
    assert tc.InUse.read(run=_reader(docker_ps=(1, "", generic))) is None
    prefix = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock: "
    for why in ("dial unix /var/run/docker.sock: connect: permission denied",
                "dial unix /var/run/docker.sock: i/o timeout",
                "context deadline exceeded",
                "connect: no such file or directory (permission denied on the context)",
                "connect: connection refused after timeout"):
        assert tc.InUse.read(run=_reader(docker_ps=(1, "", prefix + why))) is None, why
    # Any other failure (permission, a timeout inside docker, a broken context) is unreadable.
    assert tc.InUse.read(run=_reader(docker_ps=(1, "", "permission denied while trying to connect"))) is None
    assert tc.InUse.read(run=_reader(docker_ps=(125, "", "error during connect: context deadline exceeded"))) is None


def test_what_is_in_use_is_read_again_before_each_removal(tmp):
    first = _folder(tmp, "aura-first", 30 * 3600)
    second = _folder(tmp, "aura-second", 30 * 3600)
    items = sorted(tc.candidates(tmp, usage=_idle()), key=lambda i: i.path.name)
    reads = []

    def read():
        # The second item becomes busy while the first is being removed.
        reads.append(1)
        return _idle() if len(reads) == 1 else tc.InUse(open_paths=[str(second / "data.bin")], commands=[])

    removed, kept = tc.remove(items, tmp, read=read)

    assert [i.path for i in removed] == [first] and [i.path for i in kept] == [second]
    assert not first.exists() and second.exists() and len(reads) == 2


def test_an_unreadable_scan_at_removal_keeps_everything(tmp):
    item = _folder(tmp, "aura-old", 30 * 3600)
    removed, kept = tc.remove(tc.candidates(tmp, usage=_idle()), tmp, read=lambda: None)
    assert removed == [] and len(kept) == 1 and item.exists()


def test_a_listed_path_whose_entry_was_replaced_is_kept(tmp):
    old = _folder(tmp, "aura-old", 30 * 3600)
    [listed] = tc.candidates(tmp, usage=_idle())
    # Something else now sits at the same path, and it is old too.
    os.rename(old, tmp / "aura-moved-away")
    _folder(tmp, "aura-old", 30 * 3600)

    removed, kept = tc.remove([listed], tmp, read=_idle)

    assert removed == [] and kept == [listed] and (tmp / "aura-old" / "data.bin").exists()


def test_removal_never_goes_through_a_link_swapped_in_above_the_item(tmp, tmp_path):
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", "111111111111", 30 * 3600)
    _age(claude, 30 * 3600)
    [listed] = tc.candidates(tmp, usage=_idle())
    elsewhere = tmp_path / "elsewhere" / "s"
    _folder(elsewhere, "111111111111", 30 * 3600)
    # After listing, `s` is swapped for a link to a folder holding an entry of the same name.
    os.rename(claude / "s", claude / "s-real")
    (claude / "s").symlink_to(elsewhere)

    removed, _ = tc.remove([listed], tmp, read=_idle)

    assert removed == [] and (elsewhere / "111111111111" / "data.bin").exists()


def test_the_removal_itself_refuses_a_link_above_or_a_replaced_entry(tmp, tmp_path):
    # The last step, past every earlier check: the race Aura's HOLD names (check, then a swap).
    real = tmp / "real"
    item = _folder(real, "aura-old", 30 * 3600)
    listed = tc.Item(item, 1, "scratch", tc._ident(item))
    linked = tmp / "linked"
    linked.symlink_to(real)
    with pytest.raises(OSError):
        tc._remove_one(tc.Item(linked / "aura-old", 1, "scratch", listed.ident))
    assert item.exists()

    item.rename(real / "aura-moved")
    _folder(real, "aura-old", 30 * 3600)
    assert tc._remove_one(listed) is False and (real / "aura-old" / "data.bin").exists()
    assert tc._remove_one(tc.Item(item, 1, "scratch", tc._ident(item))) is True and not item.exists()


def test_an_entry_swapped_in_at_the_last_moment_is_put_back_not_removed(tmp, monkeypatch):
    item = _folder(tmp, "aura-old", 30 * 3600)
    listed = tc.Item(item, 1, "scratch", tc._ident(item))
    real_rename = tc._rename_exclusive
    swapped = []

    def rename(fd, src, dst):
        if not swapped:  # just before the move aside, another folder takes the name
            swapped.append(1)
            os.rename(item, tmp / "aura-original")
            _folder(tmp, "aura-old", 30 * 3600)
        return real_rename(fd, src, dst)

    monkeypatch.setattr(tc, "_rename_exclusive", rename)
    assert tc._remove_one(listed) is False
    assert (tmp / "aura-old" / "data.bin").exists() and (tmp / "aura-original").exists()
    assert not [p for p in tmp.iterdir() if p.name.startswith(tc.ASIDE)]


def _test_run(tmp: Path, name: str) -> Path:
    path = _folder(tmp, name, 2 * 3600)
    tc.lock_path(path).touch()
    _age(path, 2 * 3600)
    return path


def test_a_stopped_test_run_is_removed_under_its_lock_with_its_lock_file(tmp):
    path = _test_run(tmp, "aura-pytest-old")
    [listed] = tc.candidates(tmp, usage=_idle())
    removed, _ = tc.remove([listed], tmp, read=_idle)
    assert removed == [listed] and not path.exists() and not tc.lock_path(path).exists()


def test_a_stopped_test_run_busy_or_replaced_at_removal_is_kept(tmp):
    path = _test_run(tmp, "aura-pytest-busy")
    [listed] = tc.candidates(tmp, usage=_idle())
    busy = tc.InUse(open_paths=[str(path / "data.bin")], commands=[])
    assert tc.remove([listed], tmp, read=lambda: busy)[0] == [] and path.exists()

    path.rename(tmp / "aura-elsewhere")
    _test_run(tmp, "aura-pytest-busy")
    assert tc.remove([listed], tmp, read=_idle)[0] == [] and (tmp / "aura-pytest-busy" / "data.bin").exists()


def test_a_clear_past_its_time_budget_keeps_the_rest(tmp):
    _folder(tmp, "aura-one", 30 * 3600)
    _folder(tmp, "aura-two", 30 * 3600)
    removed, kept = tc.remove(tc.candidates(tmp, usage=_idle()), tmp, read=_idle, budget_s=0)
    assert removed == [] and len(kept) == 2 and (tmp / "aura-one").exists()


def test_a_test_runs_lock_is_free_while_it_is_read_and_walked(tmp):
    # Code review, 2026-12-15: a pytest run waiting for that lock must never wait on the slow steps.
    path = _test_run(tmp, "aura-pytest-old")
    [listed] = tc.candidates(tmp, usage=_idle())
    free_during_read = []

    def read():
        fd = os.open(tc.lock_path(path), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            free_during_read.append(True)
        except OSError:
            free_during_read.append(False)
        finally:
            os.close(fd)
        return _idle()

    removed, _ = tc.remove([listed], tmp, read=read)
    assert removed == [listed] and free_during_read == [True]


def test_a_leftover_set_aside_is_listed_and_judged_again(tmp):
    _folder(tmp, f"{tc.ASIDE}0123abcd", 30 * 3600)
    claude = tmp / f"claude-{os.getuid()}"
    _folder(claude / "s", f"{tc.ASIDE}4567ef01", 30 * 3600)
    _age(claude, 30 * 3600)
    assert _paths(tc.candidates(tmp, usage=_idle())) == {f"{tc.ASIDE}0123abcd", f"{tc.ASIDE}4567ef01"}


def test_a_swapped_in_entry_whose_name_was_taken_again_is_kept_hidden_never_replaced(tmp, monkeypatch):
    item = _folder(tmp, "aura-old", 30 * 3600)
    listed = tc.Item(item, 1, "scratch", tc._ident(item))
    real_rename = tc._rename_exclusive
    calls = []

    def rename(fd, src, dst):
        calls.append(dst)
        if len(calls) == 1:  # before the move aside: another folder takes the name
            os.rename(item, tmp / "aura-original")
            _folder(tmp, "aura-old", 30 * 3600)
        if len(calls) == 2:  # before the put-back: a new file takes the name again
            (tmp / "aura-old").write_text("new work")
        return real_rename(fd, src, dst)

    monkeypatch.setattr(tc, "_rename_exclusive", rename)
    assert tc._remove_one(listed) is False
    assert (tmp / "aura-old").read_text() == "new work"  # never replaced
    [hidden] = [p for p in tmp.iterdir() if p.name.startswith("." + tc.KEPT)]
    assert (hidden / "data.bin").exists()  # the swapped-in folder, kept
    assert hidden.name not in _paths(tc.candidates(tmp, usage=_idle()))


def test_an_age_walk_past_its_deadline_counts_as_changed(tmp):
    old = _folder(tmp, "aura-old", 30 * 3600)
    (old / "sub").mkdir()
    _age(old, 30 * 3600)
    assert tc.changed_since(old, NOW - DAY) is False
    assert tc.changed_since(old, NOW - DAY, deadline=time.monotonic() - 1) is True


def test_a_whole_reading_ends_within_its_timeout(monkeypatch):
    # Code review, 2026-12-15: each command used to get the whole timeout, docker its own fixed ones.
    monkeypatch.setattr(tc.shutil, "which", lambda name: "/fake/docker" if name == "docker" else None)
    given = []
    clock = [0.0]
    monkeypatch.setattr(tc.time, "monotonic", lambda: clock[0])

    def run(argv, timeout, **kw):
        given.append(timeout)
        clock[0] += 4  # every command takes 4 s
        out = "abc\n" if argv[1:2] == ["ps"] else "p1\nn/x\n"
        return tc.subprocess.CompletedProcess(argv, 0, out, "")

    assert tc.InUse.read(run=run, timeout=10) is None  # lsof 4 s, ps 4 s, docker ps 4 s: past 10 s
    assert given == [10, 6, 2]


def test_deleting_what_was_set_aside_never_holds_up_the_answer(tmp, monkeypatch):
    _folder(tmp, "aura-old", 30 * 3600)
    started = threading.Event()
    release = threading.Event()
    real = tc._delete_aside

    def slow(fd, aside, ident):
        started.set()
        release.wait(5)
        real(fd, aside, ident)

    monkeypatch.setattr(tc, "_delete_aside", slow)
    removed, _ = tc.remove(tc.candidates(tmp, usage=_idle()), tmp, read=_idle)
    assert len(removed) == 1 and not (tmp / "aura-old").exists()
    assert [p for p in tmp.iterdir() if p.name.startswith(tc.ASIDE)]  # answered while the deletion waits
    assert started.wait(5)
    release.set()
    for _ in range(100):
        if not [p for p in tmp.iterdir() if p.name.startswith(tc.ASIDE)]:
            break
        time.sleep(0.05)
    assert not [p for p in tmp.iterdir() if p.name.startswith(tc.ASIDE)]


def test_an_entry_replacing_the_set_aside_one_before_deletion_survives(tmp):
    # Aura's HOLD, round 2: the deletion must remove only the entry verified at the set-aside name.
    _folder(tmp, "aura-old", 30 * 3600)
    [listed] = tc.candidates(tmp, usage=_idle())
    fd, aside, ident = tc._set_aside(listed)
    (tmp / aside).rename(tmp / "aura-original-moved")
    (tmp / aside).mkdir()
    (tmp / aside / "someone-else.txt").write_text("keep me")
    tc._delete_aside(fd, aside, ident)
    assert (tmp / aside / "someone-else.txt").read_text() == "keep me"

    _folder(tmp, "aura-file-case", 30 * 3600)
    [listed] = [i for i in tc.candidates(tmp, usage=_idle()) if i.path.name == "aura-file-case"]
    fd, aside, ident = tc._set_aside(listed)
    (tmp / aside).rename(tmp / "aura-file-case-moved")
    (tmp / aside).write_text("a file put in its place")
    tc._delete_aside(fd, aside, ident)
    assert (tmp / aside).read_text() == "a file put in its place"


def test_the_verified_entry_is_deleted_whole(tmp):
    old = _folder(tmp, "aura-old", 30 * 3600)
    (old / "sub").mkdir()
    (old / "sub" / "deep.bin").write_bytes(b"x")
    os.symlink(tmp / "outside", old / "link")
    (tmp / "outside").write_text("not ours")
    _age(old, 30 * 3600)
    [listed] = tc.candidates(tmp, usage=_idle())
    fd, aside, ident = tc._set_aside(listed)
    tc._delete_aside(fd, aside, ident)
    assert not (tmp / aside).exists() and (tmp / "outside").read_text() == "not ours"


def test_the_conftest_sweep_is_the_shared_one():
    import conftest

    assert conftest.sweep_stale_basetemps is tc.sweep_stale_basetemps
    assert conftest.hold_run_lock is tc.hold_run_lock
