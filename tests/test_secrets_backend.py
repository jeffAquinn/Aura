"""Off the Mac the secrets store is pinned (the Windows design, phase W0, T6; Aura's review,
2026-12-24). Synthetic values only.

On the Mac Aura's keys live in the Keychain, through the keyring library. Anywhere else that library
answers with whatever it finds, which in a WSL distro may be nothing, or a backend that keeps them in
a file of plain text. So off the Mac the library is never asked: the server uses a store Aura names
or refuses to start. The Windows app will hold the keys (Credential Manager) and hand them over its
own pipe; until that exists, the one store named is "memory", for a scratch run with test keys."""

import pytest

from aura import secrets as store
from aura.secrets import SecretError, Secrets


def test_on_the_mac_the_keychain_is_used_as_before():
    assert store.backend_problem(mac=True, env={}) is None
    assert store.backend_problem(mac=True, env={"AURA_SECRETS_BACKEND": "anything"}) is None  # means nothing there
    import keyring

    assert type(store.default_backend(mac=True, env={})) is type(keyring.get_keyring())


def test_off_the_mac_with_no_store_named_the_answer_is_a_refusal():
    said = store.backend_problem(mac=False, env={})
    assert said is not None and "AURA_SECRETS_BACKEND=memory" in said and "gone when the server stops" in said
    with pytest.raises(SecretError):
        store.default_backend(mac=False, env={})


@pytest.mark.parametrize("named", ["keyring", "plaintext", "file", "Memory", " memory", "keyrings.alt.file.PlaintextKeyring"])
def test_off_the_mac_a_store_aura_doesnt_name_is_refused_by_name(named):
    said = store.backend_problem(mac=False, env={"AURA_SECRETS_BACKEND": named})
    assert said is not None and repr(named) in said
    with pytest.raises(SecretError):
        store.default_backend(mac=False, env={"AURA_SECRETS_BACKEND": named})


def test_off_the_mac_the_keyring_library_is_never_asked(monkeypatch):
    import keyring

    def asked():
        raise AssertionError("off the Mac the library's own choice is never used")

    monkeypatch.setattr(keyring, "get_keyring", asked)
    backend = store.default_backend(mac=False, env={"AURA_SECRETS_BACKEND": "memory"})
    backend.set_password("aura", "anthropic_api_key", "sk-ant-" + "x" * 40)
    assert backend.get_password("aura", "anthropic_api_key") == "sk-ant-" + "x" * 40
    with pytest.raises(SecretError):
        store.default_backend(mac=False, env={})


def test_the_memory_store_is_one_for_the_process_and_keeps_nothing_on_disk(tmp_path, monkeypatch):
    # Every Secrets in the server sees the same keys (the masker makes its own), and nothing is written.
    monkeypatch.chdir(tmp_path)
    first, second = store.process_store(), store.process_store()
    assert first is second
    first.set_password("aura", "scratch", "value-" + "y" * 20)
    try:
        assert second.get_password("aura", "scratch") == "value-" + "y" * 20
        assert list(tmp_path.iterdir()) == []
    finally:
        first.delete_password("aura", "scratch")
    assert second.get_password("aura", "scratch") is None
    with pytest.raises(KeyError):  # an error for a name it doesn't hold, as a keyring backend gives one
        first.delete_password("aura", "scratch")


def test_a_secrets_made_with_no_backend_goes_through_the_pin(monkeypatch):
    monkeypatch.setattr(store, "MAC", False)
    monkeypatch.delenv("AURA_SECRETS_BACKEND", raising=False)
    with pytest.raises(SecretError, match="AURA_SECRETS_BACKEND=memory"):
        Secrets()
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "memory")
    assert Secrets().get("anthropic_api_key") is None
    assert Secrets(backend=object()).backend is not None  # a backend handed in by the caller is the caller's choice


def test_the_server_refuses_to_start_and_builds_nothing(monkeypatch, tmp_path):
    from aura import server

    monkeypatch.setenv("AURA_SERVER_TOKEN", "t" * 64)
    monkeypatch.setattr(store, "MAC", False)
    monkeypatch.delenv("AURA_SECRETS_BACKEND", raising=False)
    monkeypatch.setattr("aura.platform_paths.disk_problem", lambda place, what: None)  # the disk is fine: this is about the keys

    def never(*args, **kwargs):
        raise AssertionError("nothing may be built or logged to before the refusal")

    monkeypatch.setattr(server, "Aura", never)
    monkeypatch.setattr(server, "_log_to", never)
    with pytest.raises(SystemExit) as refused:
        server.main()
    assert str(refused.value).startswith("aura-server: ") and "AURA_SECRETS_BACKEND=memory" in str(refused.value)


def test_a_scratch_run_says_that_it_is_one():
    # Aura's condition (2026-12-25): whenever memory is the store, the server says so at start.
    assert store.backend_notice(mac=True, env={"AURA_SECRETS_BACKEND": "memory"}) is None
    assert store.backend_notice(mac=False, env={}) is None and store.backend_notice(mac=False, env={"AURA_SECRETS_BACKEND": "file"}) is None
    said = store.backend_notice(mac=False, env={"AURA_SECRETS_BACKEND": "memory"})
    assert said is not None and "in memory" in said and "gone when it stops" in said and "test keys" in said


def test_the_server_says_it_at_start_on_the_terminal_and_in_the_log(monkeypatch, capsys):
    from aura import server

    monkeypatch.setenv("AURA_SERVER_TOKEN", "t" * 64)
    monkeypatch.setattr(store, "MAC", False)
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "memory")
    logged = []
    monkeypatch.setattr(server, "_log_to", lambda path: None)
    monkeypatch.setattr(server.log, "warning", lambda message, *args, **kwargs: logged.append(message))

    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    monkeypatch.setattr(server.sandbox_inputs, "reconcile", stop)  # the first thing after the notice
    with pytest.raises(Stop):
        server.main()
    assert "in memory" in capsys.readouterr().err and any("in memory" in message for message in logged)


def test_nothing_aura_ships_sets_the_scratch_store():
    # Aura's condition: the switch is for the person starting a scratch run. No code of Aura's sets
    # it: not the server, not the app that starts it. (The containment demonstration under scripts/
    # sets it around its own stand-in store, as the test suite does.)
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    named = [path for folder in ("src", "app/Sources") for path in (root / folder).rglob("*")
             if path.is_file() and path.suffix in {".py", ".swift", ".sh", ".toml", ".json", ".plist"}
             and "AURA_SECRETS_BACKEND" in path.read_text(errors="ignore")]
    assert [path.relative_to(root).as_posix() for path in named] == ["src/aura/secrets.py"]
    source = (root / "src/aura/secrets.py").read_text()
    assert "environ[" not in source and "setenv" not in source and "putenv" not in source
