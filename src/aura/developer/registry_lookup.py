"""The digest of a Docker Hub tag, looked up on the Mac (docker-sandboxes-s5.md, ticket T2).

The pull card shows the exact digest the server will pull (the user's decision, 2026-12-15), so a tag
Neo names is turned into a digest first. That sends the repository and tag to Docker Hub, which is
egress of text Neo chose (R2): the caller asks the user's Allow before calling `lookup` (Aura's ruling 1).

The client is fixed: two hosts, HTTPS, no credentials, no redirects, no proxy or netrc from the
server's environment, ten seconds a request. Neither host comes from Neo's text; the repository and
tag do, and `microvm.image_reference` has already held them to Docker's grammar in plain ASCII.
Measured from this Mac on 2026-12-15 (M6): an anonymous token, then one HEAD of the manifest, whose
`Docker-Content-Digest` is the digest the pull then reported. The HEAD doesn't count against
Docker Hub's pull limit.
"""

from __future__ import annotations

import re

import httpx

from aura.developer import microvm

AUTH = "https://auth.docker.io/token"
REGISTRY = "https://registry-1.docker.io"
SERVICE = "registry.docker.io"
TIMEOUT = 10.0
MAX_TOKEN = 16_384
# A multi-platform image answers with an index; a single-platform one with a manifest. Its digest is
# the one `docker pull repository@digest` takes either way.
ACCEPT = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
)
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]+", re.ASCII)  # a bearer token's characters (RFC 6750)


class LookupFailed(ValueError):
    pass


def client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """The lookup's own client. Tests pass an httpx.MockTransport."""
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False, trust_env=False, transport=transport)


def lookup(ref: microvm.ImageRef, http: httpx.Client | None = None) -> str:
    """The sha256 digest Docker Hub gives for `ref`'s tag, or LookupFailed. A reference that already
    names a digest isn't looked up: nothing is sent."""
    if ref.tag is None:
        raise LookupFailed("The request already names a digest, so nothing is looked up.")
    own = http is None
    http = http or client()
    try:
        token = _token(http, ref.repository)
        try:
            answer = http.head(f"{REGISTRY}/v2/{ref.repository}/manifests/{ref.tag}",
                               headers={"Authorization": f"Bearer {token}", "Accept": ", ".join(ACCEPT)})
        except httpx.HTTPError as error:
            raise LookupFailed(f"Docker Hub couldn't be reached for {ref.shown} ({type(error).__name__}).") from None
        if answer.status_code != 200:
            raise LookupFailed(f"Docker Hub answered {answer.status_code} for {ref.shown}.")
        digest = answer.headers.get("docker-content-digest", "")
        if not microvm.DIGEST.fullmatch(digest):
            raise LookupFailed(f"Docker Hub's answer for {ref.shown} had no sha256 digest.")
        return digest
    finally:
        if own:
            http.close()


def _token(http: httpx.Client, repository: str) -> str:
    try:
        answer = http.get(AUTH, params={"service": SERVICE, "scope": f"repository:{repository}:pull"})
    except httpx.HTTPError as error:
        raise LookupFailed(f"Docker Hub's token service couldn't be reached ({type(error).__name__}).") from None
    if answer.status_code != 200:
        raise LookupFailed(f"Docker Hub's token service answered {answer.status_code}.")
    try:
        body = answer.json()
    except ValueError:
        body = None
    token = (body.get("token") or body.get("access_token")) if isinstance(body, dict) else None
    if not isinstance(token, str) or len(token) > MAX_TOKEN or not _TOKEN.fullmatch(token):
        raise LookupFailed("Docker Hub's token service gave no usable token.")
    return token
