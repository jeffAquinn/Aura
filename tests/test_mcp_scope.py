"""Who gets a custom server's tools (the MCP host's ticket T8; mcp-host-design.md, Non-goals; Aura's review).

Aura's own agent, and nobody else: not Create, not Trinity, not the reviewers, not the Developers. They run
in containers and are given their tools by the engines' own lists, which this checks from three sides."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import httpx
from conftest import make_aura
from mcp_fakes import ECHO, PUBLIC, SEARCH, URL, FakeServer, resolver

from aura.connections import mcp_host as mh
from aura.developer import engines

PACKAGE = Path(engines.__file__).resolve().parents[1]
# The only modules that may name the custom servers' code: the toolbox that loads them for Aura's agent, the
# Workshop and the server (the user's routes), and the modules themselves.
MAY_NAME = {"tools/__init__.py", "governor/workshop.py", "governor/connection_audit.py", "server.py",
            "connections/mcp_host.py", "connections/mcp_pins.py"}


def approved(settings, server: FakeServer):
    aura, _ = make_aura(settings)
    aura.toolbox.mcp.connect = lambda s, token: mh.Session(s.url, token=token, inner=httpx.MockTransport(server),
                                                           resolve=resolver(PUBLIC))
    aura.toolbox.pins.approve("acme", "Acme Notes", URL, [ECHO, SEARCH])
    aura.reload_tools()
    return aura


def test_only_the_toolbox_the_workshop_and_the_routes_name_the_custom_servers_code():
    named = set()
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            modules = ([node.module or ""] if isinstance(node, ast.ImportFrom) else
                       [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
            imported = [alias.name for alias in node.names] if isinstance(node, ast.ImportFrom) else []
            if any("mcp_host" in m or "mcp_pins" in m or "connection_audit" in m for m in (*modules, *imported)):
                named.add(path.relative_to(PACKAGE).as_posix())
    assert named <= MAY_NAME, sorted(named - MAY_NAME)
    assert not {name for name in named if name.startswith("developer/") or "neo" in name or "trinity" in name or "hol" in name}


def test_no_container_side_server_advertises_a_custom_tool(settings, monkeypatch):
    """What Create, Trinity, the reviewers and the Developers can call from a container is what the engines'
    own MCP servers list. With a custom server approved, none of them lists one of its tools."""
    aura = approved(settings, FakeServer())
    assert {"acme__echo", "acme__search"} <= aura.toolbox.registered  # Aura's own agent has them
    scripts = sorted(path for key, path in vars(engines).items() if key.endswith("_MCP") and isinstance(path, Path))
    assert scripts
    for path in scripts:
        module = importlib.import_module(".".join(path.relative_to(PACKAGE.parent).with_suffix("").parts))
        replies: list = []
        monkeypatch.setattr(module, "reply", lambda message_id, result, out=replies: out.append(result))
        module.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [tool["name"] for tool in replies[0]["tools"]]
        assert not [name for name in names if "__" in name or name.startswith("acme")], path.name


def test_the_developers_and_the_workshop_are_given_none_of_aura_s_arrived_tools(settings):
    """The custom tools live in one place, the list Aura's agent is built from. Nothing that starts a
    container holds that list or the host that makes it."""
    aura = approved(settings, FakeServer())
    box = aura.toolbox
    for holder in (box.developer, box.workshop.manager, box.sandbox):
        held = {name for name, value in vars(holder).items() if value is box.mcp or value is box.sources}
        assert not held, (type(holder).__name__, held)
    assert all(tool.name.startswith("skill_") is False for tool, _ in box.mcp.source())  # and no skill can be one
