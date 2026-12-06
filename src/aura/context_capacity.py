"""How large a local model's context window is, worked out instead of configured
(context-budgeting-design.md, B1 and B2).

The window is the first of: what the runtime reports now; the window last seen for the same model,
quantization, backend and device; the number the user configured; a conservative fallback. An
explicit number (AURA_CONTEXT_TOKENS, or a model's saved context_budget) is a cap: Aura never uses
more than it, and uses less when the runtime allocates less.

Pure except for `ContextProfiles`, which keeps the windows seen in Aura's data folder. A profile
holds sizes only: no prompt, no reply.
"""

from __future__ import annotations

import json
import logging
import os
import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Used only when nothing is known about the allocation. Below most allocations on purpose: a guess
# that is too small compacts early; one that is too large lets the server drop messages silently.
FALLBACK_TOKENS = 8192
RUNTIME, PROFILE, CAP, FALLBACK = "runtime", "profile", "cap", "fallback"


def resolve(cap: int | None, reported: int | None, remembered: int | None,
            assumed: int | None = None) -> tuple[int, str]:
    """(the context budget, where it came from). `cap`: the user's explicit limit, if any.
    `reported`: the runtime's window now. `remembered`: the profile's. `assumed`: the window the
    user configured for the backend, used when neither is known."""
    if reported:
        window, source = int(reported), RUNTIME
    elif remembered:
        window, source = int(remembered), PROFILE
    elif assumed or cap:  # a number the user wrote down is what they said the server allocates
        window, source = int(assumed or cap), CAP
    else:
        window, source = FALLBACK_TOKENS, FALLBACK
    if cap and cap < window:
        return int(cap), CAP
    return window, source


def device() -> str:
    """This machine, as far as a window depends on it: its architecture and installed memory."""
    try:
        gb = round(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1024 ** 3)
    except (ValueError, OSError, AttributeError):
        gb = 0
    return f"{platform.machine() or 'unknown'}-{gb}GB"


class ContextProfiles:
    """The windows seen, by backend, model, quantization and device (context_profiles.json).
    Unreadable or missing means no profile; a failed write is logged, never raised."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "context_profiles.json"

    @staticmethod
    def key(provider: str, model: str, quantization: str) -> str:
        return f"{provider}|{model}|{quantization or 'unknown'}|{device()}"

    def all(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}

    def window(self, provider: str, model: str, quantization: str) -> int | None:
        found = self.all().get(self.key(provider, model, quantization), {}).get("window")
        return int(found) if isinstance(found, int) and found > 0 else None

    def remember(self, provider: str, model: str, quantization: str, window: int) -> None:
        """Keep the window the runtime reported. Nothing is written when it is already the one kept."""
        everything, key = self.all(), self.key(provider, model, quantization)
        if everything.get(key, {}).get("window") == int(window):
            return
        everything[key] = {"window": int(window), "seen": datetime.now(UTC).isoformat(timespec="seconds")}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(everything, indent=2, sort_keys=True) + "\n")
            os.replace(tmp, self.path)
        except OSError:
            log.warning("couldn't keep the context profile for %s", key, exc_info=True)
