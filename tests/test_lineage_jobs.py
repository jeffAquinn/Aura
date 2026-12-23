"""Security T4i: jobs have their own names in the lineage records (docs/security-containment-plan.md,
Aura's rulings of 2026-12-22). Synthetic data only; a fake container plays the engine."""

from __future__ import annotations

import hashlib

import pytest
from conftest import call, tool_turn
from langchain_core.messages import AIMessage
from test_lineage import flag, thread_of
from test_vault_tasks import TASK, FakeVaultContainer, aura_with, run, tidy, vault_files  # noqa: F401

from aura.lineage import holder
from aura.tools.vault import VaultError


def job_of(aura) -> str:
    started = [e for e in aura.toolbox.audit.entries() if e["event"] == "vault_task_started"]
    return holder("job", started[-1]["task"])


def hand_off(settings, writer=tidy, allow=True):
    """A conversation hands the whole Vault to Claude Code, and the user answers every change."""
    aura, model = aura_with(settings, FakeVaultContainer(writer),
                            tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Done."))
    run(aura.stream("Have Claude Code file my forms note."))
    _, per_file = run(aura.resume([True]))
    if per_file is not None:
        run(aura.resume([allow] * len(per_file.actions)))
    return aura, model


# ── T4i-1: a Developer vault task ───────────────────────────────────────────────────────────


def test_a_vault_task_is_recorded_under_its_own_name_and_linked_both_ways(settings, vault_files):  # noqa: F811
    aura, _ = hand_off(settings)
    records, job, thread = aura.toolbox.lineage, job_of(aura), thread_of(aura)
    assert records.known(job) and not records.unknown_history(job)
    links = {tuple(row) for row in records._db.execute("SELECT parent, child FROM links")}
    assert (thread, job) in links and (job, thread) in links  # the task goes in, the result comes back
    given = {row[0] for row in records._db.execute("SELECT digest FROM edges WHERE kind = 'in' AND holder = ?", (job,))}
    assert hashlib.sha256(b"# The Forms\nThe Good, the True.\n").hexdigest() in given  # what it was given, before it ran
    wrote = {row[0] for row in records._db.execute("SELECT holder FROM edges WHERE kind = 'out'")}
    assert wrote == {job}  # what was written back is the job's output, not the conversation's


def test_a_hold_on_what_a_job_was_given_reaches_what_it_wrote_and_the_conversation(settings, vault_files):  # noqa: F811
    aura, _ = hand_off(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    assert "- Forms" in vault.read("Map_of_the_Ascent.md")
    (vault.root / "copy-of-forms.md").write_text("# The Forms\nThe Good, the True.\n")  # the bytes the job was given
    flag(settings, aura, "copy-of-forms.md")
    assert records.blocks(job_of(aura), vault.policy()) and records.blocks(thread_of(aura), vault.policy())
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("Map_of_the_Ascent.md")  # the job rewrote it after it was given the held file


def test_a_job_started_from_an_unknown_history_hands_that_on(settings, vault_files):  # noqa: F811
    aura, _ = aura_with(settings, FakeVaultContainer(tidy),
                        tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Done."))
    aura.open_chat("from-before-t4", [{"role": "user", "text": "Earlier."}])  # the conversation's history is unknown
    run(aura.stream("Have Claude Code file my forms note."))
    run(aura.resume([True]))
    assert aura.toolbox.lineage.unknown_history(job_of(aura))


def test_a_job_whose_record_cant_be_started_doesnt_start(settings, vault_files):  # noqa: F811
    container = FakeVaultContainer(tidy)
    aura, _ = aura_with(settings, container,
                        tool_turn(call("ask_developer", task=TASK, engine="Claude Code")), AIMessage("Done."))
    run(aura.stream("Have Claude Code file my forms note."))
    aura.toolbox.lineage.close()
    events, _ = run(aura.resume([True]))
    assert container.runs == []  # the engine never saw the copy
    said = "".join(getattr(event, "text", "") for event in events)
    assert "Not started" in said and not list(aura.settings.dev_dir.glob("v-*"))



def test_a_job_is_linked_both_ways_before_it_starts(settings, vault_files):  # noqa: F811
    # Code review, 2026-12-23: the link back was written after the engine ran, so a failure in between
    # left a summary that could be returned with no link.
    from aura import lineage as lin
    from aura.developer.workflow import Developer
    aura, _ = aura_with(settings, FakeVaultContainer(tidy), AIMessage("Done."))
    records, thread = aura.toolbox.lineage, holder("thread", "t-asks")
    records.begin(thread)
    with lin.acting_for(thread):
        assert Developer._begin_job(aura.toolbox.vault, "v-0000beef") == thread
    links = {tuple(row) for row in records._db.execute("SELECT parent, child FROM links")}
    job = holder("job", "v-0000beef")
    assert (thread, job) in links and (job, thread) in links


# ── T4i-2: a Neo session ────────────────────────────────────────────────────────────────────
# Aura's rulings (2026-12-23): the whole copy is the session's input; what a Ship writes is its
# output; a session with no record ships nothing while a hold is active; a copied file is judged by
# what was recorded when it was copied.


def neo(settings):
    """A real HolAgent on the Vault of an Aura whose holds and lineage records are wired."""
    from test_hol_agent import DeveloperStub

    from aura.hol_agent import HolAgent
    aura, _ = aura_with(settings, FakeVaultContainer(tidy), AIMessage("Done."))
    project = settings.vault_dir / "Aura"
    project.mkdir(parents=True, exist_ok=True)
    (project / "answer.txt").write_text("original")
    return HolAgent(DeveloperStub(settings), aura.toolbox.vault, aura.toolbox.audit), aura, project


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def edges(records, kind: str, who: str) -> set[str]:
    return {row[0] for row in records._db.execute("SELECT digest FROM edges WHERE kind = ? AND holder = ?", (kind, who))}


@pytest.mark.usefixtures("editing_turns")
def test_a_neo_sessions_copy_is_its_input_and_what_it_ships_is_its_output(settings):
    agent, aura, project = neo(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    (vault.root / "source.md").write_text("SOURCE-MARK figures\n")
    agent.start("terminal", "review", "Make the requested scoped change.", "codex", project)
    who = holder("neo", agent.sessions["terminal"].root.name)
    assert records.known(who) and not records.unknown_history(who)
    assert {sha(b"SOURCE-MARK figures\n"), sha(b"original")} <= edges(records, "in", who)  # before any turn
    result = agent.send("terminal", "Change answer.txt.")
    agent.decide("terminal", [True] * len(result["changes"]), override="test: allowed before Review")
    assert (project / "answer.txt").read_text() == "changed by the isolated assistant"
    assert sha(b"changed by the isolated assistant") in edges(records, "out", who)  # the Ship is the session's
    agent.stop("terminal")
    log = next((vault.root / "Neo_Logs").glob("*/*.jsonl.gz"))
    summary = log.with_name(log.name.removesuffix(".jsonl.gz") + ".md")
    assert {sha(log.read_bytes()), sha(summary.read_bytes())} <= edges(records, "out", who)  # its log and summary too
    flag(settings, aura, "source.md")  # something the session was given
    held = vault.policy().digests
    assert {sha(b"changed by the isolated assistant"), sha(log.read_bytes()), sha(summary.read_bytes())} <= held
    with pytest.raises(VaultError, match="unavailable"):
        vault.read("Aura/answer.txt")


def test_a_session_with_no_record_ships_nothing_while_a_hold_is_active(settings, tmp_path):
    # A kept session from before T4i: its history is unknown, for that session alone (ruling E).
    from types import SimpleNamespace

    from aura.developer import vault_tasks as vt
    from aura.hol_agent import HolAgent, ShipRefused
    _, aura, _ = neo(settings)
    vault = aura.toolbox.vault
    (vault.root / "Project").mkdir()
    (vault.root / "Project" / "source.md").write_bytes(b"input")
    work = tmp_path / "work"
    copy = vt.prepare(vault, "Project", work)
    (work / "report.md").write_bytes(b"report")
    changes = vt.collect(vault, copy, work)
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")  # a hold that touches nothing of the copy
    assert not vt.blocked(vault, copy, changes, [True])
    with pytest.raises(ShipRefused, match="unavailable"):
        HolAgent._ship(SimpleNamespace(vault=vault), "h-0ld5e551", "", "", None, copy, work, changes, [True], "override", "test")
    assert not (vault.root / "Project" / "report.md").exists()


def test_a_file_put_back_into_the_workspace_is_recorded_and_a_held_one_is_refused(settings, tmp_path):
    from types import SimpleNamespace

    from aura.hol_agent import HolAgent, HolAgentError
    _, aura, _ = neo(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    agent, work = SimpleNamespace(vault=vault), tmp_path / "work"
    work.mkdir()
    (vault.root / "note.md").write_text("the Vault's version now\n")
    (work / "note.md").write_text("Neo's version\n")
    change = SimpleNamespace(path="note.md", kind="modify")
    HolAgent._put_back(agent, work, change, "h-12345678")
    assert (work / "note.md").read_text() == "the Vault's version now\n"
    assert sha(b"the Vault's version now\n") in edges(records, "in", holder("neo", "h-12345678"))
    (work / "note.md").write_text("Neo's version\n")
    flag(settings, aura, "note.md")
    with pytest.raises(HolAgentError, match="unavailable"):
        HolAgent._put_back(agent, work, change, "h-12345678")
    assert (work / "note.md").read_text() == "Neo's version\n"  # nothing of the held file arrived, and nothing was lost
    assert [p.name for p in work.iterdir()] == ["note.md"]


def test_the_outcomes_log_is_held_with_any_session_that_wrote_in_it_and_taints_no_other(settings):
    # One file for every session. It has its own holder, and each session that adds a line is linked
    # into it: a hold on that session reaches every version of the log, and never the next session
    # to append (code review, 2026-12-23).
    agent, aura, _ = neo(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    first, second = holder("neo", "h-aaaa1111"), holder("neo", "h-bbbb2222")
    (vault.root / "report.md").write_text("SOURCE-MARK\n")
    for who in (first, second):
        records.begin(who)
    records.read(first, vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    assert agent.outcomes.record("sandbox-miss", "jq", "the check needs it", holder=first)
    earlier = agent.outcomes.path.read_bytes()
    assert agent.outcomes.record("sandbox-miss", "yq", "another check needs it", holder=second)
    assert agent.outcomes.record("sandbox-miss", "rg", "a third", holder=None)  # no session of its own
    flag(settings, aura, "report.md")
    policy = vault.policy()
    assert {sha(earlier), sha(agent.outcomes.path.read_bytes())} <= policy.digests
    assert records.blocks(first, policy) and not records.blocks(second, policy)


def test_a_log_line_whose_record_cant_be_saved_is_not_written(settings, monkeypatch):
    agent, aura, _ = neo(settings)
    records = aura.toolbox.lineage
    assert agent.outcomes.record("sandbox-miss", "jq", "the check needs it")
    before = agent.outcomes.path.read_bytes()

    def fails(*args, **kwargs):
        raise OSError("the records can't be written")
    monkeypatch.setattr(records, "added_to", fails)
    monkeypatch.setattr(records, "wrote", fails)
    assert not agent.outcomes.record("sandbox-miss", "yq", "another")
    assert agent.outcomes.path.read_bytes() == before
    agent.log.record("h-cccc3333", "2026-12-23T00:00:00+00:00", "session_started", engine="codex")
    assert not list((aura.toolbox.vault.root / "Neo_Logs").glob("*/h-cccc3333*.jsonl.gz"))


@pytest.mark.usefixtures("editing_turns")
def test_a_staged_source_is_copied_checked_and_recorded_before_it_is_mounted(settings):
    # Code review, 2026-12-23: mounted live from the Vault, it was an input nothing checked or recorded.
    from aura.hol_agent import HolAgentError
    agent, aura, project = neo(settings)
    vault, records = aura.toolbox.vault, aura.toolbox.lineage
    staged = vault.root / "The_Interface_Many/Neo/Incoming/source"
    staged.mkdir(parents=True)
    (staged / "page.md").write_text("STAGED-MARK notes\n")
    agent.start("terminal", "neo_session_protocol", "Run the bounded intake.", "codex", project)
    who = holder("neo", agent.sessions["terminal"].root.name)
    result = agent.send("terminal", "Inspect the staged source.", staged_path="/vault/The_Interface_Many/Neo/Incoming/source")
    mounted = agent.developer.container.mounts[-1][0]
    assert (mounted / "page.md").read_text() == "STAGED-MARK notes\n" and not mounted.is_relative_to(vault.root)
    assert sha(b"STAGED-MARK notes\n") in edges(records, "in", who)
    agent.decide("terminal", [False] * len(result["changes"]))
    flag(settings, aura, "The_Interface_Many/Neo/Incoming/source/page.md")
    calls = agent.developer.container.calls
    with pytest.raises(HolAgentError, match="unavailable"):
        agent.send("terminal", "Now implement from it.")
    assert agent.developer.container.calls == calls  # the engine never ran on it
    agent.stop("terminal")


@pytest.mark.usefixtures("editing_turns")
def test_a_recorded_session_untouched_by_a_hold_still_ships_while_one_is_active(settings):
    # The positive case, and the gate that is asked again just before the write.
    agent, aura, project = neo(settings)
    vault = aura.toolbox.vault
    agent.start("terminal", "review", "Make the requested scoped change.", "codex", project)
    result = agent.send("terminal", "Change answer.txt.")
    (vault.root / "Chats").mkdir(exist_ok=True)  # saved chats are left out of Neo's copy
    (vault.root / "Chats" / "2026-12-01 0900 An old chat.md").write_text("an old chat\n")
    flag(settings, aura, "Chats/2026-12-01 0900 An old chat.md")  # nothing the session was given
    agent.decide("terminal", [True] * len(result["changes"]), override="test: allowed before Review")
    assert (project / "answer.txt").read_text() == "changed by the isolated assistant"
    agent.stop("terminal")


def test_the_next_session_is_linked_from_the_one_whose_chat_it_carries(settings):
    from types import SimpleNamespace
    agent, aura, _ = neo(settings)
    records = aura.toolbox.lineage
    first, second = holder("neo", "h-aaaa1111"), holder("neo", "h-bbbb2222")
    records.begin(first)
    ended = SimpleNamespace(root=SimpleNamespace(name="h-aaaa1111"), chatview=[("User", "Plan the change."), ("Trinity", "Here is the plan.")],
                            chat_forgotten=0)
    agent._keep_chat(ended)
    assert agent._carry_chat("h-bbbb2222")[1] == [("User", "Plan the change."), ("Trinity", "Here is the plan.")]
    assert (first, second) in {tuple(row) for row in records._db.execute("SELECT parent, child FROM links")}
    (aura.toolbox.vault.root / "report.md").write_text("SOURCE-MARK\n")
    records.read(first, aura.toolbox.vault.root / "report.md", sha(b"SOURCE-MARK\n"))
    flag(settings, aura, "report.md")
    assert agent._carry_chat("h-dddd4444") == ("", [])  # a hold reaches the earlier session: its words aren't carried


def test_a_copys_recorded_times_survive_being_saved_and_read_back(settings, tmp_path):
    from aura.developer import vault_tasks as vt
    from aura.developer.workflow import VaultTask
    _, aura, _ = neo(settings)
    vault = aura.toolbox.vault
    (vault.root / "Project").mkdir()
    (vault.root / "Project" / "source.md").write_bytes(b"input")
    copy = vt.prepare(vault, "Project", tmp_path / "work")
    assert copy.times == {"source.md": (vault.root / "Project" / "source.md").stat().st_mtime_ns}
    task = VaultTask(id="v-0000beef", engine="claude", task="x", copy=copy)
    assert VaultTask.restore(task.record("k")).copy.times == copy.times
    (vault.root / "elsewhere.md").write_text("unrelated\n")
    flag(settings, aura, "elsewhere.md")  # a hold, the records certain: no line is drawn
    copy.times.clear()
    (tmp_path / "work" / "report.md").write_bytes(b"report")
    assert not vt.blocked(vault, copy, vt.collect(vault, copy, tmp_path / "work"), [True])  # no time recorded, and none needed
