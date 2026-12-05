"""Personal data Neo is always refused (the user, 2026-12-04): "Make any bank statements / passwords /
keychains / personal data refused by default no matter what belief Neo is in." Names and contents."""

from pathlib import Path

import pytest

from aura.audit import asked_by, asked_by_actor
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
    real_open = Path.open
    def flaky(self, *args, **kwargs):
        if self.name == "gone.md":
            raise FileNotFoundError(self)
        return real_open(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", flaky)
    assert public_copy(root, tmp_path / "copy") == ["gone.md"]
    assert (tmp_path / "copy/a.md").exists()
