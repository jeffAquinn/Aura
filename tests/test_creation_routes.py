"""The synthetic rehearsal must not count as an answer to a live card."""
import json
import re
import tomllib
from pathlib import Path

from conftest import call, tool_turn
from test_server import post, server, waiting

ROOT = Path(__file__).parents[1]


def test_route_map_links_reach_the_named_code():
    doc = ROOT / "docs/creation-approval-routes.md"
    text = doc.read_text()
    markers = {
        "Mac": "/v1/approvals", "Windows": "/v1/approvals", "server": "aura.resume(",
        "Slack": "aura.resume(", "Aura.resume": "def resume(", "terminal": "aura.answer_displayed(",
        "synchronous chat": "self.answer_displayed(", "answer_displayed": "def answer_displayed(",
        "resume": "self.resume(", "plan review": "def review_step(", "dropped files": "def grant(",
        "Moments": "def decide(",
    }
    routes = {name: route for route, name in re.findall(r"\| `\w+ (/v1/[^`]+)` \| \[(\w+)\]", text)}
    links = re.findall(r"\[([^\]]+)\]\(([^)]+)\)", text)
    assert set(markers) | set(routes) <= {label for label, _ in links}
    for label, target in links:
        path, _, anchor = target.partition("#")
        file = doc.parent / path
        assert file.is_file(), target
        # A link names the file, and the test finds the code in it by its marker. It was a line number, which
        # every edit above the line moved: twice a gate failed on it (Aura's ruling on packet 19, 2026-12-27).
        assert not anchor, target
        if label in markers or label in routes:
            assert (routes[label] if label in routes else markers[label]) in file.read_text(), target


def test_creation_route_map(settings):
    client, _, _ = server(settings)
    surfaces = tomllib.loads((ROOT / "docs/security-routes.toml").read_text())["surface"]
    expected = {route for name, surface in surfaces.items() for route, op in surface.get("http", {}).items()
                if name == "approval" or op == "grant" or route.endswith("/decide")}
    text = (ROOT / "docs/creation-approval-routes.md").read_text()
    listed = dict(re.findall(r"\| `((?:GET|POST) /v1/[^`]+)` \| \[(\w+)\]", text))
    registered = {f"{method} {route.path}": route.endpoint.__name__
                  for route in client.app.routes for method in route.methods}
    assert listed.keys() == expected
    assert all(registered[key] == handler for key, handler in listed.items())


def test_synthetic_decision_cannot_answer_a_real_card(settings):
    client, aura, _ = server(settings, tool_turn(call("create_folder", path="Demo")))
    post(client, "/v1/chat", {"text": "Create a folder named Demo."})
    card = waiting(client)
    vectors = json.loads((ROOT / "contract/creation/vectors.json").read_text())
    decision = next(v["decision"] for v in vectors if v["expected"] == "would grant")
    stale = {"approval_id": "a-other-card", "approvals": [True]}
    assert post(client, "/v1/approvals", stale).status_code == 409
    assert waiting(client) == card and not (settings.vault_dir / "Demo").exists()
    assert not [r for r in aura.toolbox.audit.entries() if r["event"] == "approval"]
    for body in (decision, {"approval_id": card, "approvals": [decision]}):
        assert post(client, "/v1/approvals", body).status_code == 422
        assert waiting(client) == card
        assert not (settings.vault_dir / "Demo").exists()
        assert not [r for r in aura.toolbox.audit.entries() if r["event"] == "approval"]
    assert post(client, "/v1/approvals", {"approval_id": card, "approvals": [False]}).status_code == 200
    assert not (settings.vault_dir / "Demo").exists()
