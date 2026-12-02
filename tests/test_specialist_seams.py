from pathlib import Path

from aura.neo_agents import CHATVIEW_LEAD, HOL_DIVER_LEAD, ORACLE_LAYER, ROLE_BY_NAME, ROLES


LANES = ("backend", "frontend", "data", "integration", "platform", "security", "release")
SEAMS = ("neo_orchestration", "developer_boundary", "file_review", "hol_preflight", "chatview_projection")


def test_all_specialist_lanes_have_documented_existing_seams():
    root = Path(__file__).resolve().parents[1]
    text = (root / "docs/neo-team.md").read_text(encoding="utf-8")
    table = text.split("### Specialist lane-to-seam map", 1)[1].split("The table is descriptive", 1)[0]

    for lane in LANES:
        row = next(line for line in table.splitlines() if f"| {lane} |" in line)
        assert any(seam in row for seam in SEAMS)


def test_specialist_map_preserves_single_developer_boundary_and_descriptive_labels():
    root = Path(__file__).resolve().parents[1]
    text = (root / "docs/neo-team.md").read_text(encoding="utf-8")
    table = text.split("### Specialist lane-to-seam map", 1)[1].split("The table is descriptive", 1)[0]

    assert table.count("developer_boundary") == 6
    assert "additional runtimes" in table and "parallel execution." in table


def test_trinity_is_the_governed_chatview_worker_and_neo_is_the_hol_diver():
    trinity = ROLE_BY_NAME[CHATVIEW_LEAD]
    neo = ROLE_BY_NAME[HOL_DIVER_LEAD]

    assert len(ROLES) == 11
    # 2026-12-02 (neo-team-v2): Trinity plans, reviews and routes; Neo implements.
    assert trinity.phase == "specify" and neo.phase == "implement"
    assert {"wayfinder", "to_tickets", "diff_scope_review", "retro"} <= set(trinity.skills)
    assert trinity.handoff_to[0] == HOL_DIVER_LEAD
    assert trinity.control_surface == "chatview_projection"
    assert trinity.can_invoke_developer is False
    assert neo.can_invoke_developer is True
    assert ORACLE_LAYER == "Aura"

    from aura.neo_agents import NeoOrchestration
    state = NeoOrchestration().state()
    assert state["active_session_model"] == {
        "hol_diver": HOL_DIVER_LEAD,
        "chatview_lead": CHATVIEW_LEAD,
        "oracle_layer": ORACLE_LAYER,
        "developer_dispatch_lead": HOL_DIVER_LEAD,
        "single_runtime": True,
    }


def test_trinity_persona_matches_the_governed_worker_contract():
    root = Path(__file__).resolve().parents[1]
    text = (root / "docs/neo-agents/trinity.md").read_text(encoding="utf-8")

    assert "active ChatView agent" in text
    assert "Planner, Organizer, Reviewer and Reviser" in text
    assert "First mate of the Nebuchadnezzar" in text
    assert "to_tickets" in text and "Forward" in text
    assert "Developer" in text and "remains reachable only through Neo's governed HOL handoff" in text
    assert "descriptive persona only" not in text
