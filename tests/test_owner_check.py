"""The owner check off the Mac: a challenge and its answer (the Windows design, section 7).

Off the Mac the owner command (aura.holds) has no operating system to ask who is at the terminal, so
the owner's key answers: one that Windows Hello protects, held by the Windows app. The checking side
is here, tested with software keys. The two keys below are test vectors made for this file: they
protect nothing and are enrolled nowhere. The Hello side is proved on the PC."""

import base64
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from aura import holds, owner_check
from aura.audit import acting_as, asked_by_actor
from aura.owner_check import Challenge, OwnerCheckError, OwnerKey

ROOT = Path(__file__).resolve().parents[1]
RECORDED = json.loads((ROOT / "contract/owner/v1.json").read_text())

N1 = int(
    "ea6c1be8a2238df5ba9057df3e29843bd1286c6e29efc537c5af8f5dd8826b7b6106eff3c8d556d051867854ae5773f3"
    "35be4788ff98725a51ce2944dec226a7cf599453a32d592380bdee93e67c16a741264faf588b5a550f854b9db14018a7"
    "afaf9acc629b1ac836cae3ed89144d238873bb363302ded6ba09c7f77870c8a8a3fe415dc6842369f1e87b202dfa2621"
    "0b8d44d964fd785607100afdef5e393a42475d0918bf6297b5cf5eb56fc0cfb4a332b8623ac3efc5324777fc432b4cf4"
    "922f18e6dc922d8cee574cfa8c9e65a4226a716f0c8f48e15fc37271241df00193d654671082b6a30f02ba170ff4209c"
    "3afdf0abbf6c3b2dde04e879b605ac41",
    16,
)
D1 = int(
    "37c97505d26a242b35940ab95f9d7930d4086aef778eee2fe4dd70009d19027398e651fdc1ce556bdb6ee51d7fe4e37c"
    "de4e134f8cc60e76a48fab9e0e6605557ba09d8e1edfd89dfc92169fff6289f0912e4919d938468dc6150a66f36ae5c3"
    "2829e1eca04db99caa7f73a9106d72a31162bb4b7d6dc232b710c35407074e14f14d7bb415400e9a812714efe2b1ac07"
    "0707082e7f195c8e6ae7fb55142487f9cfe0483159bf38c4c74ec094287cf66ca04bb3fc7dad1afcb88066eb9bec9350"
    "4d015de70c26f11e453548379d33f4ddecfceaa7e11ed083fb3e096a1ebbecf18d9f8d43c2ae97f1fc51862fbdaddeeb"
    "d76e33ae61bcd03bfa037817827bad4d",
    16,
)
N2 = int(
    "b46b2f2b38ee5eb3409464886f830ef53e9eb2a69a559eb20f6d130429b27ade2d544f321281e5d2aa52a4cdbb0ac19d"
    "186af68c2c80d99105ad822e4a9b95cf7ee445822df9e05106b4c15faa9b427382973ae72040ef9dbcb818850233af8e"
    "1931de9ed3c93820c2719a8079f042b30c63c33dce61275b95171f4ad27fe5f6275a3aef61ea0e5f10a507e449b013cd"
    "2505453f2868a96011b22ce92f05fdf5b7fc5fd669737d15245fbaec683197a87aad5dade34e02a972cbd3bbf9e7308a"
    "806ce3c2ebc29d8fdee59e09f4ccea973c30ad9b3e96426175d1087679f0f6ca1651253c82eebb4a1e3addfa2c970e68"
    "3af98b9ef8fbc8a1895fbaaed8c52ed7",
    16,
)
D2 = int(
    "1c26c55b672cba9619b38de444121d196345fbf6470aa9127b99b767e4e1b68e4860696314c4340a250d742dadcbc5de"
    "2f5b315139f878fa49fa82df9a40a0a599d5208b69851ddd46c09993c5d9280b420b3ae3a982b860d27b9f47d1ca22d0"
    "7759f2b4b1b32a10e2863b67649f7aa8d97c0f90eb4cf9892ec046dfb3ecc502d9fdce52eaa3c90e5e15aaab8783c4cb"
    "e2b7fe823f5a39e823eea3231a0f276c0632949ed8ef72ae924626350d9507527def37c4c902ce722961b075f32152ed"
    "1614eedd77fac08a350b95c11417546caf9d865e68226941fd478958c5dc61d9ea63ffaca6759905b7d6b9897ce2b5f9"
    "0a32808dbdacc779a86348c3f891e751",
    16,
)
KEY, OTHER = OwnerKey(N1), OwnerKey(N2)


def sign(message: str | bytes, n: int = N1, d: int = D1) -> str:
    """What the app's key would answer: PKCS #1 v1.5 over SHA-256, as unpadded URL-safe base64."""
    message = message.encode("ascii") if isinstance(message, str) else message
    size = (n.bit_length() + 7) // 8
    digest = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest()
    block = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return base64.urlsafe_b64encode(pow(int.from_bytes(block, "big"), d, n).to_bytes(size, "big")).decode().rstrip("=")


class Terminal:
    """The owner's terminal: what the command said, and what the owner pastes back. An answer may
    be a function of what was said so far, as the app's answer is of the challenge."""

    def __init__(self, *answers):
        self.said: list[str] = []
        self.answers = list(answers)

    def say(self, line: str) -> None:
        self.said.append(line)

    def ask(self, prompt: str) -> str:
        self.said.append(prompt)
        answer = self.answers.pop(0)
        return answer(self) if callable(answer) else answer

    @property
    def challenge(self) -> str:
        return [line for line in self.said if line.startswith("aura-owner-1.")][-1]


def by(n: int = N1, d: int = D1):
    return lambda terminal: sign(terminal.challenge, n, d)


def test_the_key_line_is_read_back_as_the_same_key_and_nothing_else_is_a_key():
    assert OwnerKey.read(KEY.line) == KEY and OwnerKey.read(f"  {KEY.line}\n") == KEY
    assert KEY.line == RECORDED["key"]["line"] and KEY.fingerprint == RECORDED["key"]["fingerprint"]
    assert int(RECORDED["key"]["modulus_hex"], 16) == N1 and RECORDED["key"]["exponent"] == owner_check.EXPONENT
    assert len(KEY.fingerprint) == 16 and KEY.fingerprint != OTHER.fingerprint
    assert len(KEY.digest) == 64 and KEY.digest.startswith(KEY.fingerprint) and KEY.digest == RECORDED["key"]["digest"]
    for line in RECORDED["not_keys"]:
        with pytest.raises(OwnerCheckError):
            OwnerKey.read(line)
    small = base64.urlsafe_b64encode((2**1023 + 1).to_bytes(128, "big")).decode().rstrip("=")
    even = base64.urlsafe_b64encode((N1 + 1).to_bytes(256, "big")).decode().rstrip("=")
    large = base64.urlsafe_b64encode((2**8191 + 1).to_bytes(1024, "big")).decode().rstrip("=")
    for body in (small, even, large):
        with pytest.raises(OwnerCheckError, match="2,048 to 4,096"):
            OwnerKey.read(f"aura-owner-key-1.{body}")


def test_only_the_keys_own_signature_over_that_very_message_counts():
    message = b"aura-owner-1.release.3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b.AAECAwQFBgcICQoLDA0ODw.1798330000." + KEY.fingerprint.encode()
    answer = sign(message)
    assert KEY.signed(message, answer) and KEY.signed(message, f" {answer}\n")
    assert len(answer) == 342  # what the owner pastes: 256 bytes
    assert not KEY.signed(message + b"x", answer) and not KEY.signed(message[:-1], answer)
    assert not OTHER.signed(message, answer) and not KEY.signed(message, sign(message, N2, D2))
    flipped = answer[:100] + ("A" if answer[100] != "A" else "B") + answer[101:]
    padded = base64.urlsafe_b64encode(b"\x00" + base64.urlsafe_b64decode(answer + "==")).decode().rstrip("=")
    for wrong in ("", "x", answer[:-2], answer + "AA", flipped, answer + "==", answer.replace("-", "+").replace("_", "/"), padded,
                  base64.urlsafe_b64encode(N1.to_bytes(256, "big")).decode().rstrip("="),  # the modulus itself: not below it
                  base64.urlsafe_b64encode((0).to_bytes(256, "big")).decode().rstrip("="),
                  base64.urlsafe_b64encode((1).to_bytes(256, "big")).decode().rstrip("=")):  # fmt: skip
        assert not KEY.signed(message, wrong), wrong[:20]
    # A signature made with another digest, or with no digest's name before it, is not one.
    size = 256
    bare = b"\x00\x01" + b"\xff" * (size - 32 - 3) + b"\x00" + hashlib.sha256(message).digest()
    assert not KEY.signed(message, base64.urlsafe_b64encode(pow(int.from_bytes(bare, "big"), D1, N1).to_bytes(size, "big")).decode().rstrip("="))


def test_both_ends_are_held_to_the_same_recorded_lines():
    # The app's library reads this file too (windows/Aura.Core.Tests): it has to read each challenge
    # as these parts, say what it is for in these words, and take the recorded answer as the key's.
    assert RECORDED["actions"] == list(owner_check.ACTIONS) and RECORDED["seconds"] == owner_check.SECONDS
    assert [example["action"] for example in RECORDED["challenges"]] == list(owner_check.ACTIONS)
    for example in RECORDED["challenges"]:
        made = Challenge(example["action"], example["subject"], KEY, clock=lambda: 0, nonce=example["nonce"], expires=example["expires"])
        assert made.line == example["line"] and example["signer"] == KEY.fingerprint
        assert example["answer"] == sign(example["line"])  # PKCS #1 v1.5 gives one signature for one message
        assert made.answered(example["answer"])
    assert len({example["answer"] for example in RECORDED["challenges"]}) == len(RECORDED["challenges"])


def test_a_challenge_is_for_one_action_one_answer_and_a_few_minutes():
    now = [1_000_000.0]
    first = Challenge("release", "3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b", KEY, clock=lambda: now[0])
    assert first.line.split(".")[:3] == ["aura-owner-1", "release", "3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b"]
    assert first.line.split(".")[4:] == [str(1_000_000 + owner_check.SECONDS), KEY.fingerprint]
    assert len(base64.urlsafe_b64decode(first.nonce + "==")) == 16
    answer = sign(first.line)
    # A second challenge for the same thing is another question: the first one's answer is no answer to it.
    second = Challenge("release", "3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b", KEY, clock=lambda: now[0])
    assert second.nonce != first.nonce and not second.answered(answer)
    assert not second.answered(sign(second.line))  # and it was its one answer: the right one comes too late
    # Nor is it an answer for another action or another case.
    assert not Challenge("flag", "-", KEY, clock=lambda: now[0], nonce=first.nonce, expires=first.expires).answered(answer)
    assert not Challenge("release", "0" * 32, KEY, clock=lambda: now[0], nonce=first.nonce, expires=first.expires).answered(answer)
    assert first.answered(answer)
    assert not first.answered(answer)  # once
    late = Challenge("release", "3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b", KEY, clock=lambda: now[0])
    now[0] += owner_check.SECONDS + 1
    assert not late.answered(sign(late.line))
    on_time = Challenge("list", "-", KEY, clock=lambda: now[0])
    now[0] += owner_check.SECONDS
    assert on_time.answered(sign(on_time.line))
    # Each action is about its own kind of thing: a case, a key's whole digest, or nothing.
    for action, subject in (("delete", "-"), ("release", "../x"), ("release", ""), ("flag", "notes/a.md"), ("", "-"), ("release", "3F2A" * 8),
                            ("release", "-"), ("release", KEY.fingerprint), ("release", KEY.digest), ("flag", "0" * 32), ("list", "0" * 32),
                            ("trust-records", KEY.digest), ("enrol", "-"), ("enrol", KEY.fingerprint), ("replace", "0" * 32), ("replace", "-")):  # fmt: skip
        with pytest.raises((ValueError, KeyError)):
            Challenge(action, subject, KEY)


def test_with_no_key_enrolled_nothing_is_confirmed_and_there_is_no_other_way(tmp_path):
    terminal = Terminal("anything")
    assert owner_check.enrolled(tmp_path) is None
    assert not owner_check.confirm(tmp_path, "release", "0" * 32, terminal.say, terminal.ask)
    assert "No owner key is enrolled" in terminal.said[0] and len(terminal.said) == 1  # no challenge: nothing was asked
    assert terminal.answers == ["anything"]


def test_the_first_key_is_enrolled_only_when_it_answers_for_itself(tmp_path):
    events = []

    def record(event, **fields):
        events.append((event, fields))

    # A line that is no key, a key that doesn't answer, and one whose answer is another key's: nothing is kept.
    for answers in (("not a key",), (KEY.line, "x"), (KEY.line, by(N2, D2))):
        terminal = Terminal(*answers)
        assert not owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
        assert owner_check.enrolled(tmp_path) is None and events == [] and list(tmp_path.iterdir()) == []
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
    assert terminal.challenge.split(".")[1:3] == ["enrol", KEY.digest] and terminal.challenge.endswith(KEY.fingerprint)
    assert owner_check.enrolled(tmp_path) == KEY
    assert events == [("owner_key_enrolled", {"key": KEY.fingerprint, "by": "user"})]
    kept = tmp_path / owner_check.FILE
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and [path.name for path in tmp_path.iterdir()] == [owner_check.FILE]
    assert KEY.line in kept.read_text()  # the public half, and nothing private: there is none here to keep


def test_an_action_is_confirmed_by_the_enrolled_keys_answer_to_that_challenge(tmp_path):
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    case = "3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b"
    terminal = Terminal(by())
    assert owner_check.confirm(tmp_path, "release", case, terminal.say, terminal.ask)
    assert terminal.challenge.split(".")[1:3] == ["release", case]
    earlier = sign(terminal.challenge)
    for wrong in ("", "no", earlier, by(N2, D2)):  # nothing, words, the last run's answer, another key's
        terminal = Terminal(wrong)
        assert not owner_check.confirm(tmp_path, "release", case, terminal.say, terminal.ask)
        assert "Nothing was changed" in terminal.said[-1]
    # Too late is no answer, and leaving the question is no answer.
    now = [2_000_000.0]

    def slow(terminal):
        now[0] += owner_check.SECONDS + 1
        return sign(terminal.challenge)

    terminal = Terminal(slow)
    assert not owner_check.confirm(tmp_path, "release", case, terminal.say, terminal.ask, clock=lambda: now[0])

    def gone(terminal):
        raise EOFError

    terminal = Terminal(gone)
    assert not owner_check.confirm(tmp_path, "release", case, terminal.say, terminal.ask)


def test_replacing_the_key_needs_the_old_keys_answer_or_it_is_refused_and_audited(tmp_path):
    events = []

    def record(event, **fields):
        events.append((event, fields))

    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
    events.clear()
    # The new key's own answer is not the old key's: refused, audited, and the old key stays.
    for first in (by(N2, D2), "x"):
        terminal = Terminal(OTHER.line, first)
        assert not owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
        assert terminal.challenge.split(".")[1:3] == ["replace", OTHER.digest] and terminal.challenge.endswith(KEY.fingerprint)  # the new key's whole digest
        assert owner_check.enrolled(tmp_path) == KEY
    assert events == [("owner_key_replace_refused", {"enrolled": KEY.fingerprint, "offered": OTHER.fingerprint, "by": "user"})] * 2
    events.clear()
    # The old key says yes and the new one doesn't answer for itself: still the old key.
    terminal = Terminal(OTHER.line, by(), "x")
    assert not owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
    assert owner_check.enrolled(tmp_path) == KEY and events == []
    terminal = Terminal(OTHER.line, by(), by(N2, D2))
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
    assert owner_check.enrolled(tmp_path) == OTHER
    assert events == [("owner_key_replaced", {"key": OTHER.fingerprint, "was": KEY.fingerprint, "by": "user"})]
    # From here the old key confirms nothing.
    terminal = Terminal(by())
    assert not owner_check.confirm(tmp_path, "list", "-", terminal.say, terminal.ask)
    terminal = Terminal(by(N2, D2))
    assert owner_check.confirm(tmp_path, "list", "-", terminal.say, terminal.ask)
    # The same key again changes nothing and asks nothing.
    terminal = Terminal(OTHER.line)
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record) and len(events) == 1


def test_no_key_is_enrolled_or_replaced_without_its_line_in_the_audit_log(tmp_path):
    def unwritable(event, **fields):
        raise OSError("the audit log can't be written")

    terminal = Terminal(KEY.line, by())
    with pytest.raises(OSError):
        owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=unwritable)
    assert owner_check.enrolled(tmp_path) is None and list(tmp_path.iterdir()) == []
    assert not [line for line in terminal.said if line.startswith("Enrolled")]
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    terminal = Terminal(OTHER.line, by(), by(N2, D2))
    with pytest.raises(OSError):
        owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=unwritable)
    assert owner_check.enrolled(tmp_path) == KEY and [path.name for path in tmp_path.iterdir()] == [owner_check.FILE]


def test_a_key_that_was_kept_and_then_failed_is_put_back_and_never_left_unaudited(tmp_path, monkeypatch):
    # The file is in place and then keeping it fails (its folder can't be synced): what was there before
    # is there again, and nothing was audited because nothing was enrolled.
    events = []
    keep, failing = owner_check._keep, [True]

    def kept_then_failed(data_dir, key):
        keep(data_dir, key)
        if failing[0]:
            failing[0] = False  # once: putting the old key back works
            raise OSError("the folder can't be synced")

    monkeypatch.setattr(owner_check, "_keep", kept_then_failed)
    terminal = Terminal(KEY.line, by())
    with pytest.raises(OSError):
        owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append(event))
    assert owner_check.enrolled(tmp_path) is None and list(tmp_path.iterdir()) == [] and events == []
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    failing[0] = True
    terminal = Terminal(OTHER.line, by(), by(N2, D2))
    with pytest.raises(OSError):
        owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append(event))
    assert owner_check.enrolled(tmp_path) == KEY and events == []


def test_a_key_enrolled_while_another_run_waited_is_not_written_over(tmp_path):
    # Two runs of enrol. This one started with no key enrolled and waited at its first question
    # while the other enrolled the owner's key. Its own key answers for itself, and that is not the
    # enrolled key's yes: nothing is replaced, and nothing is audited as a first enrolment.
    events = []

    def meanwhile(terminal):
        owner_check._keep(tmp_path, KEY)
        return OTHER.line

    terminal = Terminal(meanwhile, by(N2, D2))
    assert not owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append(event))
    assert owner_check.enrolled(tmp_path) == KEY and events == []
    assert "changed while this was asked" in terminal.said[-1]
    # The same for a replacement: the old key said yes to replacing itself, and by then another key was enrolled.
    third = OwnerKey(N1 + 2)

    def replaced_meanwhile(terminal):
        owner_check._keep(tmp_path, third)
        return sign(terminal.challenge)

    terminal = Terminal(OTHER.line, replaced_meanwhile, by(N2, D2))
    assert not owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append(event))
    assert owner_check.enrolled(tmp_path) == third and events == []
    assert [path.name for path in tmp_path.iterdir()] == [owner_check.FILE]


@pytest.mark.parametrize("damage", ["garbage", "empty", "another shape", "a bad key", "a link", "others may write", "a folder", "too large"])
def test_a_record_that_cant_be_read_is_never_taken_for_no_key(tmp_path, damage):
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    kept = tmp_path / owner_check.FILE
    good = kept.read_text()
    if damage == "garbage":
        kept.write_text("{not json")
    elif damage == "empty":
        kept.write_text("")
    elif damage == "another shape":
        kept.write_text(json.dumps({"version": 2, "key": KEY.line}))
    elif damage == "a bad key":
        kept.write_text(json.dumps({"version": 1, "key": "aura-owner-key-1.AAAA"}))
    elif damage == "a link":
        kept.rename(tmp_path / "elsewhere.json")
        kept.symlink_to(tmp_path / "elsewhere.json")
    elif damage == "others may write":
        kept.chmod(0o666)
    elif damage == "a folder":
        kept.unlink()
        kept.mkdir()
    else:
        kept.write_text(good + " " * owner_check.MAX_FILE)
    with pytest.raises(OwnerCheckError, match="can't be read|isn't a file of yours"):  # about the file, never about a pasted line
        owner_check.enrolled(tmp_path)
    terminal = Terminal(by())
    assert not owner_check.confirm(tmp_path, "release", "0" * 32, terminal.say, terminal.ask)
    assert not [line for line in terminal.said if line.startswith("aura-owner-1.")]  # no challenge is even made
    # And nothing can be enrolled over it: that would be a first enrolment with no word from the old key.
    terminal = Terminal(OTHER.line, by(N2, D2), by(N2, D2))
    assert not owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    assert "Nothing can be enrolled over it" in terminal.said[0] and len(terminal.answers) == 3


# ── the lost key: a recovery code ───────────────────────────────────────────────────────


def code_in(terminal) -> str:
    """The recovery code the command showed: the one line of eight groups of four."""
    return next(line for line in terminal.said if len(line) == 39 and line.count("-") == 7 and line.replace("-", "").isalnum())


def enrolled_with_a_code(tmp_path, record=lambda event, **fields: None) -> str:
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask, record=record)
    assert "recovery-code" in terminal.said[-1]  # the owner is told at once that a lost key needs one
    terminal = Terminal(by())
    assert owner_check.recovery_code(tmp_path, terminal.say, terminal.ask, record=record)
    assert terminal.challenge.split(".")[1:3] == ["recovery-code", KEY.digest] and terminal.challenge.endswith(KEY.fingerprint)
    return code_in(terminal)


def test_a_recovery_code_is_made_only_by_the_enrolled_key_and_only_its_hash_is_kept(tmp_path):
    events = []
    terminal = Terminal(by())
    assert not owner_check.recovery_code(tmp_path, terminal.say, terminal.ask)  # no key: nothing to make one for
    assert "No owner key is enrolled" in terminal.said[0] and terminal.answers and list(tmp_path.iterdir()) == []
    terminal = Terminal(KEY.line, by())
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    for wrong in ("x", by(N2, D2)):  # not the enrolled key's yes: no code
        terminal = Terminal(wrong)
        assert not owner_check.recovery_code(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append(event))
        assert "No code was made" in terminal.said[-1] and not (tmp_path / owner_check.RECOVERY_FILE).exists() and events == []
    terminal = Terminal(by())
    assert owner_check.recovery_code(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append((event, fields)))
    code = code_in(terminal)
    assert events == [("owner_key_recovery_code_made", {"key": KEY.fingerprint, "by": "user"})]
    kept = tmp_path / owner_check.RECOVERY_FILE
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted([owner_check.FILE, owner_check.RECOVERY_FILE])
    text = kept.read_text()
    assert code not in text and code.replace("-", "") not in text and json.loads(text)["for"] == KEY.digest
    raw = base64.b32decode(code.replace("-", ""))
    assert len(raw) == 20 and raw.hex() not in text and base64.b64encode(raw).decode() not in text
    # A second code takes the first one's place: the first opens nothing.
    terminal = Terminal(by())
    assert owner_check.recovery_code(tmp_path, terminal.say, terminal.ask)
    second = code_in(terminal)
    assert second != code
    terminal = Terminal(OTHER.line, by(N2, D2))
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, secret=lambda prompt: code)
    assert owner_check.enrolled(tmp_path) == KEY
    # No code is made without its line in the audit log: the one before it stays the one that works.

    def unwritable(event, **fields):
        raise OSError("the audit log can't be written")

    terminal = Terminal(by())
    with pytest.raises(OSError):
        owner_check.recovery_code(tmp_path, terminal.say, terminal.ask, record=unwritable)
    assert not [line for line in terminal.said if line.count("-") == 7]  # and none was shown
    terminal = Terminal(OTHER.line, by(N2, D2))
    assert owner_check.recover(tmp_path, terminal.say, terminal.ask, secret=lambda prompt: second)


def test_a_lost_key_is_replaced_with_its_recovery_code_and_the_new_keys_own_answer(tmp_path):
    events = []

    def record(event, **fields):
        events.append((event, fields))

    code = enrolled_with_a_code(tmp_path, record)
    events.clear()
    asked = []

    def secret(prompt):
        asked.append(prompt)
        return code

    # The right code and a new key that doesn't answer for itself, or answers as the lost key: nothing changes.
    for answer in ("x", by()):
        terminal = Terminal(OTHER.line, answer)
        assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=secret)
        assert owner_check.enrolled(tmp_path) == KEY and events == []
        assert terminal.challenge.split(".")[1:3] == ["recover", OTHER.digest] and terminal.challenge.endswith(OTHER.fingerprint)
    # A code typed as a person types it, in small letters with spaces, is the same code.
    terminal = Terminal(OTHER.line, by(N2, D2))
    assert owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=lambda prompt: f" {code.lower().replace('-', ' ')} ")
    assert owner_check.enrolled(tmp_path) == OTHER
    assert events == [("owner_key_recovered", {"key": OTHER.fingerprint, "was": KEY.fingerprint, "by": "user"})]
    assert [path.name for path in tmp_path.iterdir()] == [owner_check.FILE]  # the code is used up
    assert code not in "\n".join(terminal.said) and "isn't shown" in asked[0]
    assert "recovery-code" in terminal.said[-1]
    # From here the new key confirms, the lost one nothing, and the same code a second time nothing.
    terminal = Terminal(by(N2, D2))
    assert owner_check.confirm(tmp_path, "list", "-", terminal.say, terminal.ask)
    terminal = Terminal(by())
    assert not owner_check.confirm(tmp_path, "list", "-", terminal.say, terminal.ask)
    terminal = Terminal(KEY.line, by())
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=secret)
    assert "No recovery code was made for the enrolled key" in terminal.said[0] and terminal.answers and owner_check.enrolled(tmp_path) == OTHER


def test_a_wrong_recovery_code_is_refused_and_audited_and_nothing_else_opens_the_way(tmp_path):
    events = []

    def record(event, **fields):
        events.append((event, fields))

    code = enrolled_with_a_code(tmp_path)
    another = owner_check._code_text(bytes(20))
    flipped = ("B" if code[0] != "B" else "C") + code[1:]
    for wrong in ("", "x", another, flipped, code[:-1], code + "A", KEY.fingerprint, "0" * 32, "1" * 32):
        terminal = Terminal(OTHER.line, by(N2, D2))
        assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=lambda prompt, wrong=wrong: wrong)
        assert owner_check.enrolled(tmp_path) == KEY and "audit log" in terminal.said[-1]
        assert not [line for line in terminal.said if line.startswith("aura-owner-1.")]  # the new key isn't even asked
    assert events == [("owner_key_recovery_refused", {"enrolled": KEY.fingerprint, "offered": OTHER.fingerprint, "by": "user"})] * 9
    # The enrolled key itself, a line that is no key, and leaving the question: nothing changes and nothing is an attempt.
    events.clear()
    for line in (KEY.line, "not a key"):
        terminal = Terminal(line)
        assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=lambda prompt: code)

    def gone(prompt):
        raise EOFError

    terminal = Terminal(OTHER.line)
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=gone)
    assert events == [] and owner_check.enrolled(tmp_path) == KEY
    # With no key enrolled the code's record alone enrols nothing.
    (tmp_path / owner_check.FILE).unlink()
    terminal = Terminal(OTHER.line, by(N2, D2))
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=record, secret=lambda prompt: code)
    assert owner_check.enrolled(tmp_path) is None and "none to recover" in terminal.said[0]


def test_a_code_is_for_the_key_it_was_made_for_and_no_other(tmp_path):
    code = enrolled_with_a_code(tmp_path)
    # The key is replaced the usual way, with the old key's yes: the old key's code now opens nothing.
    terminal = Terminal(OTHER.line, by(), by(N2, D2))
    assert owner_check.enrol(tmp_path, terminal.say, terminal.ask)
    third = OwnerKey(N1 + 2)
    terminal = Terminal(third.line)
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, secret=lambda prompt: code)
    assert "No recovery code was made for the enrolled key" in terminal.said[0] and terminal.answers and owner_check.enrolled(tmp_path) == OTHER
    # Nor does a record edited to name the new key: the hash is of another salt's code only if the code is known.
    kept = tmp_path / owner_check.RECOVERY_FILE
    record = json.loads(kept.read_text())
    kept.write_text(json.dumps(record | {"for": OTHER.digest}))
    kept.chmod(0o600)
    terminal = Terminal(KEY.line, by())
    assert owner_check.recover(tmp_path, terminal.say, terminal.ask, secret=lambda prompt: code)  # whoever can write the data folder already holds the key's record: stated, not prevented
    assert owner_check.enrolled(tmp_path) == KEY


@pytest.mark.parametrize("damage", ["garbage", "another shape", "a link", "others may read", "a folder", "too large"])
def test_a_recovery_record_that_cant_be_read_matches_nothing_and_is_never_taken_for_none(tmp_path, damage):
    code = enrolled_with_a_code(tmp_path)
    kept = tmp_path / owner_check.RECOVERY_FILE
    good = kept.read_text()
    if damage == "garbage":
        kept.write_text("{not json")
    elif damage == "another shape":
        kept.write_text(json.dumps(json.loads(good) | {"hash": "x"}))
    elif damage == "a link":
        kept.rename(tmp_path / "elsewhere.json")
        kept.symlink_to(tmp_path / "elsewhere.json")
    elif damage == "others may read":
        kept.chmod(0o644)
    elif damage == "a folder":
        kept.unlink()
        kept.mkdir()
    else:
        kept.write_text(good + " " * owner_check.MAX_FILE)
    terminal = Terminal(OTHER.line, by(N2, D2))
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, secret=lambda prompt: code)
    assert "can't be read" in terminal.said[0] and terminal.answers and owner_check.enrolled(tmp_path) == KEY
    terminal = Terminal(by())
    assert not owner_check.recovery_code(tmp_path, terminal.say, terminal.ask)  # said before Windows Hello is asked
    assert "can't be read" in terminal.said[0] and terminal.answers


def test_no_key_is_recovered_without_its_line_in_the_audit_log(tmp_path):
    code = enrolled_with_a_code(tmp_path)
    before = (tmp_path / owner_check.RECOVERY_FILE).read_bytes()

    def unwritable(event, **fields):
        raise OSError("the audit log can't be written")

    terminal = Terminal(OTHER.line, by(N2, D2))
    with pytest.raises(OSError):
        owner_check.recover(tmp_path, terminal.say, terminal.ask, record=unwritable, secret=lambda prompt: code)
    assert owner_check.enrolled(tmp_path) == KEY and (tmp_path / owner_check.RECOVERY_FILE).read_bytes() == before
    terminal = Terminal(OTHER.line, by(N2, D2))
    assert owner_check.recover(tmp_path, terminal.say, terminal.ask, secret=lambda prompt: code)  # and the code still works


def test_a_key_changed_while_recovery_waited_is_not_written_over(tmp_path):
    code = enrolled_with_a_code(tmp_path)
    third = OwnerKey(N1 + 2)

    def meanwhile(terminal):
        owner_check._keep(tmp_path, third)
        return sign(terminal.challenge, N2, D2)

    events = []
    terminal = Terminal(OTHER.line, meanwhile)
    assert not owner_check.recover(tmp_path, terminal.say, terminal.ask, record=lambda event, **fields: events.append(event), secret=lambda prompt: code)
    assert owner_check.enrolled(tmp_path) == third and events == [] and "changed while this was asked" in terminal.said[-1]


# ── the owner command itself (aura.holds), off the Mac ──────────────────────────────────


@pytest.fixture
def command(settings, monkeypatch, capsys):
    """`python -m aura.holds …` in a distro's terminal: a scratch Vault and data folder, and the
    owner at the keyboard, who answers each challenge with `answers`' next entry."""
    from aura.config import Settings

    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "note.md").write_text("held bytes")
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr(Settings, "places_problem", lambda self: None)  # the disks are another test's (test_linux_refusals)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)

    def never(*args, **kwargs):
        raise AssertionError("off the Mac nothing of macOS is run")

    monkeypatch.setattr(holds.subprocess, "run", never)
    answers: list = []
    said: list[str] = []

    def typed(prompt=""):
        said.extend(capsys.readouterr().out.splitlines())
        answer = answers.pop(0)
        return answer(SimpleNamespace(challenge=[line for line in said if line.startswith("aura-owner-1.")][-1])) if callable(answer) else answer

    monkeypatch.setattr("builtins.input", typed)

    def run(*arguments, then=()):
        answers[:] = list(then)
        monkeypatch.setattr(sys, "argv", ["holds", *arguments])
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)  # here: pytest's stand-in is made anew for the test itself
        with asked_by_actor("user"):
            code = holds.main()
        said.extend(capsys.readouterr().out.splitlines())
        return code

    return SimpleNamespace(run=run, said=said, settings=settings, answers=answers)


def test_off_the_mac_the_owner_command_refuses_everything_until_a_key_is_enrolled(command):
    for arguments in (("flag", "note.md"), ("list",), ("trust-records",), ("release", "3f2a9c0e5b7d4e1f8a6b2c4d6e8f0a1b")):
        assert command.run(*arguments) == 1
    assert sum("No owner key is enrolled" in line for line in command.said) == 4
    assert not any(line.startswith("aura-owner-1.") for line in command.said)
    assert not command.settings.audit_log.exists() and not (command.settings.data_dir / owner_check.FILE).exists()


def test_off_the_mac_a_hold_is_placed_and_released_only_with_the_keys_answer(command):
    assert command.run("enrol", then=(KEY.line, by())) == 0
    store = holds.OwnerCases(command.settings.data_dir, command.settings.vault_dir)

    def active():
        with acting_as("user"):  # the ledger answers the owner only
            return [row["id"] for row in store.active()]

    # A wrong answer, another key's answer and no answer place nothing.
    for wrong in ("x", by(N2, D2), ""):
        assert command.run("flag", "note.md", then=(wrong,)) == 1
    assert active() == []
    assert command.run("flag", "note.md", then=(by(),)) == 0
    case = next(line for line in command.said if line.startswith("Hold ID")).split()[-1]
    assert active() == [case]
    flagged = [line for line in command.said if line.startswith("aura-owner-1.flag.-.")]
    assert len(flagged) == 4  # each run asked its own question
    assert len({line.split(".")[3] for line in flagged}) == 4
    # The release names the case in its challenge, and the answer to the flag's challenge releases nothing.
    assert command.run("release", case, then=(sign(flagged[-1]),)) == 1
    assert command.run("release", case, then=(by(N2, D2),)) == 1
    assert active() == [case]
    assert command.run("release", case, then=(by(),)) == 0
    assert command.said[-1] == "Released one case. Stopped work has not resumed." and active() == []
    assert [line for line in command.said if line.startswith("aura-owner-1.release.")][-1].split(".")[2] == case
    log = command.settings.audit_log.read_text()
    assert log.count('"owner_key_enrolled"') == 1 and log.count('"vault_hold_flagged"') == 1 and log.count('"vault_hold_released"') == 1
    assert KEY.fingerprint in log and "note.md" not in log and KEY.line.split(".")[1][:40] not in log


def test_off_the_mac_the_command_still_needs_a_terminal_and_the_user_and_the_right_disks(command, monkeypatch):
    assert command.run("enrol", then=(KEY.line, by())) == 0
    # The disks are asked first: a Vault on a Windows drive is refused before the key is even read.
    from aura.config import Settings

    monkeypatch.setattr(Settings, "places_problem", lambda self: "The Vault is on a Windows drive.")
    assert command.run("list", then=(by(),)) == 1 and command.answers  # nothing was asked of the owner
    monkeypatch.setattr(Settings, "places_problem", lambda self: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert command.run("list", then=(by(),)) == 1 and command.answers
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys, "argv", ["holds", "list"])
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    command.answers[:] = [by()]
    with asked_by_actor("slack"):
        assert holds.main() == 1 and command.answers  # asked from somewhere else: never a remote confirmation
    with asked_by_actor("user"), acting_as("developer"):
        assert holds.main() == 1 and command.answers  # an agent acting, whoever asked
    assert command.run("list", then=(by(),)) == 0


def test_on_the_mac_there_is_no_key_to_enrol_and_macos_is_still_what_is_asked(command, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    asked = []
    monkeypatch.setattr(holds.subprocess, "run", lambda *a, **k: asked.append(a[0][-1]) or SimpleNamespace(returncode=1))
    assert command.run("enrol", then=(KEY.line, by())) == 1 and asked == [] and command.answers
    assert not (command.settings.data_dir / owner_check.FILE).exists()
    assert command.run("list") == 1 and asked == ["list"]  # macOS said no: nothing is listed
    assert not any(line.startswith("aura-owner-1.") for line in command.said)


def test_the_owner_check_is_no_route_and_reads_nothing_of_the_apps_pipe():
    # Both ends are a terminal and a person (the design's section 7): the server never imports the
    # check, and the check uses no network, no subprocess and nothing of the pipe.
    source = ROOT / "src" / "aura"
    users = sorted(path.relative_to(source).as_posix() for path in source.rglob("*.py") if "owner_check" in path.read_text() and path.name != "owner_check.py")
    assert users == ["holds.py"]
    text = (source / "owner_check.py").read_text()
    for word in ("import subprocess", "import socket", "urllib", "httpx", "requests", "app_pipe", "fastapi", "os.environ"):
        assert word not in text, word
    assert os.name != "posix" or hasattr(os, "O_NOFOLLOW")
