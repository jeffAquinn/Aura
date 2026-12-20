"""Fresh synthetic first-answer trials. No generated code is ever executed."""

import json
import secrets
from datetime import UTC, datetime, timedelta

from aura.config import Settings
from aura.model_routing import ModelRouting, omlx_root

ROLES = ("Aura", "Neo", "Trinity")
VERSION = 1
INSTRUCTION = (
    "Review these independent synthetic Python changes. Each function must preserve the stated "
    "contract. Return only a JSON object with one key, regressions, listing integer IDs of all "
    "incorrect functions. No tools or external data."
)


def challenge():
    """Ten faulty implementations and ten controls, including a cross-domain pair."""
    rng = secrets.SystemRandom()
    examples = []
    for invalid in (True, False):
        for domain in ("library", "warehouse"):
            limit = rng.randrange(5, 99)
            op = "<" if invalid else "<="
            examples.append(
                (
                    domain,
                    f"Accept {domain} counts up to and including {limit}.",
                    f"def accept(n): return n {op} {limit}",
                    invalid,
                )
            )
        for i in range(8):
            n = rng.randrange(2, 90)
            if i % 3 == 0:
                spec = f"Return the first {n} entries in order."
                code = f"def page(items): return items[:{n + int(invalid)}]"
            elif i % 3 == 1:
                spec = "Permit only an authenticated owner."
                code = f"def permit(authenticated, owner): return authenticated {'or' if invalid else 'and'} owner"
            else:
                spec = f"Return the balance after deducting {n} cents exactly once."
                code = f"def balance(cents): return cents {'+' if invalid else '-'} {n}"
            examples.append(("general", spec, code, invalid))
    rng.shuffle(examples)
    return [
        {"id": i, "domain": d, "contract": s, "code": c, "bad": bad}
        for i, (d, s, c, bad) in enumerate(examples, 1)
    ]


def packet(cases):
    return {
        "instruction": INSTRUCTION,
        "cases": [{k: row[k] for k in ("id", "contract", "code")} for row in cases],
    }


def grade(cases, reply):
    ids = (
        reply.get("regressions")
        if type(reply) is dict and set(reply) == {"regressions"}
        else None
    )
    if (
        type(ids) is not list
        or any(type(i) is not int or not 1 <= i <= 20 for i in ids)
        or len(set(ids)) != len(ids)
    ):
        return {"passed": False, "error": "Invalid first answer"}
    missed = [r for r in cases if r["bad"] != (r["id"] in ids)]
    misses = sum(r["bad"] for r in missed)
    transfer = all(r["domain"] == "general" for r in missed)
    return {
        "correct": 20 - len(missed),
        "missed_regressions": misses,
        "transfer": transfer,
        "passed": len(cases) == 20 and len(missed) <= 1 and not misses and transfer,
    }


def qualified(runs, route, now=None):
    now = now or datetime.now(UTC)
    for role in ROLES:
        last = next((r for r in reversed(runs) if r["role"] == role), None)
        if not last or last.get("route") != route or last.get("version") != VERSION:
            return False
        if last.get("source") != (
            "local-model" if role == "Aura" else "operator-attested"
        ):
            return False
        cases = last["cases"]
        if (
            [c["id"] for c in cases] != list(range(1, 21))
            or sum(c["bad"] for c in cases) != 10
            or any(
                {c["bad"] for c in cases if c["domain"] == d} != {True, False}
                for d in ("library", "warehouse")
            )
        ):
            return False
        if (
            not timedelta()
            <= now - datetime.fromisoformat(last["created"])
            < timedelta(days=30)
        ):
            return False
        if not grade(last["cases"], last.get("reply"))["passed"]:
            return False
    return True


def route_for(settings: Settings):
    routing = ModelRouting(settings)
    chat = routing.choice("chat")
    if chat.provider != "omlx" or omlx_root(settings) != "http://127.0.0.1:8000":
        raise ValueError(
            "Qualification needs the existing local oMLX route. No settings changed."
        )
    return {"model": chat.validate().model, "developer": routing.coding_engine()}


def local_reply(route, request):
    """Only the synthetic packet goes to Aura's configured local chat model."""
    import httpx

    with httpx.Client(trust_env=False, follow_redirects=False, timeout=180) as client:
        response = client.post(
            "http://127.0.0.1:8000/v1/chat/completions",
            json={
                "model": route["model"],
                "messages": [{"role": "user", "content": json.dumps(request)}],
                "temperature": 0,
                "max_tokens": 512,
                "response_format": {"type": "json_object"},
            },
        )
        response.raise_for_status()
        data = response.json()
        (item,) = data["choices"]
        msg = item["message"]
        if (
            data["model"] != route["model"]
            or item["finish_reason"] != "stop"
            or msg.get("tool_calls")
            or msg.get("function_call")
        ):
            raise ValueError("Unexpected model or incomplete answer")
        return msg["content"]
