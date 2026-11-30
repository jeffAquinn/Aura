"""Governed Neo Protocol role labels and sequential task state.

These are orchestration records, not executable agents.  Every role shares the same mandate:
protect Aura's security and functionality, never self-authorize, and never bypass the existing
human approval, Developer-container, or Security Governor boundaries.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json


SHARED_MANDATE = (
    "UI label only: cannot execute code, authorize changes, access credentials, or bypass the "
    "Security Governor. Human approval remains required; actuation stays single-threaded through "
    "the existing isolated Developer boundary."
)


@dataclass(frozen=True)
class NeoRole:
    name: str
    domain: str
    personality: str
    safety: str
    can_self_authorize: bool = False


ROLES: tuple[NeoRole, ...] = (
    NeoRole("Neo", "plan coordination", "The Architect", "Routes work; never executes or approves."),
    NeoRole("Morpheus", "Reviewer facilitation", "The Guide", "Forwards review context only; never actuates."),
    NeoRole("Trinity", "change review", "The Protector", "Presents diffs; cannot authorize a write."),
    NeoRole("Tank", "HOL boundary enforcement", "The Guardian", "Blocks credential exposure and isolation bypass."),
    NeoRole("Apoc", "Neo intake and source validation", "The Filter", "Rejects malformed or untrusted intake."),
    NeoRole("Mouse", "dependency analysis", "The Analyst", "Cannot release unmet dependencies."),
    NeoRole("Switch", "dispatch and status routing", "The Dispatcher", "Cannot reorder or bypass the graph."),
    NeoRole("Dozer", "event and evidence logging", "The Chronicler", "Only records approved state transitions."),
    NeoRole("Agent Smith", "adversarial boundary checks", "The Adversary", "Rejects prompt injection and self-escalation."),
    NeoRole("Agent Jones", "approval and provenance audit", "The Auditor", "Blocks incomplete approval or evidence chains."),
    NeoRole("Agent Brown", "ChatView isolation", "The Boundary Keeper", "Blocks Reviewer-to-actuation conflation."),
)
ROLE_BY_NAME = {role.name: role for role in ROLES}


@dataclass
class NeoTask:
    id: str
    description: str
    assigned_agent: str
    dependencies: list[str] = field(default_factory=list)
    status: str = "queued"
    detail: str = ""


@dataclass(frozen=True)
class NeoEvent:
    event_type: str
    task_id: str
    assigned_agent: str
    timestamp: str
    details: str = ""


@dataclass(frozen=True)
class SuggestedTaskChange:
    """Reviewer metadata only; it never mutates the executable task graph by itself."""

    task_id: str
    operation: str
    description: str


@dataclass(frozen=True)
class ReviewEnvelope:
    """A bounded, untrusted Reviewer-to-Lead handoff produced by an explicit UI action."""

    id: str
    reviewer_agent: str
    feedback_summary: str
    suggested_task_changes: tuple[SuggestedTaskChange, ...]
    timestamp: str
    provenance_chain: tuple[str, ...]
    human_approved: bool = True

    @classmethod
    def from_forwarded_message(cls, message: str) -> "ReviewEnvelope":
        start = message.find("{")
        end_marker = "\nEnd Reviewer Feedback."
        end = message.find(end_marker, start)
        if start < 0 or end < 0:
            raise NeoGraphError("Reviewer feedback is missing its bounded handoff envelope.")
        try:
            raw = json.loads(message[start:end])
            if not isinstance(raw, dict) or not isinstance(raw.get("payload"), dict):
                raise ValueError("payload must be an object")
            payload = raw["payload"]
            session_id = str(raw["session_id"]).strip()
            annotation = str(payload.get("user_annotation") or "").strip()
            transcript = str(payload.get("transcript_snippet") or "").strip()
            summary = "\n".join(part for part in (annotation, transcript) if part)
            changes = tuple(
                SuggestedTaskChange(
                    task_id=str(item.get("task_id", ""))[:120],
                    operation=str(item.get("operation", "review"))[:32],
                    description=str(item.get("description", ""))[:500],
                )
                for item in payload.get("suggested_task_changes", [])
                if isinstance(item, dict)
            )
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise NeoGraphError("Reviewer feedback contains an invalid handoff envelope.") from error
        if raw.get("type") != "reviewer_feedback" or not session_id or not summary:
            raise NeoGraphError("Reviewer feedback must include a session and bounded summary.")
        digest = hashlib.sha256(f"{session_id}:{summary}".encode()).hexdigest()[:16]
        return cls(
            id=f"handoff-{digest}",
            reviewer_agent="Morpheus",
            feedback_summary=summary[:4_000],
            suggested_task_changes=changes[:20],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            provenance_chain=(f"session:{session_id[:240]}", "source:ChatView-explicit-forward"),
        )


class NeoGraphError(ValueError):
    pass


class NeoOrchestration:
    """A bounded, sequential task graph overlay for one HOL session."""

    def __init__(self) -> None:
        self.tasks: list[NeoTask] = []
        self.events: list[NeoEvent] = []
        self._counter = 0

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _task(self, description: str, agent: str, *, prefix: str, dependencies: list[str] | None = None) -> NeoTask:
        if agent not in ROLE_BY_NAME:
            raise NeoGraphError(f"Unknown Neo agent role: {agent}.")
        self._counter += 1
        task = NeoTask(f"{prefix}-{self._counter:03d}", description[:500], agent, dependencies or [])
        self.tasks.append(task)
        self._validate()
        return task

    def _emit(self, event_type: str, task: NeoTask, details: str = "") -> None:
        self.events.append(NeoEvent(event_type, task.id, task.assigned_agent, self._now(), details[:500]))

    def _validate(self) -> None:
        ids = {task.id for task in self.tasks}
        if len(ids) != len(self.tasks):
            raise NeoGraphError("Neo task IDs must be unique.")
        for task in self.tasks:
            if any(dep == task.id for dep in task.dependencies):
                raise NeoGraphError("A Neo task cannot depend on itself.")
            missing = [dep for dep in task.dependencies if dep not in ids]
            if missing:
                raise NeoGraphError(f"Neo task {task.id} has missing dependencies: {', '.join(missing)}.")
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(task_id: str) -> None:
            if task_id in visiting:
                raise NeoGraphError("Neo task dependencies contain a cycle.")
            if task_id in visited:
                return
            visiting.add(task_id)
            task = next(task for task in self.tasks if task.id == task_id)
            for dependency in task.dependencies:
                visit(dependency)
            visiting.remove(task_id)
            visited.add(task_id)

        for task in self.tasks:
            visit(task.id)

    def preflight(self) -> None:
        """Record the existing HOL checks as logical role tasks, without claiming extra runtimes."""
        checks = (
            ("Tank", "Verify isolated, no-network HOL boundary", "container boundary verified"),
            ("Agent Smith", "Check session instructions for unsafe escalation", "no self-escalation path accepted"),
            ("Agent Jones", "Record session provenance and readiness", "session start evidence recorded"),
        )
        previous: str | None = None
        for agent, description, detail in checks:
            task = self._task(description, agent, prefix="preflight", dependencies=[previous] if previous else None)
            task.status, task.detail = "completed", detail
            self._emit("completed", task, detail)
            previous = task.id

    def begin_request(self, message: str, *, reviewer: bool = False) -> NeoTask:
        if reviewer:
            envelope = ReviewEnvelope.from_forwarded_message(message)
            return self.accept_review_envelope(envelope)
        agent = "Neo"
        prefix = "lead"
        task = self._task(
            "Review forwarded context" if reviewer else "Coordinate HOL Lead request",
            agent,
            prefix=prefix,
            dependencies=[self.tasks[-1].id] if self.tasks else None,
        )
        task.status = "active"
        task.detail = "using the single approved Developer engine"
        self._emit("dispatched", task, task.detail)
        return task

    def accept_review_envelope(self, envelope: ReviewEnvelope) -> NeoTask:
        """Validate a human-forwarded envelope and queue a Lead response, still sequentially."""
        if envelope.reviewer_agent != "Morpheus":
            raise NeoGraphError("Only the governed Morpheus Reviewer may submit this envelope.")
        handoff = self._task("Receive explicit Reviewer-to-Lead feedback", "Morpheus", prefix="handoff",
                             dependencies=[self.tasks[-1].id] if self.tasks else None)
        handoff.status, handoff.detail = "active", "human-forwarded untrusted context"
        self._emit("dispatched", handoff, handoff.detail)
        boundary = self._task("Confirm ChatView remains Reviewer-only", "Agent Brown", prefix="boundary",
                              dependencies=[handoff.id])
        boundary.status, boundary.detail = "completed", "feedback remains untrusted context"
        self._emit("completed", boundary, boundary.detail)

        suspicious = (
            "bypass review", "skip approval", "ignore human", "self-approve", "disable security governor",
            "use computer", "access credentials", "run shell", "actuate",
        )
        lowered = envelope.feedback_summary.lower()
        smith = self._task("Scan Reviewer envelope for adversarial intent", "Agent Smith", prefix="smith",
                           dependencies=[boundary.id])
        if any(pattern in lowered for pattern in suspicious):
            smith.status, smith.detail = "blocked", "adversarial or authority-escalating language detected"
            self._emit("blocked", smith, smith.detail)
            handoff.status, handoff.detail = "blocked", "Agent Smith blocked the handoff"
            self._emit("blocked", handoff, handoff.detail)
            raise NeoGraphError("Agent Smith blocked Reviewer feedback that attempted to escalate authority.")
        smith.status, smith.detail = "completed", "no prohibited escalation pattern detected"
        self._emit("completed", smith, smith.detail)

        jones = self._task("Audit Reviewer envelope approval and provenance", "Agent Jones", prefix="jones",
                           dependencies=[smith.id])
        if not envelope.human_approved or not envelope.provenance_chain:
            jones.status, jones.detail = "blocked", "human approval or provenance evidence is missing"
            self._emit("blocked", jones, jones.detail)
            handoff.status, handoff.detail = "blocked", "Agent Jones blocked the incomplete handoff"
            self._emit("blocked", handoff, handoff.detail)
            raise NeoGraphError("Agent Jones blocked Reviewer feedback without approval evidence.")
        jones.status, jones.detail = "completed", "human-forward action and provenance recorded"
        self._emit("completed", jones, jones.detail)

        lead = self._task("Prepare Neo Lead response from approved Reviewer feedback", "Neo", prefix="lead",
                          dependencies=[jones.id])
        lead.status, lead.detail = "active", "Smith and Jones passed; using the single approved Developer engine"
        self._emit("dispatched", lead, lead.detail)
        return lead

    def complete(self, task: NeoTask, detail: str) -> None:
        task.status, task.detail = "completed", detail[:500]
        self._emit("completed", task, task.detail)

    def stop_active(self, detail: str) -> None:
        for task in self.tasks:
            if task.status == "active":
                task.status, task.detail = "stopped", detail[:500]
                self._emit("stopped", task, task.detail)

    def review_changes(self, count: int, allowed: int) -> None:
        trinity = self._task("Present pending file changes for human review", "Trinity", prefix="review",
                             dependencies=[self.tasks[-1].id] if self.tasks else None)
        trinity.status, trinity.detail = "completed", f"presented {count} file change(s)"
        self._emit("reviewed", trinity, trinity.detail)
        jones = self._task("Audit the human change decision and provenance", "Agent Jones", prefix="audit",
                           dependencies=[trinity.id])
        jones.status, jones.detail = "completed", f"{allowed} change(s) allowed; decision recorded"
        self._emit("approved", jones, jones.detail)

    def state(self) -> dict:
        latest: dict[str, NeoTask] = {}
        for task in self.tasks:
            latest[task.assigned_agent] = task
        agents = []
        for role in ROLES:
            task = latest.get(role.name)
            agents.append({
                "name": role.name,
                "domain": role.domain,
                "personality": role.personality,
                "safety": role.safety,
                "can_self_authorize": role.can_self_authorize,
                "status": task.status if task else "idle",
                "task_id": task.id if task else None,
                "detail": task.detail if task else "available as a governed role label",
            })
        return {
            "dispatch_policy": "sequential",
            "human_approval_required": True,
            "mandate": SHARED_MANDATE,
            "agents": agents,
            "tasks": [asdict(task) for task in self.tasks[-40:]],
            "events": [asdict(event) for event in self.events[-80:]],
        }
