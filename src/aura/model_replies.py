"""Asking a local model for one JSON object, with code checking every reply.

Shared by the Blueprint (neo_blueprints.propose) and the Creative Process planner (path_planner.propose).
A small model sometimes breaks its JSON (1 reply in 3, measured 2026-12-04), so a broken first reply
is asked for once more, with the reasons, but only if it came quickly: the caller's fallback never
waits twice as long. Never raises: None means the caller's plain fallback stands in.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable
from time import monotonic
from typing import Any

log = logging.getLogger(__name__)

RETRY_WITHIN = 60.0  # seconds: a broken first reply is asked for again only if it came quickly


class ReplyError(ValueError):
    """A reply that doesn't hold up, with the reasons the model is told on its retry."""


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field in model reply")
    return result


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite number in model reply")
    return number


def json_object(text: str) -> dict | None:
    """The one JSON object in a reply (prose or a code fence around it is ignored), or None."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        reply = json.loads(text[start:end + 1], object_pairs_hook=_unique, parse_constant=_finite, parse_float=_finite)
    except (ValueError, RecursionError):
        return None
    return reply if isinstance(reply, dict) else None


def text_of(content: Any) -> str:
    """A reply's text: a string, or the text parts of a list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return json.dumps(content)


def snake_name(name: Any, limit: int) -> str:
    """A short snake_case name, as a gap or skill is named."""
    return re.sub(r"[^a-z0-9_]+", "_", str(name).strip().lower()).strip("_")[:limit]


def ask_json[T](model: Any, prompt: str, parse: Callable[[str], T | None], what: str) -> T | None:
    """`parse` of the model's reply: it returns the value, None, or raises ReplyError (whose reasons
    go into the one retry). None after both tries or on any model error. `what` names it in the log."""
    started = monotonic()
    asked = prompt
    try:
        for attempt in range(2):
            if attempt and monotonic() - started > RETRY_WITHIN:
                break
            answer = model.invoke([("human", asked)])
            content = text_of(answer.content)
            try:
                if (value := parse(content)) is not None:
                    return value
                asked = prompt + "\nReturn one complete object with unique fields, finite values and the requested types."
            except ReplyError as error:
                asked = f"{prompt}\n\nYour last reply didn't hold up: {str(error)[:600]}. Reply again with the JSON object only."
        log.info("%s fell back to the plain match: no usable reply", what)
    except Exception as error:  # noqa: BLE001 (a proposal never fails the user: the plain match stands in)
        log.info("%s fell back to the plain match: %s", what, type(error).__name__)
    return None
