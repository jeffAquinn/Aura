"""A Vault or data folder on the wrong disk is refused at start, by name (the Windows design, phase
W0, T5; Aura's ruling on the Vault's place, 2026-12-24). Synthetic data only.

On Windows the server runs inside WSL2 and the Vault lives on the distro's own ext4 disk. A Windows
drive mounted into the distro (/mnt/c, drvfs or 9p) doesn't keep the file rules the Vault's writers
rely on, so Aura refuses to start with the Vault or its data folder there. These tests fail if that
ruling is ever reversed. The disk is faked: the mount table and the place's device are passed in."""

import sys
from pathlib import Path

import pytest

from aura import platform_paths as places
from aura.config import Settings

REAL_DEVICE, REAL_MOUNTS = places._device, places._mounts  # the suite stands in for both (conftest.py)
ROOT, SECOND, WINDOWS_C, WINDOWS_D, MEMORY, CLOUD = "8:32", "8:48", "0:30", "0:31", "0:32", "0:40"
WSL = f"""\
70 60 {ROOT} / / rw,relatime - ext4 /dev/sdc rw,discard,errors=remount-ro,data=ordered
83 70 0:25 / /mnt/wsl rw,relatime shared:1 - tmpfs none rw
95 70 {WINDOWS_C} / /mnt/c rw,noatime - 9p C:\\134 rw,dirsync,aname=drvfs;path=C:\\;uid=1000;gid=1000
96 70 {WINDOWS_D} / /mnt/d rw,noatime - drvfs D:\\134 rw
97 70 {MEMORY} / /dev/shm rw,nosuid,nodev - tmpfs shm rw
98 70 {CLOUD} / /srv/someone/My\\040Drive rw,relatime shared:2 master:1 - fuse.rclone remote rw
99 70 {SECOND} / /srv/someone/second rw,relatime - ext4 /dev/sdd rw
"""


def problem(path, device=ROOT, mounts=WSL):
    return places.disk_problem(Path(path), "The Vault", mounts=mounts, mac=False, device=device)


def test_a_vault_on_wsls_own_disk_is_accepted():
    assert problem("/srv/someone/Aura_Vault") is None
    assert problem("/srv/someone/second/Aura_Vault", SECOND) is None  # another ext4 disk of the distro's
    assert problem("/srv/someone/.local/share/aura") is None


@pytest.mark.parametrize("path", ["/mnt/c/Users/someone/Documents/Aura_Vault", "/mnt/d/Aura_Vault", "/mnt/c", "/mnt", "/mnt/wsl/shared/Vault"])
def test_a_vault_under_mnt_is_refused_by_name_whatever_its_disk(path):
    for device in (WINDOWS_C, ROOT):  # even a folder of the root disk's there: /mnt is where Windows drives go
        said = problem(path, device)
        assert said is not None and said.startswith("The Vault") and path in said and "/mnt" in said and "WSL's own disk" in said


@pytest.mark.parametrize(("path", "device", "kind"), [("/dev/shm/Vault", MEMORY, "tmpfs"), ("/srv/someone/My Drive/Vault", CLOUD, "fuse.rclone"),
                                                      ("/c/Users/someone/Vault", WINDOWS_C, "9p"), ("/srv/someone/Aura_Vault", WINDOWS_D, "drvfs")])
def test_a_vault_on_another_kind_of_file_system_is_refused_with_its_kind(path, device, kind):
    # Judged by the device that holds the place: a Windows drive mounted somewhere else than /mnt, or
    # bound onto a folder in the Linux home, is still a Windows drive.
    said = problem(path, device)
    assert said is not None and kind in said and "ext4" in said and path in said


def test_a_device_the_mount_table_doesnt_name_or_that_cant_be_read_refuses():
    assert "couldn't" in problem("/srv/someone/Aura_Vault", "9:99")
    for mounts in ("", "garbage\n", f"70 60 {ROOT} / / rw,relatime ext4 /dev/sdc rw\n", f"70 60 {ROOT} / / rw -\n", f"70 60 {ROOT} / / rw - \n"):
        said = problem("/srv/someone/Aura_Vault", ROOT, mounts)
        assert said is not None and ("couldn't" in said or "file system" in said), mounts


def test_a_device_mounted_twice_must_be_ext4_each_time():
    again = WSL + f"120 70 {ROOT} /sub /srv/again rw - ext4 /dev/sdc rw\n"
    assert problem("/srv/again/Vault", ROOT, again) is None
    odd = WSL + f"121 70 {ROOT} / /srv/odd rw - ntfs3 /dev/sdc rw\n"
    assert "ntfs3" in problem("/srv/someone/Aura_Vault", ROOT, odd)


@pytest.mark.parametrize("space", ["\u3000", "\u00a0", "\u2003", "\u2028", "\u0085", "\x0b", "\x0c", "\x1c", "\r"])
def test_a_name_with_another_kind_of_space_in_it_hides_nothing(space):
    # The kernel parts fields with one plain space and ends lines with a newline; it escapes a space,
    # a tab, a newline and a backslash in a name and nothing else. A Windows folder bound into the
    # Linux home from C:\\Users\\<two names with a full-width space between them> must still be seen
    # as the Windows drive it is (security review, 2026-12-24).
    mounts = WSL + f"130 70 {WINDOWS_C} /Users/a{space}b/Vault /srv/someone/Aura_Vault rw,noatime - 9p C:\\134 rw\n"
    assert "9p" in problem("/srv/someone/Aura_Vault", WINDOWS_C, mounts)
    mounts = WSL + f"131 70 0:77 / /srv/Mon{space}Disque rw - cifs //nas/share rw\n"
    assert "cifs" in problem(f"/srv/Mon{space}Disque/Vault", "0:77", mounts)
    assert problem("/srv/someone/Aura_Vault", ROOT, mounts) is None
    # A name made to look like the end of a line: read with any-space splitting, this mount would
    # seem to be ext4.
    mounts = WSL + f"132 70 0:78 / /srv/a{space}b{space}-{space}ext4 rw - 9p C:\\134 rw\n"
    assert "9p" in problem(f"/srv/a{space}b{space}-{space}ext4/Vault", "0:78", mounts)


def test_the_device_is_that_of_the_nearest_folder_that_exists_with_links_followed(tmp_path, monkeypatch):
    real = tmp_path / "elsewhere" / "Vault"
    real.mkdir(parents=True)
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "Vault").symlink_to(real)
    import os

    here = os.stat(tmp_path).st_dev
    here = f"{os.major(here)}:{os.minor(here)}"
    assert REAL_DEVICE(tmp_path / "home" / "Vault") == here
    assert REAL_DEVICE(tmp_path / "home" / "not" / "made" / "yet") == here
    monkeypatch.setattr(places, "_device", REAL_DEVICE)
    # With the mount table saying what that device is, the place is judged by it.
    for kind, accepted in (("ext4", True), ("9p", False)):
        mounts = f"70 60 {here} / / rw - {kind} disk rw\n"
        said = places.disk_problem(tmp_path / "home" / "Vault" / "deeper", "The Vault", mounts=mounts, mac=False)
        assert (said is None) is accepted
        assert said is None or str(real / "deeper") in said  # named where it really is


def test_a_link_that_leads_under_mnt_is_under_mnt(tmp_path):
    (tmp_path / "Vault").symlink_to("/mnt/c/Users/someone/Documents/Aura_Vault")  # dangling here; real on a PC
    said = places.disk_problem(tmp_path / "Vault", "The Vault", mounts=WSL, mac=False, device=ROOT)
    assert said is not None and "/mnt/c/Users/someone/Documents/Aura_Vault" in said


@pytest.mark.skipif(sys.platform == "darwin", reason="Linux's own mount table")
def test_on_linux_the_real_mount_table_names_this_folders_device(tmp_path):
    device = REAL_DEVICE(tmp_path)
    assert device is not None
    assert any(line.split(" ")[2] == device for line in REAL_MOUNTS().split("\n") if line)


def test_on_the_mac_nothing_is_asked():
    assert places.disk_problem(Path("/Volumes/Anything/Vault"), "The Vault", mounts="", mac=True) is None
    assert Settings(vault_dir=Path("/Volumes/Anything/Vault")).start_problem() is None or sys.platform != "darwin"


def _off_the_mac_with_a_windows_drive(monkeypatch, tmp_path, which):
    monkeypatch.setenv("AURA_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("AURA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(which, "/mnt/c/Users/someone/Documents/Aura")
    monkeypatch.setattr(places, "MAC", False)
    monkeypatch.setattr(places, "_mounts", lambda: WSL)
    monkeypatch.setattr(places, "_device", lambda path: ROOT)  # the folders that aren't under /mnt are on the distro's disk


def _never(*args, **kwargs):
    raise AssertionError("nothing may be built or logged to before the refusal")


@pytest.mark.parametrize("which", ["AURA_VAULT_DIR", "AURA_DATA_DIR"])
def test_the_server_refuses_to_start_and_builds_nothing(monkeypatch, tmp_path, which):
    from aura import server

    monkeypatch.setenv("AURA_SERVER_TOKEN", "t" * 64)
    _off_the_mac_with_a_windows_drive(monkeypatch, tmp_path, which)
    monkeypatch.setattr(server, "Aura", _never)
    monkeypatch.setattr(server, "_log_to", _never)
    with pytest.raises(SystemExit) as refused:
        server.main()
    said = str(refused.value)
    assert said.startswith("aura-server: ") and "/mnt/c/Users/someone/Documents/Aura" in said
    assert ("The Vault" if which == "AURA_VAULT_DIR" else "Aura's data folder") in said
    assert not (tmp_path / "vault").exists() and not (tmp_path / "data").exists()


@pytest.mark.parametrize("which", ["AURA_VAULT_DIR", "AURA_DATA_DIR"])
def test_every_other_command_that_builds_the_vaults_writers_refuses_too(monkeypatch, tmp_path, which, capsys):
    # The terminal chat, Moments and Synthesis build the same writers as the server (security review,
    # 2026-12-24): the ruling holds whichever way Aura is started.
    from aura import main as terminal
    from aura import synthesis
    from aura.moments import __main__ as moments

    _off_the_mac_with_a_windows_drive(monkeypatch, tmp_path, which)
    monkeypatch.setattr(terminal, "Aura", _never)
    with pytest.raises(SystemExit) as refused:
        terminal.main()
    assert str(refused.value).startswith("aura: ") and "/mnt/c/Users/someone/Documents/Aura" in str(refused.value)

    monkeypatch.setattr(moments, "Moments", _never)
    monkeypatch.setattr(sys, "argv", ["aura.moments", "initialize"])
    with pytest.raises(SystemExit):
        moments.main()
    assert "/mnt/c/Users/someone/Documents/Aura" in capsys.readouterr().err

    monkeypatch.setattr(synthesis, "Synthesis", _never)
    monkeypatch.setattr(sys, "argv", ["aura.synthesis", "find"])
    with pytest.raises(SystemExit):
        synthesis.main()
    assert "/mnt/c/Users/someone/Documents/Aura" in capsys.readouterr().err

    from aura.agency import __main__ as agency

    monkeypatch.setattr(sys, "argv", ["aura.agency", "status"])
    monkeypatch.setattr(agency.signal, "signal", lambda *args: None)
    with pytest.raises(SystemExit):
        agency.main()
    assert "/mnt/c/Users/someone/Documents/Aura" in capsys.readouterr().err
    assert not (tmp_path / "vault").exists() and not (tmp_path / "data").exists()


@pytest.mark.parametrize(("which", "named"), [("AURA_AUDIT_LOG", "Aura's audit log"), ("AURA_DEV_DIR", "The Developer's workspace folder")])
def test_the_audit_log_and_the_developers_workspaces_are_kept_off_a_windows_drive_too(monkeypatch, tmp_path, which, named):
    # The audit log is appended to under a lock, and a workspace holds copies of Vault files.
    _off_the_mac_with_a_windows_drive(monkeypatch, tmp_path, "AURA_VAULT_DIR")
    monkeypatch.setenv("AURA_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("AURA_AUDIT_LOG", str(tmp_path / "logs" / "actions.jsonl"))
    monkeypatch.setenv("AURA_DEV_DIR", str(tmp_path / "dev"))
    assert Settings.from_env().start_problem() is None
    monkeypatch.setenv(which, "/mnt/c/Users/someone/Documents/aura/actions.jsonl" if which == "AURA_AUDIT_LOG" else "/mnt/c/dev")
    said = Settings.from_env().start_problem()
    assert said is not None and said.startswith(named) and "/mnt/c" in said


def test_a_link_that_leads_back_to_itself_is_refused_in_words(tmp_path):
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    said = places.disk_problem(tmp_path / "a" / "Vault", "The Vault", mounts=WSL, mac=False, device=ROOT)
    assert said is not None and said.startswith("The Vault") and "couldn't be followed" in said


def test_every_command_that_reads_the_settings_asks_the_start_up_question():
    # Aura's answer on packet 2: a new way in that builds the settings and doesn't ask is a way
    # round both refusals. The commands are the files in src/aura that define main() and read the
    # settings; brain.py reads them for whoever built it. holds.main uses no key of Aura's and is run
    # from a terminal, where the app's store can't be reached: off the Mac it asks the half about
    # places, before the owner's key is read or asked anything (the Windows design, section 7).
    source = Path(__file__).resolve().parents[1] / "src" / "aura"
    reads = {path.relative_to(source).as_posix() for path in source.rglob("*.py") if "Settings.from_env()" in path.read_text()}
    assert reads == {"server.py", "main.py", "moments/__main__.py", "synthesis.py", "agency/__main__.py", "brain.py", "holds.py"}
    for name in reads - {"brain.py", "holds.py"}:
        text = (source / name).read_text()
        assert ".start_problem()" in text, f"{name} reads the settings and never asks whether Aura may start here"
        assert text.index("Settings.from_env()") < text.index(".start_problem()") < text.index("Settings.from_env()") + 400, name
    owner = (source / "holds.py").read_text()
    assert owner.index('if sys.platform != "darwin":') < owner.index("settings.places_problem()") < owner.index("owner_check.")
    config = (source / "config.py").read_text()
    assert "return self.places_problem() or backend_problem()" in config  # the server's question still asks both halves
