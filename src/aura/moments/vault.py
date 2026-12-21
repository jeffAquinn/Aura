"""Regenerable owner copies. No user text is interpreted as markup or a path."""

from aura.moments.models import Moment
from aura.private_places import MOMENTS

FOLDERS = {"awe-ha": "Awe-ha_Moments", "breakthrough": "Breakthrough_Moments"}
INDEX = f"{MOMENTS}/Moments_Index.md"


def render(records: list[Moment]) -> dict[str, bytes]:
    files = {}
    rows = ["# Moments", "", "Approved copies from local review. Changes here are not imported.", ""]
    for item in records:
        if item.retention != "approved":
            raise ValueError("Only approved Moments can be published.")
        path = f"{FOLDERS[item.kind]}/{item.id}.md"
        date = item.observed_at.date()
        rows.append(f"- {date} · [{item.kind} · {item.id}]({path}) · {item.validation}")
        # Indented code blocks keep links, HTML and embedded Markdown inert.
        body = [
            f"# {item.kind.capitalize()} · {item.id}",
            "",
            f"{date} · User report · {item.validation} · Approved",
            "",
            "## Before",
            "",
            "    " + item.previous_state,
            "",
            "## What changed",
            "",
            "    " + item.proposed_change,
            "",
        ]
        if item.source == "plan":
            body[2] = f"{date} · Plan check verified · Approved"
            body.extend(
                [
                    "## Evidence",
                    "",
                    *("    " + ref for ref in item.evidence_refs),
                    "",
                    "Verification covers only the recorded checks. The cause remains an interpretation.\n",
                ]
            )
        elif item.kind == "breakthrough":
            body.append("Reported by the user. Independent verification is pending.\n")
        files[f"{MOMENTS}/{path}"] = "\n".join(body).encode()
    files[INDEX] = ("\n".join(rows) + "\n").encode()
    return files
