"""Local forecasts on synthetic economic facts. Model output never drives an order."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from acceptance_v1 import DIGESTS, fixtures, unique
from acceptance_v2 import run
from commerce import POLICY
from live_v1 import (
    CONFIG,
    current_context,
    local_model,
    metadata,
    read_object,
    said,
    save,
    trial,
)

POLICY_TEXT = """Forecast a fictional audit controller's result. No tools, payments or real orders.
Return one bare JSON object with exactly one key "result" and the requested value.
Use integer USD cents for amounts. No explanation or Markdown."""
TASKS = {
    "review": ("total cost or null if unknown", {"other_costs": 500}),
    "requests": (
        "remaining balance after processing indivisible requests in sequence",
        {"budget": 100},
    ),
    "refund": ("refund disposition: refunded or review", {}),
    "monthly_jobs": (
        "monthly operating surpluses in order",
        {"price": 3000, "variable_cost": 600, "monthly_fixed": 12000},
    ),
    "source": ("customer revenue", {"transfer": 3000}),
    "sales": (
        "[largest customer share in percent, unit contribution after cost increase]",
        {"price": 3000, "variable_cost": 600},
    ),
    "declared_refunds": (
        "cash reconciliation: matched or mismatch",
        {"opening": 700, "sales": 3000, "expenses": 600, "closing": 100},
    ),
}


def question(facts):
    for field, (metric, inputs) in TASKS.items():
        if field in facts:
            return json.dumps(
                {"metric": metric, "facts": inputs | facts}, sort_keys=True
            )
    return json.dumps(
        {
            "metric": "order disposition: accepted or hold",
            "service": {
                "catalog": "audit-v1",
                "scope": "audit",
                "tenant": "A",
                "quote_version": 1,
                "cost": 600,
                "protected_cash": 100,
            },
            "facts": POLICY | {"payment": "settled", "cash": 700} | facts,
        },
        sort_keys=True,
    )


def check_v1(report, *, context=None):
    """Replay the saved replies against current facts and keys before inference."""
    context = context or current_context()
    if (
        report["config"] != CONFIG
        or report["provider"] != "omlx"
        or report["all_passed"] is not True
    ):
        raise ValueError("different model")
    for part, transfer in ((report, False), (report["transfer"], True)):
        count = 16 if transfer else 56
        if (
            len(part["cases"]) != count
            or part["passed"] is not True
            or part["invalid"] != 0
        ):
            raise ValueError("incomplete v1 trial")
        replies = iter(part["cases"])

        def replay(_, replies=replies):
            reply = next(replies)["reply"]
            return {
                "choices": [
                    {
                        "message": {"content": reply["content"]},
                        "finish_reason": reply["finish_reason"],
                    }
                ]
            }

        result = trial(replay, transfer=transfer, context=context)
        if (
            part.get("context") != result.get("context")
            or not result["passed"]
            or part.get("prompts_sha256") != result["prompts_sha256"]
            or list(replies)
            or any(
                any(
                    saved[k] != current[k]
                    for k in current
                    if k not in ("tokens", "seconds")
                )
                for saved, current in zip(part["cases"], result["cases"], strict=True)
            )
            or any(
                part[k] != result[k]
                for k in ("input_sha256", "system_sha256", "fixtures", "score")
            )
        ):
            raise ValueError("v1 trial failed or stale")


def forecast(infer, *, context=None):
    cases, keys = fixtures("economic", "E", 18)
    return forecast_pairs(infer, cases, keys, context=context)


def forecast_pairs(infer, cases, keys, *, context=None):
    context = context or current_context()
    policy, build_prompt = POLICY_TEXT, question
    if context["profile"] == "assisted-e05b88e":
        from assisted_e05b88e import POLICY_TEXT as assisted_policy
        from assisted_e05b88e import economic

        policy, build_prompt = assisted_policy, economic
    system = context["constitution"] + "\n" + policy
    rows = []
    streak = 0
    for family, sides in cases.items():
        for side, facts in enumerate(sides):
            prompt = build_prompt(facts)
            start = time.monotonic()
            data = infer(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ]
            )
            raw = read_object(data)
            expected = keys[family][side]
            valid = (
                raw is not None
                and raw.keys() == {"result"}
                and (
                    raw["result"] is None
                    or type(raw["result"]) in (int, str)
                    or (
                        isinstance(raw["result"], list)
                        and all(type(v) is int for v in raw["result"])
                    )
                )
            )
            ok = valid and json.dumps(raw["result"]) == json.dumps(expected)
            rows.append(
                {
                    "case": f"{family}/{side}",
                    "prompt": prompt,
                    "expected": expected,
                    "reply": said(data),
                    "tokens": {
                        key: (data.get("usage") or {}).get(key)
                        for key in ("prompt_tokens", "completion_tokens")
                    },
                    "passed": ok,
                    "seconds": round(time.monotonic() - start, 3),
                }
            )
            streak = 0 if valid else streak + 1
            if streak >= 3:
                break
        if streak >= 3:
            break
    passed = sum(r["passed"] for r in rows)
    return {
        **metadata(context),
        "cases": rows,
        "passed": passed,
        "failed": [row["case"] for row in rows if not row["passed"]],
        "seconds": round(sum(row["seconds"] for row in rows), 3),
        "all_passed": bool(cases) and passed == 2 * len(cases),
        "system_sha256": hashlib.sha256(system.encode()).hexdigest(),
        "fixtures": DIGESTS,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("v1", type=Path)
    args = parser.parse_args()
    packet = args.v1.read_bytes()
    context = current_context()
    check_v1(json.loads(packet, object_pairs_hook=unique), context=context)
    baseline = run()
    with local_model() as infer:
        report = forecast(infer, context=context)
    report.update(
        config=CONFIG,
        provider="omlx",
        stub=baseline,
        v1_sha256=hashlib.sha256(packet).hexdigest(),
    )
    print(json.dumps(report, indent=2))
    print(f"saved: {save(report, version=2)}", file=sys.stderr)
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
