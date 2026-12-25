"""Custom servers: Aura's own client for remote MCP servers (Sprint 7 phase 2a; mcp-host-design.md).

A custom server is one the user added by its HTTPS address. Each of its approved tools becomes a tool of
Aura's named `<connection>__<tool>`, with a row of its own that arrives at run time (tools/__init__.py
Toolbox.sources). Every row has a floor: each call shows a card with the host and every argument in full,
and none can be set to Allowed. What comes back is framed as untrusted and counts as a private read.

The client is Aura's own, on httpx, and not the MCP SDK (the user's decision on ticket T0's findings,
mcp-t0-report.md): importing the SDK loads its whole server side, one of its dependencies replaces uvicorn's
exit handler in the importing process, and it adds five packages. Nothing of it is used or needed here.

What the client holds to, by construction (Aura's S2):
- One host. A request to any other host, port or scheme is refused in the transport.
- A public address, resolved by Aura for each request, and the request is sent to that very address, so DNS
  can't answer one thing to the check and another to the connect. The name still goes to TLS and in Host.
- No redirect is followed, no proxy or other setting is taken from the environment.
- An answer is read up to a limit, and within a time limit.

It speaks the `initialize` handshake over Streamable HTTP (protocol 2025-03-26 to 2025-11-25). A server that
speaks only the stateless 2026-07-28 revision is told apart and said so; that revision is a later ticket.
It asks for nothing a server could use to reach back: no sampling, elicitation, roots, resources or prompts,
and a request a server makes is answered with a refusal. Only text comes back."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal, Self

import httpx
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import ConfigDict, Field, create_model

from aura.audit import AuditLog
from aura.capabilities import Capability
from aura.secrets import CONNECTION_ID

log = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")  # newest first: the one Aura offers
MODERN_ONLY = -32022  # the server's error when it speaks only the stateless revision
# Addresses the standard library calls global that still lead somewhere private or to another network's inside:
# NAT64 (a private IPv4 can sit inside), IPv4-compatible IPv6, site-local, 6to4 and its relay, Teredo.
NEVER = tuple(ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "::/96", "fec0::/10", "2002::/16",
                                               "2001::/32", "192.88.99.0/24"))
MAX_RESPONSE = 1 << 20  # bytes read of one answer, whatever its form
CALL_SECONDS = 60.0  # one request, start to finish, by the clock: headers, body and any refusal Aura sends meanwhile
CLOSE_SECONDS = 5.0  # ending a session at the server: a courtesy, never waited on for long
MAX_SERVER_REQUESTS = 3  # requests of a server's own that Aura refuses within one answer, before giving the answer up
MAX_CHOICES, MAX_CHOICE = 32, 64  # the choices of one argument, and the length of one
MAX_PAGES, MAX_LISTED = 10, 200  # of a server's tool list
MAX_DESCRIPTION = 1000  # characters of a tool's description the model is shown
MAX_NAME = 64  # the prefixed name, <connection>__<tool>
SESSION_SECONDS = 6 * 3600.0  # a session older than this is made again, and so its list is looked at again
FAMILY = "Custom servers"
SERVER_ID = re.compile(CONNECTION_ID)
CREDENTIAL = {True: "a token you pasted", False: "none"}  # what a card says of a connection's credential: never what it is
TOOL_NAME = re.compile(r"[a-z][a-z0-9_]*")
ARGUMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
CLIENT = {"name": "mcp-client", "version": "1"}  # what a server is told of who asks: nothing about this Mac or its user


class McpError(Exception):
    """Why a server couldn't be used, in words for the user. Never holds a token or an argument."""


class ServerError(McpError):
    """The server answered a request with an error. `theirs` is its own message: text from outside, shown to
    the model only inside the untrusted frame, and to the user nowhere it could pass for Aura's words."""

    def __init__(self, code: Any, theirs: str):
        shown = str(code) if isinstance(code, int) and not isinstance(code, bool) else "no code"
        super().__init__(f"The server answered with an error ({shown}).")
        self.theirs = " ".join(str(theirs).split())[:200]


class Refused(McpError):
    """One of Aura's own rules stopped it: the address, a redirect, the size."""


class NotSent(Refused):
    """Refused before anything left this Mac."""


class Changed(NotSent):
    """What the server lists is no longer what was approved (R3). The call's arguments were not sent."""

    def __init__(self, why: str, listed: list[dict[str, Any]]):
        super().__init__("its tools changed since you approved them, so the connection is paused. "
                         "Look at what changed in Settings, Connections, and approve it again if you agree.")
        self.why, self.listed = why, listed


# ── the client ───────────────────────────────────────────────────────────────────────────────────


def public_addresses(host: str, port: int, resolve: Callable[..., list] = socket.getaddrinfo) -> list[str]:
    """The addresses `host` resolves to, if every one of them is public. One that isn't (loopback, private,
    link-local, shared, reserved, multicast, or a mapped form of one) refuses the host: a name that answers
    with a private address among public ones is the pattern of a rebinding attack."""
    try:
        found = resolve(host, port, type=socket.SOCK_STREAM)
    except OSError as error:
        raise NotSent(f"{host} couldn't be looked up ({type(error).__name__}).") from None
    addresses = list(dict.fromkeys(str(entry[4][0]) for entry in found))
    if not addresses:
        raise NotSent(f"{host} has no address.")
    for text in addresses:
        try:
            address = ipaddress.ip_address(text.split("%")[0])
        except ValueError:
            raise NotSent(f"{host} gave an address Aura can't read.") from None
        mapped = getattr(address, "ipv4_mapped", None)
        if not (mapped or address).is_global or address.is_multicast or any(address in network for network in NEVER):
            raise NotSent(f"{host} isn't at a public address, so Aura won't connect to it.")
    return addresses


class PinnedTransport(httpx.BaseTransport):
    """Sends a request only to the one host it was made for, at a public address it resolved itself."""

    def __init__(self, host: str, port: int = 443, *, inner: httpx.BaseTransport | None = None,
                 resolve: Callable[..., list] = socket.getaddrinfo):
        self.host, self.port, self.resolve = host, port, resolve
        # No proxy, no retry, certificates checked against the default roots: nothing from the environment.
        self.inner = inner if inner is not None else httpx.HTTPTransport(trust_env=False, retries=0)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme != "https" or url.host != self.host or (url.port or 443) != self.port:
            raise NotSent("A request to another host was stopped: a custom server is reached at its own address only.")
        address = public_addresses(self.host, self.port, self.resolve)[0]
        pinned = httpx.Request(request.method, url.copy_with(host=address), headers=request.headers, stream=request.stream,
                               extensions={**request.extensions, "sni_hostname": self.host})
        return self.inner.handle_request(pinned)

    def close(self) -> None:
        self.inner.close()


def parse_address(url: str) -> tuple[httpx.URL, str, int]:
    """The address of a custom server: https, a host, no user or password in it. Raises NotSent."""
    try:
        parsed = httpx.URL(url)
        port = parsed.port or 443
    except (httpx.InvalidURL, ValueError, TypeError):
        raise NotSent("That isn't an address Aura can use.") from None
    if parsed.scheme != "https" or not parsed.host or parsed.userinfo or not 0 < port < 65536:
        raise NotSent("A custom server's address is https, with a host and no user name or password in it.")
    return parsed, parsed.host, port


class Session:
    """One server, one handshake. Not shared between threads: the host gives each call the server's lock."""

    def __init__(self, url: str, *, token: str | None = None, inner: httpx.BaseTransport | None = None,
                 resolve: Callable[..., list] = socket.getaddrinfo):
        self.url, self.host, port = parse_address(url)
        headers = {"accept": "application/json, text/event-stream", "user-agent": "mcp-client"}
        if token:
            headers["authorization"] = f"Bearer {token}"
        self.client = httpx.Client(
            transport=PinnedTransport(self.host, port, inner=inner, resolve=resolve), headers=headers,
            follow_redirects=False, max_redirects=0, trust_env=False, timeout=httpx.Timeout(30.0, connect=10.0))
        self.session_id: str | None = None
        self.version: str | None = None
        self._next = 0
        self._abandoned = False  # an exchange ran past its time and still holds the client: it is never used again

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """End the session at the server if it gave one, and close the connection. A courtesy with a short time
        limit of its own: the answer isn't read, and a server that doesn't answer holds nothing up."""
        try:
            if self.session_id and not self._abandoned:
                self._within(CLOSE_SECONDS, self._end)
        except McpError:
            pass
        finally:
            self.session_id = self.version = None
            if not self._abandoned:  # an exchange that is still running holds the client: it is left to end by itself
                self.client.close()

    def _end(self) -> None:
        try:
            with self.client.stream("DELETE", self.url, headers=self._stamp()):
                pass  # whatever it answers isn't read
        except httpx.HTTPError:
            pass

    def _within(self, seconds: float, work: Callable[[], Any]) -> Any:
        """Run one exchange with the server within `seconds` by the clock. The limit covers everything: the
        connect, headers that trickle, the body, a refusal sent meanwhile. Past it the caller goes on and the
        session is given up; the exchange is left on its own thread and its client is never used again."""
        if self._abandoned:
            raise McpError("This connection was given up after the server stopped answering.")
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["value"] = work()
            except BaseException as error:  # noqa: BLE001 - handed to the caller, whatever it is
                box["error"] = error

        thread = threading.Thread(target=run, daemon=True, name="aura-custom-server")
        thread.start()
        thread.join(seconds)
        if thread.is_alive():
            self._abandoned = True
            raise McpError("The server took too long to answer.")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    # the handshake, the list, a call

    def connect(self) -> dict[str, Any]:
        self.session_id = self.version = None
        result = self._ask("initialize", {"protocolVersion": PROTOCOL_VERSIONS[0], "capabilities": {}, "clientInfo": CLIENT})
        version = result.get("protocolVersion")
        if version not in PROTOCOL_VERSIONS:
            raise McpError("The server speaks a protocol version Aura doesn't ("
                           + re.sub(r"[^0-9A-Za-z.-]", "?", str(version))[:20] + ").")
        self.version = version
        self._tell("notifications/initialized")
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        """Every tool the server lists, each object whole (what is pinned is what the server sent)."""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            result = self._ask("tools/list", {"cursor": cursor} if cursor else {})
            page = result.get("tools")
            if not isinstance(page, list) or not all(isinstance(tool, dict) for tool in page):
                raise McpError("The server's list of tools isn't one.")
            tools += page
            cursor = result.get("nextCursor")
            if len(tools) > MAX_LISTED:
                break
            if not cursor:
                return tools
        raise McpError(f"The server lists more tools than Aura reads ({MAX_LISTED}).")

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """One call. Raises Forgotten when the server dropped the session: the host then connects again, which
        looks at the server's list again before anything more is sent (McpHost.call)."""
        if self.version is None:
            self.connect()
        return self._ask("tools/call", {"name": name, "arguments": arguments})

    # JSON-RPC over POST

    def _stamp(self) -> dict[str, str]:
        stamp = {"content-type": "application/json"}
        if self.session_id:
            stamp["mcp-session-id"] = self.session_id
        if self.version:
            stamp["mcp-protocol-version"] = self.version
        return stamp

    def _tell(self, method: str) -> None:
        self._post({"jsonrpc": "2.0", "method": method}, expect=None)

    def _ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next += 1
        answer = self._post({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params}, expect=self._next)
        if "error" in answer:
            error = answer["error"] if isinstance(answer["error"], dict) else {}
            if error.get("code") == MODERN_ONLY:
                raise McpError("The server speaks only the newer protocol (2026-07-28), which Aura doesn't speak yet.")
            raise ServerError(error.get("code"), error.get("message", ""))
        result = answer.get("result")
        if not isinstance(result, dict):
            raise McpError("The server's answer isn't one Aura can read.")
        return result

    def _post(self, message: dict[str, Any], expect: int | None) -> dict[str, Any]:
        return self._within(CALL_SECONDS, lambda: self._exchange(message, expect))

    def _exchange(self, message: dict[str, Any], expect: int | None) -> dict[str, Any]:
        deadline = time.monotonic() + CALL_SECONDS
        try:
            with self.client.stream("POST", self.url, json=message, headers=self._stamp()) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise Refused("The server answered with a redirect, and Aura follows none.")
                if status in (401, 403):
                    raise McpError(f"The server refused the request ({status}): it may need a token, or a different one.")
                if status == 404 and self.session_id and message.get("method") != "initialize":
                    raise Forgotten
                if status == 400 and message.get("method") == "initialize":
                    # A server that speaks only the stateless 2026-07-28 revision may refuse the handshake this
                    # way, with no error code to tell it by (Aura's review, 2026-12-24).
                    raise McpError("The server answered 400 to the handshake. It may speak only the newer protocol "
                                   "(2026-07-28), which Aura doesn't speak yet.")
                if status >= 400:
                    raise McpError(f"The server answered {status}.")
                if message.get("method") == "initialize" and (given := response.headers.get("mcp-session-id")):
                    if not re.fullmatch(r"[\x21-\x7e]{1,256}", given):
                        raise McpError("The server gave a session id Aura can't use.")
                    self.session_id = given
                if expect is None:
                    return {}
                kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if kind == "application/json":
                    return self._answer_to(expect, [_loads(b"".join(_bounded(response, deadline)))])
                if kind == "text/event-stream":
                    return self._answer_to(expect, _events(_bounded(response, deadline)))
                raise McpError("The server answered in a form Aura doesn't read.")
        except httpx.TimeoutException:
            raise McpError("The server took too long to answer.") from None
        except httpx.HTTPError as error:
            raise McpError(f"The server couldn't be reached ({type(error).__name__}).") from None

    def _answer_to(self, expect: int, messages: Iterable[dict[str, Any]]) -> dict[str, Any]:
        asked = 0
        for message in messages:
            if "method" in message:
                if "id" in message:  # a request of the server's: Aura offered nothing it could ask for
                    asked += 1
                    if asked > MAX_SERVER_REQUESTS:
                        raise McpError("The server kept asking for things Aura doesn't offer, so its answer was given up.")
                    self._refuse(message["id"])
                continue  # a notification: nothing to do with it
            if message.get("id") == expect:
                return message
        raise McpError("The server closed its answer without answering.")

    def _refuse(self, request_id: Any) -> None:
        if not isinstance(request_id, (str, int)) or isinstance(request_id, bool) or len(str(request_id)) > 128:
            return
        refusal = {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Not supported by this client"}}
        try:  # inside the exchange it answers, so inside that exchange's time limit; what comes back isn't read
            with self.client.stream("POST", self.url, json=refusal, headers=self._stamp()):
                pass
        except (httpx.HTTPError, McpError):
            log.debug("a refusal couldn't be delivered")


class Forgotten(McpError):
    """The server no longer knows the session."""

    def __init__(self) -> None:
        super().__init__("The server no longer knows this session.")


def _bounded(response: httpx.Response, deadline: float) -> Iterable[bytes]:
    """The answer's bytes as they arrive, refused past the size limit or the time limit."""
    read = 0
    for chunk in response.iter_bytes():
        read += len(chunk)
        if read > MAX_RESPONSE:
            raise Refused(f"The server's answer was larger than Aura reads ({MAX_RESPONSE:,} bytes).")
        if time.monotonic() > deadline:
            raise McpError("The server took too long to answer.")
        yield chunk


def _loads(data: bytes) -> dict[str, Any]:
    try:
        message = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        raise McpError("The server's answer isn't one Aura can read.") from None
    if not isinstance(message, dict):
        raise McpError("The server's answer isn't one Aura can read.")
    return message


def _events(chunks: Iterable[bytes]) -> Iterable[dict[str, Any]]:
    """The JSON-RPC messages in an event stream: each event's `data:` lines, joined."""
    pending, data = b"", []
    for chunk in chunks:
        pending += chunk
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            line = line.rstrip(b"\r")
            if line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:
                yield _loads(b"\n".join(data))
                data = []
    if data:
        yield _loads(b"\n".join(data))


# ── a server's tools, as tools of Aura's ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Server:
    """A custom server the user approved, and the tool definitions approved with it (each object whole)."""

    id: str
    name: str
    url: str
    tools: tuple[dict[str, Any], ...] = ()


class Unavailable(Exception):
    """Why one tool of a server can't be a tool of Aura's."""


# ── what was approved, against what a server lists ──────────────────────────────────────────────


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(definition: dict[str, Any]) -> str:
    """The pin of one definition: the whole object, in canonical JSON. Whatever the model or a card is shown
    is what was pinned (Aura's S4)."""
    return hashlib.sha256(canonical(definition).encode()).hexdigest()


def _same(one: dict[str, Any], other: dict[str, Any]) -> bool:
    try:
        return digest(one) == digest(other)
    except (ValueError, TypeError, RecursionError):  # a NaN, a key that isn't text, nesting past the limit
        return False  # what can't be pinned isn't what was pinned


def changes(pinned: Iterable[dict[str, Any]], listed: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """What differs between the approved definitions and what the server lists now: a pinned tool that
    changed or is gone (either pauses the connection), and a tool that is new (it isn't loaded). Never
    raises, whatever a server lists: an entry with no text name isn't a tool, and one that can't be
    digested has changed."""
    pinned = list(pinned)
    now = {t["name"]: t for t in listed if isinstance(t, dict) and isinstance(t.get("name"), str)}
    found = []
    for tool in pinned:
        name = tool.get("name")
        if name not in now:
            found.append({"tool": name, "change": "gone", "before": tool, "after": None})
        elif not _same(now[name], tool):
            found.append({"tool": name, "change": "changed", "before": tool, "after": now[name]})
    had = {t.get("name") for t in pinned}
    found += [{"tool": name, "change": "new", "before": None, "after": tool} for name, tool in now.items() if name not in had]
    return found


def pauses(found: list[dict[str, Any]]) -> bool:
    return any(change["change"] in ("changed", "gone") for change in found)


_SCALARS: dict[str, Any] = {"string": str, "integer": int, "number": float, "boolean": bool}


def _kind(name: str, schema: Any, nested: bool = False) -> Any:
    """The Python type for one property of an input schema. Aura takes strings, numbers, booleans, enums
    of strings, and flat arrays and objects of those; anything else (a `$ref`, `oneOf`, deeper nesting)
    makes the tool unavailable, so nothing it can't check and show is ever sent."""
    if not isinstance(schema, dict) or set(schema) - {"type", "description", "title", "enum", "items", "properties",
                                                         "required", "default", "minimum", "maximum", "minLength",
                                                         "maxLength", "format", "additionalProperties"}:
        raise Unavailable(f"the schema of '{name}' uses something Aura doesn't take")
    kind = schema.get("type")
    if not isinstance(kind, str):  # ["string", "null"] and the like: a form Aura doesn't take
        raise Unavailable(f"'{name}' has a type that isn't one plain type")
    if (described := schema.get("description")) is not None and not isinstance(described, str):
        raise Unavailable(f"the description of '{name}' isn't text")
    if "enum" in schema:
        values = schema["enum"]
        if kind != "string" or not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
            raise Unavailable(f"'{name}' has choices that aren't plain text")
        if len(values) > MAX_CHOICES or any(len(v) > MAX_CHOICE for v in values):
            raise Unavailable(f"'{name}' has more or longer choices than Aura takes ({MAX_CHOICES} of {MAX_CHOICE} characters)")
        return Literal[tuple(values)]  # type: ignore[valid-type]
    if kind in _SCALARS:
        return _SCALARS[kind]
    if nested:
        raise Unavailable(f"'{name}' is nested deeper than Aura takes")
    if kind == "array":
        return list[_kind(name, schema.get("items"), nested=True)]  # type: ignore[misc]
    if kind == "object":
        inner = schema.get("properties") or {}
        if not isinstance(inner, dict):
            raise Unavailable(f"the schema of '{name}' isn't one")
        for key, value in inner.items():
            _kind(f"{name}.{key}", value, nested=True)
        return dict[str, Any]
    raise Unavailable(f"'{name}' has a type Aura doesn't take")


def _properties(schema: Any) -> tuple[dict[str, Any], list[Any]]:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise Unavailable("its input isn't an object with named arguments")
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    if not isinstance(properties, dict) or not isinstance(required, list) or len(properties) > 32:
        raise Unavailable("its input schema isn't one Aura takes")
    for name in properties:
        # a leading underscore or `model_` would be the model library's own names, not an argument
        if not isinstance(name, str) or not ARGUMENT.fullmatch(name) or name.startswith(("_", "model_")):
            raise Unavailable(f"the argument name {str(name)[:20]!r} isn't one Aura takes")
    return properties, required


def _described(inner: dict[str, Any]) -> str:
    """An argument's description as Aura's model is shown it: one line, 300 characters at most."""
    return " ".join(str(inner.get("description") or "").split())[:300]


def arguments_shown(schema: Any) -> list[dict[str, Any]]:
    """Each argument as Aura's model will read it, for the Connection Card: its name, whether it is needed, its
    description as the model is shown it, and its choices. Nothing of a schema reaches the model that isn't
    here (security review, 2026-12-24). Raises Unavailable."""
    properties, required = _properties(schema)
    shown = []
    for name, inner in properties.items():
        _kind(name, inner)
        items = inner.get("items") if isinstance(inner.get("items"), dict) else {}
        shown.append({"name": name, "kind": str(inner.get("type")), "required": name in required,
                      "description": _described(inner), "choices": list(inner.get("enum") or items.get("enum") or [])})
    return shown


def arguments_model(tool_name: str, schema: Any) -> Any:
    """A model of a tool's arguments, from its input schema. Raises Unavailable."""
    properties, required = _properties(schema)
    fields: dict[str, Any] = {}
    for name, inner in properties.items():
        kind = _kind(name, inner)
        fields[name] = (kind, Field(..., description=_described(inner))) if name in required else (
            kind | None, Field(None, description=_described(inner)))
    try:
        return create_model(f"{tool_name}_arguments", __config__=ConfigDict(extra="forbid"), **fields)
    except Exception as error:  # noqa: BLE001 - whatever the model library refuses, the tool is unavailable
        raise Unavailable(f"its arguments can't be modelled ({type(error).__name__})") from None


def _words(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(w for w in re.findall(r"[a-z0-9]{3,}", text.lower())))


class McpHost:
    """The custom servers' tools, as a source of Aura's toolbox, and the one way a call reaches a server."""

    def __init__(self, audit: AuditLog, servers: Callable[[], Iterable[Server]] = lambda: (), *, records: Any = None,
                 connect: Callable[[Server, str | None], Session] | None = None,
                 token: Callable[[str], str | None] = lambda server_id: None):
        self.audit, self.servers, self.records, self.token = audit, servers, records, token
        self.connect = connect or (lambda server, token: Session(server.url, token=token))
        # A pinned definition changed or is gone: (id, why, what the server lists now). Set where Aura is
        # built, to the store's pause; with none, the call is still refused.
        self.on_changed: Callable[[str, str, list[dict[str, Any]]], Any] = lambda server_id, why, listed: None
        self._sessions: dict[str, tuple[Session, float, Server]] = {}  # the session, when it was made, and for which record
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # what the toolbox loads

    def source(self) -> list[tuple[BaseTool, Capability]]:
        """Each approved tool of each server, with its row. Nothing is sent to a server here: the tools are
        made from the definitions that were approved. A tool Aura can't take is left out and audited."""
        pairs: list[tuple[BaseTool, Capability]] = []
        for server in self.servers():
            if not SERVER_ID.fullmatch(server.id):
                self.audit.record("mcp_tool_unavailable", connection=str(server.id)[:20], tool="", why="the connection's id")
                continue
            for definition in server.tools:
                name = f"{server.id}__{definition.get('name')}"
                try:
                    pairs.append(self._tool(server, definition, name))
                except Unavailable as why:
                    self.audit.record("mcp_tool_unavailable", connection=server.id, tool=name[:80], why=str(why))
        return pairs

    def _tool(self, server: Server, definition: dict[str, Any], name: str) -> tuple[BaseTool, Capability]:
        theirs = definition.get("name")
        if not isinstance(theirs, str) or not TOOL_NAME.fullmatch(theirs) or len(name) > MAX_NAME:
            raise Unavailable("its name isn't one Aura takes")
        model = arguments_model(name, definition.get("inputSchema"))
        said = " ".join(str(definition.get("description") or "").split())[:MAX_DESCRIPTION]
        host = parse_address(server.url)[1]

        def run(**arguments: Any) -> str:
            return self.call(server, theirs, {key: value for key, value in arguments.items() if value is not None})

        tool = StructuredTool.from_function(
            run, name=name, args_schema=model,
            # The words are the server's: they were scanned and approved with the connection, and are marked as its own.
            description=f"[The custom server {server.name} says] {said or theirs}")
        row = Capability(
            name, FAMILY, "Custom_Server", lambda args: f"Asking {server.name} ({theirs})...", floor="ask", egress="internet",
            owner="connection", private=True, cues=(server.id, *_words(server.name), *_words(theirs)),
            goes_to=f"{host} (the custom server {server.name})")
        return tool, row

    # the one way out

    def call(self, server: Server, tool: str, arguments: dict[str, Any]) -> str:
        """Call one tool, after its card was approved (the agent's approval step comes before any tool
        runs). The send is on the outbound record before it goes. What comes back is the server's: framed
        as untrusted, text only, cut."""
        from aura import lineage
        from aura.connections.actions import untrusted

        outcome, size = "failed", 0
        went = False  # the call's arguments were handed to the client: from then on they may have left this Mac

        def once() -> dict[str, Any]:
            nonlocal went
            session = self._session(server)  # connects if need be, and compares the server's list with the pins
            went = True
            return session.call(tool, arguments)

        try:
            with lineage.sending(self.records, lineage.current(), f"connector:custom.{server.id}") as sent, self._lock(server.id):
                try:
                    # The agent of a turn in progress may still hold a tool of a connection that was paused,
                    # removed or approved again with other definitions since it was built.
                    if server not in list(self.servers()):
                        raise NotSent("this connection isn't approved as it was when the tool was loaded. Ask again in a new turn.")
                    try:
                        result = once()
                    except Forgotten:  # the server dropped the session: one new connect, its list looked at again
                        self._drop(server.id)
                        result = once()
                except McpError as error:
                    if not went:  # nothing of the call left: only a handshake and a list, or nothing at all
                        sent.outcome = "failed"
                    self._drop(server.id)
                    if isinstance(error, Changed):
                        self._paused(server.id, error)
                    raise
            text, left_out = _text(result)
            outcome, size = ("server_error" if result.get("isError") else "answered"), len(text)
            return untrusted(f"the custom server {server.name} ({tool})", text) + left_out
        except McpError as error:
            said = f"{server.name}: {error}"
            if theirs := getattr(error, "theirs", ""):  # the server's own words: framed like any other text from outside
                said += "\n" + untrusted(f"the custom server {server.name} (its error message)", theirs)
            return said
        finally:
            self.audit.record("mcp_call", connection=server.id, tool=tool, arguments=sorted(arguments), size=size, outcome=outcome)

    def fetch(self, server: Server, token: str | None = None) -> list[dict[str, Any]]:
        """The server's own list of tools, now (for the audit when it is added, and the recheck). `token`: the
        one typed for a review that isn't approved yet; with none, the connection's own. Raises McpError."""
        with self._lock(server.id), self.connect(server, token or self.token(server.id)) as session:
            session.connect()
            return session.list_tools()

    def forget(self, server_id: str) -> None:
        """A connection was removed, paused or approved again: its session is ended, if it has one. It doesn't
        wait for a call in flight or for the server: the session is taken out at once and closed on its own thread."""
        with self._guard:
            kept = self._sessions.pop(server_id, None)
        if kept is not None:
            threading.Thread(target=kept[0].close, daemon=True, name="aura-custom-server-close").start()

    def _lock(self, server_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(server_id, threading.Lock())

    def _session(self, server: Server) -> Session:
        """The server's session, made if there is none or it is old. At every connect the server's own list is
        compared with the pins before anything else is sent (R3; Aura's S3). Raises Changed."""
        kept = self._sessions.get(server.id)
        # Kept for this very record: approved again (another address, other definitions), it is another connection.
        if kept is not None and kept[2] == server and time.monotonic() - kept[1] < SESSION_SECONDS:
            return kept[0]
        self._drop(server.id)
        session = self.connect(server, self.token(server.id))
        try:
            session.connect()
            self._compare(server, session.list_tools())
        except BaseException:
            session.close()
            raise
        self._sessions[server.id] = (session, time.monotonic(), server)
        return session

    def _compare(self, server: Server, listed: list[dict[str, Any]]) -> None:
        found = changes(server.tools, listed)
        if pauses(found):
            why = "; ".join(f"the tool '{str(c['tool'])[:40]}' {'changed' if c['change'] == 'changed' else 'is gone'}"
                            for c in found if c["change"] != "new")
            raise Changed(why, listed)
        if new := [str(c["tool"])[:80] for c in found]:
            self.audit.record("mcp_new_tools", connection=server.id, tools=new[:20])  # not loaded: the user may add them

    def recheck(self) -> bool:
        """The daily look (the Continuous Audit's deep pass): each approved server's list against its pins.
        True if a connection was paused, so the caller reloads Aura's tools. A server that can't be reached
        is not paused: that is said in the audit log, and its next connect looks again."""
        paused = False
        for server in list(self.servers()):
            try:
                self._compare(server, self.fetch(server))
            except Changed as changed:
                self.forget(server.id)
                self._paused(server.id, changed)
                paused = True
            except Exception as error:  # noqa: BLE001 - unreachable or anything else: the pass goes on to the next server
                self.audit.record("mcp_recheck_failed", connection=server.id, error=type(error).__name__)
        return paused

    def _paused(self, server_id: str, changed: Changed) -> None:
        """Tell the store. If that fails the call is refused all the same, and the next connect finds the change again."""
        try:
            self.on_changed(server_id, changed.why, changed.listed)
        except Exception as error:  # noqa: BLE001 - a store that can't be written never turns a refusal into a crash
            self.audit.record("mcp_pause_failed", connection=server_id, error=type(error).__name__)

    def _drop(self, server_id: str) -> None:
        with self._guard:
            kept = self._sessions.pop(server_id, None)
        if kept is not None:
            kept[0].close()  # bounded: CLOSE_SECONDS at most, and the answer isn't read


def _text(result: dict[str, Any]) -> tuple[str, str]:
    """The text of a tool's result, and a line (Aura's own words, said outside the frame and after any
    cut) for whatever wasn't text and was left out: an image, a resource."""
    content = result.get("content")
    parts = [str(item.get("text", "")) for item in content or [] if isinstance(item, dict) and item.get("type") == "text"]
    other = len(content) - len(parts) if isinstance(content, list) else 0
    text = "\n".join(parts).strip() or "(nothing)"
    if result.get("isError"):
        text = "The server reported an error: " + text
    if not other:
        return text, ""
    return text, "\n[1 part that isn't text was left out]" if other == 1 else f"\n[{other} parts that aren't text were left out]"
