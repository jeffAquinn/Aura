"""Masking secrets out of text that leaves a tool: tool output, audit entries, streamed replies,
Developer feeds and Slack answers.

Two layers:
- the exact values in the Keychain (Settings → Keys and connection tokens, including the strings
  inside a stored sign-in's JSON), cached briefly;
- the shapes of well-known credentials (Slack, Anthropic, OpenAI, Tavily, GitHub, Google, Discord,
  JWTs, "Bearer …"), for a secret Aura never stored.

A streamed reply arrives in chunks, and a secret may be split between two of them. StreamMasker
holds back the trailing run of token characters (letters, digits, -_.+/=) until the run ends, so
a token is always judged whole before any of it is sent.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

MASK = "[secret hidden]"
MIN_LITERAL = 12  # shorter stored values (e.g. a user id) aren't treated as secrets
CACHE_SECONDS = 30.0
MAX_HOLD = 4_096  # a token run longer than this is masked and released in pieces

PATTERNS = [
    re.compile(p)
    for p in (
        r"xox[abpeorst]-[A-Za-z0-9-]{8,}",  # Slack bot/user/refresh tokens
        r"xoxe\.xox[bp]-[A-Za-z0-9-]{8,}",  # Slack rotating tokens
        r"xapp-[A-Za-z0-9-]{8,}",  # Slack app-level tokens
        r"sk-ant-[A-Za-z0-9_-]{16,}",  # Anthropic
        r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}",  # OpenAI
        r"tvly-[A-Za-z0-9_-]{16,}",  # Tavily
        r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}",  # GitHub
        r"AIza[0-9A-Za-z_-]{30,}",  # Google API keys
        r"ya29\.[0-9A-Za-z_-]{20,}",  # Google OAuth access tokens
        r"1//[0-9A-Za-z_-]{30,}",  # Google refresh tokens
        r"[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,40}",  # Discord bot tokens
        r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",  # JWTs
    )
]
TOKEN_CHARS = re.compile(r"[A-Za-z0-9_\-.+/=~]+$")
TOKEN_PREFIX = re.compile(r"[A-Za-z0-9_\-.+/=~]+")
BEARER_PATTERN = re.compile(r"(?i)(\bbearer\s+)([A-Za-z0-9._~+/=-]{16,})")
BEARER_BEFORE = re.compile(r"(?i)bearer\s+$")  # a Bearer header right before a held token stays with it


def _strings(value: str) -> Iterable[str]:
    """A stored secret, or every string inside it when it's a sign-in's JSON."""
    try:
        data = json.loads(value)
    except ValueError:
        yield value
        return
    if not isinstance(data, (dict, list, str)):
        # A Keychain value is always text. JSON parsing is only for connection-token objects;
        # preserve a numeric or null-looking scalar rather than silently losing it.
        yield value
        return
    stack: list[Any] = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            stack += list(item.values())
        elif isinstance(item, list):
            stack += item


class Masker:
    """`values`: returns the secrets currently stored (called at most every CACHE_SECONDS)."""

    def __init__(self, values: Callable[[], Iterable[str]] = lambda: ()):
        self._values = values
        self._lock = threading.Lock()
        self._literals: list[str] = []
        self._loaded = -CACHE_SECONDS

    @classmethod
    def for_secrets(cls, secrets: Any) -> Masker:
        from aura.secrets import KEYS

        last: dict[str, list[str]] = {}  # each name's value at its last read that worked

        def values() -> Iterable[str]:
            # The keys Aura knows by name, and the token of each custom server there is (secrets.connection_tokens).
            # `read` raises when the store can't be asked for a name (a locked Keychain, one item refused,
            # the Windows app not answering). That name's last value then stands and the others are still
            # read: `get` would answer None, which dropped a stored key from the list, and stopping at the
            # first failure would freeze every other name (code reviews, 2026-12-31).
            read = getattr(secrets, "read", secrets.get)
            for name in (*KEYS, *secrets.connection_tokens()):
                try:
                    value = read(name)
                except Exception:  # noqa: BLE001 - whatever the store raises, the name keeps its last value
                    yield from last.get(name, ())
                    continue
                last[name] = list(_strings(value)) if value else []
                yield from last[name]
            yield from secrets.held_values()  # typed for a review that isn't approved yet: masked all the same

        return cls(values)

    def refresh(self) -> None:
        with self._lock:
            self._loaded = -CACHE_SECONDS

    def literals(self) -> list[str]:
        with self._lock:
            if time.monotonic() - self._loaded >= CACHE_SECONDS:
                try:
                    found = {v for v in self._values() if isinstance(v, str) and len(v) >= MIN_LITERAL}
                except Exception:  # noqa: BLE001: a locked Keychain still leaves the patterns
                    # Keep the last successfully read literals: a briefly locked Keychain must not
                    # turn a previously protected secret into plain text.
                    self._loaded = time.monotonic()
                    return self._literals
                self._literals = sorted(found, key=len, reverse=True)  # longest first: no partial leftovers
                self._loaded = time.monotonic()
            return self._literals

    def mask(self, text: str) -> str:
        if not text:
            return text
        # Find every secret in the original text before replacing anything.  Replacing a stored
        # literal first could split a larger shaped credential and let its suffix evade a later
        # pattern match.
        spans: list[tuple[int, int]] = []
        for literal in self.literals():
            start = text.find(literal)
            while start != -1:
                spans.append((start, start + len(literal)))
                start = text.find(literal, start + 1)
        for pattern in PATTERNS:
            spans.extend(match.span() for match in pattern.finditer(text))
        # Preserve the Bearer header, but redact its credential range.
        spans.extend(match.span(2) for match in BEARER_PATTERN.finditer(text))
        if not spans:
            return text
        spans.sort()
        merged: list[tuple[int, int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        parts: list[str] = []
        position = 0
        for start, end in merged:
            parts.extend((text[position:start], MASK))
            position = end
        parts.append(text[position:])
        return "".join(parts)

    def mask_value(self, value: Any, keys: bool = False) -> Any:
        """Masks every string inside a JSON-like value (an audit entry's fields).

        `keys`: a dict's keys as well, at every depth. The audit log asks for it: the model chooses the keys
        of a tool call's arguments, and one can hold a credential (packet 20). Two keys that mask to the same
        text are both kept, the later ones numbered. Not the default: a record that is stored and read back by
        its keys (the evidence library's, keyed by Vault paths) must keep them, and a path can look like a
        credential."""
        if isinstance(value, str):
            return self.mask(value)
        if isinstance(value, dict):
            if not keys:
                return {k: self.mask_value(v) for k, v in value.items()}
            masked: dict[Any, Any] = {}
            seen: dict[Any, int] = {}  # the last number given to a key that read as this text
            for k, v in value.items():
                key = base = self.mask(k) if isinstance(k, str) else k
                # Any key that meets one already written is numbered, whether the mask changed it or not: a key
                # that already reads like a numbered mask must not replace the one it reads like (Aura, packet 20).
                while key in masked:
                    seen[base] = seen.get(base, 1) + 1
                    key = f"{base} ({seen[base]})"
                masked[key] = self.mask_value(v, keys=True)
            return masked
        if isinstance(value, (list, tuple)):
            return [self.mask_value(v, keys) for v in value]
        return value

    def stream(self) -> StreamMasker:
        return StreamMasker(self)


PATTERNS_ONLY = Masker()


class StreamMasker:
    """Masks a text that arrives in chunks. feed() returns what is safe to send now; flush() the rest."""

    def __init__(self, masker: Masker):
        self.masker = masker
        self._held = ""
        self._discarding_long_token = False

    def feed(self, chunk: str) -> str:
        if self._discarding_long_token:
            prefix = TOKEN_PREFIX.match(chunk)
            if prefix:
                chunk = chunk[prefix.end():]
            if not chunk:
                return ""
            self._discarding_long_token = False
        text = self._held + chunk
        tail = TOKEN_CHARS.search(text)
        cut = tail.start() if tail else len(text)
        if before := BEARER_BEFORE.search(text[:cut]):  # "Bearer " waits for its credential
            cut = before.start()
        # A literal secret may contain characters outside TOKEN_CHARS: never cut inside one, and
        # hold back any suffix that could still grow into one.
        for literal in self.masker.literals():
            start = text.find(literal)
            while start != -1:
                if start < cut < start + len(literal):
                    cut = start
                start = text.find(literal, start + 1)
            for k in range(min(len(literal) - 1, len(text)), 0, -1):
                if literal.startswith(text[-k:]):
                    cut = min(cut, len(text) - k)
                    break
        if len(text) - cut > MAX_HOLD:
            # A token-shaped run is unbounded until its delimiter arrives. A complete secret in
            # the run does not make the rest safe: another secret may start near MAX_HOLD and
            # complete in a later chunk. Mask one marker and discard through the delimiter rather
            # than releasing any fragment of that unbounded run.
            safe = text[:cut]
            self._held = ""
            self._discarding_long_token = True
            return self.masker.mask(safe) + MASK
        ready, self._held = text[:cut], text[cut:]
        return self.masker.mask(ready) if ready else ""

    def flush(self) -> str:
        if self._discarding_long_token:
            self._discarding_long_token = False
            self._held = ""
            return ""
        ready, self._held = self._held, ""
        return self.masker.mask(ready) if ready else ""
