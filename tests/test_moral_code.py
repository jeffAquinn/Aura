"""The moral code (2026-12-04, approved by Aura): every agent's prompt carries it, and Neo's prompt
carries Belief and responsibility, with The ONE's text only at The ONE.
Spec: Aura_Vault/Aura/docs/specs/neo-protocol-trust-ledger-design.md, Part A."""

from pathlib import Path
from types import SimpleNamespace

from aura.developer import vault_tasks, workspace
from aura.moral_code import (
    BELIEF_TEXT,
    GUIDING_PRINCIPLE,
    MORAL_CODE,
    THE_ONE_TEXT,
    belief_text,
)
from aura.neo_agents import crew_agents, review_prompt

CONSTITUTION = (Path(__file__).parents[1] / "src" / "aura" / "constitution.md").read_text(encoding="utf-8")


def test_the_moral_code_is_in_the_constitution_and_short():
    assert MORAL_CODE in CONSTITUTION and "teachings of Jesus Christ" in MORAL_CODE
    assert len(MORAL_CODE.splitlines()) <= 12  # Aura's note: short, against instruction drift
    assert "approved by the User alone" in CONSTITUTION  # the Integrity Rule keeps the core the user's


def test_the_code_is_one_paragraph_and_a_reworded_heading_never_drops_it():
    from aura.moral_code import _section

    text = "Principles\n- a\n\nMoral code. Be good.\n1. x\n\nLater section.\n"
    assert _section(text, "Moral code.") == "Moral code. Be good.\n1. x"
    assert _section(text, "Morals.") == text.strip()


def test_every_agents_prompt_carries_the_moral_code():
    prompts = {
        "crew": [agent["prompt"] for agent in crew_agents().values()],
        "reviewer": [review_prompt("Agent Smith", "spec", "diff", "evidence", {})],
        "developer": [vault_tasks.prompt("Tidy the notes.")],
        "workshop": [workspace.first_prompt("x", False), workspace.repair_prompt("x", 1, ["f"])],
    }
    for kind, texts in prompts.items():
        for text in texts:
            assert MORAL_CODE in text, kind
            assert GUIDING_PRINCIPLE in text, kind


def test_neos_belief_text_scales_with_his_level():
    assert belief_text("low") == BELIEF_TEXT
    assert belief_text("high") == BELIEF_TEXT
    assert belief_text("the_one") == BELIEF_TEXT + "\n" + THE_ONE_TEXT
    assert "funds or identity" in BELIEF_TEXT and "Aura app" in THE_ONE_TEXT


def test_neos_turn_prompt_carries_the_code_and_his_belief_text(monkeypatch):
    from aura.hol_agent import HolAgent

    agent = object.__new__(HolAgent)
    agent.chatview_text = lambda _session: ""
    neo = SimpleNamespace(loaded_skills=lambda: set())
    for level, has_the_one in (("low", False), ("the_one", True)):
        session = SimpleNamespace(transcript=[], neo=neo, belief=level, blueprint=None, engine="codex",
                                  prompt="", computer=SimpleNamespace(
            state="unavailable"))
        monkeypatch.setattr("aura.hol_agent.reads_web", lambda _agent: False)
        text = agent._turn_prompt(session, "Go.")
        assert MORAL_CODE in text and BELIEF_TEXT in text and GUIDING_PRINCIPLE in text
        assert (THE_ONE_TEXT in text) is has_the_one


WISDOM_NOTE = Path(__file__).parents[1] / "Wisdom" / "The_Singularity_of_Purpose.md"


def test_the_guiding_principle_is_the_wisdom_notes_block_and_short():
    """The user approved the Wisdom note on 2026-12-13; every agent carries its quoted block verbatim."""
    quoted = [line.removeprefix("> ") for line in WISDOM_NOTE.read_text(encoding="utf-8").splitlines()
              if line.startswith("> ")]
    assert " ".join(quoted) == GUIDING_PRINCIPLE
    assert len(GUIDING_PRINCIPLE) <= 400  # short, against instruction drift


def test_auras_prompt_carries_the_guiding_principle(tmp_path):
    from datetime import date

    from aura.persona import system_prompt

    for trinity in (False, True):
        assert GUIDING_PRINCIPLE in system_prompt(date(2026, 12, 13), "local", tmp_path, trinity=trinity)
