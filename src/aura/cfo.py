"""Pure planning checks. The graph describes known links, never new tool permissions."""

import graphlib
import re
from pathlib import PurePosixPath

from aura.plans import BUILT_IN, REVIEW

FILE_TOOLS = {"read_file", "write_file", "delete_path", "create_folder", "list_vault"}
OPERATIONS = {
    "read": "read_file",
    "inspect": "read_file",
    "write": "write_file",
    "save": "write_file",
    "delete": "delete_path",
    "remove": "delete_path",
    "list": "list_vault",
    "summarize": "think",
    "summarise": "think",
    "draft": "think",
    "review": REVIEW,
}


def paths(text):
    """Only literal, relative, user-named files are eligible for automatic scoping."""
    return set(re.findall(r"(?<![\w./~-])[\w./-]+\.[a-zA-Z0-9]{1,12}(?![\w/])", text))


def safe(path):
    return (
        isinstance(path, str)
        and path not in ("", ".", "..")
        and not path.startswith(("/", "~"))
        and ".." not in PurePosixPath(path).parts
        and "\\" not in path
        and str(PurePosixPath(path)) == path
    )


def _matches(row, step, files):
    if row["exclusion"] or not row["roots"] or row["state"] != "mapped":
        return False
    text = re.sub(
        r"^(?:please\s+)?(?:plan mode|plan|project)\s*:?\s+", "", row["proof"].strip(), flags=re.IGNORECASE
    )
    text = re.sub(r"^please\s+", "", text, flags=re.IGNORECASE)
    verb = text.split()[0].lower() if text else ""
    predicate = row["predicate"]
    tool = predicate.get("tool") or OPERATIONS.get(verb)
    if tool and tool != step.tool:
        return False
    if step.tool in FILE_TOOLS and (not tool or paths(text) != files):
        return False
    if row["scope"] != "request" and row["scope"] not in files:
        return False
    if paths(text) and not paths(text) <= files:
        return False
    # A check for a different bound or objective cannot discharge this obligation.
    if predicate.get("op") not in (None, "require"):
        return False
    wording = (step.does + " " + step.done_when).casefold()
    return text.casefold().rstrip(".") in wording or bool(predicate.get("tool") and files)


def evaluate(result, plan, coverage, available, inventory):
    rows = {row["constraint"]: row for row in result["Resolution_Matrix"]}
    dependencies = {s.id: list(s.after) for s in plan.steps.values()}
    reasons, files, covered = [], {}, set()
    if result["status"] != "resolved" or not rows:
        reasons.append("Resolve the open intent questions first.")
    if set(coverage) != set(plan.steps) or plan.gaps:
        reasons.append("The plan has gaps or missing step mappings.")
    try:
        order = set(graphlib.TopologicalSorter(dependencies).static_order())
        if order != set(plan.steps):
            reasons.append("Unknown prerequisite.")
    except graphlib.CycleError:
        reasons.append("Dependency cycle.")
    for key, row in rows.items():
        if row["exclusion"]:
            guard = row["predicate"]
            if (
                guard.get("op") != "forbid"
                or not guard.get("tool")
                or any(s.tool == guard["tool"] for s in plan.steps.values())
            ):
                reasons.append(f"Missing or violated exclusion guard for {key}.")
            else:
                covered.add(key)
    for step in plan.steps.values():
        ids = coverage.get(step.id)
        if not isinstance(ids, list) or not ids or not all(isinstance(k, str) and k in rows for k in ids):
            reasons.append(f"Missing or unknown constraint for {step.id}.")
            continue
        if step.tool not in set(available) | set(BUILT_IN):
            reasons.append(f"Unavailable capability for {step.id}.")
        named = paths(step.does)
        if step.check.get("path"):
            named.add(step.check["path"])
        files[step.id] = sorted(named)
        if not named <= inventory or not all(safe(path) for path in named):
            reasons.append(f"Unknown file scope for {step.id}.")
        if step.tool in FILE_TOOLS and len(named) != 1:
            reasons.append(f"Name one exact path for {step.id}.")
        # Unscoped side effects need a separate argument policy before enforcement.
        if step.tool not in FILE_TOOLS and step.tool not in BUILT_IN:
            reasons.append(f"No argument policy for {step.tool}.")
        if step.check.get("kind") == "python":
            reasons.append("Separate approval needed for a Python proof.")
        for key in ids:
            if step.tool == REVIEW:
                if rows[key]["proof"].casefold().rstrip(".") in (step.does + " " + step.done_when).casefold():
                    covered.add(key)
                else:
                    reasons.append(f"Review must name the requirement {key}.")
            elif not _matches(rows[key], step, named):
                reasons.append(f"{step.id} does not match {key}.")
            elif step.check.get("kind") not in (None, "judged"):
                covered.add(key)
    for item in plan.criteria:
        if item.get("kind") == "python" or (
            item.get("path") and (item["path"] not in inventory or not safe(item["path"]))
        ):
            reasons.append("Goal proof outside approved scope.")
    for key, row in rows.items():
        if row["strength"] == "hard" and key not in covered:
            reasons.append(f"Missing check or explicit review for {key}.")
    return {
        "allowed": not reasons,
        "reasons": reasons,
        "dependencies": dependencies,
        "files": files,
        "coverage": coverage,
    }


def affected(decision, changed):
    """Include dependent checks even if they do not mention the changed path."""
    stale = set()
    for step in graphlib.TopologicalSorter(decision["dependencies"]).static_order():
        if (
            step in changed
            or set(decision["files"][step] + decision["coverage"][step]) & changed
            or set(decision["dependencies"][step]) & stale
        ):
            stale.add(step)
    return stale
