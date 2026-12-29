"""T1 inventory drift gate. No network, live Vault, skill execution or server startup."""

import ast
import importlib
import tomllib
from collections import Counter
from functools import cache
from pathlib import Path

import pytest
from conftest import make_aura

from aura.capabilities import CAPABILITIES
from aura.developer import engines
from aura.server import create_app

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src/aura"
MAP = ROOT / "docs/security-routes.toml"
REGISTRIES = ("http", "tools", "mcp", "skills", "connections", "services")


@pytest.fixture(scope="module")
def inventory():
    assert MAP.is_file(), "Missing T1 route inventory"
    manifest = tomllib.loads(MAP.read_text())
    for name, group in manifest["surface"].items():
        for kind in (*REGISTRIES, "paths"):
            for route, operation in group.get(kind, {}).items():
                authority, disclosure, cancel = manifest["operation"][operation]
                assert all(s.strip() for s in (authority, disclosure, cancel)), (name, route)
    return manifest["surface"]


def compare(inventory, kind, actual):
    listed = Counter(name for group in inventory.values() for name in group.get(kind, []))
    observed = Counter(actual)
    assert observed, f"No registrations discovered for {kind}"
    assert not observed - listed, f"Unlisted {kind}: {observed - listed}"
    assert not listed - observed, f"Stale {kind}: {listed - observed}"
    assert all(count == 1 for count in observed.values()), f"Duplicate {kind}: {observed}"


def test_server_and_toolbox(inventory, settings, monkeypatch):
    aura, _ = make_aura(settings)
    app = create_app(aura, "t" * 48)
    compare(inventory, "http", (
        f"{method} {route.path}" for route in app.routes for method in route.methods
    ))
    connections = aura.toolbox.connections
    compare(inventory, "connections", connections.all.keys())
    status = connections.public()
    compare(inventory, "services", (
        f"{account['id']}.{service['id']}" for account in status for service in account["services"]
    ))
    # Exercise actual tool construction for all providers, without signing in or invoking them.
    for account in status:
        account["state"] = "connected"
        for service in account["services"]:
            service["granted"] = True
    monkeypatch.setattr(connections, "public", lambda: status)
    compare(inventory, "tools", [tool.name for tool in aura.toolbox.all_tools()] + [aura._finder.name])


def test_tool_registry(inventory):
    compare(inventory, "tools", (cap.name for cap in CAPABILITIES))
    compare(inventory, "skills", (
        tomllib.loads(path.read_text())["name"] for path in (ROOT / "skills").glob("*/skill.toml")
    ))


def test_mcp_advertisements(inventory, monkeypatch):
    names = []
    # Check both engine launch scripts and protocol handlers, including outside developer/.
    scripts = {path for key, path in vars(engines).items() if key.endswith("_MCP") and isinstance(path, Path)}
    handlers = {path for path in PACKAGE.rglob("*.py") if "tools/list" in path.read_text()}
    # connections/mcp_host.py names that method because it is a client: it asks a custom server for its
    # list. It advertises nothing and answers no request, which is what is checked of it here.
    client = PACKAGE / "connections" / "mcp_host.py"
    assert client in handlers and not {"handle", "reply", "serve"} & set(vars(importlib.import_module("aura.connections.mcp_host")))
    handlers.discard(client)
    assert scripts == handlers
    for path in sorted(scripts):
        server = importlib.import_module(".".join(path.relative_to(PACKAGE.parent).with_suffix("").parts))
        replies = []
        monkeypatch.setattr(server, "reply", lambda message_id, result, out=replies: out.append(result))
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        (reply,) = replies
        assert reply["tools"], path
        # A server may offer a tool only to some runs (web_mcp's search): `ALL_TOOLS` is every tool it can
        # list, and what a plain run lists must be among them. The inventory is held to all of them.
        every = getattr(server, "ALL_TOOLS", reply["tools"])
        assert all(tool in every for tool in reply["tools"]), path
        names.extend(f"{path.stem}.{tool['name']}" for tool in every)
    compare(inventory, "mcp", names)


@cache
def source_tree(module):
    return ast.parse((PACKAGE / module).read_text())


def test_surface_contract(inventory):
    anchors = {}
    for name, group in inventory.items():
        for field in ("authority", "input", "disclosure", "cancel", "trace", "stop", "coverage"):
            assert group[field].strip(), (name, field)
        assert group["coverage"] in {"uncovered", "external", "covered"}
        assert group["coverage"] != "covered" or (group["hold"] and group["test"])
        if group["coverage"] == "covered":  # the tests it names exist (T4j: a claim that can be checked)
            for named in group["test"].split("; "):
                file, _, function = named.partition("::")
                text = (Path(__file__).resolve().parent.parent / file).read_text(encoding="utf-8")
                assert function and f"def {function}(" in text, f"{name}: no test {named}"
        assert "partly" not in group or (group["coverage"] == "uncovered" and group["partly"].strip()), name
        assert any(group.get(k) for k in (*REGISTRIES, "paths")), name
        for anchor in group.get("paths", []):
            assert anchor not in anchors, (anchor, name, anchors.get(anchor))
            anchors[anchor] = name
            module, symbol = anchor.split(":")
            tree = source_tree(module)
            for part in symbol.split("."):
                tree = next((node for node in tree.body if getattr(node, "name", None) == part), None)
                assert tree is not None, f"Stale manual route {anchor}"
    # These copies never register as tools. Losing an entire manual section must fail too.
    assert {
        "hol_agent.py:HolAgent._prepare",
        "developer/container.py:DevContainer.run_check",
        "trinity_agent.py:TrinityAgent._current_files",
        "connections/remote.py:RemoteChat.deliver",
        "governor/continuous.py:ContinuousAudit.start",
        "brain.py:build_model",
        "skills.py:SkillManager.run_tests",
    } <= anchors.keys()


@pytest.mark.parametrize("kind", REGISTRIES)
def test_drift_is_rejected(inventory, kind):
    current = [item for group in inventory.values() for item in group.get(kind, [])]
    with pytest.raises(AssertionError, match="Unlisted"):
        compare(inventory, kind, [*current, "unclassified"])
    with pytest.raises(AssertionError, match="Stale"):
        compare(inventory, kind, current[1:])
