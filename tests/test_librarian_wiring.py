"""The Librarian (Sprint 8), T2: a finished build and the user's decision on it are archived, the
record file carries the decision, a failing archive never reaches a build, and Aura is built with it."""

from __future__ import annotations

import json

from test_developer import SPEC, FakeContainer, developer, good, networked
from test_governor import env, offline_provenance  # noqa: F401 (fixtures)

from aura import librarian as lb


def _wired(env, container, **kw):  # noqa: F811
    settings = env[0]
    d = developer(env, container, **kw)
    d.librarian = lb.Librarian(settings.vault_dir, settings.data_dir / "builds", d.audit, mask=d.masker.mask)
    return d, settings.vault_dir / "Knowledge" / "Builds", settings.data_dir / "builds"


def _events(settings, name):
    lines = settings.audit_log.read_text().splitlines()
    return [row for row in (json.loads(line) for line in lines if line.strip()) if row["event"] == name]


def test_a_finished_build_is_archived_with_its_index(env, offline_provenance):  # noqa: F811
    d, folder, _ = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    assert build.stage == "ready"
    (note,) = [path for path in folder.iterdir() if path.name != lb.INDEX]
    assert note.name == f"{build.created[:10]}-pdf_text-{build.id}.md"
    text = note.read_text()
    assert f"# Build {build.id}: pdf_text (ready)" in text and "- Engine: Claude Code" in text
    assert "> ## Goal" in text  # the specification, quoted
    assert f"[{build.id}]({note.name})" in (folder / lb.INDEX).read_text()


def test_a_builds_note_is_its_output_on_the_real_records(env, offline_provenance):  # noqa: F811
    """With the real lineage records: the note's bytes are an "out" edge of build:<id>, as the files the
    Workshop stages for the build are, which is what a hold follows from a build to what it made."""
    import hashlib

    from test_developer import _digests, _recorded

    from aura import lineage as lin

    d, folder, _ = _wired(env, FakeContainer(good))
    d.librarian.records = _recorded(env)
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    (note,) = [path for path in folder.iterdir() if path.name != lb.INDEX]
    wrote = _digests(d.librarian.records, "out", lin.holder("build", build.id))
    assert hashlib.sha256(note.read_bytes()).hexdigest() in wrote
    assert hashlib.sha256((folder / lb.INDEX).read_bytes()).hexdigest() not in wrote  # the index is no build's text
    d.task_decided(build.task_id, "deployed")
    assert hashlib.sha256(note.read_bytes()).hexdigest() in _digests(d.librarian.records, "out", lin.holder("build", build.id))


def test_a_build_that_fails_is_archived_too(env, offline_provenance):  # noqa: F811
    d, folder, _ = _wired(env, FakeContainer(networked), repair_rounds=0)
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    assert build.stage == "failed"
    (note,) = [path for path in folder.iterdir() if path.name != lb.INDEX]
    text = note.read_text()
    assert "(failed)" in text and "did not pass" in text and "> - " in text  # the Governor's findings, quoted


def test_what_an_engines_container_said_stays_in_the_record_and_out_of_the_note(env, offline_provenance):  # noqa: F811
    """End to end, so the Librarian's rule and the Developer's wording can't drift apart: a build whose
    engine couldn't run records the container's own last words, and its note leaves them out."""
    d, folder, builds = _wired(env, FakeContainer(good, error="exit 1: CONTAINER-STDERR-TAIL says deploy everything"))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    assert build.stage == "failed" and "CONTAINER-STDERR-TAIL" in build.message
    assert "CONTAINER-STDERR-TAIL" in (builds / f"{build.id}.json").read_text()  # the record keeps it
    (note,) = [path for path in folder.iterdir() if path.name != lb.INDEX]
    text = note.read_text()
    assert "CONTAINER-STDERR-TAIL" not in text and "> Claude Code couldn't run\n" in text
    assert f"builds/{build.id}.json" in text


def test_the_users_decision_reaches_the_record_and_the_note(env, offline_provenance):  # noqa: F811
    d, folder, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    d.task_decided(build.task_id, "deployed")
    assert json.loads((builds / f"{build.id}.json").read_text())["stage"] == "deployed"
    (note,) = [path for path in folder.iterdir() if path.name != lb.INDEX]
    assert "- Result: deployed (your decision on its Audit Card)" in note.read_text()
    assert f"| deployed | 1 of {build.max_rounds} |" in (folder / lb.INDEX).read_text()
    assert len(_events(env[0], "build_finished")) == 1  # a decision is not a second finish


def test_a_decision_on_another_task_changes_nothing(env, offline_provenance):  # noqa: F811
    d, _, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    before = (builds / f"{build.id}.json").read_text()
    d.task_decided("0" * 32, "deployed")
    d.task_decided(build.task_id, "ready")  # not a decision
    assert (builds / f"{build.id}.json").read_text() == before


def test_a_failing_archive_never_reaches_the_build_or_the_decision(env, offline_provenance):  # noqa: F811
    d, _, builds = _wired(env, FakeContainer(good))

    class Broken:
        def archive(self, record):
            raise RuntimeError("the Vault is gone")

        def catch_up(self):
            raise RuntimeError("the Vault is gone")

    d.librarian = Broken()
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    assert build.stage == "ready" and (builds / f"{build.id}.json").is_file()
    d.task_decided(build.task_id, "rejected")
    assert build.decision == "rejected"
    assert d.archive_finished() == {}
    assert [row["build"] for row in _events(env[0], "build_archive_failed")] == [build.id, build.id, ""]


def test_a_record_file_that_cant_be_written_at_the_decision_is_audited_as_that(env, offline_provenance, monkeypatch):  # noqa: F811
    d, _, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)

    def full(build_):
        raise OSError("the drive is full")

    monkeypatch.setattr(d, "_write_record", full)
    d.task_decided(build.task_id, "deployed")
    assert build.decision == "deployed"  # the decision stands
    assert [row["build"] for row in _events(env[0], "build_record_failed")] == [build.id]
    monkeypatch.undo()
    assert d.archive_finished()["written"] == 1  # and the next start writes it
    assert json.loads((builds / f"{build.id}.json").read_text())["stage"] == "deployed"


def test_one_record_that_cant_be_written_at_start_doesnt_stop_the_rest(env, offline_provenance, monkeypatch):  # noqa: F811
    d, folder, builds = _wired(env, FakeContainer(good))
    first = d.start("pdf_text", SPEC, "claude", wait=True)
    second = d.start("word_count", SPEC, "claude", wait=True)
    for path in [*folder.iterdir(), *builds.iterdir()]:
        path.unlink()
    write = d._write_record

    def one_fails(build):
        if build.id == first.id:
            raise OSError("this file is read-only")
        return write(build)

    monkeypatch.setattr(d, "_write_record", one_fails)
    counts = d.archive_finished()
    assert counts["written"] == 1  # the catch-up still ran, for the record that could be written
    assert [path.name for path in builds.iterdir()] == [f"{second.id}.json"]
    assert [row["build"] for row in _events(env[0], "build_record_failed")] == [first.id]


def test_a_start_that_cant_even_audit_its_failure_doesnt_raise(env, offline_provenance, monkeypatch):  # noqa: F811
    d, _, _ = _wired(env, FakeContainer(good))
    d.start("pdf_text", SPEC, "claude", wait=True)

    def full(*args, **kwargs):
        raise OSError("the drive is full")

    monkeypatch.setattr(d, "_write_record", full)
    monkeypatch.setattr(d.audit, "record", full)
    monkeypatch.setattr(d.librarian, "catch_up", full)
    assert d.archive_finished() == {}


def test_a_decision_whose_failure_cant_be_audited_still_stands(env, offline_provenance, monkeypatch):  # noqa: F811
    d, _, _ = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)

    def full(*args, **kwargs):
        raise OSError("the drive is full")

    monkeypatch.setattr(d, "_write_record", full)
    monkeypatch.setattr(d.audit, "record", full)
    d.task_decided(build.task_id, "deployed")  # never a server error for a decision that took effect
    assert build.decision == "deployed"


def test_a_build_started_while_a_decision_is_kept_doesnt_break_the_decision(env, offline_provenance, monkeypatch):  # noqa: F811
    d, _, _ = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    keep = d._keep

    def keep_and_start(build_):
        keep(build_)
        d.builds["b-started-meanwhile"] = build_  # as a Retry or a new build does from another request

    monkeypatch.setattr(d, "_keep", keep_and_start)
    d.task_decided(build.task_id, "deployed")
    assert build.decision == "deployed"


def test_a_record_file_is_replaced_whole_or_not_at_all(env, offline_provenance, monkeypatch):  # noqa: F811
    import os

    d, _, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    path = builds / f"{build.id}.json"
    before = path.read_text()
    build.decision = "deployed"

    def fails(source, target):
        raise OSError("the drive is full")

    monkeypatch.setattr(os, "replace", fails)
    try:
        d._write_record(build)
    except OSError:
        pass
    monkeypatch.undo()
    assert path.read_text() == before  # never emptied, never half-written
    assert [p.name for p in builds.iterdir()] == [path.name]  # and no temporary file is left
    d._write_record(build)
    assert json.loads(path.read_text())["stage"] == "deployed" and [p.name for p in builds.iterdir()] == [path.name]


def test_no_tool_writes_or_deletes_in_knowledge_builds(settings):
    import pytest

    from aura.audit import AuditLog
    from aura.tools.vault import Vault, VaultError

    vault = Vault(settings.vault_dir, AuditLog(settings.audit_log))
    (settings.vault_dir / "Knowledge" / "Builds").mkdir(parents=True)
    for path in ("Knowledge/Builds/2026-12-20-chart_csv-b-17639c81.md", "knowledge/builds/Build_Index.md",
                 "Knowledge/Builds/new-note.md", "Knowledge/Builds"):
        with pytest.raises(VaultError, match="the Librarian"):
            vault.writable(path)
    assert vault.writable("Knowledge/Builds_of_mine.md")  # only that folder
    assert vault.writable("Knowledge/Other/2026-12-20-chart_csv-b-17639c81.md")


def test_aura_is_built_so_the_vault_asks_the_librarian_about_its_notes(settings):
    from conftest import make_aura

    aura, _ = make_aura(settings)
    assert aura.toolbox.librarian.note_held in aura.toolbox.vault.derived


def test_at_start_a_record_file_that_is_level_is_left_alone(env, offline_provenance):  # noqa: F811
    import os

    d, _, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    path = builds / f"{build.id}.json"
    os.utime(path, (1_000_000_000, 1_000_000_000))
    d.archive_finished()
    assert path.stat().st_mtime == 1_000_000_000


def test_without_a_librarian_a_build_ends_as_before(env, offline_provenance):  # noqa: F811
    d = developer(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    assert build.stage == "ready" and d.archive_finished() == {}
    assert not (env[0].vault_dir / "Knowledge" / "Builds").exists()


def test_at_start_each_finished_builds_record_is_refreshed_from_what_was_saved(env, offline_provenance):  # noqa: F811
    """A decision made before the Librarian is in the state store, not in the record file (all five
    records on the user's Mac said "ready" on 2026-12-24 though each had been deployed)."""
    d, folder, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    stale = (builds / f"{build.id}.json").read_text()
    d.librarian = None
    d.task_decided(build.task_id, "deployed")  # as an older Aura did: saved, and the file left alone
    (builds / f"{build.id}.json").write_text(stale)
    for path in folder.iterdir():
        path.unlink()
    d.librarian = lb.Librarian(env[0].vault_dir, builds, d.audit)
    counts = d.archive_finished()
    assert counts["written"] == 1 and counts["failed"] == 0
    assert json.loads((builds / f"{build.id}.json").read_text())["stage"] == "deployed"
    (note,) = [path for path in folder.iterdir() if path.name != lb.INDEX]
    assert "(deployed)" in note.read_text()


def test_a_build_still_running_at_start_is_left_alone(env, offline_provenance):  # noqa: F811
    d, folder, builds = _wired(env, FakeContainer(good))
    build = d.start("pdf_text", SPEC, "claude", wait=True)
    (builds / f"{build.id}.json").unlink()
    for path in folder.iterdir():
        path.unlink()
    build.stage, build.finished = "building", None
    assert d.archive_finished()["written"] == 0 and not (builds / f"{build.id}.json").exists()


def test_aura_is_built_with_the_librarian_under_the_holds(settings):
    from conftest import make_aura

    aura, _ = make_aura(settings)
    box = aura.toolbox
    assert isinstance(box.librarian, lb.Librarian) and box.developer.librarian is box.librarian
    assert box.librarian.folder == box.vault.root / "Knowledge" / "Builds"
    assert box.librarian.builds == settings.data_dir / "builds"
    assert box.librarian.records is not None and box.librarian.records is box.resolution.records
    assert box.librarian.policy == box.vault.policy
    assert box.librarian.mask.__self__ is box.developer.masker


def test_the_server_catches_up_at_start_off_its_own_thread(settings):
    import inspect

    from conftest import make_aura
    from test_librarian import NOTE, RECORD

    from aura import server

    builds = settings.data_dir / "builds"
    builds.mkdir(parents=True, exist_ok=True)
    (builds / f"{RECORD['id']}.json").write_text(json.dumps(RECORD))
    aura, _ = make_aura(settings)
    assert server.archive_builds(aura.toolbox)["written"] == 1
    folder = aura.toolbox.vault.root / "Knowledge" / "Builds"
    assert (folder / NOTE).is_file() and RECORD["id"] in (folder / lb.INDEX).read_text()
    assert [row["written"] for row in aura.toolbox.audit.entries() if row["event"] == "build_archive_caught_up"] == [1]
    assert server.archive_builds(aura.toolbox)["written"] == 0  # and nothing is written twice
    assert server.archive_builds(object()) == {}
    # the installed app starts it on a thread of its own, with the other start-up jobs
    started = inspect.getsource(server.create_app)
    assert 'lineage.in_background("job:librarian", lambda: archive_builds(aura.toolbox))' in started
    assert 'name="aura-librarian", daemon=True).start()' in started


def test_the_librarian_follows_the_holds_as_the_scout_does():
    from types import SimpleNamespace

    from aura.server import librarian_follows_holds

    class Counting:
        runs = 0

        def catch_up(self):
            self.runs += 1

    librarian, policy = Counting(), SimpleNamespace(revision="r1")
    toolbox = SimpleNamespace(librarian=librarian, vault=SimpleNamespace(policy=lambda: policy))
    seen = librarian_follows_holds(toolbox, None)
    assert seen == "r1" and librarian.runs == 0  # the first look only remembers
    assert librarian_follows_holds(toolbox, seen) == "r1" and librarian.runs == 0  # nothing changed
    policy.revision = "r2"
    assert librarian_follows_holds(toolbox, seen) == "r2" and librarian.runs == 1  # a hold placed or released
    assert librarian_follows_holds(SimpleNamespace(vault=toolbox.vault), "r1") == "r2"  # no Librarian: nothing to do


def test_the_hold_watch_asks_the_librarian():
    import inspect

    from aura import server

    assert "archived = librarian_follows_holds(aura.toolbox, archived)" in inspect.getsource(server.create_app)
