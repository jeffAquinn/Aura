"""Where Neo meets personal data (the user, 2026-12-04): refused at every Belief level, The ONE included.

Neo reaches the Vault only through Aura: a chat turn he starts, a card he answers, sandboxed Python
he approves, and the apps he drives. Each is checked here. The user's own turns are unchanged."""

from types import SimpleNamespace

import pytest

from aura.audit import AuditLog, asked_by, asked_by_actor
from aura.holds import EMPTY as EMPTY_HOLDS
from aura.tools.vault import Vault, vault_tools

CARD = "4539 5787 6362 1486"  # made up: passes Luhn


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    for rel, text in (("Wisdom/tides.md", "high tide at six"), ("Finance/statement.csv", "balance,1200"),
                      ("Knowledge/cards.md", f"tide card {CARD}"), ("Knowledge/tides.md", "tide tables"),
                      ("notes.md", f"tide day; card {CARD}")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    audit = AuditLog(tmp_path / "audit.jsonl")
    v = Vault(root, audit)
    return v, {t.name: t for t in vault_tools(v)}, audit


def use(tools, name, **args):
    return tools[name].invoke(args)


def test_neos_turn_cant_read_list_or_search_personal_files(vault):
    _, tools, audit = vault
    with asked_by_actor("neo"):
        for path in ("Finance/statement.csv", "notes.md"):  # by its folder, by its contents
            reply = use(tools, "read_file", path=path)
            assert reply.startswith("Blocked: That is personal data") and "1200" not in reply and "4539" not in reply
        assert use(tools, "read_file", path="Wisdom/tides.md") == "high tide at six"
        listing = use(tools, "list_vault", path=".")
        assert "Finance" not in listing and "Wisdom/" in listing
        found = use(tools, "search_vault", query="tide")
        assert "Wisdom/tides.md" in found and "notes.md" not in found and "4539" not in found
        knowledge = use(tools, "search_knowledge", query="tide")
        assert "Knowledge/tides.md" in knowledge and "cards.md" not in knowledge and "4539" not in knowledge
    refused = [e for e in audit.entries() if e["event"] == "personal_data_refused"]
    assert {e["path"] for e in refused} >= {"Finance/statement.csv", "notes.md"}
    # The reason, never the data. `prev` (the hash chain) and `ts` are left out: a random hash holds
    # "4539" or "1200" about once in 500 entries, which made this test fail by chance (verify, 2026-12-15).
    said = [str({k: v for k, v in e.items() if k not in ("prev", "ts")}) for e in refused]
    assert all("4539" not in s and "1200" not in s for s in said)


def test_the_users_own_turn_reads_everything(vault):
    _, tools, _ = vault
    assert asked_by() == "user"
    assert use(tools, "read_file", path="Finance/statement.csv") == "balance,1200"
    assert CARD in use(tools, "read_file", path="notes.md")
    assert "Finance/" in use(tools, "list_vault", path=".")


def test_neo_cant_approve_a_card_for_a_personal_or_neo_fenced_file():
    """Ruling A (2026-12-04): a fence scoped to Neo holds for cards he approves at The ONE too."""
    from aura.neo_belief import neo_card_refusal

    card = lambda path: [{"tool": "write_file", "args": {"path": path, "content": "x"}}]
    assert "personal data" in neo_card_refusal(card("Finance/budget.md"))
    assert neo_card_refusal(card("Wisdom/a.md")) is None
    fenced = lambda path: "a fence on Wisdom/**" if path.casefold().startswith("wisdom/") else None
    assert "fence" in neo_card_refusal(card("Wisdom/a.md"), fenced=fenced)
    assert neo_card_refusal(card("Ideas/a.md"), fenced=fenced) is None


def test_the_server_applies_neos_fences_to_his_cards(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "p" * 40
    aura, _ = make_aura(settings)
    aura.toolbox.vault.corrections.add("Leave Wisdom alone", "neo", "Wisdom/**", [])
    aura.pending = lambda: {"actions": [{"tool": "write_file", "args": {"path": "Wisdom/note.md", "content": "x"}}]}
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    neo = {"Authorization": f"Bearer {token}", "X-Aura-Actor": "neo"}
    reply = client.post("/v1/approvals", json={"approvals": [], "approval_id": "a-any"}, headers=neo)
    assert reply.status_code == 403 and "fence" in reply.json()["error"]


def test_a_turn_neo_started_stays_his_through_auras_steps():
    """turn_step puts the audit actor back to Aura; the request marker stays Neo's."""
    from aura.server import turn_step

    seen = []
    def events():
        seen.append(asked_by())
        yield "event"
    with asked_by_actor("neo"):
        turn_step(events(), "aura")
    assert seen == ["neo"]


@pytest.mark.parametrize("bundle, name", [
    ("com.intuit.QuickenMac", "Quicken"), ("com.example.bank", "Chase Mobile"), ("com.apple.Passbook", "Wallet"),
    ("com.agilebits.onepassword-osx", "1Password 7"), ("com.lastpass.LastPass", "LastPass"),
    ("com.intuit.turbotax", "TurboTax"), ("com.youneedabudget.ynab", "YNAB"),
])
@pytest.mark.parametrize("belief", ["low", "the_one"])
def test_finance_and_password_apps_are_never_neos(bundle, name, belief):
    from aura.developer.computer import GrantedApp, refusal

    assert refusal(GrantedApp(bundle, name), belief), (bundle, name)


def test_other_apps_are_unchanged():
    from aura.developer.computer import GrantedApp, refusal

    assert refusal(GrantedApp("com.apple.dt.Xcode", "Xcode")) is None
    assert refusal(GrantedApp("com.apple.Notes", "Notes")) is None


def test_python_neo_approves_sees_the_vault_without_personal_files(tmp_path, monkeypatch):
    from aura.tools import sandbox as sb
    from aura.tools.sandbox import Sandbox, sandbox_tools

    root = tmp_path / "vault"
    (root / "Finance").mkdir(parents=True)
    (root / "Finance/statement.csv").write_text("balance,1200")
    (root / "budget.csv").write_text("rent,900")
    box = Sandbox(sb.DEFAULT_IMAGE, root, 30, AuditLog(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(box, "ensure_image", lambda *a: None)
    box.holds = SimpleNamespace(snapshot=lambda: EMPTY_HOLDS)  # wired, nothing held
    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    mounted = []

    def run(command, **_):
        source = next((part.split("source=")[1].split(",")[0] for part in command if "target=/vault" in part), None)
        if source is None:  # the container cleanup after the run
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        from pathlib import Path
        files = sorted(p.relative_to(source).as_posix() for p in Path(source).rglob("*") if p.is_file())
        mounted.append((source, files))
        return SimpleNamespace(stdout="ok", stderr="", returncode=0)
    monkeypatch.setattr(sb.subprocess, "run", run)
    from aura.tools.sandbox import describe_run
    [run_python] = sandbox_tools(box, lambda _: None)
    call = {"code": "print(1)", "files": ["Finance", "budget.csv"]}  # T3: a run sees only what it names
    describe_run(call["code"], 30, files=call["files"], sandbox=box)
    run_python.invoke(call)
    source, files = mounted[-1]
    assert source != str(box.vault_dir) and files == ["Finance/statement.csv", "budget.csv"]  # the user's own run
    with asked_by_actor("neo"):
        describe_run(call["code"], 30, files=call["files"], sandbox=box)
        answer = run_python.invoke(call)
        assert "personal data" in answer and len(mounted) == 1  # a named personal folder: no run, never a partial one
        (root / "Finance/notes.md").write_text("ordinary")
        call = {"code": "print(1)", "files": ["budget.csv"]}
        describe_run(call["code"], 30, files=call["files"], sandbox=box)
        run_python.invoke(call)
    source, files = mounted[-1]
    assert source != str(box.vault_dir) and files == ["budget.csv"]
    from pathlib import Path
    assert not Path(source).exists()  # the copy is removed after the run


def test_neo_cant_search_the_users_archived_chats(tmp_path):
    from aura.tools.chats import chat_tools

    [search] = chat_tools(tmp_path)
    with asked_by_actor("neo"):
        assert search.invoke({"query": "card"}).startswith("Blocked: That is personal data")
    assert not search.invoke({"query": "card"}).startswith("Blocked")  # the user's own search runs


def test_neo_cant_change_or_delete_a_personal_file_by_any_route(vault):
    """The Vault's own write check, under every write and delete (simplify review): the card check is
    only the first refusal."""
    v, _, _ = vault
    from aura.tools.vault import VaultError

    with asked_by_actor("neo"):
        for attempt in (lambda: v.write_atomic("Finance/new.md", "x"), lambda: v.delete("Finance/statement.csv"),
                        lambda: v.make_folder("Personal")):
            with pytest.raises(VaultError, match="personal data"):
                attempt()
        v.write_atomic("Ideas/new.md", "x")  # anything else as before
    assert (v.root / "Finance/statement.csv").read_text() == "balance,1200"


@pytest.mark.parametrize("spelling", ["./Wisdom/a.md", "Notes/../Wisdom/a.md", "wisdom/a.md"])
def test_a_neo_fence_holds_however_the_card_spells_the_path(vault, spelling):
    """Code review: the card check ran on the raw path; the write runs as Aura. Both hold now."""
    v, _, _ = vault
    from aura.corrections import CorrectionStore
    from aura.tools.vault import VaultError

    v.corrections = CorrectionStore(v.root.parent / "data/corrections.json")
    v.corrections.add("Leave Wisdom alone", "neo", "Wisdom/**", [])
    with asked_by_actor("neo"), pytest.raises(VaultError, match="fences"):
        v.write_atomic(spelling, "x")  # Aura's write, on Neo's approval
    v.write_atomic("Wisdom/a.md", "x")  # the user's own


def test_the_archived_chats_folder_is_never_neos(vault):
    v, tools, _ = vault
    (v.root / "Chats").mkdir()
    (v.root / "Chats/2026-12-01.md").write_text("tide talk with the user")
    with asked_by_actor("neo"):
        assert use(tools, "read_file", path="Chats/2026-12-01.md").startswith("Blocked")
        assert "Chats" not in use(tools, "list_vault", path=".")
        assert "Chats" not in use(tools, "search_vault", query="tide")


def test_a_card_neo_raised_is_described_honestly_to_the_user(vault):
    """The user may answer it: the card mustn't say "will be blocked" when their approval would work."""
    v, _, _ = vault
    with asked_by_actor("neo"):
        line = v.describe_change("write_file", {"path": "Finance/notes.md", "content": "x"})
    assert "blocked" not in line and line.startswith("create file 'Finance/notes.md'")


def test_neos_own_work_counts_as_his_request():
    """HOL: _neo_decides and his computer actions run on a bridge thread, not through the Guard."""
    from aura.audit import attributed_to

    @attributed_to("neo")
    def work():
        return asked_by()
    assert work() == "neo" and asked_by() == "user"


def test_neos_workspace_never_holds_a_personal_file(tmp_path):
    """Code review: a HOL session copied the whole Vault into Neo's container."""
    from aura.hol_agent import HolAgent

    source = tmp_path / "vault"
    for rel, text in (("Wisdom/tides.md", "tides"), ("Finance/statement.csv", "balance"), ("notes.md", f"card {CARD}")):
        (source / rel).parent.mkdir(parents=True, exist_ok=True)
        (source / rel).write_text(text)
    work, copy = HolAgent._prepare(SimpleNamespace(), source, tmp_path / "work")
    assert sorted(copy.files) == ["Wisdom/tides.md"]
    assert not (work / "Finance").exists() and not (work / "notes.md").exists()


@pytest.mark.parametrize("change", ["deleted", "now a link"])
def test_a_note_that_goes_while_neos_copy_is_made_is_left_out(tmp_path, monkeypatch, change):
    """Tidying notes as a session started failed the whole copy. A link in its place was followed."""
    from aura.hol_agent import HolAgent

    source = tmp_path / "vault"
    source.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (source / name).write_text(name)
    (tmp_path / "outside.txt").write_text("outside the Vault")
    real = HolAgent._snapshot

    def then_gone(*args):
        found = real(*args)
        (source / "b.md").unlink()
        if change == "now a link":
            (source / "b.md").symlink_to(tmp_path / "outside.txt")
        return found

    monkeypatch.setattr(HolAgent, "_snapshot", staticmethod(then_gone))
    work, copy = HolAgent._prepare(SimpleNamespace(), source, tmp_path / "work")
    assert sorted(copy.files) == sorted(p.name for p in work.iterdir()) == ["a.md", "c.md"]
    assert (work / "c.md").read_text() == "c.md" and copy.bytes == 8


def test_neo_cant_read_a_personal_change_on_the_changes_page(settings):
    from conftest import make_aura
    from fastapi.testclient import TestClient

    from aura.server import create_app

    token = "t0ken-" + "q" * 40
    aura, _ = make_aura(settings)
    vault = aura.toolbox.vault
    with asked_by_actor("user"):
        from aura.audit import acting_as
        with acting_as("aura"):
            vault.write_atomic("Ideas/card.md", f"card {CARD}")
            vault.write_atomic("Ideas/tides.md", "tides")
    made = {e["path"]: e["id"] for e in aura.toolbox.audit.entries() if e["event"] == "agent_change"}
    client = TestClient(create_app(aura, token, None), base_url="http://127.0.0.1")
    user = {"Authorization": f"Bearer {token}"}
    neo = {**user, "X-Aura-Actor": "neo"}
    assert client.get(f"/v1/changes/{made['Ideas/card.md']}", headers=neo).status_code == 403
    assert client.get(f"/v1/changes/{made['Ideas/card.md']}", headers=user).status_code == 200
    assert client.get(f"/v1/changes/{made['Ideas/tides.md']}", headers=neo).status_code == 200


@pytest.mark.parametrize("path", ["Private/accounts.json", "Finance/2024.yaml", "Medical/history.html",
                                  "Personal/ids.sql", "passwords.json", "bank_export.json", "credentials.toml",
                                  "Private/tool.py"])
def test_data_files_and_private_folders_are_judged_by_their_names_too(path):
    """Security review: a .json or .yaml suffix skipped every name rule."""
    from aura.personal_data import personal_path

    assert personal_path(path), path


def test_a_password_in_json_is_recognised():
    from aura.personal_data import personal_text

    assert personal_text('{"login": "me", "password": "Hunter2!xyz"}') == "a password"


def test_neo_cant_list_a_private_folder_or_overwrite_a_file_holding_personal_data(vault):
    """Security review: list_vault("Private") showed its .json files; notes.md (a card number) could be replaced."""
    v, tools, _ = vault
    from aura.tools.vault import VaultError

    (v.root / "Private").mkdir()
    (v.root / "Private/accounts.json").write_text("{}")
    with asked_by_actor("neo"):
        assert use(tools, "list_vault", path="Private").startswith("Blocked: That is personal data")
        with pytest.raises(VaultError, match="personal data"):
            v.write_atomic("notes.md", "x", overwrite=True)
    assert CARD in (v.root / "notes.md").read_text()


def test_python_neo_approves_on_a_linked_vault_is_refused_before_launch(tmp_path, monkeypatch):
    # Aura, 2026-12-13 (after T6): a Vault root swapped for a link still stops before any sandbox starts, and
    # Neo's tool answers with a refusal instead of failing his turn with an error.
    import os

    from aura.tools import sandbox as sb
    from aura.tools.sandbox import Sandbox, sandbox_tools

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "budget.csv").write_text("rent,900")
    box = Sandbox(sb.DEFAULT_IMAGE, vault, 30, AuditLog(tmp_path / "audit.jsonl"))  # resolved once, at startup
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "host.txt").write_text("not the Vault")
    os.rename(vault, tmp_path / "vault-moved")  # later, the Vault folder is replaced by a link
    os.symlink(elsewhere, vault)
    monkeypatch.setattr(box, "ensure_image", lambda *a: None)
    box.holds = SimpleNamespace(snapshot=lambda: EMPTY_HOLDS)  # wired, nothing held
    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    commands = []
    monkeypatch.setattr(sb.subprocess, "run", lambda command, **_: commands.append(command))
    [run_python] = sandbox_tools(box, lambda _: None)
    with asked_by_actor("neo"):
        answer = run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert commands == []  # no container started, nothing cleaned up: the run never began
    assert answer.startswith("Couldn't run the code:") and "nothing was run" in answer
    from aura.path_checks import NOT_OK
    assert NOT_OK.match(answer)  # a plan step's tool_ok check counts it as failed, never as done (code review)
    events = [line for line in (tmp_path / "audit.jsonl").read_text().splitlines() if "vault_copy_refused" in line]
    assert len(events) == 1 and '"actor": "neo"' in events[0] and str(elsewhere) not in events[0]


def test_a_refused_vault_copy_whose_audit_entry_cant_be_written_still_refuses(tmp_path, monkeypatch, caplog):
    # Aura's condition on 3d6b5b9 (2026-12-13): a full drive that fails the audit write keeps the same
    # refusal, still before any Docker command.
    import os

    from aura.path_checks import NOT_OK
    from aura.tools import sandbox as sb
    from aura.tools.sandbox import Sandbox, sandbox_tools

    vault = tmp_path / "vault"
    vault.mkdir()
    box = Sandbox(sb.DEFAULT_IMAGE, vault, 30, AuditLog(tmp_path / "audit.jsonl"))
    (tmp_path / "elsewhere").mkdir()
    os.rename(vault, tmp_path / "vault-moved")
    os.symlink(tmp_path / "elsewhere", vault)

    def full_drive(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(box.audit, "record", full_drive)
    monkeypatch.setattr(box, "ensure_image", lambda *a: None)
    box.holds = SimpleNamespace(snapshot=lambda: EMPTY_HOLDS)  # wired, nothing held
    monkeypatch.setattr(sb, "find_docker", lambda: "docker")
    commands = []
    monkeypatch.setattr(sb.subprocess, "run", lambda command, **_: commands.append(command))
    [run_python] = sandbox_tools(box, lambda _: None)
    with asked_by_actor("neo"):
        answer = run_python.invoke({"code": "print(1)", "files": ["budget.csv"]})
    assert commands == []
    assert NOT_OK.match(answer) and "nothing was run" in answer
    assert "couldn't record the refused Vault copy" in caplog.text
    assert str(tmp_path) not in caplog.text  # the log keeps paths out, as the audit entry does (code review)
