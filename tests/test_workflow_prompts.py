"""Every agent's instructions come from WORKFLOW_STAGES (workflow-loop plan, W2).

A drift test: change a stage's name or gate in neo_agents.py and every prompt below changes with it,
because each is generated from the same definition. A hand-written copy would fail here.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from aura.hol_agent import HolAgent
from aura.neo_agents import (
    CHATVIEW_LEAD,
    CREW,
    HOL_DIVER_LEAD,
    WORKFLOW_STAGES,
    NeoOrchestration,
    crew_agents,
    crew_slug,
    hol_workflow_markdown,
    stage_names,
)
from aura.persona import TRINITY_GUIDANCE
from aura.trinity_agent import TrinityAgent

HOL_DOC = Path(__file__).resolve().parents[1] / "docs" / "HOL_WORKFLOW.md"


def _neo_prompt(engine: str, skill_status: dict | None = None) -> str:
    neo = NeoOrchestration()
    neo.skill_status = skill_status or {}
    session = SimpleNamespace(transcript=[], chatview=[], belief="low", prompt="Approved session.", engine=engine, neo=neo,
                              blueprint=None)  # Choice 1: no blueprint (2026-12-03)
    return HolAgent._turn_prompt(HolAgent, session, "Start.")  # type: ignore[arg-type]


def _trinity_prompt() -> str:
    session = SimpleNamespace(pending=[], transcript=[], chatview=[], root=Path("/tmp/session"))
    me = SimpleNamespace(hol_agent=SimpleNamespace(progress=lambda session: "No workflow is open yet."))
    return TrinityAgent._prompt(me, session, "Plan it.", "Codex")  # type: ignore[arg-type]


def _has_the_whole_loop(text: str) -> None:
    for stage in WORKFLOW_STAGES:
        assert stage.name in text, f"stage {stage.name!r} is missing"
        assert stage.gate in text, f"the gate of {stage.name!r} is missing or reworded by hand"


@pytest.mark.parametrize("prompt", [
    pytest.param(lambda: _neo_prompt("claude"), id="neo-on-claude-code"),
    pytest.param(lambda: _neo_prompt("codex"), id="neo-on-codex"),
    pytest.param(lambda: TRINITY_GUIDANCE, id="trinity-guidance"),
    pytest.param(_trinity_prompt, id="trinity-chatview-prompt"),
])
def test_lead_prompts_carry_every_stage_and_its_gate(prompt):
    _has_the_whole_loop(prompt())


def test_the_leads_are_told_which_stages_they_lead():
    for text, lead in ((_neo_prompt("claude"), HOL_DIVER_LEAD), (TRINITY_GUIDANCE, CHATVIEW_LEAD)):
        assert f"Your stages: {', '.join(stage_names(lead))}." in text


def test_the_old_hand_written_phase_list_is_gone():
    assert "orient/diagnose, specify, human gate" not in _neo_prompt("codex")


def test_each_crew_member_knows_its_own_stages_and_their_gates():
    agents = crew_agents()
    for role in CREW:
        prompt = agents[crew_slug(role.name)]["prompt"]
        mine = [stage for stage in WORKFLOW_STAGES if role.name in stage.crew]
        assert mine, f"{role.name} has no stage"
        for stage in mine:
            assert stage.name in prompt and stage.gate in prompt


def test_the_codex_roster_and_the_crew_brief_name_each_roles_stages():
    codex, claude = _neo_prompt("codex"), _neo_prompt("claude")
    for role in CREW:
        stages = ", ".join(stage_names(role.name))
        assert f"stages={stages}" in codex
        assert f"({role.name}): {role.domain}; stages: {stages}" in claude


def test_the_hol_workflow_table_is_generated_from_the_code():
    text = HOL_DOC.read_text(encoding="utf-8")
    start = text.index("-->\n", text.index("<!-- hol-workflow:start")) + len("-->\n")
    end = text.index("<!-- hol-workflow:end -->")
    assert text[start:end] == hol_workflow_markdown(), (
        "docs/HOL_WORKFLOW.md is out of date: paste aura.neo_agents.hol_workflow_markdown() between its markers.")


def test_the_roster_names_only_skills_the_workshop_has_loaded():
    """W8a: new skills wait in the Skills Inbox, so no prompt may point an agent at one before the
    user approves it."""
    status = {"Agent Smith": [{"skill": "diff_scope_review", "status": "loaded"},
                              {"skill": "security_controls", "status": "missing"}]}
    smith = next(line for line in _neo_prompt("claude_code", status).splitlines() if line.startswith("- Agent Smith:"))
    assert "skills=diff_scope_review;" in smith and "security_controls" not in smith
