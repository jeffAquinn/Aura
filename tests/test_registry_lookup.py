"""The digest lookup for a Docker Hub image (docker-sandboxes-s5.md, ticket T2).

No test here reaches the network: every request goes to an httpx.MockTransport that records it. The
two requests and their answers were measured from this Mac on 2026-12-15 (M6 in the spec)."""

import httpx
import pytest

from aura.developer import microvm, registry_lookup

DIGEST = "sha256:" + "ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
TOKEN = "eyJhbGciOiJSUzI1NiJ9." + "x" * 40  # not a real token: the shape is all the client reads


def _answer(request: httpx.Request, *, token=TOKEN, digest=DIGEST, status=200, token_status=200,
            headers=None) -> httpx.Response:
    if request.url.host == "auth.docker.io":
        return httpx.Response(token_status, json={"token": token} if isinstance(token, str) else token)
    return httpx.Response(status, headers={"docker-content-digest": digest,
                                           "content-type": "application/vnd.oci.image.index.v1+json",
                                           **(headers or {})})


def _client(seen: list, **answer) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _answer(request, **answer)
    return registry_lookup.client(transport=httpx.MockTransport(handle))


def test_a_tag_is_looked_up_with_an_anonymous_token_and_one_head_request():
    seen: list[httpx.Request] = []
    digest = registry_lookup.lookup(microvm.image_reference("postgres:16"), _client(seen))
    assert digest == DIGEST
    token, head = seen
    assert (token.method, str(token.url)) == (
        "GET", "https://auth.docker.io/token?service=registry.docker.io&scope=repository%3Alibrary%2Fpostgres%3Apull")
    assert "authorization" not in token.headers  # anonymous: no credentials of anyone's
    assert (head.method, str(head.url)) == ("HEAD", "https://registry-1.docker.io/v2/library/postgres/manifests/16")
    assert head.headers["authorization"] == f"Bearer {TOKEN}"
    for kind in registry_lookup.ACCEPT:
        assert kind in head.headers["accept"]
    assert "application/vnd.oci.image.index.v1+json" in registry_lookup.ACCEPT


def test_only_the_two_hosts_are_ever_asked():
    seen: list[httpx.Request] = []
    registry_lookup.lookup(microvm.image_reference("docker.io/bitnami/redis:7.2.4-debian-12-r0"), _client(seen))
    assert {request.url.host for request in seen} == {"auth.docker.io", "registry-1.docker.io"}
    assert all(request.url.scheme == "https" for request in seen)
    assert str(seen[1].url).endswith("/v2/bitnami/redis/manifests/7.2.4-debian-12-r0")


def test_a_reference_that_already_names_a_digest_is_never_looked_up():
    seen: list[httpx.Request] = []
    with pytest.raises(registry_lookup.LookupFailed, match="already"):
        registry_lookup.lookup(microvm.image_reference("postgres@" + DIGEST), _client(seen))
    assert seen == []  # nothing was sent


@pytest.mark.parametrize("answer, why", [
    ({"status": 404}, "404"),
    ({"status": 401}, "401"),
    ({"status": 429}, "429"),
    ({"status": 302, "headers": {"location": "https://elsewhere.example/"}}, "302"),  # a redirect isn't followed
    ({"digest": "sha256:abc"}, "digest"),
    ({"digest": "sha512:" + "a" * 128}, "digest"),
    ({"digest": DIGEST.upper()}, "digest"),
    ({"digest": ""}, "digest"),
    ({"token_status": 500}, "token"),
    ({"token": {"access_token": None}}, "token"),
    ({"token": ""}, "token"),
    ({"token": "a b"}, "token"),          # whitespace: it would break the header it goes into
    ({"token": "a\r\nX-Evil: 1"}, "token"),
    ({"token": "x" * 20_000}, "token"),
])
def test_any_other_answer_refuses(answer, why):
    seen: list[httpx.Request] = []
    with pytest.raises(registry_lookup.LookupFailed, match=why):
        registry_lookup.lookup(microvm.image_reference("postgres:16"), _client(seen, **answer))
    assert len(seen) <= 2  # never a third request: no redirect was followed


def test_access_token_is_taken_when_token_is_absent():
    seen: list[httpx.Request] = []
    assert registry_lookup.lookup(microvm.image_reference("postgres:16"),
                                  _client(seen, token={"access_token": TOKEN})) == DIGEST


def test_a_network_failure_refuses_without_the_token_in_the_message():
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "registry-1.docker.io":
            raise httpx.ConnectTimeout("timed out")
        return _answer(request)
    with pytest.raises(registry_lookup.LookupFailed) as caught:
        registry_lookup.lookup(microvm.image_reference("postgres:16"),
                               registry_lookup.client(transport=httpx.MockTransport(handle)))
    assert TOKEN not in str(caught.value)


def test_the_client_follows_no_redirect_ignores_proxies_and_has_a_ten_second_limit():
    client = registry_lookup.client()
    try:
        assert client.follow_redirects is False
        assert client._trust_env is False  # no HTTPS_PROXY or netrc from the server's environment
        assert client.timeout == httpx.Timeout(registry_lookup.TIMEOUT)
        assert registry_lookup.TIMEOUT == 10.0
    finally:
        client.close()
