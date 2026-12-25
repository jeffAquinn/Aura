"""Personal data Neo is always refused (the user, 2026-12-04): "Make any bank statements / passwords /
keychains / personal data refused by default no matter what belief Neo is in." Names and contents."""


import os
from types import SimpleNamespace

import pytest

from aura.audit import asked_by, asked_by_actor
from aura.holds import EMPTY as EMPTY_HOLDS
from aura.personal_data import (
    personal,
    personal_path,
    personal_text,
    public_copy,
)

CARD = "4539 5787 6362 1486"  # made up: passes Luhn, not a public test number
KEY_HEADER = "-----BEGIN " + "RSA PRIVATE KEY-----"


@pytest.mark.parametrize("path", [
    "Finance/Chase statement.pdf", "Documents/2026 Tax Return.pdf", "W-2 2025.pdf", "scans/passport.png",
    "Personal/anything.md", "Private/notes.md", "Medical/visit.md", "Health/x.txt", "bank/x.csv",
    "export.kdbx", "login.keychain-db", "cert.p12", "Downloads/checking.ofx", "Passwords.csv",
    "Social Security card.jpg", "credit card numbers.txt", "Payslips/march.pdf", "FINANCE/x.md",
    "BankStatement2024.pdf", "Chase statement.pdf", "Chats/2026-12-01.md", "401k.pdf",
    "Projects/app/private/util.py",  # a private folder holds its code too (security review)
])
def test_personal_names_and_folders_are_recognised(path):
    assert personal_path(path), path


@pytest.mark.parametrize("path", [
    "Wisdom/tides.md", "Projects/plan.md", "Aura/src/aura/syntax.py", "Knowledge/taxonomy.md",
    "Ideas/personal-best running times.md",  # a word inside a file name, not a private folder
    "talks/roadmap.key",  # a Keynote deck
    "Aura/docs/statementless.md",
    "docs/problem-statement.md", "src/auth/reset_password.py", "src/auth/PasswordField.swift",  # code review
])
def test_ordinary_files_are_not(path):
    assert personal_path(path) is None, path


@pytest.mark.parametrize("text, why", [
    (f"card: {CARD}", "card"),
    ("Pay to GB82 WEST 1234 5698 7654 32 by Friday", "IBAN"),
    ("SSN 123-45-6789", "Social Security"),
    ("Routing: 021000021", "routing"),
    ("Account number: 12345678", "account"),
    (f"{KEY_HEADER}\nMIIE...", "private key"),
    ("wifi\npassword: hunter2-home\n", "password"),
    ("token " + "xoxb-" + "1234567890-abcdefghij", "credential"),
])
def test_personal_contents_are_recognised(text, why):
    assert why.casefold() in (personal_text(text) or "").casefold()


@pytest.mark.parametrize("text", [
    "Meeting at 10:30 on 2026-12-04; call 555-123-4567.",
    "Order 4111 1111 1111 1112 shipped",  # fails Luhn
    "Stripe test card 4242 4242 4242 4242 and 4111 1111 1111 1111",  # public test numbers
    "pin = board_pin", "password: Optional[str]",  # code naming a password, not one written down
    "def login(password: str) -> None:\n    password = getpass()\n",  # code, not a stored password
    "The tide table: 1234 5678 9012",
    "Routing: 123456789",  # not a valid ABA number
    "files.pythonhosted.org/packages/e8/ee/008a2837737991474c5754bb319",  # digits inside a hash
    "https://web.archive.org/web/20211016123456/http://example.com",  # a URL's timestamp
    "blog.miguelgrinberg.com/post/the-flask-mega-tutorial-part-i-hello-world",  # "sk-" inside a word
])
def test_ordinary_contents_are_not(text):
    assert personal_text(text) is None, text


def test_a_refusal_names_the_kind_never_the_value():
    why = personal("notes.md", f"my card {CARD}")
    assert why == "a card number" and "4539" not in why


def test_the_marker_defaults_to_the_user_and_is_scoped():
    assert asked_by() == "user"
    with asked_by_actor("neo"):
        assert asked_by() == "neo"
    assert asked_by() == "user"


def test_a_public_copy_leaves_out_personal_files(tmp_path):
    root, copy = tmp_path / "vault", tmp_path / "copy"
    for rel, text in (("Wisdom/tides.md", "high tide 6am"), ("Finance/budget.csv", "rent,1200"),
                      ("notes.md", f"card {CARD}"), ("Projects/plan.md", "ship it"), (".hidden", "x")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    left_out = public_copy(root, copy)
    assert sorted(left_out) == ["Finance/", "notes.md"]
    assert (copy / "Wisdom/tides.md").read_text() == "high tide 6am" and (copy / "Projects/plan.md").exists()
    assert not (copy / "Finance").exists() and not (copy / "notes.md").exists() and not (copy / ".hidden").exists()


def test_password_and_finance_apps_are_known_by_identifier_or_name():
    from aura.personal_data import personal_app

    assert personal_app("com.agilebits.onepassword7")  # no name given: the identifier is enough
    assert personal_app("com.example.x", "BankOfAmerica")
    assert not personal_app("com.apple.dt.Xcode", "Xcode")


def test_a_file_that_vanishes_is_left_out_not_a_failure(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    (root / "a.md").write_text("fine")
    (root / "gone.md").write_text("fine")
    from aura import personal_data
    real_open = personal_data.open_plain
    def flaky(path):
        if path.name == "gone.md":
            raise FileNotFoundError(path)
        return real_open(path)
    monkeypatch.setattr(personal_data, "open_plain", flaky)
    assert public_copy(root, tmp_path / "copy") == ["gone.md"]
    assert (tmp_path / "copy/a.md").exists()


# ── T6 (skills-in-containers-build.md, revision 2): the copy is an independent snapshot, and a link
# swapped in during the copy is never followed ────────────────────────────────────────────────────

SECRET = "outside the root: must never reach the snapshot"


def _tree(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "docs").mkdir(parents=True)
    outside.mkdir()
    (root / "docs" / "plan.md").write_text("ship it")
    (root / "a.md").write_text("fine")
    (outside / "secret.md").write_text(SECRET)
    return root, outside


def _all_text(folder):
    return "".join(p.read_text(errors="replace") for p in folder.rglob("*") if p.is_file())


def _swap_after_check(monkeypatch, name, swap):
    """Run `swap` once, right after the copy first looks at `name` (stat or lstat, whichever its
    check uses): the moment a process writing to the source could replace it."""
    import os as os_module

    done = []
    for attr in ("stat", "lstat"):
        real = getattr(os_module, attr)

        def checked(path, *args, _real=real, **kwargs):
            result = _real(path, *args, **kwargs)
            if not done and os_module.fsdecode(path).rsplit("/", 1)[-1] == name:
                done.append(True)
                swap()
            return result

        monkeypatch.setattr(os_module, attr, checked)
    return done


def test_a_file_swapped_for_a_link_after_its_check_is_left_out(tmp_path, monkeypatch):  # (a)
    import os as os_module

    root, outside = _tree(tmp_path)

    def swap():
        os_module.remove(root / "a.md")
        os_module.symlink(outside / "secret.md", root / "a.md")

    done = _swap_after_check(monkeypatch, "a.md", swap)
    left_out = public_copy(root, tmp_path / "copy")
    monkeypatch.undo()
    assert done
    assert SECRET not in _all_text(tmp_path / "copy")
    assert "a.md" in left_out and not (tmp_path / "copy" / "a.md").exists()
    assert (tmp_path / "copy" / "docs" / "plan.md").read_text() == "ship it"


def test_a_folder_swapped_for_a_link_after_its_listing_is_not_entered(tmp_path, monkeypatch):  # (b)
    import os as os_module

    root, outside = _tree(tmp_path)

    def swap():
        os_module.rename(root / "docs", tmp_path / "docs-moved")
        os_module.symlink(outside, root / "docs")

    # The last moment before the folder is opened: os.walk opens it by path with scandir after its own
    # islink check; a descriptor walk opens it right after its stat relative to the parent.
    done = []
    real_scandir, real_stat = os_module.scandir, os_module.stat

    def scandir(path=".", *args, **kwargs):
        if not done and isinstance(path, (str, bytes, os_module.PathLike)) and os_module.fsdecode(path).endswith("/docs"):
            done.append(True)
            swap()
        return real_scandir(path, *args, **kwargs)

    def stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if not done and kwargs.get("dir_fd") is not None and os_module.fsdecode(path) == "docs":
            done.append(True)
            swap()
        return result

    monkeypatch.setattr(os_module, "scandir", scandir)
    monkeypatch.setattr(os_module, "stat", stat)
    public_copy(root, tmp_path / "copy")
    monkeypatch.undo()
    assert done
    assert SECRET not in _all_text(tmp_path / "copy")
    assert not (tmp_path / "copy" / "docs" / "secret.md").exists()


def test_a_kept_file_is_its_own_copy_and_a_later_edit_leaves_it_unchanged(tmp_path):  # (c)
    root, _ = _tree(tmp_path)
    public_copy(root, tmp_path / "copy")
    kept = tmp_path / "copy" / "a.md"
    assert kept.stat().st_ino != (root / "a.md").stat().st_ino
    with open(root / "a.md", "r+") as source:  # in place: the same inode
        source.write("EDIT")
    assert kept.read_text() == "fine"


def test_a_file_that_already_has_another_name_is_left_out(tmp_path):  # (d)
    import os as os_module

    root, outside = _tree(tmp_path)
    os_module.link(root / "a.md", outside / "other-name.md")  # its bytes can change through that name
    left_out = public_copy(root, tmp_path / "copy")
    assert "a.md" in left_out and not (tmp_path / "copy" / "a.md").exists()
    assert (tmp_path / "copy" / "docs" / "plan.md").exists()


def test_an_edit_after_the_screen_never_reaches_the_snapshot(tmp_path, monkeypatch):  # (e)
    from aura import personal_data

    root, _ = _tree(tmp_path)
    real = personal_data.personal_file

    def screened_then_edited(path, rel, *args, **kwargs):
        why = real(path, rel, *args, **kwargs)
        if rel == "a.md":
            with open(root / "a.md", "r+") as source:  # in place, once the clean text has passed
                source.write(f"card {CARD}")
        return why

    monkeypatch.setattr(personal_data, "personal_file", screened_then_edited)
    public_copy(root, tmp_path / "copy")
    assert CARD not in _all_text(tmp_path / "copy")


def test_a_root_that_is_a_link_raises(tmp_path):  # (f)
    import os as os_module

    root, _ = _tree(tmp_path)
    os_module.symlink(root, tmp_path / "linked-root")
    with pytest.raises(OSError):
        public_copy(tmp_path / "linked-root", tmp_path / "copy")
    assert not (tmp_path / "copy" / "a.md").exists()


def test_when_cloning_fails_the_bytes_are_copied_from_the_open_file(tmp_path, monkeypatch):  # (g)
    from aura import personal_data

    root, _ = _tree(tmp_path)
    calls = []

    def refuse(*args):
        calls.append(args)
        return -1  # as on another volume or file system

    monkeypatch.setattr(personal_data, "_fclonefileat", lambda: refuse)
    left_out = public_copy(root, tmp_path / "copy")
    assert calls and left_out == []
    kept = tmp_path / "copy" / "a.md"
    assert kept.read_text() == "fine" and kept.stat().st_ino != (root / "a.md").stat().st_ino
    assert (tmp_path / "copy" / "docs" / "plan.md").read_text() == "ship it"


def test_the_sandbox_tools_copy_of_a_linked_vault_stops_before_the_run(tmp_path):  # caller: tools/sandbox.py
    import os as os_module

    from aura.audit import asked_by_actor
    from aura.tools.sandbox import vault_mount

    root, _ = _tree(tmp_path)
    os_module.symlink(root, tmp_path / "linked-vault")

    class Sandbox:
        vault_dir = tmp_path / "linked-vault"
        audit = None
        holds = SimpleNamespace(snapshot=lambda: EMPTY_HOLDS)

    ran = []
    with asked_by_actor("neo"), pytest.raises(OSError), vault_mount(Sandbox(), ["a.md"]):
        ran.append("the run started")
    assert ran == []


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="macOS file flags (uchg): Linux has no chflags, and no clone to carry them")
def test_a_locked_file_is_screened_and_the_snapshot_can_be_removed(tmp_path):  # review: clones keep uchg
    import os as os_module
    import shutil
    import stat as stat_module

    root, _ = _tree(tmp_path)
    (root / "locked-card.md").write_text(f"card {CARD}")
    (root / "locked-plain.md").write_text("plain")
    for name in ("locked-card.md", "locked-plain.md"):
        os_module.chflags(root / name, stat_module.UF_IMMUTABLE)
    try:
        left_out = public_copy(root, tmp_path / "copy")
        assert "locked-card.md" in left_out and not (tmp_path / "copy" / "locked-card.md").exists()
        assert (tmp_path / "copy" / "locked-plain.md").read_text() == "plain"
        shutil.rmtree(tmp_path / "copy")  # the run's temporary folder is removed afterwards
    finally:
        for name in ("locked-card.md", "locked-plain.md"):
            os_module.chflags(root / name, 0)


def test_a_short_write_never_leaves_a_truncated_copy(tmp_path, monkeypatch):  # review: os.write may write part
    import os as os_module

    from aura import personal_data

    root, _ = _tree(tmp_path)
    (root / "long.md").write_text("x" * 10_000 + "END")
    real_write = os_module.write
    monkeypatch.setattr(personal_data, "_fclonefileat", lambda: (lambda *args: -1))
    monkeypatch.setattr(os_module, "write", lambda fd, data: real_write(fd, bytes(data[:7])))  # a nearly full drive
    public_copy(root, tmp_path / "copy")
    monkeypatch.undo()
    assert (tmp_path / "copy" / "long.md").read_text() == "x" * 10_000 + "END"


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="macOS file flags (uchg): Linux has no chflags, and no clone to carry them")
def test_a_clone_keeps_its_flags_and_a_locked_file_is_copied_unlocked(tmp_path, monkeypatch):  # review rounds 2-3
    import os as os_module
    import stat as stat_module

    from aura import personal_data

    root, _ = _tree(tmp_path)
    (root / "hidden.md").write_text("plain")
    (root / "locked.md").write_text("plain")
    os_module.chflags(root / "hidden.md", stat_module.UF_HIDDEN)  # kept, as UF_COMPRESSED must be
    os_module.chflags(root / "locked.md", stat_module.UF_IMMUTABLE)
    real = personal_data._fclonefileat()
    cloned = []

    def clone(fd, target_dir, name, flags):
        cloned.append(name)
        return real(fd, target_dir, name, flags)

    monkeypatch.setattr(personal_data, "_fclonefileat", lambda: clone)
    try:
        public_copy(root, tmp_path / "copy")
        assert os_module.lstat(tmp_path / "copy" / "hidden.md").st_flags & stat_module.UF_HIDDEN
        assert b"locked.md" not in cloned  # a lock, user or system, is never carried into the snapshot
        assert not os_module.lstat(tmp_path / "copy" / "locked.md").st_flags
        assert (tmp_path / "copy" / "locked.md").read_text() == "plain"
    finally:
        os_module.chflags(root / "locked.md", 0)


def test_a_folder_that_cant_be_made_in_the_snapshot_is_left_out(tmp_path, monkeypatch):  # review: case collisions
    import os as os_module

    root, _ = _tree(tmp_path)
    real_mkdir = os_module.mkdir

    def collide(path, *args, **kwargs):
        if kwargs.get("dir_fd") is not None and os_module.fsdecode(path) == "docs":
            raise FileExistsError(path)  # as `Docs/` beside `docs/` on a case-insensitive volume
        return real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os_module, "mkdir", collide)
    left_out = public_copy(root, tmp_path / "copy")
    monkeypatch.undo()
    assert "docs/" in left_out and (tmp_path / "copy" / "a.md").read_text() == "fine"


def test_a_byte_copy_keeps_the_files_mode_and_time(tmp_path, monkeypatch):  # review round 3
    import os as os_module

    from aura import personal_data

    root, _ = _tree(tmp_path)
    os_module.chmod(root / "a.md", 0o750)
    os_module.utime(root / "a.md", ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    monkeypatch.setattr(personal_data, "_fclonefileat", lambda: (lambda *args: -1))
    public_copy(root, tmp_path / "copy")
    kept = os_module.stat(tmp_path / "copy" / "a.md")
    assert kept.st_mode & 0o777 == 0o750 and kept.st_mtime_ns == 1_600_000_000_000_000_000


def test_a_folder_past_the_depth_limit_is_left_out(tmp_path):  # review round 3: descriptors held per level
    from aura import personal_data

    root, _ = _tree(tmp_path)
    deep = root
    for level in range(personal_data.MAX_DEPTH + 2):
        deep = deep / f"d{level}"
    deep.mkdir(parents=True)
    (deep / "bottom.md").write_text("deep")
    left_out = public_copy(root, tmp_path / "copy")
    assert any(rel.endswith("/") and rel.count("/") == personal_data.MAX_DEPTH + 1 for rel in left_out)
    assert not list((tmp_path / "copy").rglob("bottom.md"))
    assert (tmp_path / "copy" / "a.md").read_text() == "fine"


def test_a_partial_copy_that_cant_be_removed_fails_closed(tmp_path, monkeypatch):  # review: never mounted
    import os as os_module

    from aura import personal_data

    root, _ = _tree(tmp_path)
    monkeypatch.setattr(personal_data, "_fclonefileat", lambda: (lambda *args: -1))
    monkeypatch.setattr(os_module, "write", lambda fd, data: (_ for _ in ()).throw(OSError(28, "No space left")))
    real_unlink = os_module.unlink
    monkeypatch.setattr(os_module, "unlink", lambda *a, **k: (_ for _ in ()).throw(PermissionError("can't remove")))
    with pytest.raises(OSError):
        public_copy(root, tmp_path / "copy")
    monkeypatch.undo()
    del real_unlink


def test_public_copy_files_refuses_paths_that_leave_its_folder(tmp_path):
    from aura.personal_data import public_copy_files
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.md").write_text("a")
    copied, left_out = public_copy_files(tmp_path / "src", ["/etc/hosts", "../a.md", ".hidden/a.md", "a.md"],
                                         tmp_path / "dst", 10, 100)
    assert copied == ["a.md"] and left_out == ["/etc/hosts", "../a.md", ".hidden/a.md"]
    assert sorted(p.name for p in (tmp_path / "dst").iterdir()) == ["a.md"]


def _within(seconds, call):
    """What `call` returned or raised, or "blocked": a read of a pipe nobody writes to never returns."""
    import threading
    box = []

    def run():
        try:
            box.append(call())
        except OSError as error:
            box.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    return box[0] if box else "blocked"


def test_a_pipe_swapped_in_for_a_file_is_unreadable_never_waited_on(tmp_path):  # Aura's HOLD on d3f9b72
    import os

    from aura.personal_data import personal_file, read_plain
    os.mkfifo(tmp_path / "note.md")
    assert _within(5, lambda: personal_file(tmp_path / "note.md", "note.md")) == "a file that couldn't be read"
    assert isinstance(_within(5, lambda: read_plain(tmp_path / "note.md")), OSError)
    (tmp_path / "plain.md").write_bytes(b"plain")
    (tmp_path / "link.md").symlink_to("plain.md")  # nor is a link swapped in read through to its target
    assert personal_file(tmp_path / "link.md", "link.md") == "a file that couldn't be read"
    assert read_plain(tmp_path / "plain.md") == b"plain"
