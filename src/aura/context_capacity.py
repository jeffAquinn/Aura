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
# A memory estimate is an upper estimate of what a token costs, so it can come out too small.
# Below this, Aura's own prompt and a reply don't fit, so a smaller estimate is not trusted:
# the runtime's own guard decides instead. A model's own maximum still applies below it.
MIN_WORKING_WINDOW = 16_384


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


MEMORY_HEADROOM = 0.8  # the share of free model memory a context may fill (oMLX warns past it)


def kv_bytes_per_token(config: dict[str, Any], kv_bits: float | None) -> int | None:
    """The KV-cache memory one token of context takes, from the model's own shape (its config.json):
    keys and values for every layer and KV head. 16-bit values unless the cache is quantized to
    `kv_bits`. None when the config doesn't describe an attention shape. An upper estimate: a model
    whose layers don't all attend to the whole context takes less."""
    text = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}

    def number(name: str) -> int | None:
        value = config.get(name, text.get(name))
        return int(value) if isinstance(value, int) and value > 0 else None

    layers, heads = number("num_hidden_layers"), number("num_attention_heads")
    kv_heads = number("num_key_value_heads") or heads
    head_dim = number("head_dim") or (number("hidden_size") // heads if number("hidden_size") and heads else None)
    if not (layers and kv_heads and head_dim):
        return None
    bytes_per_value = (kv_bits / 8) if kv_bits and kv_bits > 0 else 2
    return int(2 * layers * kv_heads * head_dim * bytes_per_value)


def memory_tokens(ceiling: int, used: int, per_token: int) -> int:
    """How many tokens of context fit in the memory left under `ceiling` once the model's weights
    (`used`) are loaded, keeping headroom."""
    return max(0, int((ceiling - used) * MEMORY_HEADROOM)) // max(1, per_token)


# GGUF metadata value types (the file format's own numbering) and their sizes.
_GGUF_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_GGUF_INT = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 10: "<Q", 11: "<q"}
_GGUF_STRING, _GGUF_ARRAY = 8, 9
_GGUF_FIELDS = {"context_length": "context_length", "block_count": "num_hidden_layers",
                "embedding_length": "hidden_size", "attention.head_count": "num_attention_heads",
                "attention.head_count_kv": "num_key_value_heads", "attention.key_length": "head_dim"}
_GGUF_MAX_PAIRS = 2_000  # metadata pairs read from a header before giving up
_GGUF_MAX_STRING = 1 << 26


def gguf_shape(path: Path) -> dict[str, int]:
    """A GGUF model's trained context length and attention shape, read from its header (the names
    kv_bytes_per_token takes). {} when the file isn't a readable GGUF. Only the header is read:
    no weights, and no dependency on the gguf package."""
    import struct

    found: dict[str, int] = {}
    try:
        with Path(path).open("rb") as f:
            def take(fmt: str) -> Any:
                size = struct.calcsize(fmt)
                raw = f.read(size)
                if len(raw) != size:
                    raise ValueError("truncated")
                return struct.unpack(fmt, raw)[0]

            def string() -> bytes:
                length = take("<Q")
                if length > _GGUF_MAX_STRING:
                    raise ValueError("string too long")
                return f.read(length)

            def skip(kind: int) -> None:
                if kind == _GGUF_STRING:
                    string()
                elif kind == _GGUF_ARRAY:
                    inner, count = take("<I"), take("<Q")
                    if inner in _GGUF_SIZES:
                        f.seek(_GGUF_SIZES[inner] * count, 1)
                    else:
                        for _ in range(count):
                            skip(inner)
                elif kind in _GGUF_SIZES:
                    f.seek(_GGUF_SIZES[kind], 1)
                else:
                    raise ValueError("unknown type")

            if f.read(4) != b"GGUF":
                return {}
            take("<I")  # version
            take("<Q")  # tensor count
            for _ in range(min(take("<Q"), _GGUF_MAX_PAIRS)):
                key, kind = string().decode("utf-8", "replace"), take("<I")
                name = next((ours for suffix, ours in _GGUF_FIELDS.items() if key.endswith("." + suffix)), None)
                if name and kind in _GGUF_INT:
                    found[name] = int(take(_GGUF_INT[kind]))
                    if len(found) == len(_GGUF_FIELDS):
                        break
                else:
                    skip(kind)
    except (OSError, ValueError, struct.error):
        return found if "context_length" in found else {}
    return found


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
