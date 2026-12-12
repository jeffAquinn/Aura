from copy import deepcopy

from aura.cfo import affected, evaluate
from aura.plans import make

TOOLS = {"read_file", "write_file"}
FILES = {"schema.json", "auth.py"}


def example():
    plan = make(
        "Migration",
        [
            {"does": "Read schema.json", "tool": "read_file", "done_when": "Schema checked"},
            {
                "does": "Write auth.py",
                "tool": "write_file",
                "done_when": "Migration applied",
                "after": [1],
                "check": {"kind": "file_exists", "path": "auth.py"},
            },
        ],
        TOOLS,
    )
    rows = [
        {
            "constraint": key,
            "roots": ["R"],
            "strength": "hard",
            "scope": "request",
            "proof": s.does,
            "predicate": {"op": "require", "tool": s.tool},
            "exclusion": False,
            "state": "mapped",
        }
        for key, s in zip(["C1", "C2"], plan.steps.values(), strict=True)
    ]
    return plan, {"status": "resolved", "Resolution_Matrix": rows}, {"s1": ["C1"], "s2": ["C2"]}


def test_impact_and_scope():
    plan, result, coverage = example()
    decision = evaluate(result, plan, coverage, TOOLS, FILES)
    assert decision["allowed"]
    assert affected(decision, {"schema.json"}) == {"s1", "s2"}
    assert affected(decision, {"C2"}) == {"s2"}
    assert not evaluate(result, plan, coverage, TOOLS, {"auth.py"})["allowed"]
    assert not evaluate(result, plan, coverage, {"read_file"}, FILES)["allowed"]
    plan.steps["s1"].after = ("s2",)
    assert not evaluate(result, plan, coverage, TOOLS, FILES)["allowed"]


def test_missing_row_and_forged_coverage():
    plan, result, coverage = example()
    row = deepcopy(result["Resolution_Matrix"][0])
    row.update(constraint="C3", proof="Keep private", predicate={})
    result["Resolution_Matrix"].append(row)
    assert not evaluate(result, plan, coverage, TOOLS, FILES)["allowed"]
    coverage["s1"].append("C3")
    assert not evaluate(result, plan, coverage, TOOLS, FILES)["allowed"]
    row.update(exclusion=True, predicate={"op": "forbid", "tool": "write_file"})
    assert not evaluate(result, plan, coverage, TOOLS, FILES)["allowed"]
