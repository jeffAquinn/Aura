"""The pipe the Windows app holds, and Aura's keys through it (the Windows design, section 5).

On Windows the keys live in Credential Manager, held by the app. The server runs in a WSL2 distro
with interop off, so it can't reach Windows by itself: it asks the app over the pipe the app already
holds, the one the token came down and `AURA_READY` goes up.

- **The pipe moves first.** A child process inherits descriptors 0 and 1, and most of the server's
  subprocess calls don't set them. So before anything else `take_over` copies both to private
  descriptors that no child inherits and points 0 and 1 at /dev/null. A child that reads 0 or writes
  1 gets nothing, and what the server itself prints never reaches the app.
- **A frame is one line:** `AURA_FRAME <kind> <bytes> <json>`. The count is of the JSON's bytes, and
  the JSON is ASCII (anything else escaped), so it has no line break. A line that isn't a whole
  frame of a known kind is ignored, by both ends: `AURA_READY` and a stray line can't be read as one.
- **The server asks, the app answers.** An ask is `get`, `set` or `delete` of one of Aura's own
  names, with an id; the answer carries the same id. A frame has a size limit, and an ask that isn't
  answered in time fails: no key, and nothing stored.
- **Closing the pipe still stops the server.** The reader here is the one that sees the end of the
  app's side, in place of the thread that read standard input to its end.

Nothing here writes a value to a log, and an error names the key, never its value.
"""

from __future__ import annotations

import json
import logging
import os
import secrets as random
import select
import sys
import threading
import time
from typing import Any, BinaryIO

from aura.secrets import SecretError

log = logging.getLogger(__name__)

PREFIX = b"AURA_FRAME"
ASK, ANSWER = "ask", "answer"
KINDS = (ASK, ANSWER)
MAX_FRAME_BYTES = 65_536  # of a frame's JSON: several times the largest thing Aura keeps (a sign-in's tokens)
MAX_LINE_BYTES = MAX_FRAME_BYTES + 64  # the JSON and what stands before it
ANSWER_SECONDS = 10.0  # Credential Manager answers in milliseconds; past this the app isn't there to answer
GONE_AFTER = 3  # asks in a row with no answer before the app counts as gone


class AppStoreError(SecretError):
    """The app's store couldn't be asked, or didn't answer. Never carries a value."""


def frame(kind: str, payload: dict[str, Any]) -> bytes:
    """One frame's line. Raises ValueError for a kind that isn't one, or a payload over the limit."""
    if kind not in KINDS:
        raise ValueError("not a kind of frame")
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(body) > MAX_FRAME_BYTES:
        raise ValueError("too large for a frame")
    return PREFIX + f" {kind} {len(body)} ".encode("ascii") + body + b"\n"


def read_frame(line: bytes) -> tuple[str, dict[str, Any]] | None:
    """(kind, payload) of a line that is a whole frame, or None for anything else: another line the
    other end wrote, a frame cut short, a count that isn't the JSON's, or JSON that isn't an object."""
    parts = line.rstrip(b"\r\n").split(b" ", 3)
    if len(parts) != 4 or parts[0] != PREFIX:
        return None
    try:
        kind, count, body = parts[1].decode("ascii"), int(parts[2].decode("ascii")), parts[3]
        if kind not in KINDS or not parts[2].isdigit() or count != len(body) or count > MAX_FRAME_BYTES:
            return None
        payload = json.loads(body.decode("ascii"))
    except (ValueError, RecursionError):
        return None
    return (kind, payload) if isinstance(payload, dict) else None


class AppPipe:
    """The two ends of the app's pipe, once they are the server's alone. One thread reads; any
    thread may ask."""

    def __init__(self, inward: BinaryIO, outward: BinaryIO, answer_seconds: float = ANSWER_SECONDS):
        self._in, self._out = inward, outward
        self.answer_seconds = answer_seconds
        self.closed = threading.Event()  # the app's side ended: the app quit or crashed
        self._write = threading.Lock()
        self._lock = threading.Lock()
        self._waiting: dict[str, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self._reader: threading.Thread | None = None
        self._cut = False  # the last send stopped part-way: the app holds the start of a line
        self._unanswered = 0  # asks in a row that couldn't be sent or got no answer in time

    def first_line(self) -> str:
        """The line the app writes before anything else: the token. Read before `start`."""
        return self._in.readline(MAX_LINE_BYTES).decode("utf-8", "replace").strip()

    def start(self) -> None:
        self._reader = threading.Thread(target=self._read, name="aura-app-pipe", daemon=True)
        self._reader.start()

    def say(self, line: str) -> None:
        """A plain line for the app, as `AURA_READY port=N` is. Not a frame."""
        self._send(line.encode("utf-8") + b"\n")

    def ask(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send an ask and wait for its answer. Raises AppStoreError when the app has gone, when the
        ask can't be sent, and when no answer comes in time."""
        if self.closed.is_set():
            raise AppStoreError("The app has gone, so its store can't be asked.")
        ask_id = random.token_hex(8)
        arrived, box = threading.Event(), []
        with self._lock:
            self._waiting[ask_id] = (arrived, box)
        try:
            if self.closed.is_set():  # it went between the look above and the waiting: nobody would wake this ask
                raise AppStoreError("The app has gone, so its store can't be asked.")
            try:
                self._send(frame(ASK, {**payload, "id": ask_id}))
            except ValueError as e:
                raise AppStoreError("That is too large for the app's store.") from e
            except OSError as e:
                self._missed()
                raise AppStoreError("The app's store couldn't be asked.") from e
            if not arrived.wait(self.answer_seconds) or not box:
                gone = self.closed.is_set()
                if not gone:
                    self._missed()
                raise AppStoreError("The app went before it answered for Aura's keys." if gone
                                    else "The app didn't answer for Aura's keys in time.")
            with self._lock:
                self._unanswered = 0
            return box[0]
        finally:
            with self._lock:
                self._waiting.pop(ask_id, None)

    def _missed(self) -> None:
        """An ask went unsent or unanswered. After GONE_AFTER in a row the app counts as gone, as if
        it had closed the pipe: every later ask fails at once and the server stops, as it does when
        the app quits. A stuck app can't hold key reads up for ever, ten seconds at a time (Aura's
        ruling C on packet 37)."""
        with self._lock:
            self._unanswered += 1
            if self._unanswered < GONE_AFTER:
                return
            self.closed.set()
            for arrived, _ in self._waiting.values():
                arrived.set()

    def _send(self, data: bytes) -> None:
        """Write a whole line within the time an answer is given, or raise TimeoutError (an OSError).

        An app that has stopped reading fills the pipe, and a plain write would then wait for ever
        with the lock held, and every later read of a key behind it (code review, 2026-12-31). A
        send that stops part-way leaves the start of a line with the app, so the next send ends
        that line first: the app passes over the broken line and reads the next one whole.
        """
        limit = time.monotonic() + self.answer_seconds
        if not self._write.acquire(timeout=self.answer_seconds):
            raise TimeoutError("The app isn't reading, so nothing could be sent to it in time.")
        try:
            try:
                descriptor = self._out.fileno()
            except (AttributeError, OSError, ValueError):  # a stand-in with no descriptor: written as it was
                self._out.write(data)
                self._out.flush()
                return
            self._out.flush()
            os.set_blocking(descriptor, False)
            left = memoryview(b"\n" + data if self._cut else data)
            while left:
                wait = limit - time.monotonic()
                if wait <= 0 or not select.select([], [descriptor], [], wait)[1]:
                    raise TimeoutError("The app isn't reading, so nothing could be sent to it in time.")
                try:
                    sent = os.write(descriptor, left)
                except BlockingIOError:
                    continue
                self._cut = True  # until the whole line has gone
                left = left[sent:]
            self._cut = False
        finally:
            self._write.release()

    def _read(self) -> None:
        try:
            while line := self._in.readline(MAX_LINE_BYTES):
                if not line.endswith(b"\n"):  # longer than any frame: let the rest of it go by
                    while (rest := self._in.readline(MAX_LINE_BYTES)) and not rest.endswith(b"\n"):
                        pass
                    continue
                found = read_frame(line)
                if found is None or found[0] != ANSWER:
                    continue  # not for the server: ignored, whatever it is
                with self._lock:
                    waiting = self._waiting.get(str(found[1].get("id", "")))
                if waiting is not None and not waiting[1]:  # the first answer to an ask is the answer
                    waiting[1].append(found[1])
                    waiting[0].set()
        except (OSError, ValueError):  # the descriptor was closed under the reader: the same as its end
            pass
        finally:
            self.closed.set()
            with self._lock:
                for arrived, _ in self._waiting.values():
                    arrived.set()  # nobody is left to answer: each ask fails now and not at its limit


class AppStore:
    """Aura's keys in the app's store: a keyring backend's three calls, as Secrets uses them, each an
    ask over the pipe. The service name stays here: the app keeps Aura's names in a place of its own
    and takes no other."""

    def __init__(self, pipe: AppPipe):
        self.pipe = pipe

    def _ask(self, op: str, name: str, **more: str) -> dict[str, Any]:
        answer = self.pipe.ask({"op": op, "name": name, **more})
        if answer.get("ok") is not True:
            raise AppStoreError(f"The app refused to {op} the key {name!r}.")
        return answer

    def get_password(self, service: str, name: str) -> str | None:
        value = self._ask("get", name).get("value")
        if value is not None and not isinstance(value, str):
            raise AppStoreError(f"The app's answer for the key {name!r} wasn't a value.")
        return value

    def set_password(self, service: str, name: str, value: str) -> None:
        self._ask("set", name, value=value)

    def delete_password(self, service: str, name: str) -> None:
        if self._ask("delete", name).get("found") is not True:
            raise KeyError(name)  # an error for a name it doesn't hold, as a backend's own


class NotTheApp(Exception):
    """What is at the other end of standard input or output is a terminal, not the app's pipe."""


def _keep_to_itself() -> None:
    """Mark this process as one whose descriptors no other process of the same user may open through
    /proc (PR_SET_DUMPABLE off: Linux then gives /proc/<pid>/fd to root). Without it a child could
    open the private pipe by its number there. Nothing is lost that Aura uses: a core dump would
    hold keys in any case."""
    if not sys.platform.startswith("linux"):
        return
    import ctypes

    if ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) != 0:  # 4 is PR_SET_DUMPABLE
        raise OSError(ctypes.get_errno(), "This process couldn't be closed to others of the same user (prctl).")


def take_over() -> AppPipe:
    """Make the pipe on descriptors 0, 1 and 2 the server's alone. Each is copied to a private
    descriptor, which no child process inherits (PEP 446), and 0, 1 and 2 are pointed at /dev/null:
    a child process reads nothing of the app's, and nothing it writes goes up to the app. The
    server's own errors still go up, through `sys.stderr`, until `errors_to` moves them to the log.
    Call it once, before anything is read from standard input or a child process is started."""
    if os.isatty(0) or os.isatty(1):
        # Started by hand: every ask, and a key being set with it, would be written on the terminal.
        raise NotTheApp("The app's store for keys is asked over the pipe the app starts the server with. "
                        "This was started from a terminal, so there is no app to ask.")  # fmt: skip
    _keep_to_itself()
    sys.stdout.flush()
    sys.stderr.flush()
    inward, outward, errors = os.dup(0), os.dup(1), os.dup(2)
    null = os.open(os.devnull, os.O_RDWR)
    try:
        for descriptor in (0, 1, 2):
            os.dup2(null, descriptor)
    finally:
        os.close(null)
    sys.stderr = os.fdopen(errors, "w", buffering=1, encoding="utf-8", errors="backslashreplace")
    return AppPipe(os.fdopen(inward, "rb"), os.fdopen(outward, "wb"))


def errors_to(path: os.PathLike[str] | str) -> None:
    """Point descriptor 2, and the descriptor under the server's own error stream, at the server's log, once the app has
    been told the server is ready. Before that the server's errors carry the reason a start failed,
    which the app shows; a child process's never went up."""
    target = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        sys.stderr.flush()
        os.dup2(target, 2)
        # The stream stays the one it was, on a descriptor that is now the log's: a log handler made
        # before this holds that stream and keeps writing. Nothing of the server's holds the app's
        # error pipe any more, so the app's end sees that nothing more comes.
        try:
            private = sys.stderr.fileno()
        except (OSError, ValueError, AttributeError):  # a stand-in with no descriptor: it has none to move
            private = 2
        if private != 2:
            os.dup2(target, private, inheritable=False)
    finally:
        os.close(target)


def start_from_app() -> tuple[str, AppPipe]:
    """The server's first step when the app started it with its store named: take the pipe, read the
    token, and make the app's store the one this process keeps Aura's keys in. Returns the token and
    the pipe, whose `closed` is set when the app goes."""
    from aura import secrets

    pipe = take_over()
    token = pipe.first_line()
    secrets.install_app_store(AppStore(pipe))
    pipe.start()
    return token, pipe
