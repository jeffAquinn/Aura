"""Owner-only review. Only consent and approved records survive restart."""

import threading
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from aura.audit import asked_by
from aura.moments import awe_ha
from aura.moments.baseline import Baselines, InputMode
from aura.moments.breakthrough import PlanObserver
from aura.moments.models import Identifier, Kind, Moment, Text
from aura.moments.service import Moments
from aura.moments.store import read, replace
from aura.tools import vault_map


class Options(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    recognition: bool = False
    personalized: bool = False
    acoustic: bool = False
    permanent: bool = False


class Preferences(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    vault: str
    options: Options


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal[
        "options", "list", "configure", "reset", "create", "acknowledge", "dismiss", "approve", "delete"
    ]
    options: Options | None = None
    kind: Kind | None = None
    before: Text | None = None
    change: Text | None = None
    id: Identifier | None = None
    revision: int | None = Field(default=None, ge=1)


class Review:
    def __init__(self, data, vault, mask):
        self.vault = vault
        self.mask = mask
        self.service = Moments(data, vault.root)
        self.options = Options()
        try:
            if (data / "moments").is_dir():
                with self.service.store.private_directory() as fd:
                    raw = read(fd, "preferences.json")
                if raw:
                    saved = Preferences.model_validate_json(raw)
                    if saved.vault == str(vault.root.resolve()) and (
                        saved.options.recognition or not (saved.options.personalized or saved.options.acoustic)
                    ):
                        self.options = saved.options
        except (OSError, ValueError):
            pass  # Invalid or inaccessible consent always means off.
        self.baselines = Baselines()
        self.observer = PlanObserver(mask)
        self.previous = None
        self.lock = threading.RLock()
        self.generation = 0
        self.seen = {}

    def expire(self):
        with self.lock:
            self.service.expire()
            now = self.service.clock()
            self.observer.pending = {k: v for k, v in self.observer.pending.items() if v[0] > now}

    def plan(self, old, new):
        if not self.options.recognition or asked_by() != "user":
            return
        with self.lock:
            if self.options.recognition:
                item = self.observer.observe(old, new, self.service.clock())
                if item:
                    self.add(item, ("plan", new.id, new.version))

    def add(self, item, event):
        if event in self.seen:
            return
        self.seen[event] = True
        if len(self.seen) > 512:
            del self.seen[next(iter(self.seen))]
        retaining = self.options.permanent and item.source == "plan" and item.validation == "verified"
        self.service.suggest(item, retaining=retaining)
        if retaining:
            try:
                self.retain(item)
            finally:
                if len(self.service.pending()) > 32:
                    self.service.dismiss(item.id, item.revision)

    def retain(self, item):
        # The owner opted in before this validation. Leave the draft reviewable on write failure.
        self.service.approve(item.id, item.revision)
        self.vault.audit.record("vault_moment_review", decision="retained")
        vault_map.refresh(self.vault)

    def turn(self, thread, event, text, mode, generation):
        with self.lock:
            if generation != self.generation or not self.options.recognition or ("chat", event) in self.seen:
                return
            if len(text) > 1000 or not text.strip():
                self.previous = None
                return
            mode = InputMode.model_validate(mode or {})
            delivery = mode.delivery if mode.mode == "dictated" and self.options.acoustic else None
            previous = self.previous[1] if self.previous and self.previous[0] == thread else None
            context, cues = awe_ha.signals(text, previous, set())
            self.previous = (thread, context)
            if self.options.personalized and mode.mode != "edited":
                cues.update(
                    self.baselines.observe(
                        mode.mode, context, len(text.split()), sum(c in "!?.…" for c in text), delivery
                    )
                )
            if delivery and delivery.pause >= 0.5 and (delivery.pitch >= 0.3 or delivery.energy >= 9):
                cues.add("delivery")
            if awe_ha.candidate(cues):
                self.add(
                    Moment(
                        kind="awe-ha",
                        source="chat",
                        previous_state="Earlier understanding unspecified",
                        proposed_change=" ".join(self.mask(text).split())[:1000],
                        evidence_refs=(f"Turn {event}", *sorted(cues)),
                    ),
                    ("chat", event),
                )

    def decide(self, body):
        if asked_by() != "user":
            raise PermissionError
        with self.lock:
            action = body.action
            service = self.service
            service.expire()
            if action == "options":
                return {"options": self.options, "pending": [], "saved": []}
            if action in ("configure", "reset"):
                previous = self.options
                if action == "configure":
                    if not body.options or (
                        not body.options.recognition and (body.options.personalized or body.options.acoustic)
                    ):
                        raise ValueError("Invalid consent")
                    settings = Preferences(vault=str(self.vault.root.resolve()), options=body.options)
                    with self.service.store.private_directory() as fd:
                        replace(fd, "preferences.json", settings.model_dump_json().encode())
                    self.options = body.options
                if action == "reset" or previous.model_dump(exclude={"permanent"}) != self.options.model_dump(
                    exclude={"permanent"}
                ):
                    self.generation += 1
                    self.baselines = Baselines()
                    self.previous = None
                    self.observer.pending.clear()
                    service.clear_suggestions()
            elif action == "create":
                if not body.kind or not body.before or not body.change or len(service.pending()) >= 32:
                    raise ValueError("Invalid draft")
                service.create(body.kind, self.mask(body.before), self.mask(body.change))
            elif action != "list":
                if not body.id or not body.revision:
                    raise ValueError("Missing revision")
                operations = {
                    "acknowledge": service.acknowledge,
                    "dismiss": service.dismiss,
                    "approve": service.approve,
                    "delete": service.delete,
                }
                item = operations[action](body.id, body.revision)
                if action == "acknowledge" and self.options.permanent:
                    self.retain(item)
                if action in ("approve", "delete"):
                    self.vault.audit.record("vault_moment_review", decision=action)
                    vault_map.refresh(self.vault)
            try:
                saved = service.records()[::-1]
            except (OSError, ValueError):
                # A local edit or a missing Vault must never lock the owner out of privacy controls.
                return {
                    "options": self.options,
                    "pending": service.pending(),
                    "saved": [],
                    "library_unavailable": True,
                }
            return {"options": self.options, "pending": service.pending(), "saved": saved}
