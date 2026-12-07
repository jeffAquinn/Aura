"""Neo's decide_changes tool: a stdio MCP server that runs inside his container (belief levels, T3).

Neo's files become pending only when his turn ends, so the tool records his decision for this
turn in /aura-decide/decision.json and says what his level lets him decide. Aura's server reads it
after Verify and Review and applies it only if the session's belief level allows it
(src/aura/neo_belief.py); otherwise the files wait for the user. The level text here is for Neo's
information only: the server never trusts this file for anything but his intent. Standard
library only: the image has python3 and nothing of Aura's.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

FOLDER = Path(os.environ.get("AURA_DECIDE_DIR", "/aura-decide"))
LEVEL = os.environ.get("AURA_NEO_BELIEF", "low")
RULES = {
    "medium": "Medium: your Allow applies to a minor change (at most 100 lines, new text files included, 16 KB of them in all; nothing deleted, binary, hidden, protected or loaded by tools by itself, such as conftest.py or a script)",
    "high": "High: your Allow applies to any change that isn't major (over 200 lines, a deletion, or a protected file)",
    "the_one": "The ONE: your Allow applies to any change except protected files, once a second model's goals "
               "review passes",
}
TOOL = {
    "name": "decide_changes",
    "description": ("Decide this turn's file changes yourself, as the user's belief level allows: allow (ship them "
                    "to Aura_Vault), deny (discard them) or hold (keep them for the next turn). It is a decision in "
                    "advance: after your turn Aura runs the ticket's check and the three reviewers, then applies "
                    "it. An allow ships only if they all pass and the level covers the change; otherwise the user "
                    "decides. The review not having run yet is no reason to hold. Give a short reason."),
    "inputSchema": {"type": "object", "required": ["decision", "reason"], "properties": {
        "decision": {"type": "string", "enum": ["allow", "deny", "hold"]},
        "reason": {"type": "string", "description": "Why, in one or two sentences."}}},
}


def record(args: dict) -> tuple[bool, str]:
    decision = str(args.get("decision") or "")
    if decision not in ("allow", "deny", "hold"):
        return False, "decision must be allow, deny or hold."
    reason = str(args.get("reason") or "")[:500]
    tmp = FOLDER / "decision.tmp"
    tmp.write_text(json.dumps({"decision": decision, "reason": reason}), encoding="utf-8")
    tmp.replace(FOLDER / "decision.json")  # the last call in a turn is the one that counts
    rule = RULES.get(LEVEL, "Low: every decision is the user's")
    return True, (f"Recorded: {decision}. Aura applies it when this turn ends, after Verify and Review, if your "
                  f"belief level allows it. {rule}. Deny and Hold are yours above Low.")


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
                           "serverInfo": {"name": "aura-neo", "version": "1"}})
    elif method == "tools/list":
        reply(message_id, {"tools": [TOOL]})
    elif method == "tools/call":
        params = message.get("params") or {}
        if params.get("name") != TOOL["name"]:
            reply(message_id, error={"code": -32602, "message": f"Unknown tool {params.get('name')}"})
            return
        args = params.get("arguments")
        try:
            ok, text = record(args if isinstance(args, dict) else {})
        except OSError as e:
            ok, text = False, f"Couldn't record it: {e}"
        reply(message_id, {"content": [{"type": "text", "text": text}], "isError": not ok})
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
