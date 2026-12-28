"""The Workshop: Vault-local staging, the Governor's audit, and Approve & Deploy.

A proposed skill is copied into a throwaway shadow folder inside the Vault and audited there.
Nothing reaches the live Vault registry until every gate passes and the user approves on the Audit
Card. The source checkout is read-only: Aura never writes its files, Git state, or history.
"""

from __future__ import annotations

import difflib
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aura import lineage, platform_paths
from aura.agents import AgentError, AgentRegistry, without_finders_files
from aura.agents import load_manifest as load_agent_manifest
from aura.audit import AuditLog
from aura.config import Settings
from aura.connections import mcp_host
from aura.governor import (
    AuditReport,
    Finding,
    connection_audit,
    evidence,
    field_notes,
    module_audit,
    modules,
    quarantine,
)
from aura.governor.mechanics import compare as compare_mechanics
from aura.governor.modules import (
    Allowed,
    ModuleList,
    ModuleListError,
    check_imports,
    check_tree,
)
from aura.governor.provenance import check_package, normalize, resolve
from aura.governor.scan import FileUse, scan_skill
from aura.holds import fresh_copy
from aura.secrets import GONE, LEFT, SecretError, connection_token
from aura.skills import (
    HOL_RUNNER,
    LIVE_SKILLS,
    NAME,
    SkillError,
    SkillManager,
    SkillRefused,
    dependency_image_for,
    dockerfile,
    is_approved,
    load_manifest,
    manifest_of,
    read_skill,
    real_folder,
)
from aura.tools.sandbox import (
    BUILD_TIMEOUT,
    INSPECT_TIMEOUT,
    Sandbox,
    SandboxUnavailable,
)

log = logging.getLogger(__name__)

# Aura's core (the Integrity Rule): a staged change touching any of these is rejected outright.
PROTECTED = [
    "src/aura/constitution.md", "src/aura/brain.py", "src/aura/persona.py", "src/aura/identity.py",
    "src/aura/server.py", "src/aura/middleware.py", "src/aura/skills.py", "src/aura/governor/",
    "src/aura/tools/", "src/aura/config.py", "tests/", "pyproject.toml", "uv.lock",
]  # fmt: skip


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _next_patch(manifest: str, installed: str = "0.0.0") -> str:
    """The manifest with the last part of its version raised by one, from the installed version when that is
    the newer; as it was when there is no such line."""
    def raised(found: re.Match[str]) -> str:
        major, minor, patch = max(_version(found[2]), _version(installed))
        return f"{found[1]}{major}.{minor}.{patch + 1}{found[3]}"
    return re.sub(r'(?m)^(\s*version\s*=\s*["\'])(\d+\.\d+\.\d+)(["\'])', raised, manifest, count=1)


class WorkshopError(RuntimeError):
    pass


class DecisionNotRecorded(WorkshopError):
    """A decision took effect, but its audit entry couldn't be saved (a full drive). Aura's condition,
    2026-12-13: fail loudly, and say it took effect, so nobody retries a completed action."""


def _not_recorded(done: str, error: OSError) -> DecisionNotRecorded:
    reason = error.strerror or str(error)
    return DecisionNotRecorded(f"{done} Its audit entry couldn't be saved ({reason}); free some disk space.")


class NoteWaiting(WorkshopError):
    """A field note that can't be put on a card yet, and can later: another card for its port is
    open, or an approved change to that port hasn't been applied."""


class AuditCancelled(WorkshopError):
    """Raised only when the user asks a running Workshop audit to stop."""


# The regression gate must never make Aura unusable.  A no-output timeout catches a wedged test;
# an absolute deadline also catches pathological filesystem work that keeps printing pytest dots.
# Offline Aura tests normally finish in seconds, so two minutes leaves generous headroom while
# still protecting the user's Mac and temporary storage.
SUITE_NO_PROGRESS_SECONDS = 30
SUITE_MAX_SECONDS = 120
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


PACKAGE, VERSION = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"), re.compile(r"[0-9][A-Za-z0-9.+!-]*")
OPEN = frozenset({"staging", "auditing", "awaiting", "cleaning"})  # nothing else may start on that skill meanwhile
ENDED = frozenset({"deployed", "rejected", "failed", "cancelled", "discarded"})  # a task's final stages
# In Aura's data folder: one file per running Aura process (`<run>.json`), locked by it while it runs,
# listing the test images it hasn't settled: {key: {"image", "state"}}, state "open" (an audit is using
# it) or "unsettled" (its removal is still to do). A file nobody holds belongs to a process that stopped.
TEST_IMAGE_RUNS = "workshop_test_images"
OWN_COPIES = "staged_edits.json"  # in Aura's data folder too: the copies of edited skills that Aura staged
# One lock file per test image (`<hash>.lock` in that folder), held by any Aura process from checking
# whether the image exists through building it, and while removing it: two processes never build the
# same image at once, and a removal never overlaps another's check or build (the user, 2026-12-12).
# A removal only tries it once (busy: tried again at the next start); an audit waits for it.
# Seconds an audit waits for another process's check and build of the same image: longer than the
# most that can take (an inspect, then the base and the skill image builds, each bounded).
IMAGE_LOCK_WAIT = 2 * INSPECT_TIMEOUT + 2 * BUILD_TIMEOUT + 300.0


# What each [host_inputs] source is, in the words of the audit card (skills.HOST_SOURCES).
HOST_SOURCE_WORDS = {"last_page_text": "the page's text, one part", "last_page_address": "the page's address",
                     "last_page_next_start": "where the page's next part starts",
                     "pages_read_addresses": "the addresses of the pages read"}


@dataclass
class Task:
    id: str
    skill: str
    kind: str = "skill"  # skill | skill_edit | agent | field_note | module | connection; `skill` kept for older clients' labels
    stage: str = "staging"  # staging -> auditing -> awaiting -> deployed | rejected | failed
    message: str = ""
    created: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    report: AuditReport | None = None
    worktree: Path | None = None
    branch: str = ""
    base: str = ""
    digest: str = ""
    digest_missing: str = ""  # why the digest is empty: "link", "size" or "empty" (evidence.digest)
    digest_exact: bool = False  # the digest can only be this content's: no NUL in a file, no __pycache__ beside it
    source_print: str = ""  # what was staged from its source, by quarantine.fingerprint
    digest_first: str = ""  # what the audit began with, when the files changed while it ran (then `digest` is what it ended with)
    pins: list[tuple[str, str]] = field(default_factory=list)  # every package in the image
    source: Path | None = None  # where the skill comes from (default: the Skills Inbox)
    test_image: str = ""  # the image its tests run in; removed if no approved skill or open audit uses it
    image_id: str = ""  # that image's immutable ID when its tests ran (R13); the approval binds only this one
    origin: dict[str, Any] | None = None  # set for Developer builds: engine, round, cost, specification
    again: bool = False  # an Audit again of an installed skill: its Inbox copy is Aura's own (audit_again)
    progress: int = 0  # 0–100: a phase estimate, not a claim that an uninterruptible process stopped
    phase: str = "Waiting to start"
    error: str = ""
    cancel_requested: threading.Event = field(default_factory=threading.Event, repr=False)
    note: field_notes.Change | None = None  # kind "field_note": the port's exact text before and after
    module: module_audit.Result | None = None  # kind "module": what was read, and what approving puts on the list
    proposal: str = ""  # kind "field_note": its proposal file's name, on every record of what became of it
    # kind "connection": a custom server on its Connection Card. `connection` is the card as the app is shown it;
    # `verdicts` the audit's word on each tool; `definitions` the server's own, as they were audited, by name
    # (each whole: what is approved is pinned from these, and they are never published).
    connection: dict[str, Any] | None = None
    verdicts: list[connection_audit.ToolVerdict] = field(default_factory=list)
    definitions: dict[str, dict[str, Any]] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        r = self.report
        return {"id": self.id, "skill": self.skill, "kind": self.kind, "stage": self.stage, "message": self.message,
                "created": self.created, "report": r.to_dict() if r else None, "origin": self.origin,
                "progress": self.progress, "phase": self.phase, "error": self.error or None,
                **({"connection": self.connection} if self.connection else {})}  # fmt: skip


class Workshop:
    def __init__(self, settings: Settings, manager: SkillManager, sandbox: Sandbox, audit: AuditLog,
                 run_suite: bool = True):  # fmt: skip
        self.settings = settings
        self.manager = manager
        self.sandbox = sandbox
        self.audit = audit
        self.agents = AgentRegistry(settings.agents_dir, settings.agents_inbox, audit, vault_dir=settings.vault_dir,
                                    approvals=settings.data_dir / "agents.json")
        self.modules = ModuleList(settings.data_dir / modules.FILE)
        self.run_suite = run_suite
        self.records: Any = None  # aura.lineage.Lineage, set where Aura is built (Security T4i-4)
        # Custom servers (Sprint 7 phase 2a), each set where Aura is built: the host that asks a server for its
        # list, the store approving writes to, whether a security hold is active (then nothing is approved), the
        # Keychain store (a server's pasted token is kept there and nowhere else, R6) and the masker, which is
        # told at once when a token is stored.
        self.mcp: Any = None
        self.pins: Any = None
        self.held: Callable[[], bool] = lambda: False
        self.secrets: Any = None
        self.masker: Any = None
        self.on_deployed: Callable[[], None] = lambda: None
        self.tasks: dict[str, Task] = {}
        self._one_at_a_time = threading.Lock()
        # Test images: decided under this lock, removed by Docker outside it; `_removing` holds an image
        # while its removal runs, so an audit that wants it waits for the removal and then builds it again.
        self._images = threading.Condition(threading.Lock())  # not reentrant: a nested use is a bug
        self._removing: set[str] = set()
        self._runs = settings.data_dir / TEST_IMAGE_RUNS
        self._run_file: Path | None = None  # this process's file, claimed when it first records an image
        self._run_fd: int | None = None
        self._mine: dict[str, dict[str, str]] = {}
        self._changed_audited: dict[str, str] = {}
        self._changed_waiting: dict[str, str] = {}
        self.trash_dir = platform_paths.removed_dir(settings.vault_dir)  # where a flagged original goes (clean_copy)
        self._cleaning = threading.Lock()
        self._changed_reconcile = threading.Lock()
        self._cleanup_orphaned_staging()
        self._remove_images_left_by_a_restart()

    # ── the inbox: skills waiting to be proposed ───────────────────────────────────────────

    def offer_repo_skills(self) -> list[str]:
        """Put each skill in Aura's repository that Aura doesn't have yet into the Skills Inbox,
        once per version, so it goes through the audit (2026-12-02: three skills were committed to
        the repo's skills/ folder and never reached the Inbox, the only way into Aura).

        Nothing is approved or loaded here: the Inbox is where the user starts the audit. A skill
        already live or already in the Inbox is left alone, and a version offered before (one the
        user returned, say) is not offered again. One exception: an approved skill whose live folder is gone
        was lost, so it is offered once more for each loss."""
        import hashlib
        import json

        source = self.settings.project_dir / "skills"
        record = self.settings.data_dir / "repo_skills_offered.json"
        try:
            offered = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            offered = {}
        added: list[str] = []
        if not source.is_dir() or source.is_symlink():
            return added
        try:
            real_folder(self.settings.vault_dir, self.settings.skills_inbox)
        except SkillError as error:
            self.audit.record("skill_offer_refused", reason=str(error))
            return added
        try:
            folders = sorted(p for p in source.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith((".", "_")))
        except OSError as error:
            with suppress(OSError):
                self.audit.record("skill_offer_refused", reason=f"Aura's own skills can't be listed: {error.strerror}")
            return added
        changed = False
        approved = self.manager.approvals()  # approved and gone from the Vault: lost, not returned by the user
        for folder in folders:
            lost = f"{folder.name}#lost"  # not a skill's name, so never mistaken for one
            if (self.settings.skills_dir / folder.name).exists():
                changed = offered.pop(lost, None) is not None or changed
            name = folder.name
            target = self.settings.skills_inbox / name
            if (self.settings.skills_dir / name).exists() or target.exists():
                continue
            try:
                if any(path.is_symlink() for path in folder.rglob("*")):
                    raise WorkshopError(f"'{name}' can't hold a link")
                read = read_skill(folder)  # once, following no link: what is judged here is what is offered
                manifest_of(name, read.files)
                digest = hashlib.sha256(b"".join(read.files[f] for f in ("skill.toml", "skill.py", "test_skill.py"))).hexdigest()
                if offered.get(name) == digest and (name not in approved or lost in offered):
                    continue
                with tempfile.TemporaryDirectory(prefix="aura-offer-") as private:
                    read.write(Path(private) / name)
                    self._into_inbox(Path(private) / name, target, "*.pyc")
            except (WorkshopError, SkillRefused, OSError) as error:  # never offered with something left out, and no reason to stop the start
                with suppress(OSError):
                    self.audit.record("skill_offer_refused", skill=name, reason=f"{error.strerror if isinstance(error, OSError) else error}"[:300])
                continue
            except (SkillError, SyntaxError):
                continue
            if name in approved:
                offered[lost] = digest
            offered[name] = digest
            added.append(name)
            self.audit.record("skill_offered_from_repo", skill=name)
        if added or changed:
            with suppress(OSError):  # unwritten, it only means that an offer is made again
                record.parent.mkdir(parents=True, exist_ok=True)
                record.write_text(json.dumps(offered, indent=1, sort_keys=True), encoding="utf-8")
        return added

    def inbox(self) -> list[dict[str, Any]]:
        inbox = self.settings.skills_inbox
        items, edits = [], self._changed_waiting  # one reading of it: a refresh replaces it whole
        for folder in sorted(p for p in inbox.iterdir() if p.is_dir() and not p.name.startswith(".")) if inbox.is_dir() else []:
            try:
                m = load_manifest(folder)
                items.append({"name": folder.name, "version": m["version"], "purpose": m["purpose"], "error": None})
            except (SkillError, OSError, SyntaxError) as e:
                items.append({"name": folder.name, "version": "", "purpose": "", "error": str(e)})
            if folder.name in edits:
                items[-1]["note"] = self._edit_note(folder.name)
        listed = {item["name"] for item in items}
        for skill in self.manager.scan() if set(edits) - listed else []:
            if skill.name in edits and skill.name not in listed and skill.status == "changed" and skill.manifest:  # undone since?
                items.append({"name": skill.name, "version": skill.manifest["version"], "purpose": skill.manifest["purpose"],
                              "error": None, "note": self._edit_note(skill.name)})
        return items

    def _edit_note(self, name: str) -> str:
        """What an edit of the installed copy that waits for its audit needs from the user."""
        steps = ["reject its card"] if self._open_task(name) else []
        candidate = self.settings.skills_inbox / name
        theirs = candidate.is_symlink() or candidate.is_dir() and (
            not self._in_inbox(name) or quarantine.fingerprint(candidate) != self._own_copies().get(name))
        if theirs:  # Aura's own copy of an earlier edit makes way by itself
            steps.append("take it out of the Skills Inbox folder")
        approval = self.manager.approvals().get(name) or {}
        if not steps and approval.get("exact") is not True and is_approved(self.settings.skills_dir / name, approval.get("digest")):
            return ("You approved this skill before Aura kept exact records, and her own copy of it has moved on, so it isn't in use. It has to be "
                    "audited once more: press Audit.")
        if not steps:
            return "You edited the installed copy, so it isn't in use. Press Audit to have your edit checked."
        return (f"You also edited the installed copy. To have that edit audited instead of this one, {', '.join(steps)} and press "
                "Audit. Approving this one moves your edit to the Trash.")

    def agent_inbox(self) -> list[dict[str, Any]]:
        """Manifest-only candidates awaiting the same Governor process as skills."""
        return self.agents.pending()

    def _unlinked(self, source: Path) -> None:
        """Refuse a candidate reached through a link. Asked before anything is written, and again when the
        copy is made, which may be long after: audits run one at a time."""
        if source.is_symlink():
            raise WorkshopError(f"'{source.name}' is a link, and a candidate must be a real folder")
        if source.is_relative_to(self.settings.vault_dir):
            try:
                real_folder(self.settings.vault_dir, source)
            except SkillError as error:
                raise WorkshopError(str(error)) from error

    def _plain_candidate(self, inbox: Path, name: str, kind: str) -> None:
        """Refuse anything but a plain name directly in the inbox, before a file is copied: a path could
        bring a folder from anywhere on the Mac into the Vault, and so could a link (2026-12-16)."""
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise WorkshopError(f"that isn't {'an' if kind == 'agent' else 'a'} {kind}'s name: use its folder's name, "
                                "in lowercase letters, digits and underscores")
        self._unlinked(inbox / name)

    # ── propose -> stage -> audit ──────────────────────────────────────────────────────────

    def propose(self, name: str, wait: bool = False, source: Path | None = None,
                origin: dict[str, Any] | None = None, kind: str = "skill", again: bool = False) -> Task:  # fmt: skip
        """Stage and audit a skill from the Skills Inbox or a Developer scratch workspace.

        Developer output is copied into the Inbox before the audit starts.  This is the only
        hand-off into the governed replacement path: the installed skill is never used as the
        audit source and therefore cannot be changed by a build before human approval.
        """
        inbox = self.settings.skills_inbox
        self._plain_candidate(inbox, name, "skill")
        if source is None:
            source = inbox / name
            if not source.is_dir():
                raise WorkshopError(f"there is no skill called '{name}' in the Skills Inbox")
        elif not source.is_dir():
            raise WorkshopError(f"there is no skill at {source}")
        else:
            self._unlinked(source)
            source = self._stage_developer_source(name, source, origin)
        if self._open_task(name) is not None:
            raise WorkshopError(f"'{name}' is already being reviewed")
        task = Task(id=self._new_id(), skill=name, kind=kind, source=source, origin=origin, again=again)
        with suppress(OSError):  # taken here too: a copy that then fails to be staged still makes way for the next
            task.source_print = quarantine.fingerprint(source)
        self.tasks[task.id] = task
        self.audit.record("skill_proposed", skill=name, task=task.id)
        if wait:
            self._run(task)
        else:
            threading.Thread(target=lineage.in_background("job:workshop", self._run), args=(task,), daemon=True).start()
        return task

    # ── modules the user asks for (module-allowlist-design.md, M4; governor/module_audit.py) ──

    _modules_lock = threading.Lock()  # one decision per card

    # ── custom servers (Sprint 7 phase 2a; connections/mcp_host.py, governor/connection_audit.py) ─────────

    _connections_lock = threading.Lock()  # one decision per card

    def connection_reviews(self, open_only: bool = True) -> list[Task]:
        """The reviews of custom servers, newest first: those still running or on their card, or all of them."""
        return sorted((t for t in self.tasks.values() if t.kind == "connection" and (not open_only or t.stage in OPEN)),
                      key=lambda t: t.created, reverse=True)

    def request_connection(self, server_id: str, name: str, url: str, token: str | None = None) -> Task:
        """Audit a custom server for its Connection Card. Only a person starts this, from Settings, Connections;
        no model has a tool for it. Nothing is sent until the id, the name and the address pass the rules that
        need no network; then the server is asked for its list of tools, and for nothing else."""
        server_id, name, url = server_id.strip(), " ".join(name.split()), url.strip()
        if self.mcp is None or self.pins is None:
            raise WorkshopError("custom servers aren't available in this Aura")
        if not name or len(name) > 60:
            raise WorkshopError("give the connection a name of up to 60 characters")
        if early := [f.message for f in connection_audit.preflight(server_id, name, url) if f.severity == "red"]:
            raise WorkshopError(early[0])
        with self._connections_lock:  # the look and the new task as one step: two quick adds are one review
            return self._start_connection(server_id, name, url, token)

    def _start_connection(self, server_id: str, name: str, url: str, token: str | None) -> Task:
        if any(t.skill == server_id for t in self.connection_reviews()):
            raise WorkshopError(f"{server_id} is already being reviewed")
        if self.secrets is not None:
            self.secrets.drop(server_id)  # no review of this id is open: a token held for one that never started is nobody's
        existing = self.pins.get(server_id)
        if existing is None:
            # An id with no connection has no token. One left by an earlier life is removed, and seen to be gone:
            # while it may still be there, nothing is asked under this id, or it would be sent before any card.
            found = self.secrets.forget(connection_token(server_id)) if self.secrets is not None else GONE
            if found == LEFT:
                raise WorkshopError(f"An old token is still kept under the id '{server_id}' and couldn't be removed from the "
                                    "Keychain. Give this server another id, or remove that entry in Keychain Access.")
            if found != GONE:
                raise WorkshopError("The Keychain can't be read now, so Aura can't tell whether an old token is kept under this "
                                    "id. Unlock the Keychain and check the server again.")
        elif mcp_host.parse_address(existing.url)[1:] != mcp_host.parse_address(url)[1:]:
            # A connection's token belongs to its host. Looking at the same id again asks that host only; another
            # address under this id would be sent the token before any card (both reviews, 2026-12-24).
            raise WorkshopError(f"'{server_id}' is the connection to {mcp_host.parse_address(existing.url)[1]}. "
                                "Remove it first, or give this server another id.")
        if token:  # held in memory for this review, its shape checked first; the Keychain gets it only on approval
            if self.secrets is None:
                raise WorkshopError("a token can't be kept in this Aura")
            try:
                self.secrets.hold(server_id, token)
            except SecretError as error:
                raise WorkshopError(str(error)) from None  # its words name the kind of value, never the value
        try:
            task = Task(id=self._new_id(), skill=server_id, kind="connection", stage="auditing")
            self.audit.record("connection_requested", connection=server_id, task=task.id)
            self.tasks[task.id] = task
        except BaseException:  # no review started: the token typed for it is dropped, not left under the id
            if self.secrets is not None:
                self.secrets.drop(server_id)
            raise
        if token and self.masker is not None:
            self.masker.refresh()  # masked from now, not from the masker's next look
        threading.Thread(target=lineage.in_background("job:workshop-connection", self._run_connection),
                         args=(task, server_id, name, url), daemon=True).start()
        return task

    def _run_connection(self, task: Task, server_id: str, name: str, url: str) -> None:
        try:
            self._checkpoint(task, 20, "Asking the server for its list of tools…")
            typed = self.secrets.held(server_id) if self.secrets is not None else None
            definitions = self.mcp.fetch(mcp_host.Server(id=server_id, name=name, url=url), token=typed)
            self._checkpoint(task, 80, "Reading every definition…")
            others = [r.id for r in self.pins.records() if r.id != server_id]  # its own id is free to it: a re-approval
            report, verdicts = connection_audit.audit(server_id, name, url, definitions, others)
            self.audit.record("connection_audited", connection=server_id, task=task.id, risk=report.risk,
                              blocked=report.blocked, tools=len(verdicts))
            task.report = report
            before = self.pins.get(server_id)  # a re-approval: what was approved, against what the server lists now
            has_token = bool(typed) or (self.secrets is not None and self.secrets.get(connection_token(server_id)) is not None)
            task.verdicts = verdicts
            usable = {v.name for v in verdicts if v.available}  # by name: an available tool's name is listed once
            task.definitions = {d["name"]: d for d in definitions if isinstance(d, dict) and d.get("name") in usable}
            task.connection = {"id": server_id, "name": name, "url": url, "host": mcp_host.parse_address(url)[1],
                               "credential": mcp_host.CREDENTIAL[has_token],
                               "tools": [v.public() for v in verdicts], "limit": connection_audit.MAX_CHOSEN,
                               "changes": mcp_host.changes(before.tools, definitions) if before is not None else []}
            task.progress, task.phase = 100, "Audit complete"
            task.message = "Blocked: see the findings." if report.blocked else "Ready for your review."
            task.stage = "awaiting"
        except AuditCancelled:
            task.stage, task.phase, task.message = "cancelled", "Cancelled", "Cancelled. Nothing was added."
            self._forget_token(server_id)
        except Exception as error:  # noqa: BLE001 — any failure ends the request, and nothing is added
            task.error = (str(error).strip() or type(error).__name__)[:1_200]
            task.stage, task.phase, task.message = "failed", "Failed", f"The audit couldn't finish: {task.error}"
            self._forget_token(server_id)

    def _forget_token(self, server_id: str) -> None:
        """A review ended with nothing approved: the token typed for it is dropped. It was never in the Keychain,
        and a connection of that id that is already approved keeps its own."""
        if self.secrets is not None:
            self.secrets.drop(server_id)

    def decide_connection(self, task_id: str, server_id: str, approve: bool, tools: Iterable[str] = ()) -> Task:
        """The user's answer on a Connection Card. Approving pins the tools they picked, from the definitions
        that were audited (the server is asked nothing more), and loads them at Aura's next turn."""
        task = self.tasks.get(task_id)
        if task is None or task.kind != "connection" or task.skill != server_id:
            raise WorkshopError("no such review of that connection")
        with self._connections_lock:
            if task.stage != "awaiting":
                raise WorkshopError(f"this task is {task.stage}, not awaiting a decision")
            assert task.report is not None and task.connection is not None
            found = task.connection
            if not approve:
                task.stage, task.message = "rejected", "Denied. Nothing was added."
                self._forget_token(server_id)
                try:
                    self.audit.record("connection_denied", connection=server_id, task=task.id)
                except OSError as error:
                    raise _not_recorded(f"The denial took effect: {server_id} wasn't added.", error) from error
                return task
            if self.held():
                raise WorkshopError("A security hold is active: no connection is approved until it is released.")
            if task.report.blocked:
                raise WorkshopError("a blocked connection can't be approved")
            try:
                chosen = connection_audit.choose(task.verdicts, tools)
            except ValueError as error:
                raise WorkshopError(str(error)) from error
            try:  # the store puts the approval on record before it saves: no connection loads without one
                self.pins.approve(server_id, found["name"], found["url"], [task.definitions[v.name] for v in chosen])
            except OSError as error:
                raise WorkshopError("the approval couldn't be saved. Nothing was added; decide again.") from error
            if self.secrets is not None and self.secrets.held(server_id) is not None:
                try:  # the token typed for this review is now the connection's
                    self.secrets.keep(server_id)
                except Exception as error:  # approved without its token: paused, and said, never half-working
                    self.pins.pause(server_id, "its token couldn't be kept in the Keychain. Add the server again with the token.")
                    self.secrets.drop(server_id)
                    task.stage, task.message = "failed", "Approved, but its token couldn't be kept, so it is paused. Add it again."
                    raise WorkshopError(task.message) from error
            self.mcp.forget(server_id)  # a session kept for the record this one replaces is another connection's
            task.stage, task.message = "deployed", "Approved. Its tools load at Aura's next turn, and each call asks first."
            self.on_deployed()
            return task

    def request_module(self, name: str, version: str = "", wait: bool = False) -> Task:
        """Audit a module for the approved list. Only a person starts this, from the Workshop; no model has a
        tool for it. Without a version it is one of Python's own, with one it is a package."""
        name, version = name.strip(), version.strip()
        if version:
            name = normalize(name)
            if not PACKAGE.fullmatch(name) or not VERSION.fullmatch(version) or name in sys.stdlib_module_names:
                raise WorkshopError("that isn't a package with an exact version, such as pypdf 7.1.1")
        elif name not in sys.stdlib_module_names or name.startswith("_"):
            raise WorkshopError("Python has no module of that name. For a package, give its version too.")
        try:
            allowed = self.modules.allowed()
        except ModuleListError as error:
            raise WorkshopError(str(error)) from error
        if allowed.package(name, version) if version else allowed.standard_module(name):
            raise WorkshopError(f"{name} is already on the approved list")
        label = f"{name} {version}".strip()
        if any(t.kind == "module" and t.skill == label and t.stage in OPEN for t in self.tasks.values()):
            raise WorkshopError(f"{label} is already being reviewed")
        task = Task(id=self._new_id(), skill=label, kind="module", stage="auditing")
        self.audit.record("module_requested", module=name, version=version, task=task.id)
        self.tasks[task.id] = task
        if wait:
            self._run_module(task, name, version)
        else:
            threading.Thread(target=lineage.in_background("job:workshop-module", self._run_module), args=(task, name, version), daemon=True).start()
        return task

    def _run_module(self, task: Task, name: str, version: str) -> None:
        try:
            self._checkpoint(task, 20, "Checking where it comes from and reading its files…")
            result = module_audit.audit_package(name, version) if version else module_audit.audit_standard(name)
            self._checkpoint(task, 95, "Finalizing the audit report…")
            report = AuditReport(skill=task.skill, purpose="A module for the approved list", findings=result.findings)
            passed = report.risk != "red"
            report.tests = [{"name": "module audit", "status": "passed" if passed else "failed"}]
            self.audit.record("module_audited", module=name, version=version, task=task.id, risk=report.risk,
                              blocked=report.blocked, sha256=result.sha256, licence=result.licence)
            task.module, task.report = result, report
            task.progress, task.phase = 100, "Audit complete"
            task.message = "Blocked: see the findings." if report.blocked else "Ready for your review."
            task.stage = "awaiting"
        except AuditCancelled:
            task.stage, task.phase, task.message = "cancelled", "Cancelled", "Cancelled. Nothing was added."
        except Exception as error:  # noqa: BLE001 — any failure ends the request, and nothing is added
            task.error = (str(error).strip() or type(error).__name__)[:1_200]
            task.stage, task.phase, task.message = "failed", "Failed", f"The audit couldn't finish: {task.error}"

    def _decide_module(self, task: Task, approve: bool) -> Task:
        with self._modules_lock:
            if task.stage != "awaiting":
                raise WorkshopError(f"this task is {task.stage}, not awaiting a decision")
            assert task.report is not None and task.module is not None
            found = task.module
            facts = {"module": found.name, "version": found.version, "task": task.id, "sha256": found.sha256}
            if not approve:
                task.stage, task.message = "rejected", "Rejected. Nothing was added."
                try:
                    self.audit.record("module_denied", **facts)
                except OSError as error:
                    raise _not_recorded(f"The rejection took effect: {task.skill} wasn't added.", error) from error
                return task
            if task.report.blocked:
                raise WorkshopError("a blocked module can't be added to the list")
            try:  # on record first: no module is ever on the list without its approval in the log
                self.audit.record("module_approved", **facts, imports=found.imports, licence=found.licence)
            except OSError as error:
                raise WorkshopError("the approval couldn't be recorded. Nothing was added; decide again.") from error
            try:
                if found.version:
                    self.modules.add_package(found.name, found.version, found.imports, found.licence, found.sha256)
                else:
                    self.modules.add_standard(found.name)
            except (ModuleListError, OSError) as error:
                task.stage, task.message = "failed", f"Approved, but it couldn't be added: {error}"
                with suppress(OSError):
                    self.audit.record("module_not_added", **facts, reason=str(error)[:200])
                raise WorkshopError(task.message) from error
            task.stage, task.message = "deployed", "Approved. It is on the list. Reject the skill's blocked card, then audit the skill again."
            return task

    # ── field notes in the Claude Code skill ports (F7; governor/field_notes.py) ────────────

    _notes_lock = threading.Lock()  # one pass over the proposals at a time (two polls can overlap)

    def propose_field_note(self, port: str, add: str = "", remove: list[int] | None = None,
                           source: Path | None = None) -> Task:
        """Audit one change to a port's Field notes and put it on an Audit Card. The server reads
        the port from the checkout itself, so what is audited and shown is the file as it is, not
        what a caller says it is. Nothing is written in the repository, now or on approval."""
        try:
            before = field_notes.read_port(self.settings.project_dir, port)  # no link followed on the way
            item = field_notes.change(port, before, add, remove)
        except field_notes.FieldNoteError as error:
            raise WorkshopError(str(error)) from error
        except (OSError, UnicodeError) as error:
            raise WorkshopError(f"there is no Claude Code skill port called '{port[:40]}' that can be read") from error
        if any(t.kind == "field_note" and t.skill == port and t.stage == "awaiting" for t in self.tasks.values()):
            raise NoteWaiting(f"a field note for '{port}' is already waiting on its card")
        # The section a change starts from must be the approved one (code review, 2026-12-09): a
        # hand-typed entry already in the file would otherwise ride into the approved section
        # unjudged, and a second approval before the first is applied would silently replace it.
        problem = field_notes.port_problem(port, before, field_notes.evidence(self.audit))
        if problem:
            raise (NoteWaiting if field_notes.WAITING_APPLY in problem else WorkshopError)(problem)
        findings = field_notes.audit(item)
        passed = not field_notes.blocked(findings)
        report = AuditReport(skill=port, purpose="A field note for this Claude Code skill port", findings=findings,
                             tests=[{"name": "field-note audit", "status": "passed" if passed else "failed"}])
        task = Task(id=self._new_id(), skill=port, kind="field_note", stage="awaiting", report=report,
                    digest=item.digest, note=item, source=source, proposal=source.stem if source is not None else "",
                    progress=100, phase="Audit complete",
                    message="Blocked: see the findings." if report.blocked else "Ready for your review.")
        # Recorded first, shown second: a card never exists without its audit on record (Aura's
        # fourth review, 2026-12-09). If the record can't be written, nothing is published.
        self.audit.record(field_notes.AUDITED, port=port, task=task.id, digest=item.digest, blocked=report.blocked,
                          proposal=task.proposal)
        self.tasks[task.id] = task
        return task

    def _note_outcomes(self) -> dict[str, str] | None:
        """Each proposal file's recorded end, by its name: approved, denied or refused. The file's
        name is its identity, and it is on every such record, so a proposal whose file outlived its
        decision is recognized after a restart too. Read only from a log that verifies. None when a
        log exists but doesn't verify: what was decided can't be known, so nothing is read as new
        (Aura's fifth review). With no log at all, nothing was ever decided; a log that can't be
        looked at raises (Aura's sixth review)."""
        log_entries = field_notes.evidence(self.audit)
        if log_entries is None:
            if field_notes.present(self.audit.path):  # raises when it can't be looked at: the poll waits
                return None
            log_entries = []
        ends = (field_notes.APPROVED, field_notes.DENIED, "skill_note_refused")
        return {e["proposal"]: e["event"] for e in log_entries
                if e.get("event") in ends and isinstance(e.get("proposal"), str) and e["proposal"]}

    def collect_field_notes(self) -> list[Task]:
        """Proposals left by `scripts/field-notes.py propose` in the data folder: each becomes a card,
        waits its turn, or is dropped with the reason audited. A proposal names a port and words;
        the bytes are read here. Its file stays until its card is decided, so a server restart shows
        the card again; one that must wait (another card for that port, or an approved change not
        yet applied) stays queued. An approved note's card closes once its change is in the file.
        Never raises: this runs inside the task listing."""
        folder = self.settings.data_dir / "field-notes" / "proposals"
        made = []
        with self._notes_lock:
            for task in list(self.tasks.values()):
                if task.kind == "field_note" and task.stage == "approved" and task.note is not None:
                    try:
                        now = field_notes.read_port(self.settings.project_dir, task.note.port)
                    except (OSError, UnicodeError):
                        continue
                    if field_notes.section_hash(now) == field_notes.section_hash(task.note.after):
                        task.stage, task.message = "deployed", "Approved and applied."
            for task in list(self.tasks.values()):  # a decided card whose file wouldn't go: try again
                if task.kind == "field_note" and task.stage != "awaiting" and task.source is not None:
                    self._drop_proposal(task)
            # A file is tied to its card for as long as the file exists, decided or not, so a proposal
            # that survived its cleanup is never read as a new one (Aura's third review, 2026-12-09).
            carded = {t.source for t in self.tasks.values() if t.kind == "field_note" and t.source is not None}
            try:
                fresh = [path for path in sorted(folder.glob("*.json")) if path not in carded] if folder.is_dir() else []
                outcomes = self._note_outcomes() if fresh else {}
            except Exception:  # noqa: BLE001 — the folder or the log can't be read now: nothing is lost, try next time
                return made
            if outcomes is None:  # a log that doesn't verify: every proposal waits, none is carded or dropped
                log.warning("field-note proposals wait: the audit log doesn't verify")
                return made
            for path in fresh:
                if path.stem in outcomes:
                    # Decided or refused already, on record; only the file is left (its removal failed,
                    # perhaps before a restart). It is never carded again (Aura's fourth review).
                    self._unlink_quietly(path)
                    continue
                keep = True  # unless it is refused for good, on record
                try:
                    if path.is_symlink() or path.stat().st_size > 4_000:
                        raise ValueError("not a proposal")
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    remove = raw.get("remove") or [] if isinstance(raw, dict) else None
                    if not isinstance(raw, dict) or not isinstance(raw.get("port"), str) or not isinstance(
                            raw.get("add", ""), str) or not (isinstance(remove, list) and all(type(n) is int for n in remove)):
                        raise ValueError("not a proposal")
                    made.append(self.propose_field_note(raw["port"], raw.get("add", ""), remove, source=path))
                except NoteWaiting:
                    pass  # its turn comes: after the open card, or after `apply`
                except (WorkshopError, ValueError, RecursionError) as error:
                    try:  # refused for what it is; dropped only once that is on record
                        self.audit.record("skill_note_refused", file=path.name[:80], proposal=path.stem,
                                          reason=str(error)[:300])
                        keep = False
                    except Exception:  # noqa: BLE001 — not recorded: the proposal stays for the next pass
                        log.warning("a refused field-note proposal couldn't be recorded: %s", path.name)
                except Exception:  # noqa: BLE001 — a failing read or log write: the proposal stays and is tried again
                    log.warning("a field-note proposal couldn't be read or recorded yet: %s", path.name)
                if not keep:
                    self._unlink_quietly(path)
        return made

    @staticmethod
    def _unlink_quietly(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("a field-note proposal file couldn't be removed yet: %s", path.name)

    def _after_failed_record(self, task: Task) -> tuple[str, str]:
        """The card's stage after a decision's record raised. The write may still have landed, so
        the log is asked before the card is opened again (Aura's fourth review): a decision on
        record stands; none on record means none was made; a log that can't be read ends the card."""
        entries_ = field_notes.evidence(self.audit)
        if entries_ is None:
            return "failed", "The decision's record couldn't be confirmed. Propose the note again."
        for entry in entries_:
            if entry.get("task") == task.id and entry.get("event") == field_notes.APPROVED:
                return "approved", task.message
            if entry.get("task") == task.id and entry.get("event") == field_notes.DENIED:
                return "rejected", "Denied. Nothing was written."
        return "awaiting", "The decision couldn't be recorded. Nothing changed; decide again."

    def _decide_field_note(self, task: Task, approve: bool) -> Task:
        """One decision per card: two requests at once (an Approve and a Deny) can't both record one."""
        with self._notes_lock:
            if task.stage != "awaiting":
                raise WorkshopError(f"this task is {task.stage}, not awaiting a decision")
            return self._decide_field_note_locked(task, approve)

    def _decide_field_note_locked(self, task: Task, approve: bool) -> Task:
        assert task.note is not None and task.report is not None
        item = task.note
        if not approve:
            # The stage first, in every branch: once a decision is on record the card can't be
            # awaiting, whatever fails afterwards (Aura's second review, 2026-12-09).
            task.stage, task.message = "rejected", "Denied. Nothing was written."
            try:
                self.audit.record(field_notes.DENIED, port=item.port, task=task.id, digest=item.digest,
                                  proposal=task.proposal)
            except Exception:  # as for an approval: a decision that isn't on record wasn't made
                task.stage, task.message = self._after_failed_record(task)
                raise
            self._drop_proposal(task)
            return task
        if task.report.blocked:
            raise WorkshopError("a blocked field note can't be approved")
        try:  # the approval covers these exact bytes: a port that changed since the audit isn't the one shown
            now = field_notes.read_port(self.settings.project_dir, item.port)
        except (OSError, UnicodeError):
            now = None
        if now != item.before:
            task.stage, task.message = "failed", "The port changed after the audit. Propose the note again."
            try:
                self.audit.record("skill_note_refused", file=item.port, proposal=task.proposal,
                                  reason="the port changed after the audit")
            except Exception:  # noqa: BLE001 — the card is ended either way; its file goes at the next pass
                log.warning("a field note ended because its port changed, and that couldn't be recorded")
            self._drop_proposal(task)
            raise WorkshopError(task.message)
        # Its own stage, not "deployed": nothing was installed, and the card stays in view with the
        # command to run until the change is in the file (collect_field_notes closes it then). Set
        # before the approval is recorded: if the record fails the card is put back, and once it
        # is written nothing after it can leave the card awaiting a second decision.
        task.stage = "approved"
        task.message = (f"Approved. Aura wrote nothing: run `uv run python scripts/field-notes.py apply {item.port}` "
                        "in the repository to write it.")
        try:
            self.audit.record(field_notes.APPROVED, port=item.port, task=task.id, digest=item.digest,
                              section=field_notes.section_hash(item.after),
                              section_before=field_notes.section_hash(item.before),
                              add=item.add, remove=list(item.remove), dated=item.dated, proposal=task.proposal)
        except Exception:
            task.stage, task.message = self._after_failed_record(task)
            raise
        self._drop_proposal(task)
        return task

    def _drop_proposal(self, task: Task) -> None:
        """Remove a decided card's proposal file. Never raises: a file that won't go is dropped by
        the next pass, and must not undo or repeat the decision just made."""
        folder = self.settings.data_dir / "field-notes" / "proposals"
        if task.source is None:
            return
        try:
            if task.source.parent == folder:
                task.source.unlink(missing_ok=True)
        except OSError:
            # The card keeps its file's name, so the next pass ties the file to this decided card
            # and tries again, and never makes a new card from it.
            log.warning("a decided field note's proposal file couldn't be removed yet: %s", task.source)
            return
        task.source = None

    def _open_task(self, name: str, agent: bool = False) -> Task | None:
        """The audit or decision still open on this skill, or on the agent of that name."""
        kinds = ("agent",) if agent else ("skill", "skill_edit")
        return next((t for t in self.tasks.values() if t.skill == name and t.kind in kinds and t.stage in OPEN), None)

    def reconcile_changed_skills(self) -> None:
        """Notice the installed skills edited outside Aura, for the inbox to show. Each is already out of use,
        because it isn't what was approved. Nothing is copied and no audit starts here: opening the Workshop
        isn't a decision, pressing Audit is (the user, 2026-12-16; Aura's review)."""
        with self._changed_reconcile:
            self._notice_edits()

    def _notice_edits(self) -> None:
        """With `_changed_reconcile` held."""
        with LIVE_SKILLS:
            self._recover_aside()
        noticed, waiting = self._changed_waiting, {}
        with LIVE_SKILLS:  # never while a savepoint copies that folder
            without_finders_files(self.settings.skills_dir)
        without_finders_files(self.settings.agents_dir)
        for skill in self.manager.scan():
            if skill.status != "changed":
                continue
            if task := self._open_task(skill.name):
                staged = task.worktree / "skills" / skill.name if task.worktree else None
                if skill.name not in noticed and (task.stage != "awaiting" or staged is None or not staged.is_dir()
                                                  or quarantine.same(staged, skill.path, but_version="skill.toml")):
                    continue  # its card is about this edit, or is still being made
            elif self._in_inbox(skill.name) and quarantine.same(self.settings.skills_inbox / skill.name, skill.path,
                                                               but_version="skill.toml"):
                continue  # the copy of this edit is there, as after a rejected card
            waiting[skill.name] = skill.digest
            if noticed.get(skill.name) != skill.digest:
                self.audit.record("skill_changed_waiting", skill=skill.name, digest=skill.digest[:12])
        self._changed_waiting = waiting  # at once: the inbox is read without the lock

    def _in_inbox(self, name: str) -> bool:
        """Whether a real folder of that name waits in the inbox: one reached through a link is never read."""
        candidate = self.settings.skills_inbox / name
        try:
            self._unlinked(candidate)
        except WorkshopError:
            return False
        return candidate.is_dir()

    def audit_again(self, name: str, wait: bool = False) -> Task:
        """The user pressed Audit again on an installed skill. Only a person starts this, from the Workshop;
        no model has a tool for it. It is for a skill that is approved, switched on and unchanged, whose
        approval should be made again: one made before the image ID was recorded can't be used by the
        crew's run_skill (R13). A copy of exactly the approved bytes goes to the Skills Inbox and takes the
        ordinary path: the audit, its card, the user's decision. Until that decision the approval, the
        switch and the live files stay as they are, and a card that isn't approved leaves them so and takes
        Aura's copy out of the Inbox again. The audit itself is on record either way: the provenance check
        (scripts/skill-provenance.py) reads the newest audit of this content, a rejected one included."""
        inbox = self.settings.skills_inbox
        candidate = inbox / name
        with self._changed_reconcile:
            self._plain_candidate(inbox, name, "skill")
            skill = next((s for s in self.manager.scan() if s.name == name), None)
            if skill is None or skill.status != "approved":
                raise WorkshopError(f"'{name}' isn't an installed skill that is approved and unchanged, "
                                    "so there is nothing to audit again")
            if not skill.loaded:  # switched off or flagged: its approval isn't made again behind that
                raise WorkshopError(f"switch '{name}' on before auditing it again")
            if self._open_task(name) is not None:
                raise WorkshopError(f"'{name}' is already being reviewed")

            def exact(copy: Path) -> None:  # the candidate is the approved content, or there is none
                if evidence.digest(copy)[:2] != (skill.digest, True):
                    raise WorkshopError(f"'{name}' changed while it was being copied; try again")

            def failed(error: OSError) -> WorkshopError:
                return WorkshopError(f"'{name}' couldn't be audited again, and nothing was changed: "
                                     f"{error.strerror or type(error).__name__}")

            try:
                # A copy an earlier Audit again left (its card ended with a restart) is Aura's own, and goes.
                if candidate.exists() and not self._put_away_own_copy(name, candidate):
                    raise WorkshopError(f"the Skills Inbox already contains a candidate for '{name}': audit that one")
                self._unlinked(skill.path)
                self._into_inbox(skill.path, candidate, "__pycache__", ".DS_Store", finish=exact)
            except OSError as error:
                raise failed(error) from error
            self._remember_own_copy(name, candidate)
            try:
                self.audit.record("skill_audit_again", skill=name, digest=skill.digest[:12])
                return self.propose(name, wait=wait, again=True)
            except (OSError, WorkshopError) as error:  # no card: the copy made for it doesn't stay
                self._drop_own_copy(name)
                raise (failed(error) if isinstance(error, OSError) else error) from error

    def _drop_own_copy(self, name: str) -> None:
        """Take out of the Inbox the copy Aura put there for an Audit again, only while it is still exactly
        that copy: nothing the user put in the Inbox, or changed there, is ever removed."""
        candidate = self.settings.skills_inbox / name
        try:
            if self._really_ours(candidate) and quarantine.fingerprint(candidate) == self._own_copies().get(name):
                shutil.rmtree(candidate)
        except OSError:
            log.warning("the copy made to audit '%s' again couldn't be removed from the Skills Inbox", name)

    def start_audit(self, name: str, wait: bool = False) -> Task:
        """The user pressed Audit on a row of the Skills Inbox. An edit of the installed copy is copied into the
        inbox now, with a higher version, unless another candidate waits there: then that one is audited."""
        with self._changed_reconcile:
            self._plain_candidate(self.settings.skills_inbox, name, "skill")
            try:
                self._notice_edits()
            except OSError as error:
                raise WorkshopError(f"the installed skills couldn't be looked at, so no audit was started: {error.strerror or error}") from error
            candidate = self.settings.skills_inbox / name
            if (name in self._changed_waiting and self._open_task(name) is None
                    and (not candidate.is_dir() or self._put_away_own_copy(name, candidate))):
                live = self.settings.skills_dir / name
                try:
                    self._unlinked(live)
                    candidate = self._stage_developer_source(name, live, {"improve": True})
                    self._remember_own_copy(name, candidate)
                    task = self.propose(name, wait=wait, source=candidate, kind="skill_edit")
                except (OSError, SkillError, WorkshopError) as error:
                    with suppress(OSError):  # a full drive fails this too, and the reason matters more
                        self.audit.record("skill_changed_candidate_failed", skill=name, error=str(error)[:300])
                    raise WorkshopError(f"your edit of '{name}' couldn't be audited: {error}") from error
                self._changed_audited[name] = self._changed_waiting[name]
                self._changed_waiting = {k: v for k, v in self._changed_waiting.items() if k != name}
                with suppress(OSError):  # the audit has started, and has its own entries
                    self.audit.record("skill_changed_candidate_staged", skill=name,
                                      digest=self._changed_audited[name][:12], task=task.id)
                return task
            return self.propose(name, wait=wait)

    def _put_away_own_copy(self, name: str, candidate: Path) -> bool:
        """Move the copy Aura staged of an earlier edit out of a later edit's way, into the Trash. Nothing
        else in the inbox is ever moved: a candidate the user put there, or a clean copy, is theirs, and the
        answer is False. WorkshopError when Aura's own can't be moved: auditing it would pass over the edit."""
        try:
            if quarantine.fingerprint(candidate) != self._own_copies().get(name):
                return False
        except OSError:
            return False
        try:
            self._trash(candidate, name, "replaced")
        except OSError as error:
            raise WorkshopError(f"the copy of your earlier edit of '{name}' couldn't be moved from the Skills Inbox to the Trash, so "
                                f"no audit was started: {error.strerror or type(error).__name__}") from error
        return True

    def _own_copies(self) -> dict[str, str]:
        """The copies Aura staged of edited skills, by fingerprint: {skill: fingerprint}."""
        try:
            found = json.loads((self.settings.data_dir / OWN_COPIES).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    def _remember_own_copy(self, name: str, candidate: Path) -> None:
        path = self.settings.data_dir / OWN_COPIES
        try:
            found = self._own_copies() | {name: quarantine.fingerprint(candidate)}
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".tmp")
            part.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
            os.replace(part, path)
        except OSError:  # it only means that a later edit waits, and the inbox says so
            log.warning("the copy of an edited skill couldn't be remembered: %s", name)

    def _wrote(self, folder: Path, place: Path) -> None:
        """Security T4i-4: the files in `folder`, about to be published at `place` in the Vault, are the
        output of the work running now when that is a build or a conversation. The user's own action,
        Aura's start-up offer and an audit's own thread name no holder and record nothing: what they
        copy is already in the Vault, byte for byte, and a hold follows the bytes. Raises WorkshopError
        when it can't be saved: nothing is published."""
        who = lineage.current()
        if self.records is None or who is None:
            return
        files = [(place / path.relative_to(folder), hashlib.sha256(data).hexdigest())
                 for path in sorted(folder.rglob("*")) if path.is_file() and not path.is_symlink()
                 and (data := path.read_bytes())]
        try:
            self.records.wrote_many(who, files)
        except OSError as error:
            raise WorkshopError("The copy couldn't be recorded, so nothing was written.") from error

    def _into_inbox(self, source: Path, place: Path, *leave_out: str, finish: Callable[[Path], None] = lambda copy: None) -> None:
        """Copy a skill to its place in the Skills Inbox, whole or not at all. It is made in a hidden folder of
        Aura's own, and only that is ever removed: a candidate that arrives meanwhile is never touched. Links
        aren't followed, and a folder that holds one is refused (Aura, entry round 3)."""
        taken = f"the Skills Inbox already contains a candidate for '{place.name}'"
        if any(path.is_symlink() for path in source.rglob("*")):
            raise WorkshopError(f"'{place.name}' can't hold a link")
        place.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".offering-", dir=place.parent) as making:
            copy = Path(making) / place.name  # by its own name, which its manifest must match
            shutil.copytree(source, copy, symlinks=True, ignore=shutil.ignore_patterns(*leave_out), copy_function=fresh_copy)
            if any(path.is_symlink() for path in copy.rglob("*")):  # one that appeared since
                raise WorkshopError(f"'{place.name}' can't hold a link")
            finish(copy)
            self._wrote(copy, place)
            try:
                place.mkdir()  # claims the name, or finds it taken
            except FileExistsError as error:
                raise WorkshopError(taken) from error
            try:
                copy.rename(place)  # replaces the empty folder made just now, and never one that holds anything
            except OSError as error:
                with suppress(OSError):
                    place.rmdir()  # only while it is still empty
                if place.exists():
                    raise WorkshopError(taken) from error
                raise

    def _stage_developer_source(self, name: str, source: Path,
                                origin: dict[str, Any] | None) -> Path:
        """Copy Developer output to the Inbox and version an installed-skill replacement.

        The copy happens before the Governor creates its shadow project.  A failed audit or a
        rejected card can therefore never have modified the live skill.  Improvements receive a
        deterministic minor-version bump, regardless of what version the model left in its
        scratch manifest.
        """
        # New-skill Developer builds retain the historical scratch-source path.  The governed
        # replacement rule applies to edits of an installed skill; a new skill already has no
        # live version to protect and its passing audit card is still required before deployment.
        if not (origin and origin.get("improve")):
            return source

        inbox = self.settings.skills_inbox
        destination = inbox / name
        self._unlinked(destination)
        if source.resolve() == destination.resolve():
            return source
        if source.is_symlink():
            raise WorkshopError("Developer skill output cannot be a symbolic link")
        if destination.exists():
            raise WorkshopError(f"the Skills Inbox already contains a candidate for '{name}'")
        version = ""

        def finish(copy: Path) -> None:
            nonlocal version
            self._bump_improvement_version(name, copy)
            # Validate the copy before it can become an Inbox card.  The Governor repeats this
            # check in its isolated shadow project; this early check only prevents a malformed
            # hand-off from being mistaken for a pending candidate.
            version = load_manifest(copy)["version"]
        self._into_inbox(source, destination, "__pycache__", ".DS_Store", finish=finish)
        self.audit.record("skill_candidate_staged", skill=name, improved=True, version=version)
        return destination

    def _bump_improvement_version(self, name: str, candidate: Path) -> None:
        live = self.settings.skills_dir / name
        try:
            installed = load_manifest(live)
            current = installed["version"]
            match = SEMVER.fullmatch(current)
            if match is None:
                raise WorkshopError(f"installed skill '{name}' has an invalid version: {current}")
            major, minor, _ = (int(part) for part in match.groups())
            next_version = f"{major}.{minor + 1}.0"
            text = (candidate / "skill.toml").read_bytes().decode("utf-8")  # with its own line endings
            updated, count = re.subn(r'(?m)^(\s*version\s*=\s*)(["\'])([^"\']+)(["\'])(\s*(?:#.*)?)$',
                                     rf'\g<1>"{next_version}"\g<5>', text, count=1)
            if count != 1:
                raise WorkshopError("the improved skill manifest has no editable version field")
            (candidate / "skill.toml").write_bytes(updated.encode("utf-8"))
        except (SkillError, OSError, SyntaxError) as e:
            raise WorkshopError(f"couldn't version the improved skill '{name}': {e}") from e

    def _new_id(self) -> str:
        """A task's name, and its staging folder's: never one that any task, folder or kept evidence has."""
        kept = self.settings.audit_log.parent / evidence.FOLDER
        while True:
            found = uuid.uuid4().hex
            if found not in self.tasks and not (self.settings.staging_dir / found).exists() and not any(kept.glob(f"*-{found}.json.gz")):
                return found

    def propose_agent(self, name: str, wait: bool = False) -> Task:
        """Stage a Workstation agent manifest.  It never imports executable agent state."""
        self._plain_candidate(self.settings.agents_inbox, name, "agent")
        source = self.settings.agents_inbox / name
        if not source.is_dir():
            raise WorkshopError(f"there is no agent called '{name}' in the Agent Inbox")
        if source.is_symlink():
            raise WorkshopError("agent candidates cannot be symbolic links")
        if self._open_task(name, agent=True) is not None:
            raise WorkshopError(f"agent '{name}' is already being reviewed")
        task = Task(id=self._new_id(), skill=name, kind="agent", source=source)
        self.tasks[task.id] = task
        self.audit.record("agent_proposed", agent=name, task=task.id)
        if wait:
            self._run(task)
        else:
            threading.Thread(target=lineage.in_background("job:workshop", self._run), args=(task,), daemon=True).start()
        return task

    def _run(self, task: Task) -> None:
        with self._one_at_a_time:
            try:
                self._checkpoint(task, 2, "Preparing an isolated shadow project…")
                self._stage(task)
                self._checkpoint(task, 15, "Starting the Security Governor's checks…")
                task.stage = "auditing"
                task.report = self._audit(task)
                event = "agent_audited" if task.kind == "agent" else "skill_audited"
                self.audit.record(event, **({"agent": task.skill} if task.kind == "agent" else {"skill": task.skill}),
                                  task=task.id, risk=task.report.risk, blocked=task.report.blocked,
                                  **self._evidence(task))
                # Only now can it be decided: nothing is approved whose audit isn't in the log (Aura, T1c round 4).
                task.progress, task.phase = 100, "Audit complete"
                task.message = ("Blocked: see the findings." if task.report.blocked
                                else "Ready for your review.")  # fmt: skip
                task.stage = "awaiting"
            except AuditCancelled:
                task.stage, task.phase = "cancelled", "Cancelled"
                task.message = "Cancelled. Nothing was installed."
                self._record_end(task, "cancelled")
                self._cleanup(task)
                self._ended_unapproved(task)
                self._drop_test_image(task)
            except Exception as e:  # noqa: BLE001: any failure ends the task safely
                detail = str(e).strip() or type(e).__name__
                failed_phase = task.phase
                task.stage, task.phase, task.error = "failed", "Failed", detail[:1_200]
                task.message = f"The audit couldn't finish during {failed_phase.lower()}: {task.error}"
                self._record_end(task, "failed", error=task.error, progress=task.progress)
                self._cleanup(task)
                self._ended_unapproved(task)
                self._drop_test_image(task)

    def _record_end(self, task: Task, how: str, **fields: Any) -> None:
        """An audit that ended without a verdict, in the audit log. On a full drive that can fail as well: then the
        task says so, and the cleanup still runs, which is what frees the drive (Aura, T1c round 5)."""
        try:
            self.audit.record(f"{task.kind}_audit_{how}", **{task.kind: task.skill}, task=task.id, **fields)
        except OSError as error:
            log.warning("an audit's end couldn't be recorded: %s", error)
            task.message += f" The audit log has no entry of this: {error}"

    def _evidence(self, task: Task) -> dict[str, Any]:
        """What the audit log keeps of an audit beside its verdict: the digest, the counts, and the hash of
        the whole report, which goes into one compressed file (T1c). It changes no decision: evidence
        that can't be written is named in the entry, and the audit stands."""
        assert task.report is not None
        found = evidence.summary(task.report, task.digest) | {"digest_exact": task.digest_exact}
        if task.digest_missing:
            found["digest_missing"] = task.digest_missing
        if task.digest_first:
            found["digest_first"] = task.digest_first
        try:
            record = {"task": task.id, "kind": task.kind, **found, "report": task.report.to_dict()}
            return found | evidence.write(self.settings.audit_log.parent / evidence.FOLDER,
                                          f"{task.skill}-{task.id}", self.audit.masker.mask_value(record))
        except (OSError, ValueError, TypeError) as error:
            log.warning("an audit's evidence couldn't be written: %s", type(error).__name__)
            return found | {"evidence_error": type(error).__name__}

    def _stage(self, task: Task) -> None:
        self._checkpoint(task, 5, "Creating an isolated shadow project…")
        name = task.skill
        task.worktree = self.settings.staging_dir / task.id
        self._unlinked(task.worktree)  # before anything there is removed or written
        if task.worktree.exists():
            shutil.rmtree(task.worktree)
        folder = "agents" if task.kind == "agent" else "skills"
        inbox = self.settings.agents_inbox if task.kind == "agent" else self.settings.skills_inbox
        dest = task.worktree / folder / name
        self._unlinked(task.source or inbox / name)
        self._wrote(task.source or inbox / name, dest)
        shutil.copytree(task.source or inbox / name, dest, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"), copy_function=fresh_copy)  # fmt: skip
        task.source_print = quarantine.fingerprint(dest)
        self._checkpoint(task, 12, "Recording the proposed skill for review…")

    def _audit(self, task: Task) -> AuditReport:
        """Every check reads one private copy, outside the Vault and deleted when the audit ends. The staging
        folder can change and change back between two checks, and no digest taken there would show it (Aura, T1c
        round 3). An approval still installs from staging, and only what has this copy's digest."""
        assert task.worktree is not None
        without_finders_files(task.worktree)  # Finder may have written one into the staging folder, which is in the Vault
        with tempfile.TemporaryDirectory(prefix="aura-audit-") as private:  # only the user can open it
            copy = Path(private) / "shadow"
            shutil.copytree(task.worktree, copy, symlinks=True)
            report = self._audit_agent(task, copy) if task.kind == "agent" else self._audit_skill(task, copy)
        if not report.blocked:  # the tests and the suite can take minutes: say now that staging changed, not at the approval
            staged = task.worktree / ("agents" if task.kind == "agent" else "skills") / task.skill
            without_finders_files(staged)
            self._as_scanned(task, report, staged)
        return report

    def _audit_skill(self, task: Task, wt: Path) -> AuditReport:
        name = task.skill
        assert task.worktree is not None
        staged = task.worktree / "skills" / name
        report = AuditReport(skill=name)
        add = report.findings.append
        # Before any gate can stop it, so a rejected or red audit names its content too (T1c).
        task.digest, task.digest_exact, task.digest_missing = evidence.digest(wt / "skills" / name)

        self._checkpoint(task, 20, "Checking the proposed change's scope…")
        changed = [p.relative_to(wt).as_posix() for p in wt.rglob("*") if p.is_file() or p.is_symlink()]
        protected = [p for p in changed if any(p == item or p.startswith(item) for item in PROTECTED)]
        if protected:
            add(Finding("protected", "reject", "touches Aura's protected core", ", ".join(protected)))
            return report
        outside = [p for p in changed if not p.startswith(f"skills/{name}/")]
        if outside:
            add(Finding("write-scope", "reject", "contains files outside the skill's own folder",
                        ", ".join(outside[:10])))
            return report
        add(Finding("write-scope", "pass", f"only skills/{name}/ are staged ({len(changed)} files)"))
        add(Finding("protected", "pass", "the read-only source checkout is untouched"))

        folder = wt / "skills" / name
        self._checkpoint(task, 28, "Reading every file in quarantine…")
        report.findings += quarantine.scan(folder)

        self._checkpoint(task, 32, "Validating the skill manifest…")
        try:
            manifest = load_manifest(folder)
        except (SkillError, SyntaxError, ValueError, OSError, RecursionError) as e:
            add(Finding("manifest", "reject", f"invalid skill: {e}"))
            return report
        report.version, report.purpose = manifest["version"], manifest["purpose"]
        add(Finding("manifest", "pass", f"valid manifest; vault access: {manifest['permissions']['vault']}; network: none"))
        if manifest["host_inputs"]:  # the user approves from this card: it says what the skill is handed (packet 15, D1)
            named = ", ".join(f"{name} ({HOST_SOURCE_WORDS[source]})" for name, source in manifest["host_inputs"].items())
            add(Finding("manifest", "pass", f"Aura fills {len(manifest['host_inputs'])} of its inputs from the web page this "
                                            f"conversation read last, and the model can't set them: {named}"))

        live = self.settings.skills_dir / name
        if live.is_dir():
            try:
                installed = load_manifest(live)
                # The files themselves: other files can share a digest, and would keep the version (Aura, 2026-12-18).
                same_files = read_skill(folder).files == read_skill(live).files
                candidate_version = tuple(int(part) for part in manifest["version"].split("."))
                installed_version = tuple(int(part) for part in installed["version"].split("."))
                if same_files:
                    add(Finding("version", "pass", "the candidate's files are the installed skill's; approving it again changes none of them"))
                elif candidate_version <= installed_version:
                    add(Finding("version", "reject", "an edited installed skill must have a higher semantic version",
                                f"installed {installed['version']}, candidate {manifest['version']}"))
                    return report
                else:
                    add(Finding("version", "pass", f"replacement version {manifest['version']} is newer than installed {installed['version']}"))
            except (SkillError, OSError, SyntaxError, ValueError) as e:
                add(Finding("version", "reject", "could not compare the installed skill version", str(e)))
                return report

        self._checkpoint(task, 42, "Statically scanning the skill code…")
        uses: list[FileUse] = []
        scanned = scan_skill(folder, uses)
        if task.origin and task.origin.get("build"):  # a Developer build: compare its declared Mechanics
            marked, declared = compare_mechanics(str(task.origin.get("specification") or ""), manifest, scanned, uses)
            scanned = marked + declared
        report.findings += scanned
        try:
            allowed = self.modules.allowed()
        except ModuleListError as e:
            allowed = Allowed()
            add(Finding("modules", "red", str(e)))
        report.findings += check_imports(folder, allowed, manifest["dependencies"])

        if report.risk == "red":
            # A package's own import is flagged by the name in the code, so the one to request is named here.
            report.findings += check_tree([tuple(d.split("==")) for d in manifest["dependencies"]], allowed)
            return report  # flagged: nothing is looked up, built or run until it is clean (T7b)

        self._checkpoint(task, 52, "Resolving pinned dependencies…")
        try:
            pins = resolve(manifest["dependencies"])
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            add(Finding("provenance", "red", "dependencies could not be resolved from ready-built packages", str(e)[:300]))
            return report
        task.pins = pins
        if not pins:
            add(Finding("provenance", "pass", "no third-party packages"))
        report.findings += check_tree(pins, allowed)
        for i, (pkg, version) in enumerate(pins, start=1):
            self._checkpoint(task, 52 + int(18 * i / max(len(pins), 1)),
                             f"Checking dependency provenance: {pkg} {version}…")
            try:
                report.findings += check_package(pkg, version).findings
            except Exception as e:  # noqa: BLE001: unknown can only make the verdict worse
                add(Finding("provenance", "red", f"{pkg} {version} could not be verified", str(e)[:200]))
        if report.risk == "red":
            return report  # never build or run code the rules have already rejected

        # What is installed comes from staging: if that changed meanwhile, say so now and not at the approval.
        without_finders_files(staged)
        if not self._as_scanned(task, report, staged):
            return report
        # The image contains the audited package set, not the skill's source.  Source mounts
        # read-only at runtime, so skills with an identical package resolution share one image.
        image = dependency_image_for(pins, allowed.every_hash())
        try:
            self._checkpoint(task, 74, "Preparing the isolated test image…")
            with self._images:  # once recorded, no other path removes it while this audit is open
                task.test_image = image
                self._note(task.id, image, "open")
                while image in self._removing:  # a removal decided before this audit began: let it finish
                    self._images.wait(timeout=5)
            sharing = self._sharing(task, image)
            if sharing:
                note = (f"{sharing} was testing a skill with the same packages at the same time, so they shared "
                        "one test image; neither removes it while the other uses it.")
                add(Finding("tests", "pass", note))
                self._checkpoint(task, 74, "Preparing the isolated test image (shared with another audit)…")
                self.audit.record("skill_audit_image_shared", skill=task.skill, task=task.id, image=image, by=sharing)
            with self._image_lock(image, IMAGE_LOCK_WAIT, task) as lock:  # check and build: never two at once
                if lock == "busy":
                    raise SandboxUnavailable("another Aura process kept this test image busy for too long; "
                                             "propose the skill again")
                if not self.sandbox.image_exists(image):
                    if lock != "held":  # Aura's condition (2026-12-12): reuse without the lock, never build
                        add(Finding("tests", "red", "the test image's lock couldn't be taken, so the image "
                                    "wasn't built", f"Aura couldn't lock {self.image_lock_path(image)}, and "
                                    "building without it could race another audit with the same packages. If "
                                    "the drive is full, free some space. If Aura's data folder is on a drive "
                                    "that can't lock files (a network share), move it to a local drive. Then "
                                    "propose the skill again."))
                        return report
                    self.sandbox.build_image(image, dockerfile(pins, allowed.every_hash()))
        except SandboxUnavailable as e:
            add(Finding("tests", "red", "the skill's sandbox image couldn't be built", str(e)[:300]))
            return report
        report.image = image
        task.image_id = self._image_id(image)  # read before the tests run: the approval binds the image tested
        self._checkpoint(task, 84, "Running the skill's tests in the isolated sandbox…")
        without_finders_files(staged)
        if not self._as_scanned(task, report, staged):  # building the image can take minutes
            return report
        report.tests = self.manager.run_tests(folder, image, task.digest)
        if self.run_suite:
            self._checkpoint(task, 92, "Running Aura's offline regression suite…")
            report.suite = self._suite(wt, task.cancel_requested)
        self._checkpoint(task, 98, "Finalizing the audit report…")
        return report

    @staticmethod
    def _as_scanned(task: Task, report: AuditReport, folder: Path) -> bool:
        """Whether `folder` still holds exactly what was scanned. The staging folders are in the Vault, where
        anything may write. If it doesn't, a red finding says so, and the audit's record names both contents."""
        first = task.digest
        try:
            now = evidence.digest(folder)
        except OSError:
            now = ("", False, "unreadable")
        if now[:2] == (first, task.digest_exact):  # exact too: other files can share a digest that isn't
            return True
        task.digest_first = first
        task.digest, task.digest_exact, task.digest_missing = now
        report.findings.append(Finding("write-scope", "red", "its files changed while it was being audited"))
        return False

    def _audit_agent(self, task: Task, wt: Path) -> AuditReport:
        """Audit a declarative agent record with the same scope, suite, and approval gates.

        Imported agent runtimes, code, connectors, credentials, and routines are intentionally
        not representable in this format; each would need its own separately-audited artifact.
        """
        name = task.skill
        report = AuditReport(skill=name)
        add = report.findings.append
        task.digest, task.digest_exact, task.digest_missing = evidence.digest(wt / "agents" / name)
        self._checkpoint(task, 20, "Checking the proposed agent's scope…")
        changed = [p.relative_to(wt).as_posix() for p in wt.rglob("*") if p.is_file() or p.is_symlink()]
        outside = [p for p in changed if not p.startswith(f"agents/{name}/")]
        if outside:
            add(Finding("write-scope", "reject", "contains files outside the agent's own folder", ", ".join(outside[:10])))
            return report
        add(Finding("write-scope", "pass", f"only agents/{name}/ are staged ({len(changed)} files)"))
        add(Finding("protected", "pass", "the read-only source checkout is untouched"))
        self._checkpoint(task, 30, "Reading every file in quarantine…")
        report.findings += quarantine.scan(wt / "agents" / name)
        self._checkpoint(task, 40, "Validating the recognition manifest…")
        try:
            manifest = load_agent_manifest(wt / "agents" / name)
        except (AgentError, OSError, SyntaxError) as e:
            add(Finding("manifest", "reject", f"invalid agent manifest: {e}"))
            return report
        report.version, report.purpose = manifest["version"], manifest["purpose"]
        add(Finding("manifest", "pass", "non-executable manifest; vault, network, and execution are denied"))
        delta = manifest["recognition"]["intent_delta"]
        add(Finding("intent-delta", "info", delta))
        if report.risk == "red":
            return report  # flagged: it goes no further until it is clean (T7b)
        self._checkpoint(task, 70, "Checking the agent has no executable surface…")
        report.tests = [{"name": "manifest-only agent surface", "status": "passed",
                         "detail": "No code, dependencies, connectors, routines, or credentials were admitted."}]
        if self.run_suite:
            self._checkpoint(task, 92, "Running Aura's offline regression suite…")
            report.suite = self._suite(wt, task.cancel_requested)
        self._checkpoint(task, 98, "Finalizing the audit report…")
        return report

    # The server-lifecycle check starts ``uv run aura-server`` and therefore constructs another
    # project environment.  It is an explicit integration check, never part of the bounded
    # offline audit gate (including while an older committed shadow project is under review).
    SUITE = ("pytest", "-q", "-p", "no:cacheprovider", "-m", "not live",
             "tests/test_governor.py", "tests/test_sandbox.py", "tests/test_vault.py",
             "--deselect", "tests/test_live.py",
             "--deselect", "tests/test_server.py::test_server_process_announces_port_serves_and_exits_with_its_parent")

    def _suite(self, worktree: Path, cancel: threading.Event | None = None) -> dict[str, Any]:
        """Run Aura's current offline regression suite.

        A candidate skill is not allowed to modify core code or tests (the scope gate already
        verifies that), so this must exercise Aura's active source and its matching tests rather
        than a potentially older Git shadow checkout.  Offline means no `live` tests: the gate
        mustn't depend on the network, Docker or the model.
        """
        suite_root = self.settings.project_dir if hasattr(self, "settings") else worktree
        # Do not invoke ``uv --project`` here: it creates a full .venv inside every audit.  That
        # environment can be gigabytes and its cleanup was the cause of audits appearing stuck
        # at 92%.  The running server's interpreter has the locked dependencies; PYTHONPATH makes
        # tests import the active source without writing bytecode or caches into the checkout.
        command = [sys.executable, "-m", *self.SUITE]
        environment = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        suite_src = str(suite_root / "src")
        environment["PYTHONPATH"] = suite_src + (os.pathsep + environment["PYTHONPATH"]
                                                if environment.get("PYTHONPATH") else "")
        if cancel is None:
            out = subprocess.run(command, cwd=suite_root, capture_output=True, text=True,
                                 timeout=SUITE_MAX_SECONDS, env=environment)
        else:
            out = self._run_suite_cancellable(command, suite_root, cancel, environment)
        return self.parse_suite(out.returncode, out.stdout, out.stderr)

    @staticmethod
    def _run_suite_cancellable(command: list[str], worktree: Path, cancel: threading.Event,
                               environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        """Run the regression gate in a process group with cancel and bounded run limits.

        Pytest's live progress is read byte-by-byte, so a test suite that stops producing output
        cannot silently consume a CPU forever. Its process group is terminated, including any
        child test worker, and the caller turns the precise reason into an audit diagnostic.
        """
        stdout: list[str] = []
        stderr: list[str] = []
        activity = [time.monotonic()]
        lock = threading.Lock()

        def drain(stream: Any, destination: list[str]) -> None:
            for char in iter(lambda: stream.read(1), ""):
                destination.append(char)
                with lock:
                    activity[0] = time.monotonic()

        environment = environment or {**os.environ, "PYTHONUNBUFFERED": "1"}
        process = subprocess.Popen(command, cwd=worktree, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, start_new_session=True, env=environment)  # fmt: skip
        assert process.stdout is not None and process.stderr is not None
        readers = [threading.Thread(target=drain, args=(stream, destination), daemon=True)
                   for stream, destination in ((process.stdout, stdout), (process.stderr, stderr))]
        for reader in readers:
            reader.start()
        started = time.monotonic()
        while True:
            if process.poll() is not None:
                break
            if cancel.is_set():
                Workshop._stop_process_group(process)
                raise AuditCancelled
            with lock:
                stalled = time.monotonic() - activity[0] >= SUITE_NO_PROGRESS_SECONDS
            if stalled:
                Workshop._stop_process_group(process)
                stderr.append(f"\nAura stopped the regression suite after {SUITE_NO_PROGRESS_SECONDS} seconds without test output.")
                break
            if time.monotonic() - started >= SUITE_MAX_SECONDS:
                Workshop._stop_process_group(process)
                stderr.append(f"\nAura stopped the regression suite after {SUITE_MAX_SECONDS} seconds (maximum audit duration).")
                break
            time.sleep(0.2)
        for reader in readers:
            reader.join(timeout=1)
        code = process.returncode if process.returncode is not None else 124
        return subprocess.CompletedProcess(command, code, "".join(stdout), "".join(stderr))

    @staticmethod
    def _stop_process_group(process: subprocess.Popen[str]) -> None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=1)
        except ProcessLookupError:
            pass

    @staticmethod
    def parse_suite(returncode: int, stdout: str, stderr: str) -> dict[str, Any]:
        """Fail closed: pytest's exit code decides. A run that crashed, was cut off or printed no
        summary counts as failed, never as "0 failed"."""
        lines = stdout.strip().splitlines()
        summary = next((ln for ln in reversed(lines) if re.search(r"\d+ (passed|failed|error)", ln)), "")
        count = lambda word: int(m.group(1)) if (m := re.search(rf"(\d+) {word}", summary)) else 0  # noqa: E731
        failed = count("failed") + count("error")
        if returncode != 0:
            failed = max(failed, 1)
            if not summary:
                summary = "the test suite did not complete: " + ((lines[-1] if lines else "") or stderr.strip()[-200:])
        return {"passed": count("passed"), "failed": failed, "summary": summary, "exit_code": returncode}

    # ── the user's decision ────────────────────────────────────────────────────────────────

    def decide(self, task_id: str, approve: bool) -> Task:
        task = self.tasks.get(task_id)
        if task is None:
            raise WorkshopError("no such task")
        if task.stage != "awaiting":
            raise WorkshopError(f"this task is {task.stage}, not awaiting a decision")
        if task.kind == "field_note":
            return self._decide_field_note(task, approve)
        if task.kind == "module":
            return self._decide_module(task, approve)
        if task.kind == "connection":  # it needs the tools the user picked: its own route (decide_connection)
            raise WorkshopError("a connection is decided on its own card, in Settings, Connections")
        if not approve:
            self._cleanup(task)
            self._ended_unapproved(task)
            task.stage, task.message = "rejected", "Rejected. Nothing was installed."
            self._drop_test_image(task)
            try:
                self.audit.record("skill_rejected", skill=task.skill, task=task.id)
            except OSError as e:
                raise _not_recorded(f"The rejection took effect: {task.skill} wasn't installed.", e) from e
            return task
        assert task.report is not None and task.worktree is not None
        if task.report.blocked:
            raise WorkshopError("blocked skills can't be deployed")
        made_by = str((task.origin or {}).get("build") or "")
        stopped = getattr(self.records, "stopped", None)
        if made_by and stopped is not None and stopped(lineage.holder("build", made_by)):
            # Security T5-4: asked in the step that would install it. Rejecting stays possible.
            raise WorkshopError("the build that made this was stopped, so it can't be deployed. Reject it; a new build starts clean.")
        self._deploy(task)
        # Keep the completed task in memory for the originating Developer build to observe its
        # decision.  The UI's visible-task filter hides completed cards, while the audit log is
        # the durable history across restarts.
        return task

    def clean_copy(self, task_id: str) -> dict[str, Any]:
        """Replace a blocked candidate with a copy that has what a rule can remove taken out (T7d, the user's
        choice on the card). The copy waits in the inbox for a new audit, which the user starts: it is not
        approved by being clean. The flagged original goes to the Trash, out of the Vault and recoverable."""
        task = self.tasks.get(task_id)
        if task is None or task.kind in ("field_note", "module"):
            raise WorkshopError("no such task")
        with self._cleaning:  # claimed before any work, so a second click finds nothing to do
            if task.stage != "awaiting" or task.report is None or not task.report.blocked or task.worktree is None:
                raise WorkshopError("there is nothing to clean: this card isn't a blocked one that is waiting for you")
            task.stage = "cleaning"
        try:
            with self._changed_reconcile:  # a refresh must not stage anything in that place meanwhile
                removed, left, manifest, trashed = self._replace_with_clean(task)
        except OSError as error:
            task.stage = "awaiting"
            raise WorkshopError(f"the clean copy couldn't be made, and nothing was changed: {error.strerror or type(error).__name__}") from error
        except Exception:
            task.stage = "awaiting"
            raise
        # The copy is in place, so from here on it is done: a live one that can't be moved is said, not undone.
        original = ("The flagged original is in the Trash." if trashed else
                    "The flagged original wasn't in the inbox any more, so it wasn't moved: it is wherever you put it.")
        agent = task.kind == "agent"
        brief = quarantine.brief(task.skill, task.kind, left, manifest) if left else ""
        task.stage = "rejected"  # before the images are looked at: an open task keeps its own
        installed = self._settle_installed(task, agent)
        self._cleanup(task)
        self._drop_test_image(task)
        task.message = (f"Replaced by a clean copy in the inbox: {len(removed)} things removed. "
                        + ("Start its audit when you're ready." if not left else "Some flags need a repair first.")
                        + (f" The installed copy: {installed}" if installed else ""))
        try:
            self.audit.record("agent_cleaned" if agent else "skill_cleaned", **({"agent": task.skill} if agent else {"skill": task.skill}),
                              task=task.id, removed=removed[:50], remaining=len(left), installed=installed)
        except OSError as e:
            raise _not_recorded(f"The clean copy of {task.skill} is in the inbox. {original}", e) from e
        return {"name": task.skill, "removed": removed, "remaining": [f.public() for f in left],
                "brief": brief, "installed": installed, "original": original}

    def _replace_with_clean(self, task: Task) -> tuple[list[str], list[Finding], dict[str, Any] | None, bool]:
        """Put the clean copy in the inbox in the original's place. Until the last step, nothing has changed."""
        assert task.worktree is not None and task.report is not None
        agent = task.kind == "agent"
        inbox = self.settings.agents_inbox if agent else self.settings.skills_inbox
        original, staged = inbox / task.skill, task.worktree / ("agents" if agent else "skills") / task.skill
        self._unlinked(original)
        ours = task.source is None or task.source == original
        if original.exists() and not ours:
            raise WorkshopError(f"another candidate called '{task.skill}' is already in the inbox")
        if original.exists() and not quarantine.same(original, staged):
            raise WorkshopError(f"'{task.skill}' changed since its audit, so it was left as it is; reject this card and audit it again")
        inbox.mkdir(parents=True, exist_ok=True)
        making = Path(tempfile.mkdtemp(prefix=".clean-", dir=inbox))
        try:
            copy = making / task.skill
            removed = quarantine.clean(staged, copy)
            manifest = copy / ("agent.toml" if agent else "skill.toml")
            if manifest.is_file():
                newer_than = "0.0.0"
                if not agent:
                    with suppress(SkillError, OSError, SyntaxError, ValueError):  # none installed, or not a valid one
                        newer_than = load_manifest(self.settings.skills_dir / task.skill)["version"]
                manifest.write_text(_next_patch(manifest.read_text(encoding="utf-8"), newer_than), encoding="utf-8")
            found = quarantine.scan(copy) + ([] if agent else scan_skill(copy))
            parsed: dict[str, Any] | None = None
            try:
                parsed = load_agent_manifest(copy) if agent else load_manifest(copy)
            except (SkillError, AgentError, SyntaxError, ValueError, OSError, RecursionError) as error:
                found.append(Finding("manifest", "reject", f"invalid {task.kind if agent else 'skill'}: {error}"))
            # What the audit found beyond the files themselves is still true of the copy.
            found += [f for f in task.report.findings if f.check not in ("quarantine", "static-scan", "manifest", "version")]
            found += [Finding("tests", "red", "a test failed", str(t["name"])[:120]) for t in task.report.tests if t["status"] != "passed"]
            if task.report.suite.get("failed", 0) > 0:
                found.append(Finding("tests", "red", "Aura's own tests failed with it", str(task.report.suite.get("summary") or "")[:200]))
            left = [f for f in found if f.severity in ("red", "reject")]
            if original.exists() and not platform_paths.removed_ready(self.trash_dir):
                raise WorkshopError("the Trash can't be reached, so nothing was changed")
            undone = making / "undone" / task.skill
            undone.parent.mkdir()  # both before anything is moved: on a full drive they fail while nothing has changed
            placed = quarantine.fingerprint(copy)
            out = self._take_out(original, making, staged) if original.exists() else None
            try:
                copy.rename(original)
            except OSError as error:
                if original.exists():  # something else stands there now: to move it back would put one in the other
                    if out is not None:
                        try:
                            self._trash(out, task.skill)
                        except OSError:
                            self._put_back(out, original)  # it can't be, and this says where it is
                    raise WorkshopError(f"another '{task.skill}' appeared in the inbox, so no clean copy was made"
                                        + ("; the flagged one is in the Trash" if out else "")) from error
                if out is not None:
                    self._put_back(out, original)
                raise
            if out is not None:
                try:
                    self._trash(out, task.skill)
                except OSError as error:  # the flagged one may not stay here unseen, so all of it is undone
                    with suppress(OSError):
                        original.rename(undone)
                    if undone.exists() and quarantine.fingerprint(undone) != placed:  # it was edited a moment ago, and is the user's now
                        self._put_back(undone, original)
                        raise WorkshopError("the flagged one couldn't be moved to the Trash, and the clean copy was edited meanwhile, so that stays. "
                                            f"The flagged one is in the hidden folder '{making.name}' in '{inbox.name}'") from error
                    self._put_back(out, original)
                    raise WorkshopError("the flagged one couldn't be moved to the Trash, so nothing was changed: "
                                        f"{error.strerror or type(error).__name__}") from error
            if any(f.check == "quarantine" and manifest.name in f.detail for f in left):
                parsed = None  # its own words are what was flagged: none of them goes into a brief
            return removed, left, parsed, out is not None
        finally:
            if not any(making.glob("out/*")):  # never with the only copy of something still in it
                shutil.rmtree(making, ignore_errors=True)

    def _settle_installed(self, task: Task, agent: bool) -> str:
        """What happens to the installed copy, in words for the user ("" when nothing does). When it holds what
        was flagged and isn't approved (one edited there), it goes to the Trash and its approval ends. An approved
        skill is switched off, and an approved agent suspended, when the reason is in its own files. Anything else that is live stays as it is. Never raises: the clean copy is made."""
        assert task.worktree is not None and task.report is not None
        staged = task.worktree / ("agents" if agent else "skills") / task.skill
        live = (self.settings.agents_dir if agent else self.settings.skills_dir) / task.skill
        step = "It couldn't be compared with what was flagged, so it was left as it is"
        try:
            if not self._really_ours(live):
                return ""
            with LIVE_SKILLS:
                without_finders_files(live)
            approvals = (self.agents if agent else self.manager).kept_approvals()  # unread, an approved one would be removed
            standing = None if agent else next((s for s in self.manager.scan(approvals) if s.name == task.skill), None)
            status = self.agents._standing(task.skill, approvals) if agent else standing.status if standing else ""
            approved = (approvals.get(task.skill) or {}).get("digest") if agent else standing.digest if standing else None
            # An edited live skill is staged with a raised version number, so that line alone may differ.
            if not quarantine.same(live, staged, but_version="" if agent else "skill.toml"):
                if agent or status == "approved":
                    return ""
                if status != "changed":
                    more = "It was never approved as it is."
                elif standing and self._changed_audited.get(task.skill) == standing.digest:
                    more = "You changed it after it was approved, and that change was already audited. Approving the clean copy moves it to the Trash."
                else:
                    more = ("You changed it after it was approved. To have that change audited, take the clean copy out of the Skills Inbox "
                            "folder and press Audit. Approving the clean copy moves it to the Trash.")
                return "Left as it is, because it isn't what was flagged. It isn't in use. " + more
            if status == "approved":
                red = [f.public() for f in task.report.findings if f.severity in ("red", "reject") and f.check in ("quarantine", "static-scan")]
                step = "It holds the same as what was flagged, and it couldn't be switched off. Uninstall it, or switch it off, in the Workshop"
                newer = "Left as it is, because another version was approved just now."
                if agent:
                    if not red:
                        return ""
                    step = "It holds the same as what was flagged, and it couldn't be suspended. Suspend it yourself in the Workstation"
                    if not self.agents.flag(task.skill, red, approved):
                        return newer
                    return "Suspended, because it holds the same as what was flagged. Retire it, or approve a repaired version, which replaces it."
                if red:
                    if not self.manager.flag(task.skill, "deep", red, approved):  # only a whole check of its files lifts this
                        return newer
                elif any(t["status"] != "passed" for t in task.report.tests):
                    if not self.manager.set_enabled(task.skill, False, approved):
                        return newer
                else:
                    return ""  # a package, a version number or Aura's own tests: nothing in the skill was found wrong
                self.on_deployed()
                return "Switched off, because it holds the same as what was flagged. Uninstall it, or approve a repaired version, which replaces it."
            step = "It holds the same as what was flagged, and it couldn't be moved to the Trash. It isn't in use. Remove it yourself"
            image = None if agent else (approvals.get(task.skill) or {}).get("image")
            with LIVE_SKILLS:
                making = Path(tempfile.mkdtemp(prefix=".removing-", dir=live.parent))
                try:
                    out = self._take_out(live, making, staged, "" if agent else "skill.toml")
                    try:
                        self._trash(out, task.skill)
                    except OSError:
                        self._put_back(out, live)
                        raise
                except WorkshopError as error:
                    return ("Left as it is. " if live.exists() else "") + f"{str(error)[:1].upper()}{str(error)[1:]}."
                finally:
                    if not any(making.glob("out/*")):
                        shutil.rmtree(making, ignore_errors=True)
                step = "Moved to the Trash, because it holds the same as what was flagged. A later step failed, so restart Aura"
                if not agent:
                    self.manager.forget(task.skill)
                elif task.skill in approvals:
                    self.agents._approve(task.skill, None)
            if image:
                self._remove_or_remember(image)
            if not agent:
                self.on_deployed()
            return "Moved to the Trash, because it holds the same as what was flagged."
        except Exception as error:
            log.exception("the installed copy of %s couldn't be dealt with", task.skill)
            if not agent:  # Aura's tools reload even when a step failed, as an uninstall has it
                with suppress(Exception):
                    self.on_deployed()
            return f"{step} ({getattr(error, 'strerror', None) or type(error).__name__})."

    def _trash(self, source: Path, name: str, what: str = "flagged") -> None:
        """Move it out of the Vault to where the user can get it back: the Trash, or off the Mac the
        folder beside the Vault, with its line in that folder's record (platform_paths.remove_to)."""
        platform_paths.remove_to(source, self._trash_place(name, what), was=f"{source} ({what})")

    def _trash_place(self, name: str, what: str = "flagged") -> Path:
        """A free name in the Trash. No `.py` or other ending: what is there is a folder, flagged by name."""
        return self.trash_dir / f"{name} ({what} by Aura {datetime.now().strftime('%Y-%m-%d %H.%M.%S')} {uuid.uuid4().hex[:4]})"

    def cancel(self, task_id: str) -> Task:
        """Request safe cancellation of a staging/auditing task. Nothing is installed."""
        task = self.tasks.get(task_id)
        if task is None:
            raise WorkshopError("no such task")
        if task.stage not in ("staging", "auditing"):
            raise WorkshopError(f"this task is {task.stage}, not running")
        task.cancel_requested.set()
        task.phase = "Cancelling"
        task.message = "Cancellation requested. Aura will stop at the next safe checkpoint."
        self.audit.record("skill_audit_cancel_requested", skill=task.skill, task=task.id)
        return task

    def keep_for_request(self, task: Task, source: Path) -> str | None:
        """A Developer's round that only needs modules the user hasn't approved: no repair can help, so its card
        stays open with the Request button. Returns what the build should say, or None when a repair can help."""
        if task.stage != "awaiting" or task.report is None:
            return None
        red = [f for f in task.report.findings if f.severity in ("red", "reject")]
        wanted = sorted({f.request.replace("==", " ") for f in red if f.request})
        if not wanted or any(f.check != "modules" for f in red):
            return None
        said = f"It needs {', '.join(wanted)}, which isn't on the approved list. Its card in the Workshop has a Request button."
        place = self.settings.skills_inbox / task.skill
        if place.exists():
            return said if (task.origin or {}).get("improve") else (
                f"{said} The Skills Inbox already holds another {task.skill}, so this one wasn't put there.")
        place.parent.mkdir(parents=True, exist_ok=True)
        self._wrote(source, place)
        shutil.copytree(source, place, symlinks=True, copy_function=fresh_copy)
        return f"{said} The skill waits in the Skills Inbox for a new audit."

    def discard(self, task_id: str, message: str) -> None:
        """A Developer round that didn't pass: wipe its Shadow Project; it is never offered."""
        task = self.tasks.get(task_id)
        if task is None or task.stage not in ("awaiting", "failed"):
            return
        if task.origin:
            self._clear_inbox_source(task)  # while what was audited is still there to compare with
        self._cleanup(task)
        self._ended_unapproved(task)
        task.stage, task.message = "discarded", message
        self._drop_test_image(task)
        self.audit.record("skill_discarded", skill=task.skill, task=task.id)

    def _ended_unapproved(self, task: Task) -> None:
        """A card ended without an approval. For an Audit again, the copy Aura made for it leaves the Inbox."""
        if task.again:
            self._drop_own_copy(task.skill)

    def _image_id(self, tag: str) -> str:
        """The audited image's immutable ID for the approval (R13), or "" when Docker can't say: such an
        approval still serves Aura's own tools, and is audited again before a container runs it."""
        inspect = getattr(self.sandbox, "image_id", None)
        if inspect is None:
            return ""
        try:
            return str(inspect(tag) or "")
        except Exception:
            log.exception("the image ID of %s couldn't be read", tag)
            return ""

    def _approved_image_id(self, task: Task) -> str:
        """The ID the approval binds: the one the audit's tests ran on, and only while the tag still points
        to it (code review: a shared tag rebuilt between the audit and the approval binds nothing, so a
        container run refuses the skill until it is audited again)."""
        tested = task.image_id
        if not tested or task.report is None:
            return ""
        return tested if self._image_id(task.report.image) == tested else ""

    @staticmethod
    def _kept_approvals(registry: SkillManager | AgentRegistry) -> dict[str, dict[str, Any]]:
        """Asked before anything is installed: an approval that can't be added to the others is none."""
        try:
            return registry.kept_approvals()
        except (SkillError, AgentError) as error:
            raise WorkshopError(str(error)) from error

    def _deploy(self, task: Task) -> None:
        if task.kind == "agent":
            self._deploy_agent(task)
            return
        name = task.skill
        assert task.worktree is not None and task.report is not None
        old_image = (self._kept_approvals(self.manager).get(name) or {}).get("image")
        live = self.settings.skills_dir / name
        self._unlinked(live)
        with LIVE_SKILLS:  # never while a savepoint copies that folder
            without_finders_files(live)
        # A user can audit a skill again after it was installed (or restore a saved Audit Card).
        # If its exact audited content is already live, there is no Git change to commit. Treat
        # approval as idempotent instead of leaving the card stuck on a failed empty commit.
        already_live = live.is_dir() and evidence.digest(live)[:2] == (task.digest, True)
        if already_live:
            # The approval of this same content is made again. What the user or the Continuous Audit did
            # to it since the audit started holds: a flag refuses the approval (red blocks, no override),
            # and a skill switched off stays off.
            current = self._kept_approvals(self.manager).get(name) or {}
            same = current.get("digest") == task.digest
            if same and current.get("flag"):
                raise WorkshopError(f"'{name}' has a flag from the Continuous Audit, so its approval can't be made again. "
                                    "Reject this card, and deal with the flag first.")
            image_id = self._approved_image_id(task)
            if not image_id and same and current.get("image") == task.report.image:
                image_id = str(current.get("image_id") or "")  # unread now (Docker), not changed: a run checks it anyway
            self.manager.approve(name, task.digest, task.report.version, task.report.image, packages=task.pins,
                                 image_id=image_id, exact=task.digest_exact)
            if same and current.get("enabled") is False:
                self.manager.set_enabled(name, False, task.digest)
            self._clear_inbox_source(task)
            if old_image and old_image != task.report.image:  # no approval names it now
                self._remove_or_remember(old_image)
            self._cleanup(task)
            self.on_deployed()
            _, ok = self._verify_live(task, live)
            task.stage = "deployed"
            self._drop_test_image(task)  # approved: the image is in use, so this only ends its record
            task.message = ("Already installed and verified in the live registry."
                            if ok else "Already installed, but its live tests failed; it has been disabled.")
            if ok and not image_id:
                task.message += (" Its image's ID couldn't be read, so the crew's run_skill still refuses it: "
                                 "audit it again with Docker running.")
            if not ok:
                self.manager.set_enabled(name, False, task.digest)
                self.on_deployed()
            self.audit.record("skill_deployed", skill=name, task=task.id, verified=ok, existing=True,
                              image_bound=bool(image_id))
            return
        staged = task.worktree / "skills" / name
        with LIVE_SKILLS:
            edited = self._install(task, staged, live, (self.manager.approvals().get(name) or {}).get("digest"))
            self.manager.approve(name, task.digest, task.report.version, task.report.image, packages=task.pins,
                                 image_id=self._approved_image_id(task), exact=task.digest_exact)
        self._record_deploy(name, task.report.version)
        self._clear_inbox_source(task)
        # A replacement can make Aura's previous bundle unreachable.  Delete only that exact,
        # Aura-namespaced image, and only after proving no other approved skill refers to it.
        if old_image and old_image != task.report.image:
            self._remove_or_remember(old_image)
        self._cleanup(task)
        self.on_deployed()  # hot reload: the new tool is available on the next turn
        checks, ok = self._verify_live(task, live)
        task.stage = "deployed"
        self._drop_test_image(task)  # approved: the image is in use, so this only ends its record
        task.message = f"Deployed. The skill's tests pass in the live registry ({len(checks)}/{len(checks)})." if ok else (
            "Deployed, but its tests failed in the live registry; it has been disabled.")
        if edited:
            task.message += " The installed copy you had edited is in the Trash."
        if not ok:
            self.manager.set_enabled(name, False, task.digest)
            self.on_deployed()
        self.audit.record("skill_deployed", skill=name, task=task.id, verified=ok)

    def _verify_live(self, task: Task, live: Path) -> tuple[list[dict[str, str]], bool]:
        """The live tests, on a copy of the live files that is what was approved, and whether they passed and the
        live files are still that."""
        assert task.report is not None
        try:
            checks = self.manager.run_tests(live, task.report.image, task.digest)
        except (OSError, SandboxUnavailable) as error:  # a full drive, or Docker gone: it is installed, so it ends switched off
            checks = [{"name": "the live tests", "status": "failed", "detail": f"they couldn't run: {error}"[:300]}]
        return checks, all(c["status"] == "passed" for c in checks) and is_approved(live, task.digest)

    def _install(self, task: Task, staged: Path, live: Path, approved: str | None) -> bool:
        """Put the audited content live, whole or not at all. What was there is first moved aside, and only then
        judged: nothing can change it any more. The user's own edit (neither what was `approved` there nor what
        this installs) goes to the Trash, and True is returned."""
        name = task.skill
        live.parent.mkdir(parents=True, exist_ok=True)
        making = Path(tempfile.mkdtemp(prefix=".installing-", dir=live.parent))
        ready, before = making / "ready" / name, making / "before" / name  # by its own name, for _recover_aside
        try:
            # Copied first, and the copy is what is checked: nothing that lands in the staging folder since can be
            # installed, nor compiled code beside the source, which no digest covers.
            shutil.copytree(staged, ready, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"), copy_function=fresh_copy)
            if not task.digest or evidence.digest(ready)[:2] != (task.digest, True):
                raise WorkshopError(f"'{name}' changed after its audit, so it wasn't installed; audit it again")
            if live.exists():
                before.parent.mkdir()
                live.rename(before)
            placed = False
            try:
                without_finders_files(before)
                # Compared with the copy that was checked: the staging folder may have changed since.
                edited = before.exists() and not self._is_approved(before, approved) and (quarantine.passed_over(before) or not quarantine.same(
                    before, ready, but_version="agent.toml" if task.kind == "agent" else "skill.toml"))
                ready.rename(live)
                placed = True
                if edited:
                    try:
                        self._trash(before, name, "replaced")
                    except OSError as error:
                        raise WorkshopError("your edit of the installed copy couldn't be moved to the Trash, so nothing was "
                                            f"changed: {error.strerror or type(error).__name__}") from error
            except BaseException:
                if placed:  # only what was put there a moment ago makes way again; if it can't, _put_back says so
                    with suppress(OSError):
                        (making / "undone").mkdir()
                        live.rename(making / "undone" / name)  # by its own name, for _recover_aside
                if before.exists():
                    self._put_back(before, live)
                raise
            if before.exists():  # the version this replaces: what can't be removed never undoes the install
                try:
                    shutil.rmtree(before)
                except OSError as error:
                    log.warning("the replaced version of %s couldn't be removed from %s: %s", name, making.name, type(error).__name__)
            return edited
        finally:
            if not before.exists():  # never with something of the user's still in it
                shutil.rmtree(making, ignore_errors=True)

    def _recover_aside(self) -> None:
        """Put back a folder that a crash left set aside, or move it to the Trash when its place is taken. Asked
        at every refresh, of what is older than a minute: a newer one may be an install that is running now."""
        for root in (self.settings.skills_dir, self.settings.agents_dir, self.settings.skills_inbox, self.settings.agents_inbox):
            if not self._really_ours(root):
                continue
            for making in (p for p in root.iterdir() if p.name.startswith((".installing-", ".clean-", ".removing-", ".clearing-", ".offering-"))):
                try:
                    if not self._really_ours(making) or time.time() - making.stat().st_mtime < 60:
                        continue
                    for aside in (*making.glob("before/*"), *making.glob("undone/*"), *making.glob("out/*")):
                        place = root / aside.name
                        where = "put back" if not place.exists() else "the Trash"
                        if place.exists():
                            self._trash(aside, aside.name, "found")
                        else:
                            aside.rename(place)
                        self.audit.record("skill_folder_recovered", name=aside.name, folder=root.name, where=where)
                    shutil.rmtree(making)
                except OSError as error:
                    log.warning("%s in %s couldn't be dealt with: %s", making.name, root.name, type(error).__name__)

    @staticmethod
    def _put_back(aside: Path, folder: Path) -> None:
        """Undo a move aside. If it can't be, say where the folder is: the hidden one it is in is kept."""
        try:
            if folder.exists():
                raise FileExistsError(17, "something else stands in its place")
            aside.rename(folder)
        except OSError as error:
            raise WorkshopError(f"'{folder.name}' couldn't be put back ({error.strerror or type(error).__name__}): it is in the hidden "
                                f"folder '{aside.parents[1].name}' in '{folder.parent.name}'") from error

    @staticmethod
    def _is_approved(folder: Path, digest: str | None) -> bool:
        """Exactly that: a link or compiled code beside the files is in no digest, and makes it an edit."""
        try:
            return evidence.digest(folder)[:2] == (digest, True)
        except OSError:
            return False

    def _take_out(self, folder: Path, making: Path, like: Path | str, but_version: str = "") -> Path:
        """Move a folder aside and make sure it is what it was compared with. If it changed at the last moment it
        is put back. `like`: a folder, or a fingerprint taken earlier. The Trash comes after: macOS may not let Aura read what is in it."""
        out = making / "out" / folder.name  # by its own name, for _recover_aside
        out.parent.mkdir()
        folder.rename(out)
        try:
            if quarantine.fingerprint(out) == like if isinstance(like, str) else quarantine.same(out, like, but_version):
                return out
        except OSError:
            pass
        self._put_back(out, folder)
        raise WorkshopError(f"'{folder.name}' changed just now, so it was left as it is; reject this card and audit it again")

    def _record_deploy(self, name: str, version: str) -> None:
        """A local commit in Aura_Vault/Aura's history, when it has one (vault_git.py). Never pushed;
        a git failure is audited there and never blocks the deploy."""
        from aura.vault_git import VaultRepo

        root = self.settings.project_sandbox_dir
        if root is not None and (root / ".git").is_dir():
            VaultRepo(root, self.audit).commit(f"skill: deploy {name} {version}", [f"skills/{name}"])

    def _clear_inbox_source(self, task: Task) -> None:
        """Remove a deployed skill from the pending Inbox, and nothing else.

        The Inbox is a review queue.  Only its direct, non-symlinked folder for this exact skill
        is removed after deployment; Developer workspaces and arbitrary proposal sources remain.
        """
        source = task.source
        inbox = self.settings.agents_inbox if task.kind == "agent" else self.settings.skills_inbox
        if source is None or source != inbox / task.skill or not self._really_ours(source):
            return
        making = None
        try:  # only what was audited: an edit made since is the user's next version, and stays
            making = Path(tempfile.mkdtemp(prefix=".clearing-", dir=inbox))
            out = self._take_out(source, making, task.source_print)
            without_finders_files(out)
            if quarantine.passed_over(out):  # nobody compared that, so it isn't deleted
                try:
                    self._trash(out, task.skill, "replaced")
                except OSError:
                    self._put_back(out, source)
                    raise
            else:
                shutil.rmtree(out)
        except (WorkshopError, OSError) as error:
            log.warning("the inbox's copy of %s was left there: %s", task.skill, type(error).__name__)
            return
        finally:
            if making is not None and not any(making.glob("out/*")):
                shutil.rmtree(making, ignore_errors=True)
        self.audit.record("agent_inbox_cleared" if task.kind == "agent" else "skill_inbox_cleared",
                          **({"agent": task.skill} if task.kind == "agent" else {"skill": task.skill}), task=task.id)

    def _deploy_agent(self, task: Task) -> None:
        """Promote an audited declarative record into the Workstation registry.

        This deliberately does not load it as a chat tool or grant it capabilities. Recognition is
        an accountable record, not permission to execute an imported runtime.
        """
        name = task.skill
        assert task.worktree is not None and task.report is not None
        new = task.worktree / "agents" / name
        live = self.settings.agents_dir / name
        self._unlinked(live)
        edited = self._install(task, new, live, (self._kept_approvals(self.agents).get(name) or {}).get("digest"))
        self.agents.recognize(name, task.digest)
        self._clear_inbox_source(task)
        self._cleanup(task)
        task.stage = "deployed"
        task.message = "Recognized in the Workstation. It remains a non-executable manifest." + (
            " The record you had edited is in the Trash." if edited else "")
        self.audit.record("agent_deployed", agent=name, task=task.id, verified=True)

    def uninstall(self, name: str) -> None:
        """Remove a Vault-local skill, forget its approval, and reload Aura's tools. Never the built-in
        session: every HOL launch runs on it (the Workshop's Uninstall reaches any skill, 2026-12-12)."""
        if name == HOL_RUNNER:
            raise WorkshopError(f"'{name}' is the built-in session every HOL launch runs on; it can't be uninstalled")
        live = self.settings.skills_dir / name
        if not live.is_dir() or name.startswith((".", "_")) or live.parent != self.settings.skills_dir:
            raise WorkshopError(f"'{name}' is not an installed skill")
        self._unlinked(live)
        image = (self.manager.approvals().get(name) or {}).get("image")
        try:
            with LIVE_SKILLS:
                shutil.rmtree(live)
                self.manager.forget(name)
            if image:
                self._remove_or_remember(image)
            try:
                self.audit.record("skill_uninstalled", skill=name)
            except OSError as e:
                raise _not_recorded(f"The removal took effect: {name} is uninstalled.", e) from e
        finally:  # once removal starts, Aura's tools reload even if a step fails (its error still surfaces)
            self.on_deployed()

    def _really_ours(self, folder: Path) -> bool:
        """Whether one of the audit's own folders is there, and is reached through no link: only then may
        anything in it be removed. Through a link it would be somebody's own files."""
        try:
            self._unlinked(folder)
        except WorkshopError:
            return False
        return folder.is_dir()

    def _cleanup(self, task: Task) -> None:
        staging = self.settings.staging_dir
        if task.worktree and task.worktree.parent == staging and self._really_ours(task.worktree):
            shutil.rmtree(task.worktree, ignore_errors=True)
        if self._really_ours(staging) and not any(staging.iterdir()):
            staging.rmdir()

    def _drop_test_image(self, task: Task) -> None:
        """An audit ended: remove its test image (the user, 2026-12-12: the drive is nearly full) unless
        an approved skill or another audit still open uses it. Its record goes only once that is
        settled, so a removal that can't happen now (Docker down) is tried again at the next start.
        Call it after the task's stage is final, so two audits sharing an image ending together can't
        each keep it."""
        if not task.test_image:
            return
        with self._images:
            self._note(task.id, task.test_image, "unsettled")
        if self._remove_image_if_unused(task.test_image):
            with self._images:
                self._forget(task.id)

    def _remove_or_remember(self, image: str) -> None:
        """A replaced or uninstalled skill's image: removed now if unused, or remembered for the next start."""
        if not self._remove_image_if_unused(image):
            with self._images:
                self._note(f"left-{uuid.uuid4().hex[:12]}", image, "unsettled")

    def _remove_image_if_unused(self, image: str) -> bool:
        """Every Workshop image removal: decided under the lock, run outside it (a slow Docker never
        holds up another decision). Kept when an approved skill uses it, when the approvals can't be
        read (fail closed), or when an audit still open uses it, in this process or in another Aura
        process that is running. True once settled (gone, or kept because an approval or an open audit
        here uses it); False when it should be tried again later: the removal failed, another is
        running, the approvals couldn't be read, or another process's open audit holds it."""
        with self._images:
            if image in self._removing:
                return False
            use = self.manager.image_use(image)
            if use != "unused":
                return use == "used"  # can't tell: kept, and its record stays so a later start tries again
            if any(task.test_image == image and task.stage not in ENDED for task in list(self.tasks.values())):
                return True
            self._removing.add(image)
        try:
            with self._image_lock(image, 0) as lock:  # one try: a reject never waits on another process
                if lock == "none":  # Aura's condition (2026-12-12): never delete without the lock. Said
                    # aloud, since on a full drive the retry record may not be savable either
                    log.warning("kept test image %s: its lock couldn't be taken in %s", image, self._runs)
                    try:  # best effort: on a full drive this write can fail too, and Reject or
                        # uninstall must still return with the image kept (Aura, 2026-12-13)
                        self.audit.record("skill_test_image_kept", image=image, reason="no_lock")
                    except OSError:
                        log.warning("couldn't record keeping test image %s in the audit log", image)
                    return False
                if lock == "busy" or self._open_elsewhere(image):
                    return False  # busy, or another Aura process (a terminal `aura`) has an audit open on it
                return self.sandbox.remove_image(image) is not False
        finally:
            with self._images:
                self._removing.discard(image)
                self._images.notify_all()

    # ── the per-process record of unsettled test images (call these under self._images) ───────────

    def _note(self, key: str, image: str, state: str) -> None:
        self._mine[key] = {"image": image, "state": state}
        self._write_mine()

    def _forget(self, key: str) -> None:
        if self._mine.pop(key, None) is not None:
            self._write_mine()

    def _write_mine(self) -> None:
        """Write this process's record in place (a replaced file would drop its lock); with nothing in
        it, the file goes and its lock is released."""
        try:
            if not self._mine:
                if self._run_fd is not None and self._run_file is not None:
                    self._run_file.unlink(missing_ok=True)
                    os.close(self._run_fd)
                self._run_file = self._run_fd = None
                return
            if self._run_fd is None:
                self._runs.mkdir(parents=True, exist_ok=True)
                path = self._runs / f"{uuid.uuid4().hex}.json"
                fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # a new file: nobody else holds it
                self._run_file, self._run_fd = path, fd
            data = json.dumps(self._mine).encode()
            os.ftruncate(self._run_fd, 0)
            os.pwrite(self._run_fd, data, 0)
        except OSError:
            log.warning("couldn't record the Workshop's test images in %s", self._runs)

    def _other_runs(self) -> list[tuple[Path, int, bool]]:
        """Other processes' record files, each opened with whether its process is still running (it
        holds the file's lock). The caller closes each descriptor."""
        found = []
        for path in sorted(self._runs.glob("*.json")) if self._runs.is_dir() else []:
            if path == self._run_file:
                continue
            try:
                fd = os.open(path, os.O_RDWR)
            except OSError:
                continue
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                found.append((path, fd, False))  # nobody holds it: its process stopped; we hold it now
            except OSError:
                found.append((path, fd, True))
        return found

    @staticmethod
    def _entries(fd: int) -> dict[str, dict[str, str]]:
        try:
            read = json.loads(os.pread(fd, 1 << 20, 0) or b"{}")
        except (OSError, ValueError):
            return {}
        if not isinstance(read, dict):
            return {}
        return {key: entry for key, entry in read.items() if isinstance(entry, dict)
                and isinstance(entry.get("image"), str) and entry.get("state") in ("open", "unsettled")}

    def _sharing(self, task: Task, image: str) -> str:
        """Who else is testing a skill with the same packages right now: "" for nobody."""
        with self._images:
            here = [other.skill for other in list(self.tasks.values())
                    if other is not task and other.test_image == image and other.stage not in ENDED]
        if here:
            return f"The audit of {here[0]}"
        return "Another Aura process" if self._open_elsewhere(image) else ""

    def image_lock_path(self, image: str) -> Path:
        return self._runs / f"{hashlib.sha256(image.encode()).hexdigest()[:24]}.lock"

    @contextmanager
    def _image_lock(self, image: str, wait: float, task: Task | None = None) -> Iterator[str]:
        """Every Aura process's lock on one test image. Yields "held", "busy" (not taken within `wait`
        seconds), or "none" when the lock file can't be made (a full drive): then work goes on without
        it, as before the lock existed. An audit waiting for it stops on Cancel."""
        fd = None
        try:
            self._runs.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.image_lock_path(image), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            log.warning("couldn't make the test-image lock in %s; going on without it", self._runs)
        state, deadline, told = ("none" if fd is None else "busy"), time.monotonic() + wait, False
        try:
            while fd is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    state = "held"
                    break
                except OSError as e:
                    if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):  # this folder can't lock (a network
                        log.warning("test-image lock unsupported in %s: %s; going on without it", self._runs, e)
                        state = "none"  # drive, say): go on without it, never wait for a lock no one holds
                        break
                    if time.monotonic() >= deadline:
                        break
                    if task is not None:
                        if not told:
                            self._checkpoint(task, 74, "Waiting for another audit's test image with the same packages…")
                            told = True
                        if task.cancel_requested.is_set():
                            raise AuditCancelled
                    time.sleep(0.05)
            yield state
        finally:
            if fd is not None:
                os.close(fd)  # releases the lock

    def _open_elsewhere(self, image: str) -> bool:
        """Whether a running Aura process other than this one has an audit open on this image."""
        held = False
        for _path, fd, running in self._other_runs():
            held = held or (running and any(entry["image"] == image and entry["state"] == "open"
                                            for entry in self._entries(fd).values()))
            os.close(fd)  # closing a file it locked releases that lock: a stopped process's file stays
        return held

    def _remove_images_left_by_a_restart(self) -> None:
        """Audits are in memory only: those of an Aura process that has stopped ended with it. Take over
        the test images it recorded (only those, never any other image) and remove them in the
        background; what still can't go is recorded as this process's, for the next start. Another
        Aura process still running (the app beside a terminal `aura`) keeps its own."""
        left: list[str] = []
        with self._images:
            for path, fd, running in self._other_runs():
                if not running:
                    left += [entry["image"] for entry in self._entries(fd).values()]
                    path.unlink(missing_ok=True)
                os.close(fd)
            for image in left:
                self._note(f"left-{uuid.uuid4().hex[:12]}", image, "unsettled")
        if not left:
            return
        keys = list(self._mine)

        def remove() -> None:
            for key in keys:
                entry = self._mine.get(key)
                if entry is not None and self._remove_image_if_unused(entry["image"]):
                    with self._images:
                        self._forget(key)

        threading.Thread(target=remove, daemon=True, name="workshop-test-images").start()

    def _cleanup_orphaned_staging(self) -> None:
        """A server restart has no resumable tasks; remove only old Vault-local audit folders."""
        staging = self.settings.staging_dir
        try:
            # This root is reserved for Aura only, so every direct child is safe to remove.
            for root in (staging, self.settings.vault_dir / "Audit_Temp"):
                if not self._really_ours(root):
                    continue
                for child in root.iterdir():
                    if self._really_ours(child):
                        shutil.rmtree(child, ignore_errors=True)
                if not any(root.iterdir()):
                    root.rmdir()
        except (OSError, subprocess.SubprocessError):
            # Startup must remain available even when Git is unavailable; a later startup retries.
            return

    @staticmethod
    def _checkpoint(task: Task, progress: int, phase: str) -> None:
        if task.cancel_requested.is_set():
            raise AuditCancelled
        task.progress, task.phase, task.message = progress, phase, phase

    # ── the side-by-side diff ──────────────────────────────────────────────────────────────

    def diff(self, task_id: str) -> list[dict[str, Any]]:
        task = self.tasks.get(task_id)
        if task is not None and task.note is not None:
            rel = f".claude/skills/{task.note.port}/SKILL.md"
            return [{"file": rel, "status": "modified",
                     "rows": self._rows(task.note.before.splitlines(), task.note.after.splitlines())}]
        if task is None or task.worktree is None or not task.worktree.exists():
            return []
        root = "agents" if task.kind == "agent" else "skills"
        new_root = task.worktree / root / task.skill
        old_root = (self.settings.agents_dir if task.kind == "agent" else self.settings.skills_dir) / task.skill
        rels = sorted({p.relative_to(new_root).as_posix() for p in new_root.rglob("*") if p.is_file()}
                      | ({p.relative_to(old_root).as_posix() for p in old_root.rglob("*") if p.is_file()}
                         if old_root.exists() else set()))  # fmt: skip
        return [self._file_diff(rel, old_root / rel, new_root / rel) for rel in rels if "__pycache__" not in rel]

    @staticmethod
    def _file_diff(rel: str, old: Path, new: Path) -> dict[str, Any]:
        def lines(p: Path) -> list[str] | None:
            if not p.exists():
                return []
            data = p.read_bytes()
            return None if b"\0" in data[:4096] else data.decode("utf-8", errors="replace").splitlines()

        a, b = lines(old), lines(new)
        if a is None or b is None:
            return {"file": rel, "status": "binary", "rows": []}
        status = "added" if not old.exists() else "removed" if not new.exists() else "modified"
        return {"file": rel, "status": status, "rows": Workshop._rows(a, b)}

    @staticmethod
    def _rows(a: list[str], b: list[str]) -> list[dict[str, Any]]:
        rows = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op == "equal":
                rows += [{"left": a[i], "right": b[j], "kind": "same"} for i, j in zip(range(i1, i2), range(j1, j2))]
            elif op == "delete":
                rows += [{"left": a[i], "right": None, "kind": "removed"} for i in range(i1, i2)]
            elif op == "insert":
                rows += [{"left": None, "right": b[j], "kind": "added"} for j in range(j1, j2)]
            else:  # replace: pair lines up, then the leftovers
                left, right = a[i1:i2], b[j1:j2]
                for k in range(max(len(left), len(right))):
                    rows.append({"left": left[k] if k < len(left) else None,
                                 "right": right[k] if k < len(right) else None, "kind": "changed"})  # fmt: skip
        return rows
