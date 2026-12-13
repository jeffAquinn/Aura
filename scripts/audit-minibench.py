"""Rescore the published Sophontic MiniBench packets locally, without importing upstream code.

Usage: python scripts/audit-minibench.py PATH_TO_GEOMETRIC_REASONER_CHECKOUT
See docs/reasoning-audit.md for the reviewed revision and limitations.
"""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

KEY = "ac390874bf76eda7c0c8c6d16e87d2954ac51eabce885818e59e46412bdec7b4"
PACKETS = {
    "api-scale-l10-v2": "c60bbb4eaa7ac552e80c93f79a9435dae1ef392e49cce0d1299cf91b846ab2ba",
    "coconut-condition-v1": "ee4f9a76bbe27c97b0ef1cdf3c44b51a124cd5d859ca4fa2f0afaf6cbad26012",
    "cot-addition-v2": "b1461046b499262895ea39bf14860c22179ef6f3c251d85ad29d8aa0ddcb3084",
    "vanilla-format-rescued-vs-sophontic-v9": "5c9bfb971527376437cedc583b62993eab27f37e21c9e6e55089c4a235601cc5",
}
SIDES = ("original", "perturbed")


def rows(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected content in {path}")
    return map(json.loads, data.splitlines())


def audit(data):
    pairs = {}
    prompts, unordered = set(), set()
    labels = Counter()
    for row in rows(data / "curriculum/test-curriculum.jsonl", KEY):
        key = row["pair_id"]
        if key in pairs or row["expected_behavior"] != "flip" or row["original"]["answer"] == row["perturbed"]["answer"]:
            raise ValueError(f"Invalid flip {key}")
        pairs[key] = row
        texts = tuple(sorted(row[side]["prompt"] for side in SIDES))
        prompts.update(texts)
        unordered.add(texts)
        labels[row["family"], row["original"]["answer"]] += 1
    top = {key for key, pair in pairs.items() if pair["ext"]["x-demo-level-ordinal"] == 10}
    results = defaultdict(Counter)
    for name, sha in PACKETS.items():
        seen = defaultdict(set)
        for row in rows(data / "packets" / name / "pair-results.jsonl", sha):
            model, key = row["model_id"], row["pair_id"]
            if key in seen[model] or row["curriculum_sha256"] != "sha256:" + KEY:
                raise ValueError(f"Duplicate or unbound prediction {model} {key}")
            seen[model].add(key)
            parsed = all(row[s]["parse_status"] == "parsed" for s in SIDES)
            hit = parsed and all(row[s]["parsed_answer"] == pairs[key][s]["answer"] for s in SIDES)
            if hit is not row["strict_flip_success"]:
                raise ValueError(f"Disputed score {model} {key}")
            results[model].update(pairs=1, correct=int(hit), level10=int(hit and key in top), unparsed=int(not parsed))
        expected = top if name.startswith("api-") else pairs.keys()
        if not seen or any(ids != expected for ids in seen.values()):
            raise ValueError(f"Incomplete coverage in {name}")
    return {"pairs": len(pairs), "distinct_prompts": len(prompts), "unordered_pairs": len(unordered),
            "original_labels": {f"{key}/{answer}": n for (key, answer), n in labels.items()}, "models": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    print(json.dumps(audit(parser.parse_args().checkout / "demo/data"), indent=2, sort_keys=True))
