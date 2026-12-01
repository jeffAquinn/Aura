"""Lifecycle for MLX-LM's OpenAI-compatible server on Apple silicon."""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from aura.model_routing import ModelChoice, mlx_root
from aura.llama_server import LocalModelError

log = logging.getLogger("aura.mlx_server")
LOAD_TIMEOUT = 900.0


def mlx_models(settings: Any) -> list[str]:
    try:
        values = json.loads((settings.data_dir / "mlx_models.json").read_text())
        return sorted({str(value) for value in values if isinstance(value, str) and value})
    except (OSError, ValueError, TypeError):
        return []


def mlx_server_path(settings: Any) -> str:
    """Return the first usable MLX-LM server executable, including uv's tool bin."""
    candidates = (
        str(settings.mlx_server),
        os.path.expanduser("~/.local/bin/mlx_lm.server"),
        "/opt/homebrew/bin/mlx_lm.server",
        "/usr/local/bin/mlx_lm.server",
    )
    found = shutil.which("mlx_lm.server")
    for candidate in ((found,) if found else ()) + candidates:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    return str(settings.mlx_server)


def mlx_installed(settings: Any) -> bool:
    return os.access(mlx_server_path(settings), os.X_OK)


class MlxServerError(LocalModelError):
    """Aura could not start or use MLX-LM."""


class MlxServer:
    def __init__(self, settings: Any, audit: Any = None, busy: Callable[[], bool] = lambda: False,
                 before_load: Callable[[], None] = lambda: None):
        self.settings = settings
        self.audit = audit
        self.busy = busy
        self.before_load = before_load
        self.binary = mlx_server_path(settings)
        parsed = urlsplit(mlx_root(settings))
        self.host, self.port = parsed.hostname or "127.0.0.1", parsed.port or 8081
        self.root = mlx_root(settings)
        self.registry = settings.data_dir / "mlx_models.json"
        self._proc: subprocess.Popen[bytes] | None = None
        self.model: str | None = None
        self._ready = False
        self._wanted: str | None = None
        self._last_used = time.monotonic()

    def installed(self) -> bool:
        self.binary = mlx_server_path(self.settings)
        return os.access(self.binary, os.X_OK)

    def models(self) -> list[str]:
        return mlx_models(self.settings)

    def register(self, model: str) -> None:
        values = sorted(set(self.models()) | {model})
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        self.registry.write_text(json.dumps(values, indent=2) + "\n")

    def delete(self, model: str) -> None:
        if self.model == model:
            self.stop("model deleted")
        values = [value for value in self.models() if value != model]
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        self.registry.write_text(json.dumps(values, indent=2) + "\n")

    def loaded(self, model: str) -> bool:
        return self._proc is not None and self._proc.poll() is None and self.model == model and self._ready

    def loading(self, model: str) -> bool:
        return self._proc is not None and self._proc.poll() is None and self.model == model and not self._ready

    def touch(self) -> None:
        self._last_used = time.monotonic()

    def prepare(self, choice: ModelChoice, cancel: Any = None) -> None:
        self._wanted = choice.model if choice.provider == "mlx" else None
        if choice.provider == "mlx":
            self.ensure(choice.model, cancel)
        else:
            self.stop("another model was chosen")

    def ensure(self, model: str, cancel: Any = None) -> None:
        self._wanted = model
        if self.loaded(model):
            self.touch()
            return
        if not self.installed():
            raise MlxServerError("MLX-LM is not installed. Install it with `uv tool install mlx-lm`, then try again.")
        self.stop("another MLX model was chosen")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex((self.host, self.port)) == 0:
                raise MlxServerError(f"Another program is using {self.host}:{self.port}, so Aura can't start MLX-LM there.")
        self.before_load()
        self._proc = subprocess.Popen(
            [self.binary, "--model", model, "--host", self.host, "--port", str(self.port)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.model, self._ready = model, False
        started = time.monotonic()
        log.info("MLX-LM starting for %s (pid %d)", model, self._proc.pid)
        while not self._healthy():
            if self._proc.poll() is not None:
                self.stop("it stopped while loading")
                raise MlxServerError(f"MLX-LM stopped while loading '{model}'.")
            if cancel is not None and cancel.is_set():
                self.stop("loading was stopped")
                raise MlxServerError(f"Loading '{model}' was stopped.")
            if self._wanted != model or time.monotonic() - started > LOAD_TIMEOUT:
                self.stop("it took too long to load")
                raise MlxServerError(f"'{model}' took too long to load in MLX-LM.")
            time.sleep(0.25)
        self._ready = True
        self.touch()
        if self.audit is not None:
            self.audit.record("local_model_loaded", model=model, provider="mlx", pid=self._proc.pid,
                              seconds=round(time.monotonic() - started, 1))

    def download(self, model: str) -> None:
        """Start MLX-LM so its Hugging Face loader downloads and validates the model, then stop it."""
        self.ensure(model)
        self.register(model)
        self.stop("download completed")

    def stop(self, reason: str = "Aura quit") -> None:
        self._wanted = None
        proc, model = self._proc, self.model
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        self._proc, self.model, self._ready = None, None, False
        log.info("MLX-LM stopped (%s)", reason)
        if self.audit is not None and model:
            self.audit.record("local_model_unloaded", model=model, provider="mlx", reason=reason)

    def close(self) -> None:
        self.stop("Aura quit")

    def _healthy(self) -> bool:
        try:
            # mlx_lm.server exposes a readiness probe at /health. Older releases did not have
            # it, so retain the OpenAI-compatible /v1/models fallback for those installations.
            response = httpx.get(f"{self.root}/health", timeout=2)
            if response.status_code == 200:
                return True
            if response.status_code != 404:
                return False
            response = httpx.get(f"{self.root}/v1/models", timeout=2)
            return response.status_code == 200
        except httpx.HTTPError:
            return False
