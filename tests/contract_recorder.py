"""The contract's recorded examples (contract/v1/): made from the running server, held by its tests.

Before a second client is written (the Windows app), the wire format of the routes it needs is kept
as examples: a request, and the server's answer or its stream of events (the Windows design, section
3, phase W1). `tests/test_contract.py` drives the real server through those routes and holds each
exchange to its file. The Mac app's tests read the same files, and the Windows app's will.

What an example pins (Aura's rulings on the W1 tickets, 2026-12-25). Everything in it is a literal:
the status, the content type, the two headers, the event names and their order, the error words, a
card's actions, the decision values. A change to any of them fails the comparison. The only values
that may differ from run to run are those of the fields named in `PLACEHOLDERS`, each replaced by a
word that says what it is, and each still checked for its type. A field that starts to change and
isn't on that list fails, which is the point: it is added there by a person, or the route is fixed.

Reading and writing. A normal run, CI included, only reads `contract/v1/`. The files are written
only with `AURA_CONTRACT_RECORD=1`, and the change is then reviewed like any other. Nothing is
recorded from anywhere but the test's temporary folders, a path into them is written as `<tmp>`, and
an example that holds a path of this machine, the server's token or a stored key is refused."""

from __future__ import annotations

import difflib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "contract" / "v1"
SWITCH = "AURA_CONTRACT_RECORD"

# The fields whose values differ from run to run or from machine to machine, by name, with the word
# written in their place and the type a value must still have. Nothing else in an example may vary.
# The words are few and each has one type, so a client's tests can put a value of that type back:
# <id> and <time> and <text> are strings, <number> a whole number, <flag> true or false, <names> a
# list of strings. <seconds> is a time as a number with a fraction (a remote message's `at`): only an
# exchange that has such a field names it.
ID, TIME, TEXT, NUMBER, FLAG, NAMES = ("<id>", str), ("<time>", str), ("<text>", str), ("<number>", int), ("<flag>", bool), ("<names>", list)
SECONDS = ("<seconds>", float)
PLACEHOLDERS: dict[str, tuple[str, type]] = {
    "turn_id": ID,  # a turn's own id, new for each turn
    "approval_id": ID,  # a card's own id, new for each card
    "server_memory_mb": NUMBER,  # what the server process holds at that moment
    "docker": FLAG,  # whether this machine has Docker running
    "created": TIME,  # when a review began
    "approved_at": TIME,  # when the user approved a custom server
    "manifest": TEXT,  # the Slack app manifest Aura offers: a document, not part of the wire format
    # The models this machine or this account can offer: names, which change with what is installed and released.
    "ollama_models": NAMES, "llamacpp_models": NAMES, "mlx_models": NAMES, "omlx_models": NAMES, "anthropic_models": NAMES,
}
# A field whose name means something else elsewhere ("id" is a connection's fixed name and a review's
# random one) is named with what holds it: "reviews.id" is the `id` of each item of `reviews`, and
# "body.id" the `id` at the top of an answer's body ("request.body.task" for a field of the request).
# An exchange says which of these it has. It can also say the opposite of one field, with AS_WRITTEN:
# the value it sends is the point of the example and stays as written (the id of a card that isn't
# the one waiting, which as `<id>` would read like any valid answer; Aura's review, 2026-12-25).
AS_WRITTEN = ("", object)
TMP = "<tmp>"  # a path into the test's temporary folders
TOKEN_WORD = "Bearer <token>"
# What an example may never hold: a path of the machine it was recorded on.
MACHINE_PATHS = ("/Users/", "/home/", "/private/", "/tmp/", "/var/", "/root/", "C:\\")


class ContractError(AssertionError):
    pass


def recording(env: Mapping[str, str] = os.environ) -> bool:
    """Whether this run writes the examples. Only when asked in so many words."""
    return env.get(SWITCH) == "1"


def stable(value: Any, tmp: Path, field: str = "", holder: str = "", varies: Mapping[str, tuple[str, type]] | None = None) -> Any:
    """`value` as it is written in an example: a listed field's value becomes its placeholder (after
    its type is checked), a path into the temporary folders becomes `<tmp>`, the rest stays as it is.
    `varies`: this exchange's own fields, each named with what holds it ("reviews.id")."""
    listed = (varies or {}).get(f"{holder}.{field}") or PLACEHOLDERS.get(field)
    if listed is not None and listed is not AS_WRITTEN and value is not None:
        word, kind = listed
        if type(value) is not kind or (kind is list and not all(type(item) is str for item in value)):
            raise ContractError(f"'{field}' is a {type(value).__name__} here, and the contract says {kind.__name__}"
                                + (" of strings" if kind is list else ""))
        return word
    if isinstance(value, dict):
        return {key: stable(inner, tmp, key, field, varies) for key, inner in value.items()}
    if isinstance(value, list):
        return [stable(inner, tmp, field, holder, varies) for inner in value]  # an item is held by the list's own name
    if isinstance(value, str):
        for spelled in {str(tmp), os.path.realpath(tmp)}:
            value = value.replace(spelled, TMP)
    return value


def events(response: httpx.Response, wire: bool = False) -> list[dict[str, Any]]:
    """A stream's events in order, each with exactly one event line and one data line. A reply may
    arrive in any number of text pieces (the secret masker holds a piece back until it is whole), so
    pieces that follow one another are written as one. A block of comment lines (`: working`, which
    the server sends every twenty seconds while a step runs) is no event: a client passes over it,
    and so does an example, since whether one comes depends on how long the step took.

    `wire`: each `text` event also keeps its data line as the server wrote it, and its pieces are
    not joined. The JSON of an example can't show how a character was written (escaped or as it
    is), and for some characters that is the point: a client's test then reads the bytes that were
    sent, not its own writing of the same JSON (Aura's review of packet 10)."""
    out: list[dict[str, Any]] = []
    for block in response.text.split("\n\n"):
        lines = block.split("\n") if block else []
        if all(line.startswith(":") for line in lines):  # nothing, or a keep-alive comment
            continue
        if len(lines) != 2 or not lines[0].startswith("event: ") or not lines[1].startswith("data: "):
            raise ContractError(f"not one event line and one data line: {block!r}")
        name, data = lines[0][7:], json.loads(lines[1][6:])
        if wire and name == "text":
            out.append({"event": name, "data": data, "wire": lines[1][6:]})
        elif name == "text" and out and out[-1]["event"] == "text" and set(data) == {"text"} == set(out[-1]["data"]):
            out[-1]["data"]["text"] += data["text"]
        else:
            out.append({"event": name, "data": data})
    return out


def written(example: dict[str, Any]) -> str:
    return json.dumps(example, indent=2, ensure_ascii=False) + "\n"


def compare(name: str, example: dict[str, Any], kept: dict[str, Any]) -> None:
    """Fail, showing the lines that differ, unless the exchange is its recorded example to the letter."""
    if example != kept:
        diff = "\n".join(difflib.unified_diff(written(kept).splitlines(), written(example).splitlines(),
                                              f"contract/v1/{name}.json", "the server's answer now", lineterm=""))
        raise ContractError(f"'{name}' no longer matches its recorded example. If the route was meant to change, record it again "
                            f"({SWITCH}=1) in the same commit, and both apps' tests will say what else must change.\n{diff}")


class Recorder:
    """Drives one test's server and holds each exchange to its example."""

    def __init__(self, client: TestClient, token: str, tmp: Path, vault: Path, never: tuple[str, ...] = ()):
        # Only ever a temporary Vault: an example is made from nothing of the user's.
        if not vault.resolve().is_relative_to(tmp.resolve()):
            raise ContractError(f"the contract is recorded from a temporary Vault only, not {vault}")
        self.client, self.token, self.tmp, self.never = client, token, tmp, (token, *never)
        self.seen: list[str] = []

    def exchange(self, name: str, about: str, method: str, path: str, body: Any = None, *, headers: dict[str, str] | None = None,
                 token: bool = True, client: dict[str, Any] | None = None, varies: Mapping[str, tuple[str, type]] | None = None,
                 shown: Any = None, written: str | None = None, wire: bool = False) -> httpx.Response:
        """Send one request and hold the exchange to `contract/v1/<name>.json`. `headers` are sent
        beside the token and the content type and written as sent. `client` is what a client must do
        with the answer, in the contract's own words (a card's default), and is compared to the letter too.
        `varies`: this exchange's own fields that differ each run (see PLACEHOLDERS). `shown`: for a
        long list, the part of the answer's body the example shows; the example's `about` says which.
        `written`: the path as the example writes it, where the one asked holds an id of this run
        ("/v1/chats/<id>/messages"). It must be the path asked, with `<id>` for that one part.
        `wire`: a stream's `text` events keep their data line as the server wrote it (see `events`)."""
        if written is not None and not re.fullmatch(re.escape(written).replace(re.escape(ID[0]), "[^/]+"), path):
            raise ContractError(f"'{name}' is written as {written} and asks {path}")
        sent = {**({"Authorization": f"Bearer {self.token}"} if token else {}),
                **({"Content-Type": "application/json"} if body is not None else {}), **(headers or {})}
        response = self.client.request(method, path, headers=sent, **({"json": body} if body is not None else {}))
        kind = response.headers.get("content-type", "")
        answer: dict[str, Any] = {"status": response.status_code, "content_type": kind}
        if kind.startswith("text/event-stream"):
            answer["events"] = events(response, wire=wire)
        elif not response.content:  # a 204: the status is the whole answer
            answer["body"] = None
        else:
            answer["body"] = shown(response.json()) if shown is not None and response.status_code < 300 else response.json()
        request = {"method": method, "path": written or path,
                   "headers": {key: TOKEN_WORD if key == "Authorization" else value for key, value in sent.items()}, "body": body}
        # A field of the request is named apart ("request.body.task"): the same name in the answer may be fixed.
        asked = {key.removeprefix("request."): kind for key, kind in (varies or {}).items() if key.startswith("request.")}
        answered = {key: kind for key, kind in (varies or {}).items() if not key.startswith("request.")}
        example = {"name": name, "about": about, "request": stable(request, self.tmp, varies=asked),
                   "response": stable(answer, self.tmp, varies=answered), **({"client": client} if client else {})}
        self.hold(name, example)
        return response

    def hold(self, name: str, example: dict[str, Any]) -> None:
        text = written(example)
        for secret in self.never:
            if secret and secret in text:
                raise ContractError(f"'{name}' would hold a token or a key: nothing secret is ever written into an example")
        for place in MACHINE_PATHS:
            if place in text:
                raise ContractError(f"'{name}' would hold a path of this machine ({place}...): write it as a placeholder")
        if name in self.seen:
            raise ContractError(f"two exchanges are both called '{name}'")
        self.seen.append(name)
        file = CONTRACT / f"{name}.json"
        if recording():
            CONTRACT.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
            return
        if not file.is_file():
            raise ContractError(f"'{name}' has no recorded example (contract/v1/{name}.json). Record it with {SWITCH}=1.")
        compare(name, example, json.loads(file.read_text(encoding="utf-8")))
