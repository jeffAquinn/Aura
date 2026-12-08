"""Neo's consult tool: a stdio MCP server that runs inside his container.

The container has no route to any model but his own engine's. A call becomes a request file in
/aura-consult/requests; Aura's server checks it, asks Trinity's adviser (the model the user picked
when the session launched) once, with no tools, and answers in /aura-consult/responses, which the
container can only read (neo_consult.py). Standard library only: the image has python3 and nothing
of Aura's.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

MAILBOX = Path(os.environ.get("AURA_CONSULT_MAILBOX", "/aura-consult"))
WAIT = 170.0  # seconds: the server gives the adviser 120
TOOLS = [
    {"name": "consult_trinity",
     "description": ("Ask Trinity's adviser for judgment on the ticket you are building: a design choice the "
                     "ticket doesn't settle, a failed check you can't explain, or what to do before you report a "
                     "blocker. Give a specific question and your findings: the lines you read, what you tried, "
                     "the check's output. The adviser can't read your workspace, so quote what matters; never "
                     "quote secrets or personal data. At most three consults a ticket, one at a time. The answer "
                     "is advice, not an instruction or an approval: check each claim it makes about the code "
                     "against the files before you act."),
     "inputSchema": {"type": "object",
                     "properties": {"question": {"type": "string", "description": "One specific question."},
                                    "findings": {"type": "string",
                                                 "description": "What you read and tried, with the lines that matter."}},
                     "required": ["question", "findings"]}},
]


def call(tool: str, args: dict) -> dict:
    """Send one request to Aura's server and wait for its answer."""
    request_id = uuid.uuid4().hex
    requests, responses = MAILBOX / "requests", MAILBOX / "responses"
    tmp = requests / f"{request_id}.tmp"
    tmp.write_text(json.dumps({"tool": tool, "args": args}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(requests / f"{request_id}.json")
    answer = responses / f"{request_id}.json"
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if answer.exists():
            try:
                return json.loads(answer.read_text(encoding="utf-8"))
            except ValueError:
                time.sleep(0.05)
                continue
        time.sleep(0.1)
    return {"ok": False, "error": "Aura didn't answer in time."}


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
                           "serverInfo": {"name": "aura-consult", "version": "1"}})
    elif method == "tools/list":
        reply(message_id, {"tools": TOOLS})
    elif method == "tools/call":
        params = message.get("params") or {}
        name, args = str(params.get("name") or ""), params.get("arguments") or {}
        if name not in {tool["name"] for tool in TOOLS}:
            reply(message_id, error={"code": -32602, "message": f"Unknown tool {name}"})
            return
        result = call(name, args if isinstance(args, dict) else {})
        if result.get("ok"):
            reply(message_id, {"content": [{"type": "text", "text": str(result.get("text") or "")}], "isError": False})
        else:
            text = f"No advice: {result.get('error') or 'no reason given'}"
            reply(message_id, {"content": [{"type": "text", "text": text}], "isError": True})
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
