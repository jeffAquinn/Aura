"""One lifecycle surface for Aura's llama.cpp and MLX local runtimes."""

from __future__ import annotations

import threading
from typing import Any, Callable

from aura.llama_server import LlamaServer
from aura.mlx_server import MlxServer
from aura.omlx_server import OmlxServer
from aura.model_routing import ModelChoice


class LocalModelServer:
    def __init__(self, settings: Any, audit: Any = None, busy: Callable[[], bool] = lambda: False,
                 before_load: Callable[[], None] = lambda: None,
                 before_prepare: Callable[[ModelChoice], None] = lambda _choice: None,
                 prepare_lock: threading.RLock | None = None):
        self.llama = LlamaServer(settings, audit, busy=busy, before_load=before_load)
        self.mlx = MlxServer(settings, audit, busy=busy, before_load=before_load)
        self.omlx = OmlxServer(settings, audit, busy=busy, before_load=before_load)
        self.before_prepare = before_prepare
        # Picker preparation and the first turn can overlap. Keep the three provider lifecycles
        # serialized so an older background prepare cannot stop a newer provider underneath it.
        self._prepare_lock = prepare_lock or threading.RLock()

    @property
    def model(self) -> str | None:
        return self.llama.model or self.mlx.model or self.omlx.model

    @property
    def provider(self) -> str | None:
        if self.llama.model is not None:
            return "llamacpp"
        if self.mlx.model is not None:
            return "mlx"
        if self.omlx.model is not None:
            return "omlx"
        return None

    def models(self) -> list[str]:
        return sorted(set(self.llama.models()) | set(self.mlx.models()) | set(self.omlx.models()))

    def loaded(self, model: str) -> bool:
        return self.llama.loaded(model) or self.mlx.loaded(model) or self.omlx.loaded(model)

    def loading(self, model: str) -> bool:
        return self.llama.loading(model) or self.mlx.loading(model) or self.omlx.loading(model)

    def prepare(self, choice: ModelChoice, cancel: Any = None) -> None:
        with self._prepare_lock:
            self.before_prepare(choice)
            if choice.provider == "llamacpp":
                self.mlx.stop("another model was chosen")
                self.omlx.stop("another model was chosen")
                self.llama.prepare(choice, cancel)
            elif choice.provider == "mlx":
                self.llama.stop("another model was chosen")
                self.omlx.stop("another model was chosen")
                self.mlx.prepare(choice, cancel)
            elif choice.provider == "omlx":
                self.llama.stop("another model was chosen")
                self.mlx.stop("another model was chosen")
                self.omlx.prepare(choice, cancel)
            else:
                self.llama.stop("another model was chosen")
                self.mlx.stop("another model was chosen")
                self.omlx.stop("another model was chosen")

    def touch(self) -> None:
        if self.llama.model is not None:
            self.llama.touch()
        if self.mlx.model is not None:
            self.mlx.touch()
        if self.omlx.model is not None:
            self.omlx.touch()

    def stop(self, reason: str = "Aura quit") -> None:
        with self._prepare_lock:
            self.llama.stop(reason)
            self.mlx.stop(reason)
            self.omlx.stop(reason)

    def close(self) -> None:
        self.llama.close()
        self.mlx.close()
        self.omlx.close()

