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


def test_the_docs_describe_the_plan_card_the_chain_and_the_consult():
    """P14: the limits the text names are the code's."""
    from aura.goal_chain import MAX_CYCLES
    from aura.neo_consult import CONSULTS_PER_TICKET

    loop = " ".join(DOC.read_text(encoding="utf-8").split())
    workflow = (DOC.parent / "HOL_WORKFLOW.md").read_text(encoding="utf-8")
    assert "**The plan card.**" in loop and "**The chain.**" in loop and "**The consult.**" in loop
    assert (MAX_CYCLES, CONSULTS_PER_TICKET) == (4, 3) and "four cycles at most" in loop and "three times a ticket" in loop
    assert "**Chained cycles**" in workflow and "**Learn is drafted**" in workflow and "Not built yet" not in workflow


def test_r6_r7_stage_and_role_skills():
    """skills-audit-plan.md Step 3 (R6 + R7): the stage and role maps exactly; model_context_guard
    serves Aura's chat only, and Implement stays without a skill on purpose."""
    from aura.neo_agents import ROLE_BY_NAME, STAGE_BY_KEY, TEAM_SKILLS
    from aura.neo_blueprints import KINDS

    assert STAGE_BY_KEY["verify"].skills == ("vault_integrity", "diagnosing_bugs")
    assert STAGE_BY_KEY["implement"].skills == ()
    assert set(ROLE_BY_NAME["Agent Brown"].skills) == {"security_controls"}
    assert set(ROLE_BY_NAME["Agent Jones"].skills) == {"vault_integrity", "acceptance_check", "spec_review"}
    assert ROLE_BY_NAME["Agent Smith"].skills == ("diff_scope_review",)
    assert ROLE_BY_NAME["Tank"].skills == ("vault_integrity",)
    assert "model_context_guard" not in ROLE_BY_NAME["Morpheus"].skills
    named = [*(s for stage in STAGE_BY_KEY.values() for s in stage.skills),
             *(s for role in ROLE_BY_NAME.values() for s in role.skills), *(s for kind in KINDS for s in kind.skills)]
    assert "model_context_guard" not in named
    assert {"model_context_guard", "fullstack_implementer"} <= TEAM_SKILLS  # both still load from the registry


def test_r7_the_generated_crew_gives_brown_security_controls(tmp_path):
    from aura.neo_agents import crew_agents

    agents = crew_agents(tmp_path, {"security-controls", "spec-review", "acceptance-check", "vault-integrity"})
    assert agents["agent-brown"]["skills"] == ["security-controls"]
    assert "security-controls" not in agents["agent-smith"].get("skills", [])


def test_each_persona_file_lists_its_roles_skills():
    """The persona file joins the crew member's prompt, so its skills line must match ROLES."""
    import re as _re

    from aura.config import PROJECT_DIR
    from aura.neo_agents import ROLES, crew_slug

    for role in ROLES:
        path = PROJECT_DIR / "docs" / "neo-agents" / f"{crew_slug(role.name)}.md"
        line = next(line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("- Governed skills:"))
        assert _re.findall(r"`([a-z_]+)`", line) == list(role.skills), (role.name, line)


FILM = __import__("re").compile(r"\b(Neo|Morpheus|Tank|Apoc|Mouse|Switch|Dozer|Smith|Jones|Brown|The ONE|Oracle|Matrix)\b")


def test_the_generated_doc_tables_show_on_screen_names():
    """display-names.md: the docs show the table's names; the prompts built from the same stages keep the code labels."""
    for table in (workflow_markdown(), neo.hol_workflow_markdown()):
        assert not FILM.search(table), FILM.search(table)
        assert "| Create |" in table and "Adversary, Auditor, Boundary Keeper" in table
    assert "Agent Smith" in neo.workflow_brief("Agent Smith")  # what the models read is unchanged
