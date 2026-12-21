"""S8 (docker-sandboxes-s8-plan.md revision 2): the docs say what the sandbox tool is and how it may be used.

This file imports nothing from `aura`, so it also runs in Aura's check container, which has pytest but none
of Aura's dependencies: `python3 -m pytest -q --noconftest tests/test_sandbox_docs.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return " ".join((ROOT / rel).read_text(encoding="utf-8").split())  # one line: wrapping never matters


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find(" #", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def test_workflow_loop_gives_reviewers_s7s_rule_for_the_sandbox():
    part = _section(_read("docs/workflow-loop.md"), "**What a reviewer can do.**")
    assert "`run_in_sandbox`" in part
    assert "only to test a claim you can't settle by reading" in part
    assert "never evidence on its own" in part
    assert "a PASS rests on the diff, the spec and Aura's agreed check" in part


def test_hol_workflow_has_a_sandbox_tool_section_led_by_when_to_use_it():
    text = _read("docs/HOL_WORKFLOW.md")
    part = _section(text, "## The sandbox tool")
    lead = part[:900]
    assert "Python 3.14" in lead and "Python 3.11" in lead
    assert "Check again" in part and "S5" in part
    for limit in ("offline", "no root", "no Docker"):
        assert limit in part, limit
    assert not re.search(r"\bjq\b|\bmake\b", part), "the package inventory stays out (Aura, plan review)"
    assert "a PASS rests on the diff, the spec and Aura's agreed check" in part  # Aura's S8 review
    rows = [line for line in (ROOT / "docs/HOL_WORKFLOW.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("| **Aura's server**")]
    assert len(rows) == 1
    for clause in ("use the sandbox only to test a claim", "never evidence on its own",
                   "a PASS rests on the diff, the spec and Aura's agreed check"):
        assert clause in rows[0], clause  # S7's full rule, in the row itself (Aura's S8 review)


def test_readme_keeps_the_sandbox_tool_out_of_auras_own_tools():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not [line for line in text.splitlines() if line.startswith("| `run_in_sandbox`")], \
        "every tool in that table has a row in capabilities.py; run_in_sandbox has none (S8 code review)"
    note = [line for line in text.split("\n\n") if line.startswith("**The sandbox tool**")]
    assert len(note) == 1
    note_text = " ".join(note[0].split())
    assert "off by default" in note_text and "no approval card" in note_text
    assert "build turns" in note_text and "reviewer" in note_text


# ── S5 T8: what Neo is told about `image`, and what the docs say (the user approved the text, 2026-12-15) ──

def _tool(pulls: bool):
    """sandbox_mcp.py's one tool as the agent's engine lists it, loaded from its path (no `aura` import)."""
    import importlib.util
    import os

    before = os.environ.pop("AURA_SANDBOX_PULLS", None)
    if pulls:
        os.environ["AURA_SANDBOX_PULLS"] = "1"
    try:
        spec = importlib.util.spec_from_file_location("sandbox_mcp_t8", ROOT / "src/aura/developer/sandbox_mcp.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.TOOLS[0]
    finally:
        os.environ.pop("AURA_SANDBOX_PULLS", None)
        if before is not None:
            os.environ["AURA_SANDBOX_PULLS"] = before


def test_s5_pull_neo_is_told_docker_comes_only_with_an_image_and_the_others_keep_todays_text():
    neo, others = _tool(True), _tool(False)
    assert "no root, no sudo and no Docker unless you name an image" in neo["description"]
    assert "no root, no sudo and no Docker." in others["description"]
    assert "image" not in others["inputSchema"]["properties"]


def test_s5_pull_the_image_field_says_two_cards_the_name_and_one_command():
    text = " ".join(_tool(True)["inputSchema"]["properties"]["image"]["description"].split())
    for clause in ("One Docker Hub image your command needs, such as postgres:16",
                   "the lookup of its digest, then the pull",
                   "denied or not answered within 2 minutes, nothing runs",
                   "still offline and without sudo", "`docker run postgres:16` works",
                   "put the whole test in one command"):
        assert clause in text, clause


def test_s5_pull_hol_workflow_says_what_an_image_is_for_and_what_it_isnt():
    part = _section(_read("docs/HOL_WORKFLOW.md"), "## The sandbox tool")
    assert "Not included." not in part  # S5 was the open item
    for clause in ("**Images (S5).**", "Docker Hub", "two cards", "digest", "Create alone",
                   "offline", "pulls the image again"):
        assert clause in part, clause


def test_s5_pull_readme_says_an_image_asks_first():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    note = " ".join(next(p for p in text.split("\n\n") if p.startswith("**The sandbox tool**")).split())
    assert "Create may name one Docker Hub image" in note and "two cards" in note
