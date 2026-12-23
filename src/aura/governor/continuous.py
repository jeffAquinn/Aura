"""The Continuous Audit (Gemma's mandate after Sprint 5): installed skills are re-checked against
what is known *today*, because a package that was safe at install can be found vulnerable tomorrow.

- Quick pass, at every server start: one OSV batch query covering every installed package.
- Deep pass, once a day while Aura is idle: every provenance rule again (PyPI and OSV).

The packages checked are the exact ones in each skill's image, recorded at deploy. A skill that
turns red is unloaded at once (red blocks, with no override) and the user is alerted; they then
uninstall it or keep it disabled. When the facts can't be fetched (offline, a service down), nothing
changes: an unknown never flags a skill and never clears one.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from aura import lineage
from aura.agents import AgentRegistry
from aura.audit import AuditLog
from aura.governor import Finding, quarantine
from aura.governor.provenance import check_package, normalize, resolve
from aura.governor.scan import scan_skill
from aura.skills import Skill, SkillManager

log = logging.getLogger(__name__)

QUICK, DEEP = "quick", "deep"
DAY = 24 * 3600
OSV_BATCH = "https://api.osv.dev/v1/querybatch"


def alert_message(skill: str, findings: list[dict[str, Any]]) -> str:
    """Gemma's alert wording for a new vulnerability; the same question for any other red finding."""
    if any("vulnerabilit" in f.get("message", "") for f in findings):
        return f"Warning: The {skill} skill has been flagged with a new vulnerability. Would you like to uninstall it?"
    return f"Warning: The {skill} skill has been flagged by the Continuous Audit. Would you like to uninstall it?"


def osv_batch(packages: list[tuple[str, str]], client: httpx.Client) -> list[list[str]]:
    """Known vulnerability IDs for each (name, version), in order, from one OSV request."""
    queries = [{"package": {"name": normalize(n), "ecosystem": "PyPI"}, "version": v} for n, v in packages]
    r = client.post(OSV_BATCH, json={"queries": queries})
    r.raise_for_status()
    results = r.json().get("results", [])
    if len(results) != len(packages):
        raise ValueError("OSV returned an incomplete answer")
    return [[v["id"] for v in res.get("vulns", [])] for res in results]


class ContinuousAudit:
    def __init__(
        self,
        manager: SkillManager,
        audit: AuditLog,
        state_path: Path,
        client: Callable[[], httpx.Client] = lambda: httpx.Client(timeout=20),
        clock: Callable[[], float] = time.time,
        agents: AgentRegistry | None = None,
    ):
        self.manager = manager
        self.agents = agents
        self.audit = audit
        self.state_path = state_path
        self.client = client
        self.clock = clock
        self.on_change: Callable[[], None] = lambda: None  # reload Aura's tools
        self._running = threading.Lock()  # one pass at a time

    # ── state (survives restarts, so "once a day" means once a day) ─────────────────────────

    def state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {"last_quick": data.get("last_quick"), "last_deep": data.get("last_deep"),
                "last_error": data.get("last_error"), "running": self._running.locked()}  # fmt: skip

    def _save(self, **changes: Any) -> None:
        data = {k: v for k, v in self.state().items() if k != "running"} | changes
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def deep_due(self) -> bool:
        last = self.state()["last_deep"]
        return last is None or self.clock() - datetime.fromisoformat(last).timestamp() >= DAY

    def alerts(self) -> list[dict[str, Any]]:
        return [{"skill": s.name, "message": alert_message(s.name, s.flag["findings"]),
                 "findings": s.flag["findings"], "since": s.flag["since"],
                 "acknowledged": s.flag.get("acknowledged", False)}
                for s in self.manager.scan() if s.flag]  # fmt: skip

    # ── a pass ──────────────────────────────────────────────────────────────────────────────

    def run(self, kind: str) -> dict[str, Any]:
        """Re-check every installed skill. Returns the state afterwards. Never raises."""
        if not self._running.acquire(blocking=False):
            return self.state()
        try:
            return self._run(kind)
        finally:
            self._running.release()

    def _run(self, kind: str) -> dict[str, Any]:
        installed = [s for s in self.manager.scan() if s.status == "approved"]
        now = datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="seconds")
        # What can be read here is read first, so being offline never puts it off (T7e).
        read: dict[str, list[Finding]] = {}
        changed = False
        if kind == DEEP:
            for skill in installed:
                try:
                    read[skill.name] = quarantine.scan(skill.path) + scan_skill(skill.path)
                except Exception as e:  # noqa: BLE001 - one that can't be read never stops the others' check
                    self._unread("skill", skill.name, e)
            changed = self._flag(self._unchanged(installed), read, kind, checked=set())
            try:
                self._read_agents()
            except Exception as e:  # noqa: BLE001 - nor do the agents' records stop the packages' check
                self._unread("agent", "", e)
        try:
            packages = {s.name: self._packages(s) for s in installed}
            verdicts = self._quick(packages) if kind == QUICK else self._deep(packages)
        except Exception as e:  # noqa: BLE001: unknown changes nothing
            error = f"{type(e).__name__}: {str(e)[:200]}"
            log.warning("continuous audit (%s) couldn't finish: %s", kind, error)
            self.audit.record("continuous_audit_failed", kind=kind, error=error)
            self._save(last_error=error)
            if changed:
                self.on_change()
            return self.state()

        installed = self._unchanged(installed)  # with the flags just set
        checked = {name for name in verdicts if kind == QUICK or name in read}
        changed = self._flag(installed, {s.name: read.get(s.name, []) + verdicts.get(s.name, []) for s in installed},
                             kind, checked) or changed
        self._save(**{f"last_{kind}": now, "last_error": None})
        self.audit.record("continuous_audit", kind=kind, skills=len(installed),
                          packages=sum(len(p) for p in packages.values()))  # fmt: skip
        if changed:
            self.on_change()
        return self.state()

    def _unchanged(self, before: list[Skill]) -> list[Skill]:
        """The skills as they are now, without any whose content was replaced since: what was read or looked
        up is not about a version approved meanwhile."""
        digests = {s.name: s.digest for s in before}
        return [s for s in self.manager.scan() if s.status == "approved" and digests.get(s.name) == s.digest]

    def _unread(self, kind: str, name: str, error: Exception) -> None:
        log.warning("continuous audit couldn't read %s %s: %s", kind, name, type(error).__name__)
        self.audit.record("continuous_audit_failed", kind=kind, skill=name, error=type(error).__name__)

    def _read_agents(self) -> None:
        """Suspend a recognized agent whose record is flagged: the way back is a new audit."""
        approved = self.agents.approvals() if self.agents else {}  # before anything is read: what is found is about these
        for entry in self.agents.installed() if self.agents else []:
            if entry.get("state") != "active":
                continue
            try:
                red = [f.public() for f in quarantine.scan(self.agents.live / entry["name"]) if f.severity in ("red", "reject")]
                if red and self.agents.flag(entry["name"], red, (approved.get(entry["name"]) or {}).get("digest")):
                    self.audit.record("agent_flagged", agent=entry["name"], findings=[f"{f['detail']}: {f['message']}" for f in red])
            except Exception as e:  # noqa: BLE001 - one that can't be checked never stops the others' check
                self._unread("agent", entry["name"], e)

    def _flag(self, installed: list[Skill], verdicts: dict[str, list[Finding]], kind: str, checked: set[str]) -> bool:
        """Switch off what is flagged. Only a skill in `checked` (its files and its packages were both looked
        at) can lose a finding or its flag: for any other, what is found now is added to what was."""
        changed = False
        for skill in installed:
            red = [f.public() for f in verdicts.get(skill.name, []) if f.severity in ("red", "reject")]
            kept = (skill.flag or {}).get("findings") or []
            # A quick pass sees only OSV: it adds to what a deep one found, and never replaces it.
            whole = skill.name in checked and not (kind == QUICK and skill.flag and skill.flag.get("kind") == DEEP)
            if not whole:
                red = kept + [f for f in red if f not in kept]
            if red:
                # About the content that was read: a version approved meanwhile keeps what it has (Aura, F11).
                if (not skill.flag or kept != red) and self.manager.flag(skill.name, kind if whole or not skill.flag else DEEP, red, skill.digest):
                    self.audit.record("skill_flagged", skill=skill.name, kind=kind,
                                      findings=[f["message"] for f in red])  # fmt: skip
                    changed = True
            elif whole and skill.flag and self.manager.clear_flag(skill.name, skill.digest):
                self.audit.record("skill_flag_cleared", skill=skill.name, kind=kind)
                changed = True
        return changed

    def _packages(self, skill: Skill) -> list[tuple[str, str]]:
        recorded = (self.manager.approvals().get(skill.name) or {}).get("packages")
        if recorded is not None:
            return [(n, v) for n, v in recorded]
        return resolve((skill.manifest or {}).get("dependencies", []))  # approved before packages were recorded

    def _quick(self, packages: dict[str, list[tuple[str, str]]]) -> dict[str, list[Finding]]:
        everything = sorted({p for pins in packages.values() for p in pins})
        if not everything:
            return {name: [] for name in packages}
        with self.client() as http:
            vulns = dict(zip(everything, osv_batch(everything, http), strict=True))
        return {name: [Finding("provenance", "red", f"{len(vulns[p])} known vulnerabilities in {p[0]} {p[1]}",
                               ", ".join(vulns[p][:5])) for p in pins if vulns[p]]
                for name, pins in packages.items()}  # fmt: skip

    def _deep(self, packages: dict[str, list[tuple[str, str]]]) -> dict[str, list[Finding]]:
        with self.client() as http:
            return {name: [f for n, v in pins for f in check_package(n, v, client=http).findings]
                    for name, pins in packages.items()}  # fmt: skip

    # ── the schedule ────────────────────────────────────────────────────────────────────────

    def start(self, idle: Callable[[], bool], every: float = 600) -> threading.Thread:
        """A quick pass now; then, checking every `every` seconds, a deep pass whenever one is due
        (24 hours since the last) and Aura is idle."""

        def loop() -> None:
            self.run(QUICK)
            while True:
                if self.deep_due() and idle():
                    self.run(DEEP)
                time.sleep(every)

        thread = threading.Thread(target=lineage.in_background("job:continuous-audit", loop), name="continuous-audit", daemon=True)
        thread.start()
        return thread
