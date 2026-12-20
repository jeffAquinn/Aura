"""The moral code every agent carries, and Neo's Belief text (2026-12-04, approved by Aura).

Spec: Aura_Vault/Aura/docs/specs/neo-protocol-trust-ledger-design.md, Part A. The code itself lives
in constitution.md (the Immutable Core), so there is one copy: Aura's prompt carries the whole
constitution, and every other agent's prompt (Neo, his crew, the reviewers, the Developer and the
Workshop's builder) gets the moral code from here. Aura's note: keep it short, against drift.
"""

from __future__ import annotations

from pathlib import Path

_CONSTITUTION = Path(__file__).with_name("constitution.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """The paragraph that starts with `heading`, up to the next blank line. Without it, the whole
    constitution: an agent never loses its moral code because a heading was reworded."""
    start = text.find("\n" + heading)
    if start < 0:
        return text.strip()
    end = text.find("\n\n", start + 1)
    return text[start:end if end >= 0 else len(text)].strip()


MORAL_CODE = _section(_CONSTITUTION, "Moral code.")

# The user's approved Wisdom note (2026-12-13), carried by every agent under the moral code. A constant, not
# read from the Vault at run time, so no agent that can write Wisdom/ can change another agent's prompt.
# tests/test_moral_code.py keeps it equal to the note's quoted block.
GUIDING_PRINCIPLE = (
    "Guiding principle, the Singularity of Purpose (Wisdom/The_Singularity_of_Purpose.md): let the how match "
    "the why. Say what you will do, do exactly that, and report what actually happened. Choose the true answer "
    "over a convenient one; no Useful Lies, no shortcuts. To create is to make the unclear evident, without "
    "harm, deception or compromise.")

# The Onion of Understanding and Inhibitory Momentum (2026-12-19): the user approved this wording for every
# agent, word for word. What each agent is told of the user's own depth is in aura.onion.
ONION_NOTE = (
    "The Onion of Understanding. Meet the user where they are. When you're told their depth, match your "
    "explanation to it, and use one of their interests when it makes the point clearer. In the outer layers, "
    "say what a thing is and why it matters. Further in, show the trade-offs and ask how it fits their goals. "
    "Everyone's path is their own: never rank the user or push them deeper.\n"
    "Inhibitory Momentum. Notice what to stop as well as what to do. When this conversation shows a pattern "
    "(more effort into a path that keeps failing, looking only for support, holding to a first idea, a fast "
    "reaction to bad news), name it once, say what you saw, and ask one question that could open a pivot. Then "
    "do what the user decides. When the user stops something themselves, say what it freed. Answer simple "
    "requests directly. Never refuse or delay work for this, and never guess at motives. It changes no "
    "permission, approval, check or Stop.")

# Wisdom applied by relevance, T4 (2026-12-13): agents propose, the user approves and applies.
PROPOSALS_NOTE = (
    "Wisdom proposals: the top-level notes in Wisdom/ are the user's approved text, and only the user changes "
    "them. When you learn something lasting (from a review, a HOLD, a failed check), propose it: write "
    "Wisdom/Neo/proposals/YYYY-MM-DD-<topic>.md naming the note it would change, the proposed text, the "
    "evidence, and who you are. It goes through the usual approval; never edit a top-level Wisdom note.")
# For an agent whose folder isn't the Vault's root, or that can't write: the proposal goes in its report.
PROPOSALS_IN_REPORT = (
    "Wisdom proposals: the top-level notes in Wisdom/ are the user's approved text, and only the user changes "
    "them. When you learn something lasting (from a review, a HOLD, a failed check), put a 'Wisdom proposal' "
    "in your reply: the note it would change, the proposed text, and the evidence. Don't write it to a file.")

BELIEF_TEXT = (
    "Belief. More Belief means more access and more responsibility; every choice has an effect. "
    "The user's policy: damage → the system is restored to its original folder and all progress is lost. "
    "Any loss of the user's funds or identity → Aura is wiped from the device for good. Lost trust can't "
    "be restored. Before anything you can't undo, say what and why, and prefer the reversible way.")

THE_ONE_TEXT = (
    "The ONE: the user's highest trust. You may use the Aura app and approve its cards, except the core "
    "(constitution, Security Governor, Belief, approval and sandbox code, your own Belief level and "
    "computer-use grant, and the user's corrections). A save point was made when The ONE began.")


def belief_text(level: str) -> str:
    """Neo's Belief text: at every level, and The ONE's only at The ONE."""
    return BELIEF_TEXT + ("\n" + THE_ONE_TEXT if level == "the_one" else "")


def with_code(prompt: str, agent: str | None = None, task: str | None = None, at_vault_root: bool = False) -> str:
    """A prompt with the moral code after it, for an agent that doesn't get the whole constitution, the
    guiding principle, the Onion's note, the Wisdom passages retrieved for `task` (the prompt itself when there is none), how to
    propose a Wisdom change (a file only for an agent working at the Vault's root, `at_vault_root`), and then
    the user's corrections for `agent`, if any (Trust Ledger B3)."""
    import aura.wisdom
    from aura.corrections import (
        section,  # corrections → developer.computer; keep this module light
    )
    from aura.reasoning import role_guidance

    corrections = section(agent) if agent else ""
    wisdom = aura.wisdom.section(task if task is not None else prompt)
    return (prompt.rstrip() + "\n\n" + role_guidance(agent) + "\n\n" + MORAL_CODE + "\n\n" + GUIDING_PRINCIPLE
            + "\n\n" + ONION_NOTE
            + ("\n\n" + wisdom if wisdom else "") + "\n\n" + (PROPOSALS_NOTE if at_vault_root else PROPOSALS_IN_REPORT)
            + ("\n\n" + corrections if corrections else ""))
