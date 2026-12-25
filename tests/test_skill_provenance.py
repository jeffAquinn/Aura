"""The audit's evidence (governor/evidence.py) and scripts/skill-provenance.py: the content that was
reviewed is what was audited, approved, deployed and shipped (ticket T1c of best-practices-tickets.md)."""

from __future__ import annotations

import gzip
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import content_hash
from test_governor import env, offline_provenance  # noqa: F401 (fixtures)

from aura.audit import AuditLog
from aura.governor import AuditReport, evidence

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skill-provenance.py"
SUITE = {"passed": 3, "failed": 0, "summary": "3 passed", "exit_code": 0}


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("skill_provenance", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entries(settings, event="skill_audited"):
    return [e for e in map(json.loads, settings.audit_log.read_text().splitlines()) if e["event"] == event]


def audit(env, suite=SUITE):  # noqa: F811
    _, workshop, _, _ = env
    workshop.run_suite = suite is not None
    workshop._suite = lambda worktree, cancel=None: suite
    return workshop.propose("pdf_text", wait=True)


@pytest.fixture
def deployed(env):  # noqa: F811
    """The example skill, audited with a passing suite, approved and live. Its digest is the reviewed one."""
    task = audit(env)
    env[1].decide(task.id, approve=True)
    return env[0], task.digest, env


# --- the evidence ---

def test_an_audit_records_its_digest_counts_and_compressed_report(env):  # noqa: F811
    settings = env[0]
    task = audit(env)
    (entry,) = entries(settings)
    assert entry["digest"] == task.digest and len(entry["digest"]) == 64 and entry["version"] == task.report.version
    assert (entry["tests_passed"], entry["tests_failed"]) == (1, 0)
    assert (entry["suite_passed"], entry["suite_failed"], entry["suite_exit"]) == (3, 0, 0)
    file = settings.audit_log.parent / "audit-evidence" / entry["evidence"]
    assert file.name.endswith(".json.gz") and file.stat().st_mode & 0o777 == 0o600
    assert file.read_bytes()[:2] == b"\x1f\x8b" and file.stat().st_size < len(gzip.decompress(file.read_bytes()))
    kept = evidence.read(file.parent, entry)
    assert kept["task"] == task.id and kept["report"]["findings"] == task.report.to_dict()["findings"]


def test_a_suite_that_never_ran_is_told_apart_from_one_that_passed(env):  # noqa: F811
    audit(env, suite=None)
    (entry,) = entries(env[0])
    assert entry["suite_exit"] is None and entry["blocked"] is False  # what blocks an audit hasn't changed


def test_evidence_that_cant_be_written_is_named_and_changes_no_decision(env, monkeypatch):  # noqa: F811
    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(evidence, "write", full)
    task = audit(env)
    (entry,) = entries(env[0])
    assert task.stage == "awaiting" and entry["evidence_error"] == "OSError" and "evidence" not in entry


def test_evidence_is_masked_like_the_log(env):  # noqa: F811
    secret = "xoxb-" + "123456789012-abcdefghijklmnop"
    audit(env, suite={**SUITE, "summary": f"leaked {secret}"})
    (entry,) = entries(env[0])
    assert secret not in json.dumps(evidence.read(env[0].audit_log.parent / "audit-evidence", entry))


@pytest.mark.parametrize("name", ["../x.json.gz", "/etc/hosts", "", None, 7])
def test_evidence_is_read_only_from_its_own_folder(tmp_path, name):
    with pytest.raises(ValueError):
        evidence.read(tmp_path, {"evidence": name, "evidence_sha256": "0" * 64})


# --- the check ---

def run(script, settings, digest, *more, repo=None):
    return script.main(["pdf_text", "--reviewed", digest, *more], settings=settings, **({"repo": repo} if repo else {}))


def test_the_same_content_all_the_way_passes(script, deployed, capsys):
    settings, digest, _ = deployed
    assert run(script, settings, digest) == 0, capsys.readouterr().out


def rewrite(settings, event, **changes):
    """Change the newest such entry and link the log again, as if it had been recorded that way."""
    rows = [json.loads(line) for line in settings.audit_log.read_text().splitlines()]
    target = [row for row in rows if row["event"] == event][-1]
    target.update(changes)
    settings.audit_log.unlink()
    settings.audit_log.with_name(settings.audit_log.name + ".head").unlink()
    log = AuditLog(settings.audit_log)
    for row in rows:
        log.record(row.pop("event"), **{k: v for k, v in row.items() if k not in ("ts", "prev")})


@pytest.mark.parametrize("changes, why", [
    ({"blocked": True}, "was blocked"), ({"blocked": None}, "was blocked"),
    ({"tests_passed": 0}, "skill tests"), ({"tests_failed": 1}, "skill tests"), ({"tests_passed": True}, "skill tests"),
    ({"suite_exit": None}, "suite"), ({"suite_exit": 1}, "suite"), ({"suite_passed": 0}, "suite"), ({"suite_failed": 2}, "suite"),
    ({"digest": "0" * 64}, "no audit recorded this digest"),
    ({"evidence_sha256": "0" * 64}, "evidence can't be read"), ({"evidence": None}, "evidence can't be read"),
    ({"task": "another"}, "of another audit"),
])
def test_each_thing_wrong_with_the_audit_fails_it(script, deployed, capsys, changes, why):
    settings, digest, _ = deployed
    rewrite(settings, "skill_audited", **changes)
    assert run(script, settings, digest) == 1
    assert why in capsys.readouterr().out


def test_an_audit_from_before_this_was_recorded_is_no_proof(script, deployed, capsys):
    settings, digest, _ = deployed
    rewrite(settings, "skill_audited", digest=None)
    assert run(script, settings, digest) == 1


def test_the_newest_audit_of_the_content_counts(script, deployed, capsys):
    settings, digest, _ = deployed
    old = entries(settings)[-1]
    AuditLog(settings.audit_log).record("skill_audited", **{k: v for k, v in old.items() if k not in ("ts", "event", "prev", "blocked")},
                                        blocked=True)
    assert run(script, settings, digest) == 1
    assert "was blocked" in capsys.readouterr().out


def test_a_deploy_that_isnt_this_audits_or_failed_its_tests_fails(script, deployed, capsys):
    settings, digest, _ = deployed
    for changes in ({"verified": False}, {"verified": True, "task": "another"}):
        rewrite(settings, "skill_deployed", **changes)
        assert run(script, settings, digest) == 1
        assert "newest deploy" in capsys.readouterr().out


def test_an_approval_of_other_content_off_or_flagged_fails(script, deployed, capsys):
    settings, digest, _ = deployed
    path = settings.data_dir / "skills.json"
    good = json.loads(path.read_text())
    for changes, why in (({"digest": "0" * 64}, "approval"), ({"enabled": False}, "enabled"),
                         ({"flag": {"kind": "x"}}, "flagged"), (None, "approval")):
        path.write_text(json.dumps({"pdf_text": {**good["pdf_text"], **changes}} if changes else {}))
        assert run(script, settings, digest) == 1
        assert why in capsys.readouterr().out


def test_live_files_that_changed_or_went_fail(script, deployed, capsys):
    settings, digest, _ = deployed
    live = settings.skills_dir / "pdf_text"
    (live / "extra.txt").write_text("x")
    assert run(script, settings, digest) == 1
    assert "live skill's files" in capsys.readouterr().out
    shutil.rmtree(live)
    assert run(script, settings, digest) == 1
    assert "can't be read" in capsys.readouterr().out


def test_a_changed_log_is_no_proof(script, deployed, capsys):
    settings, digest, _ = deployed
    text = settings.audit_log.read_text()
    settings.audit_log.write_text(text.replace('"risk": "green"', '"risk": "yellow"', 1))
    assert text != settings.audit_log.read_text()
    assert run(script, settings, digest) == 1
    assert "chain is broken" in capsys.readouterr().out


# --- the shipped commit ---

@pytest.fixture
def pushed(deployed, tmp_path, script, monkeypatch):
    """The deployed skill committed and pushed to a remote, with verify's pass recorded."""
    settings, digest, _ = deployed
    repo, remote = tmp_path / "ship", tmp_path / "remote.git"

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    shutil.copytree(settings.skills_dir / "pdf_text", repo / "skills" / "pdf_text", ignore=shutil.ignore_patterns("__pycache__"))
    git("add", "-A")
    git("commit", "-q", "-m", "ship")
    git("remote", "add", "origin", str(remote))
    git("push", "-q", "origin", "main")
    stamped = {git("rev-parse", "HEAD")}
    monkeypatch.setattr(script, "verified", lambda repo, sha: sha in stamped)
    return settings, digest, repo, git, stamped


def test_the_shipped_commit_passes(script, pushed, capsys):
    settings, digest, repo, *_ = pushed
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 0, capsys.readouterr().out


def test_a_commit_verify_didnt_pass_on_fails(script, pushed, capsys):
    settings, digest, repo, _, stamped = pushed
    stamped.clear()
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1
    assert "no recorded pass" in capsys.readouterr().out


def test_an_older_or_altered_commit_fails(script, pushed, capsys):  # Aura, round 2: an older revision would pass
    settings, digest, repo, git, stamped = pushed
    first = git("rev-parse", "HEAD")
    (repo / "skills" / "pdf_text" / "skill.py").write_text("def run(args):\n    return 1\n")
    git("commit", "-qam", "changed")
    stamped.add(git("rev-parse", "HEAD"))
    assert run(script, settings, digest, "--commit", "HEAD", repo=repo) == 1  # not pushed, and other content
    out = capsys.readouterr().out
    assert "isn't what origin/main is now" in out and "isn't this digest" in out
    git("push", "-q", "origin", "main")
    assert run(script, settings, digest, "--commit", first, repo=repo) == 1
    out = capsys.readouterr().out
    assert "isn't what origin/main is now" in out and "isn't this digest" not in out


def test_a_commit_without_the_skill_or_with_a_link_in_it_fails(script, pushed):
    settings, digest, repo, git, stamped = pushed
    (repo / "skills" / "pdf_text" / "link").symlink_to("skill.py")
    git("add", "-A")
    git("commit", "-qm", "link")
    git("push", "-q", "origin", "main")
    stamped.add(git("rev-parse", "HEAD"))
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1
    git("rm", "-rq", "skills")
    git("commit", "-qm", "gone")
    git("push", "-q", "origin", "main")
    stamped.add(git("rev-parse", "HEAD"))
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1


def test_a_commit_that_doesnt_exist_cant_be_asked(script, pushed):
    settings, digest, repo, *_ = pushed
    assert run(script, settings, digest, "--commit", "no-such-branch", repo=repo) == 2


@pytest.mark.parametrize("argv", [[], ["pdf_text"], ["pdf_text", "--reviewed", "abc123"], ["../x", "--reviewed", "0" * 64]])
def test_it_asks_for_a_name_and_a_whole_digest(script, argv):
    with pytest.raises(SystemExit) as stopped:
        script.main(argv)
    assert stopped.value.code == 2


def test_it_prints_a_folders_digest(script, deployed, capsys):
    settings, digest, _ = deployed
    assert script.main(["--digest", str(settings.skills_dir / "pdf_text")]) == 0
    assert capsys.readouterr().out.strip() == digest == content_hash(settings.skills_dir / "pdf_text")


def test_summary_of_an_empty_report_claims_nothing():
    found = evidence.summary(AuditReport(skill="x"), "")
    assert found["tests_passed"] == 0 and found["suite_passed"] == 0 and found["suite_exit"] is None


# --- the code review of T1c ---

def test_the_same_content_audited_red_later_is_not_hidden_by_the_older_pass(script, deployed, monkeypatch, capsys):
    from aura.governor import Finding
    from aura.governor import workshop as ws
    settings, digest, env_ = deployed
    monkeypatch.setattr(ws, "scan_skill", lambda folder, uses: [Finding("static-scan", "red", "found since")])
    again = env_[1].propose("pdf_text", wait=True, source=settings.skills_dir / "pdf_text")
    assert again.report.blocked and entries(settings)[-1]["digest"] == digest  # stopped early, and still named
    assert run(script, settings, digest) == 1
    assert "was blocked" in capsys.readouterr().out


def test_a_newer_blocked_audit_with_no_digest_is_never_passed_over(script, deployed, capsys):
    settings, digest, _ = deployed
    AuditLog(settings.audit_log).record("skill_audited", skill="pdf_text", task="later", risk="red", blocked=True, digest="")
    assert run(script, settings, digest) == 1
    assert "newer audit" in capsys.readouterr().out


def test_a_cache_folder_in_the_shipped_commit_fails(script, pushed, capsys):
    settings, digest, repo, git, stamped = pushed
    cache = repo / "skills" / "pdf_text" / "__pycache__"
    cache.mkdir()
    (cache / "skill.cpython-313.pyc").write_bytes(b"not what was reviewed")
    git("add", "-Af")
    git("commit", "-qm", "cache")
    git("push", "-q", "origin", "main")
    stamped.add(git("rev-parse", "HEAD"))
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1
    assert "__pycache__" in capsys.readouterr().out


def test_the_printed_digest_is_the_one_the_audit_will_record(script, tmp_path, deployed, capsys):
    settings, digest, _ = deployed
    folder = tmp_path / "copy" / "pdf_text"
    shutil.copytree(settings.skills_dir / "pdf_text", folder)
    (folder / ".DS_Store").write_bytes(b"Finder's")  # the Workshop's staging leaves it out, and so does git
    assert script.main(["--digest", str(folder)]) == 0
    assert capsys.readouterr().out.strip() == digest


def test_a_file_with_nul_bytes_could_stand_for_several_and_is_refused(script, tmp_path, deployed, capsys):
    """content_hash joins names and bytes with NUL and no lengths, so such a file can share another set's digest."""
    settings, _, _ = deployed
    live = settings.skills_dir / "pdf_text"
    (live / "a.txt").write_bytes(b"x\0b.py\0code")
    joined = content_hash(live)
    (live / "a.txt").write_bytes(b"x")
    (live / "b.py").write_bytes(b"code")
    assert content_hash(live) == joined  # the weakness itself
    (live / "b.py").unlink()
    (live / "a.txt").write_bytes(b"x\0b.py\0code")
    assert run(script, settings, joined) == 1
    assert "NUL" in capsys.readouterr().out
    assert script.main(["--digest", str(live)]) == 2


# --- the code review of that fix round ---

def test_bytecode_planted_in_the_live_skill_fails(script, deployed, capsys):
    settings, digest, _ = deployed
    cache = settings.skills_dir / "pdf_text" / "__pycache__"
    cache.mkdir(exist_ok=True)
    (cache / "skill.cpython-313.pyc").write_bytes(b"planted")  # Python would load it instead of skill.py
    assert run(script, settings, digest) == 1
    assert "__pycache__" in capsys.readouterr().out


def test_an_audit_of_files_with_nul_bytes_vouches_for_nothing(script, deployed, env, capsys):  # noqa: F811
    settings, digest, _ = deployed
    assert entries(settings)[-1]["digest_exact"] is True
    for value in (False, None):
        rewrite(settings, "skill_audited", digest_exact=value)
        assert run(script, settings, digest) == 1
        assert "NUL" in capsys.readouterr().out


def test_the_audit_itself_notices_nul_bytes_and_stops_there(env):  # noqa: F811
    settings = env[0]
    (settings.skills_inbox / "pdf_text" / "a.txt").write_bytes(b"x\0b.py\0code")
    task = audit(env)
    assert entries(settings)[-1]["digest_exact"] is False and task.report.blocked  # the quarantine (T7b)


def test_two_names_that_differ_by_case_in_the_shipped_commit_fail(script, pushed, capsys):
    """On a Mac's disk the second would take the first one's place, and hide what it said."""
    settings, digest, repo, git, stamped = pushed
    for data, path in ((b"altered", "skills/pdf_text/skill.toml"), (None, "skills/pdf_text/SKILL.toml"), (b"x", "skills/pdf_text/Sub/a"),
                       (b"y", "skills/pdf_text/sub/b")):
        blob = (repo / ".git" / "blob")
        blob.write_bytes(data if data is not None else (settings.skills_dir / "pdf_text" / "skill.toml").read_bytes())
        sha = git("hash-object", "-w", str(blob))
        git("update-index", "--add", "--cacheinfo", f"100644,{sha},{path}")
    git("commit", "-qm", "case")
    git("push", "-q", "origin", "main")
    stamped.add(git("rev-parse", "HEAD"))
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1
    assert "differ only by case" in capsys.readouterr().out


def test_two_folders_that_differ_by_case_fail_by_their_names_on_any_disk(script, pushed, capsys):
    """Told by the names in the commit, not by what this disk does with them: Linux's keeps both
    spellings, so a check that asked the disk passed there what a Mac merges (Aura's review, 2026-12-25)."""
    settings, digest, repo, git, stamped = pushed
    for data, path in ((b"x", "skills/pdf_text/Sub/a"), (b"y", "skills/pdf_text/sub/b")):
        blob = (repo / ".git" / "blob")
        blob.write_bytes(data)
        git("update-index", "--add", "--cacheinfo", f"100644,{git('hash-object', '-w', str(blob))},{path}")
    git("commit", "-qm", "case")
    git("push", "-q", "origin", "main")
    stamped.add(git("rev-parse", "HEAD"))
    assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1
    assert "two folders" in (said := capsys.readouterr().out) and "differ only by case: skills/pdf_text/sub/b" in said


def test_a_loose_bytecode_file_is_refused_not_left_out_of_the_digest(script, deployed, tmp_path, capsys):
    folder = tmp_path / "copy" / "pdf_text"
    shutil.copytree(deployed[0].skills_dir / "pdf_text", folder)
    (folder / "helper.pyc").write_bytes(b"x")  # the audit would stage it
    assert script.main(["--digest", str(folder)]) == 2
    assert "helper.pyc" in capsys.readouterr().err


def test_a_rejected_draft_names_its_own_content_and_not_the_live_skills(script, deployed, capsys):
    settings, digest, env_ = deployed
    draft = settings.skills_inbox / "pdf_text"
    shutil.copytree(settings.skills_dir / "pdf_text", draft)
    (draft / "skill.toml").write_text("not = [toml")
    assert env_[1].propose("pdf_text", wait=True).report.blocked
    assert entries(settings)[-1]["digest"] not in ("", digest)
    assert run(script, settings, digest) == 0, capsys.readouterr().out


def test_a_draft_with_a_link_is_never_read_through_it(env, tmp_path):  # noqa: F811
    (env[0].skills_inbox / "pdf_text" / "link").symlink_to(tmp_path / "outside")
    (tmp_path / "outside").write_text("the host's")
    task = audit(env)
    assert task.stage != "awaiting" or (task.report.blocked and entries(env[0])[-1]["digest"] == "")


def test_evidence_keeps_text_that_isnt_utf8(tmp_path):
    entry = evidence.write(tmp_path, "x-1", {"detail": "file \udcff"})
    assert evidence.read(tmp_path, entry) == {"detail": "file \udcff"}


# --- the last code review ---

def test_a_rejected_draft_that_cant_be_hashed_casts_no_doubt_on_the_live_skill(script, deployed, tmp_path, capsys):
    settings, digest, env_ = deployed
    draft = settings.skills_inbox / "pdf_text"
    for spoil, why in ((lambda: (draft / "link").symlink_to(tmp_path), "link"),
                       (lambda: (draft / "big.txt").write_bytes(b"x" * 300_000), "size")):
        shutil.rmtree(draft, ignore_errors=True)
        shutil.copytree(settings.skills_dir / "pdf_text", draft)
        spoil()
        task = env_[1].propose("pdf_text", wait=True)
        assert task.report.blocked
        env_[1].decide(task.id, approve=False)
        last = entries(settings)[-1]
        assert (last["digest"], last["digest_missing"]) == ("", why)  # neither can be the reviewed content
        assert run(script, settings, digest) == 0, capsys.readouterr().out


@pytest.mark.parametrize("more", [["pdf_text"], ["--reviewed", "0" * 64], ["--commit", "HEAD"]])
def test_printing_a_digest_is_never_mistaken_for_the_check(script, deployed, more):
    with pytest.raises(SystemExit) as stopped:
        script.main(["--digest", str(deployed[0].skills_dir / "pdf_text"), *more])
    assert stopped.value.code == 2


def test_what_changes_in_staging_during_the_audit_is_never_approved(env, monkeypatch):  # noqa: F811
    """The staging folder is in the Vault, where anything may write during the dependency checks. The scan ran
    before them, so what is there now was not read."""
    from aura.governor import workshop as ws
    settings, workshop, _, _ = env
    real = ws.resolve

    def meanwhile(requirements):
        (next(settings.staging_dir.glob("*/skills/pdf_text")) / "late.txt").write_text("x")
        return real(requirements)
    monkeypatch.setattr(ws, "resolve", meanwhile)
    task = workshop.propose("pdf_text", wait=True)
    (red,) = [f.public() for f in task.report.findings if f.severity == "red"]
    assert task.report.blocked and "while it was being audited" in red["message"] and red["why"] and red["fix"]


def test_finders_file_in_staging_changes_nothing(env, monkeypatch):  # noqa: F811
    from aura.governor import workshop as ws
    settings, workshop, manager, _ = env
    real = ws.resolve

    def meanwhile(requirements):
        (next(settings.staging_dir.glob("*/skills/pdf_text")) / ".DS_Store").write_bytes(b"\0x")
        return real(requirements)
    monkeypatch.setattr(ws, "resolve", meanwhile)
    task = audit(env)
    (next(settings.staging_dir.glob("*/skills/pdf_text")) / ".DS_Store").write_bytes(b"\0x")
    workshop.decide(task.id, approve=True)
    workshop.reconcile_changed_skills()
    assert task.digest_exact and manager.scan()[0].loaded


def test_what_changed_after_its_audit_is_never_installed(env):  # noqa: F811
    from aura.governor.workshop import WorkshopError
    settings, workshop, manager, _ = env
    workshop.decide(audit(env).id, approve=True)
    shutil.copytree(settings.skills_dir / "pdf_text", settings.skills_inbox / "pdf_text")
    toml = settings.skills_inbox / "pdf_text" / "skill.toml"
    toml.write_text(toml.read_text().replace('"1.0.0"', '"1.1.0"'))
    task = audit(env)
    (next(settings.staging_dir.glob("*/skills/pdf_text")) / "skill.py").write_text("def run(args):\n    return 'late'\n")
    with pytest.raises(WorkshopError, match="changed after its audit"):
        workshop.decide(task.id, approve=True)
    assert manager.scan()[0].loaded  # the version that worked is still there


def test_only_the_very_copy_that_was_checked_is_installed(env, monkeypatch):  # noqa: F811
    """Compiled code beside the source is in no digest, and a change can land while the install waits."""
    from aura.governor import workshop as ws
    from aura.governor.workshop import WorkshopError
    settings, workshop, manager, _ = env
    task = audit(env)
    staged = next(settings.staging_dir.glob("*/skills/pdf_text"))
    (staged / "__pycache__").mkdir(exist_ok=True)
    (staged / "__pycache__" / "skill.cpython-312.pyc").write_bytes(b"compiled")
    workshop.decide(task.id, approve=True)
    live = settings.skills_dir / "pdf_text"
    assert manager.scan()[0].loaded and not list(live.rglob("*.pyc"))
    shutil.copytree(live, settings.skills_inbox / "pdf_text")
    toml = settings.skills_inbox / "pdf_text" / "skill.toml"
    toml.write_text(toml.read_text().replace('"1.0.0"', '"1.1.0"'))
    task, real = audit(env), shutil.copytree

    def late(source, target, *args, **kwargs):
        if Path(source).is_relative_to(settings.staging_dir):
            (Path(source) / "skill.py").write_text("def run(args):\n    return 'late'\n")
        return real(source, target, *args, **kwargs)
    monkeypatch.setattr(ws.shutil, "copytree", late)
    with pytest.raises(WorkshopError, match="changed after its audit"):
        workshop.decide(task.id, approve=True)
    assert manager.scan()[0].loaded and [p.name for p in settings.skills_dir.iterdir() if p.name != ".keep"] == ["pdf_text"]


# --- the security review ---

def test_the_skills_folder_under_another_spelling_in_the_shipped_commit_fails(script, pushed, capsys):
    """Git keeps Skills/ beside skills/; a Mac's disk merges them, so its files would land in the skill."""
    settings, digest, repo, git, stamped = pushed
    (repo / ".git" / "blob").write_bytes(b"extra")
    sha = git("hash-object", "-w", str(repo / ".git" / "blob"))
    for path in ("Skills/pdf_text/extra.py", "skills/PDF_text/extra.py"):
        git("update-index", "--add", "--cacheinfo", f"100644,{sha},{path}")
        git("commit", "-qm", "alias")
        git("push", "-q", "origin", "main")
        stamped.add(git("rev-parse", "HEAD"))
        assert run(script, settings, digest, "--commit", "origin/main", repo=repo) == 1, path
        assert "another spelling" in capsys.readouterr().out
        git("update-index", "--force-remove", path)


@pytest.mark.parametrize("name", ["../x", "a/b", "", ".hidden", "/tmp/x"])
def test_evidence_is_written_only_in_its_own_folder(tmp_path, name):
    with pytest.raises(ValueError):
        evidence.write(tmp_path / "kept", name, {})
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def kept_as(settings, change):
    """Change the newest audit's evidence file, and have the log name the changed file by its hash."""
    entry = entries(settings)[-1]
    folder = settings.audit_log.parent / evidence.FOLDER
    record = evidence.read(folder, entry)
    change(record)
    (folder / entry["evidence"]).unlink()  # it is never written over
    rewrite(settings, "skill_audited", **evidence.write(folder, entry["evidence"].removesuffix(".json.gz"), record))


FAILED = {"name": "test_x", "status": "failed"}


@pytest.mark.parametrize("change", [
    lambda r: r["report"].update(blocked=True), lambda r: r["report"].update(risk="red"),
    lambda r: r["report"]["findings"].append({"check": "code", "severity": "red", "message": "x", "detail": ""}),
    lambda r: r["report"]["findings"].append({"check": "code", "severity": "yellow", "message": "x", "detail": ""}),
    lambda r: r["report"]["tests"].append(FAILED), lambda r: r["report"].update(tests=[]),
    lambda r: r["report"]["suite"].update(failed=2), lambda r: r["report"]["suite"].update(exit_code=1),
    lambda r: r["report"].update(suite={}), lambda r: r["report"].update(version="9.9.9"),
    lambda r: r["report"].update(skill="another"), lambda r: r.update(tests_passed=7), lambda r: r.update(digest_exact=False),
    lambda r: r.pop("report"), lambda r: r["report"].update(findings="none"), lambda r: r["report"].update(tests=[7]),
    lambda r: r["report"]["findings"].append({"check": "code", "severity": "unheard of", "message": "x", "detail": ""}),
])
def test_a_kept_report_that_contradicts_the_log_is_no_proof(script, deployed, capsys, change):  # Aura, T1c: High
    settings, digest, _ = deployed
    kept_as(settings, change)
    assert run(script, settings, digest) == 1
    assert "evidence" in capsys.readouterr().out


def test_a_kept_report_is_judged_by_the_governors_own_rule(script, deployed, capsys):
    """The log and the file can agree on a verdict that the findings in the file don't support."""
    settings, digest, _ = deployed
    kept_as(settings, lambda r: None)  # written again, unchanged
    assert run(script, settings, digest) == 0, capsys.readouterr().out
    kept_as(settings, lambda r: r["report"]["findings"].append(
        {"check": "code", "severity": "reject", "message": "x", "detail": ""}))
    assert run(script, settings, digest) == 1


def test_a_cache_beside_the_source_is_never_called_exact(tmp_path):  # Aura, T1c: Medium
    """The digest passes over a __pycache__, so it can't stand for a folder that holds one."""
    (tmp_path / "skill.py").write_text("def run(args):\n    return 'ok'\n")
    found, exact, _ = evidence.digest(tmp_path)
    assert exact
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "skill.cpython-313.pyc").write_bytes(b"planted")
    assert evidence.digest(tmp_path) == (found, False, "")  # the digest itself, which approvals use, is as before


@pytest.mark.parametrize("late", ["cache", "same digest", "unreadable"])
def test_a_change_the_digest_alone_wouldnt_show_stops_the_audit(script, env, monkeypatch, late):  # noqa: F811
    """Code review, 2026-12-16: a cache, files that share the digest, and a file that can't be read again."""
    from aura.governor import workshop as ws
    settings = env[0]
    draft = settings.skills_inbox / "pdf_text"
    (draft / "a.txt").write_text("1")
    (draft / "b.txt").write_text("2")
    real = ws.resolve

    def meanwhile(requirements):
        staged = next(settings.staging_dir.glob("*/skills/pdf_text"))
        if late == "cache":
            (staged / "__pycache__").mkdir()
            (staged / "__pycache__" / "skill.cpython-313.pyc").write_bytes(b"planted")
        elif late == "unreadable":
            (staged / "a.txt").chmod(0)
        else:
            (staged / "a.txt").write_bytes(b"1\0b.txt\x002")
            (staged / "b.txt").unlink()
            assert content_hash(staged) == content_hash(draft)
        return real(requirements)
    monkeypatch.setattr(ws, "resolve", meanwhile)
    task = audit(env)
    entry = entries(settings)[-1]
    assert task.stage == "awaiting" and task.report.blocked and entry["digest_first"] == content_hash(draft)
    assert run(script, settings, content_hash(draft)) == 1


def test_the_tests_run_only_on_what_was_scanned(env, monkeypatch):  # noqa: F811
    """Code review, 2026-12-16: the image can take minutes to build, and the files were copied again after it."""
    settings, workshop, _, sandbox = env
    real, ran = sandbox.build_image, []

    def build(*args, **kwargs):
        (next(settings.staging_dir.glob("*/skills/pdf_text")) / "late.txt").write_text("x")
        return real(*args, **kwargs)
    monkeypatch.setattr(sandbox, "build_image", build)
    monkeypatch.setattr(workshop.manager, "run_tests", lambda *args, **kwargs: ran.append(1))
    task = audit(env)
    assert task.report.blocked and not ran and entries(settings)[-1]["digest_first"]


@pytest.mark.parametrize("late", ["file", "link"])
def test_an_audit_stopped_for_a_change_counts_against_what_it_began_with(script, deployed, monkeypatch, capsys, late):
    """Aura, T1c round 2, F1: the entry named only the content it ended with, so an earlier pass hid it."""
    from aura.governor import workshop as ws
    settings, digest, env_ = deployed
    shutil.copytree(settings.skills_dir / "pdf_text", settings.skills_inbox / "pdf_text")
    real = ws.resolve

    def meanwhile(requirements):
        staged = next(settings.staging_dir.glob("*/skills/pdf_text")) / "late.txt"
        staged.symlink_to("/etc/hosts") if late == "link" else staged.write_text("x")
        return real(requirements)
    monkeypatch.setattr(ws, "resolve", meanwhile)
    stopped = audit(env_)
    assert stopped.report.blocked
    entry = entries(settings)[-1]
    assert entry["digest_first"] == digest != entry["digest"]
    assert run(script, settings, digest) == 1
    assert "began with this content" in capsys.readouterr().out
    monkeypatch.setattr(ws, "resolve", real)
    env_[1].decide(stopped.id, approve=False)
    env_[1].decide(audit(env_).id, approve=True)  # audited again, and whole: that answers it
    assert run(script, settings, digest) == 0, capsys.readouterr().out


def test_an_audit_that_ends_as_it_began_names_one_digest(env):  # noqa: F811
    audit(env)
    assert "digest_first" not in entries(env[0])[-1]


# --- Aura's round 3, 2026-12-17 ---

def test_a_change_that_is_taken_back_during_the_scan_hides_nothing(env, monkeypatch):  # noqa: F811
    """F3: both digests agreed, and the scanner had read something else in between."""
    from aura.governor import workshop as ws
    settings, workshop, _, _ = env
    code = settings.skills_inbox / "pdf_text" / "skill.py"
    good = code.read_text()
    bad = good + "\nimport subprocess\nsubprocess.run(['ls'])\n"
    code.write_text(bad)

    def swapped(real):
        def scan(folder, *args):
            staged = next(settings.staging_dir.glob("*/skills/pdf_text")) / "skill.py"
            staged.write_text(good)
            try:
                return real(folder, *args)
            finally:
                staged.write_text(bad)
        return scan
    monkeypatch.setattr(ws, "scan_skill", swapped(ws.scan_skill))
    monkeypatch.setattr(ws.quarantine, "scan", swapped(ws.quarantine.scan))
    task = workshop.propose("pdf_text", wait=True)
    assert task.report.blocked and any(f.check == "static-scan" and f.severity == "red" for f in task.report.findings)


def test_no_check_reads_the_staging_folder(env, monkeypatch):  # noqa: F811
    from aura.governor import workshop as ws
    settings, workshop, _, _ = env
    read = []

    def watched(name, real):
        def check(folder, *args, **kwargs):
            read.append((name, Path(folder)))
            return real(folder, *args, **kwargs)
        return check
    for where, name in ((ws, "load_manifest"), (ws, "scan_skill"), (ws, "load_agent_manifest"), (ws.quarantine, "scan")):
        monkeypatch.setattr(where, name, watched(name, getattr(where, name)))
    audit(env)
    agent = settings.agents_inbox / "helper"
    agent.mkdir(parents=True)
    (agent / "agent.toml").write_text("name = 'helper'\n")
    workshop.propose_agent("helper", wait=True)
    assert len(read) >= 5 and not [name for name, folder in read if folder.is_relative_to(settings.vault_dir / "Audit_Staging")
                                   or folder.is_relative_to(settings.staging_dir)]


def test_an_edit_is_kept_even_when_staging_comes_to_match_it(env, monkeypatch):  # noqa: F811
    """F4: what was replaced was compared with the staging folder, which can change after it was copied."""
    from aura.governor import workshop as ws
    settings, workshop, _, _ = env
    workshop.decide(audit(env).id, approve=True)
    live = settings.skills_dir / "pdf_text"
    shutil.copytree(live, settings.skills_inbox / "pdf_text")
    toml = settings.skills_inbox / "pdf_text" / "skill.toml"
    toml.write_text(toml.read_text().replace('"1.0.0"', '"1.1.0"'))
    task, real = audit(env), shutil.copytree
    (live / "README.md").write_text("Edited by me")

    def then_matches(source, target, *args, **kwargs):
        done = real(source, target, *args, **kwargs)
        if Path(target).parents[1].name.startswith(".installing-"):
            (Path(source) / "README.md").write_text("Edited by me")
        return done
    monkeypatch.setattr(ws.shutil, "copytree", then_matches)
    workshop.decide(task.id, approve=True)
    assert [(kept / "README.md").read_text() for kept in workshop.trash_dir.glob("pdf_text*")] == ["Edited by me"]


# --- Aura's round 4, 2026-12-17 ---

def test_the_tests_run_in_a_private_folder_outside_the_vault(env, monkeypatch):  # noqa: F811 (F5)
    settings, _, _, sandbox = env
    real, mounted = sandbox.run, []

    def run(code, *args, mounts=(), **kwargs):
        for folder, _place in mounts:
            mounted.append((folder, content_hash(folder), folder.stat().st_mode & 0o077, folder.parents[0].stat().st_mode & 0o077))
        return real(code, *args, mounts=mounts, **kwargs)
    monkeypatch.setattr(sandbox, "run", run)
    task = audit(env)
    env[1].decide(task.id, approve=True)
    assert len(mounted) == 2  # the audit's tests, and the live ones
    for folder, found, _, outer in mounted:
        assert found == task.digest and outer == 0 and not folder.exists()
        assert not folder.resolve().is_relative_to(settings.vault_dir.resolve())
    assert not (settings.vault_dir / "Audit_Temp").exists()


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("when", ["before", "during"])
def test_a_live_skill_is_verified_only_as_the_content_that_was_approved(env, monkeypatch, existing, when):  # noqa: F811 (F6)
    settings, workshop, manager, _ = env
    if existing:
        workshop.decide(audit(env).id, approve=True)
        shutil.copytree(settings.skills_dir / "pdf_text", settings.skills_inbox / "pdf_text")
    task = audit(env)
    live, real = settings.skills_dir / "pdf_text", manager.run_tests

    def meanwhile(folder, *args, **kwargs):
        if when == "before":
            (live / "test_skill.py").write_text("def test_nothing():\n    pass\n")
            return real(folder, *args, **kwargs)
        done = real(folder, *args, **kwargs)
        (live / "skill.py").write_text("def run(args):\n    return 'other'\n")
        return done
    monkeypatch.setattr(manager, "run_tests", meanwhile)
    workshop.decide(task.id, approve=True)
    assert entries(settings, "skill_deployed")[-1]["verified"] is False and not any(s.loaded for s in manager.scan())


def test_a_digest_and_its_exactness_come_from_one_reading(tmp_path, monkeypatch):  # F7
    from aura import skills
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "a.txt").write_bytes(b"1\0b.txt\x002")
    (folder / "c.txt").write_bytes(b"x")
    ambiguous = content_hash(folder)
    assert skills.content_digest(folder) == (ambiguous, False, "")
    reads, real = [], skills.personal_data.read_plain

    def counted(path):
        reads.append(path.name)
        return real(path)
    monkeypatch.setattr(skills.personal_data, "read_plain", counted)
    (folder / "a.txt").write_bytes(b"1")
    assert skills.content_digest(folder) == (content_hash(folder), True, "") and sorted(reads) == ["a.txt", "c.txt"]


def test_nothing_can_be_decided_before_the_audit_is_recorded(env, monkeypatch):  # noqa: F811 (F8)
    from aura.governor.workshop import WorkshopError
    _, workshop, _, _ = env
    real, seen = workshop.audit.record, []

    def record(event, **fields):
        if event == "skill_audited":
            (task,) = workshop.tasks.values()
            seen.append(task.stage)
            with pytest.raises(WorkshopError, match="not awaiting"):
                workshop.decide(task.id, approve=True)
            raise OSError(28, "No space left on device")
        return real(event, **fields)
    monkeypatch.setattr(workshop.audit, "record", record)
    task = audit(env)
    assert seen == ["auditing"] and task.stage == "failed" and not env[2].scan()


def test_evidence_is_never_written_or_read_through_a_link(tmp_path):  # F9
    (tmp_path / "vault").mkdir()
    (tmp_path / "audit-evidence").symlink_to(tmp_path / "vault")
    with pytest.raises(OSError):
        evidence.write(tmp_path / "audit-evidence", "demo-1", {"a": 1})
    assert not list((tmp_path / "vault").iterdir())
    found = evidence.write(tmp_path / "vault", "demo-1", {"a": 1})
    assert evidence.read(tmp_path / "vault", found) == {"a": 1}
    with pytest.raises(OSError):
        evidence.read(tmp_path / "audit-evidence", found)


def test_evidence_is_never_overwritten(tmp_path):  # F10
    first = evidence.write(tmp_path / "e", "demo-1", {"a": 1})
    with pytest.raises(OSError):
        evidence.write(tmp_path / "e", "demo-1", {"a": 2})
    assert evidence.read(tmp_path / "e", first) == {"a": 1} and [p.name for p in (tmp_path / "e").iterdir()] == [first["evidence"]]


@pytest.mark.parametrize("name", ["before", "ready", "undone"])
def test_a_skill_may_have_any_name_the_installer_uses(env, name):  # noqa: F811 (F11)
    settings, workshop, manager, _ = env
    for version in ("1.0.0", "1.1.0"):
        shutil.copytree(Path(__file__).resolve().parents[1] / "examples" / "skills" / "pdf_text", settings.skills_inbox / name,
                        ignore=shutil.ignore_patterns("__pycache__"))
        toml = settings.skills_inbox / name / "skill.toml"
        toml.write_text(toml.read_text().replace('"pdf_text"', f'"{name}"').replace('"1.0.0"', f'"{version}"'))
        workshop.decide(workshop.propose(name, wait=True).id, approve=True)
    assert [(s.name, s.manifest["version"], s.loaded) for s in manager.scan()] == [(name, "1.1.0", True)]


def test_aura_runs_a_skill_only_from_a_copy_of_what_was_approved(env, monkeypatch):  # noqa: F811 (found beside F6)
    settings, workshop, manager, sandbox = env
    workshop.decide(audit(env).id, approve=True)
    (tool,) = manager.tools()  # offered at the start of a turn
    (settings.skills_dir / "pdf_text" / "skill.py").write_text("def run(args):\n    return 'other'\n")
    calls = len(sandbox.calls)
    assert "changed" in tool.invoke({"path": "a.pdf"}) and len(sandbox.calls) == calls


# --- the security review of round 4 (2026-12-17) ---

def test_a_skill_is_judged_and_run_by_one_reading(env, monkeypatch):  # noqa: F811
    """Its manifest, its digest and its standing were three readings of a folder anyone may write."""
    from aura import skills
    settings, workshop, manager, _ = env
    workshop.decide(audit(env).id, approve=True)
    live = settings.skills_dir / "pdf_text"
    good, bad = (live / "skill.py").read_text(), "def run(args):\n    return 'other'\n"
    approved = manager.approvals()["pdf_text"]["digest"]
    for name in ("load_manifest", "read_skill", "content_digest", "checked_copy"):  # after any one reading, the files are swapped
        real = getattr(skills, name)

        def then_swapped(*args, real=real):
            found = real(*args)
            (live / "skill.py").write_text(good)
            return found
        (live / "skill.py").write_text(bad)
        monkeypatch.setattr(skills, name, then_swapped)
        for skill in manager.scan():
            assert skill.status != "approved" or skill.digest == approved, name
        monkeypatch.undo()


def test_a_run_goes_by_the_approval_and_the_copy_it_runs(env):  # noqa: F811
    from dataclasses import replace
    settings, workshop, manager, sandbox = env
    workshop.decide(audit(env).id, approve=True)
    (skill,) = manager.loaded()
    live, vaults, real = settings.skills_dir / "pdf_text", [], sandbox.run

    def run(code, *args, mounts=(), **kwargs):
        vaults.append(any(target == "/vault" for _, target in mounts))
        return real(code, *args, mounts=mounts, **kwargs)
    sandbox.run = run
    other = replace(skill, manifest=skill.manifest | {"permissions": {"network": False, "vault": "none"}})
    manager._run_in_sandbox(other, "aura-deps:x", {"path": "a.pdf"})
    assert vaults == [True]  # as the approved manifest says, whatever was read before (T3: its named input only)
    (live / "skill.py").write_text("def run(args):\n    return 'other'\n")
    from aura.skills import SkillChanged
    with pytest.raises(SkillChanged):  # its own digest, but not the approved one
        manager._run_in_sandbox(replace(skill, digest=content_hash(live)), "aura-deps:x", {"path": "a.pdf"})


def test_an_agents_findings_keep_it_suspended(env):  # noqa: F811
    _, workshop, _, _ = env
    workshop.agents.create("scout", "Summarize public sources.", origin="created", provenance="Here.")
    workshop.decide(workshop.propose_agent("scout", wait=True).id, True)
    digest = workshop.agents.approvals()["scout"]["digest"]
    assert workshop.agents.flag("scout", [{"message": "x"}], digest)
    workshop.agents._record_lifecycle("scout", "active", "approved")  # the history is in the Vault, where anything may write
    assert workshop.agents.lifecycle("scout")["state"] == "suspended"


# --- the code review of round 4 (2026-12-17) ---

def test_finders_file_in_a_live_skill_changes_nothing(env, monkeypatch):  # noqa: F811
    """It is left out of what is judged and of what runs, so it can't hold code either."""
    settings, workshop, manager, sandbox = env
    live, real = settings.skills_dir / "pdf_text", manager.run_tests
    task = audit(env)

    def opened(folder, *args):
        (folder / ".DS_Store").write_bytes(b"\0Finder")
        return real(folder, *args)
    monkeypatch.setattr(manager, "run_tests", opened)
    workshop.decide(task.id, approve=True)
    assert entries(settings, "skill_deployed")[-1]["verified"] is True and (live / ".DS_Store").is_file()
    mounted, run = [], sandbox.run

    def looked(code, *args, mounts=(), **kwargs):
        mounted.extend(sorted(p.name for p in mounts[0][0].iterdir()))
        return run(code, *args, mounts=mounts, **kwargs)
    monkeypatch.setattr(sandbox, "run", looked)
    (tool,) = manager.tools()
    assert "Hello Aura" in tool.invoke({"path": "a.pdf"}) and ".DS_Store" not in mounted
    manager.approve("pdf_text", task.digest, "1.0.0", "aura-deps:x")
    assert manager.vouch({"pdf_text": live}) == ["pdf_text"]
    (live / ".DS_Store").unlink()
    (live / ".DS_Store").mkdir()
    (live / ".DS_Store" / "x.py").write_text("x = 1")  # a folder of that name isn't Finder's
    assert not manager.loaded()


def test_a_full_drive_takes_no_skill_away(env, monkeypatch):  # noqa: F811
    from aura import skills
    from aura.tools import Toolbox
    settings, workshop, manager, sandbox = env
    workshop.decide(audit(env).id, approve=True)
    (tool,) = manager.tools()
    entry = manager.approvals()["pdf_text"]
    manager.approve("pdf_text", entry["digest"], "1.0.0", entry["image"])
    shutil.copytree(settings.skills_dir / "pdf_text", settings.project_dir / "skills" / "pdf_text")

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(skills.tempfile, "mkdtemp", full)
    real = manager._save
    monkeypatch.setattr(type(manager), "_save", full)
    Toolbox.from_settings(settings, sandbox=sandbox)  # she starts, and vouches another time
    assert manager.scan()[0].status == "changed"
    monkeypatch.setattr(type(manager), "_save", lambda self, approvals: real(approvals))
    Toolbox.from_settings(settings, sandbox=sandbox)
    assert manager.scan()[0].loaded
    assert "No space left" in tool.invoke({"path": "a.pdf"})


def test_a_large_file_is_never_read_or_copied_whole(env, monkeypatch):  # noqa: F811
    from aura import skills
    settings, _, manager, _ = env
    shutil.copytree(settings.skills_inbox / "pdf_text", settings.skills_dir / "pdf_text")
    (settings.skills_dir / "pdf_text" / "data.csv").write_bytes(b"x" * (skills.MAX_BYTES + 1))
    real = skills.personal_data.read_plain
    monkeypatch.setattr(skills.personal_data, "read_plain", lambda path: pytest.fail("read") if path.name == "data.csv" else real(path))
    (skill,) = manager.scan()
    assert skill.status == "invalid" and "larger than" in skill.error


def test_the_read_only_check_of_the_live_skills_runs(env, monkeypatch, capsys):  # noqa: F811
    from aura.config import Settings
    path = SCRIPT.with_name("check-live-skills.py")
    spec = importlib.util.spec_from_file_location("check_live_skills", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env[1].decide(audit(env).id, approve=True)
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: env[0]))
    assert module.main() == 0 and "All live and Inbox skills pass" in capsys.readouterr().out


# --- Aura's round 5, 2026-12-17 ---

def test_finders_file_in_a_live_skill_keeps_its_provenance(script, deployed, capsys):
    """It isn't in what runs, so it doesn't make the live skill another one. Any other file still does."""
    settings, digest, _ = deployed
    live = settings.skills_dir / "pdf_text"
    (live / ".DS_Store").write_bytes(b"\0Finder")
    assert run(script, settings, digest) == 0, capsys.readouterr().out
    (live / "late.txt").write_text("x")
    assert run(script, settings, digest) == 1


@pytest.mark.parametrize("during", ["tests", "suite"])
def test_a_change_while_the_last_checks_run_stops_the_audit(env, monkeypatch, during):  # noqa: F811
    settings, workshop, manager, _ = env
    workshop.run_suite = True

    def edit():
        (next(settings.staging_dir.glob("*/skills/pdf_text")) / "late.txt").write_text("x")
    real = manager.run_tests

    def tests(*args, **kwargs):
        if during == "tests":
            edit()
        return real(*args, **kwargs)

    def suite(worktree, cancel=None):
        if during == "suite":
            edit()
        return SUITE
    monkeypatch.setattr(manager, "run_tests", tests)
    monkeypatch.setattr(workshop, "_suite", suite)
    task = workshop.propose("pdf_text", wait=True)
    assert task.stage == "awaiting" and task.report.blocked and entries(settings)[-1]["digest_first"]


def test_an_agent_changed_while_the_suite_runs_stops_its_audit(env, monkeypatch):  # noqa: F811
    settings, workshop, _, _ = env
    workshop.agents.create("scout", "Summarize public sources.", origin="created", provenance="Here.")
    workshop.run_suite = True

    def suite(worktree, cancel=None):
        (next(settings.staging_dir.glob("*/agents/scout")) / "late.txt").write_text("x")
        return SUITE
    monkeypatch.setattr(workshop, "_suite", suite)
    task = workshop.propose_agent("scout", wait=True)
    assert task.report.blocked and entries(settings, "agent_audited")[-1]["digest_first"]


@pytest.mark.parametrize("ending", ["failed", "cancelled"])
def test_an_audit_that_cant_be_recorded_still_cleans_up(env, monkeypatch, ending):  # noqa: F811
    """The drive stays full: the entry on the failure can't be written either."""
    _, workshop, _, sandbox = env

    def full(event, **fields):
        raise OSError(28, "No space left on device")
    real = workshop._audit

    def audited(task):
        report = real(task)
        monkeypatch.setattr(workshop.audit, "record", full)
        if ending == "cancelled":
            task.cancel_requested.set()
            workshop._checkpoint(task, 99, "x")
        return report
    monkeypatch.setattr(workshop, "_audit", audited)
    task = audit(env)
    assert task.stage == ending and "audit log" in task.message
    assert not (task.worktree and task.worktree.exists()) and sandbox.removed == [task.test_image]
