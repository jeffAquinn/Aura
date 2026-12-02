"""The development loop every agent follows (workflow-loop plan, W1)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

import aura.neo_agents as neo
from aura.neo_agents import (
    REVIEW_CHAIN,
    ROLE_BY_NAME,
    STAGE_BY_KEY,
    TEAM_SKILLS,
    USER,
    WORKFLOW_STAGES,
    workflow_markdown,
)

DOC = Path(__file__).resolve().parents[1] / "docs" / "workflow-loop.md"


def test_the_loop_runs_intake_to_learn_in_order():
    assert [stage.key for stage in WORKFLOW_STAGES] == [
        "intake", "explore", "plan", "check_first", "implement", "verify", "review", "ship", "learn"]
    assert [stage.number for stage in WORKFLOW_STAGES] == list(range(9))
    assert [stage.key for stage in WORKFLOW_STAGES if stage.per_slice] == ["check_first", "implement", "verify",
                                                                           "review"]


def test_who_leads_what_matches_the_team():
    assert STAGE_BY_KEY["intake"].lead == STAGE_BY_KEY["plan"].lead == STAGE_BY_KEY["review"].lead == "Trinity"
    assert {STAGE_BY_KEY[key].lead for key in ("explore", "check_first", "implement", "verify")} == {"Neo"}
    assert STAGE_BY_KEY["ship"].lead == USER  # a human checkpoint before anything lands
    assert STAGE_BY_KEY["review"].crew == REVIEW_CHAIN
    assert [stage.key for stage in WORKFLOW_STAGES if stage.edits] == ["check_first", "implement"]
    everyone = {name for stage in WORKFLOW_STAGES for name in (stage.lead, *stage.crew)}
    assert set(ROLE_BY_NAME) <= everyone  # no idle role
    assert {skill for stage in WORKFLOW_STAGES for skill in stage.skills} <= TEAM_SKILLS


@pytest.mark.parametrize(("change", "message"), [
    (lambda stages: stages[:4] + stages[5:], "numbered"),
    (lambda stages: (dataclasses.replace(stages[0], lead="Agent Smith", edits=True), *stages[1:]), "Only stages Neo"),
    (lambda stages: (dataclasses.replace(stages[0], skills=("rm_rf",)), *stages[1:]), "skill outside"),
    (lambda stages: (*stages[:6], dataclasses.replace(stages[6], crew=("Agent Smith",)), *stages[7:]), "chain|needs a stage"),
])
def test_a_drifting_loop_fails_closed(monkeypatch, change, message):
    stages = change(WORKFLOW_STAGES)
    monkeypatch.setattr(neo, "WORKFLOW_STAGES", stages)
    monkeypatch.setattr(neo, "STAGE_BY_KEY", {stage.key: stage for stage in stages})
    with pytest.raises(RuntimeError, match=message):
        neo._validate_workflow()


def test_the_doc_table_is_generated_from_the_code():
    text = DOC.read_text(encoding="utf-8")
    start = text.index("-->\n", text.index("<!-- workflow:start")) + len("-->\n")
    end = text.index("<!-- workflow:end -->")
    assert text[start:end] == workflow_markdown(), (
        "docs/workflow-loop.md is out of date: paste aura.neo_agents.workflow_markdown() between its markers.")
