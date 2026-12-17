import shutil
from pathlib import Path

from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage

from aura.capabilities import select, skill_capability
from aura.chat_skills import command
from aura.skills import content_hash
from aura.tools.sandbox import RunResult


def test_command_only_at_start():
    assert command("/resolve-why check this") == ("skill_resolve_why", "check this")
    assert command("/docs/spec.md") is None
    assert command("help /resolve_why") is None
    assert command("") is None


def test_multiple_intents_and_new_manifest():
    rows = [
        skill_capability("resolve_contradictions", {}),
        skill_capability("diagnosing_bugs", {}),
        skill_capability(
            "new_tool", {"purpose": "Calculate monthly inventory turnover"}
        ),
    ]
    names = [row.name for row in rows]
    assert select(
        names, "Debug the crash caused by conflicting instructions", rows
    ) == set(names[:2])
    assert select(names, "Find inventory turnover", rows) == {"skill_new_tool"}
    assert not select(names, "Good morning", rows)
    assert select(names, "Explain this bug", rows) == {"skill_diagnosing_bugs"}
    assert not select(names[1:], "Find contradictions", rows)


def install(aura, name):
    source = Path(__file__).resolve().parents[1] / "skills" / name
    path = aura.toolbox.skills.dir / name
    shutil.copytree(source, path, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    aura.toolbox.skills.approve(name, content_hash(path), "1.0.0", "aura-deps:test", exact=True)


def test_direct_skill_runs_through_agent_and_rechecks_availability(
    settings, monkeypatch
):
    aura, model = make_aura(settings, AIMessage("Read it"))
    install(aura, "pdf_text")
    runs = []

    def sandbox(code, **kwargs):
        runs.append(code)
        return RunResult("sample", "", 0, False, 0.1, "test")

    monkeypatch.setattr(aura.toolbox.skills.sandbox, "run", sandbox)
    assert aura.chat("/pdf_text reports/a.pdf") == "Read it"
    assert len(runs) == 1 and "reports/a.pdf" in runs[0]
    assert "explicitly selected skill_pdf_text" in model.agent_calls()[0][0].text
    aura.toolbox.skills.set_enabled("pdf_text", False)
    assert "unavailable" in aura.chat("/pdf_text reports/a.pdf")
    assert len(runs) == 1


def test_slash_pins_one_skill_then_restores_automatic_choice(settings):
    aura, _ = make_aura(
        settings,
        tool_turn(call("skill_pdf_text", path="report.pdf")),
        AIMessage("Need details"),
    )
    install(aura, "resolve_contradictions")
    install(aura, "pdf_text")
    aura.chat("/resolve_contradictions explain why pdf_text fails")
    assert "skill_resolve_contradictions" in aura._visible_tool_names
    assert "skill_pdf_text" not in aura._visible_tool_names
    assert "selected only" in aura._turn_gate("skill_pdf_text")
    aura.chat("Extract text from report.pdf")
    assert "skill_pdf_text" in aura._visible_tool_names
    assert aura._turn_gate("skill_pdf_text") is None


def test_automatic_model_routing_respects_skills_before_coding_handoff(
    settings, monkeypatch
):
    from test_server import AUTH, server

    args = {
        "target": "Keep every record private",
        "origin": "unknown",
        "evidence": "",
        "purpose": "",
    }
    turn = tool_turn(call("skill_resolve_contradictions", **args))
    client, aura, _ = server(
        settings,
        turn,
        AIMessage("Checked"),
        tool_turn(call("skill_resolve_contradictions", **args)),
        AIMessage("Checked"),
    )
    install(aura, "resolve_contradictions")
    runs = []

    def sandbox(code, **kwargs):
        runs.append(code)
        return RunResult("sample", "", 0, False, 0.1, "test")

    monkeypatch.setattr(aura.toolbox.skills.sandbox, "run", sandbox)
    for text in [
        "/resolve_contradictions check this code",
        "Identify obstructive code",
    ]:
        response = client.post("/v1/chat", headers=AUTH, json={"text": text})
        assert response.status_code == 200 and "Checked" in response.text
        assert "skill_resolve_contradictions" in aura._visible_tool_names
    assert len(runs) == 2
