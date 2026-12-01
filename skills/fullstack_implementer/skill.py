"""Prepare an approved implementation handoff for Aura's existing ask_developer tool."""

from __future__ import annotations

import re

MAX_HANDOFF = 12_000
HANDOFF_TITLE = "# Developer Handoff Draft"


def clean(value: object) -> str:
    """Keep the handoff bounded without changing its line structure."""
    return str(value or "").replace("\x00", "").strip()[:MAX_HANDOFF]


def _allowed_scope(handoff: str) -> str:
    match = re.search(r"^Allowed scope:\s*(.+?)\s*$", handoff, re.MULTILINE)
    return match.group(1) if match else ""


def run(args: dict) -> str:
    """Return a task for ``ask_developer``; never call the tool or modify files."""
    handoff = clean(args.get("handoff"))
    approved = args.get("approved") is True
    if not approved:
        return "# Implementation blocked\n\nHuman approval of the implement_spec handoff is required before ask_developer.\n"
    if not handoff.startswith(HANDOFF_TITLE):
        return "# Implementation blocked\n\nThe input is not an implement_spec Developer Handoff Draft.\n"

    scope = _allowed_scope(handoff)
    if not scope or scope.lower().startswith("not specified"):
        return "# Implementation blocked\n\nThe handoff must declare an exact allowed scope.\n"
    if "No specification was supplied" in handoff:
        return "# Implementation blocked\n\nThe handoff contains no approved specification.\n"

    return "\n".join([
        "# ask_developer Task",
        "",
        "Use the existing Aura ask_developer path with the user's selected Developer engine.",
        f"Allowed scope: {scope}",
        "",
        "## Execution boundary",
        "Work only inside the allowed scope and the isolated Developer copy. Do not access credentials, "
        "the host, the network, or files outside the declared scope. Do not change the scope, approval "
        "state, or security controls. Report a mismatch instead of expanding the task.",
        "",
        "## Approved handoff",
        handoff,
        "",
        "## Required result",
        "Return files changed, verification commands and results, remaining risks, and any blocked assumption. "
        "The existing ask_developer approval card remains mandatory before execution and per-file approval "
        "remains mandatory before changes reach the Vault.",
    ]) + "\n"
