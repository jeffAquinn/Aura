"""Personal data Neo is always refused, at every Belief level, The ONE included (the user, 2026-12-04).

Bank statements, passwords, keychains and personal records stay the user's. Two tests, either enough:

- the path: a file or folder name that says what it holds (a bank statement, a tax return, a
  passport scan), a folder kept private by name (Private/, Personal/, Finance/, Medical/), or a
  file type that holds keys or banking data (.kdbx, .keychain-db, .p12, .pem, .ofx);
- the text: a card number that passes the Luhn check, an IBAN that passes mod-97, a US Social
  Security number, a routing or account number, a private key, a password line, or a credential
  in a known shape (masking.PATTERNS).

Applied only to what Neo asks for (`audit.asked_by() == "neo"`): his chat turns and the cards he answers
through the Aura app. The user's own turns read everything, as before. A refusal names the reason,
never the data. Pure functions, apart from `public_copy`.
"""

from __future__ import annotations

import ctypes
import errno
import os
import re
import stat
import unicodedata
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from aura.audit import asked_by
from aura.corrections import _fold
from aura.masking import PATTERNS as CREDENTIAL_SHAPES
from aura.private_places import is_moment

REFUSAL = ("That is personal data ({why}), which stays the user's at every Belief level, The ONE included. "
           "Neo can't see it or change it through Aura.")

# Whole words in any part of a path (letters and digits split on everything else).
WORDS = frozenset({
    "bank", "banks", "banking", "password", "passwords", "passcode", "passcodes",
    "passwd", "credential", "credentials", "ssn", "passport", "passports", "tax", "taxes", "1099", "w2",
    "payslip", "payslips", "paystub", "paystubs", "payroll", "medical", "iban", "brokerage", "401k",
    "mortgage", "keychain", "keychains",
})
PHRASES = (("social", "security"), ("credit", "card"), ("debit", "card"), ("account", "number"),
           ("account", "numbers"), ("pay", "stub"), ("health", "record"), ("health", "records"),
           ("birth", "certificate"), ("driver", "license"), ("drivers", "license"), ("driver", "licence"),
           ("drivers", "licence"), ("w", "2"), ("tax", "return"), ("routing", "number"), ("401", "k"))
# "statement" alone names many documents (a problem statement): only a statement kept as a document
# or a scan counts, as a bank exports one.
STATEMENT = frozenset({"statement", "statements"})
STATEMENT_FILES = (".pdf", ".csv", ".xls", ".xlsx", ".numbers", ".png", ".jpg", ".jpeg", ".heic", ".tiff")
# Names say little inside code: reset_password.py is code, not a password. A code file is judged by
# its text alone.
# Source code only: data files (.json, .yaml, .sql, .html ...) are judged by their names too.
CODE = (".py", ".swift", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".c", ".h", ".m",
        ".mm", ".cpp", ".hpp", ".rb", ".php", ".sh", ".zsh", ".css")
# Vault folders that are the user's own record, wherever the rest of a path goes.
ROOTS = {"chats": "the user's archived conversations"}
FOLDERS = frozenset({"private", "personal", "finance", "finances", "financial", "medical", "health"})
SUFFIXES = (".kdbx", ".kdb", ".keychain", ".keychain-db", ".p12", ".pfx", ".pem", ".ofx", ".qfx",
            ".qif", ".1pif", ".opvault", ".agilekeychain")

TEST_CARDS = frozenset({"4111111111111111", "4242424242424242", "4000056655665556", "5555555555554444",
                        "5105105105105100", "378282246310005", "371449635398431", "6011111111111117"})  # public test numbers
PASSWORD_FIELD = re.compile(r"(?i)[\"'](?:password|passcode|passwd|pwd|pin)[\"']\s*:\s*[\"']([^\"'\s]{4,})[\"']")  # JSON, YAML
CARD = re.compile(r"(?<![\w/.\-])(?:\d[ -]?){12,18}\d(?![\w/.\-])")  # on its own, not inside a hash or URL
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
ROUTING = re.compile(r"(?i)\b(?:routing|aba)(?:\s*(?:number|no\.?|#))?\s*[:#]?\s*(\d{9})\b")
ACCOUNT = re.compile(r"(?i)\baccount\s*(?:number|no\.?|#)\s*[:#]?\s*[\dX*][\dX* -]{4,20}\d")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
# A password written down: "password: hunter2" or password = "hunter2". Never code that names one
# (password: str, pin = board_pin): unquoted, the value needs a digit or a symbol.
PASSWORD_LINE = re.compile(
    r"(?im)^\s*[-*•]?\s*(?:password|passcode|passwd|pwd|pin)\s*"
    r"(?:[:=]\s*[\"']([^\s\"']{4,})[\"']\s*,?|:\s*(?=\S*[\d\W])(?![\w.]*[(\[{])([^\s\"'()\[\]{}]{4,}))\s*$")


# Apps, matched on their name's and identifier's words with WORDS and FOLDERS: brands whose name
# doesn't say what they hold (Neo's computer use, developer/computer.py).
APP_BRANDS = frozenset({
    "wallet", "passbook", "quicken", "turbotax", "taxact", "ynab", "youneedabudget", "banktivity", "moneydance",
    "moneymoney", "paypal", "venmo", "robinhood", "schwab", "fidelity", "vanguard", "etrade", "coinbase",
    "creditkarma", "onepassword", "1password", "lastpass", "dashlane", "enpass", "bitwarden", "authy",
    "authenticator",
})


def personal_app(bundle_id: str, name: str = "") -> bool:
    """Whether an app holds money, passwords or keys, by the words of its identifier and name."""
    words = set(_tokens(bundle_id)) | set(_tokens(name))
    return bool(words & (WORDS | FOLDERS | APP_BRANDS))


def _tokens(part: str) -> list[str]:
    """The words of a name: split on separators, case changes and digits (BankStatement2024 is three)."""
    text = unicodedata.normalize("NFC", part)
    return [_fold(w) for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+|[^\W\d_]+", text)]


def personal_path(path: str, is_dir: bool = False) -> str | None:
    """Why the path looks personal, or None. Matched on names, never on the file's content."""
    parts = [p for p in str(path).replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts:
        return None
    if is_moment("/".join(parts)):
        return "private Moments"
    if _fold(parts[0]) in ROOTS and (len(parts) > 1 or is_dir):
        return ROOTS[_fold(parts[0])]
    if is_dir:
        parts.append("")  # the last name is a folder's
    name = _fold(parts[-1])
    if name and name.endswith(SUFFIXES):
        return "a key or banking file"
    for part in parts[:-1]:  # a private folder holds everything in it, code included (security review)
        if " ".join(_tokens(part)) in FOLDERS:
            return f"the folder '{part}'"
    if name.endswith(CODE):
        return None  # a source file's name says little: judged by its text
    for part in parts:
        tokens = _tokens(part)
        if (WORDS.intersection(tokens) or any(pair in pairwise(tokens) for pair in PHRASES)
                or (STATEMENT.intersection(tokens) and name.endswith(STATEMENT_FILES))):
            return f"the name '{part}'"
    return None


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _iban(value: str) -> bool:
    compact = value.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    moved = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def _aba(digits: str) -> bool:
    d = [int(c) for c in digits]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + d[2] + d[5] + d[8]) % 10 == 0


def personal_text(text: str) -> str | None:
    """Why the text holds personal data, or None. Names the kind, never the value."""
    for match in CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if digits[0] in "23456" and digits not in TEST_CARDS and len(set(digits)) > 1 and _luhn(digits):
            return "a card number"
    if any(_iban(m.group()) for m in IBAN.finditer(text)):
        return "a bank account number (IBAN)"
    if SSN.search(text):
        return "a Social Security number"
    if any(_aba(m.group(1)) for m in ROUTING.finditer(text)) or ACCOUNT.search(text):
        return "a bank routing or account number"
    if PRIVATE_KEY.search(text):
        return "a private key"
    if PASSWORD_LINE.search(text) or PASSWORD_FIELD.search(text):
        return "a password"
    if any(m.start() == 0 or not text[m.start() - 1].isalnum()  # a whole token: not "flask-mega-tutorial"
           for shape in CREDENTIAL_SHAPES for m in shape.finditer(text)):
        return "a credential"
    return None


def personal(path: str, text: str | None = None, is_dir: bool = False) -> str | None:
    """Why this file (or folder) is personal, by its path or its text, or None."""
    return personal_path(path, is_dir) or (personal_text(text) if text else None)


def refusal(why: str) -> str:
    return REFUSAL.format(why=why)


def for_neo() -> bool:
    return asked_by() == "neo"


def hidden_from_neo(rel: str, text: str | None = None, is_dir: bool = False) -> str | None:
    """Why Neo isn't shown this file, or None: always None when the user asked."""
    return personal(rel, text, is_dir) if for_neo() else None


def open_plain(path: Path) -> BinaryIO:
    """Open a file to read, never waiting on it: what a walk saw as a plain file may be a pipe by the
    time it is read, and opening a pipe by name blocks until someone writes to it (Aura's HOLD on
    d3f9b72). Anything but a plain file, a link included, raises OSError."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not a plain file", str(path))
    return os.fdopen(fd, "rb")


def read_plain(path: Path) -> bytes:
    """The whole of a plain file, through open_plain."""
    with open_plain(path) as handle:
        return handle.read()


def personal_file(path: Path, rel: str, max_bytes: int = 2_000_000) -> str | None:
    """Why the file at `path` (vault-relative `rel`) is personal, by its name or its first
    `max_bytes` of text, or None. A file that can't be read counts as personal: it is left out."""
    try:
        with open_plain(path) as handle:
            head = handle.read(8192)
            text = None if b"\x00" in head else (head + handle.read(max_bytes - 8192)).decode("utf-8", errors="replace")
    except OSError:
        return "a file that couldn't be read"
    return personal(rel, text)


def _fclonefileat() -> Callable[[int, int, bytes, int], int] | None:
    """macOS's fclonefileat(2), or None where there is none (another system)."""
    global _CLONE
    if _CLONE is None:
        try:
            call = ctypes.CDLL(None, use_errno=True).fclonefileat
            call.argtypes, call.restype = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32], ctypes.c_int
            _CLONE = call
        except (AttributeError, OSError):
            _CLONE = False
    return _CLONE or None


_CLONE: Callable[[int, int, bytes, int], int] | bool | None = None
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_CHUNK = 1 << 20
_LOCKS = stat.UF_IMMUTABLE | stat.UF_APPEND | stat.SF_IMMUTABLE | stat.SF_APPEND
MAX_DEPTH = 64  # folders deeper are left out: the walk holds two descriptors for each level it is in


def _snapshot_file(source_dir: int, target_dir: int, name: str, linked_ok: bool = False) -> bool:
    """Copy the file `name` from one open folder to another, from a descriptor and never by its name
    twice: an APFS clone where it can be made, else its bytes. False when it isn't copied: not a plain
    file any more (a link or something else swapped in), a file with other names, or gone. A partial
    copy that can't be removed raises: nothing unscreened is ever left to be mounted."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source_dir)
    except OSError:
        return False
    try:
        try:
            held = os.fstat(fd)
        except OSError:
            return False
        # Other names: its bytes could change through them. `linked_ok` (sandbox_inputs, the user's own run): the
        # copy is its own file and is hashed after it is made, and Drive links a changed file while it uploads.
        if not stat.S_ISREG(held.st_mode) or (held.st_nlink > 1 and not linked_ok):
            return False
        clone = _fclonefileat()
        # A clone keeps the source's flags, UF_COMPRESSED included, so a locked file (user or system lock)
        # is copied as bytes instead: a locked copy couldn't be removed if it is personal, nor its run's
        # folder after the run (code review, 2026-12-13). Linux has neither: no clone, and no flags in a
        # file's stat (none, then, that a clone could carry over).
        if clone is not None and not getattr(held, "st_flags", 0) & _LOCKS and clone(fd, target_dir, os.fsencode(name), 0) == 0:
            return True  # its own inode; shares no bytes with the source once either changes
        return _copy_bytes(fd, held, target_dir, name)
    finally:
        os.close(fd)


def _copy_bytes(fd: int, held: os.stat_result, target_dir: int, name: str) -> bool:
    """The fallback: the bytes of the open file `fd`, written whole into a new file `name`, with the
    source's mode and times (as shutil.copy2 kept them) and no flags."""
    try:
        out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=target_dir)
    except OSError:
        return False
    try:
        try:
            while chunk := os.read(fd, _CHUNK):
                view = memoryview(chunk)
                while view:  # a nearly full drive writes part of a chunk: the rest, or a failure
                    written = os.write(out, view)
                    if written <= 0:
                        raise OSError("nothing written")
                    view = view[written:]
            os.fchmod(out, stat.S_IMODE(held.st_mode))
            os.utime(out, ns=(held.st_atime_ns, held.st_mtime_ns))
        finally:
            os.close(out)  # a write error reported only at close counts too
    except OSError:
        os.unlink(name, dir_fd=target_dir)  # a partial copy that can't be removed raises, never mounted
        return False
    return True


def _copy_folder(source_dir: int, target_dir: int, rel_dir: PurePosixPath, target: Path,
                 skip_dirs: frozenset[str] | set[str], max_bytes: int, left_out: list[str]) -> None:
    for name in sorted(os.listdir(source_dir)):
        if name.startswith("."):
            continue
        rel = (rel_dir / name).as_posix()
        try:
            found = os.stat(name, dir_fd=source_dir, follow_symlinks=False)
        except OSError:  # removed meanwhile
            continue
        if stat.S_ISDIR(found.st_mode):
            if name in skip_dirs:
                continue
            if personal_path(rel, is_dir=True) or len(rel_dir.parts) >= MAX_DEPTH:
                left_out.append(rel + "/")
                continue
            try:
                inner = os.open(name, _DIR, dir_fd=source_dir)  # a link swapped in since is never followed
            except OSError:
                continue
            try:
                try:
                    os.mkdir(name, 0o755, dir_fd=target_dir)
                    inner_target = os.open(name, _DIR, dir_fd=target_dir)
                except OSError:  # a name the snapshot already holds (another case of it): left out
                    left_out.append(rel + "/")
                    continue
                try:
                    _copy_folder(inner, inner_target, rel_dir / name, target / name, skip_dirs, max_bytes, left_out)
                finally:
                    os.close(inner_target)
            finally:
                os.close(inner)
        elif stat.S_ISREG(found.st_mode):
            if not _snapshot_file(source_dir, target_dir, name):
                left_out.append(rel)  # swapped, linked elsewhere or removed meanwhile: never a failed run
            elif personal_file(target / name, rel, max_bytes):  # the snapshot's own bytes are what is screened
                os.unlink(name, dir_fd=target_dir)
                left_out.append(rel)
        # links and anything else are never copied


def public_copy_files(root: Path, rels: list[str], destination: Path, max_files: int, max_total: int,
                      max_bytes: int = 2_000_000) -> tuple[list[str], list[str]]:
    """Copy the named files of `root` into `destination` at the same relative paths, the way
    public_copy does: each folder opened without following a link, each file opened once and cloned or
    copied from that descriptor (no link, no file with other names), and the copy's own bytes screened,
    so what is screened is what is mounted. Hidden names are never copied. Stops adding files at
    `max_files` or `max_total` bytes, counted from what was written. Returns (copied, left out).

    For Trinity's current files (2026-12-15): a few changed files, not a tree."""
    copied: list[str] = []
    left_out: list[str] = []
    total = 0
    source = os.open(root, _DIR)
    try:
        destination.mkdir(parents=True, exist_ok=True)
        target = os.open(destination, _DIR)
        try:
            for rel in rels:
                path = PurePosixPath(rel)
                parts = path.parts
                if (len(copied) >= max_files or not parts or path.is_absolute()  # dir_fd ignores an absolute path
                        or any(part.startswith(".") or part == ".." for part in parts)
                        or len(parts) > MAX_DEPTH or personal_path(rel)):
                    left_out.append(rel)
                    continue
                opened: list[int] = []
                try:
                    src, dst, skip = source, target, False
                    for index, part in enumerate(parts[:-1]):
                        if personal_path("/".join(parts[: index + 1]), is_dir=True):
                            skip = True
                            break
                        try:
                            src = os.open(part, _DIR, dir_fd=src)  # a link swapped in since is never followed
                        except OSError:
                            skip = True
                            break
                        opened.append(src)
                        try:
                            os.mkdir(part, 0o755, dir_fd=dst)
                        except FileExistsError:
                            pass
                        dst = os.open(part, _DIR, dir_fd=dst)
                        opened.append(dst)
                    name = parts[-1]
                    if not skip:  # its size before a byte is written: a huge file is never copied to be deleted
                        try:
                            ahead = os.stat(name, dir_fd=src, follow_symlinks=False).st_size
                        except OSError:
                            ahead = None
                        skip = ahead is None or total + ahead > max_total
                    # A copy that can't be removed raises out of here (_snapshot_file, or the unlink below):
                    # the caller then mounts nothing, as public_copy fails whole (code review, 2026-12-15).
                    if skip or not _snapshot_file(src, dst, name):
                        left_out.append(rel)
                        continue
                    size = os.stat(name, dir_fd=dst, follow_symlinks=False).st_size
                    if total + size > max_total or personal_file(destination / rel, rel, max_bytes):
                        os.unlink(name, dir_fd=dst)  # the copy's own bytes: over the limit, or personal
                        left_out.append(rel)
                        continue
                    total += size
                    copied.append(rel)
                finally:
                    for fd in reversed(opened):
                        os.close(fd)
        finally:
            os.close(target)
    finally:
        os.close(source)
    return copied, left_out


def public_copy(root: Path, destination: Path, skip_dirs: frozenset[str] | set[str] = frozenset(),
                max_bytes: int = 2_000_000) -> list[str]:
    """Copy `root` into `destination` without its personal files, for a sandbox Neo started or a
    crew skill. Returns the relative paths left out. Links and hidden files are never copied; a file
    over `max_bytes` is checked by name and its first `max_bytes`.

    The snapshot is independent of the source (T6, Aura 2026-12-13): the tree is walked through folder
    descriptors opened without following links, each file is opened once and cloned or copied from that
    descriptor, and the screen reads the snapshot's copy, so what was screened is what is mounted.
    A root that can't be opened as a folder without following a link raises (OSError) before anything is
    copied; a missing root copies nothing, as before."""
    try:
        source = os.open(root, _DIR)
    except FileNotFoundError:
        return []
    left_out: list[str] = []
    try:
        destination.mkdir(parents=True, exist_ok=True)
        target = os.open(destination, _DIR)
        try:
            _copy_folder(source, target, PurePosixPath(), destination, skip_dirs, max_bytes, left_out)
        finally:
            os.close(target)
    finally:
        os.close(source)
    return left_out
