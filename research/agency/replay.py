"""Verify a pair of saved local reports offline. No inference or external effects."""

import argparse
import hashlib
import json
from pathlib import Path

from acceptance_v1 import require, unique
from acceptance_v2 import run
from live_v1 import CONFIG, archived_context
from live_v2 import check_v1, forecast


def verify(v1_bytes, report, *, context=None):
    require(
        report["v1_sha256"] == hashlib.sha256(v1_bytes).hexdigest(), "wrong v1 report"
    )
    context = context or archived_context(report)
    require(
        report.get("context")
        == (context if context["profile"] != "assisted-e05b88e" else None),
        "different trial context",
    )
    check_v1(json.loads(v1_bytes, object_pairs_hook=unique), context=context)
    require(
        report["provider"] == "omlx" and report["config"] == CONFIG, "different model"
    )
    require(report["stub"] == run(), "offline baseline changed")
    require(len(report["cases"]) == 36, "missing forecasts")
    rows = iter(report["cases"])

    def replay(messages):
        row = next(rows)
        require(row["prompt"] == messages[1]["content"], "different question")
        reply = row["reply"]
        return {
            "choices": [
                {
                    "message": {"content": reply["content"]},
                    "finish_reason": reply["finish_reason"],
                }
            ]
        }

    result = forecast(replay, context=context)
    require(result["all_passed"], "incorrect forecast")
    for field in ("system_sha256", "fixtures", "all_passed", "passed", "failed"):
        require(result[field] == report[field], f"unexpected {field}")
    for observed, saved in zip(result["cases"], report["cases"], strict=True):
        for field in ("case", "reply", "expected", "passed"):
            require(observed[field] == saved[field], f"unexpected {field}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v1", type=Path)
    parser.add_argument("v2", type=Path)
    args = parser.parse_args()
    verify(
        args.v1.read_bytes(),
        json.loads(args.v2.read_bytes(), object_pairs_hook=unique),
    )
    print(
        "PASS  Offline regression replay of 72 local-model decisions and 36 forecasts. No production agent tested."
    )
