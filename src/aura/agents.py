"""Vault-local candidate and live registries for recognized agents.

Agents are descriptive manifests, never imported executable runtimes.  A candidate enters the
Workstation inbox, passes the Governor's review, and only then becomes a recognized local record.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import tomllib
import uuid
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from aura import platform_paths
from aura.audit import AuditLog
from aura.holds import fresh_copy
from aura.skills import SkillError, is_approved, read_approvals, real_folder


class AgentError(ValueError):
    pass


NAME = re.compile(r"^[a-z][a-z0-9_]{1,38}$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
ALLOWED_FILES = {"agent.toml", "README.md", "memory.md"}


def load_manifest(folder: Path) -> dict[str, Any]:
    path = folder / "agent.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # not TOML, or not UTF-8
        raise AgentError(f"invalid agent manifest: {exc}") from exc
    if set(data) - {"agent", "permissions", "recognition"}:
        raise AgentError("agent manifest has unknown top-level sections")
    agent, permissions, recognition = (data.get("agent"), data.get("permissions"), data.get("recognition"))
    if not all(isinstance(v, dict) for v in (agent, permissions, recognition)):
        raise AgentError("agent, permissions, and recognition sections are required")
    name, version, purpose, origin = (agent.get("name"), agent.get("version"), agent.get("purpose"), agent.get("origin"))
    if name != folder.name or not isinstance(name, str) or not NAME.fullmatch(name):
        raise AgentError("agent name must match its lowercase folder name")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise AgentError("agent version must be semantic (for example 1.0.0)")
    if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 500:
        raise AgentError("agent purpose is required and must be at most 500 characters")
    if origin not in {"created", "imported"}:
        raise AgentError("agent origin must be 'created' or 'imported'")
    if permissions != {"vault": "none", "network": False, "execution": False}:
        raise AgentError("agent candidates cannot request vault, network, or execution access")
    for field in ("provenance", "intent_delta", "memory"): 
        if not isinstance(recognition.get(field), str) or not recognition[field].strip() or len(recognition[field]) > 1_000:
            raise AgentError(f"recognition.{field} is required and must be at most 1000 characters")
    links = [p.name for p in folder.iterdir() if p.is_symlink()]
    if links:
        raise AgentError(f"agent package contains symbolic links: {', '.join(sorted(links))}")
    unexpected = [p.name for p in folder.iterdir() if p.name not in ALLOWED_FILES]
    if unexpected:
        raise AgentError(f"agent package contains disallowed files: {', '.join(sorted(unexpected))}")
    return {"name": name, "version": version, "purpose": purpose, "origin": origin,
            "recognition": recognition, "permissions": permissions}


def without_finders_files(folder: Path) -> None:
    """Take every .DS_Store out of a skill's or agent's folder. Finder leaves one wherever the user looks, and
    approved content would count as edited. It is removed, never passed over: a file that the digest left out
    could hold code nobody approved (code review, 2026-12-16)."""
    if folder.is_dir() and not folder.is_symlink():
        for path in folder.rglob(".DS_Store"):
            if path.is_file() and not path.is_symlink():
                with suppress(OSError):  # it stays, and counts as a change like any other
                    path.unlink()


class AgentRegistry:
    REVIEW_DAYS = 90
    REASONS = {"audit_failure", "suspected_breach", "expiry", "user_retirement", "superseded"}

    def __init__(self, live: Path, inbox: Path, audit: AuditLog,
                 clock: Callable[[], datetime] | None = None, vault_dir: Path | None = None,
                 approvals: Path | None = None):
        self.vault_dir = vault_dir
        # What the user approved, by content, outside the Vault as a skill's approval is (T7a): a record
        # the Vault holds, or a history line written there, never makes an agent recognized by itself.
        self.approvals_path = approvals
        self._lock = threading.RLock()  # an approval and a retirement may be decided at the same moment
        # Where a record that was never audited goes: the Trash, or off the Mac the folder beside the Vault
        # (platform_paths.removed_dir). With no Vault named there is no such folder off the Mac, and a
        # hidden ~/.Trash is not one (Aura's review, 2026-12-25): such a record is then not removed at all.
        self.trash_dir = (platform_paths.removed_dir(vault_dir) if vault_dir is not None
                          else Path.home() / ".Trash" if platform_paths.MAC else None)
        self.live, self.inbox, self.audit = live, inbox, audit
        self.workstation = live.parent
        self.retired = self.workstation / "Retired Agents"
        self.lifecycle_log = self.workstation / "Agent_Lifecycle.jsonl"
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _unlinked(self, folder: Path) -> None:
        """Refuse to write through a link: it would land outside the Vault."""
        if self.vault_dir is not None:
            try:
                real_folder(self.vault_dir, folder)
            except SkillError as error:
                raise AgentError(str(error)) from error

    def approvals(self) -> dict[str, dict[str, Any]]:
        """What is approved. None when it can't be read: then no agent is recognized."""
        try:
            return self.kept_approvals()
        except AgentError:
            return {}

    def kept_approvals(self) -> dict[str, dict[str, Any]]:
        """The same, for a write or a removal, which must never take "can't be read" for "none" (Aura, quarantine round 4)."""
        try:
            return read_approvals(self.approvals_path) if self.approvals_path else {}
        except SkillError as error:
            raise AgentError(str(error)) from error

    def _approve(self, name: str, digest: str | None) -> None:
        """Keep the approval of this content, or end it (None). Written whole, as the skills' file is."""
        if self.approvals_path is None:
            raise AgentError("there is nowhere to keep an agent's approval")
        with self._lock:
            kept = {key: value for key, value in self.kept_approvals().items() if key != name}
            if digest is not None:
                # Exact: only content whose digest no other files could have is ever recognized (Workshop._install).
                kept[name] = {"digest": digest, "exact": True, "approved_at": self._now().isoformat(timespec="seconds")}
            self._save(kept)

    def flag(self, name: str, findings: list[dict[str, str]], digest: str | None) -> bool:
        """Suspend a recognized agent for what a later check found, and keep the reasons for the user (T7e).
        False, and nothing changes, when `digest`, the approval it was about, isn't the one that stands now."""
        with self._lock:  # `recognize` holds it too, so no approval can come in between
            kept = self.approvals()
            if not digest or (kept.get(name) or {}).get("digest") != digest:
                return False
            kept[name]["findings"] = findings
            self._save(kept)
            self.suspend(name, "audit_failure")
            return True

    def _save(self, kept: dict[str, dict[str, Any]]) -> None:
        assert self.approvals_path is not None
        self.approvals_path.parent.mkdir(parents=True, exist_ok=True)
        part = self.approvals_path.with_suffix(".json.tmp")
        part.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
        os.replace(part, self.approvals_path)

    def _standing(self, name: str, approvals: dict[str, dict[str, Any]] | None = None) -> str:
        """"approved" only when the record is exactly what the user approved; else "unaudited" or "changed"."""
        approval = (self.approvals() if approvals is None else approvals).get(name)
        if not isinstance(approval, dict) or not approval.get("digest"):
            return "unaudited"
        try:
            self._unlinked(self.live / name)
        except AgentError:
            return "changed"
        return "approved" if approval.get("exact") is True and is_approved(self.live / name, approval["digest"]) else "changed"

    def _now(self) -> datetime:
        """The injectable clock keeps expiry evidence deterministic in tests."""
        return self._clock()

    def _events(self, name: str | None = None) -> list[dict[str, Any]]:
        if not self.lifecycle_log.is_file():
            return []
        result: list[dict[str, Any]] = []
        for line in self.lifecycle_log.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue  # a corrupt history line is evidence, not authority
            if isinstance(entry, dict) and (name is None or entry.get("agent") == name):
                result.append(entry)
        return result

    def _record_lifecycle(self, name: str, state: str, reason: str, *, review_by: str | None = None) -> None:
        if reason not in self.REASONS and reason != "approved":
            raise AgentError("invalid lifecycle reason")
        entry = {"ts": self._now().isoformat(timespec="seconds"), "agent": name,
                 "state": state, "reason": reason}
        if review_by:
            entry["review_by"] = review_by
        self.lifecycle_log.parent.mkdir(parents=True, exist_ok=True)
        with self.lifecycle_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.audit.record("agent_lifecycle", **entry)

    def lifecycle(self, name: str) -> dict[str, str]:
        if (self.live / name).is_dir() and (standing := self._standing(name)) != "approved":
            return {"state": standing, "review_by": ""}
        if (self.approvals().get(name) or {}).get("findings"):  # outside the Vault, where the history isn't
            return {"state": "suspended", "review_by": ""}
        events = self._events(name)
        if not events:
            return {"state": "active", "review_by": ""}
        latest = events[-1]
        state, review_by = str(latest.get("state", "active")), str(latest.get("review_by", ""))
        if state == "active" and review_by:
            try:
                if datetime.fromisoformat(review_by) <= self._now():
                    return {"state": "expired", "review_by": review_by}
            except ValueError:
                return {"state": "suspended", "review_by": review_by}
        return {"state": state, "review_by": review_by}

    def entries(self, root: Path) -> list[dict[str, Any]]:
        if not root.is_dir():
            return []
        result = []
        for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            try:
                state = ({"state": "candidate", "review_by": ""} if root == self.inbox
                         else self.lifecycle(folder.name))
                found = self.approvals().get(folder.name, {}).get("findings") if state["state"] == "suspended" else None
                result.append({**load_manifest(folder), **state, "error": None, **({"findings": found} if found else {})})
            except AgentError as exc:
                result.append({"name": folder.name, "version": "", "purpose": "", "origin": "", "error": str(exc)})
        return result

    def installed(self) -> list[dict[str, Any]]:
        without_finders_files(self.live)
        return self.entries(self.live)

    def pending(self) -> list[dict[str, Any]]:
        return self.entries(self.inbox)

    def retired_entries(self) -> list[dict[str, Any]]:
        return self.entries(self.retired)

    def _health_problem(self, entries: list[dict[str, Any]]) -> str | None:
        """Return evidence that prevents a health claim, if any.

        An absent directory is a valid first-run empty registry: directories are created lazily.
        A path that exists but is not a directory, an invalid manifest, or malformed lifecycle
        history is different: the registry is present but cannot be trusted as a complete record.
        """
        if self.live.exists() and not self.live.is_dir():
            return "the recognized-agent registry is not a directory"
        invalid = next((entry.get("error") for entry in entries if entry.get("error")), None)
        if invalid:
            return f"an agent manifest is invalid: {invalid}"
        if self.lifecycle_log.exists() and not self.lifecycle_log.is_file():
            return "the lifecycle history is not a file"
        if not self.lifecycle_log.is_file():
            return None
        try:
            lines = self.lifecycle_log.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            return f"the lifecycle history cannot be read: {exc}"
        for line_number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return f"the lifecycle history is malformed at line {line_number}"
            if not isinstance(event, dict) or not all(isinstance(event.get(field), str)
                                                    for field in ("ts", "agent", "state", "reason")):
                return f"the lifecycle history is incomplete at line {line_number}"
        return None

    def health(self) -> dict[str, Any]:
        """Governance evidence only; it makes no claim about runtime availability."""
        counts: dict[str, int] = {"active": 0, "suspended": 0, "expired": 0, "due": 0, "unaudited": 0}
        try:
            entries = self.installed()
        except (AgentError, OSError) as exc:
            return {"state": "unknown", "agents": counts,
                    "detail": f"The Workstation registry cannot be read: {exc}"}
        if problem := self._health_problem(entries):
            return {"state": "unknown", "agents": counts,
                    "detail": f"The Workstation registry cannot be trusted: {problem}."}
        soon = self._now() + timedelta(days=14)
        for entry in entries:
            state = str(entry.get("state", "active"))
            if state in {"unaudited", "changed"}:
                counts["unaudited"] += 1
                continue
            if state not in {"active", "suspended", "expired"}:
                return {"state": "unknown", "agents": counts,
                        "detail": f"The Workstation registry has an unknown lifecycle state: {state}."}
            counts[state] += 1
            review_by = str(entry.get("review_by", ""))
            if state == "active" and not review_by:
                return {"state": "unknown", "agents": counts,
                        "detail": f"Recognized agent '{entry['name']}' has no review deadline."}
            if not review_by:
                continue
            try:
                deadline = datetime.fromisoformat(review_by)
                if deadline.tzinfo is None:
                    raise ValueError("deadline has no timezone")
            except ValueError:
                return {"state": "unknown", "agents": counts,
                        "detail": f"Recognized agent '{entry['name']}' has an invalid review deadline."}
            if state == "active" and deadline <= soon:
                counts["due"] += 1
        attention = counts["suspended"] + counts["expired"] + counts["due"] + counts["unaudited"]
        return {"state": "attention" if attention else "healthy", "agents": counts,
                "detail": (f"{attention} agent record(s) need review" if attention else "No agent lifecycle action is due.")}

    records: Any = None  # aura.lineage.Lineage, set where Aura is built (Security T4i-4)

    def _wrote(self, path: Path, data: bytes) -> None:
        """A manifest a conversation's tool call is about to write is that conversation's output. The
        user's own request names no holder and records nothing. OSError: nothing is written."""
        from aura import (
            lineage,  # here: lineage imports nothing of the agents, but keep the start-up order plain
        )
        who = lineage.current()
        if self.records is not None and who is not None:
            self.records.wrote(who, path, hashlib.sha256(data).hexdigest())

    def create(self, name: str, purpose: str, *, origin: str, provenance: str, intent_delta: str = "Unmeasured: newly created candidate.", memory: str = "No memory imported.") -> dict[str, Any]:
        name, purpose = name.strip(), purpose.strip()
        if not NAME.fullmatch(name):
            raise AgentError("agent name must be lowercase letters, digits, and underscores")
        if origin not in {"created", "imported"}:
            raise AgentError("agent origin must be created or imported")
        folder = self.inbox / name
        self._unlinked(folder)
        if folder.exists() or (self.live / name).exists():
            raise AgentError(f"an agent called '{name}' already exists")
        folder.mkdir(parents=True)
        quoted = lambda value: json.dumps(value, ensure_ascii=False)
        manifest = "\n".join([
            "[agent]", f"name = {quoted(name)}", 'version = "1.0.0"', f"purpose = {quoted(purpose)}", f"origin = {quoted(origin)}", "",
            "[permissions]", 'vault = "none"', "network = false", "execution = false", "",
            "[recognition]", f"provenance = {quoted(provenance)}", f"intent_delta = {quoted(intent_delta)}", f"memory = {quoted(memory)}", "",
        ])
        try:
            self._wrote(folder / "agent.toml", manifest.encode("utf-8"))
            (folder / "agent.toml").write_text(manifest, encoding="utf-8")
            entry = load_manifest(folder)
        except Exception:
            for child in folder.iterdir() if folder.exists() else ():
                child.unlink()
            if folder.exists():
                folder.rmdir()
            raise
        self.audit.record("agent_candidate_created", agent=name, origin=origin)
        return entry

    def recognize(self, name: str, digest: str) -> None:
        """Start the bounded recognition period of the exact content an approved audit covered."""
        review_by = (self._now() + timedelta(days=self.REVIEW_DAYS)).isoformat(timespec="seconds")
        with self._lock:
            self._approve(name, digest)
            self._record_lifecycle(name, "active", "approved", review_by=review_by)

    def suspend(self, name: str, reason: str) -> dict[str, Any]:
        if reason not in self.REASONS - {"user_retirement", "superseded"}:
            raise AgentError("suspension requires an audit failure, suspected breach, or expiry")
        if not (self.live / name).is_dir():
            raise AgentError(f"'{name}' is not a recognized agent")
        self._record_lifecycle(name, "suspended", reason)
        return next(a for a in self.installed() if a["name"] == name)

    def prepare_revalidation(self, name: str) -> dict[str, Any]:
        """Return a suspended or expired record to quarantine for a new full audit."""
        source, target = self.live / name, self.inbox / name
        self._unlinked(source)
        self._unlinked(target)
        if source.is_dir() and any(path.is_symlink() for path in source.rglob("*")):  # the copy would read through it
            raise AgentError(f"'{name}' holds a link")
        without_finders_files(source)
        state = self.lifecycle(name)["state"]
        if not source.is_dir():
            raise AgentError(f"'{name}' is not a recognized agent")
        if state not in {"suspended", "expired", "unaudited", "changed"}:
            raise AgentError("only suspended, expired, unaudited or changed agents require revalidation")
        if target.exists():
            raise AgentError(f"'{name}' is already in the Agent Inbox")
        shutil.copytree(source, target, symlinks=False, copy_function=fresh_copy)
        self.audit.record("agent_revalidation_proposed", agent=name, prior_state=state)
        return {**load_manifest(target), "state": "candidate", "review_by": ""}

    def retire(self, name: str, reason: str) -> dict[str, Any]:
        """Purge operational recognition while retaining a sanitized manifest archive and lineage."""
        if reason not in {"user_retirement", "superseded"}:
            raise AgentError("retirement requires user_retirement or superseded")
        source, target = self.live / name, self.retired / name
        self._unlinked(source)
        self._unlinked(target)
        if not source.is_dir():
            raise AgentError(f"'{name}' is not a recognized agent")
        without_finders_files(source)
        approvals = self.kept_approvals()  # before anything moves: an approved agent is archived, and never thrown away
        if self._standing(name, approvals) != "approved":  # never audited as it is: it leaves the Vault, and no archive keeps its words
            if self.trash_dir is None:
                raise AgentError(f"'{name}' was never approved, and with no Vault named there is nowhere to put what is removed")
            place = self.trash_dir / f"{name} (removed by Aura {uuid.uuid4().hex[:8]})"
            platform_paths.remove_to(source, place, was=f"{source} (an agent record never approved)")
            if name in approvals:
                self._approve(name, None)
            self.audit.record("agent_record_removed", agent=name, reason="unaudited")
            return {"name": name, "version": "", "purpose": "", "origin": "", "state": "removed", "error": None}
        if target.exists():
            raise AgentError(f"a retired archive already exists for '{name}'")
        self.retired.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        if name in approvals:
            self._approve(name, None)
        self._record_lifecycle(name, "retired", reason)
        return {**load_manifest(target), **self.lifecycle(name), "error": None}
