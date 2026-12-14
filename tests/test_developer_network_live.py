"""Aura's round-3 HOLD on Wisdom retrieval (2026-12-13), and the code review of its fix (2026-12-14): the
Developer's network boundary, on real Docker.

Live (needs Docker; the user's go-ahead per CLAUDE.md). Everything runs under scratch names and a scratch
subnet, so Aura's own `aura-dev` network and allowlist proxies are never touched, and all of it is removed
at the end. It shows, with the production code (`DevContainer._network`, `_start_proxy`, `_stop_proxy`;
`_network` also checks that this engine keeps DNS inside an internal network):
1. a pre-existing network of the Developer's name that isn't internal is refused, never reused;
2. the network Aura creates is internal, and its ID is recorded;
3. a container on it and on another network (a gateway out) is refused, running or stopped; Aura's own
   allowlist is not;
4. in a container joined by that ID, the selected engine's vendor host resolves to this run's allowlist;
5. direct egress (an IP address, no proxy) has no route;
6. an unlisted destination doesn't resolve, and asked of the proxy by name it is denied;
7. the vendor host, through the proxy, is allowed (the proxy's own log says ALLOW and DENY);
8. a network made again under the name with a route out can't be joined by the checked ID, and is refused.
"""

from __future__ import annotations

import json
import subprocess
import uuid

import pytest

from aura.audit import AuditLog
from aura.developer import container as dc
from aura.developer.container import DevContainer, SandboxUnavailable, find_docker
from aura.developer.engines import ClaudeCode
from aura.secrets import Secrets
from aura.tools.sandbox import Sandbox

pytestmark = pytest.mark.live

PROBE = r"""
import json, socket, ssl, sys
vendor, proxy_ip = sys.argv[1], sys.argv[2]
out = {}
try:
    out["vendor_resolves_to"] = socket.gethostbyname(vendor)
except OSError as e:
    out["vendor_resolves_to"] = "error: " + type(e).__name__
try:
    out["unlisted_resolves_to"] = socket.gethostbyname("example.com")
except OSError as e:
    out["unlisted_resolves_to"] = "error: " + type(e).__name__
try:
    socket.create_connection(("1.1.1.1", 443), timeout=5).close()
    out["direct_egress"] = "connected"
except OSError as e:
    out["direct_egress"] = "blocked: " + type(e).__name__
context = ssl.create_default_context()
context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # reachability only, not trust
def tls(name):
    try:
        with socket.create_connection((proxy_ip, 443), timeout=10) as raw:
            with context.wrap_socket(raw, server_hostname=name):
                return "handshake"
    except OSError as e:
        return "refused: " + type(e).__name__
out["unlisted_via_proxy"] = tls("example.com")
out["vendor_via_proxy"] = tls(vendor)
print(json.dumps(out))
"""


def docker_run(docker: str, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run([docker, *args], capture_output=True, text=True, check=check, timeout=120)


def test_live_the_developer_network_boundary_holds_on_real_docker(tmp_path, monkeypatch):
    docker = find_docker()
    tag = uuid.uuid4().hex[:6]
    network, proxy_prefix = f"aura-holdcheck-{tag}", f"aura-holdcheck-egress-{tag}"
    gateway = f"aura-holdcheck-gw-{tag}"
    monkeypatch.setattr(dc, "NETWORK", network)
    monkeypatch.setattr(dc, "PROXY", proxy_prefix)
    monkeypatch.setattr(dc, "SUBNETS", ("10.213.91.0/24",))
    audit = AuditLog(tmp_path / "audit.jsonl")
    box = DevContainer(Sandbox("aura-sandbox:1", tmp_path / "vault", 30, audit), Secrets(), audit)
    vendor = ClaudeCode.hosts[0]
    proxy = None
    try:
        # 1. A pre-existing network of that name with a route out is refused.
        docker_run(docker, "network", "create", "--subnet", "10.213.92.0/24", network, check=True)
        with pytest.raises(SandboxUnavailable, match="isn't internal"):
            box._network(docker)
        docker_run(docker, "network", "rm", network, check=True)

        # 2. The network Aura creates is internal, and its ID is recorded.
        box.proxy_ip = box._network(docker)
        checked = box.network_id
        internal = docker_run(docker, "network", "inspect", checked, "--format", "{{.Internal}}").stdout.strip()
        assert internal == "true"

        # 3. A container on it and on the bridge network (a gateway out) is refused, running or stopped;
        # gone, it's fine again.
        docker_run(docker, "run", "-d", "--name", gateway, "--network", "bridge", "aura-sandbox:1", "sleep", "300",
                   check=True)
        docker_run(docker, "network", "connect", checked, gateway, check=True)
        with pytest.raises(SandboxUnavailable, match="could reach out through it"):
            box._network(docker)
        docker_run(docker, "rm", "-f", gateway, check=True)
        docker_run(docker, "create", "--name", gateway, "--network", "bridge", "aura-sandbox:1", "sleep", "300",
                   check=True)  # the same, created but never started: the network itself doesn't list it
        docker_run(docker, "network", "connect", checked, gateway, check=True)
        with pytest.raises(SandboxUnavailable, match="could reach out through it"):
            box._network(docker)
        docker_run(docker, "rm", "-f", gateway, check=True)
        box.proxy_ip = box._network(docker)
        assert box.network_id == checked

        # 4-7. A probe container on it, joined by ID as a Developer run is. The run's own allowlist is on
        # it and the bridge network too, and is accepted as Aura's.
        proxy = box._start_proxy(docker, ClaudeCode.hosts)
        assert proxy.network == checked
        box._network(docker)  # the allowlist, on two networks, is not taken for a gateway
        hosts = [a for h in ClaudeCode.hosts for a in ("--add-host", f"{h}:{proxy.ip}")]
        probe = docker_run(docker, "run", "--rm", "--network", proxy.network, *hosts, "--cap-drop", "ALL",
                           "--security-opt", "no-new-privileges", "aura-sandbox:1",
                           "python3", "-c", PROBE, vendor, proxy.ip)
        assert probe.returncode == 0, probe.stderr[-500:]
        seen = json.loads(probe.stdout.strip().splitlines()[-1])
        print(json.dumps(seen, indent=2))
        assert seen["vendor_resolves_to"] == proxy.ip
        assert seen["unlisted_resolves_to"].startswith("error")
        assert seen["direct_egress"].startswith("blocked")
        assert seen["unlisted_via_proxy"].startswith("refused")
        assert seen["vendor_via_proxy"] == "handshake"
        log = box._stop_proxy(docker, proxy)
        proxy = None
        print("\n".join(log))
        assert "DENY example.com" in log and f"ALLOW {vendor}" in log

        # 8. The network made again under the name, with a route out, isn't the one checked: a run
        # given the checked ID can't join it, and the next check refuses it.
        docker_run(docker, "network", "rm", network, check=True)
        docker_run(docker, "network", "create", "--subnet", "10.213.92.0/24", network, check=True)
        late = docker_run(docker, "run", "--rm", "--network", checked, "aura-sandbox:1", "true")
        assert late.returncode != 0, "a run joined a network that was made again under the name"
        with pytest.raises(SandboxUnavailable, match="isn't internal"):
            box._network(docker)
    finally:
        if proxy is not None:
            box._stop_proxy(docker, proxy)
        docker_run(docker, "rm", "-f", gateway)
        docker_run(docker, "network", "rm", network)
