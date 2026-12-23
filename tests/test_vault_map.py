"""The Codex of Emergence: the vault's layout, laid out once, never overwriting, known to Aura."""

from __future__ import annotations

from datetime import date

import pytest

from aura.audit import AuditLog
from aura.persona import system_prompt
from aura.tools import vault_map
from aura.tools.vault import Vault

DAY = date(2026, 11, 23)
PARTS = ["The_Absolute_R", "The_Interface_Many", "The_Witness_Relational"]
LIBRARIES = ["Knowledge", "Wisdom"]


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    return Vault(root, AuditLog(tmp_path / "audit.jsonl"))


def test_an_empty_vault_gets_the_three_parts_the_map_and_the_manifesto(vault):
    created = vault_map.seed(vault, DAY)
    assert created == [*(p + "/" for p in PARTS), "Conversations/", *(p + "/" for p in LIBRARIES),
                       "Manifesto_of_the_Lens.md", "Map_of_the_Ascent.md"]
    assert all((vault.root / p).is_dir() for p in PARTS)
    manifesto = (vault.root / "Manifesto_of_the_Lens.md").read_text()
    assert vault_map.REALIZATION in manifesto and "Monday, November 23, 2026" in manifesto
    the_map = (vault.root / "Map_of_the_Ascent.md").read_text()
    assert all(f"[{p}](<{p}/>)" in the_map for p in [*PARTS, *LIBRARIES]) and "(no notes yet)" in the_map
    assert "vault_map_laid_out" in vault.audit.path.read_text()


def test_existing_notes_are_kept_and_indexed_on_the_map(vault):
    (vault.root / "Conversations").mkdir()
    note = vault.root / "Conversations" / "The_Architecture_of_Emergence.md"
    note.write_text("# Ours\n")
    (vault.root / "Manifesto_of_the_Lens.md").write_text("the user's own words")
    created = vault_map.seed(vault, DAY)
    assert "Conversations/" not in created and "Manifesto_of_the_Lens.md" not in created  # never overwritten
    assert (vault.root / "Manifesto_of_the_Lens.md").read_text() == "the user's own words"
    assert note.read_text() == "# Ours\n"
    assert ("- [The Architecture of Emergence](<Conversations/The_Architecture_of_Emergence.md>)"
            in (vault.root / "Map_of_the_Ascent.md").read_text())  # fmt: skip


def test_it_is_laid_out_once_a_removed_part_stays_removed(vault):
    vault_map.seed(vault, DAY)
    (vault.root / PARTS[1]).rmdir()
    (vault.root / "Map_of_the_Ascent.md").unlink()
    assert vault_map.seed(vault, DAY) == []  # another part remains: the user's choice stands
    assert not (vault.root / PARTS[1]).exists() and not (vault.root / "Map_of_the_Ascent.md").exists()


def test_an_existing_vault_gets_libraries_once_without_recreating_removed_folders(vault):
    (vault.root / PARTS[0]).mkdir()
    assert vault_map.seed(vault) == ["Knowledge/", "Wisdom/"]
    (vault.root / "Knowledge").rmdir()
    assert vault_map.seed(vault) == []


def test_aura_knows_where_each_kind_of_note_belongs(tmp_path):
    prompt = system_prompt(DAY, "gemma4:26b", tmp_path)
    assert "Codex of Emergence" in prompt and "not the Codex developer" in prompt
    assert "[Source: Knowledge/path.md]" in prompt
    for folder in [*PARTS, *LIBRARIES, "Conversations", "Map_of_the_Ascent.md", "Manifesto_of_the_Lens.md"]:
        assert folder in prompt


def test_starting_aura_lays_out_the_vault(tmp_path, monkeypatch, capsys):
    import builtins

    from aura import main

    monkeypatch.setattr(builtins, "input", lambda prompt="": (_ for _ in ()).throw(EOFError))
    main.main()  # starts, then leaves at once (Ctrl-D)
    root = tmp_path / "vault"  # conftest points AURA_VAULT_DIR here
    assert all((root / p).is_dir() for p in PARTS) and (root / "Map_of_the_Ascent.md").is_file()


# ── F5 of sop-md-audit.md: the Map's state section is refreshed; the rest stays the user's ───────


def _state(vault):
    text = (vault.root / "Map_of_the_Ascent.md").read_text()
    return text[text.index(vault_map.STATE_START):text.index(vault_map.STATE_END)]


def test_refresh_adds_one_marked_section_with_file_counts_and_last_changed_dates(vault):
    import os

    vault_map.seed(vault, DAY)
    note = vault.root / "Knowledge" / "tides.md"
    note.write_text("# Tides\n")
    (vault.root / "Knowledge" / "deep").mkdir()
    (vault.root / "Knowledge" / "deep" / "moon.txt").write_text("moon")
    (vault.root / "Knowledge" / ".DS_Store").write_text("finder")
    for path in (note, vault.root / "Knowledge" / "deep" / "moon.txt"):
        os.utime(path, (1_797_000_000, 1_797_000_000))  # 2026-12-11 UTC
    before = (vault.root / "Map_of_the_Ascent.md").read_text()

    assert vault_map.refresh(vault) == "refreshed"

    after = (vault.root / "Map_of_the_Ascent.md").read_text()
    assert after.startswith(before.rstrip("\n"))  # everything that was there is still there, in place
    state = _state(vault)
    assert "| [Knowledge](<Knowledge/>) | 2 | 2026-12-1" in state  # hidden files aren't counted
    assert "| [Wisdom](<Wisdom/>) | 0 | |" in state
    assert after.count(vault_map.STATE_START) == 1 and "vault_map_refreshed" in vault.audit.path.read_text()


def test_refresh_changes_only_what_is_between_its_markers(vault):
    vault_map.seed(vault, DAY)
    vault_map.refresh(vault)
    path = vault.root / "Map_of_the_Ascent.md"
    mine = path.read_text().replace("# Map of the Ascent", "# Our Map, as I rewrote it") + "\nMy own closing words.\n"
    path.write_text(mine)
    (vault.root / "Wisdom" / "one.md").write_text("one")

    assert vault_map.refresh(vault) == "refreshed"

    text = path.read_text()
    assert text.startswith("# Our Map, as I rewrote it") and text.endswith("\nMy own closing words.\n")
    assert "| [Wisdom](<Wisdom/>) | 1 |" in _state(vault)
    head, tail = mine.split(vault_map.STATE_START)[0], mine.split(vault_map.STATE_END)[1]
    assert text.split(vault_map.STATE_START)[0] == head and text.split(vault_map.STATE_END)[1] == tail


def test_refresh_writes_nothing_when_nothing_changed(vault):
    vault_map.seed(vault, DAY)
    vault_map.refresh(vault)
    path = vault.root / "Map_of_the_Ascent.md"
    stamp = path.stat().st_mtime_ns
    assert vault_map.refresh(vault) == "unchanged" and path.stat().st_mtime_ns == stamp
    assert vault.audit.path.read_text().count("vault_map_refreshed") == 1


def test_refresh_leaves_a_removed_or_damaged_map_alone(vault):
    assert vault_map.refresh(vault) == "no map"  # never created here: seeding does that, once
    vault_map.seed(vault, DAY)
    path = vault.root / "Map_of_the_Ascent.md"
    for damaged in (path.read_text() + f"\n{vault_map.STATE_START}\nno end marker\n",
                    f"{vault_map.STATE_END}\n{vault_map.STATE_START}\n",
                    f"{vault_map.STATE_START}\n{vault_map.STATE_END}\n{vault_map.STATE_START}\n{vault_map.STATE_END}\n"):
        path.write_text(damaged)
        assert vault_map.refresh(vault) == "markers unreadable" and path.read_text() == damaged
    path.unlink()
    path.symlink_to(vault.root / "Manifesto_of_the_Lens.md")
    assert vault_map.refresh(vault) == "no map"  # a link is never written through
    assert vault_map.STATE_START not in (vault.root / "Manifesto_of_the_Lens.md").read_text()


def test_refresh_skips_a_removed_part_and_links(vault, tmp_path):
    vault_map.seed(vault, DAY)
    (vault.root / "Wisdom").rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("x")
    (vault.root / "Knowledge" / "linked").symlink_to(outside)
    (vault.root / "Knowledge" / "link.md").symlink_to(outside / "secret.md")
    vault_map.refresh(vault)
    state = _state(vault)
    assert "Wisdom" not in state and "| [Knowledge](<Knowledge/>) | 0 | |" in state


def test_a_refreshed_map_keeps_its_creation_time(tmp_path):
    # Decision 6 (Aura's review 6): a hold's line starts at the held file's creation, so a save by
    # replacing the Map must not give it a new one.
    import os

    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit.jsonl"))
    vault_map.seed(vault)
    path = vault.root / "Map_of_the_Ascent.md"
    os.utime(path, (1_700_000_000, 1_700_000_000))  # on APFS this moves the creation time back too
    born = os.stat(path).st_birthtime
    (vault.root / "Knowledge").mkdir(exist_ok=True)
    (vault.root / "Knowledge" / "tides.md").write_text("# Tides\n")
    assert vault_map.refresh(vault) == "refreshed"
    assert abs(os.stat(path).st_birthtime - born) < 2 and os.stat(path).st_mtime > born + 1000  # born then, changed now
