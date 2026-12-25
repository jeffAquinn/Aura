import gzip
import json
from types import SimpleNamespace

import pytest

from aura.audit import AuditLog
from aura.developer.vault_tasks import prepare
from aura.holds import EMPTY as EMPTY_HOLDS
from aura.moments.service import Moments
from aura.private_places import MOMENTS
from aura.tools import vault_map
from aura.tools.sandbox import Sandbox
from aura.tools.vault import Vault, VaultError


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    return Vault(root, AuditLog(tmp_path / "audit.jsonl"))


def test_private_even_when_chats_allowed(vault, tmp_path):
    folder = vault.root / MOMENTS
    folder.mkdir(parents=True)
    note = folder / "secret.md"
    note.write_text("unlisted discovery")
    (vault.root / "alias").symlink_to(note)
    for path in (MOMENTS, str(note), "alias", MOMENTS.lower()):
        with pytest.raises(VaultError):
            vault.resolve(path)
    assert vault.search("unlisted").startswith("No file")
    assert "Moments" not in vault.list("The_Witness_Relational")
    work = tmp_path / "work"
    work.mkdir()
    prepare(vault, "The_Witness_Relational", work)
    assert not (work / "Moments").exists()
    sandbox = Sandbox("test", vault.root, 1, vault.audit)
    sandbox.holds = SimpleNamespace(snapshot=lambda: EMPTY_HOLDS)  # wired, nothing held
    for private in (True, False):
        copy = tmp_path / "a-copy"  # T3: a copy is mounted, never the Vault itself
        (copy / MOMENTS).mkdir(parents=True, exist_ok=True)
        assert f"/vault/{MOMENTS}:ro,size=4k" in sandbox.command("docker", "x", private=private, mounts=((copy, "/vault"),))


def test_review(vault, tmp_path):
    vault_map.seed(vault)
    witness = vault.root / "The_Witness_Relational/Witness_Log.md"
    witness.write_text("leave alone")
    service = Moments(tmp_path / "data", vault.root)
    draft = service.create("awe-ha", "earlier", "private insight")
    folder = vault.root / MOMENTS
    assert not folder.exists()
    with pytest.raises(ValueError):
        service.approve(draft.id, draft.revision)
    confirmed = service.acknowledge(draft.id, draft.revision)
    assert not folder.exists()
    record = service.approve(confirmed.id, confirmed.revision)
    assert service.records() == [record]
    note = folder / "Awe-ha_Moments" / f"{record.id}.md.gz"
    assert "private insight" in gzip.decompress(note.read_bytes()).decode()
    index = folder / "Moments_Index.md.gz"
    assert note.name in gzip.decompress(index.read_bytes()).decode()
    assert "private insight" not in vault.audit.path.read_text()
    assert "Moments_Index.md.gz" in vault_map.state_text(vault)
    assert note.name not in vault_map.map_text(vault, vault_map.date.today())
    service.delete(record.id, record.revision)
    assert not note.exists() and note.name not in gzip.decompress(index.read_bytes()).decode()
    assert service.records() == []
    assert witness.read_text() == "leave alone"
    assert not list((vault.root / "Wisdom").iterdir())


def test_dismiss_timeout_replay_and_invalid_input(vault, tmp_path):
    now = [0]
    service = Moments(tmp_path / "data", vault.root, clock=lambda: now[0])
    for value in ("", "x" * 1001, "foo\n# injected", "bad\x1b", "  "):
        with pytest.raises(ValueError):
            service.create("awe-ha", value, "now")
    draft = service.create("awe-ha", "then", "now")
    service.dismiss(draft.id, 1)
    with pytest.raises(ValueError):
        service.acknowledge(draft.id, 1)
    draft = service.create("breakthrough", "then", "now")
    now[0] += 901
    with pytest.raises(ValueError):
        service.approve(draft.id, 1)
    assert not (tmp_path / "data").exists()
    item = service.create("breakthrough", "then", "now")
    saved = service.approve(item.id, 1)
    assert saved.validation == "inconclusive"
    with pytest.raises(ValueError):
        service.approve(item.id, 1)
    with pytest.raises(ValueError):
        service.delete(saved.id, 1)
    assert service.records() == [saved]


def test_refuse_escape_and_user_files(vault, tmp_path):
    folder = vault.root / MOMENTS
    folder.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    sub = folder / "Breakthrough_Moments"
    sub.symlink_to(outside)
    service = Moments(tmp_path / "data", vault.root)
    item = service.create("breakthrough", "then", "now")
    with pytest.raises(OSError):
        service.approve(item.id, 1)
    assert not list(outside.iterdir())
    sub.unlink()
    index = folder / "Moments_Index.md.gz"
    index.write_text("personal index")
    with pytest.raises(ValueError):
        service.approve(item.id, 1)
    assert service.records() == []
    assert index.read_text() == "personal index"


def test_recover_interruption_and_delete(vault, tmp_path, monkeypatch):
    from aura.moments import store

    service = Moments(tmp_path / "data", vault.root)
    item = service.create("breakthrough", "then", "unique change")
    original = store.replace

    def interrupt(fd, name, content):
        if name == "Moments_Index.md.gz":
            raise OSError("simulated interruption")
        original(fd, name, content)

    monkeypatch.setattr(store, "replace", interrupt)
    with pytest.raises(OSError):
        service.approve(item.id, 1)
    monkeypatch.setattr(store, "replace", original)
    later = Moments(tmp_path / "data", vault.root)
    (saved,) = later.records()
    assert saved.id == item.id
    with pytest.raises(ValueError):
        service.approve(item.id, 1)
    index = vault.root / MOMENTS / "Moments_Index.md.gz"
    assert gzip.decompress(index.read_bytes()).decode().count("](") == 1
    index.unlink()
    assert later.records() == [saved] and index.exists()
    later.delete(saved.id, saved.revision)
    with pytest.raises(ValueError):
        service.approve(item.id, 1)
    assert "unique change" not in gzip.decompress((tmp_path / "data/moments/state.json.gz").read_bytes()).decode()
    assert later.records() == []


def test_cli_review_is_separate_from_saving(vault, tmp_path, monkeypatch):
    from aura.moments.__main__ import review

    service = Moments(tmp_path / "data", vault.root)
    answers = iter(["before", "after", "yes", "no", "before", "after", "yes", "save"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert review(service, "awe-ha") is None
    assert service.records() == []
    assert review(service, "awe-ha") == "approved"
    assert len(service.records()) == 1


def test_prediction_needs_comparable_obstacle_pivot_and_no_regression():
    from aura.moments.breakthrough import evaluate
    from aura.moments.evidence import Check, Prediction

    context = {"plan_id": "plan1", "conditions": "fixture1"}
    prediction = Prediction(
        **context,
        revision=2,
        target="contains benchmark result",
        previous_approach="single route",
        next_approach="split routes",
        pivot_ref="decision1",
        essential=frozenset({"compatibility"}),
    )
    old = Check(
        **context, revision=2, criterion=prediction.target, kind="contains", status="failed", reference="a"
    )
    guard = Check(
        **context, revision=2, criterion="compatibility", kind="contains", status="passed", reference="b"
    )
    fixed = old.model_copy(update={"revision": 3, "status": "passed", "reference": "c"})
    kept = guard.model_copy(update={"revision": 3, "reference": "d"})
    before, after = (old, guard), (fixed, kept)
    assert evaluate(prediction, before, after) == "verified"
    assert evaluate(prediction, before, (fixed, kept.model_copy(update={"status": "failed"}))) == "disproven"
    assert evaluate(prediction, before, (fixed,)) == "inconclusive"
    assert evaluate(prediction, (old.model_copy(update={"status": "passed"}), guard), after) == "inconclusive"
    assert (
        evaluate(prediction.model_copy(update={"next_approach": "single route"}), before, after) == "inconclusive"
    )
    for field, value in (
        ("revision", 4),
        ("plan_id", "other"),
        ("criterion", "other"),
        ("conditions", "other"),
        ("reference", "a"),
        ("status", "unproven"),
        ("kind", "tool_ok"),
        ("kind", "judged"),
    ):
        assert evaluate(prediction, before, (fixed.model_copy(update={field: value}), kept)) == "inconclusive"


def test_neo_export_and_terminal(vault, tmp_path):
    from aura.hol_terminal import HolTerminal
    from aura.personal_data import public_copy

    folder = vault.root / MOMENTS
    folder.mkdir(parents=True)
    (folder / "private.md").write_text("not for export")
    public_copy(vault.root, tmp_path / "export")
    assert not (tmp_path / "export" / MOMENTS).exists()
    terminal = HolTerminal(vault.root, Sandbox("test", vault.root, 1, vault.audit), vault.audit)
    assert f"/vault/{MOMENTS}:ro,size=4k" in terminal.argv("docker", "test")


def test_cli_preserves_map_and_audit(vault, tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from aura.moments import __main__ as cli

    vault_map.seed(vault)
    path = vault.root / vault_map.MAP
    path.write_text("personal preface\n" + path.read_text() + "\npersonal ending\n")
    wisdom = vault.root / "Wisdom/unchanged.md"
    wisdom.write_text("editorial decision")
    (vault.root / f".{vault_map.MAP}.aura-new").symlink_to(wisdom)
    settings = SimpleNamespace(vault_dir=vault.root, data_dir=tmp_path / "data", audit_log=vault.audit.path,
                               start_problem=lambda: None)  # its places are fine: not what this test is about
    monkeypatch.setattr(cli.Settings, "from_env", lambda: settings)
    monkeypatch.setattr(sys, "argv", ["moments", "awe-ha"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    answers = iter(["before", "some private detail", "yes", "save"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    cli.main()
    text = path.read_text()
    assert "personal preface" in text and "personal ending" in text and "Moments_Index.md.gz" in text
    assert wisdom.read_text() == "editorial decision"
    log = vault.audit.path.read_text()
    assert "vault_moment_review" in log and "some private detail" not in log + text


def test_native_review_requires_owner_and_consent(settings):
    from langchain_core.messages import AIMessage
    from test_server import events, post, server

    client, aura, _ = server(settings, AIMessage("ok"), AIMessage("ok"), AIMessage("ok"))
    path = "/v1/moments"

    def use(action, **fields):
        response = post(client, path, {"action": action, **fields})
        assert response.status_code == 200, response.text
        return response.json()

    assert post(client, path, {"action": "list"}, **{"X-Aura-Actor": "neo"}).status_code == 403
    assert client.post(path, json={"action": "list"}).status_code == 401
    text = "I finally understand why this works"
    events(post(client, "/v1/chat", {"text": text}))
    assert use("list")["pending"] == []
    use("configure", options={"recognition": True})
    events(post(client, "/v1/chat", {"text": "WOW!!!"}))
    assert not use("list")["pending"]
    events(post(client, "/v1/chat", {"text": text}))
    (item,) = use("list")["pending"]
    assert item["source"] == "chat" and item["validation"] == "unconfirmed"
    assert not (aura.toolbox.vault.root / MOMENTS).exists()
    args = {"id": item["id"], "revision": 1}
    assert post(client, path, {"action": "approve", **args}).status_code == 409
    use("acknowledge", **args)
    (saved,) = use("approve", id=item["id"], revision=2)["saved"]
    assert saved["validation"] == "acknowledged"
    assert not use("delete", id=item["id"], revision=3)["saved"]


@pytest.mark.parametrize("permanent", [False, True])
def test_live_plan_replan_and_check(settings, permanent):
    from test_server import post, server

    from aura.path_checks import CheckResult
    from aura.plans import Ruling, make

    client, aura, _ = server(settings)
    store = aura.toolbox.plans

    def review(action, **kw):
        return post(client, "/v1/moments", {"action": action, **kw}).json()

    review("configure", options={"recognition": True, "permanent": permanent})
    check = {"kind": "contains", "path": "config.md", "text": "route=local"}

    def path(tool):
        return make(
            "Local routing",
            [{"does": "Restore route", "tool": tool, "done_when": "Route is local", "check": check}],
            {"write_file", "ask_developer"},
            criteria=[check],
        )

    p = store.create(path("write_file"))
    for n, why in enumerate(["no config", "no local route"]):
        if n:
            p.retry("s1", Ruling("s1", "Try clean config", "old file", "cost"))
        p.start("s1")
        p.finish("s1", "done", "attempt", evidence=f"call-{n}", check=CheckResult("failed", why))
        p = store.save(p)
    assert not review("list")["pending"]
    (step,) = p.replan(path("ask_developer"), Ruling("s1", "Rebuild from template", "bad format", "review"))
    p = store.save(p)
    assert not review("list")["pending"]
    p.start(step)
    passed = CheckResult("passed", "route local")
    p.finish(step, "done", "correct", evidence="call-3", check=passed, criteria=[passed])
    store.save(p)
    result = review("list")
    (row,) = result["saved" if permanent else "pending"]
    assert row["validation"] == "verified" and row["source"] == "plan"
    assert "call-3" in row["evidence_refs"][-1]
    if permanent:
        assert not result["pending"]
    else:
        assert not result["saved"]
        review("approve", id=row["id"], revision=row["revision"])
    assert review("list")["saved"][0]["evidence_refs"] == row["evidence_refs"]


def test_optional_baselines_and_disabled_audio(vault, tmp_path):
    from aura.moments.review import Decision, Review

    review = Review(tmp_path / "data", vault, str)

    def configure(**values):
        review.decide(Decision(action="configure", options={"recognition": True, **values}))

    configure(personalized=True)
    sample = {
        "mode": "dictated",
        "delivery": {"pause": 1.2, "pitch": 0.4, "energy": 11.0, "rate": 2.0, "fillers": 0.0},
    }
    for i in range(6):
        review.turn("chat", str(i), "some words in the same discussion as last time", sample, review.generation)
    assert all(x[-1] is None for x in review.baselines.samples["dictated", "reflective"])
    review.turn("chat", "7", "So it's basically a filter", sample, review.generation)
    assert not review.service._drafts
    configure(acoustic=True)
    assert not review.baselines.samples
    review.turn("chat", "8", "So it's basically a filter", sample, review.generation)
    review.turn("chat", "8", "So it's basically a filter", sample, review.generation)
    assert len(review.service._drafts) == 1
    review.decide(Decision(action="reset"))
    assert not review.service._drafts and not review.baselines.samples


def test_consent_survives_restart_without_candidates_or_baselines(vault, tmp_path):
    from aura.moments.review import Decision, Review

    def open_review():
        return Review(tmp_path / "data", vault, str)

    review = open_review()
    assert not review.options.recognition
    review.decide(Decision(action="configure", options={"recognition": True}))
    assert open_review().options.recognition and not open_review().options.acoustic
    options = {"recognition": True, "personalized": True, "acoustic": True}
    review.decide(Decision(action="configure", options=options))
    review.turn("chat", "turn", "I finally understand", None, review.generation)
    assert review.service.pending() and review.baselines.samples
    restarted = open_review()
    assert restarted.options.model_dump() == {**options, "permanent": False}
    assert not restarted.service.pending() and not restarted.baselines.samples
    restarted.decide(Decision(action="configure", options={}))
    assert not open_review().options.recognition


def test_initialize_no_sample_records(vault, tmp_path):
    service = Moments(tmp_path / "data", vault.root)
    service.store.initialize()
    service.store.initialize()
    root = vault.root / MOMENTS
    assert (root / "Moments_Index.md.gz").is_file()
    assert (root / "Awe-ha_Moments").is_dir() and (root / "Breakthrough_Moments").is_dir()
    assert service.records() == []


def test_local_edit_does_not_block_privacy_controls(vault, tmp_path):
    from aura.moments.review import Decision, Review

    review = Review(tmp_path / "data", vault, str)
    review.service.store.initialize()
    review.decide(Decision(action="configure", options={"recognition": True, "acoustic": True}))
    index = vault.root / MOMENTS / "Moments_Index.md.gz"
    index.write_text("local change")
    assert review.decide(Decision(action="list"))["library_unavailable"]
    result = review.decide(Decision(action="configure", options={}))
    assert not result["options"].recognition and not result["options"].acoustic
    assert index.read_text() == "local change"


def test_observer_fault_does_not_break_chat_or_log_private_data(settings, monkeypatch, caplog):
    from langchain_core.messages import AIMessage
    from test_server import events, post, said, server

    from aura.moments import awe_ha

    def broken(*args):
        raise RuntimeError("hidden detector detail")

    client, _, _ = server(settings, AIMessage("Welcome."))
    post(client, "/v1/moments", {"action": "configure", "options": {"recognition": True}})
    monkeypatch.setattr(awe_ha, "signals", broken)
    assert said(events(post(client, "/v1/chat", {"text": "Hi"}))) == "Welcome."
    assert "Skipped Moment observation" in caplog.text and "hidden detector detail" not in caplog.text


def test_lossless_upgrade_and_recovery(vault, tmp_path, monkeypatch):
    from hashlib import sha256

    from aura.moments import store
    from aura.moments.models import Moment

    data = tmp_path / "data"
    private = data / "moments"
    private.mkdir(parents=True)
    text = "Reframing — 雪, café, Δ 🪐 " * 32
    row = Moment(
        kind="awe-ha",
        previous_state="before",
        proposed_change=text,
        validation="acknowledged",
        retention="approved",
        evidence_refs=("Turn abc",),
        revision=3,
    )
    legacy = f"{MOMENTS}/Awe-ha_Moments/{row.id}.md"
    old_note = vault.root / legacy
    old_note.parent.mkdir(parents=True)
    old_note.write_text(
        f"# Awe-ha · {row.id}\n\n{row.observed_at.date()} · User report · acknowledged · Approved\n\n## Before\n\n    before\n\n## What changed\n\n    {text.strip()}\n"
    )
    old_index = vault.root / MOMENTS / "Moments_Index.md"
    old_index.write_text("old index")
    hashes = {
        p.relative_to(vault.root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in (old_note, old_index)
    }
    state = store.State(vault=str(vault.root), records=[row], published=hashes)
    old = private / "state.json"
    old.write_text(state.model_dump_json())
    original = old_note.read_bytes()
    old_note.write_text("user edit")
    service = Moments(data, vault.root)
    with pytest.raises(ValueError):
        service.records()
    assert old_note.read_text() == "user edit" and old.exists()
    old_note.write_bytes(original)
    replace = store.replace

    def interrupt(fd, name, value):
        if name == "Moments_Index.md.gz":
            raise OSError("interruption")
        replace(fd, name, value)

    monkeypatch.setattr(store, "replace", interrupt)
    with pytest.raises(OSError):
        service.records()
    monkeypatch.setattr(store, "replace", replace)
    assert service.records() == [row]
    assert not any(p.exists() for p in (old, old_note, old_index))
    compressed = (private / "state.json.gz").read_bytes()
    assert len(compressed) < len(gzip.decompress(compressed))
    assert gzip.decompress(old_note.with_suffix(".md.gz").read_bytes()) == original
    assert Moments(data, vault.root).records() == [row]
    service.delete(row.id, row.revision)
    assert not old_note.with_suffix(".md.gz").exists()


def test_corrupt_archive_never_replaced(vault, tmp_path):
    service = Moments(tmp_path / "data", vault.root)
    service.store.initialize()
    path = tmp_path / "data/moments/state.json.gz"
    broken = path.read_bytes()[:-6]
    path.write_bytes(broken)
    with pytest.raises(ValueError):
        service.records()
    assert path.read_bytes() == broken


def test_retention_is_opt_in_and_only_applies_to_new_validations(vault, tmp_path):
    from aura.moments.review import Decision, Review

    data = tmp_path / "data"
    prefs = data / "moments/preferences.json"
    prefs.parent.mkdir(parents=True)
    prefs.write_text(
        json.dumps(
            {"vault": str(vault.root), "options": {"recognition": True, "acoustic": True, "personalized": True}}
        )
    )
    review = Review(data, vault, str)
    assert not review.options.permanent
    assert review.options.recognition and review.options.acoustic and review.options.personalized
    review.turn("chat", "first", "I finally understand", None, review.generation)
    (item,) = review.service.pending()
    review.decide(Decision(action="configure", options={**review.options.model_dump(), "permanent": True}))
    assert not review.service.records() and review.service.pending() == [item]
    result = review.decide(Decision(action="acknowledge", id=item.id, revision=item.revision))
    assert not result["pending"] and result["saved"][0].validation == "acknowledged"
    review = Review(data, vault, str)
    assert review.options.permanent
    review.turn("chat", "second", "It just clicked", None, review.generation)
    (candidate,) = review.service.pending()
    review.decide(Decision(action="dismiss", id=candidate.id, revision=candidate.revision))
    report = review.decide(Decision(action="create", kind="breakthrough", before="stuck", change="new route"))
    assert len(report["saved"]) == 1 and report["pending"][0].validation == "inconclusive"
    review.decide(Decision(action="configure", options={"recognition": True}))
    assert not Review(data, vault, str).options.permanent
    assert len(review.service.records()) == 1
    review.turn("chat", "third", "It finally clicked", None, review.generation)
    draft = review.service.pending()[-1]
    assert len(review.decide(Decision(action="acknowledge", id=draft.id, revision=draft.revision))["saved"]) == 1


def test_a_rewritten_moments_file_keeps_its_creation_time(tmp_path):
    # Decision 6 (Aura's review 6): the Moments store saves by replacing a file, by folder handle.
    import os

    from aura.moments import store
    folder = tmp_path / "moments"
    folder.mkdir()
    (folder / "index.md").write_text("first\n")
    os.utime(folder / "index.md", (1_700_000_000, 1_700_000_000))  # on APFS this moves the creation time back too
    born = os.stat(folder / "index.md").st_birthtime
    fd = os.open(folder, os.O_RDONLY)
    try:
        store.replace(fd, "index.md", b"second\n")
        store.replace(fd, "new.md", b"a new file\n")  # nothing to carry over: written as before
    finally:
        os.close(fd)
    after = os.stat(folder / "index.md")
    assert (folder / "index.md").read_bytes() == b"second\n" and (folder / "new.md").read_bytes() == b"a new file\n"
    assert abs(after.st_birthtime - born) < 2 and after.st_mtime > born + 1000  # born then, changed now
