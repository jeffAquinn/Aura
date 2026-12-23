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
