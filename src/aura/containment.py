"""Security T5: stop one piece of work by its name (docs/security-containment-plan.md).

Every piece of work has a name in the lineage records: a conversation is `thread:<id>`, a Developer
vault task `job:v-<id>`, a build `build:b-<id>`, a Neo session `neo:h-<id>`, a plan `plan:p-<id>`.
A stop is first a record (`StateStore.stop`, on the disk before it returns) and only then a signal
to whatever is running under that name. So a stop that could not reach its work, or whose work was
not running, is still on record: a restart, a Retry or a late Ship asks the record, not the signal.

Nothing here lifts a stop. Work that was stopped does not resume when a hold is released; the user
starts new work, which has a new name.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

EVENT = "containment_stop"
# What a signal found: nothing running under that name, work that ended as it was told, or work that
# was told and has yet to reach its end.
NONE, ENDED, SIGNALLED = "none", "ended", "signalled"
# The names that are work in flight. Anything else in the lineage records (Neo acting through the
# app, a concept, a saved chat, a shared log) is not a piece of work that can be stopped, and a stop
# on record for it could never be lifted: it would close that name for good (code review).
KINDS = ("thread", "job", "build", "neo", "plan")


def stoppable(holder: str) -> bool:
    kind, _, ident = holder.partition(":")
    return kind in KINDS and bool(ident) and (kind != "neo" or ident.startswith("h-"))


class Containment:
    """`state`: the StateStore that keeps the stops. The workers are set where Aura is built, each
    optional: a kind with no worker here has nothing to signal, and its record still stands."""

    def __init__(self, state: Any, audit: Any = None):
        self.state, self.audit = state, audit
        self.lifecycle: Any = None  # aura.lifecycle.Lifecycle (the server's)
        self.developer: Any = None  # aura.developer.workflow.Developer
        self.hol_agent: Any = None  # aura.hol_agent.HolAgent (the server's)
        self.plans: Any = None  # aura.plans.PlanStore
        # The server's own way to end a session by its id: the engine, the terminal's container and
        # Trinity's link to it, as the user's Stop does. Without it, the session agent's alone.
        self.end_session: Any = None

    def stopped(self, holder: str) -> bool:
        """Is there a stop on record for this work? Asked before a Retry, a kept Ship and each last step."""
        return self.state.stop_of(holder) is not None

    def stopped_now(self, holder: str) -> bool:
        """May this work take no further step? Asked at each last step (T5-4): before an input is
        given, an output published or a send made. A job, a build, a session and a plan are single
        pieces of work: stopped once, stopped for good. A conversation goes on after a release, so
        only its turn in flight is stopped; what the user starts later is new work. Never raises:
        when the stops can't be read, the answer is yes."""
        try:
            if holder.startswith("thread:"):
                return self.state.conversation_contained(holder.removeprefix("thread:"))
            if holder.startswith("plan:"):
                return False  # a stopped plan has ended: its own state refuses every further step
            return self.state.stop_of(holder) is not None
        except Exception:  # the stops can't be asked: nothing goes on
            log.warning("the stops couldn't be read", exc_info=True)
            return True

    def stop_holder(self, holder: str, reason: str) -> dict[str, Any]:
        """Stop the work named `holder`. The record is saved first; if that fails this raises and
        nothing is signalled. Then the work is told. Returns the stop as it stands:
        - "confirmed": nothing was running under that name, or it ended as it was told;
        - "requested": it was told and has yet to reach its end (its own end confirms it);
        - "uncertain": it could not be told. That stays visible until someone looks.
        Asking again is harmless: the first record stands, and the work is told again. ValueError for
        a name that isn't work in flight."""
        if not stoppable(holder):
            raise ValueError("not a piece of work that can be stopped")
        record = self.state.stop(holder, reason)
        kind, _, ident = holder.partition(":")
        try:
            found = self._signal(kind, ident)
        except Exception:  # whatever went wrong, the stop is on record and says so
            log.warning("the stop of %s couldn't be signalled", kind, exc_info=True)
            found = None
        if found in (NONE, ENDED):
            self.state.settle_stop(holder, "confirmed")
        elif found is None:
            self.state.settle_stop(holder, "uncertain")
        state = self.state.stop_of(holder)["state"]
        if self.audit is not None:
            self.audit.record(EVENT, kind=kind, state=state, running=found or "unknown", new=record["new"],
                              approvals=record["approvals"])
        return {"holder": holder, "state": state, "new": record["new"], "found": found, "approvals": record["approvals"]}

    def ended(self, holder: str) -> None:
        """The work under this name has reached its end: a stop that was waiting for that is confirmed."""
        if self.state.stop_of(holder) is not None:
            self.state.settle_stop(holder, "confirmed")

    def _signal(self, kind: str, ident: str) -> str | None:
        if kind == "thread":
            return SIGNALLED if self.lifecycle is not None and self.lifecycle.stop_conversation(ident) else NONE
        if kind == "job":
            return SIGNALLED if self.developer is not None and self.developer.stop_task(ident) else NONE
        if kind == "build":
            return SIGNALLED if self.developer is not None and self.developer.stop_build(ident) else NONE
        if kind == "neo":
            end = self.end_session or (self.hol_agent.stop_session if self.hol_agent is not None else None)
            return ENDED if end is not None and end(ident) else NONE
        if kind == "plan":
            from aura.tools.plans import stop_plan

            return ENDED if self.plans is not None and stop_plan(self.plans, ident) else NONE
        return NONE  # a name that is not work in flight (a saved chat, a concept): the record alone
