"""Corrections (Trust Ledger B3, T7; Aura's rulings 2 and 3, 2026-12-04): the user's correction becomes a
permanent constraint. Its text reaches the prompts of the agents in its scope and nowhere else; its path
fence refuses those agents' writes outright; Agent Smith's review receives it. Each time one holds, the
event is recorded as `correction_held`. Spec: Aura_Vault/Aura/docs/specs/neo-protocol-trust-ledger-design.md."""

import os
import stat

import pytest
from conftest import make_aura
from fastapi.testclient import TestClient

from aura import corrections
from aura.audit import AuditLog, acting_as
from aura.changes import ChangeStore
from aura.corrections import CorrectionStore
from aura.developer import vault_tasks as vt
from aura.moral_code import with_code
from aura.neo_agents import review_prompt
from aura.tools.vault import Vault, VaultError

TOKEN = "t0ken-" + "k" * 40
USER = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def vault(tmp_path):
    audit = AuditLog(tmp_path / "actions.jsonl")
    root = tmp_path / "vault"
    root.mkdir()
    v = Vault(root, audit)
    v.changes = ChangeStore(tmp_path / "data" / "changes", audit)
    v.corrections = CorrectionStore(tmp_path / "data" / "corrections.json")
    corrections.install(v.corrections)
    yield v
    corrections.install(None)


def held(vault):
    return [e for e in vault.audit.entries() if e["event"] == "correction_held"]


def test_the_store_is_the_users_alone(vault):
    made = vault.corrections.add("Don't rename notes in Wisdom/", scope="all", fence="Wisdom/**", changes=["c-1"])
    assert stat.S_IMODE(vault.corrections.path.stat().st_mode) == 0o600
    assert [c.id for c in CorrectionStore(vault.corrections.path).active()] == [made.id]
    for bad in ("/etc/**", "../x", ""):
        with pytest.raises(ValueError):
            vault.corrections.add("x", scope="all", fence=bad)


def test_a_path_fence_refuses_an_agent_write_and_the_user_is_never_fenced(vault):
    rule = vault.corrections.add("Leave Wisdom/ alone", scope="all", fence="Wisdom/**")
    with acting_as("aura"), pytest.raises(VaultError, match=rule.id):
        vault.write("Wisdom/a.md", "x")
    with acting_as("aura"), pytest.raises(VaultError):
        vault.make_folder("Wisdom/new")
    assert not (vault.root / "Wisdom").exists()
    with acting_as("user"):
        vault.write("Wisdom/a.md", "mine")  # the user's own write
        vault.write("Other/a.md", "fine")
    [first, second] = held(vault)
    assert (first["correction"], first["path"], first["actor"], first["how"]) == (rule.id, "Wisdom/a.md", "aura", "fence")
    assert second["path"] == "Wisdom/new"


def test_a_fence_holds_only_for_the_agents_in_its_scope_and_only_while_active(vault):
    rule = vault.corrections.add("Neo: not in Wisdom/", scope="neo", fence="Wisdom/**")
    with acting_as("aura"):
        vault.write("Wisdom/aura.md", "Aura isn't in scope")
    with acting_as("Agent Smith"), pytest.raises(VaultError):
        vault.write("Wisdom/smith.md", "his crew is")
    vault.corrections.update(rule.id, retired=True)
    with acting_as("neo"):
        vault.write("Wisdom/neo.md", "retired: no longer held")


def test_neos_applied_changes_are_fenced(vault, tmp_path):
    rule = vault.corrections.add("Not Wisdom/", scope="neo", fence="Wisdom/**")
    (vault.root / "Wisdom").mkdir()
    (vault.root / "Wisdom/a.md").write_text("v1\n")
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    (work / "Wisdom/a.md").write_text("v2\n")
    found = vt.collect(vault, copy, work)
    [line] = vt.apply(vault, copy, work, found, [True], actor="neo", by="user")
    assert line.startswith("Not applied") and rule.id in line
    assert (vault.root / "Wisdom/a.md").read_text() == "v1\n"
    assert held(vault)[0]["actor"] == "neo"


def test_a_correction_reaches_the_prompts_in_its_scope_and_nowhere_else(vault):
    vault.corrections.add("Never rename notes in Wisdom/", scope="neo")
    vault.corrections.add("Ask before deleting anything", scope="aura")
    assert "Never rename notes in Wisdom/" in with_code("Neo's crew member.", agent="Agent Jones")
    assert "Never rename" not in with_code("The Developer.", agent="aura")
    assert "Ask before deleting" in with_code("The Developer.", agent="aura")
    assert "These are law" in corrections.section("neo") and corrections.section("trinity") == ""
    assert "Never rename" not in with_code("No agent named.")


def test_smith_receives_the_corrections_and_a_block_citing_one_is_recorded(vault):
    rule = vault.corrections.add("Never rename notes in Wisdom/", scope="neo")
    prompt = review_prompt("Agent Smith", "spec", "diff", "evidence", {})
    assert "Never rename notes in Wisdom/" in prompt and rule.id in prompt and "BLOCK" in prompt
    corrections.held_in_review(vault.audit, f"VERDICT: BLOCK\nBreaks {rule.id}: renames Wisdom/a.md", "T1", "h-1")
    [entry] = held(vault)
    assert (entry["correction"], entry["how"], entry["ticket"], entry["actor"]) == (rule.id, "review", "T1", "Agent Smith")


def test_only_the_user_creates_edits_and_retires_corrections_through_the_server(settings):
    aura, _ = make_aura(settings)
    client = TestClient(__import__("aura.server", fromlist=["create_app"]).create_app(aura, TOKEN, None),
                        base_url="http://127.0.0.1")
    try:
        made = client.post("/v1/corrections", json={"text": "Not Wisdom/", "scope": "all", "fence": "Wisdom/**"},
                           headers=USER)
        assert made.status_code == 200
        rule = made.json()["correction"]
        listed = client.get("/v1/corrections", headers=USER).json()["corrections"]
        assert [c["id"] for c in listed] == [rule["id"]] and listed[0]["held"] == 0
        neo = {**USER, "X-Aura-Actor": "neo"}
        assert client.post(f"/v1/corrections/{rule['id']}", json={"retired": True}, headers=neo).status_code == 403
        assert client.post("/v1/corrections", json={"text": "x", "scope": "all"}, headers=neo).status_code == 403
        assert client.post(f"/v1/corrections/{rule['id']}", json={"retired": True}, headers=USER).status_code == 200
        assert client.get("/v1/corrections", headers=USER).json()["corrections"][0]["retired"] is True
        assert client.post("/v1/corrections", json={"text": "x", "scope": "all", "fence": "../out"},
                           headers=USER).status_code == 422
    finally:
        corrections.install(None)


def test_a_fence_holds_whatever_the_letter_case(vault):
    """Code review, Phase 2: the Mac's file system treats 'wisdom' and 'Wisdom' as one folder."""
    (vault.root / "Wisdom").mkdir()
    rule = vault.corrections.add("Leave Wisdom/ alone", scope="all", fence="Wisdom/**")
    with acting_as("aura"), pytest.raises(VaultError, match=rule.id):
        vault.write("wisdom/a.md", "x")
    assert corrections.fenced("Wisdom/**", "WISDOM/Café.md") and not corrections.fenced("Wisdom/**", "Other/a.md")


def test_neos_ship_cant_create_or_delete_a_folder_under_a_fence(vault, tmp_path):
    rule = vault.corrections.add("Not Wisdom/", scope="neo", fence="Wisdom/**")
    (vault.root / "Wisdom/old").mkdir(parents=True)
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    (work / "Wisdom/old").rmdir()
    (work / "Wisdom/new").mkdir()
    found = vt.collect(vault, copy, work)
    lines = vt.apply(vault, copy, work, found, [True] * len(found), actor="neo", by="user")
    assert lines and all(line.startswith("Not applied") and rule.id in line for line in lines)
    assert (vault.root / "Wisdom/old").is_dir() and not (vault.root / "Wisdom/new").exists()


def test_tidying_is_fenced_but_the_users_own_scratch_sweep_is_not(vault, tmp_path):
    rule = vault.corrections.add("Leave Projects/app alone", scope="aura", fence="Projects/app/**")
    build = vault.root / "Projects/app/node_modules"
    build.mkdir(parents=True)
    trash = tmp_path / "Trash"
    trash.mkdir(mode=0o700)  # the owner's alone, as the folder for removed things must be
    with acting_as("aura"):
        said = vault.trash(["Projects/app/node_modules"], trash)
    assert rule.id in said and build.is_dir()
    stale = vault.root / "Projects/app/_scratch/old.md"
    stale.parent.mkdir()
    stale.write_text("old")
    os.utime(stale, (0, 0))
    assert vault.sweep_scratch(trash_dir=trash) == ["Projects/app/_scratch/old.md"] and not stale.exists()


# Wisdom applied by relevance, T4 (the user's spec, 2026-12-13): agents propose Wisdom changes in
# Wisdom/Neo/proposals/ through the usual approvals; the fence over the top-level notes holds.

def test_the_top_level_wisdom_fence_holds_and_proposals_go_through_the_usual_approval(vault, tmp_path):
    rule = vault.corrections.add("The top-level notes in Wisdom/ are my approved text.", scope="all",
                                 fence="Wisdom/*.md")
    (vault.root / "Wisdom" / "Neo" / "proposals").mkdir(parents=True)
    (vault.root / "Wisdom/The_Guiding_Compass.md").write_text("v1\n")
    with acting_as("aura"), pytest.raises(VaultError, match=rule.id):
        vault.write("Wisdom/The_Guiding_Compass.md", "rewritten by an agent")
    with acting_as("aura"):
        vault.write("Wisdom/Neo/proposals/2026-12-13-clarity.md", "a proposal")  # not fenced: its card already asked
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    (work / "Wisdom/The_Guiding_Compass.md").write_text("v2\n")
    (work / "Wisdom/Neo/proposals/2026-12-13-neo.md").write_text("Neo's proposal\n")
    found = vt.collect(vault, copy, work)
    allowed = [True] * len(found)
    lines = vt.apply(vault, copy, work, found, allowed, actor="neo", by="user")
    assert (vault.root / "Wisdom/The_Guiding_Compass.md").read_text() == "v1\n"  # the fence held, even allowed
    assert any(line.startswith("Not applied") and rule.id in line for line in lines)
    assert (vault.root / "Wisdom/Neo/proposals/2026-12-13-neo.md").read_text() == "Neo's proposal\n"


def test_a_proposal_the_user_denies_is_never_written(vault, tmp_path):
    vault.corrections.add("The top-level notes in Wisdom/ are my approved text.", scope="all", fence="Wisdom/*.md")
    (vault.root / "Wisdom" / "Neo" / "proposals").mkdir(parents=True)
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    (work / "Wisdom/Neo/proposals/2026-12-13-neo.md").write_text("Neo's proposal\n")
    found = vt.collect(vault, copy, work)
    vt.apply(vault, copy, work, found, [False] * len(found), actor="neo", by="user")
    assert not (vault.root / "Wisdom/Neo/proposals/2026-12-13-neo.md").exists()
