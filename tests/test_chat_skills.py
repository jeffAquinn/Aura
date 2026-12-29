import shutil
from pathlib import Path

from conftest import call, content_hash, make_aura, tool_turn
from langchain_core.messages import AIMessage

from aura.capabilities import select, skill_capability
from aura.chat_skills import command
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


def test_browsing_commands_show_the_skill_and_the_page_reader_together():
    """web_browsing only names the next read_page call, so a turn that shows one shows the other
    (code review, 2026-12-27: 'open github dot com' showed neither). Seeing read_page grants nothing:
    a new site still gets its approval card."""
    purpose = (Path(__file__).resolve().parents[1] / "skills" / "web_browsing" / "skill.toml").read_text()
    purpose = purpose.split('purpose = "', 1)[1].split('"\n', 1)[0]
    rows = [skill_capability("web_browsing", {"purpose": purpose}), skill_capability("pdf_text", {})]
    names = ["skill_web_browsing", "skill_pdf_text", "read_page", "read_file", "web_search"]
    both = {"skill_web_browsing", "read_page"}
    for said in ("open github dot com", "Open github.com", "visit example dot com", "go to docs.python.org slash 3",
                 "take me to https://example.com/pricing", "open http://example.com", "open www.example.com",
                 "open example.us", "open example.xyz", "open example  dot  tech", "open claude.ai",
                 "open the second link", "open link 2", "follow the last link", "click the 3rd link",
                 "go back", "Go back.", " go back", "go back please", "Go back, please.", "Aura, go back", "ok go back",
                 "read more", "scroll down", "keep reading please", "previous page", "next page", "read on",
                 "go to the top", "go back\n\n[I chose the first option]"):
        assert both <= select(names, said, rows), said
    for said in ("Good morning", "open notes.txt", "open Notes.app", "open report.pdf", "open the dot net project",
                 "let's go back to the plan we made", "read more of my notes file", "find the bug in this function",
                 "open the pod bay doors", "what is a dot product", "continue", "next", "more",
                 "explain why prices follow the link between supply and demand", "open a link to the past",
                 "find the typo on the page 3 of report.pdf"):
        assert "skill_web_browsing" not in select(names, said, rows), said
    # The pairing follows the skill: without it installed, these words don't bring the page reader in.
    assert "read_page" not in select(["read_page", "read_file", "web_search"], "go back", [])
    # And the skill follows the page reader: with read_page off or unavailable, the skill alone could only mislead.
    assert not select(["skill_web_browsing", "read_file"], "open github dot com", rows)
    # A browsing command among three other skills' requests is not lost to the cut at three.
    crowd = [*rows, skill_capability("diagnosing_bugs", {}), skill_capability("to_tickets", {}),
             skill_capability("release_notes", {})]
    said = "open github dot com, debug the crash, draft tickets and write the changelog"
    assert both <= select([*names, "skill_diagnosing_bugs", "skill_to_tickets", "skill_release_notes"], said, crowd)


def test_endings_that_name_a_file_are_never_read_as_a_site():
    from aura import capabilities, chat_skills

    assert set(capabilities._FILE_EXTENSIONS) <= chat_skills.NOT_A_SITE_ENDING


def test_a_slash_command_brings_its_partner_and_another_skills_partner_leaves_with_it(settings):
    aura, _ = make_aura(settings, AIMessage("Done"), AIMessage("Done"), AIMessage("Done"))
    install(aura, "web_browsing")
    install(aura, "unslop")
    assert "read_page" in {t.name for t in aura._tools}  # registered, so the test below means something
    aura.chat("/web_browsing open pricing")
    assert {"skill_web_browsing", "read_page"} <= aura._visible_tool_names
    aura.chat("/unslop Visit example.com to learn more about our offer")
    assert "skill_unslop" in aura._visible_tool_names
    assert "read_page" not in aura._visible_tool_names and "skill_web_browsing" not in aura._visible_tool_names
    aura.chat("/unslop Tidy the text on this page of the site")  # asked for in its own words: read_page's cues
    assert "read_page" in aura._visible_tool_names


def test_a_fallback_plans_read_page_step_keeps_its_gates(settings):
    """Aura's review of packet 14 (6.6): a plain-match plan for a browsing command gains a read_page step. It is a
    step like any other: refused out of its turn by the off-path gate, and still one of the calls R2 holds for a
    card once the conversation has read private data."""
    import dataclasses

    from aura import path_planner
    from aura.capabilities import CAPABILITIES, r2_tools
    from aura.plans import make
    from aura.tools.plans import off_path

    rows = [skill_capability("web_browsing", {})]
    names = ["skill_web_browsing", "read_page", "read_file"]
    path = path_planner.match("open github dot com", names, rows)
    assert [step["tool"] for step in path.steps] == ["skill_web_browsing", "read_page"]
    assert path.steps[1]["after"] == [1]  # read_page comes after the skill's step, by the plan's own order
    assert "read_page" in r2_tools([*CAPABILITIES, *rows])  # the private-data hold applies however it was chosen

    aura, _ = make_aura(dataclasses.replace(settings, guided_path=True))
    store = aura.toolbox.plans
    steps = [{"does": step["does"], "tool": step["tool"], "done_when": step["done_when"], **({"after": step["after"]} if step["after"] else {})}
             for step in path.steps]
    store.create(make("open github dot com", steps, {"skill_web_browsing", "read_page"}, criteria=[{"kind": "judged"}]))
    refused = off_path(store, "read_page")
    assert refused and "s2" in refused and "s1" in refused  # its turn hasn't come: the skill's step is up
    assert off_path(store, "skill_web_browsing") is None


def test_a_browsing_command_is_not_a_coding_request_because_of_its_address():
    """Code review, 2026-12-27: "open pytest.org" went to the Developer for the "test" in its address."""
    from aura.chat_skills import without_commands
    from aura.model_routing import infer_role

    have = {"web_browsing"}
    for said in ("open pytest.org", "open code.visualstudio.com", "go to bugs.python.org",
                 "open https://docs.python.org/3/library/unittest.html", "go back"):
        assert infer_role(without_commands(said, have)) == "chat", said
    for said in ("go to docs.example.com/api and implement the webhook handler", "open github.com/acme/api and fix the bug",
                 "debug this function", "open the test file and fix it"):
        assert infer_role(without_commands(said, have)) == "coding", said
    assert infer_role(without_commands("open pytest.org", set())) == "coding"  # the skill isn't installed: as before


def test_a_coding_request_that_names_a_site_still_goes_to_the_developer(settings):
    from aura.capabilities import select
    from aura.chat_skills import PATTERN_ONLY

    rows = [skill_capability("web_browsing", {}), skill_capability("diagnosing_bugs", {})]
    said = "go to docs.example.com/api and implement the webhook handler"
    assert select([r.name for r in rows], said, rows) == set()  # alone, with no read_page, it is not shown
    counted = [r for r in rows if r.name.removeprefix("skill_") not in PATTERN_ONLY]  # what server.py's check counts
    assert [r.name for r in counted] == ["skill_diagnosing_bugs"] and not select([r.name for r in counted], said, counted)
    assert select([r.name for r in counted], "debug the crash in the handler", counted)  # a diagnostic request still stays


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
