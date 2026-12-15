"""The image pulls waiting for the user (docker-sandboxes-s5.md, ticket T4).

Neo may name one Docker Hub image in a sandbox call. Two cards decide it, each Deny by default:
the lookup card (may Aura send this name to Docker Hub to find its digest?) unless he already gave a
digest, then the pull card (may Aura pull exactly this digest and run his command with Docker inside?).
Each card is one `ask`, which waits on a request the app lists (`pending`) and answers (`decide`).

Deny is what happens unless the user says otherwise: no answer in time, the session's Stop, and an
Allow on the pull card that doesn't name the request's own digest are all not an Allow. Nothing is
remembered: the same image asks again on the next call (the user's decision, 2026-12-15: no cache).
Like the Web Reader's site cards (tools/egress.py `SiteGrants.ask`), but with no stored grant.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, Protocol

from aura.developer import microvm

STAGES = ("lookup", "pull")
WAIT = 120.0  # seconds a card waits for the user; no answer is a Deny
LOOKUP_PROFILE = "Sends this image's name to Docker Hub to find its digest. Nothing is pulled yet."
PULL_PROFILE = ("Pulls exactly this digest into this call's sandbox, then runs the command with Docker inside: it can "
                "start containers. Still no sudo, and no network once the pull is done.")


class Stop(Protocol):
    def is_set(self) -> bool: ...


class PullRequests:
    """Every waiting pull request of the server. In memory only: a restart drops them, which is a Deny."""

    def __init__(self, record: Callable[..., None] = lambda *a, **k: None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._record = record
        self._clock = clock
        self._decided = threading.Condition(threading.Lock())
        self._requests: dict[str, dict[str, Any]] = {}
        self._answers: dict[str, bool] = {}
        # Aura's post-build HOLD: each request's deadline and Stop, which decide() checks too, so an
        # answer that arrives after either never wins, however late the waiting thread wakes.
        self._limits: dict[str, tuple[float, Stop]] = {}

    def ask(self, *, stage: str, who: str, session: str, image: str, digest: str | None, timeout: float,
            stop: Stop) -> str:
        """Wait for the user's decision on one card: "allowed", "denied", "timed out" or "stopped".
        Only "allowed" is an Allow. `digest` is None on the lookup card and the exact digest on the pull card."""
        if stage not in STAGES or (stage == "lookup") != (digest is None):
            raise ValueError("A pull request is the lookup card (no digest) or the pull card (one digest).")
        if digest is not None and not microvm.DIGEST.fullmatch(digest):
            raise ValueError("The pull card names a sha256 digest.")
        if stop.is_set():
            return "stopped"
        request_id = uuid.uuid4().hex[:12]
        request = {"id": request_id, "stage": stage, "who": who[:40], "session": session[:40], "image": image[:300],
                   "digest": digest, "profile": PULL_PROFILE if stage == "pull" else LOOKUP_PROFILE}
        deadline = self._clock() + timeout
        with self._decided:
            self._requests[request_id] = request
            self._limits[request_id] = (deadline, stop)
        self._record("sandbox_pull_requested", id=request_id, stage=stage, who=request["who"], session=request["session"],
                     image=request["image"], digest=digest)
        outcome = "timed out"
        try:
            with self._decided:
                while request_id not in self._answers:
                    if stop.is_set():
                        outcome = "stopped"
                        break
                    left = deadline - self._clock()
                    if left <= 0:
                        break
                    self._decided.wait(min(left, 0.25))
                else:  # a Stop that landed after the answer still wins
                    outcome = "stopped" if stop.is_set() else "allowed" if self._answers[request_id] else "denied"
        finally:
            with self._decided:
                self._requests.pop(request_id, None)
                self._answers.pop(request_id, None)
                self._limits.pop(request_id, None)
        self._record("sandbox_pull_decided", id=request_id, stage=stage, outcome=outcome, digest=digest)
        return outcome

    def pending(self) -> list[dict[str, Any]]:
        with self._decided:
            return [dict(request) for request in self._requests.values()]

    def decide(self, request_id: str, allow: bool, digest: str | None = None) -> bool:
        """The user's answer. False, and nothing changes, when the request isn't waiting, or when an
        Allow doesn't name exactly what its card showed: the pull card's digest, or none on the lookup card.
        Also False after the request's Stop or deadline, even before its waiting thread has woken."""
        with self._decided:
            request = self._requests.get(request_id)
            if request is None or request_id in self._answers:
                return False
            deadline, stop = self._limits[request_id]
            if stop.is_set() or self._clock() >= deadline:
                return False
            if allow and digest != request["digest"]:
                return False
            self._answers[request_id] = bool(allow)
            self._decided.notify_all()
        return True
