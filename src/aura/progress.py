"""Small thread-safe progress snapshot shared by long-running local downloads."""

from __future__ import annotations

import threading
from typing import Any


class Progress:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"active": False, "operation": None, "phase": None,
                                       "percent": None, "message": None, "error": None}

    def begin(self, operation: str, message: str) -> None:
        with self._lock:
            self._state = {"active": True, "operation": operation, "phase": "starting",
                           "percent": 0, "message": message, "error": None}

    def update(self, percent: int | None, message: str, phase: str = "downloading") -> None:
        with self._lock:
            if not self._state["active"]:
                return
            self._state.update({"phase": phase, "percent": percent, "message": message})

    def finish(self, message: str, error: str | None = None) -> None:
        with self._lock:
            self._state.update({"active": False, "phase": "failed" if error else "complete",
                                "percent": 0 if error else 100, "message": message, "error": error})

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)
