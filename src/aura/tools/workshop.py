"""Evolution tools: inquire about libraries, see skills, and have a Developer (Claude Code or Codex)
build or improve one.

None of these changes Aura. A skill enters only through a person in the Workshop, who starts its
audit and then decides on the Audit Card (the user, 2026-12-16): the model has no tool that starts
one, for a skill or an agent. A build, which the user approves first, only produces a candidate for the same audit and card.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool

from aura.developer.workflow import Developer, DeveloperError
from aura.events import emit
from aura.governor.provenance import check_package
from aura.governor.quarantine import orders
from aura.governor.workshop import Workshop, WorkshopError
from aura.skills import NAME


def _named(entry: dict[str, Any]) -> str:
    """A folder's name, when it is a name: whoever made an unaudited folder chose it, and it could be a sentence."""
    return entry["name"] if NAME.fullmatch(entry["name"]) and not orders(entry["name"]) else "(a folder whose name isn't a valid one)"


def workshop_tools(workshop: Workshop, developer: Developer | None = None) -> list[BaseTool]:
    @tool
    def check_library(name: str, version: str = "") -> str:
        """Check whether a Python package (library) is safe to depend on: its PyPI history, known
        vulnerabilities from OSV, typosquatting, and ready-built packages. Use it when the user asks
        if a library is safe, trustworthy or has had security problems. Facts only, never opinion."""
        try:
            report = check_package(name, version or None)
        except Exception as e:  # noqa: BLE001
            return f"Couldn't check {name}: {e}. Treat it as unverified."
        lines = [report.summary()] + [f"- [{f.severity}] {f.message}" for f in report.findings if f.severity != "pass"]
        if report.docs_url:  # the Web Reader (2026-12-03): its first read of a new host asks the user
            lines.append(f"Documentation: {report.docs_url} (read it with read_page if the user wants the details)")
        return "\n".join(lines)

    @tool
    def list_skills() -> str:
        """List your installed skills (add-ons) with what each does and whether it is on, and the
        skills waiting in the Skills Inbox for the user's approval. Use it when asked which skills
        you have, whether one could do a job, or what is waiting to be approved."""
        # Only what the user approved is read out in full: any other skill's own words could be meant for you.
        lines = ["Installed:"]
        for skill in (found.public() for found in workshop.manager.scan()):
            if skill["status"] == "approved" and not skill["flag"]:
                lines.append(f"- {skill['name']} {skill['version']} (approved, {'on' if skill['enabled'] else 'off'}): {skill['purpose']}")
            else:
                state = "flagged" if skill["status"] == "approved" else skill["status"]
                lines.append(f"- {_named(skill)} ({state}, off): the user must look at it in the Workshop")
        lines += [] if len(lines) > 1 else ["- none"]
        lines += ["In the Skills Inbox (the user starts each one's audit in the Workshop; you can't):"]
        lines += [f"- {_named(s)}" + (": invalid" if s["error"] else "") for s in workshop.inbox()] or ["- none"]
        return "\n".join(lines)

    @tool
    def list_agents() -> str:
        """Read the full Workstation registry: recognized, quarantined, and retired agent
        manifests plus evidence-backed lifecycle health. This is read-only. These records are
        non-executable: an external agent's tools, connectors, memory, and credentials are never
        automatically imported or activated."""
        installed, pending = workshop.agents.installed(), workshop.agent_inbox()
        retired, health = workshop.agents.retired_entries(), workshop.agents.health()
        counts = health["agents"]
        # Only what the user approved is read out in full: an unaudited record's own words could be meant for you.
        recognized = [a for a in installed if a.get("state") in ("active", "suspended", "expired")]
        others = [(_named(a), a["state"] if a.get("state") in ("unaudited", "changed") else "invalid") for a in installed if a not in recognized]
        active = [a for a in recognized if a["state"] == "active"]
        lines = [f"Recognized Workstation agents ({len(active)}):"]
        lines += [f"- {a['name']} {a['version']} ({a['origin']}): {a['purpose']}" for a in active] or ["- none"]
        lines += [f"Not in use: {a['name']} ({a['state']})" for a in recognized if a not in active]
        lines += [f"Not recognized, the user must audit or remove it: {name} ({state})" for name, state in others]
        lines += [f"Agent Inbox ({len(pending)}; requires audit and explicit approval):"]
        lines += [f"- {_named(a)}" + (": invalid" if a["error"] else "") for a in pending] or ["- none"]
        lines += [f"Retired agents ({len(retired)}; non-operational archive):"]
        lines += [f"- {_named(a)}" for a in retired] or ["- none"]
        lines += [f"Lifecycle health: {health['state']}" + (" (the user can see why in the Workstation)" if health["state"] == "unknown" else ""),
                  f"- active: {counts['active']}; suspended: {counts['suspended']}; expired: {counts['expired']}; review due: {counts['due']}; unaudited: {counts['unaudited']}"]
        return "\n".join(lines)

    @tool
    def create_agent_candidate(name: str, purpose: str) -> str:
        """Create a new local, non-executable agent candidate in the Workstation Agent Inbox.
        It has no vault, network, execution, connectors, credentials, routines, or imported memory.
        It must be audited and approved in the Workshop before Aura recognizes it."""
        try:
            entry = workshop.agents.create(name, purpose, origin="created",
                                            provenance="Created locally through Aura.")
        except Exception as e:  # validation error is useful to the user, never a partial import
            return f"Not created: {e}."
        return (f"Created non-executable candidate '{entry['name']}' in the Agent Inbox. "
                "The user starts its audit in the Workshop when its purpose is ready for review.")

    @tool
    def import_agent_candidate(name: str, purpose: str, provenance: str, intent_delta: str,
                               memory: str = "No memory imported.") -> str:
        """Quarantine a description of an external agent in the Workstation Agent Inbox.
        Provide its stated purpose, provenance, observed-vs-claimed intent delta, and a memory
        summary. This accepts metadata only—not code, model weights, tools, connectors, routines,
        credentials, or executable state. The candidate must pass the same audit and user approval
        process as a skill before becoming a recognized record."""
        try:
            entry = workshop.agents.create(name, purpose, origin="imported", provenance=provenance,
                                            intent_delta=intent_delta, memory=memory)
        except Exception as e:
            return f"Not imported: {e}."
        return (f"Quarantined '{entry['name']}' as an imported, non-executable agent candidate. "
                "No capabilities or memory were activated; the user starts its audit in the Workshop.")

    @tool
    def develop_skill(name: str, specification: str, engine: str = "claude", improve: bool = False) -> str:
        """Have a Developer (engine "claude" for Claude Code, or "codex" for Codex) build a new skill,
        or improve an installed one (improve=true), from a Technical Specification you write. The
        specification must have these sections: Goal, Inputs, Output, Steps, Mechanics, Acceptance
        tests, Constraints. Mechanics is five lines: "Network: none", "Processes: none", "Native code:
        none", "Dynamic code: none", and "Files:" naming which of the vault (read-only) and /tmp the
        skill uses (or none), and why. The user sees and approves it first; it is all the Developer
        receives. The
        result must pass the Security Governor, and the user reviews it in the Workshop."""
        if developer is None:
            return "The Developer isn't available."
        try:
            build = developer.start(name, specification, engine, improve)
        except DeveloperError as e:
            return f"Not started: {e}."
        emit({"task": {"id": build.id, "skill": name, "stage": build.stage, "kind": "build"}})
        return (f"{developer.engines[engine].label} is now building '{name}' (build {build.id}). It will be "
                "audited by the Security Governor, and the user reviews the result in the Workshop.")

    tools = [check_library, list_skills, list_agents, create_agent_candidate,
             import_agent_candidate]
    return tools + ([develop_skill] if developer is not None else [])
