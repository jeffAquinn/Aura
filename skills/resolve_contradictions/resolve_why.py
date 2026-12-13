"""Offline purpose graph. Text is evidence, never executable instructions."""

import json
import math
import re
import uuid
from itertools import combinations

KEYS = {"target_input", "user_context", "constraints", "context_map", "trace_log"}
PURPOSE = re.compile(r"\s+(?:so that|because|in order to)\s+", re.IGNORECASE)
CLAUSES = re.compile(
    r"(?:[;\n]+|(?<=\.)\s+|\s+(?:and|but)\s+(?=let |allow |keep |make |do not |never |publish |write |read |create |delete |send |share |must ))",
    re.IGNORECASE,
)


def require(ok):
    if not ok:
        raise ValueError("Invalid or unsupported intent input")


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", value)


def fields(value, required, optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys() <= set(required).union(optional))


def unique(items):
    require(len(items) == len(dict(items)))
    return dict(items)


def predicate(p):
    require(isinstance(p, dict))
    if not p:
        return
    if p.get("op") in ("require", "forbid"):
        fields(p, ("op", "tool"))
        require(identifier(p["tool"]))
    else:
        fields(p, ("op", "unit", "value"))
        require(p["op"] in ("gt", "ge", "lt", "le", "eq") and identifier(p["unit"]))
        require(type(p["value"]) in (float, int) and abs(p["value"]) < 1e18 and math.isfinite(p["value"]))


def disjoint(a, b):
    if not a or not b:
        return False
    if "tool" in a or "tool" in b:
        return a.get("tool") == b.get("tool") and a["op"] != b["op"]
    if a["unit"] != b["unit"]:
        return False
    for lo, hi in ((a, b), (b, a)):
        if lo["op"] not in ("gt", "ge", "eq") or hi["op"] not in ("lt", "le", "eq"):
            continue
        if lo["value"] > hi["value"] or (
            lo["value"] == hi["value"] and (lo["op"] == "gt" or hi["op"] == "lt")
        ):
            return True
    return False


def parse(args):
    fields(args, KEYS)
    require(all(isinstance(v, str) for v in args.values()) and args["target_input"].strip())
    require(sum(len(v.encode()) for v in args.values()) <= 16384)
    rows, ctx, prior = [
        json.loads(args[k], object_pairs_hook=unique) for k in ("constraints", "context_map", "trace_log")
    ]
    require(isinstance(rows, list) and len(rows) <= 16)
    fields(ctx, (), ("sources", "nodes", "links"))
    fields(prior, (), ("Trace_ID", "revision", "previous", "decisions", "open", "project"))
    if "Trace_ID" in prior:
        require(isinstance(prior["Trace_ID"], str) and str(uuid.UUID(prior["Trace_ID"])) == prior["Trace_ID"])
    require(type(prior.get("revision", 1)) is int and prior.get("revision", 1) > 0)
    for k in ("decisions", "open"):
        require(isinstance(prior.get(k, []), list) and all(isinstance(i, str) for i in prior.get(k, [])))
    for k in ("previous", "project"):
        require(isinstance(prior.get(k, ""), str))
    sources = ctx.get("sources", {})
    require(isinstance(sources, dict) and not {"target", "context"}.intersection(sources))
    require(all(identifier(k) and isinstance(v, str) for k, v in sources.items()))
    target, context = args["target_input"], args["user_context"]
    sources.update(target=target, context=context)
    goals, links = ctx.get("nodes", []), ctx.get("links", {})
    require(isinstance(goals, list) and isinstance(links, dict))
    for goal in goals:
        fields(goal, ("id", "source", "text"))
    generated = set()
    if not rows:
        clauses = [s.strip() for s in CLAUSES.split(target) if s.strip()]
        for text in clauses:
            key = f"C{len(rows) + 1}"
            parts = PURPOSE.split(text)
            rows.append(
                {
                    "id": key,
                    "source": "target",
                    "text": parts[0],
                    "strength": "hard",
                    "scope": "request",
                }
            )
            for part in parts[1:]:
                require(key not in links)
                dest = f"Why{len(goals) + 1}"
                links[key] = [dest]
                generated.add(key)
                goals.append({"id": dest, "source": "target", "text": part})
                key = dest
        # A trailing purpose can apply to several actions. Ask about its scope
        # instead of silently assigning it to the earlier actions.
    require(0 < len(rows) <= 16)
    for row in rows:
        fields(row, ("id", "source", "text", "strength", "scope"), ("predicate",))
        predicate(row.get("predicate", {}))
        require(
            row["strength"] in ("hard", "preference")
            and isinstance(row["scope"], str)
            and row["scope"].strip()
        )
    if context.strip():
        goals.append({"id": "Outcome", "source": "context", "text": context})
        for row in rows:
            if row["id"] not in links:
                links[row["id"]] = ["Outcome"]
                generated.add(row["id"])
    nodes = {}
    for item in rows + goals:
        key, text, source = item["id"], item["text"], item["source"]
        require(identifier(key) and key not in nodes and isinstance(source, str) and source in sources)
        require(isinstance(text, str) and text.strip() and text in sources[source])
        children = links.get(key, [])
        require(
            isinstance(children, list)
            and all(identifier(c) for c in children)
            and len(set(children)) == len(children)
        )
        nodes[key] = {
            "id": key,
            "text": text,
            "source": source,
            "serves": children,
            "basis": "inferred" if children and key not in generated else "stated",
        }
    require(links.keys() <= nodes.keys() and all(c in nodes for v in links.values() for c in v))
    return rows, nodes, prior


def run(args):
    rows, nodes, prior = parse(args)
    ids = [r["id"] for r in rows]
    report, matrix, roots = [], [], {}
    blocked, pending = set(), set()
    remaining = 96
    exhausted = len(nodes) > 48 or sum(len(n["serves"]) for n in nodes.values()) > 96
    if exhausted:
        nodes = {k: dict(nodes[k], serves=[], stop="limit") for k in ids}
    cache = {}

    def issue(kind, affected, evidence, question, proposal):
        blocking = kind != "tradeoff"
        if blocking:
            blocked.update(affected)
        report.append(
            {
                "kind": kind,
                "ids": affected,
                "evidence": evidence,
                "blocking": blocking,
                "question": question,
                "proposal": proposal,
            }
        )

    def resolve(key, ancestors, depth):
        nonlocal remaining, exhausted
        node = nodes[key]
        if key in ancestors or depth > 6 or exhausted:
            exhausted = True
            node["stop"] = "cycle" if key in ancestors else "limit"
            return []
        if not node["serves"]:
            if key in ids or node["text"].strip().lower() in {
                "security",
                "privacy",
                "latency",
                "cost",
            }:
                node["stop"] = "missing_evidence"
                return []
            node["stop"] = "explicit_goal"
            roots[key] = {"id": key, "source": node["source"], "basis": node["basis"]}
            return [key]
        if (key, depth) in cache:
            return cache[key, depth]
        found = []
        for child in node["serves"]:
            if remaining == 0:
                exhausted = True
                node["stop"] = "limit"
                return []
            remaining -= 1
            branch = resolve(child, ancestors | {key}, depth + 1)
            if not branch:
                return []
            found.extend(branch)
        cache[key, depth] = list(dict.fromkeys(found))
        return cache[key, depth]

    for row in rows:
        key, text = row["id"], row["text"]
        found = resolve(key, set(), 0)
        if not found or nodes[key]["basis"] == "inferred":
            pending.add(key)
        if re.search(r"\bzero network (delay|latency)\b", text, re.IGNORECASE) and not re.search(
            r"\b(not|never|avoid)\b", text, re.IGNORECASE
        ):
            issue(
                "unsupported",
                [key],
                "Transmission takes time.",
                "Which nonzero bound is acceptable?",
                "Measure delay.",
            )
        if re.search(r"\b(under|below|less than)\s*\d+\s*ms\b", text, re.IGNORECASE) and not (
            re.search(r"\bp\d\d\b", text, re.IGNORECASE) and re.search(r"requests/s|rps", text, re.IGNORECASE)
        ):
            issue(
                "ambiguous",
                [key],
                "Missing measurement conditions.",
                "Which percentile and load?",
                "Define a test load.",
            )
        p = row.get("predicate", {})
        guard = p.get("op") == "forbid" or bool(
            re.search(r"\b(never|do not|must not|without|no)\b", text, re.IGNORECASE)
        )
        if guard and not p:
            pending.add(key)
        if re.search(r"\bprivate\b", text, re.IGNORECASE) and re.search(r"\bpublic\b", text, re.IGNORECASE):
            issue(
                "ambiguous",
                [key],
                "Access scopes are unclear.",
                "Which data is public and which stays private?",
                "Specify the audience for each data set.",
            )
        matrix.append(
            {
                "constraint": key,
                "roots": found,
                "strength": row["strength"],
                "scope": row["scope"],
                "predicate": p,
                "exclusion": guard,
                "action": "Prevent" if guard else "Verify",
                "proof": text,
            }
        )
    for a, b in combinations(rows, 2):
        if a["scope"] != b["scope"]:
            continue
        privacy = any(
            re.search(r"\b(every|all) records? private\b", x["text"], re.IGNORECASE)
            and re.search(
                r"\b(anyone|everyone) (?:to )?read (every|all) records?\b",
                y["text"],
                re.IGNORECASE,
            )
            for x, y in ((a, b), (b, a))
        )
        if privacy or disjoint(a.get("predicate"), b.get("predicate")):
            kind = "tradeoff" if "preference" in (a["strength"], b["strength"]) else "contradiction"
            issue(
                kind,
                [a["id"], b["id"]],
                "Incompatible requirements in the same scope.",
                "Should everyone see the records, or only a public proof?"
                if privacy
                else "Which requirement can change?",
                "Publish a proof only." if privacy else "Revise the conflicting bound or operation.",
            )
    if exhausted:
        issue(
            "ambiguous",
            ids,
            "Cycle or traversal limit.",
            "Can you narrow the scope or remove the cycle?",
            "Split the task.",
        )
    elif pending - blocked:
        issue(
            "ambiguous",
            sorted(pending - blocked),
            "Purpose unconfirmed.",
            "Which outcome should this serve?",
            "State the purpose explicitly.",
        )
    for row in matrix:
        row["state"] = "open" if row["constraint"] in blocked else "mapped"
    status = (
        "incomplete"
        if exhausted
        else "conflict"
        if any(i["kind"] == "contradiction" for i in report)
        else "needs_clarification"
        if blocked
        else "resolved"
    )
    return {
        "schema_version": 1,
        "Trace_ID": prior.get("Trace_ID") or str(uuid.uuid4()),
        "revision": prior.get("revision", 1),
        "status": status,
        "Nested_Whys": list(nodes.values()),
        "Root_Intent_Map": list(roots.values()),
        "Conflict_Report": report,
        "Resolution_Matrix": matrix,
    }
