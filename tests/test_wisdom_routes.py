"""Aura's HOLD on Wisdom applied by relevance (2026-12-13): the production routes, end to end.

R2: a turn whose prompt receives Wisdom marks the conversation as holding private data, so a call that
would send data off this Mac without a card of its own asks first. Condition 2 and R1: a proposal goes
through Aura's real approval card (Deny by default; Deny writes nothing), and an agent's create, edit or
delete of a top-level Wisdom note fails even after the user approves the card."""

from __future__ import annotations

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage

import aura.wisdom
from aura.brain import ApprovalNeeded

NETWORK_ID = "c3" * 32  # what the recorded Docker gives as the new Developer network's ID

NOTE = """# The Singularity of Purpose

## One will, one act
Say what you will do, do exactly that, and report what actually happened.
"""
FENCE_TEXT = "The top-level notes in Wisdom/ are my approved text. Never create, change or delete them."
QUESTION = "Did you report what actually happened?"
PROPOSAL = "Wisdom/Neo/proposals/2026-12-13-reporting.md"
PROPOSED = "Note: The_Singularity_of_Purpose.md\nProposed text: Report failures first.\nEvidence: HOLD.\nBy: Aura\n"


def fenced_aura(settings, *script, fence: bool = True):
    note = settings.vault_dir / "Wisdom" / "The_Singularity_of_Purpose.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "Wisdom" / "Neo" / "proposals").mkdir(parents=True, exist_ok=True)
    note.write_text(NOTE, encoding="utf-8")
    aura_, model = make_aura(settings, *script)
    aura_.scripted = model
    if fence:
        aura_.toolbox.vault.corrections.add(FENCE_TEXT, scope="all", fence="Wisdom/*.md")
    aura.wisdom._index.embedder = None  # words, not the real oMLX: tests never reach it
    return aura_, note


def test_a_turn_that_receives_wisdom_asks_before_an_uncarded_send(settings):
    aura_, _ = fenced_aura(settings, tool_turn({"name": "check_library", "args": {"name": "requests"}, "id": "call_lib"}), AIMessage("ok"))
    events = list(aura_.stream(QUESTION + " Then check the library requests."))
    assert isinstance(events[-1], ApprovalNeeded) and events[-1].actions[0].tool == "check_library"
    assert aura_._conversation_taint() == "wisdom"
    assert aura.wisdom.HEADING in aura_.scripted.agent_calls()[0][0].content  # the passage did reach the turn


def test_without_the_fence_no_wisdom_reaches_the_turn_and_nothing_is_marked(settings):
    aura_, _ = fenced_aura(settings, AIMessage("ok"), fence=False)
    list(aura_.stream(QUESTION))
    assert aura_._conversation_taint() is None


def test_if_the_mark_cant_be_recorded_the_passages_are_left_out(settings, monkeypatch):
    aura_, _ = fenced_aura(settings, AIMessage("ok"))

    def broken(_by):
        raise OSError("state database is read-only")

    monkeypatch.setattr(aura_, "_taint_conversation", broken)
    list(aura_.stream(QUESTION))
    shown = aura_.scripted.agent_calls()[-1][0].content
    assert aura.wisdom.HEADING not in shown


def test_a_proposal_goes_through_the_deny_default_card_and_deny_writes_nothing(settings):
    aura_, _ = fenced_aura(settings, tool_turn(call("write_file", path=PROPOSAL, content=PROPOSED)))
    events = list(aura_.stream(QUESTION + " Propose a change."))
    card = events[-1]
    assert isinstance(card, ApprovalNeeded)
    assert card.actions[0].tool == "write_file"
    assert card.actions[0].args["path"] == PROPOSAL and card.actions[0].args["content"] == PROPOSED
    list(aura_.resume([False]))
    assert not (settings.vault_dir / PROPOSAL).exists()


def test_an_approved_proposal_is_written_exactly(settings):
    aura_, _ = fenced_aura(settings, tool_turn(call("write_file", path=PROPOSAL, content=PROPOSED)), AIMessage("ok"))
    list(aura_.stream(QUESTION + " Propose a change."))
    list(aura_.resume([True]))
    assert (settings.vault_dir / PROPOSAL).read_text(encoding="utf-8") == PROPOSED


@pytest.mark.parametrize("request_call", [
    call("write_file", path="Wisdom/New_Note.md", content="Agents decide now."),
    call("write_file", path="Wisdom/The_Singularity_of_Purpose.md", content="Agents decide now.", overwrite=True),
    call("delete_path", path="Wisdom/The_Singularity_of_Purpose.md"),
], ids=["create", "edit", "delete"])
def test_an_agent_cant_create_edit_or_delete_a_top_level_note_even_when_approved(settings, request_call):
    aura_, note = fenced_aura(settings, tool_turn(request_call), AIMessage("ok"))
    events = list(aura_.stream(QUESTION + " Change the Wisdom note."))
    if isinstance(events[-1], ApprovalNeeded):
        list(aura_.resume([True] * len(events[-1].actions)))
    assert note.read_text(encoding="utf-8") == NOTE
    assert not (settings.vault_dir / "Wisdom" / "New_Note.md").exists()


@pytest.mark.parametrize("fence_state", ["missing", "retired"])
def test_auras_real_turn_reads_nothing_once_the_fence_is_gone(settings, monkeypatch, fence_state):
    """Condition 1 on Aura's production path (brain's dynamic prompt): warm, then zero reads."""
    from aura.corrections import CorrectionStore
    from aura.wisdom import HEADING, WisdomIndex

    aura_, _ = fenced_aura(settings, AIMessage("one"), AIMessage("two"))
    list(aura_.stream(QUESTION))
    assert HEADING in aura_.scripted.agent_calls()[-1][0].content and aura.wisdom._index._memo  # warm
    index = aura.wisdom._index
    if fence_state == "retired":
        for made in index.corrections.active():
            index.corrections.update(made.id, retired=True)
    else:
        index.corrections = CorrectionStore(settings.data_dir / "no-corrections.json")
    reads: list[str] = []
    for method in ("_read_note", "_load_cache", "_stamp", "_indexed", "retrieve"):
        real = getattr(WisdomIndex, method)
        monkeypatch.setattr(WisdomIndex, method, lambda self, *a, _m=method, _r=real, **k: reads.append(_m) or _r(self, *a, **k))
    list(aura_.stream(QUESTION))
    assert HEADING not in aura_.scripted.agent_calls()[-1][0].content
    assert reads == []


# Aura's round-2 HOLD (2026-12-13).

class _LocalEmbedder:
    """Stands in for oMLX on this Mac: rates every passage alike, and counts its calls."""

    model = "local-test"

    def __init__(self):
        self.calls = 0

    def __call__(self, texts):
        self.calls += 1
        return [[1.0, 0.0] for _ in texts]


@pytest.mark.parametrize("fence_state", ["missing", "retired"])
@pytest.mark.parametrize("who", ["aura", "trinity"])
def test_both_production_turns_read_nothing_once_the_fence_is_gone_after_warming_every_cache(
        settings, monkeypatch, who, fence_state):
    """Condition 1 on Aura's and Trinity's production turn (brain's dynamic prompt): with the fence
    active a turn gets a passage, which writes the vectors file, fills the memo and uses the embedder;
    then, fence missing or retired, the next turn makes zero note, cache or embedder calls."""
    from aura.corrections import CorrectionStore
    from aura.wisdom import HEADING, WisdomIndex

    aura_, _ = fenced_aura(settings, AIMessage("one"), AIMessage("two"))
    aura_.trinity = who == "trinity"
    embedder = _LocalEmbedder()
    index = aura.wisdom._index
    index.embedder = embedder
    list(aura_.stream(QUESTION))
    shown = aura_.scripted.agent_calls()[-1][0].content
    from aura.persona import TRINITY_GUIDANCE

    assert HEADING in shown and (TRINITY_GUIDANCE.strip() in shown) is (who == "trinity")
    assert index.cache.is_file() and index._memo and embedder.calls  # disk cache, memo and embedder warm
    if fence_state == "retired":
        for made in index.corrections.active():
            index.corrections.update(made.id, retired=True)
    else:
        index.corrections = CorrectionStore(settings.data_dir / "no-corrections.json")
    reads: list[str] = []
    for method in ("_read_note", "_load_cache", "_stamp", "_indexed", "retrieve"):
        real = getattr(WisdomIndex, method)
        monkeypatch.setattr(WisdomIndex, method, lambda self, *a, _m=method, _r=real, **k: reads.append(_m) or _r(self, *a, **k))
    calls_before = embedder.calls
    list(aura_.stream(QUESTION))
    assert HEADING not in aura_.scripted.agent_calls()[-1][0].content
    assert reads == [] and embedder.calls == calls_before


def test_a_developer_turn_carrying_wisdom_runs_inside_the_enforced_network_boundary(settings, monkeypatch):
    """R2 on the Developer path, end to end through Developer.run_task and the real DevContainer.run:
    the prompt carries the passage; the container's only network is the internal one (created with
    --internal, so no route out); its only names are the selected engine's vendor hosts, which resolve
    to this run's allowlist proxy; and that proxy passes those hosts and nothing else. The job itself
    starts only from ask_developer's approval card (floor "ask")."""
    import subprocess

    from aura.capabilities import CAPABILITIES
    from aura.developer import container as dc
    from aura.developer.container import DevContainer, RunOutcome
    from aura.developer.engines import ClaudeCode, Engine
    from aura.wisdom import HEADING

    class Vendor(Engine):  # the selected engine, with Claude Code's real vendor hosts
        name, label, vendor, caps_cost, hosts = "claude", "Claude Code", "Anthropic", False, ClaudeCode.hosts

        def problem(self, secrets):
            return None

    aura_, _ = fenced_aura(settings)
    (settings.vault_dir / "notes.md").write_text("A note.\n", encoding="utf-8")
    docker_calls: list[list[str]] = []

    def docker(args, **_kw):
        docker_calls.append(list(args))
        out = {"logs": "READY\n", "version": "29.9.3\n"}.get(args[1], "")
        if args[1:3] == ["network", "create"]:
            out = NETWORK_ID + "\n"  # Docker prints the new network's ID
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(dc.subprocess, "run", docker)
    developer = aura_.toolbox.developer
    box = DevContainer(developer.container.sandbox, developer.secrets, aura_.toolbox.audit)
    monkeypatch.setattr(box, "problem", lambda: None)

    def ensure(_on_status):
        box.proxy_ip = box._network("docker")  # the real network step, against the recorded docker
        return "docker"

    monkeypatch.setattr(box, "ensure", ensure)
    seen: dict = {}

    def engine_run(docker_, name, engine, workspace, run_dir, prompt, *args, proxy_ip="", network="", **kw):
        seen.update(prompt=prompt, argv=box.argv(docker_, name, engine, workspace, run_dir, [], proxy_ip=proxy_ip,
                                                 network=network), hosts=engine.hosts)
        return RunOutcome(result="done")

    monkeypatch.setattr(box, "_run_engine", engine_run)
    developer.container, developer.engines = box, {"claude": Vendor()}

    developer.run_task("k", "Report what actually happened in the notes.", "claude", ".", aura_.toolbox.vault)

    assert HEADING in seen["prompt"]  # the Developer prompt carried the passage
    assert ["docker", "network", "create", "--internal"] == docker_calls[[c[1:3] for c in docker_calls].index(
        ["network", "create"])][:4]  # the network has no route out
    argv = seen["argv"]
    assert argv[argv.index("--network") + 1] == NETWORK_ID and argv.count("--network") == 1  # by ID, never name
    named = [argv[i + 1].split(":")[0] for i, a in enumerate(argv) if a == "--add-host"]
    assert named == list(ClaudeCode.hosts)  # only the selected engine's vendor hosts have a name
    assert any(c[1:4] == ["network", "connect", "--ip"] and NETWORK_ID in c for c in docker_calls)  # so is the proxy
    proxy = next(c for c in docker_calls if c[1] == "run" and any(a.startswith("ALLOW_HOSTS=") for a in c))
    assert f"ALLOW_HOSTS={','.join(ClaudeCode.hosts)}" in proxy  # the allowlist passes those and nothing else
    assert next(c for c in CAPABILITIES if c.name == "ask_developer").floor == "ask"  # the job needs a card


# Aura's round-3 HOLD (2026-12-13): the Developer job's card, exercised.

DEV_TASK = "Report what actually happened in the notes."


def _developer_aura(settings):
    from test_vault_tasks import FakeVaultContainer, aura_with

    note = settings.vault_dir / "Wisdom" / "The_Singularity_of_Purpose.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(NOTE, encoding="utf-8")
    (settings.vault_dir / "notes.md").write_text("A note.\n", encoding="utf-8")
    container = FakeVaultContainer(result="Read the notes.")
    aura_, _ = aura_with(settings, container, tool_turn(call("ask_developer", task=DEV_TASK)), AIMessage("ok"))
    aura_.toolbox.vault.corrections.add(FENCE_TEXT, scope="all", fence="Wisdom/*.md")
    aura.wisdom._index.embedder = None
    return aura_, container


@pytest.mark.parametrize("decision", ["pending", "denied"])
def test_a_pending_or_denied_developer_card_starts_no_job(settings, decision):
    aura_, container = _developer_aura(settings)
    events = list(aura_.stream("Ask the Developer: " + DEV_TASK))
    assert isinstance(events[-1], ApprovalNeeded) and events[-1].actions[0].tool == "ask_developer"
    assert events[-1].actions[0].args["task"] == DEV_TASK
    if decision == "denied":
        list(aura_.resume([False]))
    assert container.runs == []  # no Developer job started


def test_an_approved_developer_card_starts_the_wisdom_bearing_job(settings):
    aura_, container = _developer_aura(settings)
    list(aura_.stream("Ask the Developer: " + DEV_TASK))
    list(aura_.resume([True]))
    assert len(container.runs) == 1
    prompt = container.runs[0]["prompt"]
    assert aura.wisdom.HEADING in prompt and "> Say what you will do" in prompt
