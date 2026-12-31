"""Stage J, ticket J5: the route the panel reads (GET /v1/creations/current), closed to Neo, and a
project's chat known by its saved id. Synthetic data only."""

from __future__ import annotations

import tomllib
from pathlib import Path

from test_lineage import TOKEN, app, owner, sha  # noqa: F401

from aura import creations as cr
from aura import lineage as lin
from aura.creations import Keep
from aura.lineage import holder
from aura.neo_belief import ACTOR_HEADER, CREATIONS, neo_refusal
from aura.server import written_now

ROOT = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def get(client, **params):
    answer = client.get("/v1/creations/current", headers=AUTH, params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()["creation"]


def test_a_chat_with_no_project_answers_none(app):  # noqa: F811
    client, _ = app
    assert get(client) is None


def test_the_open_chats_project_is_answered_whole_as_the_user_may_see_it(app):  # noqa: F811
    client, aura = app
    store = aura.toolbox.creations
    book = store.begin("The farm book", Keep(chat=aura.chat_key(), mode="learn", decided=("For ages 8 to 12",),
                                             next="Write in the file, or tell me in chat?"))
    store.keep(book.id, Keep(decided=("The clinic letter goes in chapter nine",), local=True,
                             works=(("You can walk through five rooms", {"kind": cr.CHECK, "ref": "abc1234"}),)))
    for found in (get(client), get(client, conversation=aura.thread_id), get(client, conversation=aura.chat_key())):
        assert (found["id"], found["name"], found["mode"], found["held"]) == (book.id, "The farm book", "learn", False)
        assert [(d["number"], d["text"], d["local"]) for d in found["decided"]] == [
            (1, "For ages 8 to 12", False), (2, "The clinic letter goes in chapter nine", True)]  # the user's own view: both
        assert found["next"] == "Write in the file, or tell me in chat?"
        (works,) = found["works"]
        assert (works["evidence"], works["ref"], works["file"]) == (cr.CHECK, "abc1234", "") and "digest" not in works
    assert get(client, conversation="some-other-chat") is None


def test_a_written_file_is_looked_at_now(app):  # noqa: F811
    client, aura = app
    box = aura.toolbox
    chapter = box.vault.root / "Books/ch1.md"
    chapter.parent.mkdir()
    chapter.write_text("Chapter one\n")
    box.creations.begin("The farm book", Keep(chat=aura.chat_key(), works=(
        ("Chapter one is drafted", {"kind": cr.FILE, "ref": "Books/ch1.md", "digest": sha(b"Chapter one\n")}),)))
    assert get(client)["works"][0]["file"] == "as written"
    chapter.write_text("Chapter one, rewritten by hand\n")
    assert get(client)["works"][0]["file"] == "changed"
    chapter.unlink()
    assert get(client)["works"][0]["file"] == "gone"
    assert written_now(box.vault.root, "a" * 64, "../../etc/hosts") == "gone"  # never a file outside the Vault
    assert written_now(box.vault.root, "a" * 64, "") == "gone"


def test_a_held_project_answers_on_hold_with_no_entries(app, owner):  # noqa: F811
    client, aura = app
    vault, records, store = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.creations
    other = holder("thread", "t-other")
    records.begin(other)
    (vault.root / "letter.md").write_text("SOURCE-MARK\n")
    records.read(other, vault.root / "letter.md", sha(b"SOURCE-MARK\n"))
    with lin.acting_for(other):
        book = store.begin("The letter book", Keep(decided=("The letter goes in chapter two",)))
    store.keep(book.id, Keep(chat=aura.chat_key()))
    owner.flag(vault.root / "letter.md")
    found = get(client)
    assert found == {"id": book.id, "held": True, "name": "", "mode": None, "state": cr.ACTIVE, "decided": [],
                     "works": [], "works_before": 0, "next": ""}


def test_neo_is_refused_the_route_whatever_the_method(app):  # noqa: F811
    # Aura's point 7 on revision 1: [outside] in the contract keeps nobody off a route, and Neo may make
    # any GET that isn't named as closed.
    client, aura = app
    aura.toolbox.creations.begin("The farm book", Keep(chat=aura.chat_key(), decided=("For ages 8 to 12",)))
    for method in ("GET", "POST", "DELETE"):
        assert neo_refusal(method, "/v1/creations/current") == CREATIONS
        assert neo_refusal(method, "/v1/creations") == CREATIONS and neo_refusal(method, "/v1/creations/c-1/mode") == CREATIONS
    assert neo_refusal("GET", "/v1/plans/active") is None  # as before: any other GET
    answer = client.get("/v1/creations/current", headers={**AUTH, ACTOR_HEADER: "neo"})
    assert answer.status_code == 403 and "farm book" not in answer.text and "ages 8" not in answer.text


def test_the_route_needs_the_servers_token(app):  # noqa: F811
    client, _ = app
    assert client.get("/v1/creations/current").status_code in (401, 403)


def test_a_saved_chat_opened_again_is_still_about_its_project(app):  # noqa: F811
    # A saved chat that is opened again runs as a new conversation (a new thread id) under its saved id.
    client, aura = app
    store = aura.toolbox.creations
    saved = aura.chat_key()
    book = store.begin("The farm book", Keep(chat=saved, mode="learn"))
    first_thread = aura.thread_id
    aura.new_conversation()  # as open_chat does: a fresh conversation...
    aura.toolbox.state.set_meta("chat:mac", saved)  # ...that carries on the saved chat
    assert aura.thread_id != first_thread and aura.chat_key() == saved
    assert get(client)["id"] == book.id and "- Name: The farm book" in aura._journey()
    aura.toolbox.state.set_meta("chat:mac", aura.thread_id)  # New Chat: another chat altogether
    assert get(client) is None and "The farm book" in aura._journey()  # no project of its own: it is told the name


def test_deleting_a_chat_takes_its_link_and_keeps_the_entries(app):  # noqa: F811
    from aura import server

    _, aura = app
    store = aura.toolbox.creations
    book = store.begin("The farm book", Keep(chat="an-older-chat", decided=("For ages 8 to 12",)))
    store.keep(book.id, Keep(chat=aura.chat_key()))
    store.forget_chat("an-older-chat")
    kept = store.get(book.id)
    assert kept.chats == [aura.chat_key()] and [e.text for e in kept.decided] == ["For ages 8 to 12"]
    import inspect

    route = inspect.getsource(server.create_app)
    assert route.index("archive.delete(body.id)") < route.index("creations.forget_chat(body.id)")


def test_the_inventories_know_the_route():
    core = tomllib.loads((ROOT / "contract/v1/core.toml").read_text())
    assert "GET /v1/creations/current" in core["outside"]["routes"]
    routes = tomllib.loads((ROOT / "docs/security-routes.toml").read_text())["surface"]["creations"]
    assert routes["http"] == {"GET /v1/creations/current": "response"} and routes["tools"] == {"keep_journey": "write"}
    assert routes["coverage"] == "covered"
