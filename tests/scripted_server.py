"""Aura's own server on 127.0.0.1 with a scripted model, for a client's tests over real sockets.

The Windows client's link (`windows/Aura.Client/ServerLink.cs`) is tested against recorded examples
through a stand-in for the network. Two things a stand-in can't show (Aura's review of the client
design, 2026-12-26): that closing a turn's stream stops the turn on the server, and that the
server's keep-alive comments reach a client and keep its stream alive. So one job on GitHub starts
this and runs the link's tests against it (windows-client-tickets.md, T5).

It is the real server (`aura.server.create_app`) over the real HTTP stack (uvicorn), with the model
the Python tests use in place of a model: no key, no cloud, no download. The store of keys is one
in memory (`isolate`), and the library's own ways of asking another server are refused, as in
scripts/check-containment.py; that is not a wall around the program, which is why it runs in a
container with no network. It does not start on a Mac at all: there the server's own store is the
Keychain (Aura's review of packet 11). Everything it writes is under the folder it is given, which
the caller makes and removes.

    python tests/scripted_server.py <an empty folder>      (scripts/verify-windows-real-server.sh runs it,
                                                             in the Linux suite's image)

The token is read from AURA_SCRIPTED_TOKEN. One line is printed when it answers: `ready <port>`.
It serves until it is stopped (a signal).

What the scripted model does with a message:
- `card`: asks to create a folder, so an approval card is raised;
- `wait <seconds>`: says nothing for that long, then replies (the server's keep-alive is one second
  here, where it is twenty in the app, so a test needn't wait a minute to see one);
- `hold`: says nothing until its turn is stopped;
- anything else: replies "Hello."."""

from __future__ import annotations

import os
import socket
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import keyring
import uvicorn
from conftest import (
    MemoryKeyring,
    ScriptedModel,
    call,
    make_aura,
    offline_settings,
    tool_turn,
)
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import aura.secrets
import aura.server
from aura.brain import TurnCancelled
from aura.server import create_app

KEEPALIVE_S = 1.0
HOLD_LIMIT_S = 60.0  # a turn nobody stops still ends


class Told:
    """The server's way of telling the model that is answering to stop (`Keeper.cancel`)."""

    def __init__(self) -> None:
        self.stop = threading.Event()

    def loaded(self) -> bool | None:
        return True

    def warm_soon(self) -> None:
        pass

    def cancel(self) -> None:
        self.stop.set()


def scripted(told: Told):
    def generate(self: ScriptedModel, messages: list[Any], stop=None, run_manager=None, **kw: Any) -> ChatResult:
        said = next((m.text.strip() for m in reversed(messages) if isinstance(m, HumanMessage)), "")
        answered = not isinstance(messages[-1], HumanMessage)  # a tool's result came back: the turn's last word
        # A stop can arrive before the model is asked (the turn's first event is sent first), so what
        # was told is read here as it stands and forgotten only once this answer is over.
        try:
            if answered:
                reply = AIMessage("Done.")
            elif said == "card":
                reply = tool_turn(call("create_folder", path="Project Aura"))
            elif said == "hold":
                told.stop.wait(HOLD_LIMIT_S)
                raise TurnCancelled
            elif said.startswith("wait "):
                if told.stop.wait(min(float(said.split()[1]), HOLD_LIMIT_S)):
                    raise TurnCancelled
                reply = AIMessage("Waited.")
            else:
                reply = AIMessage("Hello.")
            return ChatResult(generations=[ChatGeneration(message=reply)])
        finally:
            told.stop.clear()

    return generate


def isolate() -> None:
    """Nothing real is reached from here on: no Keychain and no network. Aura's offline tests run
    under the same guards (tests/conftest.py), and so does scripts/check-containment.py; this program
    has no pytest to set them. On the Mac the server takes its store from the Keychain library
    whatever AURA_SECRETS_BACKEND says, so the library itself is given the in-memory stand-in: a run
    of this on a Mac once opened the real Keychain (the security review, 2026-12-26)."""

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise httpx.ConnectError("the scripted server makes no network call")

    keyring.get_keyring = lambda: MemoryKeyring()
    aura.secrets._scratch_store = MemoryKeyring  # off the Mac the library is never asked: the same stand-in is named there
    os.environ["AURA_SECRETS_BACKEND"] = aura.secrets.MEMORY
    for name in ("get", "post", "request", "stream"):
        setattr(httpx, name, refuse)


def main() -> None:
    if sys.platform == "darwin":
        sys.exit("scripted_server: not on a Mac, where Aura's store of keys is the Keychain. scripts/verify-windows-real-server.sh "
                 "runs it in a Linux container.")
    if len(sys.argv) != 2:
        sys.exit("usage: scripted_server.py <an empty folder>")
    folder, token = Path(sys.argv[1]).resolve(), os.environ.get("AURA_SCRIPTED_TOKEN", "")
    if len(token) < 32:
        sys.exit("scripted_server: AURA_SCRIPTED_TOKEN is the token the client sends, 32 characters or more")
    if not folder.is_dir() or any(folder.iterdir()):
        sys.exit("scripted_server: give it an empty folder; everything it writes goes there")
    isolate()
    told = Told()
    ScriptedModel._generate = scripted(told)  # this program's own model, never a test's
    aura.server.KEEPALIVE = KEEPALIVE_S
    served, _ = make_aura(offline_settings(folder), model="example-model")
    if not isinstance(served.toolbox.secrets.backend, MemoryKeyring):
        sys.exit("scripted_server: the store of keys is not the one in memory, so nothing is served")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))  # this machine only, on a port the system picks
    sock.listen(64)
    server = uvicorn.Server(uvicorn.Config(create_app(served, token, told), log_level="warning", access_log=False,
                                           lifespan="off", timeout_graceful_shutdown=3))  # fmt: skip

    print(f"ready {sock.getsockname()[1]}", flush=True)
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
