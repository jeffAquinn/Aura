"""Server side of the resolve_why boundary. Never import a skill on the host."""

from __future__ import annotations

import json
import math
import re
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from aura.masking import PATTERNS_ONLY


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Node(Strict):
    id: str
    source: str
    text: str = Field(min_length=1)
    serves: list[str]
    basis: Literal["stated", "inferred"]
    stop: Literal["explicit_goal", "missing_evidence", "limit", "cycle"] | None = None


class Root(Strict):
    id: str
    source: str
    basis: Literal["stated", "inferred"]


class Issue(Strict):
    kind: Literal["contradiction", "ambiguous", "unsupported", "tradeoff"]
    ids: list[str] = Field(min_length=1)
    blocking: bool
    evidence: str
    proposal: str
    question: str


class Row(Strict):
    constraint: str
    roots: list[str]
    scope: str
    strength: Literal["hard", "preference"]
    predicate: dict
    exclusion: bool
    proof: str
    action: Literal["Verify", "Prevent"]
    state: Literal["mapped", "open"]


class Resolution(Strict):
    schema_version: Literal[1]
    Trace_ID: str
    revision: int = Field(ge=1)
    status: Literal["resolved", "needs_clarification", "conflict", "incomplete"]
    Nested_Whys: list[Node] = Field(min_length=1, max_length=48)
    Root_Intent_Map: list[Root] = Field(max_length=48)
    Resolution_Matrix: list[Row] = Field(min_length=1, max_length=16)
    Conflict_Report: list[Issue] = Field(max_length=180)


def _check(condition):
    if not condition:
        raise ValueError("Intent result does not match its sources or decision.")


def import_record(data: dict) -> Resolution:
    """Legacy names are accepted only by this explicit offline reader."""
    data = dict(data)
    if "Contradiction_Report" in data and "Conflict_Report" not in data:
        data["Conflict_Report"] = data.pop("Contradiction_Report")
    return Resolution.model_validate(data)


def _index(items):
    result = {item.id: item for item in items}
    _check(len(result) == len(items) and all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", k) for k in result))
    return result


def _clauses(target):
    # Independently account for every source clause, including prohibitions.
    chunks = re.split(
        r"(?:[;\n]+|(?<=\.)\s+|\s+(?:and|but)\s+(?=let |allow |keep |make |do not |never |publish |write |read |create |delete |send |share |must ))",
        target,
        flags=re.IGNORECASE,
    )
    return [
        re.split(r"\s+(?:so that|because|in order to)\s+", c.strip(), flags=re.IGNORECASE)
        for c in chunks
        if c.strip()
    ]


# Only split a complete, literal request. A trailing condition, exception or other
# instruction must not disappear just because the first words look familiar.
_API = re.compile(
    r"(?P<access>(?:plan:\s*)?(?:create|build|make) a public API) that "
    r"(?P<latency>responds in (?:under|below|less than) (?P<limit>[1-9]\d{0,8})\s*ms"
    r"(?: at p[1-9]\d (?:and |at )?[1-9]\d{0,8} (?:requests/s|rps))?\.?)",
    re.IGNORECASE,
)
_CONDITIONS = re.compile(r" at p([1-9]\d) (?:and |at )?([1-9]\d{0,8}) (?:requests/s|rps)\.?$", re.IGNORECASE)


def _api_rows(target, context):
    parts = _clauses(target)
    if len(parts) != 1 or len(parts[0]) > 2 or (len(parts[0]) == 2 and context):
        return [], context
    match = _API.fullmatch(parts[0][0])
    if not match:
        return [], context
    rows = [{"id": f"C{i}", "text": match[scope], "strength": "hard", "scope": scope, "source": "target"}
            for i, scope in enumerate(("access", "latency"), 1)]
    rows[1]["predicate"] = {"op": "lt", "value": int(match["limit"]), "unit": "ms"}
    return rows, parts[0][1] if len(parts[0]) == 2 else context


def latency_passes(record, *, percentile, requests_per_second, milliseconds):
    """Compare measured evidence only under the confirmed conditions. Grants no authority."""
    result = record["resolution"]
    if result["status"] != "resolved" or type(milliseconds) not in (int, float):
        return False
    if type(percentile) is not int or type(requests_per_second) is not int or not 0 <= milliseconds < math.inf:
        return False
    rows = [r for r in result["Resolution_Matrix"] if r["scope"] == "latency"]
    if len(rows) != 1:
        return False
    row = rows[0]
    match = _CONDITIONS.search(row["proof"])
    predicate = row["predicate"]
    return bool(match and row["state"] == "mapped" and row["roots"]
                and (percentile, requests_per_second) == tuple(map(int, match.groups()))
                and predicate.get("unit") == "ms" and predicate.get("op") == "lt"
                and milliseconds < predicate["value"])


def resolve(
    manager,
    target: str,
    *,
    trace: str | None = None,
    revision=1,
    previous="",
    context="",
    constraints=(),
    masker=PATTERNS_ONLY,
) -> dict:
    """Only server-supplied excerpts enter the planner. Caller links and confirmations are never trusted."""
    trace = trace or str(uuid4())
    _check(str(UUID(trace)) == trace and target.strip())
    target, context = masker.mask(target), masker.mask(context)
    rows = masker.mask_value(list(constraints))
    api_rows = []
    if not rows:
        api_rows, context = _api_rows(target, context)
        rows = api_rows
    inputs = {
        "target_input": target,
        "user_context": context,
        "constraints": json.dumps(rows),
        "context_map": "{}",
        "trace_log": json.dumps({"Trace_ID": trace, "revision": revision, "previous": previous}),
    }
    _check(sum(len(s.encode()) for s in inputs.values()) <= 16384)
    result = Resolution.model_validate(manager.run_json("resolve_why", inputs))
    _check(result.Trace_ID == trace and result.revision == revision)
    nodes, roots = _index(result.Nested_Whys), _index(result.Root_Intent_Map)
    parts = _clauses(target)
    expected = rows or [
        {"id": f"C{i}", "text": chain[0], "strength": "hard", "scope": "request", "source": "target"}
        for i, chain in enumerate(parts, 1)
    ]
    ids = [item["id"] for item in expected]
    _check(len(ids) == len(set(ids)) and ids == [r.constraint for r in result.Resolution_Matrix])
    _check(set(ids) <= nodes.keys() and roots.keys() <= nodes.keys())
    sources = {"context": context, "target": target}
    for n in nodes.values():
        _check(n.source in sources and n.text in sources[n.source] and set(n.serves) <= nodes.keys())
        _check(n.basis == "stated" and len(n.serves) <= 1)
    for key, root in roots.items():
        n = nodes[key]
        _check(
            n.source == root.source and n.stop == "explicit_goal" and not n.serves and root.basis == n.basis
        )
    blocked = set()
    for issue in result.Conflict_Report:
        _check(set(issue.ids) <= set(ids) and issue.blocking == (issue.kind != "tradeoff"))
        if issue.blocking:
            blocked.update(issue.ids)
    if api_rows and not _CONDITIONS.search(api_rows[1]["text"]):
        _check(any(i.blocking and "C2" in i.ids and i.evidence == "Missing measurement conditions."
                   for i in result.Conflict_Report))
    seen = set()
    for i, (row, source) in enumerate(zip(result.Resolution_Matrix, expected, strict=True)):
        n = nodes[row.constraint]
        _check(n.source == source["source"] and n.text == source["text"] == row.proof)
        _check(
            row.scope == source["scope"]
            and row.strength == source["strength"]
            and row.predicate == source.get("predicate", {})
        )
        guard = row.predicate.get("op") == "forbid" or bool(
            re.search(r"\b(never|do not|must not|without|no)\b", n.text, re.IGNORECASE)
        )
        _check(guard == row.exclusion == (row.action == "Prevent"))
        _check((row.state == "open") == (row.constraint in blocked) and set(row.roots) <= roots.keys())
        if result.status == "incomplete":
            _check(row.state == "open")
            continue
        chain = [n.text] if rows else parts[i].copy()
        if len(chain) == 1 and context.strip():
            chain.append(context)
        for pos, excerpt in enumerate(chain):
            _check(n.text == excerpt and (pos <= 6) and (not pos or n.id not in ids))
            seen.add(n.id)
            if pos < len(chain) - 1:
                _check(n.serves and not n.stop)
                n = nodes[n.serves[0]]
        _check(not n.serves and row.roots == ([n.id] if n.id in roots else []))
        _check(row.state == "open" or (len(chain) > 1 and row.roots and not (guard and not row.predicate)))
    if result.status != "incomplete":
        _check(nodes.keys() == seen | ({"Outcome"} if context.strip() else set()))
        _check(roots.keys() == {k for r in result.Resolution_Matrix for k in r.roots})
        expected_status = (
            "conflict"
            if any(i.kind == "contradiction" for i in result.Conflict_Report)
            else "needs_clarification"
            if blocked
            else "resolved"
        )
        _check(result.status == expected_status)
    return {"sources": sources, "resolution": result.model_dump(exclude_none=True)}


def render(record: dict) -> str:
    result = import_record(record["resolution"])
    lines = [f"## Intent {result.Trace_ID} · revision {result.revision} · {result.status}"]
    for n in result.Nested_Whys:
        lines.append(f"- {n.id} ({n.source}, {n.basis}) {n.text} → {', '.join(n.serves) or n.stop}")
    lines.extend(["", "|Constraint|Roots|Action|Proof|State|", "|---|---|---|---|---|"])
    for row in result.Resolution_Matrix:
        proof = " ".join(row.proof.splitlines()).replace("|", r"\|")
        lines.append(f"|{row.constraint}|{', '.join(row.roots)}|{row.action}|{proof}|{row.state}|")
    for issue in result.Conflict_Report:
        lines.append(
            f"- {issue.kind} ({', '.join(issue.ids)}) {issue.evidence} {issue.proposal} {issue.question}"
        )
    return "\n".join(lines)
