"""Bounded decision support. No model calls, persistent state, tool dispatch or authority."""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from aura.path_checks import (
    FAILED,
    NOT_OK,
    NOTHING,
    UNPROVEN,
    execution_status,
    output_cut,
)

# These are instructions about evidence. The host still owns the format, checks and permissions.
PLAN = ("Connect each requirement to an observable outcome. Identify the prerequisite most likely "
        "to change the plan and check it before dependent work. Preserve exclusions. Distinguish "
        "unverified assumptions from facts. Within the required format, include a check that would "
        "fail if the key requirement were reversed.")
REVIEW = ("Judge the current revision independently. Identify the claim, strongest contrary evidence "
          "and a case that should still work. An earlier verdict is not evidence. Distinguish missing "
          "proof from a demonstrated defect. Keep the required verdict format.")
WORK = ("Trace the goal to its constraints and evidence. If explanations compete, identify one "
        "observation that separates them. Use the smallest permitted check. Verify the changed case "
        "and a nearby case that should stay unchanged. Report remaining uncertainty without claiming "
        "unrun checks.")
ADVICE = ("Compare the leading explanation with a plausible alternative and name the observation "
          "that would distinguish them. State what cannot be determined from the supplied evidence.")
QUESTIONS = {
    "Apoc": "Which source actually establishes the disputed premise?",
    "Mouse": "Which dependent step fails if a prerequisite changes?",
    "Switch": "Which acceptance check would catch an omitted dependency?",
    "Dozer": "Which recorded event supports each claimed outcome?",
    "Tank": "Which boundary must still hold when an input changes?",
    "Morpheus": "Which design assumption would change the recommendation?",
    "Agent Smith": "What changed outside the agreed scope?",
    "Agent Jones": "Does the evidence cover this exact revision and approval?",
    "Agent Brown": "Can a displayed result be mistaken for an authorized action?",
}


def role_guidance(agent: str | None) -> str:
    core = REVIEW if agent in {"Agent Smith", "Agent Jones", "Agent Brown"} else WORK
    return " ".join((core, QUESTIONS[agent])) if agent in QUESTIONS else core


_UNCERTAIN = re.compile(
    r"\b(?:contradict\w*|conflict(?:ing|s)?|inconsisten\w*|uncertain|ambiguous|"
    r"trade[ -]?offs?|diagnos\w*|debug\w*|root cause|competing|counterexample|"
    r"what if|audit|compare alternatives|verify whether)\b", re.IGNORECASE
)
_RECONCILE = ("Compare plausible explanations against the stated goal. Identify which fact would "
              "change the conclusion and what should remain true. Check that fact if permitted. "
              "If evidence is insufficient, name the unresolved point.")
_RECOVER = ("A tool failed or found no evidence. Do not treat that result as proof. Check whether a "
            "later result resolves it. Otherwise change the premise or report the gap.")
_STOP = ("Repeated failures from the same tool. Avoid another equivalent attempt. Use independent "
         "evidence if available or explain what remains unresolved.")
_PARTIAL = "Output was truncated. Verify missing coverage before claiming completeness or absence."


def chat_guidance(messages: Sequence[Any]) -> str:
    """Inspect only a bounded current-turn suffix. Never copy tool or user text into instructions."""
    failures: set[str] = set()
    later_success: set[str] = set()
    partial = False
    for message in reversed(messages[-32:]):
        kind = getattr(message, "type", "")
        data = getattr(message, "content", "")
        content = data if isinstance(data, str) else ""
        if kind == "human":
            if not failures and not partial and _UNCERTAIN.search(content[:8192]):
                return _RECONCILE
            break
        if kind != "tool":
            continue
        head = content[:320].lstrip()
        name = getattr(message, "name", None)
        if (getattr(message, "status", "") == "error" or NOT_OK.match(head) or NOTHING.match(head)
                or execution_status(head) in (FAILED, UNPROVEN)):
            if name and name in failures and name not in later_success:
                return _STOP
            failures.add(name or "")
        elif output_cut(content) is not None:
            partial = True
        elif name and head:
            later_success.add(name)
    return _RECOVER if failures else _PARTIAL if partial else ""
