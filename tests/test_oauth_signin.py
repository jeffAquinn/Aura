"""The one-shot sign-in listener (connections/oauth.py), asked directly: what it accepts and refuses.

tests/test_connections.py drives it through the Google and Slack connections. These tests ask the
listener itself, so each refusal is checked without a connection around it. Until Aura's audit of
2026-12-23 it took an answer that named no issuer; Google's own metadata says it always names
itself, so RFC 9207 requires refusing that answer. Offline: one test goes through the real loopback socket."""
import base64
import hashlib
import urllib.error
import urllib.request
from urllib.parse import urlencode

import pytest

from aura.connections.oauth import CALLBACK, LoopbackSignIn, pkce_pair

ISSUER = "https://accounts.example.test"


def flow(issuer=ISSUER, **kw):
    got: list[tuple[str, str, str]] = []
    made = LoopbackSignIn(lambda code, verifier, redirect: got.append((code, verifier, redirect)), issuer=issuer, **kw)
    made.redirect_uri = "http://127.0.0.1:1/callback"
    return made, got


def ask(made, **query):
    return made._answer(CALLBACK + "?" + urlencode(query))


def test_the_right_answer_is_taken_once_and_hands_over_the_code_with_the_verifier():
    made, got = flow()
    status, title, _ = ask(made, state=made.state, iss=ISSUER, code="one-time")
    assert (status, title) == (200, "Aura is connected") and got == [("one-time", made.verifier, made.redirect_uri)]
    assert made.error is None and made.done.wait(2)
    assert ask(made, state=made.state, iss=ISSUER, code="one-time")[0] == 410 and len(got) == 1  # never twice


@pytest.mark.parametrize(("query", "said"), [
    ({"code": "c"}, "didn't say which service it came from"),  # no iss at all: refused, as RFC 9207 requires
    ({"code": "c", "iss": ""}, "didn't say which service it came from"),  # an empty name is no name
    ({"code": "c", "iss": "https://evil.example.test"}, "unexpected issuer"),
    ({"code": "c", "iss": ISSUER + "/"}, "unexpected issuer"),  # compared exactly
    ({"iss": ISSUER}, "no sign-in code"),
    ({"iss": ISSUER, "error": "access_denied"}, "You declined"),
    ({"iss": ISSUER, "error": "server_error"}, "The sign-in failed (server_error)")])
def test_an_answer_that_is_not_the_one_asked_for_is_refused_and_redeems_nothing(query, said):
    made, got = flow()
    status, title, text = ask(made, state=made.state, **query)
    assert status == 400 and title == "Not connected" and said in text and said in made.error
    assert got == [] and made.done.wait(2)  # the listener closes: a refused answer is still this sign-in's one answer
    assert "c" != made.error and "code" not in (made.error or "").replace("sign-in code", "")  # the code is never shown


def test_a_request_with_the_wrong_state_or_path_is_refused_and_the_listener_keeps_waiting():
    made, got = flow()
    assert ask(made, state="guess", iss=ISSUER, code="c")[0] == 400 and ask(made, iss=ISSUER, code="c")[0] == 400
    assert ask(made, state="gu\u00e9ss \u2603", iss=ISSUER, code="c")[0] == 400  # not plain ASCII: refused, never an error
    assert made._answer("/elsewhere?" + urlencode({"state": made.state, "iss": ISSUER, "code": "c"}))[0] == 404
    assert got == [] and not made.done.is_set() and made.error is None
    assert ask(made, state=made.state, iss=ISSUER, code="real")[0] == 200 and got[0][0] == "real"  # the real answer still counts


def test_a_service_that_names_no_issuer_is_not_asked_for_one():
    made, got = flow(issuer=None)  # as Slack's sign-in: nothing to compare with
    assert ask(made, state=made.state, code="c")[0] == 200 and got[0][0] == "c"


def test_what_the_connection_raises_is_shown_plainly_and_never_the_code():
    def fails(code, verifier, redirect):
        raise RuntimeError(f"token endpoint said no to {code}")
    made = LoopbackSignIn(fails, issuer=ISSUER)
    status, _, text = made._answer(CALLBACK + "?" + urlencode({"state": made.state, "iss": ISSUER, "code": "s3cret-code"}))
    assert status == 400 and text == "The sign-in couldn't finish: RuntimeError" and "s3cret-code" not in made.error


def test_pkce_is_s256_of_the_verifier():
    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128 and challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert pkce_pair()[0] != verifier


def test_the_listener_answers_on_this_macs_loopback_and_closes_after_its_one_answer():
    got: list[str] = []
    made = LoopbackSignIn(lambda code, verifier, redirect: got.append(code), issuer=ISSUER, timeout=30)
    redirect = made.start()
    try:
        assert redirect.startswith("http://127.0.0.1:") and redirect.endswith(CALLBACK)
        with pytest.raises(urllib.error.HTTPError) as refused:  # no issuer named: refused over the wire too
            urllib.request.urlopen(redirect + "?" + urlencode({"state": made.state, "code": "c"}), timeout=5)  # this test's own loopback listener
        assert refused.value.code == 400 and got == []
        assert made.done.wait(5) and "didn't say which service" in made.error
    finally:
        made.cancel()


def test_a_sign_in_nobody_answers_ends_itself():
    made, got = flow(timeout=0.05)
    made.start()
    assert made.done.wait(5) and "timed out" in made.error and got == []
