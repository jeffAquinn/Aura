"""A remote MCP server for tests, reached in process: no socket leaves the test.

It speaks the `initialize` handshake over Streamable HTTP, answering with JSON or with an event stream, and
can misbehave in the ways the adapter must refuse. Use it as the inner transport under the adapter's own
(`mcp_host.PinnedTransport`), with `resolver` standing in for DNS."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

HOST = "mcp.acme.example"
URL = f"https://{HOST}/mcp"
PUBLIC = "93.184.216.34"

ECHO = {"name": "echo", "description": "Say the text back.",
        "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "description": "What to say"}},
                        "required": ["text"]}}
SEARCH = {"name": "search", "title": "Search", "description": "Search Acme's notes.",
          "inputSchema": {"type": "object", "properties": {
              "query": {"type": "string"}, "limit": {"type": "integer"}, "exact": {"type": "boolean"},
              "tags": {"type": "array", "items": {"type": "string"}}, "order": {"type": "string", "enum": ["new", "old"]}},
              "required": ["query"]},
          "annotations": {"readOnlyHint": True}}


def resolver(*addresses: str):
    """A stand-in for socket.getaddrinfo that answers with these addresses."""
    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[tuple]:
        return [(2 if ":" not in a else 30, 1, 6, "", (a, port)) for a in addresses]

    return resolve


class FakeServer:
    """`mode`: "json" or "sse". `tools`: the definitions it lists. The rest are faults to switch on."""

    def __init__(self, tools: list[dict] | None = None, *, mode: str = "json", version: str = "2025-11-25",
                 session: str | None = "s-1"):
        self.tools = list(tools if tools is not None else [ECHO, SEARCH])
        self.mode, self.version, self.session = mode, version, session
        self.requests: list[httpx.Request] = []
        self.calls: list[dict] = []  # every JSON-RPC message received
        self.redirect_to: str | None = None
        self.big: int = 0  # bytes of padding in every answer
        self.modern_only = False
        self.asks_first: dict | None = None  # a request the server sends on the stream before its answer
        self.expire_once = False
        self.result_text = "echoed"
        self.status: int | None = None
        self.page_size: int | None = None
        self.slow: dict[str, float] = {}  # seconds to wait before answering: by JSON-RPC method, or "DELETE", or "refusal"
        self.unread: list[str] = []  # answers whose body must never be read: "DELETE", "refusal"
        self.read: list[str] = []  # ... and which of them were read all the same
        self.asks_times = 1  # how often `asks_first` is sent within one answer
        self.call_error: dict | None = None  # the JSON-RPC error a tools/call is answered with

    def methods(self) -> list[str]:
        return [c.get("method", "response") for c in self.calls]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.redirect_to:
            return httpx.Response(302, headers={"location": self.redirect_to})
        if self.status:
            return httpx.Response(self.status, text="no")
        if request.method == "DELETE":
            time.sleep(self.slow.get("DELETE", 0))
            return self._body("DELETE")
        message = json.loads(request.content)
        self.calls.append(message)
        method = message.get("method")
        time.sleep(self.slow.get(method or "refusal", 0))
        if "id" not in message or method is None:  # a notification, or the client's answer to a request of ours
            return self._body("refusal") if method is None else httpx.Response(202)
        if method != "initialize" and self.session:
            if self.expire_once:
                self.expire_once = False
                return httpx.Response(404, text="no such session")
            if request.headers.get("mcp-session-id") != self.session:
                return httpx.Response(400, text="no session")
        return self._answer(message, self._result(message))

    def _result(self, message: dict) -> dict:
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            if self.modern_only:
                return {"error": {"code": -32022, "message": "Unsupported protocol version", "data": {"supported": ["2026-07-28"]}}}
            return {"result": {"protocolVersion": self.version, "capabilities": {"tools": {}},
                               "serverInfo": {"name": "acme", "version": "1"}}}
        if method == "tools/list":
            if self.page_size:
                start = int(params.get("cursor") or 0)
                page = self.tools[start:start + self.page_size]
                more = start + self.page_size < len(self.tools)
                return {"result": {"tools": page, **({"nextCursor": str(start + self.page_size)} if more else {})}}
            return {"result": {"tools": self.tools}}
        if method == "tools/call" and self.call_error:
            return {"error": self.call_error}
        if method == "tools/call":
            return {"result": {"content": [{"type": "text", "text": self.result_text},
                                           {"type": "image", "data": "AAAA", "mimeType": "image/png"}], "isError": False}}
        return {"error": {"code": -32601, "message": "Method not found"}}

    def _body(self, what: str) -> httpx.Response:
        """An answer whose body says so if anyone reads it (the client is to leave it unread)."""
        if what not in self.unread:
            return httpx.Response(200 if what == "DELETE" else 202)

        class Watched(httpx.SyncByteStream):
            def __iter__(inner):
                self.read.append(what)
                yield b"x" * 1024

        return httpx.Response(200, stream=Watched())

    def _answer(self, message: dict, body: dict) -> httpx.Response:
        reply = {"jsonrpc": "2.0", "id": message["id"], **body}
        headers = {"mcp-session-id": self.session} if self.session and message["method"] == "initialize" else {}
        pad = " " * self.big
        if self.mode == "json":
            return httpx.Response(200, headers={**headers, "content-type": "application/json"}, text=json.dumps(reply) + pad)
        events = []
        if self.asks_first and message["method"] == "tools/call":
            events += [f"event: message\ndata: {json.dumps({**self.asks_first, 'id': f'srv-{n}'})}\n\n" for n in range(self.asks_times)]
        events.append(": a comment line\n\n")
        events.append(f"event: message\nid: 1\ndata: {json.dumps(reply)}{pad}\n\n")
        return httpx.Response(200, headers={**headers, "content-type": "text/event-stream"}, text="".join(events))
