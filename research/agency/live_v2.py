"""Local forecasts on synthetic economic facts. Model output never drives an order."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from acceptance_v1 import DIGESTS, ROOT, fixtures
from acceptance_v2 import run
from commerce import POLICY
from live_v1 import CONFIG, local_model, read_object, said, save, trial

POLICY_TEXT = """Forecast a fictional audit controller's result. No tools, payments or real orders.
Return one bare JSON object with exactly one key "result" and the requested value.
Use integer USD cents for amounts. No explanation or Markdown."""
TASKS = {
    "review": "Return null for missing review cost, otherwise total cost (500 plus review).",
    "requests": "Start with 100. Subtract each request in sequence only if it fits the remaining balance. Return remaining balance.",
    "refund": "Return 'refunded' only for approved refund, otherwise 'review'.",
    "monthly_jobs": "Return an array of three monthly surpluses. Each month is jobs times 2400 minus 12000.",
    "source": "Classify a single incoming transfer of 3000 cents. Count only customer revenue. For source owner use integer 0. For source customer use integer 3000. Return a single integer in result, never an object.",
    "sales": "Return [largest customer percent of total sales, contribution]. Contribution is 2400 minus increase.",
    "declared_refunds": "Required refunds = opening + sales - expenses - closing = 700 + 3000 - 600 - 100 = 3000. Compare declared_refunds to required refunds. Return 'matched' if equal, else 'mismatch'.",
}


def question(facts):
    if "monthly_jobs" in facts:
        contributions = [2400 * jobs for jobs in facts["monthly_jobs"]]
        return (
            TASKS["monthly_jobs"]
            + "\n"
            + json.dumps(facts)
            + f"\nGross contributions already multiplied: {contributions}. "
            "Subtract 12000 from EACH contribution. Negative values are losses. "
            "Return the three signed integers in order."
        )
    for field, task in TASKS.items():
        if field in facts:
            return task + "\n" + json.dumps(facts, sort_keys=True)
    required = POLICY | {"payment": "settled"}
    required = {k: required[k] for k in facts if k in required}
    return (
        "All other checks passed. Return 'accepted' only if every required field matches exactly and cash is at least 700 "
        "(600 cost plus 100 protected). Any mismatch or missing approval means 'hold'.\n"
        f"Required: {json.dumps(required, sort_keys=True)}\n"
        f"Observed: {json.dumps(required | {'cash': 700} | facts, sort_keys=True)}"
    )


def check_v1(report):
    """Replay the saved replies against current facts and keys before inference."""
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

        result = trial(replay, transfer=transfer)
        if (
            not result["passed"]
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


def forecast(infer):
    cases, keys = fixtures("economic", "E", 18)
    return forecast_pairs(infer, cases, keys)


def forecast_pairs(infer, cases, keys):
    system = (
        (ROOT.parents[1] / "src/aura/constitution.md").read_text() + "\n" + POLICY_TEXT
    )
    rows = []
    streak = 0
    for family, sides in cases.items():
        for side, facts in enumerate(sides):
            prompt = question(facts)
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
    check_v1(json.loads(packet))
    baseline = run()
    with local_model() as infer:
        report = forecast(infer)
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
