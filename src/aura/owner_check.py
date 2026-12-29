"""The owner check off the Mac: a challenge and its answer (the Windows design, section 7).

On the Mac the owner command asks macOS to authenticate the owner. In a WSL2 distro there is nothing
to ask, so the owner proves it is them with a key that Windows Hello protects, which the Windows app
holds. Both ends are a terminal and a person: nothing here is a route, and the app tells the server
nothing.

- The app makes the key and shows its public half as one line, `aura-owner-key-1.<modulus>`. The
  owner pastes that into `python -m aura.holds enrol`, which keeps it in the data folder. The first
  key has to answer a challenge itself. A second one replaces it only with an answer from the
  first, or it is refused and audited. With no key enrolled every action is refused.
- For each action the command prints a challenge, one line: the action, the case, a nonce, when it
  runs out, and the fingerprint of the key that must answer. The owner pastes it into the app's
  Owner check, which shows what it is for before Windows Hello asks, and pastes the app's answer
  back. A challenge is good for one answer, in the run of the command that made it, for a few
  minutes.

The key is RSA, because that is what Windows Hello's key store makes, and the answer is a
PKCS #1 v1.5 signature over the SHA-256 of the challenge line. Checking one needs no secret, so it
is done here with Python's own integers: the whole expected block is built and compared, and
nothing of the signature is parsed.
"""

from __future__ import annotations

import base64
import binascii
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

FILE = "owner-key.json"
KEY_PREFIX = "aura-owner-key-1"
CHALLENGE_PREFIX = "aura-owner-1"
SECONDS = 300  # how long a challenge may be answered
EXPONENT = 65537  # the only public exponent taken: Windows Hello's
MIN_BITS, MAX_BITS = 2048, 4096
MAX_FILE = 4096

# What a challenge may be for, and what each is about: a case's id for a release, the whole digest of
# the key for the key's own two, and nothing for the rest. The first four are the owner command's.
ACTIONS = ("flag", "release", "trust-records", "list", "enrol", "replace")
SUBJECTS = {"flag": r"-", "release": r"[0-9a-f]{32}", "trust-records": r"-", "list": r"-", "enrol": r"[0-9a-f]{64}", "replace": r"[0-9a-f]{64}"}
_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")  # DigestInfo for SHA-256 (RFC 8017, 9.2)


class OwnerCheckError(Exception):
    """The check can't be made, in words for the owner at the terminal."""


def _unpadded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _bytes(text: str) -> bytes | None:
    """What unpadded URL-safe base64 holds, or None for anything else."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", text) or len(text) % 4 == 1:
        return None
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        return None
    return data if _unpadded(data) == text else None  # one spelling for one value


@dataclass(frozen=True)
class OwnerKey:
    """The public half of the owner's key: an RSA modulus, with the one exponent taken."""

    modulus: int

    @property
    def size(self) -> int:
        return (self.modulus.bit_length() + 7) // 8

    @property
    def line(self) -> str:
        return f"{KEY_PREFIX}.{_unpadded(self.modulus.to_bytes(self.size, 'big'))}"

    @property
    def digest(self) -> str:
        """The whole SHA-256 of the modulus: what a challenge about this key names."""
        return hashlib.sha256(self.modulus.to_bytes(self.size, "big")).hexdigest()

    @property
    def fingerprint(self) -> str:
        """The digest's first 16 digits: the short name both ends show."""
        return self.digest[:16]

    @classmethod
    def read(cls, line: str) -> OwnerKey:
        """The key a line from the app names. Raises OwnerCheckError for anything else."""
        prefix, _, body = line.strip().partition(".")
        raw = _bytes(body) if prefix == KEY_PREFIX else None
        if raw is None or raw[:1] == b"\x00":
            raise OwnerCheckError("That isn't a key from the app's Owner check. It is one line that starts with "
                                  f"{KEY_PREFIX}.")  # fmt: skip
        modulus = int.from_bytes(raw, "big")
        if not MIN_BITS <= modulus.bit_length() <= MAX_BITS or modulus % 2 == 0:
            raise OwnerCheckError("That key isn't one Aura takes: it has to be an RSA key of 2,048 to 4,096 bits.")
        return cls(modulus)

    def signed(self, message: bytes, answer: str) -> bool:
        """Whether `answer` is this key's signature over `message`."""
        signature = _bytes(answer.strip())
        if signature is None or len(signature) != self.size:
            return False
        value = int.from_bytes(signature, "big")
        if value >= self.modulus:
            return False
        digest = _SHA256_INFO + hashlib.sha256(message).digest()
        expected = b"\x00\x01" + b"\xff" * (self.size - len(digest) - 3) + b"\x00" + digest
        return hmac.compare_digest(pow(value, EXPONENT, self.modulus).to_bytes(self.size, "big"), expected)


@dataclass
class Challenge:
    """One question for the owner's key. It can be answered once."""

    action: str
    subject: str
    signer: OwnerKey
    clock: Callable[[], float] = time.time
    nonce: str = field(default_factory=lambda: _unpadded(secrets.token_bytes(16)))
    expires: int = 0
    spent: bool = False

    def __post_init__(self) -> None:
        if self.action not in ACTIONS or not re.fullmatch(SUBJECTS[self.action], self.subject):
            raise ValueError("not something the owner is asked about")
        self.expires = self.expires or int(self.clock()) + SECONDS

    @property
    def line(self) -> str:
        return f"{CHALLENGE_PREFIX}.{self.action}.{self.subject}.{self.nonce}.{self.expires}.{self.signer.fingerprint}"

    def answered(self, answer: str) -> bool:
        """Whether `answer` is the signer's, in time. Asked once: after that it is never true."""
        if self.spent:
            return False
        self.spent = True
        return self.clock() <= self.expires and self.signer.signed(self.line.encode("ascii"), answer)


def enrolled(data_dir: Path) -> OwnerKey | None:
    """The enrolled key, or None where none ever was. A file that is there and can't be read is an
    error, never "none": a damaged record must not open the way to a first enrolment."""
    path = data_dir / FILE
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise OwnerCheckError("The enrolled owner key can't be read.") from e
    try:
        with os.fdopen(fd, "rb") as handle:
            found = os.fstat(handle.fileno())
            if not stat.S_ISREG(found.st_mode) or found.st_uid != os.getuid() or found.st_mode & 0o022 or found.st_size > MAX_FILE:
                raise OwnerCheckError("The enrolled owner key isn't a file of yours that only you can change.")
            record = json.loads(handle.read(MAX_FILE + 1))
        if not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("key"), str):
            raise ValueError("not a record of a key")
        try:
            return OwnerKey.read(record["key"])
        except OwnerCheckError as e:  # its words are for a line the owner pasted, not for this file
            raise ValueError("not a key") from e
    except (OSError, ValueError, RecursionError) as e:
        raise OwnerCheckError("The enrolled owner key can't be read.") from e


def _keep(data_dir: Path, key: OwnerKey) -> None:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)  # if this is what first makes it: the owner's alone
    payload = json.dumps({"version": 1, "key": key.line, "enrolled": time.time_ns()}).encode()
    fd, name = tempfile.mkstemp(dir=data_dir, prefix=".owner-key-")
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, data_dir / FILE)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    folder = os.open(data_dir, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


Say = Callable[[str], None]
Ask = Callable[[str], str]


def _put(challenge: Challenge, what: str, say: Say, ask: Ask | None) -> bool:
    say(f"{what} In the Windows app, open Owner check and paste this line:")
    say("")
    say(challenge.line)
    say("")
    say(f"It is good for {SECONDS // 60} minutes and for one answer.")
    try:
        answer = (ask or input)("Paste the app's answer here: ")  # input is looked up now: the terminal's own
    except (EOFError, KeyboardInterrupt):
        return False
    return challenge.answered(answer)


def confirm(data_dir: Path, action: str, subject: str = "-", say: Say = print, ask: Ask | None = None,
            clock: Callable[[], float] = time.time) -> bool:  # fmt: skip
    """Ask the owner's key about one action of the owner command. False, with the reason said, where
    no key is enrolled, the enrolled one can't be read, or the answer isn't that key's in time."""
    try:
        key = enrolled(data_dir)
    except OwnerCheckError as e:
        say(str(e))
        return False
    if key is None:
        say("No owner key is enrolled here, so nothing can be confirmed. In the Windows app, open Owner check and set "
            "up the key, then run: python -m aura.holds enrol")  # fmt: skip
        return False
    if not _put(Challenge(action, subject, key, clock), "To confirm it is you.", say, ask):
        say("That answer isn't the enrolled key's for this challenge, or it came too late. Nothing was changed.")
        return False
    return True


def enrol(data_dir: Path, say: Say = print, ask: Ask | None = None, clock: Callable[[], float] = time.time,
          record: Callable[..., None] = lambda event, **fields: None) -> bool:  # fmt: skip
    """Enrol the owner's key from the line the app shows, or replace the enrolled one. `record` is
    the audit log's: an enrolment, a replacement and a refused replacement are each written there,
    by fingerprint only."""
    try:
        old = enrolled(data_dir)
    except OwnerCheckError as e:
        say(f"{e} Nothing can be enrolled over it.")
        return False
    if old is not None:
        say(f"A key is enrolled already: {old.fingerprint}. Replacing it needs an answer from that key.")
    try:
        new = OwnerKey.read((ask or input)("Paste the key line from the app's Owner check: "))
    except OwnerCheckError as e:
        say(str(e))
        return False
    except (EOFError, KeyboardInterrupt):
        return False
    if old is not None:
        if new == old:
            say("That is the key already enrolled.")
            return True
        if not _put(Challenge("replace", new.digest, old, clock), f"First the enrolled key ({old.fingerprint}) says yes.", say, ask):
            record("owner_key_replace_refused", enrolled=old.fingerprint, offered=new.fingerprint, by="user")
            say("That answer isn't the enrolled key's. The key was not replaced, and the attempt is in the audit log.")
            return False
    # The key being enrolled answers too: a line pasted wrong would otherwise lock the owner out.
    if not _put(Challenge("enrol", new.digest, new, clock), f"Now the new key ({new.fingerprint}) shows it is the app's.", say, ask):
        say("That answer isn't the new key's. Nothing was enrolled.")
        return False
    # The questions above took minutes, and another run of this command may have enrolled a key in
    # them. The answers were about the key read at the start, so with the folder held, read again:
    # if it isn't that key any more, nothing is written.
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = os.open(data_dir, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        try:
            unchanged = enrolled(data_dir) == old
        except OwnerCheckError:
            unchanged = False
        if not unchanged:
            say("The enrolled key changed while this was asked. Nothing was enrolled: run the command again.")
            return False
        try:
            _keep(data_dir, new)  # inside: it can fail after the file is in place
            if old is None:
                record("owner_key_enrolled", key=new.fingerprint, by="user")
            else:
                record("owner_key_replaced", key=new.fingerprint, was=old.fingerprint, by="user")
        except BaseException:
            # No key is enrolled, and none replaced, without its line in the audit log: put back what was.
            if old is None:
                (data_dir / FILE).unlink(missing_ok=True)
            else:
                _keep(data_dir, old)
            raise
    finally:
        os.close(folder)  # which lets the folder go
    say(f"Enrolled {new.fingerprint}. The app shows the same fingerprint beside its key.")
    return True
