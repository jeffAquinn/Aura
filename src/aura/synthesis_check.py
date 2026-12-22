"""Checks a complex turn's answer against its Reflective Synthesis section (Aura/docs/specs/reflective-synthesis.md).

The prompt asked for a Synthesis block (Why, How, Best practices, Conflicts) and gave the sources it may cite. The
first test (2026-12-21) showed the instruction alone isn't followed, so code checks the answer: the four lines are
there, and every `[Source: …]` names a source the section offered or a file a tool opened in this turn. A citation
can't be invented without the user seeing it.

It shows and flags, as the user chose: one line under the answer, never a block or a retry. When the answer cites an
approved concept, the concept gains a dated case, so its evidence grows from real use.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.runtime import Runtime

from aura.events import emit
from aura.read_claims import opened_files

MARK = "Synthesis check:"
LINES = ("Why", "How", "Best practices", "Conflicts")
_LINE = re.compile(r"^[\s#>*\-\d.)]*\**\s*(why|how|best practices|conflicts)\b\s*\**\s*(:|-|—|–|$)", re.IGNORECASE | re.MULTILINE)
_SOURCE = re.compile(r"\[source:\s*([^\]\n]+?)\s*\]", re.IGNORECASE)
CASE_CHARS = 100


def missing_lines(text: str) -> list[str]:
    found = {m.group(1).casefold() for m in _LINE.finditer(text)}
    return [name for name in LINES if name.casefold() not in found]


_PRACTICES = re.compile(r"^[\s#>*\-\d.)]*\**\s*best practices\b\s*\**\s*[:\-—–]?(.*)$", re.IGNORECASE | re.MULTILINE)


def unsourced_practices(text: str) -> bool:
    """A Best practices line (and the lines under it, to the next block line) that names practices and cites no
    source. "None" is an answer; a practice without its source isn't (live check, 2026-12-21)."""
    found = _PRACTICES.search(text)
    if found is None:
        return False
    rest = text[found.start():]
    following = _LINE.search(rest, len(found.group(0)))
    part = rest[: following.start() if following else len(rest)]
    words = found.group(1).strip(" *").casefold()
    return not _SOURCE.search(part) and not words.startswith(("none", "no "))


def cited(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(1) for m in _SOURCE.finditer(text)))


def _known(source: str, allowed: Sequence[str]) -> bool:
    source = source.strip().strip("`").removeprefix("./")
    return any(source == a or a.endswith("/" + source) or source.endswith("/" + a) for a in allowed if a)


class SynthesisFormat(AgentMiddleware):
    """On a complex turn, each model call gets the block's four lines after the user's latest message, in a copy that
    is sent and never kept. In the system prompt, last, they left gemma-4-12B on oMLX looping empty thoughts (live
    check 2026-12-22). `synthesis()`: the turn's section, or None when it is not a synthesis turn. A memory summary is
    never the message it rides with. Outside the request's sizing, so the fit counts it."""

    def __init__(self, synthesis: Callable[[], Any]) -> None:
        super().__init__()
        self._synthesis = synthesis

    def wrap_model_call(self, request: Any, handler: Callable) -> Any:
        synthesis = self._synthesis()
        note = getattr(synthesis, "format", "") if synthesis is not None and getattr(synthesis, "text", "") else ""
        messages = list(request.messages)
        at = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)
                   and messages[i].additional_kwargs.get("lc_source") != "summarization"), None)
        if not note or at is None or not isinstance(messages[at].content, str):
            return handler(request)
        asked = messages[at]
        messages[at] = asked.model_copy(update={"content": f"{asked.content}\n\n{note}"})
        return handler(request.override(messages=messages))


class SynthesisCheck(AgentMiddleware):
    """`section`: this turn's Synthesis (concepts.Synthesis), or None on a turn without one. `add_case`: the
    concept store's. `record`: the audit log's: outcomes and counts, never the answer's text."""

    def __init__(self, record: Callable[..., Any], section: Callable[[], Any], add_case: Callable[[str, str], bool],
                 known: Callable[[], list[str]] = list) -> None:
        super().__init__()
        self.record, self.section, self.add_case, self.known = record, section, add_case, known

    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, list[BaseMessage]] | None:
        messages = state["messages"]
        synthesis = self.section()
        if synthesis is None or not synthesis.text or not messages:
            return None
        answer = messages[-1]
        if not isinstance(answer, AIMessage) or answer.tool_calls or not answer.text.strip():
            return None
        asks = [i for i, m in enumerate(messages)
                if isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") != "summarization"]
        start = asks[-1] if asks else 0
        task = messages[start].text if asks else ""  # never a memory summary (code review)
        allowed = [*synthesis.offered, *self.known(), *opened_files(messages)]  # reads before a compaction too
        missing = missing_lines(answer.text)
        sources = cited(answer.text)
        unoffered = [s for s in sources if not _known(s, allowed)]
        for concept_id, path in zip(synthesis.concepts, synthesis.concept_paths, strict=False):
            if any(_known(s, [path]) for s in sources) and not missing:
                self.add_case(concept_id, f"{date.today().isoformat()}: {' '.join(task.split())[:CASE_CHARS]}")
        problems = []
        if missing == list(LINES):
            problems.append("this answer has no Synthesis block (Why, How, Best practices, Conflicts)")
        elif missing:
            problems.append(f"the Synthesis block has no {', '.join(missing)} line")
        bare = not missing and unsourced_practices(answer.text)
        if bare:
            problems.append("its Best practices cite no [Source: …] from this turn")
        if unoffered:
            names = ", ".join(f"`{s[:120]}`" for s in unoffered[:3])
            problems.append(f"it cites {names}, which this turn neither offered nor opened")
        self.record("synthesis_checked", outcome="flagged" if problems else "ok", missing=missing,
                    cited=len(sources), unoffered=len(unoffered), unsourced=bare)
        if not problems:
            return None
        note = f"\n\n**{MARK}** {'; '.join(problems)}."
        emit({"reply": note})
        return {"messages": [answer.model_copy(update={"content": answer.text + note})]}
