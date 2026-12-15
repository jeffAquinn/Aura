"""The pull requests waiting for the user (docker-sandboxes-s5.md, ticket T4).

Each request waits for one decision: the lookup card's or the pull card's. Deny is the default: no
answer in time, a Stop, or an Allow that doesn't name the request's own digest is not an Allow."""

import threading
import time

import pytest

from aura import sandbox_pulls

DIGEST = "sha256:" + "ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
OTHER = "sha256:" + "0" * 64
IMAGE = "docker.io/library/postgres:16"


class Asking:
    """One ask() on its own thread, as the sandbox bridge makes it."""

    def __init__(self, pulls, stage="pull", digest=DIGEST, timeout=5.0, stop=None, session="h-88f2d0d5"):
        self.stop = stop or threading.Event()
        self.result = None
        self.thread = threading.Thread(target=self._run, args=(pulls, stage, digest, timeout, session))
        self.thread.start()
        deadline = time.monotonic() + 2
        while not pulls.pending() and time.monotonic() < deadline and self.thread.is_alive():
            time.sleep(0.005)

    def _run(self, pulls, stage, digest, timeout, session):
        self.result = pulls.ask(stage=stage, who="Neo", session=session, image=IMAGE, digest=digest,
                                timeout=timeout, stop=self.stop)

    def done(self):
        self.thread.join(5)
        assert not self.thread.is_alive()
        return self.result


def test_a_waiting_request_is_listed_with_what_its_card_shows():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls)
    [request] = pulls.pending()
    assert request["stage"] == "pull" and request["image"] == IMAGE and request["digest"] == DIGEST
    assert request["who"] == "Neo" and request["session"] == "h-88f2d0d5"
    assert len(request["id"]) == 12 and int(request["id"], 16) >= 0
    assert "Docker inside" in request["profile"]  # the elevated profile is named on the pull card
    assert pulls.decide(request["id"], allow=False)
    assert asking.done() == "denied"
    assert pulls.pending() == []


def test_an_allow_on_the_pull_card_must_name_the_requests_own_digest():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls)
    [request] = pulls.pending()
    assert not pulls.decide(request["id"], allow=True)                # no digest named
    assert not pulls.decide(request["id"], allow=True, digest=OTHER)  # another digest
    assert pulls.pending() == [request]                               # still waiting, still Deny by default
    assert pulls.decide(request["id"], allow=True, digest=DIGEST)
    assert asking.done() == "allowed"


def test_the_lookup_card_is_allowed_without_a_digest_and_never_with_one():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls, stage="lookup", digest=None)
    [request] = pulls.pending()
    assert request["stage"] == "lookup" and request["digest"] is None
    assert "Docker inside" not in request["profile"]  # the lookup card asks only to send the name
    assert not pulls.decide(request["id"], allow=True, digest=DIGEST)
    assert pulls.decide(request["id"], allow=True)
    assert asking.done() == "allowed"


def test_no_answer_in_time_is_a_deny():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls, timeout=0.1)
    assert asking.done() == "timed out"
    assert pulls.pending() == []


def test_a_stop_while_waiting_is_a_deny():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls, timeout=5.0)
    asking.stop.set()
    assert asking.done() == "stopped"
    assert pulls.pending() == []


def test_a_stop_already_set_never_shows_a_card():
    pulls = sandbox_pulls.PullRequests()
    stop = threading.Event()
    stop.set()
    assert pulls.ask(stage="pull", who="Neo", session="h-88f2d0d5", image=IMAGE, digest=DIGEST, timeout=5, stop=stop) \
        == "stopped"
    assert pulls.pending() == []


def test_an_answer_counts_once_and_a_stale_id_is_refused():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls)
    [request] = pulls.pending()
    assert pulls.decide(request["id"], allow=False)
    assert not pulls.decide(request["id"], allow=True, digest=DIGEST)  # it was answered
    assert asking.done() == "denied"
    assert not pulls.decide("0123456789ab", allow=False)
    assert not pulls.decide(request["id"], allow=False)


def test_nothing_is_remembered_the_same_image_asks_again():
    """The user's decision (no cache): every call's Allow is that call's alone."""
    pulls = sandbox_pulls.PullRequests()
    first = Asking(pulls)
    [one] = pulls.pending()
    pulls.decide(one["id"], allow=True, digest=DIGEST)
    assert first.done() == "allowed"
    second = Asking(pulls, timeout=0.2)
    [two] = pulls.pending()
    assert two["id"] != one["id"]
    assert second.done() == "timed out"  # the earlier Allow didn't carry over


@pytest.mark.parametrize("stage, digest", [("pull", None), ("pull", "sha256:abc"), ("lookup", DIGEST), ("other", None)])
def test_a_request_that_isnt_one_of_the_two_shapes_is_refused(stage, digest):
    pulls = sandbox_pulls.PullRequests()
    with pytest.raises(ValueError):
        pulls.ask(stage=stage, who="Neo", session="h-88f2d0d5", image=IMAGE, digest=digest, timeout=1,
                  stop=threading.Event())
    assert pulls.pending() == []


def test_each_decision_is_recorded():
    events = []
    pulls = sandbox_pulls.PullRequests(record=lambda event, **fields: events.append((event, fields)))
    asking = Asking(pulls)
    [request] = pulls.pending()
    pulls.decide(request["id"], allow=True, digest=DIGEST)
    asking.done()
    Asking(pulls, timeout=0.05).done()
    kinds = [event for event, _ in events]
    assert kinds == ["sandbox_pull_requested", "sandbox_pull_decided", "sandbox_pull_requested", "sandbox_pull_decided"]
    assert events[1][1]["outcome"] == "allowed" and events[1][1]["digest"] == DIGEST
    assert events[3][1]["outcome"] == "timed out"


# ── T6: the app's two endpoints ──────────────────────────────────────────────────────────────────

def _app(settings, monkeypatch):
    """The server, and the pull requests its HOL agent made (a local of create_app)."""
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    made: list = []

    class Kept(sandbox_pulls.PullRequests):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(sandbox_pulls, "PullRequests", Kept)
    token = "t0ken-" + "p" * 40
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    (pulls,) = made
    return client, {"Authorization": f"Bearer {token}"}, pulls


def _waiting(client, auth):
    for _ in range(200):
        if pending := client.get("/v1/sandbox/pulls", headers=auth).json()["pending"]:
            return pending
        time.sleep(0.01)
    return []


def test_t6_the_app_sees_a_pull_card_with_its_digest_and_profile_and_answers_it(settings, monkeypatch):
    client, auth, pulls = _app(settings, monkeypatch)
    asking = Asking(pulls, stage="pull", digest=DIGEST, timeout=5)
    [card] = _waiting(client, auth)
    assert (card["stage"], card["who"], card["image"], card["digest"]) == ("pull", "Neo", IMAGE, DIGEST)
    assert card["profile"] == sandbox_pulls.PULL_PROFILE
    url = f"/v1/sandbox/pulls/requests/{card['id']}"
    assert client.post(url, json={"allow": True, "digest": OTHER}, headers=auth).status_code == 409  # not its digest
    assert client.post(url, json={"allow": True, "digest": DIGEST}, headers=auth).json() == {"ok": True}
    assert asking.done() == "allowed"
    assert client.get("/v1/sandbox/pulls", headers=auth).json()["pending"] == []


def test_t6_an_empty_answer_is_a_deny_and_a_late_one_changes_nothing(settings, monkeypatch):
    client, auth, pulls = _app(settings, monkeypatch)
    asking = Asking(pulls, stage="lookup", digest=None, timeout=5)
    [card] = _waiting(client, auth)
    assert card["digest"] is None and card["profile"] == sandbox_pulls.LOOKUP_PROFILE
    url = f"/v1/sandbox/pulls/requests/{card['id']}"
    assert client.post(url, json={}, headers=auth).json() == {"ok": True}  # no allow: Deny
    assert asking.done() == "denied"
    assert client.post(url, json={"allow": True}, headers=auth).status_code == 409


def test_t6_the_endpoints_need_the_token(settings, monkeypatch):
    client, _, _ = _app(settings, monkeypatch)
    assert client.get("/v1/sandbox/pulls").status_code == 401
    assert client.post("/v1/sandbox/pulls/requests/r1", json={"allow": True}).status_code == 401


def test_t6_neo_can_never_answer_a_pull_card():
    """At The ONE Neo may use the app; a card that lets his own command reach the network is the user's."""
    from aura.neo_belief import neo_refusal

    assert neo_refusal("POST", "/v1/sandbox/pulls/requests/r1")


# ── Aura's post-build HOLD (2026-12-15): an answer after Stop or after the deadline never wins ──────

def _clock():
    return {"t": 1000.0}


@pytest.mark.parametrize("stage, digest", [("lookup", None), ("pull", DIGEST)])
def test_an_allow_after_the_deadline_is_refused_before_the_waiter_wakes(stage, digest):
    now = _clock()
    pulls = sandbox_pulls.PullRequests(clock=lambda: now["t"])
    asking = Asking(pulls, stage=stage, digest=digest, timeout=10)
    [request] = pulls.pending()
    now["t"] += 11  # the card expired; the waiter hasn't looked at the clock yet
    assert pulls.decide(request["id"], allow=True, digest=digest) is False
    assert asking.done() == "timed out"


@pytest.mark.parametrize("stage, digest", [("lookup", None), ("pull", DIGEST)])
def test_an_allow_after_stop_is_refused_before_the_waiter_wakes(stage, digest):
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls, stage=stage, digest=digest, timeout=30)
    [request] = pulls.pending()
    asking.stop.set()  # Stop first; the waiter hasn't seen it yet
    assert pulls.decide(request["id"], allow=True, digest=digest) is False
    assert asking.done() == "stopped"


def test_a_stop_that_lands_after_an_accepted_allow_still_wins():
    pulls = sandbox_pulls.PullRequests()
    asking = Asking(pulls, stage="lookup", digest=None, timeout=30)
    [request] = pulls.pending()
    with pulls._decided:  # the Allow is in, and Stop lands before the waiter wakes to read it
        pulls._answers[request["id"]] = True
        asking.stop.set()
        pulls._decided.notify_all()
    assert asking.done() == "stopped"
