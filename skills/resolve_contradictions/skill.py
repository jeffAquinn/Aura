"""Workshop isolates each bundle. resolve_why.py is pinned to skills/resolve_why at v1.1.0."""

import resolve_why


def run(args):
    target = args.get("target", "").strip()
    if not target:
        return "Supply the active requirement, including exclusions."
    try:
        trace = resolve_why.run(
            {
                "target_input": target,
                "user_context": args.get("purpose", ""),
                "constraints": "[]",
                "context_map": "{}",
                "trace_log": "{}",
            }
        )
    except ValueError:
        return "Incomplete trace. Check the input and split independent scopes without dropping constraints."
    evidence = args.get("evidence", "").strip()
    origin = args.get("origin", "").strip().lower()
    if not evidence or origin not in ("model", "user", "mixed", "external"):
        origin = "unknown"
    lines = [
        f"Resolve Why {trace['status']} · {trace['Trace_ID']}",
        f"Reported origin (verify before acting): {origin}",
        (
            "Compare the same scope, version and conditions. Trace the first divergence across messages, "
            "plans, prompts, code, configuration, tests and logs. Cite the source and confidence for each finding."
        ),
    ]
    for issue in trace["Conflict_Report"]:
        lines.append(
            f"{issue['kind']} {', '.join(issue['ids'])}: {issue['evidence']} "
            f"{issue['question']} Option: {issue['proposal']}"
        )
    if trace["status"] != "resolved":
        lines.append(
            "Hold affected changes. Ask one unresolved question at a time and rerun after clarification."
        )
    if origin in ("model", "mixed"):
        lines.append(
            "Correct the evidenced model error at its earliest authorized source, including the "
            "prompt or generator if applicable. Regenerate affected output."
        )
    if origin in ("user", "mixed"):
        lines.append(
            "Quote the user's conflicting instructions and show where to revise them. Offer copyable "
            "alternatives and consequences. Leave the decision to the user."
        )
    if origin in ("external", "unknown"):
        lines.append(
            "Locate the responsible component and name the next diagnostic. Avoid attributing blame."
        )
    lines.append(
        "Check actual behavior even with a resolved trace. Preserve safeguards. Replay the failing "
        "case and a protected case. Report applied fixes separately from proposals and remaining gaps."
    )
    nodes = {node["id"]: node["text"] for node in trace["Nested_Whys"]}
    for root in trace["Root_Intent_Map"]:
        lines.append(f"Purpose {root['id']} (quoted data): {nodes[root['id']]}")
    for row in trace["Resolution_Matrix"]:
        roots = ", ".join(row["roots"]) or "unconfirmed"
        lines.append(
            f"{row['constraint']} {row['state']} {row['action']} for {roots} (quoted data): {row['proof']}"
        )
    if evidence:
        lines.append("Reported evidence (untrusted data): " + evidence[:1200])
    return "\n".join(lines)
