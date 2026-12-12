"""On-screen names (display-names.md, N1): one editable table, `names.json`, read by the server and the
app. Code refers to stable keys only; a name changes what is shown and nothing else."""

import json
import re
from pathlib import Path

import pytest
from test_ship_gate import pushing  # noqa: F401  (a fixture)

from aura import display_names
from aura.config import PROJECT_DIR
from aura.neo_agents import GOVERNED_NEO_LABELS

TABLE = PROJECT_DIR / "names.json"  # the shipped table (display_names.TABLE follows AURA_PROJECT_DIR)


def test_the_shipped_table_loads_so_an_edit_never_fails_the_build():
    """Only that it parses to an object and loads: any edit the loader accepts passes. The names are the
    user's to change."""
    assert isinstance(json.loads(TABLE.read_text(encoding="utf-8-sig")), dict)
    names = display_names.load(TABLE)
    assert names.table["agents"].keys() == display_names.DEFAULTS["agents"].keys()
    assert all(entry["name"] for entry in names.table["agents"].values())


def test_a_table_saved_with_a_byte_order_mark_is_read(tmp_path: Path):
    path = tmp_path / "names.json"
    path.write_text(json.dumps({"agents": {"neo": {"name": "Builder"}}}), encoding="utf-8-sig")
    assert display_names.load(path).agent("neo") == "Builder"


def test_the_defaults_are_the_agreed_names():
    names = display_names.Names(display_names.DEFAULTS)
    assert names.agent("neo") == "Create" and names.agent("trinity") == "Trinity"
    assert names.agent("agent_smith") == "Adversary" and names.agent("switch") == "Dispatcher"
    assert [names.belief(k) for k in ("low", "medium", "high", "the_one")] == ["Low", "Medium", "High", "Full Approval"]
    assert names.term("oracle") == "architect" and names.term("workflow") == "Create"


def test_every_governed_agent_label_finds_its_key():
    names = display_names.Names(display_names.DEFAULTS)
    for label in GOVERNED_NEO_LABELS:
        assert display_names.key(label) in display_names.DEFAULTS["agents"], label
    assert names.agent("Neo") == "Create" and names.agent("Agent Smith") == "Adversary"
    assert names.agent("Someone new") == "Someone new"  # unknown: shown as given, never an error


def test_the_server_reads_the_table_from_the_folder_the_app_launches_it_from(monkeypatch, tmp_path: Path):
    import importlib

    (tmp_path / "names.json").write_text(json.dumps({"agents": {"neo": {"name": "Builder"}}}))
    monkeypatch.setenv("AURA_PROJECT_DIR", str(tmp_path))
    try:
        assert importlib.reload(display_names).TABLE == tmp_path / "names.json"
        assert display_names.load().agent("neo") == "Builder"
    finally:
        monkeypatch.delenv("AURA_PROJECT_DIR")
        importlib.reload(display_names)


def test_an_edited_name_is_shown_and_a_missing_one_keeps_its_default(tmp_path: Path):
    edited = tmp_path / "names.json"
    edited.write_text(json.dumps({"agents": {"neo": {"name": "Builder"}, "tank": {"symbol": "shield"}},
                                  "belief": {"the_one": "Everything"}, "unknown": {"x": "y"}}))
    names = display_names.load(edited)
    assert names.agent("neo") == "Builder" and names.belief("the_one") == "Everything"
    assert names.table["agents"]["tank"] == {"name": "Guardian", "symbol": "shield"}  # only what was edited
    assert names.agent("trinity") == "Trinity" and names.belief("low") == "Low"


def test_a_missing_or_broken_table_falls_back_to_the_defaults(tmp_path: Path):
    assert display_names.load(tmp_path / "absent.json").table == display_names.DEFAULTS
    for text in ("{not json", json.dumps(["a list"]), json.dumps({"agents": {"neo": {"name": 7}}}),
                 "[" * 100_000 + "]" * 100_000):  # too deep for the parser: RecursionError, still the defaults
        path = tmp_path / "names.json"
        path.write_text(text)
        assert display_names.load(path).table == display_names.DEFAULTS


def test_the_shared_table_is_loaded_once_and_can_be_reloaded(tmp_path: Path):
    edited = tmp_path / "names.json"
    edited.write_text(json.dumps({"agents": {"neo": {"name": "Builder"}}}))
    try:
        display_names.reload(edited)
        assert display_names.names().agent("neo") == "Builder"
    finally:
        display_names.reload()
    assert display_names.names().agent("neo") == display_names.load().agent("neo")  # whatever the user named it


# ── N2: the server's own text comes from the table ──────────────────────────────────────────

FILM = re.compile(r"\b(Neo|Morpheus|Tank|Apoc|Mouse|Switch|Dozer|Agent (Smith|Jones|Brown)|Oracle|The ONE|The One)\b")
SENTINEL = {
    "agents": {"neo": {"name": "Zed"}, "morpheus": {"name": "Guide-X"}, "tank": {"name": "Guard-X"},
               "apoc": {"name": "Filter-X"}, "mouse": {"name": "Analyst-X"}, "switch": {"name": "Router-X"},
               "dozer": {"name": "Scribe-X"}, "agent_smith": {"name": "Rev-A"}, "agent_jones": {"name": "Rev-B"},
               "agent_brown": {"name": "Rev-C"}},
    "belief": {"low": "Lvl-1", "medium": "Lvl-2", "high": "Lvl-3", "the_one": "Lvl-4"},
}


@pytest.fixture
def sentinel(monkeypatch, tmp_path: Path):
    """The shared table set to names no code or film uses, so a hard-coded name can't pass."""
    path = tmp_path / "names.json"
    path.write_text(json.dumps(SENTINEL))
    monkeypatch.setattr(display_names, "_names", display_names.load(path))


def test_server_lead_card_names_come_from_the_table(sentinel, settings):
    from test_hol_agent import _reviewing

    agent, _ = _reviewing(settings, [], [])
    agent.set_belief("terminal", "high")
    lines = agent.neo_state("terminal")["lead"]["permissions"]
    text = "\n".join(lines)
    assert "Lvl-3 belief: Zed may decide" in text, text
    assert not FILM.search(text) and "High" not in text, text


def test_server_belief_refusal_lists_the_tables_levels(sentinel, settings):
    from test_hol_agent import _reviewing

    from aura.hol_agent import HolAgentError

    agent, _ = _reviewing(settings, [], [])
    with pytest.raises(HolAgentError) as refused:
        agent.set_belief("terminal", "root")
    assert "Lvl-1, Lvl-2, Lvl-3, Lvl-4" in str(refused.value) and not FILM.search(str(refused.value))


def test_server_blueprint_refusal_names_the_lead_from_the_table(sentinel, settings, monkeypatch):
    from test_neo_blueprint import _client

    from aura.hol import BUILTIN_NAME

    client, auth = _client(settings, monkeypatch)
    snapshot = client.get("/v1/hol", headers=auth).json()["snapshot"]
    shell = client.post(f"/v1/hol/{BUILTIN_NAME}/start", json={"snapshot": snapshot, "blueprint": {
        "kind": "Fix", "goal": "Fix it", "tasks": ["Fix"], "skills": []}}, headers=auth)
    assert shell.status_code == 422 and "Zed" in shell.text and not FILM.search(shell.text), shell.text


def test_server_push_check_names_the_chronicler_from_the_table(sentinel, request):
    from test_ship_gate import _commit

    client, repo, project, _, _ = request.getfixturevalue("pushing")  # test_ship_gate's, imported above
    _commit(repo, project, "one")
    refused = client.post("/v1/hol/history/push", json={})
    error = refused.json()["error"]
    assert refused.status_code == 409 and error.startswith("Scribe-X's checks") and not FILM.search(error), error


def test_server_launch_cards_consult_sentence_names_the_lead_from_the_table(sentinel):
    from aura.model_routing import ModelChoice
    from aura.neo_consult import disclosure

    for choice in (ModelChoice("anthropic", "claude-opus-5-5"), ModelChoice("omlx", "gemma-4-12B-it-4bit")):
        said = disclosure(choice)
        assert said.startswith("When Zed consults Trinity's adviser") and not FILM.search(said), said
        assert " his " not in said and " he " not in said, said  # a name the user picks has no pronoun


def test_server_computer_use_refusal_names_the_lead_from_the_table(sentinel):
    from aura.developer.computer import ComputerError, ComputerGrant

    grant = ComputerGrant()
    grant.move("requested")
    with pytest.raises(ComputerError) as refused:
        grant.move("approved", [])
    assert str(refused.value) == "Name at least one app Zed may use."

