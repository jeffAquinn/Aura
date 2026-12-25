"""Where Aura keeps its own folders on each platform (the Windows design, phase W0, T2).

On the Mac every folder is where it was. On Linux (the server inside WSL2) they follow the XDG
places, the Vault is in the home folder, and the temporary folder is the system's. Nothing here
decides whether a place is allowed: the refusals for a Vault on the wrong disk are T5's."""

import sys
from pathlib import Path

import pytest

from aura import platform_paths as places
from aura.config import Settings

HOME = Path("/home/someone")


def test_on_the_mac_every_folder_is_where_it_was():
    home = Path("/Users/someone")
    assert places.data_dir(mac=True, home=home) == home / "Library/Application Support/Aura"
    assert places.cache_dir(mac=True, home=home) == home / "Library/Caches/Aura"
    assert places.log_dir(mac=True, home=home) == home / "Library/Logs/Aura"
    assert places.vault_dir(mac=True, home=home) == home / "Documents/Aura_Vault"
    assert places.temp_dir(mac=True) == Path("/private/tmp")
    assert places.temp_aliases(mac=True) == {"/private/tmp": "/tmp"}
    # The XDG variables mean nothing on the Mac, set or not.
    env = {"XDG_DATA_HOME": "/elsewhere", "XDG_CACHE_HOME": "/elsewhere", "XDG_STATE_HOME": "/elsewhere"}
    assert places.data_dir(mac=True, home=home, env=env) == home / "Library/Application Support/Aura"
    assert places.cache_dir(mac=True, home=home, env=env) == home / "Library/Caches/Aura"
    assert places.log_dir(mac=True, home=home, env=env) == home / "Library/Logs/Aura"


def test_on_linux_they_follow_the_xdg_places():
    assert places.data_dir(mac=False, home=HOME, env={}) == HOME / ".local/share/aura"
    assert places.cache_dir(mac=False, home=HOME, env={}) == HOME / ".cache/aura"
    assert places.log_dir(mac=False, home=HOME, env={}) == HOME / ".local/state/aura"
    assert places.vault_dir(mac=False, home=HOME) == HOME / "Aura_Vault"
    assert places.temp_dir(mac=False) == Path("/tmp")
    assert places.temp_aliases(mac=False) == {}
    env = {"XDG_DATA_HOME": "/data", "XDG_CACHE_HOME": "/cache", "XDG_STATE_HOME": "/state"}
    assert places.data_dir(mac=False, home=HOME, env=env) == Path("/data/aura")
    assert places.cache_dir(mac=False, home=HOME, env=env) == Path("/cache/aura")
    assert places.log_dir(mac=False, home=HOME, env=env) == Path("/state/aura")


@pytest.mark.parametrize("value", ["", "relative/place", "~/place", "./place"])
def test_an_xdg_place_that_isnt_a_full_path_is_ignored(value):
    # The XDG rule: such a value is invalid and the default is used. A relative data folder would
    # move with the folder the server happened to start in.
    env = {"XDG_DATA_HOME": value, "XDG_CACHE_HOME": value, "XDG_STATE_HOME": value}
    assert places.data_dir(mac=False, home=HOME, env=env) == HOME / ".local/share/aura"
    assert places.cache_dir(mac=False, home=HOME, env=env) == HOME / ".cache/aura"
    assert places.log_dir(mac=False, home=HOME, env=env) == HOME / ".local/state/aura"


def test_the_settings_defaults_come_from_these_places():
    defaults = Settings()
    assert defaults.data_dir == places.data_dir()
    assert defaults.dev_dir == places.cache_dir() / "dev"
    assert defaults.audit_log == places.log_dir() / "actions.jsonl"
    assert defaults.vault_dir == places.vault_dir()
    # The data folder, the caches and the log are never inside the Vault, on either platform.
    for inside in (defaults.data_dir, defaults.dev_dir, defaults.audit_log):
        assert not inside.is_relative_to(defaults.vault_dir)


def test_on_this_machine_the_places_are_this_platforms():
    home = Path.home()
    if sys.platform == "darwin":
        assert Settings().data_dir == home / "Library/Application Support/Aura"
        assert Settings().audit_log == home / "Library/Logs/Aura/actions.jsonl"
        assert Settings().dev_dir == home / "Library/Caches/Aura/dev"
        assert Settings().vault_dir == home / "Documents/Aura_Vault"
    else:
        assert "Library" not in Settings().data_dir.parts and "Library" not in Settings().audit_log.parts
        assert "Library" not in Settings().dev_dir.parts and Settings().vault_dir == home / "Aura_Vault"


def test_the_cleanup_of_old_temporary_folders_looks_in_this_platforms_temporary_folder():
    from aura import disk_caches, temp_cleanup

    assert temp_cleanup.TMP == places.temp_dir() == disk_caches.TMP_DIR
    assert temp_cleanup.ALIASES == places.temp_aliases()
    assert temp_cleanup.TMP.is_dir() and temp_cleanup.TMP.resolve() == temp_cleanup.TMP  # the real folder, not a link to it


def test_the_suites_own_cleanup_knows_this_platforms_temporary_folder():
    from conftest import removable_basetemp

    tmp = places.temp_dir()
    assert removable_basetemp(str(tmp / "aura-pytest-x")) == tmp / "aura-pytest-x"
    assert removable_basetemp(str(tmp)) is None and removable_basetemp(str(tmp / "other")) is None
    assert removable_basetemp(str(tmp / "aura-pytest-x" / "sub")) is None


def test_the_voice_files_are_copied_into_this_platforms_cache():
    import inspect

    from aura import speech

    assert "Library/Caches" not in inspect.getsource(speech)
