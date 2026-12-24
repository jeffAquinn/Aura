"""The Developer-Agent Workflow (Sprint 6, approved by Gemma).

Specification (written by Aura, approved by the user)
  → Developer (Claude Code or Codex, in the Developer container, in a scratch workspace)
  → Auditor (the Security Governor: Shadow Project, static scan, provenance, the skill's tests in its
    sandbox, Aura's full test suite)
  → at most `repair_rounds` repair rounds (the Auditor's findings go back to the Developer; each failed
    round's Shadow Project is wiped)
  → Code Review (only a build that passed every gate reaches the user's Audit Card)
  → Deploy (the user's click; Sprint 5).

The Developer is a zero-trust external agent: it never touches Aura's repository, and only the
contents of skill/ are taken, then judged by the Governor exactly like any other skill.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aura import lineage
from aura.audit import AuditLog
from aura.config import Settings
from aura.developer import vault_tasks as vt
from aura.developer import workspace as ws
from aura.developer.defense import CONNECTION_CHECK_PROMPT
from aura.developer.engines import CODEX_HOME, ENGINES, Engine, EngineEvent
from aura.developer.model_choice import ModelChoices
from aura.governor.workshop import Task, Workshop
from aura.holds import REFUSAL as HOLD_REFUSAL
from aura.masking import PATTERNS_ONLY, Masker
from aura.secrets import Secrets
from aura.skills import NAME
from aura.state import StateStore, cap
from aura.tools.vault import Vault, VaultError, human_size

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "skills" / "pdf_text"
log = logging.getLogger(__name__)
RUNNING = ("queued", "developing", "auditing", "repairing")
KEEP_SCRATCH = 24 * 3600.0  # seconds a failed or interrupted job's scratch folder is kept, for diagnosis
CREDENTIAL_COPIES = ("codex", "codex.sum")  # an engine's per-run sign-in copy: never kept
CONNECTION_CHECK_TIMEOUT = 90.0


class DeveloperError(ValueError):
    pass


def describe_build(args: dict[str, Any], developer: Developer | None) -> str:
    """The Specification Approval card: who builds what, the hard limits, exactly what leaves this
    Mac, and the specification itself, verbatim (it is all the Developer receives)."""
    engines = developer.engines if developer else ENGINES
    engine = engines.get(str(args.get("engine") or "claude"))
    name, improve = str(args.get("name", "")), bool(args.get("improve"))
    label, vendor = (engine.label, engine.vendor) if engine else (str(args.get("engine")), "the vendor")
    rounds = developer.repair_rounds if developer else 2
    minutes = int((developer.timeout if developer else 600) // 60)
    cost = (f"${developer.budget_usd if developer else 2.0:.2f} total, " if engine and engine.caps_cost
            else f"{engine.plan if engine else 'its plan'}, ")  # fmt: skip
    what = f"improve the installed skill '{name}'" if improve else f"build the new skill '{name}'"
    lines = [
        f"have {label} {what} ({cost}{minutes} minutes per round, up to {rounds} repair rounds):",
        f"    Sent to {vendor}: this specification, the skill format guide and an example skill"
        + (" and the skill's current files" if improve else "") + ". Nothing from your vault or this conversation.",
        "    The result must pass the Security Governor; you review it in the Workshop before anything is installed.",
    ]
    lines += [f"    │ {line}" for line in str(args.get("specification", "")).strip().splitlines()]
    return "\n".join(lines)


def engine_name(value: Any) -> str:
    """"Claude Code" / "claude-code" / "OpenAI Codex" -> "claude" / "codex" (the model's spellings vary)."""
    v = str(value or "claude").strip().lower()
    return "codex" if "codex" in v else "claude" if "claude" in v else v


def describe_task(args: dict[str, Any], developer: Developer | None, vault: Vault) -> str:
    """A vault task's approval card: who gets what (the task and a copy of one folder, measured),
    the limits, and the task itself, verbatim."""
    engines = developer.engines if developer else ENGINES
    engine = engines.get(engine_name(args.get("engine")))
    label, vendor, plan = (engine.label, engine.vendor, engine.plan) if engine else (str(args.get("engine")), "its vendor", "")
    minutes = int((developer.timeout if developer else 600) // 60)
    folder = str(args.get("folder") or ".")
    try:
        vt.check_scope(str(args.get("task", "")), folder)
        name, files, size = vt.measure(vault, folder)
        where = "your whole vault" if name == "." else f"'{name}/' in your vault"
        sent = (f"    Sent to {vendor}: this task and a copy of {where} ({_count(files, 'file')}, {human_size(size)}), "
                f"which {label} reads. Nothing else from your Mac or this conversation.")  # fmt: skip
    except vt.VaultTaskError as e:
        where, sent = f"'{folder}' in your vault", f"    This will be refused: {e}."
    lines = [f"have {label} work on a copy of {where} ({plan + ', ' if plan else ''}up to {minutes} minutes):", sent,
             "    Then you allow or deny each file it changed. Nothing is written to your vault before that."]  # fmt: skip
    lines += [f"    │ {line}" for line in str(args.get("task", "")).strip().splitlines()]
    return "\n".join(lines)


def _epoch(stamp: str) -> float:
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return 0.0


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Build:
    id: str
    skill: str
    engine: str
    specification: str
    improve: bool
    budget_usd: float
    max_rounds: int
    stage: str = "queued"  # queued → developing → auditing → (repairing →)* ready | failed | stopped | interrupted
    round: int = 0
    cost_usd: float = 0.0
    message: str = "Waiting to start…"
    task_id: str | None = None  # the passing round's Workshop task (the Audit Card)
    history: list[dict[str, Any]] = field(default_factory=list)  # one entry per audited round
    feed: deque = field(default_factory=lambda: deque(maxlen=300))  # live status lines
    created: str = field(default_factory=_now)
    finished: str | None = None
    decision: str | None = None  # "deployed" | "rejected": the user's decision on the Audit Card
    recoverable: bool = False  # interrupted by a restart: the Workshop offers Retry
    scratch: str | None = None  # a failed or interrupted build's scratch folder, kept for diagnosis
    stop: threading.Event = field(default_factory=threading.Event, repr=False)
    sink: Callable[[str], None] | None = field(default=None, repr=False)  # the durable feed

    def say(self, text: str) -> None:
        text = cap(text, 500) or ""
        self.feed.append({"t": _now(), "text": text})
        if self.sink is not None:
            self.sink(text)

    def origin(self, label: str) -> dict[str, Any]:
        return {"build": self.id, "engine": label, "round": self.round, "cost_usd": round(self.cost_usd, 4),
                "specification": self.specification, "improve": self.improve}  # fmt: skip

    def public(self, workshop: Workshop | None = None) -> dict[str, Any]:
        stage = self.decision or self.stage
        if stage == "ready" and workshop and self.task_id in workshop.tasks:
            decided = workshop.tasks[self.task_id].stage  # the user's decision, once made
            stage = {"deployed": "deployed", "rejected": "rejected"}.get(decided, stage)
        return {"id": self.id, "skill": self.skill, "engine": self.engine, "improve": self.improve,
                "specification": self.specification, "stage": stage, "round": self.round,
                "max_rounds": self.max_rounds, "cost_usd": round(self.cost_usd, 4), "budget_usd": self.budget_usd,
                "message": self.message, "task_id": self.task_id, "history": self.history,
                "feed": list(self.feed), "created": self.created, "finished": self.finished,
                "recoverable": self.recoverable, "scratch_kept": self.scratch is not None}  # fmt: skip

    def record(self) -> dict[str, Any]:
        """What the state store keeps (the feed is kept separately, bounded)."""
        return {"id": self.id, "skill": self.skill, "engine": self.engine, "specification": self.specification,
                "improve": self.improve, "budget_usd": self.budget_usd, "max_rounds": self.max_rounds,
                "stage": self.stage, "round": self.round, "cost_usd": self.cost_usd, "message": self.message,
                "task_id": self.task_id, "history": self.history, "created": self.created, "finished": self.finished,
                "decision": self.decision, "recoverable": self.recoverable, "scratch": self.scratch}  # fmt: skip

    @classmethod
    def restore(cls, data: dict[str, Any]) -> Build:
        names = {f for f in cls.__dataclass_fields__ if f not in ("feed", "stop", "sink")}
        return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class VaultTask:
    """A job in the vault (ask_developer): run once, then kept until the user has decided on every
    change it brought back."""

    id: str
    engine: str
    task: str
    copy: vt.Copy | None = None
    changes: list[vt.Change] = field(default_factory=list)
    summary: str = ""  # the Developer's own closing words
    error: str | None = None
    stopped: bool = False
    timed_out: bool = False
    stop: threading.Event = field(default_factory=threading.Event, repr=False)

    def record(self, key: str) -> dict[str, Any]:
        """Metadata only: hashes, paths and counts, never file contents or diffs."""
        copy = self.copy
        return {"key": key, "id": self.id, "engine": self.engine, "task": cap(self.task, 300),
                "copy": copy and {"folder": copy.folder, "files": copy.files, "folders": sorted(copy.folders),
                                  "bytes": copy.bytes, "times": copy.times},
                "changes": [{k: v for k, v in vars(c).items() if k != "diff"} for c in self.changes],
                "summary": self.summary, "error": cap(self.error, 500), "stopped": self.stopped,
                "timed_out": self.timed_out}  # fmt: skip

    @classmethod
    def restore(cls, data: dict[str, Any]) -> VaultTask:
        c = data.get("copy")
        copy = vt.Copy(c["folder"], dict(c["files"]), set(c["folders"]), int(c["bytes"]),
                       times={k: int(v) for k, v in (c.get("times") or {}).items()}) if c else None
        return cls(id=data["id"], engine=data["engine"], task=data.get("task", ""), copy=copy,
                   changes=[vt.Change(**ch) for ch in data.get("changes", [])], summary=data.get("summary", ""),
                   error=data.get("error"), stopped=bool(data.get("stopped")), timed_out=bool(data.get("timed_out")))  # fmt: skip


class Developer:
    def __init__(self, settings: Settings, workshop: Workshop, container: Any, secrets: Secrets, audit: AuditLog,
                 engines: dict[str, Engine] | None = None, budget_usd: float = 2.0, timeout: float = 600,
                 repair_rounds: int = 2, example: Path = EXAMPLE, state: StateStore | None = None,
                 masker: Masker | None = None):  # fmt: skip
        self.settings = settings
        self.workshop = workshop
        self.container = container
        self.secrets = secrets
        self.audit = audit
        self.engines = engines or ENGINES
        self.budget_usd = budget_usd
        self.timeout = timeout
        self.repair_rounds = repair_rounds
        self.example = example
        self.builds: dict[str, Build] = {}
        self.tasks: dict[str, VaultTask] = {}  # vault tasks awaiting the user's decisions, by tool call
        self.connection_checks: dict[str, dict[str, str | None]] = {}
        self.on_ready: Callable[[Build], None] = lambda b: None  # e.g. a spoken status line
        self.policy: Callable[[], Any] | None = None  # the active holds (the Vault's), set where Aura is built
        self.librarian: Any = None  # aura.librarian.Librarian (Sprint 8), set where Aura is built
        self._records_lock = threading.Lock()  # one writer at a time for a build's record file
        self.containment: Any = None  # aura.containment.Containment: told when a job or build reaches its end (T5)
        self._busy = threading.Lock()
        self.state = state or StateStore(None)
        self.masker = masker or PATTERNS_ONLY
        # The model and effort `</>` sessions and ask_developer jobs run on (the user, 2026-12-22).
        self.models = ModelChoices(settings.data_dir / "developer_models.json",
                                   getattr(self.engines.get("codex"), "home", CODEX_HOME))
        self._recover()
        self.sweep()

    def _ended(self, holder: str) -> None:
        if self.containment is not None:
            try:
                self.containment.ended(holder)
            except Exception:  # a stop that can't be confirmed stays as it is
                log.warning("the end of %s couldn't be recorded for its stop", holder.split(":")[0], exc_info=True)

    # ── restart recovery ────────────────────────────────────────────────────────────────────

    def _recover(self) -> None:
        """Builds and vault tasks from before a restart. Nothing that was running is resumed or
        rerun: it is marked interrupted, its log kept. A vault task whose changes were waiting
        for the user's decisions is restored, so the decisions can still be made (each write is
        still guarded by the hash its file had when it was copied)."""
        for build_id, stage, data in self.state.records("build"):
            build = Build.restore(data)
            build.feed.extend(self.state.events("build", build_id))
            stopped = self.state.stop_of(lineage.holder("build", build_id)) is not None  # T5-6: a stop outlives a restart
            if stage in RUNNING:
                build.stage, build.recoverable, build.finished = "interrupted", not stopped, _now()
                build.message = (f"Aura restarted while this build was {stage}. Nothing was installed; its "
                                 "log is kept. " + ("A security hold stopped it: a new build starts clean."
                                                    if stopped else "Retry to build it again."))  # fmt: skip
                build.scratch = str(self._dir(build)) if self._dir(build).exists() else None
            elif stage == "ready" and build.decision is None and build.task_id not in self.workshop.tasks:
                build.stage, build.recoverable = "interrupted", not stopped
                build.message = ("Aura restarted before you reviewed this build, and its Audit Card couldn't "
                                 "be kept. Nothing was installed. " + ("A security hold stopped it: a new build starts clean."
                                                                       if stopped else "Retry to build it again."))  # fmt: skip
            self._attach(build)
            if build.stage != stage:
                self._save(build)
        self.state.prune_records("build", keep_states=RUNNING)
        for key, state, data in self.state.records("vault_task"):
            work = self.settings.dev_dir / data["id"] / "work"
            if state == "awaiting" and work.is_dir():
                self.tasks[key] = VaultTask.restore(data)
                continue
            if state in ("running", "awaiting", "finishing"):
                why = {"running": "while the developer was working on it",
                       "awaiting": "and its working copy was gone",
                       "finishing": "while your allowed changes were being written (some may have been)"}[state]  # fmt: skip
                data["message"] = f"Aura restarted {why}. Nothing more was written to your vault."
                data["interrupted"] = _now()
                self.state.put_record("vault_task", key, "interrupted", data)
                self.audit.record("vault_task_interrupted", task=data["id"], was=state)

    def sweep(self) -> None:
        """Clean scratch folders (idempotent, so a cleanup cut short finishes on the next start).
        Kept: an awaiting vault task's working copy, and a failed or interrupted job's folder for
        KEEP_SCRATCH. An engine's sign-in copy is never kept."""
        root = self.settings.dev_dir
        if not root.is_dir():
            return
        keep: dict[str, float] = {}  # folder name -> until (monotonic-free: epoch seconds)
        for t in self.tasks.values():
            keep[t.id] = float("inf")
        for b in self.builds.values():
            if b.stage in RUNNING:
                keep[b.id] = float("inf")
            elif b.scratch and b.finished:
                keep[b.id] = _epoch(b.finished) + KEEP_SCRATCH
        for _, state, data in self.state.records("vault_task", ("interrupted",)):
            keep[data["id"]] = _epoch(data.get("interrupted") or _now()) + KEEP_SCRATCH
        for folder in root.iterdir():
            if not folder.is_dir() or not folder.name.startswith(("b-", "v-")):
                continue
            for name in CREDENTIAL_COPIES:  # left behind only if a run was cut off
                target = folder / name
                shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
            if time.time() >= keep.get(folder.name, 0.0):
                shutil.rmtree(folder, ignore_errors=True)
                build = self.builds.get(folder.name)
                if build is not None and build.scratch:
                    build.scratch = None
                    self._save(build)

    def recovery(self) -> list[dict[str, Any]]:
        """Interrupted work, for the Workshop's recovery section."""
        out = [{"kind": "build", "id": b.id, "title": f"Build of '{b.skill}' ({self._label(b.engine)})",
                "message": b.message, "when": b.finished or b.created, "scratch_kept": b.scratch is not None,
                "actions": ["retry", "dismiss"]}
               for b in sorted(self.builds.values(), key=lambda b: b.created, reverse=True) if b.recoverable]  # fmt: skip
        out += [{"kind": "vault_task", "id": key, "title": f"Vault job for {self._label(data['engine'])}: {cap(data.get('task', ''), 80)}",
                 "message": data.get("message", ""), "when": data.get("interrupted", ""),
                 "scratch_kept": (self.settings.dev_dir / data["id"]).is_dir(), "actions": ["dismiss"]}
                for key, _, data in self.state.records("vault_task", ("interrupted",))]  # fmt: skip
        return out

    def dismiss(self, item_id: str) -> None:
        """Clear one recovery item (idempotent): its log stays in the audit trail."""
        if (build := self.builds.get(item_id)) is not None:
            if build.recoverable or build.scratch:
                build.recoverable = False
                if build.scratch:
                    shutil.rmtree(build.scratch, ignore_errors=True)
                    build.scratch = None
                self._save(build)
            return
        found = self.state.record("vault_task", item_id)
        if found is None:
            raise DeveloperError("nothing to dismiss with that id")
        state, data = found
        if state != "interrupted":
            raise DeveloperError("that job isn't interrupted")
        shutil.rmtree(self.settings.dev_dir / data["id"], ignore_errors=True)
        self.state.delete_record("vault_task", item_id)

    def retry(self, build_id: str) -> Build:
        old = self.builds.get(build_id)
        if old is not None and self.state.stop_of(lineage.holder("build", build_id)) is not None:
            raise DeveloperError("this build was stopped by a security hold, so it can't be retried; a new build starts clean")
        if old is None or not old.recoverable:
            raise DeveloperError("only an interrupted build can be retried")
        # T4i-4: started by the user, but its specification is the old build's, which came from a
        # conversation: started as the old build, so the new one is linked from it.
        with lineage.acting_for(lineage.holder("build", old.id)):
            build = self.start(old.skill, old.specification, old.engine, old.improve,
                               legacy=ws.mechanics(old.specification) is None)  # approved before Mechanics existed
        self.dismiss(build_id)
        return build

    def task_decided(self, task_id: str, stage: str) -> None:
        """The user decided on an Audit Card: remember it on the build (it outlives a restart)."""
        for build in list(self.builds.values()):  # a copy: a build may start while a note is being written
            if build.task_id == task_id and stage in ("deployed", "rejected"):
                build.decision = stage
                self._save(build)
                try:  # the record file and the Librarian's note now say what the user decided
                    self._keep(build)
                except OSError as error:  # the decision stands, and is in the state store: the next start writes it
                    self._noted("build_record_failed", build.id, error)

    def _label(self, engine: str) -> str:
        return self.engines[engine].label if engine in self.engines else engine

    def _attach(self, build: Build) -> None:
        build.sink = lambda text, build_id=build.id: self.state.add_event("build", build_id, text)
        self.builds[build.id] = build

    def _save(self, build: Build) -> None:
        self.state.put_record("build", build.id, build.stage, build.record())

    def _stage(self, build: Build, stage: str, message: str | None = None, say: bool = False) -> None:
        """Every transition is saved before the work it starts."""
        build.stage = stage
        if message is not None:
            build.message = message
            if say:
                build.say(message)
        self._save(build)

    # ── status ──────────────────────────────────────────────────────────────────────────────

    def engines_status(self) -> list[dict[str, Any]]:
        docker = self.container.problem()
        return [self._engine_status(e, docker or e.problem(self.secrets)) for e in self.engines.values()]

    def _engine_status(self, engine: Engine, problem: str | None = None) -> dict[str, Any]:
        check = self.connection_checks.get(engine.name, {})
        return {"name": engine.name, "label": engine.label, "vendor": engine.vendor, "caps_cost": engine.caps_cost,
                "problem": problem, "check_state": check.get("state"), "check_message": check.get("message"),
                "checked_at": check.get("checked_at"), **self.models.public(engine.name)}  # fmt: skip

    def check_connection(self, engine_name: str) -> dict[str, Any]:
        """Prove one signed-in Developer can answer in an empty, read-only workspace.

        This deliberately does not use a vault copy or Aura source tree, and is separate from a
        build or ``ask_developer`` task: no user files can be changed or sent during the check.
        """
        if engine_name not in self.engines:
            raise DeveloperError(f"unknown developer '{engine_name}' (choose: {', '.join(self.engines)})")
        engine = self.engines[engine_name]
        if problem := (self.container.problem() or engine.problem(self.secrets)):
            self._set_connection_check(engine.name, "unavailable", problem)
            self.audit.record("developer_connection_check", engine=engine.name, result="unavailable")
            return self._engine_status(engine, problem)
        if self.running() or not self._busy.acquire(blocking=False):
            raise DeveloperError("Claude Code or Codex is busy with another job; wait for it to finish before checking an account")
        root = self.settings.dev_dir / ("c-" + uuid.uuid4().hex[:8])
        try:
            work = root / "work"
            work.mkdir(parents=True)
            outcome = self.container.run(engine, work, root, CONNECTION_CHECK_PROMPT, 0.0,
                                         CONNECTION_CHECK_TIMEOUT, lambda _event: None, threading.Event(),
                                         workspace_read_only=True)
            if outcome.ok and outcome.exit_code == 0 and not outcome.timed_out and not outcome.stopped:
                self._set_connection_check(engine.name, "verified", "Verified with your connected account in an isolated read-only workspace.")
            else:
                detail = outcome.error or outcome.result or "The developer did not report a successful response."
                if outcome.timed_out:
                    detail = f"Timed out after {int(CONNECTION_CHECK_TIMEOUT)} seconds."
                elif outcome.stopped:
                    detail = "Stopped before the account check finished."
                self._set_connection_check(engine.name, "failed", cap(self.masker.mask(detail), 500) or "Connection check failed.")
            state = self.connection_checks[engine.name]["state"]
            self.audit.record("developer_connection_check", engine=engine.name, result=state)
            return self._engine_status(engine)
        except Exception as err:  # noqa: BLE001: a connection check must become an inspectable status
            self._set_connection_check(engine.name, "failed", cap(self.masker.mask(str(err)), 500) or "Connection check failed.")
            self.audit.record("developer_connection_check", engine=engine.name, result="failed")
            return self._engine_status(engine)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            self._busy.release()

    def _set_connection_check(self, engine: str, state: str, message: str) -> None:
        self.connection_checks[engine] = {"state": state, "message": message, "checked_at": _now()}

    def running(self) -> Build | None:
        return next((b for b in self.builds.values() if b.stage in ("queued", "developing", "auditing", "repairing")), None)

    # ── start / stop ────────────────────────────────────────────────────────────────────────

    def check(self, skill: str, specification: str, engine: str, improve: bool, legacy: bool = False) -> Engine:
        """Every reason a build can't start, raised before anything leaves this Mac. `legacy`: a
        retry of a specification approved before Mechanics was required (the audit notes it)."""
        if not NAME.match(skill):
            raise DeveloperError("the skill name must be lowercase letters, digits and underscores (2-40 characters)")
        if engine not in self.engines:
            raise DeveloperError(f"unknown developer '{engine}' (choose: {', '.join(self.engines)})")
        if problems := ws.check_specification(specification, require_mechanics=not legacy):
            raise DeveloperError("the specification isn't complete: " + "; ".join(problems))
        installed = (self.settings.skills_dir / skill).is_dir()
        if improve and not installed:
            raise DeveloperError(f"there is no installed skill called '{skill}' to improve")
        if not improve and installed:
            raise DeveloperError(f"'{skill}' is already installed; ask to improve it instead")
        e = self.engines[engine]
        if problem := (self.container.problem() or e.problem(self.secrets)):
            raise DeveloperError(f"{e.label} isn't ready: {problem}")
        if self.running():
            raise DeveloperError("another build is running; wait for it or stop it in the Workshop")
        if self._busy.locked():
            raise DeveloperError("Claude Code or Codex is busy with a task in the vault; try again when it's done")
        return e

    def start(self, skill: str, specification: str, engine: str = "claude", improve: bool = False,
              wait: bool = False, legacy: bool = False) -> Build:  # fmt: skip
        e = self.check(skill, specification, engine, improve, legacy)
        build = Build(id="b-" + uuid.uuid4().hex[:8], skill=skill, engine=engine, specification=specification.strip(),
                      improve=improve, budget_usd=self.budget_usd if e.caps_cost else 0.0,
                      max_rounds=1 + self.repair_rounds)  # fmt: skip
        # Security T4i-4: a build has its own name in the lineage records, linked both ways with the
        # conversation whose tool call started it (its specification comes from there, and its
        # result goes back there) before anything runs.
        who = lineage.holder("build", build.id)
        try:
            self._begin(getattr(self.workshop, "records", None), who)
        except OSError as error:
            raise DeveloperError("The build couldn't be recorded, so it didn't start.") from error
        self._attach(build)
        self._save(build)  # persisted before any work starts
        self.audit.record("build_started", build=build.id, skill=skill, engine=engine, improve=improve,
                          specification_chars=len(build.specification))  # fmt: skip
        def run() -> None:  # as the build: what the Workshop copies into the Vault for it is its output
            with lineage.acting_for(who):
                self._run(build, e)
        if wait:
            run()
        else:
            threading.Thread(target=run, daemon=True, name=f"build-{build.id}").start()
        return build

    def stop(self, build_id: str) -> Build:
        build = self.builds.get(build_id)
        if build is None:
            raise DeveloperError("no such build")
        if build.stage in RUNNING and not build.stop.is_set():  # idempotent: a second stop changes nothing
            build.stop.set()
            build.say("Stopping…")
        return build

    # ── vault tasks (ask_developer) ─────────────────────────────────────────────────────────

    def run_task(self, key: str, task: str, engine: str, folder: str, vault: Vault,
                 on_status: Callable[[str], None] = lambda s: None) -> VaultTask:  # fmt: skip
        """Copy the folder, let the engine work on the copy (blocking, up to the time limit), and
        collect its changes. `key` (the tool call) finds the result again when the user decides."""
        if key in self.tasks:
            return self.tasks[key]
        if self.state.record("vault_task", key) is not None:  # known, but not resumable: never run twice
            raise DeveloperError("this job was interrupted when Aura restarted and isn't run again; ask for it "
                                 "again to start a fresh one")  # fmt: skip
        engine = engine_name(engine)
        try:
            vt.check_task(task, folder)
        except vt.VaultTaskError as e:
            raise DeveloperError(str(e)) from e
        if engine not in self.engines:
            raise DeveloperError(f"unknown developer '{engine}' (choose: {', '.join(self.engines)})")
        e = self.engines[engine]
        if problem := (self.container.problem() or e.problem(self.secrets)):
            raise DeveloperError(f"{e.label} isn't ready: {problem}")
        if self.running() or not self._busy.acquire(blocking=False):
            raise DeveloperError("Claude Code or Codex is busy with another job (see the Workshop); try again when it's done")
        try:
            t = VaultTask(id="v-" + uuid.uuid4().hex[:8], engine=engine, task=task.strip())
            root = self.settings.dev_dir / t.id
            try:
                # Security T4i: the job has its own name in the lineage records. What it is given is
                # recorded for it before the engine sees the copy, and stays on record after it ends.
                self._begin_job(vault, t.id)
                with lineage.acting_for(lineage.holder("job", t.id)):
                    t.copy = vt.prepare(vault, folder, root / "work")
            except (vt.VaultTaskError, VaultError, OSError) as err:
                shutil.rmtree(root, ignore_errors=True)
                raise DeveloperError(str(err)) from err
            self.tasks[key] = t
            self.state.put_record("vault_task", key, "running", t.record(key))  # before the engine starts
            self.audit.record("vault_task_started", task=t.id, engine=engine, folder=t.copy.folder,
                              files=len(t.copy.files), bytes=t.copy.bytes, task_chars=len(t.task))  # fmt: skip
            on_status(f"{e.label} is working on a copy of {_count(len(t.copy.files), 'file')}…")
            said: list[str] = []

            def on_event(event: EngineEvent) -> None:
                if event.kind == "status" and event.text:
                    on_status(f"{e.label}: {event.text}")
                elif event.kind == "message" and event.text:
                    said.append(event.text)

            outcome = lineage.run_as(lineage.holder("job", t.id),  # T4j: the job's send, not the conversation's
                                     self.container.run, self.models.apply(e), root / "work", root, vt.prompt(t.task, t.copy.folder, vault),
                                         0.0, self.timeout, on_event, t.stop)
            t.stopped, t.timed_out, t.error = outcome.stopped or t.stop.is_set(), outcome.timed_out, outcome.error
            t.error = self.masker.mask(t.error) if t.error else None
            t.summary = cap(self.masker.mask(outcome.result if outcome.result not in ("", "done")
                                             else (said[-1] if said else "")), 2000) or ""  # fmt: skip
            if not (t.stopped or t.error):
                t.changes = vt.collect(vault, t.copy, root / "work")
                if note := vt.left_behind(vault, t.copy, root / "work"):
                    t.summary = f"{t.summary}\n\n{note}".strip()
            self.state.put_record("vault_task", key, "awaiting", t.record(key))
            self.audit.record("vault_task_ran", task=t.id, engine=engine, changes=len(t.changes), stopped=t.stopped,
                              timed_out=t.timed_out, error=bool(t.error))  # fmt: skip
            self._ended(lineage.holder("job", t.id))  # T5: its engine has ended; a stop waiting for that is confirmed
            return t
        finally:
            self._busy.release()

    @staticmethod
    def _begin_job(vault: Vault, job_id: str) -> str | None:
        """Start the job's own lineage record and link it both ways with whoever started it (the
        conversation whose tool call this is): the task's words come from there, and the job's summary
        and diffs go back there. Both before it starts, so no failure later can leave a result with
        no link (code review, 2026-12-23). Returns that starter. A starter whose history is unknown
        hands that on. Raises OSError when it can't be saved: the job doesn't start."""
        return Developer._begin(getattr(vault.holds, "lineage", None), lineage.holder("job", job_id))

    @staticmethod
    def _begin(records: Any, job: str) -> str | None:
        starter = lineage.current()
        if records is None:
            return starter
        records.begin(job)
        if starter is not None:
            records.passes(starter, job)
            records.passes(job, starter)  # a starter from before the records stays unknown
        return starter

    def finish_task(self, key: str, vault: Vault, allowed: list[bool] | None = None) -> list[str]:
        """Write the changes the user allowed (none when `allowed` is None), then drop the copy."""
        # awaiting → finishing, atomically: a second finish (a retried approval) writes nothing.
        if not self.state.transition("vault_task", key, ("awaiting", "running"), "finishing"):
            self.tasks.pop(key, None)
            return []
        t = self.tasks.pop(key, None)
        if t is None:
            self.state.delete_record("vault_task", key)
            return []
        try:
            if allowed is None or t.copy is None:
                return []
            stopped = getattr(getattr(vault.holds, "lineage", None), "stopped", None)
            if stopped is not None and stopped(lineage.holder("job", t.id)):
                # T5-4: asked before the first change, so a stopped job's proposal is never partly applied.
                return [f"Not applied: this work was stopped: {change.headline()}" for change in t.changes]
            with lineage.acting_for(lineage.holder("job", t.id)):  # T4i: what is written is the job's output
                return vt.apply(vault, t.copy, self.settings.dev_dir / t.id / "work", t.changes, allowed)
        finally:
            shutil.rmtree(self.settings.dev_dir / t.id, ignore_errors=True)
            self.state.delete_record("vault_task", key)
            self.audit.record("vault_task_finished", task=t.id, allowed=sum(allowed or []), changes=len(t.changes))

    def stop_build(self, build_id: str) -> bool:
        """Tell the build with this id to stop (Security T5-3). True if it was running."""
        build = self.builds.get(build_id)
        if build is None or build.stage not in RUNNING:
            return False
        if not build.stop.is_set():
            build.stop.set()
            build.say("Stopping…")
        return True

    def stop_task(self, task_id: str) -> bool:
        """Tell the vault task with this id (v-…) to stop (Security T5-3). True if it was running: a
        task is kept under its tool call's id, so it is found by its own."""
        told = False
        for key, t in list(self.tasks.items()):
            if t.id == task_id:
                t.stop.set()
                found = self.state.record("vault_task", key)
                told = told or (found is not None and found[0] == "running")  # awaiting a decision: nothing is running
        return told

    def stop_tasks(self) -> None:
        """Stop any vault task that's running (e.g. the user pressed Stop in the chat)."""
        for t in self.tasks.values():
            t.stop.set()

    # ── the workflow ────────────────────────────────────────────────────────────────────────

    def _run(self, build: Build, engine: Engine) -> None:
        with self._busy:
            try:
                self._workflow(build, engine)
            except Exception as e:  # noqa: BLE001: any failure ends the build safely, nothing installed
                build.stage, build.message = "failed", cap(self.masker.mask(f"The build couldn't finish: {e}"), 600)
            finally:
                build.finished = _now()
                folder = self._dir(build)
                if build.stage == "failed" and folder.exists():  # kept for diagnosis, then swept
                    for name in CREDENTIAL_COPIES:
                        target = folder / name
                        shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
                    build.scratch = str(folder)
                else:
                    shutil.rmtree(folder, ignore_errors=True)  # the scratch workspace and run files
                self._save(build)
                self._record(build)
                self._ended(lineage.holder("build", build.id))  # T5: a stop that was waiting for this is confirmed
                if build.stage == "ready":
                    self.on_ready(build)

    def _workflow(self, build: Build, engine: Engine) -> None:
        root = self._dir(build)
        work = root / "work"
        current = self.settings.skills_dir / build.skill if build.improve else None
        if current is not None and any(path.is_symlink() for path in current.rglob("*")):
            raise DeveloperError("The installed skill holds a link, so it can't be copied for a build.")
        ws.prepare(work, build.specification, self.example, current)
        if current is not None:
            try:
                self._given(build, current, work / "skill")
            except Exception:
                shutil.rmtree(work, ignore_errors=True)  # the engine never sees a copy that wasn't checked and recorded
                raise
        prompt = ws.first_prompt(build.skill, build.improve)

        while build.round < build.max_rounds:
            build.round += 1
            self._stage(build, "developing", f"{engine.label} is writing the skill (round {build.round} of "
                                             f"{build.max_rounds})…", say=True)  # fmt: skip
            budget = max(build.budget_usd - build.cost_usd, 0.0)
            if engine.caps_cost and budget < 0.05:
                self._stage(build, "failed", f"The ${build.budget_usd:.2f} budget is used up.")
                return
            outcome = self.container.run(engine, work, root, prompt, budget, self.timeout, self._listener(build), build.stop)
            if engine.caps_cost:  # a plan's notional cost isn't a bill: only a capped engine counts it
                build.cost_usd += outcome.cost_usd
            if outcome.stopped or build.stop.is_set():
                self._stage(build, "stopped", "Stopped. Nothing was installed.")
                return
            if outcome.error:
                self._stage(build, "failed", cap(f"{engine.label} couldn't run: {self.masker.mask(outcome.error)}", 600))
                return
            if outcome.timed_out:
                build.say(f"{engine.label} ran out of time ({int(self.timeout // 60)} minutes); auditing what it wrote.")

            findings = self._audit(build, engine, work)
            if not findings:
                return  # ready, or it needs a module: its card awaits the user
            if build.round >= build.max_rounds:
                self._stage(build, "failed", f"{engine.label} couldn't produce a skill that passes every check in "
                                             f"{build.max_rounds} rounds. Nothing was installed.")  # fmt: skip
                return
            self._stage(build, "repairing")
            build.say(f"Round {build.round} didn't pass ({_count(len(findings), 'finding')}); sent back to {engine.label}.")
            prompt = ws.repair_prompt(build.skill, build.round, findings)

    def _given(self, build: Build, folder: Path, copy: Path) -> None:
        """The installed skill a build is given: every file of the copy the engine will read (`copy`,
        made from `folder` in the Vault), checked against the holds and recorded as the build's input
        before the engine starts (T4i-4). The copy is what is hashed, so what is recorded is what is
        given."""
        records = getattr(self.workshop, "records", None)
        policy = self.policy() if self.policy is not None else None
        files = []
        for path in sorted(copy.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            data, source = path.read_bytes(), folder / path.relative_to(copy)
            if policy is not None and policy.restricted and policy.matches(source, hashlib.sha256(data).hexdigest(), missing_ok=True):
                raise DeveloperError(HOLD_REFUSAL)
            files.append((source, hashlib.sha256(data).hexdigest()))
        if records is not None and files:
            records.read_many(lineage.holder("build", build.id), files)

    def _audit(self, build: Build, engine: Engine, work: Path) -> list[str]:
        """Run the Governor on this round. Returns the findings to fix ([] if it passed)."""
        if missing := ws.has_skill(work):
            findings = [f"skill/{f} is missing" for f in missing]
            build.history.append({"round": build.round, "task": None, "passed": False, "findings": findings})
            return findings
        self._stage(build, "auditing", f"The Security Governor is auditing round {build.round} (tests included)…", say=True)
        task = self.workshop.propose(build.skill, wait=True, source=ws.collected(work), origin=build.origin(engine.label))
        findings = self._findings(task)
        build.history.append({"round": build.round, "task": task.id, "passed": not findings, "findings": findings,
                              "risk": task.report.risk if task.report else None})  # fmt: skip
        if findings and (wanted := self.workshop.keep_for_request(task, ws.collected(work))):
            build.task_id = task.id
            self._stage(build, "failed", wanted, say=True)
            return []
        if findings:
            self.workshop.discard(task.id, f"Round {build.round} didn't pass; sent back to {engine.label}.")
            return findings
        build.task_id = task.id
        self._stage(build, "ready", f"Ready for your review: passed every check in round {build.round}.", say=True)
        return []

    @staticmethod
    def _findings(task: Task) -> list[str]:
        if task.stage != "awaiting" or task.report is None:
            return [task.message or "the audit couldn't finish"]
        report = task.report
        if not report.blocked:
            return []
        out = [f"[{f.severity}] {f.message}" + (f" ({f.detail})" if f.detail else "")
               for f in report.findings if f.severity in ("red", "reject")]  # fmt: skip
        out += [f"test {t['name']} failed: {t.get('detail', '')[-600:]}" for t in report.tests if t["status"] != "passed"]
        if not report.tests:
            out.append("no tests ran")
        if (report.suite or {}).get("failed"):
            out.append(f"Aura's test suite failed: {report.suite.get('summary', '')}")
        return out or ["the audit blocked this skill"]

    def _listener(self, build: Build) -> Callable[[EngineEvent], None]:
        def on_event(event: EngineEvent) -> None:
            if event.kind in ("status", "message") and event.text:
                text = self.masker.mask(event.text)
                build.say(text if event.kind == "status" else f"“{cap(text, 400)}”")

        return on_event

    def _dir(self, build: Build) -> Path:
        return self.settings.dev_dir / build.id

    def _record(self, build: Build) -> None:
        """Every build's record, for the Librarian (Sprint 8) and the audit trail."""
        self.audit.record("build_finished", build=build.id, skill=build.skill, engine=build.engine, stage=build.stage,
                          rounds=build.round, cost_usd=round(build.cost_usd, 4))  # fmt: skip
        self._keep(build)

    def _write_record(self, build: Build) -> dict[str, Any]:
        """The build's record in the data folder as it stands now: the user's decision included, once made.
        Replaced whole or not at all, one writer at a time: it is the lasting record of the build."""
        folder = self.settings.data_dir / "builds"
        folder.mkdir(parents=True, exist_ok=True)
        record = {k: v for k, v in build.public().items() if k != "feed"}
        path, text = folder / f"{build.id}.json", json.dumps(record, indent=2) + "\n"
        with self._records_lock:
            try:
                level = path.read_text(encoding="utf-8") == text
            except (OSError, ValueError):
                level = False
            if not level:  # a start finds most of them level, and leaves those files alone
                temporary = folder / f".{build.id}.{uuid.uuid4().hex}.tmp"
                try:
                    temporary.write_text(text, encoding="utf-8")
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
        return record

    def _noted(self, event: str, build: str, error: Exception) -> None:
        """An audit line for a record or a note that couldn't be kept. Never raises: the audit log is a
        file on the same drive, and a decision or a start must not fail for it."""
        try:
            self.audit.record(event, build=build, error=type(error).__name__)
        except Exception:  # noqa: BLE001
            log.warning("%s for build %s (%s) couldn't be audited", event, build or "(all)", type(error).__name__)

    def _keep(self, build: Build) -> None:
        """The record file, then its note in the Vault (librarian.py). The note is the Librarian's: a
        failure of it is audited and reaches neither the build nor the decision."""
        record = self._write_record(build)
        if self.librarian is not None:
            try:
                self.librarian.archive(record)
            except Exception as error:  # noqa: BLE001 - an archive is a record of a build, never its failure
                self._noted("build_archive_failed", build.id, error)

    def archive_finished(self) -> dict[str, int]:
        """At start (Sprint 8): every finished build's record file is brought level with what the state
        store kept, then the Librarian archives every record that has no current note. The file is the
        lasting record (the state store keeps the newest builds only), so this is where it catches up
        after a decision whose write failed, a stop between the two saves, or an Aura from before the
        Librarian, which never wrote a decision to the file. One record that can't be written is audited
        and the rest go on. Counts by result, {} without a Librarian or when it failed. Never raises."""
        if self.librarian is None:
            return {}
        for build in list(self.builds.values()):
            if build.finished and build.stage not in RUNNING:
                try:
                    self._write_record(build)
                except Exception as error:  # noqa: BLE001 - this one waits for the next start
                    self._noted("build_record_failed", build.id, error)
        try:
            return dict(self.librarian.catch_up())
        except Exception as error:  # noqa: BLE001 - the server starts without it
            self._noted("build_archive_failed", "", error)
            return {}
