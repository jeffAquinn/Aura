"""Permissions (Sprint 7, phase 1), T1: the store. permissions-design.md revision 2, with Aura's rulings
of 2026-12-24. No enforcement, route or screen here."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from aura import permissions as pm
from aura.audit import AuditLog
from aura.capabilities import CAPABILITIES, FAMILIES, rows, skill_capability

SKILL = skill_capability("pdf_text", {"purpose": "Reads a PDF", "permissions": {"vault": "read"}})


class State:
    """The state store's meta table, as the marker uses it."""

    def __init__(self):
        self.meta: dict[str, str] = {}

    def get_meta(self, key):
        return self.meta.get(key)

    def set_meta(self, key, value):
        self.meta[key] = value


class Hold:
    def __init__(self):
        self.active = False

    def __call__(self):
        return self.active


@pytest.fixture
def made(tmp_path):
    state, hold = State(), Hold()
    store = pm.PermissionStore(tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), lambda: rows([SKILL]), state, hold)
    return store, tmp_path / "data", tmp_path / "audit.jsonl", state, hold


def again(made):
    """The store as the next start of the server builds it."""
    store, data, audit, state, hold = made
    return pm.PermissionStore(data, AuditLog(audit), store.rows, state, hold)


def events(log, name):
    lines = log.read_text().splitlines() if log.exists() else []
    return [row for row in (json.loads(line) for line in lines if line.strip()) if row.get("event") == name]


def refused(store, name, setting):
    with pytest.raises(pm.Refused) as caught:
        store.change([(name, setting)])
    return caught.value


# ── the defaults and what a row may be set to ──────────────────────────────────────────────────


def test_with_nothing_stored_every_row_is_at_its_default_and_nothing_is_written(made):
    store, data, log, state, _ = made
    assert store.effective() == {row.name: row.default for row in [*CAPABILITIES, SKILL]}
    assert store.off() == frozenset() and store.asking() == frozenset()
    assert store.view()["state"] == "ok"
    assert not data.exists() and state.meta == {} and not log.exists()


def test_a_row_with_no_floor_may_be_off_ask_or_allowed(made):
    store, _, _, _, _ = made
    assert store.change([("read_file", "ask")]) == [{"capability": "read_file", "old": "allowed", "new": "ask"}]
    assert store.setting("read_file") == "ask" and store.asking() == {"read_file"}
    store.change([("read_file", "off")])
    assert store.off() == {"read_file"} and store.asking() == frozenset()
    store.change([("read_file", "allowed")])
    assert store.setting("read_file") == "allowed" and store.off() == frozenset()


@pytest.mark.parametrize("name", [row.name for row in CAPABILITIES if row.floor != "none"])
def test_a_row_with_a_floor_can_never_be_allowed(made, name):
    store, data, _, _, _ = made
    error = refused(store, name, "allowed")
    assert error.status == 409 and "always asks first" in str(error)
    assert store.setting(name) == "ask" and not (data / pm.FILE).exists()
    store.change([(name, "off")])
    assert store.setting(name) == "off"
    assert store.asking() == frozenset()  # a floored row keeps its own card: it adds no plain one


def test_what_isnt_a_row_or_a_setting_is_refused(made):
    store, data, _, _, _ = made
    assert refused(store, "no_such_tool", "off").status == 404
    assert refused(store, "read_file", "sometimes").status == 422
    assert refused(store, "read_file", None).status == 422
    assert refused(store, 7, "off").status == 404
    assert not (data / pm.FILE).exists()


def test_the_finder_stays_on_and_a_skills_row_is_the_workshops(made):
    store, _, _, _, _ = made
    for setting in ("off", "ask"):
        error = refused(store, "find_capabilities", setting)
        assert error.status == 409 and "finds her other capabilities" in str(error)
    for setting in ("off", "ask"):
        error = refused(store, "skill_pdf_text", setting)
        assert error.status == 409 and "Workshop" in str(error)
    assert store.setting("find_capabilities") == "allowed" and store.setting("skill_pdf_text") == "allowed"


def test_a_change_is_applied_whole_or_not_at_all(made):
    store, data, log, _, _ = made
    with pytest.raises(pm.Refused):
        store.change([("read_file", "off"), ("list_vault", "ask"), ("write_file", "allowed")])
    assert store.off() == frozenset() and store.asking() == frozenset()
    assert not (data / pm.FILE).exists() and not events(log, "permission_changed")
    store.change([("read_file", "off"), ("list_vault", "ask")])
    assert store.off() == {"read_file"} and store.asking() == {"list_vault"}


# ── what is kept ───────────────────────────────────────────────────────────────────────────────


def test_only_the_differences_are_stored_and_the_next_start_reads_them(made):
    store, data, _, _, _ = made
    store.change([("read_file", "off"), ("web_search", "off"), ("list_vault", "ask")])
    saved = json.loads((data / pm.FILE).read_text())
    assert saved["version"] == 1 and saved["settings"] == {"list_vault": "ask", "read_file": "off", "web_search": "off"}
    store.change([("list_vault", "allowed")])  # back at its default: no longer stored
    assert json.loads((data / pm.FILE).read_text())["settings"] == {"read_file": "off", "web_search": "off"}
    later = again(made)
    assert later.off() == {"read_file", "web_search"} and later.setting("list_vault") == "allowed"


def test_the_settings_file_is_the_users_alone_to_read(made):
    store, data, _, _, _ = made
    store.change([("read_file", "off")])
    store.change([("list_vault", "off")])
    assert (data / pm.FILE).stat().st_mode & 0o777 == 0o600
    kept = list(data.joinpath(pm.HISTORY).iterdir())
    assert len(kept) == 2 and all(path.stat().st_mode & 0o777 == 0o600 for path in kept)


def test_asking_is_worked_out_from_one_reading_of_the_rows(tmp_path):
    """Two agents share the toolbox, and a skill can be deployed between two readings: a row seen in one
    and not the other must not raise."""
    seen = {"n": 0}

    def shifting():
        seen["n"] += 1
        return rows([SKILL]) if seen["n"] % 2 else rows()

    store = pm.PermissionStore(tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), shifting, State())
    store.change([("read_file", "ask")])
    for _ in range(4):
        assert store.asking() == {"read_file"}


def test_every_change_is_audited_and_one_that_changes_nothing_isnt(made):
    store, data, log, _, _ = made
    store.change([("read_file", "off")])
    stamp = (data / pm.FILE).stat().st_mtime_ns
    assert store.change([("read_file", "off"), ("list_vault", "allowed")]) == []
    assert (data / pm.FILE).stat().st_mtime_ns == stamp
    assert [(e["capability"], e["old"], e["new"]) for e in events(log, "permission_changed")] == [("read_file", "allowed", "off")]


def test_every_saved_version_is_in_the_history_and_only_the_newest_are_kept(made, monkeypatch):
    """The newest version in the history is always what the live file says: a fallback to it can never
    undo the last change (security review, 2026-12-24: the history held only the file before it)."""
    store, data, _, _, _ = made
    monkeypatch.setattr(pm, "KEEP", 3)
    names = ["read_file", "list_vault", "search_vault", "find_clutter", "search_knowledge", "list_voices"]
    for name in names:
        store.change([(name, "off")])
        newest = max(data.joinpath(pm.HISTORY).iterdir())
        assert json.loads(newest.read_text())["settings"] == json.loads((data / pm.FILE).read_text())["settings"]
    kept = sorted(data.joinpath(pm.HISTORY).iterdir())
    assert len(kept) == 3 and set(json.loads(kept[-1].read_text())["settings"]) == set(names)
    assert {p.name for p in data.iterdir()} == {pm.FILE, pm.HISTORY}  # and no temporary file is left


def test_a_file_is_replaced_whole_or_not_at_all(made, monkeypatch):
    store, data, _, _, _ = made
    store.change([("read_file", "off")])
    before = (data / pm.FILE).read_text()

    def fails(source, target):
        raise OSError("the drive is full")

    monkeypatch.setattr(os, "replace", fails)
    with pytest.raises(OSError):
        store.change([("list_vault", "off")])
    monkeypatch.undo()
    assert (data / pm.FILE).read_text() == before and {p.name for p in data.iterdir()} == {pm.FILE, pm.HISTORY}
    assert again(made).off() == {"read_file"}  # what was saved still stands
    newest = max(data.joinpath(pm.HISTORY).iterdir())
    assert json.loads(newest.read_text())["settings"] == {"read_file": "off"}  # and the history holds no change that failed


def test_the_version_moves_with_the_settings_and_only_with_them(made):
    store, _, _, _, _ = made
    first = store.version()
    assert store.version() == first
    store.change([("read_file", "ask")])
    second = store.version()
    assert second != first
    store.change([("read_file", "off")])
    assert store.version() not in (first, second)
    store.change([("read_file", "allowed")])
    assert store.version() == first and again(made).version() == first


# ── a failure never loosens ────────────────────────────────────────────────────────────────────


def test_the_marker_is_set_at_the_first_change_and_never_cleared(made):
    store, _, _, state, _ = made
    assert state.meta == {}
    store.change([("read_file", "off")])
    assert state.meta == {pm.MARKER: "1"}
    store.reset()
    assert state.meta == {pm.MARKER: "1"}


def test_a_lost_store_is_not_taken_for_a_new_install(made):
    """Aura's P2 (2026-12-24): the file and its history gone, with the marker saying a store existed."""
    store, data, log, _, _ = made
    store.change([("read_file", "off")])
    (data / pm.FILE).unlink()
    for path in data.joinpath(pm.HISTORY).glob("*"):
        path.unlink()
    lost = again(made)
    assert lost.view()["state"] == "unreadable"
    assert lost.setting("read_file") == "ask" and lost.setting("list_vault") == "ask"  # every row without a floor
    assert lost.setting("write_file") == "ask" and lost.setting("find_capabilities") == "allowed"
    assert lost.off() == frozenset() and "read_file" in lost.asking() and "write_file" not in lost.asking()
    assert events(log, "permissions_unreadable")[-1]["why"] == "missing"


def test_a_missing_file_with_no_marker_and_no_history_is_a_new_install(made):
    store, data, log, _, _ = made
    data.mkdir()
    assert store.setting("read_file") == "allowed" and store.view()["state"] == "ok"
    assert not events(log, "permissions_unreadable")


def test_a_marker_that_cant_be_read_counts_as_a_store_that_existed(tmp_path):
    class Broken(State):
        def get_meta(self, key):
            raise OSError("the state store is locked")

    store = pm.PermissionStore(tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), rows, Broken())
    assert store.setting("read_file") == "ask" and store.view()["state"] == "unreadable"


@pytest.mark.parametrize("garbage", ["{not json", "[]", '{"settings": "off"}', "", '{"version": 1}'])
def test_an_unreadable_file_is_put_aside_and_what_was_last_saved_is_used(made, garbage):
    store, data, log, _, _ = made
    store.change([("read_file", "off")])
    store.change([("list_vault", "off")])  # the last change, a tightening: a fallback must not undo it
    (data / pm.FILE).write_text(garbage)
    later = again(made)
    assert later.off() == {"read_file", "list_vault"}
    assert later.view()["state"] == "restored"  # and the page says a kept version is in use
    assert [p.name for p in data.iterdir() if p.name.startswith(pm.FILE + ".unreadable-")]  # kept for the user to see
    used = events(log, "permissions_unreadable")[-1]
    assert used["why"] == "not a settings file" and used["used"].endswith(".json")
    later.change([("search_vault", "off")])
    assert later.view()["state"] == "ok" and again(made).off() == {"read_file", "list_vault", "search_vault"}


def test_a_file_that_cant_be_opened_never_loosens_the_last_change(made):
    """Any failure to open it (here it is gone) takes the same way as a file that can't be parsed."""
    store, data, _, _, _ = made
    store.change([("slack_read", "ask")])
    store.change([("slack_read", "off")])
    (data / pm.FILE).unlink()
    later = again(made)
    assert later.setting("slack_read") == "off" and later.view()["state"] == "restored"


def lose(data):
    """The file and every version kept of it, all unreadable."""
    (data / pm.FILE).write_text("{not json")
    for kept in data.joinpath(pm.HISTORY).iterdir():
        kept.write_text("also not json")


def test_an_unreadable_file_with_no_readable_version_makes_every_unfloored_row_ask(made):
    store, data, _, _, _ = made
    store.change([("read_file", "off")])
    lose(data)
    later = again(made)
    assert later.view()["state"] == "unreadable" and later.setting("read_file") == "ask"
    assert later.setting("web_search") == "ask" and later.off() == frozenset()


def test_after_a_failure_each_row_stays_ask_until_the_user_sets_it_again(made):
    store, data, _, _, _ = made
    store.change([("read_file", "off")])
    lose(data)
    later = again(made)
    assert later.change([("read_file", "allowed")]) == [{"capability": "read_file", "old": "ask", "new": "allowed"}]
    assert later.setting("read_file") == "allowed" and later.setting("list_vault") == "ask"
    assert later.view()["state"] == "ok"  # what is saved now says every setting
    third = again(made)
    assert third.setting("read_file") == "allowed" and third.setting("list_vault") == "ask"
    third.reset()
    assert third.effective() == {row.name: row.default for row in [*CAPABILITIES, SKILL]}


def test_a_file_that_is_a_link_is_never_read(made, tmp_path):
    store, data, _, state, _ = made
    data.mkdir()
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(json.dumps({"version": 1, "settings": {}}))
    (data / pm.FILE).symlink_to(elsewhere)
    state.meta[pm.MARKER] = "1"
    assert store.view()["state"] == "unreadable"  # a store existed, and what is there now isn't its file
    store.change([("read_file", "off")])
    assert not (data / pm.FILE).is_symlink() and json.loads(elsewhere.read_text())["settings"] == {}


def test_entries_this_registry_doesnt_allow_are_ignored_and_audited(made):
    store, data, log, _, _ = made
    data.mkdir()
    (data / pm.FILE).write_text(json.dumps({"version": 1, "settings": {
        "write_file": "allowed", "read_file": "sometimes", "find_capabilities": "off", "skill_pdf_text": "off",
        "no_such_tool": "off", "list_vault": "off", "search_vault": 3}}))
    assert store.setting("write_file") == "ask" and store.setting("read_file") == "allowed"
    assert store.setting("find_capabilities") == "allowed" and store.setting("skill_pdf_text") == "allowed"
    assert store.off() == {"list_vault"}
    ignored = events(log, "permission_ignored")[-1]["capabilities"]
    assert ignored == sorted(["write_file", "read_file", "find_capabilities", "skill_pdf_text", "no_such_tool", "search_vault"])


# ── under a hold ───────────────────────────────────────────────────────────────────────────────


def test_under_a_hold_a_setting_can_be_tightened_and_not_loosened(made):
    """Aura's P1 (2026-12-24): tighter and looser are measured against the current setting."""
    store, _, _, _, hold = made
    store.change([("read_file", "ask"), ("list_vault", "off")])
    hold.active = True
    assert store.view()["held"] is True
    store.change([("read_file", "off"), ("search_vault", "ask"), ("web_search", "off")])  # each tighter than it was
    for name, setting in (("read_file", "ask"), ("read_file", "allowed"), ("list_vault", "ask"), ("web_search", "ask")):
        error = refused(store, name, setting)
        assert error.status == 409 and "security hold" in str(error)
    with pytest.raises(pm.Refused):  # one loosening refuses the whole change
        store.change([("find_clutter", "off"), ("search_vault", "allowed")])
    assert store.setting("find_clutter") == "allowed"
    hold.active = False
    store.change([("read_file", "allowed")])
    assert store.setting("read_file") == "allowed"


def test_under_a_hold_a_reset_that_would_change_anything_is_refused(made):
    store, _, _, _, hold = made
    store.change([("read_file", "off")])
    hold.active = True
    for family in (None, "Files"):
        with pytest.raises(pm.Refused) as caught:
            store.reset(family)
        assert caught.value.status == 409
    assert store.reset("Web") == []  # nothing to loosen there: nothing to refuse
    assert store.off() == {"read_file"}


def test_a_hold_that_cant_be_asked_counts_as_one(tmp_path):
    def broken():
        raise OSError("the holds can't be read")

    store = pm.PermissionStore(tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), rows, State(), broken)
    store.change([("read_file", "off")])
    assert refused(store, "read_file", "allowed").status == 409 and store.view()["held"] is True


# ── reset ──────────────────────────────────────────────────────────────────────────────────────


def test_reset_puts_a_family_or_everything_back_at_the_defaults(made):
    store, data, log, _, _ = made
    store.change([("read_file", "off"), ("write_file", "off"), ("web_search", "off"), ("list_voices", "ask")])
    done = store.reset("Files")
    assert sorted(item["capability"] for item in done) == ["read_file", "write_file"]
    assert store.off() == {"web_search"} and store.asking() == {"list_voices"}
    assert (events(log, "permissions_reset")[-1]["family"], events(log, "permissions_reset")[-1]["rows"]) == ("Files", 2)
    assert len(store.reset()) == 2 and store.reset() == []
    assert json.loads((data / pm.FILE).read_text())["settings"] == {}
    with pytest.raises(pm.Refused) as caught:
        store.reset("No such family")
    assert caught.value.status == 404


# ── what the screen is given ───────────────────────────────────────────────────────────────────


def test_the_view_lists_every_row_by_family_with_its_choices_and_its_lock(made):
    store, _, _, _, _ = made
    store.change([("read_file", "off")])
    view = store.view()
    assert [f["family"] for f in view["families"]] == [f for f in FAMILIES if any(r.family == f for r in [*CAPABILITIES, SKILL])]
    listed = {row["capability"]: row for family in view["families"] for row in family["rows"]}
    assert set(listed) == {row.name for row in [*CAPABILITIES, SKILL]}
    assert listed["read_file"] == {"capability": "read_file", "setting": "off", "default": "allowed",
                                   "choices": ["off", "ask", "allowed"], "floor": "none", "locked": "", "owner": "core"}
    assert listed["write_file"]["choices"] == ["off", "ask"] and "always asks first" in listed["write_file"]["locked"]
    assert listed["web_search"]["choices"] == ["off", "ask"] and "off this Mac" in listed["web_search"]["locked"]
    assert listed["find_capabilities"]["choices"] == ["allowed"] and listed["find_capabilities"]["locked"]
    assert listed["skill_pdf_text"]["choices"] == ["allowed"] and "Workshop" in listed["skill_pdf_text"]["locked"]
    assert view["held"] is False and "next turn" in view["note"]
    assert all(family["summary"] for family in view["families"])


# ── from the code review of 2026-12-24 ─────────────────────────────────────────────────────────


def test_a_change_made_by_another_process_is_seen_without_a_restart(made):
    """The app's server and a terminal session each build their own store on the same data folder."""
    store, data, _, _, _ = made
    terminal = again(made)
    assert terminal.off() == frozenset()
    before = terminal.version()
    store.change([("read_file", "off"), ("list_vault", "ask")])
    assert terminal.off() == {"read_file"} and terminal.asking() == {"list_vault"} and terminal.version() != before
    store.reset()
    assert terminal.off() == frozenset() and terminal.version() == before
    (data / pm.FILE).write_text("{not json")  # and a file that goes bad under it never loosens it
    assert terminal.view()["state"] in ("restored", "unreadable") and terminal.setting("write_file") == "ask"


def test_a_first_save_that_fails_leaves_no_trace_of_a_store(made, monkeypatch):
    """Code review: the marker was set before the write, so a first change that failed on a full drive
    made the next start treat the store as lost and every row ask."""
    store, data, log, state, _ = made

    def fails(source, target):
        raise OSError("the drive is full")

    monkeypatch.setattr(os, "replace", fails)
    with pytest.raises(OSError):
        store.change([("read_file", "off")])
    monkeypatch.undo()
    assert state.meta == {} and not (data / pm.FILE).exists()
    assert not data.joinpath(pm.HISTORY).exists() or list(data.joinpath(pm.HISTORY).iterdir()) == []
    later = again(made)
    assert later.view()["state"] == "ok" and later.setting("read_file") == "allowed"
    assert not events(log, "permissions_unreadable")


def test_a_change_that_cant_be_audited_is_not_made(made, monkeypatch):
    """Code review: the file was written before the audit line, so an audit that failed left the change
    in force while the app was told nothing had changed."""
    store, data, _, _, _ = made
    store.change([("read_file", "ask")])
    before = (data / pm.FILE).read_text()
    record = store.audit.record

    def full(event, **fields):
        if event == "permission_changed":
            raise OSError("the drive is full")
        return record(event, **fields)

    monkeypatch.setattr(store.audit, "record", full)
    with pytest.raises(OSError):
        store.change([("read_file", "allowed"), ("list_vault", "off")])
    monkeypatch.undo()
    assert store.setting("read_file") == "ask" and store.off() == frozenset()
    assert json.loads((data / pm.FILE).read_text())["settings"] == json.loads(before)["settings"]
    assert again(made).setting("read_file") == "ask"


# ── Aura's review of deaa343 (2026-12-24) ──────────────────────────────────────────────────────


def test_a_connections_rows_show_only_while_its_tools_are_loaded(tmp_path):
    connected = {"list_connections", "slack_read", "slack_send"}
    store = pm.PermissionStore(tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), lambda: rows([SKILL]), State(),
                               connected=lambda: connected)
    shown = {row["capability"]: family["family"] for family in store.view()["families"] for row in family["rows"]}
    assert {"slack_read", "slack_send", "list_connections", "read_file", SKILL.name} <= set(shown)
    assert not {"gmail_read", "drive_read", "discord_send", "new_messages"} & set(shown)
    assert "Google" not in shown.values() and "Discord" not in shown.values()
    store.change([("gmail_read", "off")])  # a setting made while it was connected stays, shown or not
    assert "gmail_read" in store.off() and "gmail_read" not in {r["capability"] for f in store.view()["families"] for r in f["rows"]}
    connected.add("gmail_read")
    (row,) = [r for f in store.view()["families"] for r in f["rows"] if r["capability"] == "gmail_read"]
    assert row["setting"] == "off"


def test_a_question_about_what_is_connected_that_fails_shows_every_row(tmp_path):
    def broken():
        raise RuntimeError("the connections couldn't be read")

    store = pm.PermissionStore(tmp_path / "data", AuditLog(tmp_path / "audit.jsonl"), rows, State(), connected=broken)
    assert "gmail_read" in {row["capability"] for family in store.view()["families"] for row in family["rows"]}


def test_what_the_agent_is_built_from_comes_from_one_reading(made):
    store, _, _, _, _ = made
    store.change([("read_file", "off"), ("list_vault", "ask")])
    seen = store.snapshot()
    assert (seen.off, seen.asking, seen.version) == (store.off(), store.asking(), store.version())
    assert "write_file" not in seen.asking  # a row with a floor keeps its own card
    store.change([("search_vault", "off")])
    assert seen.off == {"read_file"} and store.snapshot().version != seen.version


def test_only_the_newest_put_aside_files_are_kept(made, monkeypatch):
    store, data, _, _, _ = made
    monkeypatch.setattr(pm, "KEEP_ASIDE", 3)
    store.change([("read_file", "off")])
    for n in range(6):
        (data / pm.FILE).write_text(f"{{not json {n}")
        later = again(made)
        assert "read_file" in later.off()
        later.change([("list_vault", "off" if n % 2 == 0 else "allowed")])  # a readable file again
    aside = sorted(p for p in data.iterdir() if p.name.startswith(pm.FILE + ".unreadable-"))
    assert len(aside) == 3 and aside[-1].read_text() == "{not json 5"


def test_a_put_aside_file_that_cant_be_removed_doesnt_stop_the_settings_being_read(made, monkeypatch):
    """Code review: the removal of older put-aside files wasn't guarded, so one that couldn't be removed
    made every reading raise, in place of the last saved version."""
    store, data, _, _, _ = made
    monkeypatch.setattr(pm, "KEEP_ASIDE", 1)
    store.change([("read_file", "off")])
    for n in range(3):
        (data / f"{pm.FILE}.unreadable-2026010{n}T000000000000Z").write_text("old")
    (data / pm.FILE).write_text("{not json")
    unlink = Path.unlink

    def refuses(self, *args, **kwargs):
        if ".unreadable-" in self.name:
            raise PermissionError("the folder can't be written")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuses)
    later = again(made)
    assert later.off() == {"read_file"} and later.view()["state"] == "restored"

