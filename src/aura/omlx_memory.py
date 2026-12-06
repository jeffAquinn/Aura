"""Conservative admission checks for oMLX's live memory ceiling.

oMLX owns the final prefill guard, but Aura can avoid sending a request that is
already known to be over that guard.  The estimator is deliberately small and
defensive: an unavailable metric never blocks a turn, while a measured request
that cannot fit is rejected before the model loop starts.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import StrEnum


MiB = 1024 * 1024
GiB = 1024 * MiB


class AdmissionState(StrEnum):
    NORMAL = "normal"
    WARNING = "warning"
    BLOCKED = "blocked"
    BLOCKED_HARD = "blocked_hard"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class OmlxMemorySnapshot:
    """The live values Aura can obtain from oMLX's health/status endpoints."""

    current_bytes: int
    dynamic_limit_bytes: int
    metal_cap_bytes: int = 0
    model_bytes: int = 0
    pressure_level: str = "ok"
    source: str = ""


@dataclass(frozen=True)
class OmlxAdmission:
    state: AdmissionState
    prompt_tokens: int
    estimated_kv_bytes: int
    estimated_transient_bytes: int
    predicted_peak_bytes: int
    dynamic_limit_bytes: int
    metal_cap_bytes: int
    message: str = ""

    @property
    def blocked(self) -> bool:
        return self.state in (AdmissionState.BLOCKED, AdmissionState.BLOCKED_HARD)


def estimate_prefill_bytes(prompt_tokens: int) -> int:
    """Estimate Qwen-style KV/SDPA prefill growth without claiming exactness.

    oMLX's recent Qwen logs measured roughly 338 MB for a ~3,000-token prefill.
    128 KiB/token is intentionally rounded up from that observation and includes
    a 32 MiB floor for small prompts' fixed temporary buffers.
    """

    tokens = max(0, int(prompt_tokens))
    return max(32 * MiB, tokens * 128 * 1024)


def classify(snapshot: OmlxMemorySnapshot, prompt_tokens: int) -> OmlxAdmission:
    """Classify a request against the current dynamic and physical ceilings.

    The warning threshold is applied to the *remaining headroom* rather than to
    total machine usage.  A 17 GB model on a 24 GB Mac would otherwise be in a
    permanent warning state even when a small request is safe.
    """

    prompt = max(0, int(prompt_tokens))
    current = max(0, int(snapshot.current_bytes))
    dynamic = max(0, int(snapshot.dynamic_limit_bytes))
    metal = max(0, int(snapshot.metal_cap_bytes))
    combined = estimate_prefill_bytes(prompt)
    # oMLX reports this as one combined ``KV+SDPA`` growth value. Split it only
    # for diagnostics; do not add the same allocation twice to the peak.
    kv = int(combined * 0.8)
    transient = combined - kv
    predicted = current + combined

    if dynamic <= 0:
        return OmlxAdmission(AdmissionState.UNKNOWN, prompt, kv, transient, predicted,
                             dynamic, metal, "oMLX did not report a live memory ceiling.")

    if metal > 0 and predicted > metal:
        return OmlxAdmission(
            AdmissionState.BLOCKED_HARD, prompt, kv, transient, predicted, dynamic, metal,
            "The request is above oMLX's Metal allocation cap; it was not sent.",
        )
    if predicted > dynamic:
        return OmlxAdmission(
            AdmissionState.BLOCKED, prompt, kv, transient, predicted, dynamic, metal,
            "The request is above oMLX's current dynamic prefill ceiling; it was not sent.",
        )

    headroom = max(0, dynamic - current)
    incremental = kv + transient
    warning = headroom > 0 and incremental > int(headroom * 0.8)
    state = AdmissionState.WARNING if warning else AdmissionState.NORMAL
    return OmlxAdmission(state, prompt, kv, transient, predicted, dynamic, metal)


def format_bytes(value: int) -> str:
    """Short binary-unit formatting for user-facing admission messages."""

    value = max(0, int(value))
    if value >= GiB:
        return f"{value / GiB:.2f} GiB"
    return f"{value / MiB:.0f} MiB"


def user_message(admission: OmlxAdmission, model: str) -> str:
    """Explain a blocked request without hiding the underlying memory reason."""

    if admission.state == AdmissionState.BLOCKED_HARD:
        return (
            f"Aura did not send this request to {model}: the estimated prefill peak "
            f"({format_bytes(admission.predicted_peak_bytes)}) exceeds oMLX's Metal cap "
            f"({format_bytes(admission.metal_cap_bytes)}). Close other apps, reduce context, "
            "or choose a smaller model."
        )
    return (
        f"Aura did not send this request to {model}: the estimated prefill peak "
        f"({format_bytes(admission.predicted_peak_bytes)}) exceeds oMLX's current dynamic "
        f"limit ({format_bytes(admission.dynamic_limit_bytes)}). The message was preserved. "
        "Compact the conversation, close other apps, or choose a lighter model such as the "
        "Qwen3-Coder-30B-A3B-Instruct-3bit profile."
    )


# oMLX's own memory guard has the last word (Aura's estimate above can pass a request it then
# refuses). Its refusals, as worded by oMLX 0.8: (needed, allowed) in GB, in each form seen.
_REFUSALS = (
    r"require ~?([\d.]+) ?GB peak.*?prefill limit is ([\d.]+) ?GB",  # 400, before prefill
    r"projected memory ([\d.]+) ?GB would exceed the dynamic memory ceiling ([\d.]+) ?GB",  # 507, at load
    r"\(([\d.]+) ?GB\) does not fit under the dynamic memory ceiling \(([\d.]+) ?GB\)",  # 507, at load
    r"process memory limit exceeded \(usage ([\d.]+) ?GB, abort threshold[^\d]*([\d.]+) ?GB",  # mid-run
)

_MODEL_TOO_LARGE = re.compile(
    r"Model '([^']+)' \(([^\s)]+) ?GB\) does not fit under the dynamic memory ceiling "
    r"\(([^\s)]+) ?GB\)",
    re.DOTALL,
)


def physical_memory_gb() -> float | None:
    """This Mac's installed memory, or None when it can't be read."""
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1024 ** 3
    except (ValueError, OSError, AttributeError):
        return None


OS_RESERVE_GB = 4.0  # what macOS and Aura keep for themselves: weights above the rest can never load


def server_refusal_message(error: str, physical_gb: float | None = None) -> str | None:
    """A plain explanation of oMLX refusing a request for memory, with how far short it was;
    None for any other error. Weights larger than this Mac could ever free get their own message:
    closing apps won't help there. `physical_gb`: installed memory (read from the Mac when None)."""
    if found := _MODEL_TOO_LARGE.search(error):
        model, needed, ceiling = found[1], float(found[2]), float(found[3])
        installed = physical_gb if physical_gb is not None else physical_memory_gb()
        if installed is not None and needed > installed - OS_RESERVE_GB:
            return (
                f"oMLX doesn't have enough free memory for {model} (short by about {needed - ceiling:.2f} GB). "
                f"Its weights need about {needed:.2f} GB and this Mac has {installed:.0f} GB, so closing other "
                "apps won't be enough, and Top K and KV-cache settings don't make the weights smaller. "
                "Install a smaller or more quantized checkpoint."
            )
    for pattern in _REFUSALS:
        if found := re.search(pattern, error, re.DOTALL):
            short = float(found[1]) - float(found[2])
            gap = f" (short by about {short:.2f} GB)" if short > 0 else ""
            return (f"oMLX doesn't have enough free memory for this model right now{gap}. Close other apps "
                    "and try again, or switch to a smaller model.")
    return None
