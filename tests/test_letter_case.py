"""Aura's private folders on a disk that tells letter case apart (Linux; the Windows design, phase W0).

The Mac's disk ignores letter case, so Aura compares the private folders' names folded to lower
case. On Linux `Chats` and `chats` are two folders. These say the same thing on both: what a
Developer's job leaves in a private folder of its working copy is never brought back, and the user
is told."""

from conftest import make_aura
from langchain_core.messages import AIMessage

from aura.developer import vault_tasks as vt


def test_a_jobs_work_in_a_private_folder_is_never_brought_back_and_the_user_is_told(settings, tmp_path):
    aura, _ = make_aura(settings, AIMessage("ok"))
    vault = aura.toolbox.vault
    for path in ("Chats/a.md", "_scratch/Plans/p.md", "Notes/n.md"):
        (vault.root / path).parent.mkdir(parents=True, exist_ok=True)
        (vault.root / path).write_text("text")
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    assert not (work / "Chats").exists() and not (work / "_scratch" / "Plans").exists()
    for made in ("Chats/new.md", "_scratch/Plans/new.md", "Notes/new.md"):
        (work / made).parent.mkdir(parents=True, exist_ok=True)
        (work / made).write_text("written by the job")
    changes = vt.collect(vault, copy, work)
    named = {str(getattr(change, "path", change)) for change in changes}
    assert any("Notes/new.md" in name for name in named), named
    assert not any("chats" in name.casefold() or "plans" in name.casefold() for name in named), named
    note = vt.left_behind(vault, copy, work)
    assert "'chats/'" in note and "'_scratch/plans/'" in note and "saved chats" in note, note  # each folder named


def test_the_note_counts_every_spelling_and_follows_no_link(settings, tmp_path):
    aura, _ = make_aura(settings, AIMessage("ok"))
    vault = aura.toolbox.vault
    (vault.root / "Notes").mkdir(parents=True, exist_ok=True)
    (vault.root / "Notes" / "n.md").write_text("text")
    work = tmp_path / "work"
    copy = vt.prepare(vault, ".", work)
    assert vt.left_behind(vault, copy, work) == ""  # nothing left in a private folder: nothing to say
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.md").write_text("not the job's work")
    (work / "Chats").symlink_to(outside)  # a link where the folder would be leads elsewhere: not followed
    assert vt.left_behind(vault, copy, work) == ""
    (work / "Chats").unlink()
    (work / "CHATS").mkdir()  # another spelling of the same private folder, on either kind of disk
    (work / "CHATS" / "new.md").write_text("written by the job")
    assert "'chats/'" in vt.left_behind(vault, copy, work)
    if not (work / "chats").exists():  # a disk that tells letter case apart: a second folder beside it
        (work / "CHATS" / "new.md").unlink()
        assert vt.left_behind(vault, copy, work) == ""
        (work / "chats").mkdir()
        (work / "chats" / "new.md").write_text("written by the job")
        assert "'chats/'" in vt.left_behind(vault, copy, work)
