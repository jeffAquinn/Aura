"""API keys and connection credentials, kept in the macOS Keychain.

A secret is never written to .env, a log, git, the vault or a conversation, and no tool of Aura's
(the agent) can read one: only the server's own code fetches a specific secret, at the moment it
needs it. Only the names below can be stored: this is not a general-purpose password store.

- "keys" (Settings → Keys): API keys the user pastes.
- a connection's credentials (Settings → Connections): the user pastes these too.
- a connection's sign-in tokens: written only by Aura's server, after the user signs in in their
  browser; never accepted from the app, never returned to it.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from aura.platform_paths import MAC

SERVICE = "local.aura"


@dataclass(frozen=True)
class KeySpec:
    name: str
    label: str
    prefix: str = ""  # what a valid value starts with: catches pasting the wrong thing
    min_length: int = 20
    suffix: str = ""  # ... or ends with
    group: str = "keys"  # "keys" (Settings → Keys) or a connection's id
    user_settable: bool = True  # False: written only by the server (sign-in tokens)
    pattern: str = ""  # a full-match regex, when the shape is known exactly
    example: str = ""  # what it looks like, for the error message
    last4_only: bool = False  # its hint shows only the last 4 characters (no fixed prefix to show)
    retired: bool = False  # no longer used: listed only while still stored (so it can be removed), never set


log = logging.getLogger(__name__)

GONE, LEFT, UNKNOWN = "gone", "left", "unknown"  # what Secrets.forget found
CONNECTION_ID = r"[a-z][a-z0-9]{0,15}"  # a custom server's id: also the front of its tools' names (mcp_host.SERVER_ID)
CONNECTION_TOKEN = re.compile(rf"conn\.({CONNECTION_ID})\.token")


def connection_token(server_id: str) -> str:
    """The Keychain name of a custom server's token. Raises SecretError for an id that isn't one."""
    name = f"conn.{server_id}.token"
    if not CONNECTION_TOKEN.fullmatch(name):
        raise SecretError("that isn't a connection's id")
    return name


KEYS = {
    k.name: k
    for k in (
        # Claude Code uses the user's Claude plan: a long-lived token from `claude setup-token`.
        KeySpec("claude_oauth_token", "Claude sign-in token (Claude Code, your Claude plan)", "sk-ant-oat", min_length=40,
                example="sk-ant-oat01-…, the token `claude setup-token` prints"),
        # Separate from claude_oauth_token, which is passed only to the Claude Code CLI in Aura's
        # isolated Developer container. Aura's cloud-model calls use this API credential.
        KeySpec("anthropic_api_key", "Anthropic API key (Aura cloud models)", "sk-ant-", min_length=20),
        KeySpec("tavily_api_key", "Tavily API key (web search)", "tvly-"),
        KeySpec("google_client_id", "Google OAuth client ID", suffix=".apps.googleusercontent.com", min_length=40,
                group="google"),
        KeySpec("google_client_secret", "Google OAuth client secret", "GOCSPX-", group="google"),
        KeySpec("google_tokens", "Google sign-in", group="google", user_settable=False),
        KeySpec("slack_client_id", "Slack app Client ID", min_length=10, group="slack", pattern=r"\d{6,20}\.\d{6,20}",
                example="1234567890123.1234567890123"),
        KeySpec("slack_tokens", "Slack sign-in", group="slack", user_settable=False),
        KeySpec("slack_app", "Slack app's token rotation", group="slack", user_settable=False),  # not secret: kept with its app
        # Live messages (Socket Mode): the app's Aura bot user, and the app-level token that opens
        # the socket. Their own group: they're set on the Live messages card, not with the Client ID.
        KeySpec("slack_bot_token", "Slack bot token", "xoxb-", min_length=40, group="slack_live"),
        KeySpec("slack_app_token", "Slack app-level token", min_length=40, group="slack_live",
                pattern=r"(xoxe\.)?xapp-[A-Za-z0-9-]+", example="xapp-1-… (or xoxe.xapp-1-… when token rotation is on)"),
        # With app-level token rotation on (it can't be turned off again), the token lasts 12 hours and
        # is renewed with its single-use refresh token and the app's Client Secret.
        KeySpec("slack_app_refresh", "Slack app-level refresh token", min_length=20, group="slack_live",
                pattern=r"xoxe-[A-Za-z0-9-]+", example="xoxe-1-…", last4_only=True),
        KeySpec("slack_client_secret", "Slack app Client Secret", min_length=20, group="slack_live",
                pattern=r"[A-Za-z0-9]{20,64}", example="the Client Secret under App Credentials (letters and digits)",
                last4_only=True),
        KeySpec("slack_app_rotation", "Slack app-level token renewal", group="slack_live", user_settable=False),
        KeySpec("slack_bot", "Slack bot details", group="slack_live", user_settable=False),
        KeySpec("discord_bot_token", "Discord bot token", min_length=50, group="discord",
                pattern=r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{20,}",
                example="three parts joined by dots (MTA1…·Gh7…·kX9…)"),
        KeySpec("discord_profile", "Discord bot details", group="discord", user_settable=False),
    )
}


class SecretError(ValueError):
    pass


MEMORY = "memory"  # AURA_SECRETS_BACKEND: kept in the process, for a scratch run
APP = "app"  # AURA_SECRETS_BACKEND: the Windows app's store (Credential Manager), asked over the app's pipe


class MemoryStore:
    """Secrets kept in this process and nowhere else: gone when it stops. A keyring backend's three
    calls, as Secrets uses them. For a scratch run with test keys only: another process (the
    terminal chat, a Synthesis run) has a store of its own and knows none of the server's keys, so
    what it masks by their value it doesn't mask here. The Keychain is one for all of them (code
    review, 2026-12-24)."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, name: str) -> str | None:
        return self._items.get((service, name))

    def set_password(self, service: str, name: str, value: str) -> None:
        self._items[(service, name)] = value

    def delete_password(self, service: str, name: str) -> None:
        del self._items[(service, name)]  # KeyError for a name it doesn't hold, as a backend's own error


_PROCESS_STORE = MemoryStore()


def process_store() -> MemoryStore:
    """The one memory store of this process: every Secrets made in it sees the same keys."""
    return _PROCESS_STORE


_scratch_store: Callable[[], Any] = process_store  # the test suite gives each Secrets its own
_app_store: Any = None  # the app's store, in the one process the app started with its pipe (app_pipe.start_from_app)


def install_app_store(store: Any) -> None:
    """Make `store` the app's store for this process. Called once, by the server the app started,
    when it has taken the app's pipe: no other process has that pipe, so no other has this store."""
    global _app_store
    _app_store = store


def backend_problem(mac: bool | None = None, env: Mapping[str, str] = os.environ) -> str | None:
    """Why there is no store for Aura's secrets here, in words for the person starting the server, or
    None. On the Mac there always is one: the Keychain. Off the Mac the keyring library is never
    asked, because it answers with whatever it finds, which in a WSL distro may be nothing or a
    backend that keeps secrets in a file of plain text (Aura's review of the Windows design,
    2026-12-24). The store there is one Aura names, or none: the Windows app's, which only the
    server the app started can ask, or memory for a scratch run."""
    if MAC if mac is None else mac:
        return None
    named = env.get("AURA_SECRETS_BACKEND", "")
    if named == MEMORY:
        return None
    scratch = (f"For a scratch run with test keys, set AURA_SECRETS_BACKEND={MEMORY}: they are kept in memory "
               "and are gone when the server stops.")
    if named == APP:
        if _app_store is not None:
            return None
        return (f"AURA_SECRETS_BACKEND={APP} names the Windows app's store, which is asked over the pipe the app holds: "
                f"only the server the app starts can reach it, and this wasn't started that way. {scratch}")
    if not named:
        return ("no store for Aura's keys is set up on this system. On Windows the app holds them and hands them to "
                f"the server it starts (AURA_SECRETS_BACKEND={APP}). {scratch}")
    return f"AURA_SECRETS_BACKEND is {named!r}, which isn't a store Aura uses. {scratch}"


def app_named(mac: bool | None = None, env: Mapping[str, str] = os.environ) -> bool:
    """Whether the store named for this run is the Windows app's. Never on the Mac."""
    return not (MAC if mac is None else mac) and env.get("AURA_SECRETS_BACKEND", "") == APP


def backend_notice(mac: bool | None = None, env: Mapping[str, str] = os.environ) -> str | None:
    """What the server says at start when its keys are in memory only (Aura's condition, 2026-12-25):
    a scratch run must say that it is one. None on the Mac and wherever the start is refused."""
    if (MAC if mac is None else mac) or env.get("AURA_SECRETS_BACKEND", "") != MEMORY:
        return None
    return ("Aura's keys are kept in memory for this run (AURA_SECRETS_BACKEND=memory) and are gone when it stops. "
            "This is for a scratch run with test keys: don't give it a key you use elsewhere.")


def default_backend(mac: bool | None = None, env: Mapping[str, str] = os.environ) -> Any:
    """The store Aura's secrets live in: the Keychain on the Mac, the named one elsewhere. Raises
    SecretError where there is none (`backend_problem` says why)."""
    if problem := backend_problem(mac, env):
        raise SecretError(problem[0].upper() + problem[1:])
    if MAC if mac is None else mac:
        import keyring

        return keyring.get_keyring()
    return _app_store if env.get("AURA_SECRETS_BACKEND", "") == APP else _scratch_store()


class Secrets:
    """A thin, testable wrapper over a keyring backend (the macOS Keychain in production)."""

    def __init__(self, backend: Any = None, audit_record: Callable[..., None] = lambda *a, **k: None):
        self.backend = default_backend() if backend is None else backend
        self.record = audit_record
        # The ids of the custom servers there are now (the Keychain can't be asked for a list). Set where Aura is built.
        self.connections: Callable[[], Iterable[str]] = lambda: ()
        self._token_names: list[str] = []
        # Tokens typed for a custom server's review, by connection id, until the review is approved. In memory
        # only: nothing is in the Keychain for a server the user hasn't approved, a denied review leaves no trace,
        # and an approved connection's own token isn't touched by a review of the same id (code review, 2026-12-24).
        self._held: dict[str, str] = {}

    def read(self, name: str) -> str | None:
        """As `get`, for a caller that must tell "not set" from "the store couldn't be asked": a
        locked Keychain, or the app's store not answering, raises here. The masker keeps its last
        list on that, and a renewal doesn't take a missing answer for a missing key (code review
        of the app's store, 2026-12-31)."""
        self._spec(name)
        return self.backend.get_password(SERVICE, name) or None

    def get(self, name: str) -> str | None:
        self._spec(name)
        try:
            return self.read(name)
        except Exception:  # noqa: BLE001: a locked or unavailable Keychain means "not set"
            return None

    def set(self, name: str, value: str) -> None:
        """A value the user pasted (an API key, a connection's credential): checked first."""
        value = self.spec_check(name, value)
        self.backend.set_password(SERVICE, name, value)
        self.record("secret_set", name=name)  # the name only, never the value

    def spec_check(self, name: str, value: str) -> str:
        """Whether a pasted value has the right shape (without storing it); returns it trimmed."""
        spec = self._spec(name)
        if not spec.user_settable:
            raise SecretError(f"{spec.label} is written only by Aura's sign-in, not by hand.")
        if spec.retired:
            raise SecretError(f"Aura doesn't use the {spec.label.split(' (')[0]} any more.")
        value = value.strip()
        if (not value.startswith(spec.prefix) or not value.endswith(spec.suffix) or len(value) < spec.min_length
                or any(c.isspace() for c in value) or (spec.pattern and not re.fullmatch(spec.pattern, value))):  # fmt: skip
            what = spec.label.split(" (")[0]
            article = "an" if what[0].lower() in "aeiou" else "a"
            should = (f"look like {spec.example}" if spec.example else f"start with '{spec.prefix}'" if spec.prefix
                      else f"end with '{spec.suffix}'")  # fmt: skip
            raise SecretError(f"That doesn't look like {article} {what} (it should {should}).")
        return value

    def store(self, name: str, value: str) -> None:
        """A value only the server produces (sign-in tokens, as JSON)."""
        spec = self._spec(name)
        if spec.user_settable:
            raise SecretError(f"use set() for {spec.label}")
        self.backend.set_password(SERVICE, name, value)
        self.record("secret_stored", name=name)

    def delete(self, name: str) -> bool:
        self._spec(name)
        try:
            self.backend.delete_password(SERVICE, name)
        except Exception:  # noqa: BLE001: nothing to delete
            return False
        self.record("secret_deleted", name=name)
        return True

    def forget(self, name: str) -> str:
        """Delete a secret and look whether it is gone: GONE, LEFT (it is still there) or UNKNOWN (the Keychain
        couldn't be read afterwards). `delete` and `get` both answer "not there" when the Keychain can't be
        used, which is right for reading a key and wrong for this: a token that may still be there is treated
        as there (Aura's review, 2026-12-24: a connection's token must never outlive it unseen)."""
        try:
            self.delete(name)
        except OSError:  # the delete was made and only its audit line couldn't be written: the read below still tells
            log.warning("a secret's removal couldn't be put in the audit log")
        try:
            return LEFT if self.backend.get_password(SERVICE, name) else GONE
        except Exception:  # noqa: BLE001 - it can't be seen to be gone
            return UNKNOWN

    def listing(self, group: str = "keys") -> list[dict[str, Any]]:
        """For Settings: which of a group's secrets are set, with a masked hint. Never the value,
        and never a hint of a sign-in token."""
        out = []
        for spec in KEYS.values():
            if spec.group != group or not spec.user_settable:
                continue
            value = self.get(spec.name)
            if spec.retired and value is None:
                continue
            out.append({"name": spec.name, "label": spec.label, "set": value is not None,
                        "hint": self.hint(spec, value) if value else None, "retired": spec.retired})  # fmt: skip
        return out

    @staticmethod
    def hint(spec: KeySpec, value: str) -> str:
        if spec.last4_only:
            return f"…{value[-4:]}"
        if spec.prefix:
            return f"{spec.prefix}…{value[-4:]}"
        return f"{value[:6]}…{spec.suffix.lstrip('.')}" if spec.suffix else f"{value[:4]}…{value[-4:]}"

    def connection_tokens(self) -> list[str]:
        """The names of the custom servers' tokens there may be now (the Keychain can't be asked for a list):
        one for each connection `connections` names. Set where Aura is built."""
        try:
            self._token_names = [connection_token(server_id) for server_id in self.connections()]
        except Exception:  # noqa: BLE001 - it never stops a read; the last list that could be made still stands
            log.warning("the custom servers' ids couldn't be listed: their tokens are masked from the last list")
        return self._token_names

    def hold(self, server_id: str, token: str) -> None:
        """Keep a pasted token for a review, after checking its shape. Raises SecretError."""
        self._held[server_id] = self.spec_check(connection_token(server_id), token)

    def held(self, server_id: str) -> str | None:
        return self._held.get(server_id)

    def drop(self, server_id: str) -> None:
        self._held.pop(server_id, None)

    def keep(self, server_id: str) -> None:
        """The review was approved: the token typed for it becomes the connection's, in the Keychain."""
        token = self._held.pop(server_id, None)
        if token is not None:
            self.set(connection_token(server_id), token)

    def held_values(self) -> list[str]:
        return list(self._held.values())

    @staticmethod
    def _spec(name: str) -> KeySpec:
        if name in KEYS:
            return KEYS[name]
        if found := CONNECTION_TOKEN.fullmatch(name):
            # A custom server's token (Sprint 7 phase 2a): what the user pasted when they added it. Printable
            # ASCII with no space, so it can't carry a line break into a header.
            # Twelve characters at least: the masker doesn't mask anything shorter (masking.MIN_LITERAL).
            return KeySpec(name, f"token of the custom server {found.group(1)}", min_length=12, group=f"conn.{found.group(1)}",
                           pattern=r"[\x21-\x7e]{12,4096}", example="the token the server gave you: 12 characters or more, no spaces",
                           last4_only=True)
        raise SecretError(f"unknown key '{name}'")
