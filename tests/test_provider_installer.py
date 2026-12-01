from __future__ import annotations

import subprocess

import pytest

from aura import provider_installer


def test_mlx_requires_apple_silicon(monkeypatch):
    monkeypatch.setattr(provider_installer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(provider_installer.platform, "machine", lambda: "x86_64")
    with pytest.raises(provider_installer.ProviderInstallError, match="Apple-silicon"):
        provider_installer._command("mlx")


def test_provider_commands_use_official_package_manager(monkeypatch):
    monkeypatch.setattr(provider_installer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(provider_installer.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(provider_installer, "_find_tool", lambda name, extra=(): "/opt/homebrew/bin/" + name)
    assert provider_installer._command("ollama") == ("/opt/homebrew/bin/brew", "install", "--cask", "ollama")
    assert provider_installer._command("llamacpp") == ("/opt/homebrew/bin/brew", "install", "llama.cpp")
    assert provider_installer._command("mlx") == ("/opt/homebrew/bin/uv", "tool", "install", "--upgrade", "mlx-lm")
    assert provider_installer._command("omlx-metal") == ("/opt/homebrew/bin/xcodebuild", "-downloadComponent", "metalToolchain")


def test_install_reports_package_manager_failure(monkeypatch):
    monkeypatch.setattr(provider_installer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(provider_installer, "_command", lambda provider: ("brew", "install", provider))
    monkeypatch.setattr(
        provider_installer.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", "No space left on device"),
    )
    with pytest.raises(provider_installer.ProviderInstallError, match="No space left on device"):
        provider_installer.install_provider("ollama")


def test_omlx_falls_back_when_custom_kernel_build_fails(monkeypatch):
    monkeypatch.setattr(provider_installer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(provider_installer.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(provider_installer, "_command",
                        lambda provider: ("brew", "install", "jundot/omlx/omlx", "--with-custom-kernel"))
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        failed = command[-1] == "--with-custom-kernel"
        return subprocess.CompletedProcess(command, 1 if failed else 0, "", "Metal toolchain unavailable" if failed else "")

    monkeypatch.setattr(provider_installer.subprocess, "run", run)
    result = provider_installer.install_provider("omlx")
    assert result.command == ("brew", "install", "jundot/omlx/omlx")
    assert calls == [
        ("brew", "tap", "jundot/omlx", "https://github.com/jundot/omlx"),
        ("brew", "install", "jundot/omlx/omlx", "--with-custom-kernel"),
        ("brew", "install", "jundot/omlx/omlx"),
    ]
