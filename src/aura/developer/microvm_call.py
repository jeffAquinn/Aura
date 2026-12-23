"""One sandbox per call (ticket S2 of docker-sandboxes-design.md, specified in docker-sandboxes-s2.md,
revision 19, approved by Aura to build behind tests on 2026-12-09).

A sandbox lives for exactly one call: it is created, set up, checked, used for one command and
removed, and the call isn't over until it is gone. Every `sbx` call runs in Aura's own home
(`<data>/sbx-home`), a namespace no other `sbx` client sees.

Built behind tests: NOTHING CALLS THIS until the live release gate in the spec has passed (its first
item: restarting Aura's own daemon ends a create whose client was killed mid-way).

The rules this keeps, in the spec's words where they matter:
- one lock for the whole namespace, held from a call's first step to the end of its cleanup, and by
  server-start recovery;
- a journal, `microvm.json` beside the session's `workflow.json`, records each state before the step
  it names is taken; a finished call leaves none;
- a call is admitted only when no session's journal exists;
- one `cleanup`, driven by the journal, for every way out, repeatable and resumable;
- a journal without a sandbox id is an unresolved create: absence counts only after a successful
  restart of Aura's own daemon, and the journal keeps saying `creating` until then.
"""

from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import plistlib
import re
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol
from xml.parsers.expat import ExpatError

from aura.developer import microvm
from aura.developer.microvm import MicroVMError, Outcome

log = logging.getLogger(__name__)

JOURNAL = "microvm.json"
SESSIONS = "hol-sessions"  # hol_agent.SESSIONS_FOLDER: one folder per session, workflow.json inside
HOME = "sbx-home"
LOCK_FILE = ".aura-namespace.lock"  # in Aura's home: the namespace lock every server process shares
SCRATCH = "microvm-scratch"
# In Aura's home: the macOS file that names the keychain `sbx` reads the Docker sign-in from. `sbx` keeps
# that sign-in in the Keychain, which macOS finds through HOME (measured 2026-12-11: `sbx login` under a
# home without it fails with Keychain error -60008). The user links it once, to his login keychain.
KEYCHAIN_LINK = Path("Library/Preferences/com.apple.security.plist")
PRESET_DONE = ".aura-preset-deny-all"  # in Aura's home, once `sbx policy init deny-all` succeeded
HDIUTIL = "/usr/bin/hdiutil"
SCRATCH_SIZE = "64m"  # a hard bound on the one writable mount (measured: a 200 MB write stopped at 64 MB)
STATES = ("preparing", "attached", "creating", "created", "ready", "pulling", "running", "removing", "uncertain")
WITH_ID = ("created", "ready", "pulling", "running", "removing")

LOCK_WAIT = 60.0  # a second call waits this long for the namespace, then is refused
GONE_GAP = 2.0  # "gone" is two readable listings this far apart, neither showing the name
RUN_LIMIT = 300.0  # the agent's command only
POLICY_LIMIT = 5.0  # each of the two reads after a run: 10 seconds together
REMOVE_LIMIT = 20.0
SCRATCH_LIMIT = 10.0
READ_LIMIT = 10.0
CREATE_LIMIT = 120.0
SETUP_LIMIT = 60.0
RESTART_LIMIT = 30.0
WINDOW_LIMIT = 10.0  # S5: each allow, rule removal and policy-log read of the pull window
PULL_LIMIT = 240.0  # S5: the server's own `docker pull`
POLL = 0.05  # how often a running command's stop event is looked at
DRAIN = 2.0  # how long output is still read once the command itself is gone
_DISK = re.compile(r"/dev/disk\d+")
_FRACTION = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})[.,](\d+)")  # the time's own fraction, never the offset's
_ANY_FRACTION = re.compile(r"\d[.,]\d")  # any fraction of a second left once _FRACTION has taken its own
LATEST = 253402300799  # 9999-12-31T23:59:59Z: a creation time past it can't be real


class SandboxRefused(MicroVMError):
    """The call was refused before anything was made, or the namespace is closed."""


@dataclass(frozen=True)
class Ran:
    """What one process came to. `code` is None when it was killed for its limit or a Stop."""
    code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    cancelled: bool = False


class Runner(Protocol):
    def __call__(self, argv: list[str], *, env: dict[str, str], timeout: float, stdin: str | None = None,
                 stop: threading.Event | None = None) -> Ran: ...


def run_process(argv: list[str], *, env: dict[str, str], timeout: float, stdin: str | None = None,
                stop: threading.Event | None = None) -> Ran:
    """Run one command with nothing of the server's environment, a limit, and a stop event looked at
    every 50 milliseconds. A Stop or the limit kills the process group first; what it printed is kept."""
    process = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    if stop is None:
        try:
            out, err = process.communicate(input=stdin or "", timeout=timeout)
            return Ran(process.returncode, out, err)
        except subprocess.TimeoutExpired:
            _kill(process)
            out, err = _drain(process)
            return Ran(None, out, err, timed_out=True)
    deadline = time.monotonic() + timeout
    pending: str | None = stdin or ""
    while True:
        try:
            out, err = process.communicate(input=pending, timeout=POLL)
            return Ran(process.returncode, out, err)
        except subprocess.TimeoutExpired:
            pending = None  # input is sent once
            if process.poll() is not None:  # it ended, but something it started holds the pipes
                out, err = _drain(process)
                return Ran(process.returncode, out, err)
        cancelled = stop is not None and stop.is_set()
        if cancelled or time.monotonic() >= deadline:
            _kill(process)
            out, err = _drain(process)
            return Ran(None, out, err, timed_out=not cancelled, cancelled=cancelled)


def _drain(process: subprocess.Popen[str]) -> tuple[str, str]:
    """What is left to read once the command is gone, for at most DRAIN seconds: a process it
    started in a session of its own (a daemon) may keep the pipes open for ever."""
    try:
        return process.communicate(timeout=DRAIN)
    except subprocess.TimeoutExpired:
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()
        process.wait()
        return "", ""


def _kill(process: subprocess.Popen[str]) -> None:
    """Kill the command and everything it started (it leads its own process group)."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        process.kill()


class Clock:
    def now(self) -> float:
        return time.time()

    def now_ns(self) -> int:
        """The time exactly, in nanoseconds: a float's seconds resolve only about 238 ns today."""
        return time.time_ns()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


@dataclass(frozen=True)
class CallResult:
    """What a call came to. `outcome` is None when nothing ran or the result is withheld; `message`
    is what the agent is told; `cleanup` is cleanup's report ("removed", "nothing was made", or what
    is left and why)."""
    outcome: Outcome | None
    message: str
    cleanup: str


@dataclass(frozen=True)
class Pull:
    """S5: one Docker Hub image for this call, and the digest the user allowed on the pull card
    (None when the request named the digest itself). Only `pinned` is ever pulled."""
    ref: microvm.ImageRef
    digest: str | None

    @property
    def pinned(self) -> str:
        return self.ref.pinned(self.digest)


class _Stop(Exception):
    """A step refused: the call ends, and cleanup decides what that leaves."""


def _created_at(value: Any) -> tuple[Fraction, int | None] | None:
    """A listing's `created_at` as (exact seconds since the epoch, the decimal places of seconds it
    was given in: 0 for whole seconds, 3 for milliseconds, an ISO time's own fraction digits, None for
    a float), or None when it can't be read or lies outside the years a datetime can hold. An ISO
    fraction is read from its digits, never through a datetime's microseconds (Aura's round 2). Any
    other fraction (a basic-format time's, an offset's) is refused, never rounded (Aura's round 3)."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, int):
            made, places = (Fraction(value, 1000), 3) if value > 1e12 else (Fraction(value), 0)
        elif isinstance(value, float):
            made, places = Fraction(value) / (1000 if value > 1e12 else 1), None
        elif isinstance(value, str):
            fraction = _FRACTION.match(value)
            digits = fraction.group(2) if fraction else ""
            whole = _FRACTION.sub(r"\1", value, count=1) if fraction else value
            if _ANY_FRACTION.search(whole):  # a fraction the reader didn't take (a basic-format time):
                return None  # refused before datetime can round or truncate it (Aura's round 3)
            moment = datetime.fromisoformat(whole)
            offset = moment.utcoffset()
            if moment.microsecond or (offset is not None and offset.microseconds):  # a backstop: nothing rounds
                return None
            seconds = round((moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp())
            made, places = Fraction(seconds) + Fraction(int(digits or 0), 10 ** len(digits)), len(digits)
        else:
            return None
    except (ValueError, OverflowError):  # unreadable; NaN and infinity among them
        return None
    return (made, places) if 0 <= made <= LATEST else None


def _made_since(created: tuple[Fraction, int | None] | None, before: Fraction) -> bool:
    """Whether a row's creation time is no earlier than `before`, compared exactly in the time's own
    unit, never truncated further (Aura's post-build review). A time in whole seconds can't say more
    than its second: the name was absent from a listing taken after `before`, so a row of that second
    is new."""
    if created is None:
        return False
    made, places = created
    if places is None:
        return made >= before
    scale = 10**places
    return made >= Fraction(math.floor(before * scale), scale)


def _device(entities: Any) -> str | None:
    """The whole disk of an attached image (`/dev/diskN`) from hdiutil's system-entities."""
    if not isinstance(entities, list):
        return None
    for entity in entities:
        entry = entity.get("dev-entry") if isinstance(entity, dict) else None
        found = _DISK.match(entry) if isinstance(entry, str) else None
        if found:
            return found.group(0)
    return None


def _pasted(path: Path) -> str:
    """A path inside a command the user will paste, quoted literally: Aura's home has a space in it,
    and a `$`, a backtick or a quote in a configured data folder must reach the command as it is
    (Aura's condition, 2026-12-11). Under the user's home it is written from "$HOME", the one thing
    the shell expands, and it does so before the command's own HOME is set: the text names no home
    folder and works unchanged in every copy of it."""
    try:
        return '"$HOME"/' + shlex.quote(str(path.relative_to(Path.home())))
    except ValueError:
        return shlex.quote(str(path))


class SandboxCalls:
    """The per-call sandbox of every session, in one namespace. Not wired to anything yet (S3)."""

    def __init__(self, data_dir: Path, *, sbx: str, audit: Any, runner: Runner = run_process,
                 clock: Clock | None = None, hdiutil: str = HDIUTIL, outcomes: Any = None,
                 lock_wait: float = LOCK_WAIT, notify: Callable[[str], None] | None = None):
        self.data_dir, self.sbx, self.audit, self.runner = data_dir, sbx, audit, runner
        self.clock, self.hdiutil, self.outcomes = clock or Clock(), hdiutil, outcomes
        self.lock_wait, self.notify = lock_wait, notify or (lambda message: None)
        self.home = data_dir / HOME
        self.sessions = data_dir / SESSIONS
        self.scratch_root = data_dir / SCRATCH
        self._lock = threading.Lock()  # the namespace's: one call, or recovery, at a time

    # ── the namespace ────────────────────────────────────────────────────────────────────────────

    @contextmanager
    def _held(self) -> Iterator[bool]:
        """The namespace lock, waited for up to lock_wait (and the wait said); yields whether it is held."""
        deadline = time.monotonic() + self.lock_wait
        waiting = f"Another sandbox call holds Aura's sandbox namespace; waiting up to {self.lock_wait:.0f} seconds."
        got = self._lock.acquire(blocking=False)
        told = not got  # the wait is said once, whichever lock it is for
        if told:
            self.notify(waiting)
            got = self._lock.acquire(timeout=self.lock_wait)
        handle, held = None, False
        try:
            if got:  # then the file lock, which every instance and process of the server shares
                self._ensure_home()
                handle = os.open(self.home / LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                while not held:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        held = True
                    except BlockingIOError:  # another server process holds it
                        if not told:
                            self.notify(waiting)
                            told = True
                        if time.monotonic() >= deadline:
                            break
                        time.sleep(POLL)
            yield held
        finally:
            if handle is not None:
                os.close(handle)  # releases the file lock
            if got:
                self._lock.release()

    def _env(self) -> dict[str, str]:
        return microvm.environment(self.home)

    def _run(self, argv: list[str], timeout: float, **kw: Any) -> Ran:
        is_sbx = argv[0] == self.sbx
        return self.runner(argv, env=self._env() if is_sbx else {"PATH": microvm.PATH}, timeout=timeout, **kw)

    def _out(self, argv: list[str], timeout: float = READ_LIMIT) -> str:
        """The standard output of a read that must succeed; anything else raises."""
        try:
            ran = self._run(argv, timeout)
        except OSError as error:
            raise MicroVMError(f"`{' '.join(argv[1:4])}` couldn't be started: {error}") from error
        if ran.code != 0:
            why = "it ran out of time" if ran.timed_out else (ran.stderr.strip() or ran.stdout.strip())[:200]
            raise MicroVMError(f"`{' '.join(a for a in argv[1:4] if a != '--no-input')}` failed: {why}")
        return ran.stdout

    def _record(self, event: str, **fields: Any) -> None:
        try:
            self.audit.record(event, **fields)
        except Exception:  # noqa: BLE001 — the audit log's trouble never changes what was done
            log.warning("couldn't record %s", event)

    # ── the journal ──────────────────────────────────────────────────────────────────────────────

    def _journal_path(self, session: str) -> Path:
        microvm.name_for(session)  # a session id, or it raises
        return self.sessions / session / JOURNAL

    def _write(self, journal: dict[str, Any], state: str, **fields: Any) -> None:
        """Record a state before the step it names: a temporary file, flushed, moved into place."""
        assert state in STATES
        journal.update(fields, state=state)
        path = self._journal_path(journal["session"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(JOURNAL + ".tmp")
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(journal, sort_keys=True))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)

    def _read(self, session: str) -> dict[str, Any] | None:
        path = self._journal_path(session)
        if not os.path.lexists(path):
            return None
        try:
            journal = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            journal = None
        if not self._well_formed(session, journal):
            # Unreadable evidence is never dropped: the namespace stays closed on it.
            return {"session": session, "state": "uncertain", "name": microvm.name_for(session),
                    "reason": "its journal couldn't be read", "unreadable": True}
        return journal

    def _well_formed(self, session: str, journal: Any) -> bool:
        """A journal cleanup can act on: its own session, name and scratch paths, and an id where its
        state says one was recorded. Anything else is evidence nobody can read, and is kept."""
        if not isinstance(journal, dict) or journal.get("session") != session:
            return False
        state = journal.get("state")
        if state not in STATES or journal.get("name") != microvm.name_for(session):
            return False
        if journal.get("image") != str(self.scratch_root / f"{session}.dmg") or journal.get("mount") != str(
                self.scratch_root / session):
            return False
        sandbox_id = journal.get("id")
        if state in WITH_ID and not (isinstance(sandbox_id, str) and sandbox_id):
            return False
        return sandbox_id is None or (isinstance(sandbox_id, str) and bool(sandbox_id))

    def journals(self) -> list[dict[str, Any]]:
        """Every session's journal: each one keeps the namespace closed to every session."""
        if not self.sessions.is_dir():
            return []
        found = []
        for folder in sorted(self.sessions.iterdir()):
            if microvm.SESSION.fullmatch(folder.name) and os.path.lexists(folder / JOURNAL):
                journal = self._read(folder.name)
                if journal is not None:
                    found.append(journal)
        return found

    # ── preflight ────────────────────────────────────────────────────────────────────────────────

    def _ensure_home(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.home, 0o700)

    def preflight(self) -> None:
        """Sign-in, secrets, the namespace's policy. Raises SandboxRefused; nothing is made."""
        try:
            self._ensure_home()
        except OSError as error:
            raise SandboxRefused(f"Aura's sbx home couldn't be made: {error}") from error
        try:
            ran = self._run(microvm.secrets_argv(self.sbx), READ_LIMIT)
        except OSError as error:
            raise SandboxRefused(f"sbx couldn't be started: {error}") from error
        if microvm.not_signed_in(ran.stdout, ran.stderr):
            raise self._signed_out()
        if ran.code != 0:
            raise SandboxRefused("sbx's stored secrets couldn't be listed, so no sandbox is started.")
        try:
            microvm.require_no_secrets(ran.stdout)
            if not (self.home / PRESET_DONE).exists():
                self._out(microvm.init_policy_argv(self.sbx))
                (self.home / PRESET_DONE).touch()
                self._record("microvm_preset_initialised", preset="deny-all")
            microvm.require_offline(self._out(microvm.policy_argv(self.sbx)))
        except (MicroVMError, OSError) as error:
            if microvm.not_signed_in(str(error), ""):  # measured: the policy commands say it, `secret ls` doesn't
                raise self._signed_out() from error
            raise SandboxRefused(str(error)) from error

    def _signed_out(self) -> SandboxRefused:
        """What to do about a home `sbx` calls not signed in: link the keychain, or sign in. The link
        comes first: without it `sbx login` can't save what it gets. A plain `sbx login` is enough
        after it, since Aura's home then reads the user's own login keychain."""
        if self.linked():
            return SandboxRefused("Docker Sandboxes isn't signed in. Run once in Terminal: sbx login")
        home, keychain = _pasted(self.home), _pasted(Path.home() / "Library/Keychains/login.keychain-db")
        link = " && ".join(f"HOME={home} security {verb} -d user -s {keychain}"
                           for verb in ("list-keychains", "default-keychain"))
        return SandboxRefused("Aura's sbx home has no keychain to read your Docker sign-in from. Run once in "
                              f"Terminal: {link}")

    def linked(self) -> bool:
        """Whether Aura's home names a default keychain and a search list: both commands ran, not one."""
        try:
            link = plistlib.loads((self.home / KEYCHAIN_LINK).read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError, ExpatError):  # XML cut short is an ExpatError
            return False
        return isinstance(link, dict) and bool(link.get("DefaultKeychain")) and bool(link.get("DLDBSearchList"))

    # ── one call ─────────────────────────────────────────────────────────────────────────────────

    def call(self, session: str, workspace: Path, command: str, stop: threading.Event | None = None,
             pull: Pull | None = None) -> CallResult:
        """Create a sandbox, set it up, prove it, run one command in it as the plain user, and remove
        it. Returns only when cleanup has ended. With `pull` (S5), the server pulls that image by its
        digest through a window it opens, proves, closes and proves again before the command runs, and
        the command runs with Docker inside (the elevated profile, still without sudo)."""
        name = microvm.name_for(session)
        if pull is not None:
            try:
                pull.pinned  # noqa: B018 — a tag with no allowed digest, or a digest swapped, makes nothing
            except MicroVMError as error:
                self._record("microvm_call_refused", session=session, reason=str(error)[:300])
                return CallResult(None, str(error), "nothing was made")
        with self._held() as held:
            if not held:
                self._record("microvm_call_refused", session=session, reason="namespace busy")
                return CallResult(None, f"Another sandbox call held Aura's namespace for {self.lock_wait:.0f} "
                                        "seconds; this one was refused. Try again.", "nothing was made")
            if open_journals := self.journals():
                first = open_journals[0]
                reason = first.get("reason") or f"its last call is still '{first['state']}'"
                self._record("microvm_call_refused", session=session, held_by=first["session"], reason=reason)
                return CallResult(None, f"The sandbox tool is closed: session {first['session']}'s sandbox "
                                        f"isn't cleaned up ({reason}). The user can press Check again in the HOL Terminal "
                                        "once it is.", "nothing was made")
            try:
                self.preflight()
            except SandboxRefused as error:
                self._record("microvm_call_refused", session=session, reason=str(error)[:300])
                return CallResult(None, str(error), "nothing was made")
            journal: dict[str, Any] = {"session": session, "name": name,
                                       "image": str(self.scratch_root / f"{session}.dmg"),
                                       "mount": str(self.scratch_root / session)}
            outcome, message = None, ""
            try:
                outcome, message = self._steps(journal, workspace, command, stop, pull)
            except Exception as error:  # noqa: BLE001 — every way out of the steps ends in cleanup
                message = f"The sandbox call stopped before the command ran: {error}"
                self._record("microvm_call_failed", session=session, reason=str(error)[:300])
            report = self._cleanup_locked(session)
            if outcome is not None and self.outcomes is not None:
                code = f", exit {outcome.exit_code}" if outcome.ran else ""
                try:
                    who = f"neo:{session}" if re.fullmatch(r"h-[0-9a-f]{8}", str(session)) else None  # T4i-2: the session's line
                    self.outcomes.record("microvm-run", name, f"{outcome.kind}{code}; cleanup: {report}", holder=who)
                except Exception:  # noqa: BLE001 — the outcome log never changes the call
                    log.warning("the outcome log couldn't take a microvm run")
            return CallResult(outcome, message, report)

    def _steps(self, journal: dict[str, Any], workspace: Path, command: str,
               stop: threading.Event | None, pull: Pull | None = None) -> tuple[Outcome | None, str]:
        name, image, mount = journal["name"], Path(journal["image"]), Path(journal["mount"])

        def halt() -> None:  # a Stop pressed before the run is seen between steps
            if stop is not None and stop.is_set():
                raise _Stop("the user pressed Stop")

        halt()
        # 2. Scratch: a bounded image, attached where the first (writable) mount is.
        self._write(journal, "preparing")
        self.scratch_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mount.mkdir(exist_ok=True)
        self._out([self.hdiutil, "create", "-quiet", "-size", SCRATCH_SIZE, "-fs", "APFS", "-volname",
                   "aura-scratch", str(image)], SCRATCH_LIMIT)
        attached = self._out([self.hdiutil, "attach", "-plist", "-nobrowse", "-mountpoint", str(mount), str(image)],
                             SCRATCH_LIMIT)
        try:
            device = _device(plistlib.loads(attached.encode()).get("system-entities"))
        except (plistlib.InvalidFileException, ValueError, AttributeError):
            device = None
        if device is None:
            raise _Stop("the scratch image's device couldn't be read")  # cleanup finds it by its path
        self._write(journal, "attached", device=device)
        # 3. Create: a free name, shown by a listing taken after `before`, then exactly one new row of it.
        halt()
        before_ns = self.clock.now_ns()  # exact: compared with times given to the nanosecond
        before = before_ns / 1_000_000_000
        if name in microvm.ours(self._out(microvm.list_argv(self.sbx))):
            raise _Stop(f"a sandbox named {name} already exists, and it is never adopted")
        self._write(journal, "creating", before=before)
        try:
            ran = self._run(microvm.create_argv(self.sbx, name, mount, workspace), CREATE_LIMIT)
        except OSError as error:
            raise _Stop(f"sbx create couldn't be started: {error}") from error
        if ran.code != 0:
            raise _Stop("sbx create failed" + (" (out of time)" if ran.timed_out else f": {ran.stderr.strip()[:200]}"))
        listing = self._out(microvm.list_argv(self.sbx))
        row = microvm.ours(listing).get(name)  # validates every row; two of one name raise
        if row is None:
            raise _Stop("sbx create exited 0 but no sandbox of the name is listed")
        made = _created_at(next(r for r in json.loads(listing) if r.get("name") == name).get("created_at"))
        if made is None:
            raise _Stop("the listed sandbox's creation time couldn't be read, so it isn't taken as this call's")
        if not _made_since(made, Fraction(before_ns, 1_000_000_000)):
            raise _Stop("the listed sandbox wasn't made by this call (its creation time is earlier)")
        self._write(journal, "created", id=row["id"])
        self._record("microvm_created", session=journal["session"], name=name, id=row["id"])
        # 4. Ready: ownership and both policies; setup; the sudo probe.
        self._prove(name, row["id"])
        halt()
        setup = self._run(microvm.setup_argv(self.sbx, name), SETUP_LIMIT)
        if setup.code != 0:
            raise _Stop("the sandbox's setup run failed")
        mark = microvm.new_mark()
        probe_ran = self._run(microvm.exec_argv(self.sbx, name, workspace, microvm.SUDO_PROBE), SETUP_LIMIT,
                              stdin=microvm.stdin_for(mark))
        probe = microvm.outcome(probe_ran.code, probe_ran.stdout, probe_ran.stderr, mark, probe_ran.timed_out)
        if not microvm.sudo_denied(probe):
            raise _Stop("the sandbox couldn't be shown to refuse sudo")
        self._write(journal, "ready")
        # S5: the pull window, closed and proved closed before anything of the agent's runs.
        if pull is not None and (failed := self._window(journal, pull, halt, stop)) is not None:
            return None, failed
        # 5. Run.
        self._prove(name, row["id"])
        halt()
        self._write(journal, "running")
        mark = microvm.new_mark()
        ran = self._run(microvm.exec_argv(self.sbx, name, workspace, command, elevated=pull is not None), RUN_LIMIT,
                        stdin=microvm.stdin_for(mark), stop=stop)
        result = microvm.outcome(ran.code, ran.stdout, ran.stderr, mark, ran.timed_out, ran.cancelled)
        # 6. After the run: both policies once more, or the result is withheld.
        try:
            self._policies(name, POLICY_LIMIT)
        except MicroVMError as error:
            self._record("microvm_run_void", session=journal["session"], name=name, reason=str(error)[:300])
            return None, ("The run is void: the sandbox's policy couldn't be shown to be offline after the command "
                          f"ran ({error}). Its result is withheld.")
        self._record("microvm_run", session=journal["session"], name=name, kind=result.kind, exit=result.exit_code)
        return result, result.kind

    # ── S5: the pull window ──────────────────────────────────────────────────────────────────────

    def _window(self, journal: dict[str, Any], pull: Pull, halt: Callable[[], None],
                stop: threading.Event | None) -> str | None:
        """Open the window, prove it, pull, and close it whatever happened, proving both reads offline
        again. None when the image is in and the window is shown closed; otherwise why nothing runs. A
        window not shown closed raises, so the call's cleanup removes the sandbox and, with it, every
        rule scoped to it, and the namespace is proved offline before the journal goes (condition 1)."""
        name, session = journal["name"], journal["session"]
        self._write(journal, "pulling", digest=pull.pinned, window=True)  # before the allow: a crash recovers it
        baseline = self._log_counts(name)
        ids: dict[str, str] | None = None
        pulled: Ran | None = None
        try:
            halt()
            try:
                opened = self._run(microvm.pull_window_argv(self.sbx, name), WINDOW_LIMIT)
            except OSError as error:
                raise _Stop(f"the pull window couldn't be opened: {error}") from error
            if opened.code != 0:
                raise _Stop("the pull window couldn't be opened" + (" (out of time)" if opened.timed_out else ""))
            ids = self._prove_window(name)
            self._write(journal, "pulling", rules=list(ids.values()))
            self._record("microvm_window_opened", session=session, name=name, rules=list(ids.values()))
            halt()
            pulled = self._run(microvm.pull_argv(self.sbx, name, pull.ref, pull.digest), PULL_LIMIT, stop=stop)
            self._record("microvm_pull", session=session, name=name, image=pull.pinned,
                         outcome="pulled" if pulled.code == 0 else "timed out" if pulled.timed_out
                         else "stopped" if pulled.cancelled else f"exit {pulled.code}")
        finally:
            closed = self._close_window(journal, ids)
            self._record_network(journal, baseline)
        if not closed:
            raise _Stop("the pull window couldn't be shown closed, so nothing runs and the sandbox is removed")
        self._write(journal, "ready", window=False)
        if pulled is not None and pulled.code == 0:
            if pull.ref.tagged is None:
                return None
            halt()  # code review, finding 1: his command runs the image by the name he asked for
            tagged = self._run(microvm.tag_argv(self.sbx, name, pull.ref, pull.digest), WINDOW_LIMIT, stop=stop)
            if tagged.code == 0:
                self._record("microvm_image_tagged", session=session, name=pull.ref.tagged, image=pull.pinned)
                return None
            return (f"{pull.pinned} was pulled but couldn't be named {pull.ref.tagged}, "
                    "so the command didn't run.")
        why = ("it ran out of time" if pulled is not None and pulled.timed_out else
               "it was stopped" if pulled is not None and pulled.cancelled else
               f"it failed: {(pulled.stderr.strip() or pulled.stdout.strip())[:200]}" if pulled is not None else
               "it didn't start")
        return f"The pull of {pull.pinned} didn't complete ({why}), so the command didn't run."

    def _prove_window(self, name: str) -> dict[str, str]:
        """The window's three rule ids, from both reads, which must agree (M1: the namespace's read
        shows the scoped rules too)."""
        inside = microvm.require_pull_window(self._out(microvm.policy_argv(self.sbx, name)), name)
        whole = microvm.require_pull_window(self._out(microvm.policy_argv(self.sbx)), name)
        if inside != whole:
            raise MicroVMError("The sandbox's and the namespace's reads of the window disagree.")
        return inside

    def _close_window(self, journal: dict[str, Any], ids: dict[str, str] | None) -> bool:
        """Remove each proved rule by its id (with --force, M2), then prove both reads offline. Never
        raises. Without proved ids nothing is removed by guess: False, and the sandbox goes instead."""
        name, session = journal["name"], journal["session"]
        if ids is None:
            self._record("microvm_window_closed", session=session, name=name, proved=False,
                         reason="its rules weren't proved, so the sandbox is removed instead")
            return False
        try:
            for rule_id in ids.values():
                try:
                    self._run(microvm.close_window_argv(self.sbx, name, rule_id), WINDOW_LIMIT)
                except OSError:
                    pass  # the proof below decides
            self._policies(name, READ_LIMIT)
        except Exception as error:  # noqa: BLE001 — any failure is an unproved close
            self._record("microvm_window_closed", session=session, name=name, proved=False, reason=str(error)[:300])
            return False
        self._record("microvm_window_closed", session=session, name=name, proved=True)
        return True

    def _log_counts(self, name: str) -> dict[tuple[str, str], int] | None:
        try:
            return microvm.policy_log_counts(self._out(microvm.policy_log_argv(self.sbx, name), WINDOW_LIMIT), name)
        except (MicroVMError, OSError):
            return None

    def _record_network(self, journal: dict[str, Any], baseline: dict[tuple[str, str], int] | None) -> None:
        """What the window let through and blocked: the log's difference from the baseline, or the whole
        log labelled cumulative (condition 2). Never raises."""
        name = journal["name"]
        after = self._log_counts(name)
        if after is None:
            self._record("microvm_network", session=journal["session"], name=name, unreadable=True)
            return
        self._record("microvm_network", session=journal["session"], name=name,
                     **microvm.policy_log_difference(baseline, after))

    def _policies(self, name: str, timeout: float = READ_LIMIT) -> None:
        microvm.require_offline(self._out(microvm.policy_argv(self.sbx), timeout))
        microvm.require_offline(self._out(microvm.policy_argv(self.sbx, name), timeout))

    def _prove(self, name: str, sandbox_id: str) -> None:
        if microvm.owned(self._out(microvm.list_argv(self.sbx)), name, sandbox_id) is None:
            raise _Stop(f"the sandbox {name} is no longer listed")
        self._policies(name)

    # ── cleanup, for every way out ───────────────────────────────────────────────────────────────

    def cleanup(self, session: str, by_user: bool = False) -> str:
        """Run the one cleanup for a session's journal, under the namespace lock."""
        with self._held() as held:
            return self._cleanup_locked(session, by_user) if held else "not run: the namespace is busy"

    def recover(self) -> dict[str, str]:
        """At server start, before any call: cleanup for every journal found. `uncertain` is left."""
        with self._held() as held:  # the file lock too: another server may be in a call (Aura's post-build review)
            if not held:
                return {journal["session"]: "not run: the namespace is busy" for journal in self.journals()}
            return {journal["session"]: self._cleanup_locked(journal["session"]) for journal in self.journals()}

    def check_again(self, session: str) -> str:
        """The terminal's "Check again": the same proof, an `uncertain` journal included."""
        return self.cleanup(session, by_user=True)

    def _cleanup_locked(self, session: str, by_user: bool = False) -> str:
        try:
            return self._cleanup_steps(session, by_user)
        except Exception as error:  # noqa: BLE001 — cleanup reports, it never raises: the journal stays
            self._record("microvm_cleanup_retained", session=session, reason=str(error)[:300])
            return f"kept: cleanup couldn't go on ({error})"

    def _cleanup_steps(self, session: str, by_user: bool) -> str:
        journal = self._read(session)
        if journal is None:
            return "nothing was made"
        if journal.get("unreadable"):
            return "kept: the journal couldn't be read, so nothing is cleaned automatically"
        state, name = journal["state"], journal["name"]
        if state == "uncertain" and not by_user:
            return f"kept: {journal.get('reason', 'uncertain')}"
        if state == "creating" or (state == "uncertain" and not journal.get("id")):
            kept = self._resolve_create(journal)
        elif state in WITH_ID or state == "uncertain":
            kept = self._remove(journal)
        else:  # preparing, attached: no sandbox was asked for
            kept = None
        if kept is not None:
            return kept
        if journal.get("window"):  # S5: the sandbox took its scoped rules with it, or the namespace says not
            try:
                microvm.require_offline(self._out(microvm.policy_argv(self.sbx)))
            except MicroVMError as error:
                return self._uncertain(journal, f"the pull window's rules may outlive the sandbox ({error})")
        if (kept := self._clean_scratch(journal)) is not None:
            return kept
        try:
            self._journal_path(session).unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            return f"kept: the journal couldn't be deleted ({error})"
        self._record("microvm_cleaned", session=session, name=name, was=state)
        return "removed"

    def _listing(self) -> dict[str, dict[str, str]] | None:
        """The listing of Aura's sandboxes, or None when it couldn't be read."""
        try:
            return microvm.ours(self._out(microvm.list_argv(self.sbx)))
        except MicroVMError:
            return None

    def _gone(self, name: str) -> bool:
        """Two readable listings, GONE_GAP apart, neither showing the name."""
        first = self._listing()
        if first is None or name in first:
            return False
        self.clock.sleep(GONE_GAP)
        second = self._listing()
        return second is not None and name not in second

    def _uncertain(self, journal: dict[str, Any], reason: str) -> str:
        """Keep the journal as `uncertain`. No removal is suggested: only a listing that has just
        shown the recorded id makes a sandbox Aura's to remove (Aura's round 2)."""
        self._write(journal, "uncertain", reason=reason)
        self._record("microvm_cleanup_retained", session=journal["session"], name=journal["name"], reason=reason)
        return f"kept: {reason}"

    def _rm_hint(self, name: str, sandbox_id: str) -> str:
        """Removal by hand, tied to the id: by the time it is read, the name may be someone else's."""
        home = _pasted(self.home)
        return (f"; it was Aura's (id {sandbox_id} was listed). If `HOME={home} sbx ls` still shows {name} "
                f"with id {sandbox_id}, remove it with: HOME={home} sbx rm --force {name}")

    def _resolve_create(self, journal: dict[str, Any]) -> str | None:
        """An unresolved create: absence counts only after Aura's daemon was restarted. The journal
        keeps `creating` until this succeeds; a row of the name is never adopted or removed."""
        name = journal["name"]
        try:
            ran = self._run(microvm.daemon_restart_argv(self.sbx), RESTART_LIMIT)
            restarted = ran.code == 0
        except OSError:
            restarted = False
        self._record("microvm_daemon_restart", session=journal["session"], ok=restarted)
        if not restarted:
            return "kept: an unresolved create, and Aura's sandbox daemon couldn't be restarted"
        for number, which in enumerate(("the listing after the daemon restart", "the second listing")):
            if number:
                self.clock.sleep(GONE_GAP)
            listing = self._listing()
            if listing is None:
                return f"kept: an unresolved create, and {which} couldn't be read"
            if name in listing:
                return self._uncertain(journal, f"a sandbox named {name} appeared after an unresolved create; "
                                                "it is not Aura's to adopt or remove")
        return None

    def _remove(self, journal: dict[str, Any]) -> str | None:
        """The sandbox part when the journal holds an id: remove the row with that id and confirm it
        gone, or accept two listings without the name. None when it is gone."""
        name, sandbox_id = journal["name"], journal["id"]
        listing = self._listing()
        if listing is None:
            return self._uncertain(journal, "the listing couldn't be read, so the sandbox can't be told from another")
        row = listing.get(name)
        if row is None:
            self.clock.sleep(GONE_GAP)
            again = self._listing()
            if again is None:
                return self._uncertain(journal, "the second listing couldn't be read, so the sandbox's absence "
                                                "isn't shown")
            if name not in again:
                return None  # already gone: a valid end for a sandbox Aura owned
            return self._uncertain(journal, "the sandbox was missing from one listing and not the next")
        if row["id"] != sandbox_id:
            return self._uncertain(journal, f"a sandbox named {name} is listed with another id than Aura recorded")
        self._write(journal, "removing")
        try:
            self._run(microvm.remove_argv(self.sbx, name), REMOVE_LIMIT)
        except OSError:
            pass  # confirmed below either way
        if self._gone(name):
            self._record("microvm_removed", session=journal["session"], name=name, id=sandbox_id)
            return None
        report = self._fallback_stop(name, sandbox_id)
        self._record("microvm_removal_unconfirmed", session=journal["session"], name=name, report=report)
        return f"kept: the removal couldn't be confirmed; {report}"

    def _fallback_stop(self, name: str, sandbox_id: str) -> str:
        """Stop the sandbox only when exactly one row of the name with the recorded id is listed, then
        list once and say what is known. A single listing never says "removed"."""
        listing = self._listing()
        if listing is None:
            return "unknown: the listing couldn't be read, so nothing was stopped"
        row = listing.get(name)
        if row is None:
            return "unknown: the sandbox was missing from one listing only"
        if row["id"] != sandbox_id:
            return "unknown: the name is listed with another id, so nothing was stopped"
        try:
            self._run(microvm.stop_argv(self.sbx, name), REMOVE_LIMIT)
        except OSError:
            pass
        after = self._listing()
        if after is None:
            return "unknown: the listing after the stop couldn't be read"
        row = after.get(name)
        if row is None or row["id"] != sandbox_id:
            return "unknown: one listing after the stop doesn't show the sandbox, which proves nothing"
        status = row["status"].casefold()
        if status == "running":
            return "still listed as running" + self._rm_hint(name, sandbox_id)
        if status == "stopped":
            return "stopped but not removed" + self._rm_hint(name, sandbox_id)
        shown = "".join(c if c.isprintable() else "?" for c in row["status"][:40])
        return f"unknown: the sandbox is listed with status '{shown}'"  # it may be mid-change: no force-remove

    def _clean_scratch(self, journal: dict[str, Any]) -> str | None:
        """Detach the image if it is attached (looked up by its path), delete it, remove the mount
        folder. Each part may already be done. None when all three are."""
        image, mount = Path(journal["image"]), Path(journal["mount"])
        for attempt in range(3):  # list, detach; at most twice; the last pass only lists
            devices = self._attached(image)
            if devices is None:
                return "kept: the attached disk images couldn't be listed"
            if not devices:
                break
            if attempt == 2:
                return "kept: the scratch image couldn't be detached"
            for device in devices:
                try:
                    self._run([self.hdiutil, "detach", device], SCRATCH_LIMIT)
                except OSError:
                    pass
        try:
            image.unlink(missing_ok=True)
            if os.path.lexists(mount):
                mount.rmdir()
        except OSError as error:
            return f"kept: the scratch couldn't be removed ({error})"
        return None

    def _attached(self, image: Path) -> list[str] | None:
        """The devices of the image at that path, as `hdiutil info` lists them, or None."""
        try:
            info = plistlib.loads(self._out([self.hdiutil, "info", "-plist"], SCRATCH_LIMIT).encode())
        except (MicroVMError, plistlib.InvalidFileException, ValueError):
            return None
        images = info.get("images") if isinstance(info, dict) else None
        if not isinstance(images, list):
            return None
        wanted = os.path.realpath(image)
        devices = []
        for entry in images:  # an entry that can't be read might be this image: then nothing is known
            if not isinstance(entry, dict) or not isinstance(entry.get("image-path"), str):
                return None
            if os.path.realpath(entry["image-path"]) == wanted:
                devices.append(_device(entry.get("system-entities")) or "")
        if "" in devices:
            return None  # attached, but its device can't be read
        return devices
