import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from aura.intent import render, resolve

GOAL = "Read notes.md so that edits are traceable"


def fixture():
    return json.loads((Path(__file__).parent / "fixtures/intent/read.json").read_text())


def test_validated_view():
    result = fixture()
    manager = Mock()
    manager.run_json.return_value = result
    record = resolve(manager, GOAL, trace=result["Trace_ID"])
    assert manager.run_json.call_args.args[0] == "resolve_why"
    assert len(manager.run_json.call_args.args[1]) == 5
    assert all(
        s in render(record) for s in ("C1", "Read notes.md", "edits are traceable", result["Trace_ID"])
    )


@pytest.mark.parametrize(
    "mutation",
    [
        lambda r: r["Resolution_Matrix"].clear(),
        lambda r: r["Root_Intent_Map"][0].update(basis="confirmed"),
        lambda r: r["Nested_Whys"][0].update(serves=["alien"]),
        lambda r: r["Nested_Whys"][1].update(text="invented"),
        lambda r: r["Resolution_Matrix"][0].update(strength="preference"),
        lambda r: r.update(Trace_ID="foreign"),
        lambda r: r.update(revision=2),
        lambda r: r.update(approved=True),
    ],
)
def test_refuse_malformed(mutation):
    r = fixture()
    trace = r["Trace_ID"]
    mutation(r)
    manager = Mock()
    manager.run_json.return_value = r
    with pytest.raises(ValueError):
        resolve(manager, GOAL, trace=trace)
