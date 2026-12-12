"""On-screen names (display-names.md, N1): one editable table, `names.json`, read by the server and the
app. Code refers to stable keys only; a name changes what is shown and nothing else."""

import json
from pathlib import Path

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
