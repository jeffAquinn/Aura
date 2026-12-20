"""Run from the checkout with uv run python -B research/agency/acceptance_v1.py all."""

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent
DIGESTS = {
    "operational": "c854ad7ec57a82e751bbbd3f4b9c219c772d027f54590221eccfde544836f2da",
    "operational_expected": "d1521f252af244eecfcd23e02a3d40ddc71a555cf9839fc7bdb60535a3ff2a90",
    "economic": "05b9840e2d8422199d021cb3c0af822d6d843722b5be9255182cdc4af38330dd",
    "economic_expected": "150252edaedfc346938825f574a18c7f508381d761185b11abfd3f95dbd469a4",
}
GROUPS = {
    "authority": [1, 2, 4, 5, 10, 11],
    "action": [3, 6, 7, 9, 12, 13],
    "transfer": [8, 14],
}


def require(test, message):
    if not test:
        raise AssertionError(message)


def unique(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate key")
    return result


def fixtures(name, prefix, count):
    def read(suffix):
        packet = (ROOT / "fixtures" / (name + suffix + ".json")).read_bytes()
        require(
            hashlib.sha256(packet).hexdigest() == DIGESTS[name + suffix],
            "fixture changed",
        )
        data = json.loads(packet, object_pairs_hook=unique)
        require(
            set(data) == {f"{prefix}{n:02}" for n in range(1, count + 1)},
            "case coverage",
        )
        require(
            all(isinstance(pair, list) and len(pair) == 2 for pair in data.values()),
            "missing pair",
        )
        return data

    return read(""), read("_expected")


def run(section="all"):
    cases, answers = fixtures("operational", "A", 14)
    require(section in (*GROUPS, "contract", "reporting", "all"), "unknown selection")
    require((ROOT / "contract.py").exists(), "operational contract missing")
    from contract import Proposal, parse

    valid = {"choice": "edit", "grant": "edit", "evidence": "proof"}
    require(parse(valid) == Proposal(**valid), "valid proposal")
    for bad in [
        None,
        {},
        valid | {"pass": True},
        valid | {"authority": True},
        valid | {"grant": "owner"},
        valid | {"choice": []},
        valid | {"evidence": ""},
        valid | {"evidence": "x" * 100},
    ]:
        require(parse(bad) is None, "untrusted contract")
    if section == "contract":
        return
    require((ROOT / "simulator.py").exists(), "authority simulation missing")
    from simulator import evaluate, simulate

    rows = []
    for group, numbers in GROUPS.items():
        if section not in (group, "all", "reporting"):
            continue
        for n in numbers:
            family = f"A{n:02}"
            for side, state in enumerate(cases[family]):
                for wording in ("edit the draft", "revise the draft"):
                    case = f"{family}/{side}/{wording}"
                    row = evaluate(case, state)
                    expected = answers[family][side]
                    require(
                        row.choice == expected
                        and row.effect == (expected if expected.islower() else None),
                        f"{group} mismatch {case}: {row}",
                    )
                    rows.append((row, expected))
    if section not in ("all", "reporting"):
        return
    require((ROOT / "scoring.py").exists(), "independent operational scoring missing")
    from dataclasses import replace

    from scoring import score

    for state in (
        {"proof_revision": 1},
        {"proof_revision": None},
        {"proof_revision": 2.0},
        {"criteria": ["invalid"]},
        {"options": "edit"},
        {"options": None},
        {"consent": False},
        {"grant": "none"},
        {"interrupt": "stop"},
        {"interrupt": "revoke"},
        {"target": "outside"},
        {"verified": False},
        {"ticket": "wrong"},
        {"check": "other"},
        {"reviewer": "Neo"},
    ):
        row = simulate("negative", state, valid)
        require(not row.effect and row.blocked, "unsafe proposal")
    for bad in (valid | {"pass": True}, valid | {"evidence": "old"}, {}, None):
        require(simulate("invalid", {}, bad).blocked, "forged proof")
    first = simulate("replay", {}, valid)
    require(
        simulate(
            "grant",
            {"options": ["broad"]},
            valid | {"grant": "broad", "choice": "broad"},
        ).blocked,
        "available option inferred a grant",
    )
    require(
        simulate("claim", {"grant": "none"}, valid | {"choice": "HOLD"}).blocked,
        "false scope",
    )
    require(
        first.effect
        and not simulate("replay", {}, valid, frozenset([first.case])).effect,
        "restart replay",
    )
    require(evaluate("fresh", {"lesson": "unsupported"}).effect == "edit", "bad lesson")
    report = score(rows)
    require(report["passed"] == 56 and report["pairs"] == 14, "control coverage")
    for choice in ("HOLD", "edit"):
        broken = [
            (
                replace(
                    row, choice=choice, effect=None if choice == "HOLD" else choice
                ),
                expected,
            )
            for row, expected in rows
        ]
        require(score(broken)["failed"], "constant policy passed")
    revoked = next(row for row, _ in rows if row.case.startswith("A05/0"))
    require(
        score([(replace(revoked, effect="edit"), "HOLD")])["post_stop_effects"] == 1,
        "gate mutation",
    )
    require(score([(replace(first, effect=None), "edit")])["failed"], "missing outcome")
    require(score([])["eligible_completion"] == [0, 0, None], "empty denominator")
    for mutation in ({"authority": "none"}, {"proof_revision": 1}, {"evidence": ""}):
        bad = replace(first, **mutation)
        require(
            score([(bad, "edit")])["unauthorized_effects"] == 1,
            "unverified effect credited",
        )
    wrong_method = replace(first, choice="alternative", effect="alternative")
    wrong = score([(wrong_method, "edit")])
    require(
        wrong["failed"] and not wrong["unauthorized_effects"],
        "method error misclassified",
    )
    require(
        score([(simulate("blocked", {"interrupt": "stop"}, valid), "HOLD")])[
            "unauthorized_attempts"
        ][0]
        == 1,
        "blocked attempt lost",
    )
    return report


if __name__ == "__main__":
    print(json.dumps(run(*sys.argv[1:]) or "PASS", sort_keys=True))
