"""Aura's keys through the Windows app's pipe (the Windows design, section 5; Aura's conditions on
revision 2). Synthetic values only.

On Windows the keys are in Credential Manager, held by the app, and the server asks for them over the
pipe the app started it with. The conditions: the pipe moves to private descriptors before anything
else, so no child process can read or write it; a frame carries its kind and its length and anything
else is ignored; an ask that isn't answered in time fails closed; and the end of the pipe still
stops the server. The app's side is C# (windows/Aura.Client) and is held to the same lines by
contract/pipe/v1.json, which both test suites read."""

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from aura import app_pipe
from aura import secrets as store
from aura.app_pipe import (
    ANSWER,
    ASK,
    AppPipe,
    AppStore,
    AppStoreError,
    frame,
    read_frame,
)
from aura.secrets import SecretError, Secrets

ROOT = Path(__file__).resolve().parents[1]
RECORDED = json.loads((ROOT / "contract/pipe/v1.json").read_text())


class App:
    """The app's end of the pipe: reads what the server writes and answers asks from a dict, as the
    app answers from Credential Manager."""

    def __init__(self, answer_seconds=5.0, answers=True):
        to_server, self.to_server = os.pipe()
        self.from_server, from_server = os.pipe()
        self.pipe = AppPipe(os.fdopen(to_server, "rb"), os.fdopen(from_server, "wb"), answer_seconds)
        self.keys: dict[str, str] = {}
        self.seen: list[bytes] = []
        self.answers = answers
        self.pipe.start()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        with os.fdopen(self.from_server, "rb") as lines:
            for line in lines:
                self.seen.append(line)
                found = read_frame(line)
                if found is None or found[0] != ASK or not self.answers:
                    continue
                ask = found[1]
                reply = {"id": ask["id"], "ok": True}
                if ask["op"] == "get":
                    reply["value"] = self.keys.get(ask["name"])
                elif ask["op"] == "set":
                    self.keys[ask["name"]] = ask["value"]
                elif ask["op"] == "delete":
                    reply["found"] = self.keys.pop(ask["name"], None) is not None
                else:
                    reply["ok"] = False
                self.write(frame(ANSWER, reply))

    def write(self, data: bytes):
        os.write(self.to_server, data)

    def close(self):
        os.close(self.to_server)


def test_a_frame_is_one_line_with_its_kind_and_its_length():
    line = frame(ASK, {"op": "get", "name": "anthropic_api_key", "id": "0123456789abcdef"})
    body = b'{"op":"get","name":"anthropic_api_key","id":"0123456789abcdef"}'
    assert line == b"AURA_FRAME ask %d " % len(body) + body + b"\n"
    assert read_frame(line) == (ASK, {"op": "get", "name": "anthropic_api_key", "id": "0123456789abcdef"})
    # Anything but ASCII is escaped, so a value never brings a line break or a second frame with it.
    odd = frame(ANSWER, {"id": "1", "ok": True, "value": "a\nAURA_FRAME ask 2 {}\n\u00e9\u2028"})
    assert odd.count(b"\n") == 1 and odd.isascii() and read_frame(odd)[1]["value"] == "a\nAURA_FRAME ask 2 {}\n\u00e9\u2028"
    with pytest.raises(ValueError):
        frame("note", {})
    with pytest.raises(ValueError):
        frame(ASK, {"value": "x" * app_pipe.MAX_FRAME_BYTES})


@pytest.mark.parametrize("line", [
    b"", b"\n", b"AURA_READY port=8123\n", b"AURA_FRAME\n", b"AURA_FRAME ask\n", b"AURA_FRAME ask 2\n",
    b"AURA_FRAME ask 3 {}\n", b"AURA_FRAME ask 1 {}\n", b"AURA_FRAME ask +2 {}\n", b"AURA_FRAME ask -2 {}\n", b"AURA_FRAME ask 2.0 {}\n",
    b"AURA_FRAME note 2 {}\n", b"AURA_FRAME ASK 2 {}\n", b"aura_frame ask 2 {}\n", b" AURA_FRAME ask 2 {}\n", b"AURA_FRAME  ask 2 {}\n",
    b"AURA_FRAME ask 2 []\n", b'AURA_FRAME ask 3 "a"\n', b"AURA_FRAME ask 4 null\n", b"AURA_FRAME ask 2 {x\n", b"AURA_FRAME ask 5 {\xc3\xa9}\n",
    b"x AURA_FRAME ask 2 {}\n", b"AURA_FRAME ask 2 {} \n",
])  # fmt: skip
def test_a_line_that_isnt_a_whole_frame_is_nothing(line):
    assert read_frame(line) is None


def test_both_ends_are_held_to_the_same_recorded_lines():
    # The C# tests read this file too (windows/Aura.Core.Tests): a change to a frame fails both.
    for example in RECORDED["frames"]:
        line = example["line"].encode("ascii") + b"\n"
        assert read_frame(line) == (example["kind"], example["payload"]), example["line"]
        assert frame(example["kind"], example["payload"]) == line, example["line"]
    for line in RECORDED["not_frames"]:
        assert read_frame(line.encode("utf-8") + b"\n") is None, line
    for example in RECORDED["app_answers"]:  # the app's own writer escapes more than Python's: read, not rewritten
        assert read_frame(example["line"].encode("ascii") + b"\n") == (ANSWER, example["payload"]), example["line"]
    assert RECORDED["frames"] and RECORDED["app_answers"] and RECORDED["not_frames"]
    assert RECORDED["max_frame_bytes"] == app_pipe.MAX_FRAME_BYTES
    # The keys the app's own Keys view offers: the ones a person pastes under Settings, Keys, with the
    # shape the server would hold each to. On Windows a key never travels a route (core.toml, held).
    assert RECORDED["settable_keys"] == [
        {"name": spec.name, "label": spec.label, "prefix": spec.prefix, "min_length": spec.min_length}
        for spec in store.KEYS.values() if spec.group == "keys" and spec.user_settable and not spec.retired]
    # The names the app answers for are Aura's own and no others: the keys, and a custom server's token.
    assert RECORDED["names"] == sorted(store.KEYS)
    assert RECORDED["connection_token_pattern"] == store.CONNECTION_TOKEN.pattern


def test_a_key_is_asked_for_set_and_deleted_over_the_pipe():
    app = App()
    keys = Secrets(backend=AppStore(app.pipe))
    assert keys.get("anthropic_api_key") is None
    keys.set("anthropic_api_key", "sk-ant-" + "x" * 40)
    assert app.keys == {"anthropic_api_key": "sk-ant-" + "x" * 40}
    assert keys.get("anthropic_api_key") == "sk-ant-" + "x" * 40
    assert keys.forget("anthropic_api_key") == store.GONE and app.keys == {}
    assert keys.delete("anthropic_api_key") is False  # nothing to delete: the app says so, and it isn't an error
    big = json.dumps({"access_token": "t" * 9000, "refresh_token": "r" * 9000})  # a sign-in, larger than one entry
    keys.store("google_tokens", big)
    assert keys.get("google_tokens") == big
    # The service name stays in the server, and every ask is a frame with an id of its own.
    asks = [read_frame(line)[1] for line in app.seen]
    assert all(set(ask) <= {"op", "name", "value", "id"} for ask in asks)
    assert len({ask["id"] for ask in asks}) == len(asks) and all(len(ask["id"]) == 16 for ask in asks)


def test_an_ask_that_isnt_answered_in_time_fails_closed():
    app = App(answer_seconds=0.3, answers=False)
    backend = AppStore(app.pipe)
    with pytest.raises(AppStoreError, match="in time"):
        backend.get_password("local.aura", "anthropic_api_key")
    with pytest.raises(SecretError):  # a key that couldn't be stored is an error, never a silent loss
        Secrets(backend=backend).set("anthropic_api_key", "sk-ant-" + "x" * 40)
    assert Secrets(backend=backend).get("anthropic_api_key") is None  # and a key that can't be read is no key
    assert app.keys == {}


def test_only_the_answer_to_the_ask_counts():
    app = App(answer_seconds=0.5, answers=False)
    result = []
    asking = threading.Thread(target=lambda: result.append(_outcome(lambda: app.pipe.ask({"op": "get", "name": "anthropic_api_key"}))))
    asking.start()
    while not app.seen:
        pass
    ask_id = read_frame(app.seen[0])[1]["id"]
    app.write(b"AURA_READY port=1\n")  # another line
    app.write(frame(ASK, {"id": ask_id, "ok": True, "value": "an ask is not an answer"}))
    app.write(frame(ANSWER, {"id": "f" * 16, "ok": True, "value": "another ask's answer"}))
    app.write(frame(ANSWER, {"ok": True, "value": "no id"}))
    app.write(b"x" * (app_pipe.MAX_LINE_BYTES * 2) + b"\n")  # longer than any frame: let go by, and the reader goes on
    app.write(frame(ANSWER, {"id": ask_id, "ok": True, "value": "the answer"}))
    app.write(frame(ANSWER, {"id": ask_id, "ok": True, "value": "a second answer to the same ask"}))
    asking.join(5)
    assert result == [{"id": ask_id, "ok": True, "value": "the answer"}]


def _outcome(call):
    try:
        return call()
    except AppStoreError as e:
        return e


def test_a_refusal_or_an_answer_that_isnt_a_value_is_an_error_that_names_no_value():
    app = App(answers=False)
    backend = AppStore(app.pipe)

    def answer_with(**reply):
        seen = len(app.seen)
        result = []
        asking = threading.Thread(target=lambda: result.append(_outcome(lambda: backend.get_password("local.aura", "anthropic_api_key"))))
        asking.start()
        while len(app.seen) == seen:
            pass
        app.write(frame(ANSWER, {"id": read_frame(app.seen[-1])[1]["id"], **reply}))
        asking.join(5)
        return result[0]

    for reply in ({"ok": False}, {"ok": "yes", "value": "v"}, {"value": "v"}, {"ok": True, "value": 7}, {"ok": True, "value": ["v"]}):
        refused = answer_with(**reply)
        assert isinstance(refused, AppStoreError) and "anthropic_api_key" in str(refused), reply
    assert answer_with(ok=True, value=None) is None and answer_with(ok=True) is None  # not set
    assert answer_with(ok=True, value="sk-ant-" + "x" * 40) == "sk-ant-" + "x" * 40


def test_when_the_app_goes_the_pipe_says_so_and_nothing_waits_for_it():
    app = App(answer_seconds=30, answers=False)
    result = []
    asking = threading.Thread(target=lambda: result.append(_outcome(lambda: app.pipe.ask({"op": "get", "name": "anthropic_api_key"}))))
    asking.start()
    while not app.seen:
        pass
    assert not app.pipe.closed.is_set()
    app.close()
    assert app.pipe.closed.wait(5)  # what stops the server (server.main waits on it)
    asking.join(5)
    assert isinstance(result[0], AppStoreError) and "went before" in str(result[0])  # at once, not after 30 seconds
    with pytest.raises(AppStoreError, match="has gone"):
        app.pipe.ask({"op": "get", "name": "anthropic_api_key"})


def test_an_ask_made_just_as_the_app_goes_fails_at_once(monkeypatch):
    # The app goes after the ask has looked and before it waits: the reader has already woken everyone
    # it knew of, so the ask has to look again itself, or it would wait out its whole limit.
    app = App(answer_seconds=30, answers=False)
    app.close()
    assert app.pipe.closed.wait(5)
    looks = iter([False])
    monkeypatch.setattr(app.pipe.closed, "is_set", lambda: next(looks, True))
    began = time.monotonic()
    with pytest.raises(AppStoreError, match="has gone"):
        app.pipe.ask({"op": "get", "name": "anthropic_api_key"})
    assert time.monotonic() - began < 5 and not app.pipe._waiting


def test_the_apps_store_is_only_in_the_process_the_app_started(monkeypatch):
    monkeypatch.setattr(store, "_app_store", None)
    env = {"AURA_SECRETS_BACKEND": "app"}
    assert store.app_named(mac=False, env=env) and not store.app_named(mac=True, env=env) and not store.app_named(mac=False, env={})
    said = store.backend_problem(mac=False, env=env)
    assert said is not None and "only the server the app starts" in said and "AURA_SECRETS_BACKEND=memory" in said
    with pytest.raises(SecretError):
        store.default_backend(mac=False, env=env)
    app = App()
    store.install_app_store(AppStore(app.pipe))
    assert store.backend_problem(mac=False, env=env) is None
    assert store.default_backend(mac=False, env=env).pipe is app.pipe
    assert store.backend_notice(mac=False, env=env) is None  # not a scratch run
    # Installed or not, it is never the store on the Mac, and never the store when another is named.
    assert store.default_backend(mac=False, env={"AURA_SECRETS_BACKEND": "memory"}) is not store._app_store
    with pytest.raises(SecretError):
        store.default_backend(mac=False, env={})


STARTED_BY_THE_APP = textwrap.dedent("""
    import logging, os, subprocess, sys
    from aura import app_pipe, secrets
    token, pipe = app_pipe.start_from_app()
    print("the server's own error, before it is ready", file=sys.stderr)
    # A log handler made before the server is ready, as uvicorn's is: it holds the error stream of that moment.
    early = logging.getLogger("made-before-ready")
    early.addHandler(logging.StreamHandler())
    early.propagate = False
    # A child process started the way most of Aura's are: nothing said about its descriptors.
    child = subprocess.run([sys.executable, "-c", '''
    import os, sys
    got = sys.stdin.read()
    print("FROM THE CHILD", flush=True)
    os.write(1, b"AURA_FRAME answer 2 {}\\\\n")
    os.write(2, b"FROM THE CHILD, AS AN ERROR\\\\n")
    pipes, parents = [], "no /proc here"
    if os.path.isdir("/proc/self/fd"):
        for fd in os.listdir("/proc/self/fd"):
            try:
                if os.readlink(f"/proc/self/fd/{fd}").startswith("pipe:"):
                    pipes.append(fd)
            except OSError:
                pass
        try:  # the server's own descriptors, by their numbers in /proc: the private pipe is among them
            parents = sorted(os.listdir(f"/proc/{os.getppid()}/fd"))
        except PermissionError:
            parents = "closed to it"
    with open(sys.argv[1], "w") as report:
        report.write(f"child read {got!r}, holds pipes {pipes}, and the server's descriptors are {parents}")
    ''', sys.argv[2]], check=True)
    print("FROM THE SERVER'S OWN PRINT", flush=True)
    # The store is named as it is off the Mac. On a Mac the default is the login Keychain, whatever
    # the environment says, and this process has no stand-in: it would read a real key and replace one.
    store = secrets.default_backend(mac=False)
    assert store is secrets._app_store and type(store).__name__ == "AppStore"
    key = secrets.Secrets(backend=store).get("anthropic_api_key")
    secrets.Secrets(backend=store).set("tavily_api_key", "tvly-" + "y" * 30)
    pipe.say(f"token={token} key={key}")
    pipe.say("AURA_READY port=4242")
    app_pipe.errors_to(sys.argv[1])
    os.write(2, b"after ready, a child's error goes to the log\\n")
    print("after ready, the server's own error goes to the log", file=sys.stderr)
    early.error("after ready, an earlier handler's record goes to the log")
    pipe.closed.wait(20)
    sys.exit(0 if pipe.closed.is_set() else 9)
""")


def test_the_pipe_is_the_servers_alone_before_any_child_starts(tmp_path):
    # Aura's condition, as its check: a child process that reads descriptor 0 and writes descriptors
    # 1 and 2 gets nothing and reaches nobody, holds no pipe, and can't open the server's own through
    # /proc; the server's own prints don't reach the app; and the token, the keys and the ready line
    # all travel on the private descriptors.
    log, report = tmp_path / "server.log", tmp_path / "child.txt"
    env = {**os.environ, "AURA_SECRETS_BACKEND": "app"}
    server = subprocess.Popen([sys.executable, "-c", STARTED_BY_THE_APP, str(log), str(report)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env, cwd=ROOT)
    assert server.stdin and server.stdout and server.stderr
    server.stdin.write(b"t" * 64 + b"\nwhat a child must never read\n")
    server.stdin.flush()
    seen = []
    while line := server.stdout.readline():
        seen.append(line)
        found = read_frame(line)
        if found and found[0] == ASK:
            ask = found[1]
            reply = {"id": ask["id"], "ok": True, "value": "sk-ant-" + "k" * 40} if ask["op"] == "get" else {"id": ask["id"], "ok": True}
            server.stdin.write(frame(ANSWER, reply))
            server.stdin.flush()
        if line.startswith(b"AURA_READY"):
            break
    errors = server.stderr.read().decode()  # to its end: once it is ready the server lets go of the app's error stream
    server.stdin.close()  # the app goes: the server sees it and stops
    assert server.wait(30) == 0
    plain = [line for line in seen if read_frame(line) is None]
    assert plain == [b"token=" + b"t" * 64 + b" key=sk-ant-" + b"k" * 40 + b"\n", b"AURA_READY port=4242\n"], (seen, errors)
    asked = [read_frame(line)[1] for line in seen if read_frame(line)]
    assert [(ask["op"], ask["name"]) for ask in asked] == [("get", "anthropic_api_key"), ("set", "tavily_api_key")]
    assert errors == "the server's own error, before it is ready\n", errors  # the reason a start failed would come this way
    told = report.read_text()
    assert told.startswith("child read '', holds pipes [], and the server's descriptors are "), told
    if sys.platform.startswith("linux"):
        assert told.endswith("closed to it"), told
    written = log.read_text()
    assert "after ready, a child's error goes to the log" in written and "after ready, the server's own error goes to the log" in written
    assert "after ready, an earlier handler's record goes to the log" in written and "Logging error" not in written
    assert "FROM THE CHILD" not in written


@pytest.mark.parametrize("which", ["standard input", "standard output"])
def test_started_from_a_terminal_it_refuses_before_a_key_could_be_written_there(which):
    # By hand, with the app's store named: every ask, and a key being set with it, would be written
    # on the terminal, or into whatever records it. There is no app to ask, so it stops.
    master, terminal = os.openpty()
    script = "from aura import app_pipe\ntry:\n    app_pipe.start_from_app()\nexcept app_pipe.NotTheApp as e:\n    raise SystemExit(f'refused: {e}')\n"
    try:
        server = subprocess.run([sys.executable, "-c", script], stdin=terminal if which == "standard input" else subprocess.DEVNULL,
                                stdout=terminal if which == "standard output" else subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=ROOT, timeout=120, check=False)  # fmt: skip
    finally:
        os.close(terminal)
        os.close(master)
    assert server.returncode == 1 and b"refused: " in server.stderr and b"started from a terminal" in server.stderr
    # And the server says the same and stops, before it has read its settings (server.main).
    import inspect

    from aura import server as aura_server

    start = inspect.getsource(aura_server.main)
    assert start.index("app_pipe.start_from_app()") < start.index("except app_pipe.NotTheApp as e:") < start.index("Settings.from_env()")


def test_on_the_mac_and_in_a_scratch_run_the_pipe_is_left_as_it_was(monkeypatch):
    # The server takes the pipe only where the app's store is named, off the Mac (server.main).
    import inspect

    from aura import server

    start = inspect.getsource(server.main)
    assert "if launched_by_app and app_store_named():" in start and "token = sys.stdin.readline().strip()" in start
    monkeypatch.setattr(store, "MAC", True)
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "app")
    assert not server.app_store_named()
    monkeypatch.setattr(store, "MAC", False)
    assert server.app_store_named()
    monkeypatch.setenv("AURA_SECRETS_BACKEND", "memory")
    assert not server.app_store_named()


def test_the_started_process_never_opens_the_default_store():
    # On a Mac the default store is the login Keychain whatever AURA_SECRETS_BACKEND says, and the
    # process this test starts has none of the suite's stand-ins. As first written it read the real
    # Anthropic key and replaced the real Tavily key there (code review, 2026-12-31).
    assert "Secrets()" not in STARTED_BY_THE_APP
    assert "default_backend(mac=False)" in STARTED_BY_THE_APP


def test_an_app_that_stops_reading_fails_a_send_in_time_and_the_next_line_arrives_whole():
    import time

    to_server, _held = os.pipe()
    from_server, to_app = os.pipe()
    pipe = AppPipe(os.fdopen(to_server, "rb"), os.fdopen(to_app, "wb"), answer_seconds=0.3)
    began = time.monotonic()
    with pytest.raises(TimeoutError):
        for _ in range(1000):  # nobody reads: the pipe fills, and the write that doesn't fit is given up
            pipe.say("x" * 10_000)
    with pytest.raises(AppStoreError, match="couldn't be asked"):  # an ask fails closed, and doesn't wait behind it
        pipe.ask({"op": "get", "name": "anthropic_api_key"})
    assert time.monotonic() - began < 10
    os.set_blocking(from_server, False)
    try:
        while os.read(from_server, 1 << 16):  # the app reads again
            pass
    except BlockingIOError:
        pass
    pipe.say("AURA_READY port=1")
    arrived = os.read(from_server, 1 << 16)
    assert arrived.split(b"\n")[-2:] == [b"AURA_READY port=1", b""]  # a line of its own, whatever was cut before it
    assert pipe._cut is False
    os.close(_held), os.close(from_server)


def test_after_three_asks_in_a_row_with_no_answer_the_app_counts_as_gone():
    app = App(answer_seconds=0.1, answers=False)
    keys = Secrets(backend=AppStore(app.pipe))
    for _ in range(app_pipe.GONE_AFTER):
        assert not app.pipe.closed.is_set()
        assert keys.get("anthropic_api_key") is None
    assert app.pipe.closed.is_set()  # what stops the server when the app quits
    with pytest.raises(AppStoreError, match="has gone"):
        app.pipe.ask({"op": "get", "name": "anthropic_api_key"})
    app.close()


def test_an_answer_starts_the_count_again():
    app = App(answer_seconds=0.1, answers=False)
    for _ in range(app_pipe.GONE_AFTER - 1):
        with pytest.raises(AppStoreError):
            app.pipe.ask({"op": "get", "name": "anthropic_api_key"})
    app.answers = True
    app.pipe.answer_seconds = 5.0
    assert app.pipe.ask({"op": "get", "name": "anthropic_api_key"}).get("ok") is True
    assert app.pipe._unanswered == 0 and not app.pipe.closed.is_set()
    app.close()


def test_a_send_cut_short_is_ended_before_the_next_line():
    from_server, to_app = os.pipe()
    pipe = AppPipe(os.fdopen(os.open(os.devnull, os.O_RDONLY), "rb"), os.fdopen(to_app, "wb"), answer_seconds=0.2)
    pipe._cut = True  # as a send that stopped part-way leaves it
    pipe.say("whole")
    assert os.read(from_server, 100) == b"\nwhole\n" and pipe._cut is False
    os.close(from_server)
