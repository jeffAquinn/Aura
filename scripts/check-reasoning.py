"""Offline paired decision checks. Run with the target revision's src on PYTHONPATH."""
import json

from aura.intent_routing import Route, rank
from aura.model_replies import json_object
from aura.neo_agents import NeoOrchestration
from aura.neo_blueprints import parse_proposal
from aura.neo_plan import PlanError, forwarded_plan
from aura.path_checks import evaluate
from aura.path_planner import parse_path


def result(output):
    return evaluate({"kind": "tool_ok"}, output, None).status == "passed"


def assertion(output):
    check = {"kind": "python", "code": "assert True"}
    return evaluate(check, "", None, {"assert True": output}).status == "passed"


def count(output):
    check = {"kind": "count_at_least", "pattern": "apple", "n": 1}
    return evaluate(check, output, None).status == "passed"


def proposal(text):
    return parse_proposal(text, "Fix notes", {}) is not None


def structured(text):
    return json_object(text) is not None


def covered(extra):
    doc = {
        "steps": [{"does": "Read notes.md", "tool": "read_file", "done_when": "Notes read"}],
        "criteria": [{"kind": "file_exists", "path": "notes.md"}, *extra],
    }
    plan = parse_path(json.dumps(doc), "Read notes.md", ["read_file"])
    return all(c["kind"] != "judged" for c in plan.criteria)


def review(text):
    graph = NeoOrchestration()
    graph.begin_request("Review scope")
    graph.record_report(graph.record_delegation("agent-smith", "Review"), text)
    return graph.review_evidence[-1]["verdict"] == "subagent_pass"


def ticket(extra):
    base = ("Goal: Verify notes\nScope: notes.md\nNon-goals: publish\nAcceptance: notes exist\n"
            "Check: test -f notes.md\nExpected failure: notes.md missing")
    try:
        forwarded_plan(base + extra)
    except PlanError:
        return False
    return True


def route(case):
    short = Route("short", calls=1, blockers=("Missing input",) if case == "blocked" else ())
    routes = [short, Route("long", calls=2)]
    if case == "extra":
        routes.append(Route("unavailable", calls=0, blockers=("Not installed",)))
    return rank(routes)["winner"] == "short"


def main():
    # Each row has a positive, a decisive change and an irrelevant change to the positive.
    ok = "Exit code 0 (0.1s)."
    note = "\nstdout:\n42"
    verified = "VERDICT: PASS\nnotes.md:1 checked"
    base = '{"kind":"Fix"}'
    harmless = '{"kind":"Fix","tasks":[]}'
    cases = [
        ("exit", result, ok, "Exit code 1 (0.1s).", ok + note),
        ("timeout", result, ok, "Timed out after 3s", ok + "\nstderr:\nwarning"),
        ("refusal", result, "Saved", "Denied: permission", "Saved notes"),
        ("assertion", assertion, ok, "Exit code 01 (0.1s).", ok + note),
        ("count", count, "apple", "Error: apple", "apple pie"),
        ("duplicate key", structured, base, '{"kind":"Fix","kind":"Build"}', harmless),
        ("nonfinite", structured, base, '{"kind":"Fix","n":NaN}', harmless),
        ("list shape", proposal, base, '{"kind":"Fix","tasks":"oops"}', harmless),
        ("coverage", covered, [], [{"kind": "unknown"}], [{"kind": "file_exists", "path": "notes.md"}]),
        ("quoted", review, verified, "Example: " + verified, verified + "\nMore context"),
        ("conflict", review, verified, verified + "\nVERDICT: BLOCK", verified + "\nLine 2 checked"),
        ("scope", ticket, "", "\nScope: other.md", "\n"),
        ("ranking", route, "base", "blocked", "extra"),
    ]
    flips = holds = 0
    for label, decide, original, change, distractor in cases:
        before, after, control = map(decide, (original, change, distractor))
        flips += int(before and not after)
        holds += int(before and control)
        if not before or after or not control:
            print(label, before, after, control)
    print(f"Decisive pairs {flips}/{len(cases)}, stable pairs {holds}/{len(cases)}")
    return int(min(flips, holds) < len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
