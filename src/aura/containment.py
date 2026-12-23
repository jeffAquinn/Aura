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
REACHED = "a security hold reaches this work"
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
        # Set where Aura is built: the lineage records, and the Vault's active holds. With them the
        # hold itself is asked again at every last step, not only the stop record (`_reached_now`).
        self.records: Any = None
        self.policy: Any = None
        # The brain's own waiting card for a conversation, dropped when that conversation is stopped
        # with no turn running: the stop voids the card's record, and the card would otherwise be
        # shown again after a release with nothing to answer it.
        self.close_card: Any = None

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
            return self.state.stop_of(holder) is not None or self._reached_now(holder)
        except Exception:  # the stops can't be asked: nothing goes on
            log.warning("the stops couldn't be read", exc_info=True)
            return True

    def _reached_now(self, holder: str) -> bool:
        """Does an active hold reach this job, build or session now, though no stop is on record?
        (Aura's audit, 2026-12-23, P1.) A sweep runs when the holds change. Work that had taken a
        file but not yet recorded it, or not yet joined the work in flight, is missed by that sweep:
        a vault job whose file is flagged while it is being copied. The records it writes next show
        it as reached, and the sweep doesn't come back by itself. So the hold is asked here, at the
        step: before a read or an output is recorded and before a send leaves.

        Shown to be reached (or records lost, where nothing can be shown to be separate): the stop
        is put on record now, so it holds after a release too. The work is told by the watch's next
        sweep, which runs again as the records grow. Reached only because its history is unknown, or
        because the holds or the records can't be asked: refused while that lasts, and no stop is
        recorded, as in `sweep`."""
        if self.records is None or self.policy is None or not stoppable(holder):
            return False
        policy = self.policy()
        if not policy.restricted or not self.records.blocks(holder, policy):
            return False
        found = self.records.affected(policy)  # the answer the hold check above just computed and kept
        if holder in found.holders or (found.uncertain and not policy.unavailable and self.records.lost()):
            try:
                if self.state.stop(holder, REACHED)["new"] and self.audit is not None:
                    self.audit.record(EVENT, kind=holder.partition(":")[0], state="requested", running="unknown", new=True, approvals=0)
            except Exception:  # the step is refused either way; the sweep records the stop when it can
                log.warning("a stop found at a last step couldn't be recorded", exc_info=True)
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
        before = self.state.stop_of(holder)
        record = self.state.stop(holder, reason)
        kind, _, ident = holder.partition(":")
        try:
            found = self._signal(kind, ident)
        except Exception:  # whatever went wrong, the stop is on record and says so
            log.warning("the stop of %s couldn't be signalled", kind, exc_info=True)
            found = None
        if found in (NONE, ENDED):
            self.state.settle_stop(holder, "confirmed")
            if kind == "thread" and record["approvals"] and self.close_card is not None:
                try:
                    self.close_card(ident)
                except Exception:  # its record is void either way; the card is only tidied
                    log.warning("a stopped conversation's waiting card couldn't be closed", exc_info=True)
        elif found is None:
            self.state.settle_stop(holder, "uncertain")
        state = self.state.stop_of(holder)["state"]
        if self.audit is not None and (record["new"] or record["approvals"] or before is None or before["state"] != state):
            # once per change: a stop that is tried again and stands as it stood writes nothing new
            self.audit.record(EVENT, kind=kind, state=state, running=found or "unknown", new=record["new"],
                              approvals=record["approvals"])
        return {"holder": holder, "state": state, "new": record["new"], "found": found, "approvals": record["approvals"]}

    def in_flight(self) -> list[str]:
        """The names of the work that is running now, or waiting on a card: what a new hold can stop."""
        names: list[str] = []
        turn = getattr(self.lifecycle, "current", None)
        if turn is not None:
            names.append("thread:" + turn.conversation)
        names += ["thread:" + conversation for conversation in self.state.pending_conversations()]
        if self.developer is not None:
            names += ["job:" + task.id for task in list(self.developer.tasks.values())]
            # A build that is running, or ready and waiting on its Audit Card: Approve would install it.
            names += ["build:" + build_id for build_id, build in list(self.developer.builds.items())
                      if getattr(build, "stage", "") in ("queued", "developing", "auditing", "repairing")
                      or (getattr(build, "stage", "") == "ready" and getattr(build, "decision", None) is None)]
        if self.hol_agent is not None:
            names += ["neo:" + session.root.name for session in list(self.hol_agent.sessions.values())]
        if self.plans is not None:
            names += ["plan:" + plan.id for plan in self.plans.active()]
        return list(dict.fromkeys(name for name in names if stoppable(name)))

    def sweep(self, records: Any, policy: Any, reason: str = REACHED) -> list[dict[str, Any]]:
        """Security T5-5: stop every piece of work in flight that the active holds reach. Run when the
        holds change and at start. "Reach" is what the lineage records can show: the work read held
        content, or was made from work that did. When the records are uncertain nothing can be
        shown to be separate, so everything in flight is stopped. Three things are refused every
        step while they last, as before, and stop nothing for good: work whose history is only
        unknown (from before the records), holds that can't be read, and records that can't be
        asked in this run (locked at start: a restart ends that). Returns each stop as it stands;
        one that couldn't be told reads "uncertain" and stays visible."""
        if policy is None or policy.unavailable or not policy.restricted:
            # Holds that can't be read name nothing: every step is refused while that lasts, and nothing
            # is stopped for good on it. When they can be read again their revision moves and this runs.
            return []
        try:
            found = records.affected(policy)
            everything = found.uncertain
            if everything and not records.lost():
                return []  # can't be asked in this run; nothing was lost
        except Exception:  # as records that can't be asked
            log.warning("the lineage records couldn't be asked what the holds reach", exc_info=True)
            return []
        stopped = []
        for holder in self.in_flight():
            if everything or holder in found.holders:
                try:
                    stopped.append(self.stop_holder(holder, reason))
                except Exception:  # the stop couldn't be saved: said, and the watch sweeps again
                    log.warning("a stop couldn't be recorded", exc_info=True)
                    stopped.append({"holder": holder, "state": "uncertain", "new": False, "found": None, "approvals": 0})
        return stopped

    def at_start(self, end_containers: Any = None) -> int:
        """Security T5-6: at start, before anything resumes. A stop that was waiting for its work to
        end, or couldn't tell it, is confirmed only when that work is known to be gone:
        - a conversation's turn ran in the process that ended;
        - a plan is asked again, and stopped now if it is still running;
        - a job, a build and a session ran in containers, which outlive a process that was killed.
          `end_containers()` removes Aura's own and says whether none is left; without it, or when
          it fails, their stops stay as they were, which is what the user is shown.
        The records themselves stay either way: a Retry, a kept Ship and a waiting card ask them.
        Returns how many were confirmed."""
        settled, gone = 0, None
        for stop in self.state.stops(["requested", "uncertain"]):
            kind, _, ident = stop["holder"].partition(":")
            try:
                if kind == "thread":
                    ended = True
                elif kind == "plan":
                    ended = self.plans is not None and self._signal(kind, ident) in (NONE, ENDED)
                else:
                    if gone is None:
                        gone = end_containers is not None and bool(end_containers())
                    ended = gone
            except Exception:  # not known to be gone: the stop stays as it was
                log.warning("a stop from before this start couldn't be confirmed", exc_info=True)
                ended = False
            if ended:
                settled += bool(self.state.settle_stop(stop["holder"], "confirmed"))
        return settled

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
