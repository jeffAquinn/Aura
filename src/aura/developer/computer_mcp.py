"""Neo's computer-use tools: a stdio MCP server that runs inside the Developer container (HOL Phase 5).

It never touches the Mac itself. Each tool call becomes a request file in /aura-computer/requests;
Aura's server checks it against the user's Phase 5 grant and has Aura.app act, then answers in
/aura-computer/responses. The folder is mounted only while the user has approved Phase 5, so without
the grant these tools don't exist. Standard library only: the image has python3 and nothing of Aura's.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

MAILBOX = Path(os.environ.get("AURA_COMPUTER_MAILBOX", "/aura-computer"))
WAIT = 45.0  # seconds; the server gives Aura.app 30
APP = {"type": "string", "description": "The app's bundle identifier, one the user named for computer use (see list_windows)."}
POINT = {"type": "integer", "minimum": 0, "maximum": 10000}
TOOLS = [
    {"name": "list_windows", "description": "List the windows of the apps the user allowed, with their sizes.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "screenshot", "description": "A screenshot of one allowed app's windows only.",
     "inputSchema": {"type": "object", "properties": {"app": APP}, "required": ["app"]}},
    {"name": "click", "description": "Click at x,y in points, relative to the app's front window.",
     "inputSchema": {"type": "object", "properties": {"app": APP, "x": POINT, "y": POINT,
                                                      "button": {"enum": ["left", "right", "double"]}},
                     "required": ["app", "x", "y"]}},
    {"name": "type_text", "description": "Type text into the allowed app (it is brought to the front first).",
     "inputSchema": {"type": "object", "properties": {"app": APP, "text": {"type": "string", "maxLength": 2000}},
                     "required": ["app", "text"]}},
    {"name": "key", "description": "Press a key or shortcut in the allowed app, such as cmd+s, return or tab.",
     "inputSchema": {"type": "object", "properties": {"app": APP, "combo": {"type": "string"}},
                     "required": ["app", "combo"]}},
    {"name": "scroll", "description": "Scroll by dy lines (negative is up) at x,y in the app's front window.",
     "inputSchema": {"type": "object", "properties": {"app": APP, "x": POINT, "y": POINT,
                                                      "dy": {"type": "integer", "minimum": -50, "maximum": 50}},
                     "required": ["app", "x", "y", "dy"]}},
]


def call(tool: str, args: dict) -> dict:
    """Send one request to Aura's server and wait for its answer."""
    request_id = uuid.uuid4().hex
    requests, responses = MAILBOX / "requests", MAILBOX / "responses"
    tmp = requests / f"{request_id}.tmp"
    tmp.write_text(json.dumps({"tool": tool, "args": args}), encoding="utf-8")
    tmp.replace(requests / f"{request_id}.json")
    answer = responses / f"{request_id}.json"
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if answer.exists():
            try:
                result = json.loads(answer.read_text(encoding="utf-8"))
            except ValueError:
                time.sleep(0.05)
                continue
            return result  # responses is read-only here; the server clears it each run
        time.sleep(0.05)
    return {"ok": False, "error": "Aura didn't answer in time."}


def content(result: dict) -> tuple[list[dict], bool]:
    if not result.get("ok"):
        return [{"type": "text", "text": f"Refused or failed: {result.get('error') or 'no reason given'}"}], True
    parts: list[dict] = []
    if result.get("text"):
        parts.append({"type": "text", "text": str(result["text"])})
    if result.get("png"):
        parts.append({"type": "image", "data": str(result["png"]), "mimeType": "image/png"})
    return parts or [{"type": "text", "text": "ok"}], False


def reply(message_id, result=None, error=None) -> None:
    body = {"jsonrpc": "2.0", "id": message_id}
    body.update({"error": error} if error is not None else {"result": result})
    sys.stdout.write(json.dumps(body) + "\n")
    sys.stdout.flush()


def handle(message: dict) -> None:
    method, message_id = message.get("method"), message.get("id")
    if message_id is None:
        return  # a notification, such as notifications/initialized
    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion") or "2025-06-18"
        reply(message_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                           "serverInfo": {"name": "aura-computer", "version": "1"}})
    elif method == "tools/list":
        reply(message_id, {"tools": TOOLS})
    elif method == "tools/call":
        params = message.get("params") or {}
        name, args = str(params.get("name") or ""), params.get("arguments") or {}
        if name not in {tool["name"] for tool in TOOLS}:
            reply(message_id, error={"code": -32602, "message": f"Unknown tool {name}"})
            return
        parts, failed = content(call(name, args if isinstance(args, dict) else {}))
        reply(message_id, {"content": parts, "isError": failed})
    elif method == "ping":
        reply(message_id, {})
    else:
        reply(message_id, error={"code": -32601, "message": f"Unknown method {method}"})


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            handle(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
