"""Explicit installation of Aura's supported local model runtimes.

Provider installation is intentionally kept out of the agent/tool layer.  The Models window
invokes this module only after the person confirms the installation, and each command uses the
provider's documented package manager entry rather than executing a downloaded shell script.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from collections.abc import Callable
import re


class ProviderInstallError(RuntimeError):
    """A provider could not be installed with an actionable explanation."""


@dataclass(frozen=True)
class ProviderInstallResult:
    provider: str
    command: tuple[str, ...]


def _find_tool(name: str, extra: tuple[str, ...] = ()) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for candidate in extra:
        if shutil.which(candidate):
            return candidate
    expanded = tuple(os.path.expanduser(candidate) for candidate in extra)
    return next((candidate for candidate in expanded if os.access(candidate, os.X_OK)), None)


def _command(provider: str) -> tuple[str, ...]:
    if platform.system() != "Darwin":
        raise ProviderInstallError("Aura can install local providers on macOS only.")
    if provider in {"mlx", "omlx"} and platform.machine().lower() not in {"arm64", "aarch64"}:
        raise ProviderInstallError(f"{provider} requires an Apple-silicon Mac (arm64).")
    if provider == "mlx":
        uv = _find_tool("uv", ("/opt/homebrew/bin/uv", "/usr/local/bin/uv", "~/.local/bin/uv"))
        if uv is None:
            raise ProviderInstallError("MLX-LM needs uv. Install uv from https://docs.astral.sh/uv/getting-started/installation/, then try again.")
        return (uv, "tool", "install", "--upgrade", "mlx-lm")
    if provider == "omlx-metal":
        xcodebuild = _find_tool("xcodebuild", ("/usr/bin/xcodebuild",))
        if xcodebuild is None:
            raise ProviderInstallError("Xcode is required before the Metal Toolchain can be installed. Download Xcode from https://developer.apple.com/xcode/, then try again.")
        return (xcodebuild, "-downloadComponent", "metalToolchain")
    brew = _find_tool("brew", ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"))
    if brew is None:
        raise ProviderInstallError("This provider uses Homebrew. Install Homebrew from https://brew.sh, then try again.")
    if provider == "ollama":
        return (brew, "install", "--cask", "ollama")
    if provider == "llamacpp":
        return (brew, "install", "llama.cpp")
    if provider == "omlx":
        return (brew, "install", "jundot/omlx/omlx", "--with-custom-kernel")
    raise ProviderInstallError(f"Unsupported local provider: {provider}.")


def _run(command: tuple[str, ...], progress: Callable[[int], None] | None = None) -> subprocess.CompletedProcess[str]:
    if progress is None:
        return subprocess.run(command, check=False, capture_output=True, text=True, timeout=900)
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, bufsize=1)
    output: list[str] = []
    if process.stdout is not None:
        for line in process.stdout:
            output.append(line)
            match = re.search(r"(\d{1,3})%", line)
            if match:
                progress(max(0, min(100, int(match.group(1)))))
    return subprocess.CompletedProcess(command, process.wait(), "".join(output), "")


def install_provider(provider: str, progress: Callable[[int], None] | None = None) -> ProviderInstallResult:
    """Install one provider and return the exact command used for audit/tests.

    No shell is involved.  Output is reduced to a short tail so package-manager diagnostics can be
    shown without turning the Models window into a log viewer or exposing unrelated environment data.
    """
    command = _command(provider)
    commands = (command,)
    if provider == "omlx":
        # The formula is hosted in the project's tap; keep both operations explicit and
        # shell-free so a failed tap/install step is reported precisely.
        commands = ((command[0], "tap", "jundot/omlx", "https://github.com/jundot/omlx"), command)
    try:
        for step in commands:
            completed = _run(step, progress)
            if completed.returncode != 0:
                # Native kernels are an optional performance enhancement. A clean Mac with only
                # Command Line Tools commonly fails while Homebrew builds them; install the same
                # oMLX server without that optional extension so the provider remains usable.
                if provider == "omlx" and step[-1:] == ("--with-custom-kernel",):
                    fallback = (step[0], "install", "jundot/omlx/omlx")
                    fallback_result = _run(fallback, progress)
                    if fallback_result.returncode == 0:
                        return ProviderInstallResult(provider=provider, command=fallback)
                    detail = (fallback_result.stderr or fallback_result.stdout or
                              completed.stderr or completed.stdout or
                              "the package manager returned an error").strip()
                else:
                    detail = (completed.stderr or completed.stdout or "the package manager returned an error").strip()
                detail = " ".join(detail.split())[-800:]
                raise ProviderInstallError(f"Installing {provider} failed ({completed.returncode}): {detail}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProviderInstallError(f"Installing {provider} could not be completed: {exc}") from exc
    return ProviderInstallResult(provider=provider, command=command)
