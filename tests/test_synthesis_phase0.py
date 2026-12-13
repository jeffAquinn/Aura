"""Offline Phase 0 contract model. No application imports, live identities or network."""

import hashlib
import os
import shutil
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from threading import Barrier, Lock

import pytest


def git(root, *args):
    # Discard inherited Git paths, credentials, hooks and signing preferences.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_ALLOW_PROTOCOL": "",
    }
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@invalid.example",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        env=env,
        capture_output=True,
        check=True,
    ).stdout


@pytest.fixture
def legacy(tmp_path):
    root = tmp_path / "vault" / "legacy"
    root.mkdir(parents=True)
    git(root, "init", "-b", "main")
    (root / ".gitignore").write_text("ignored\n")
    note = root / "draft"
    note.write_text("base")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "remote", "add", "origin", "https://fixture.invalid/library")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    note.write_text("saved")
    git(root, "stash", "push")
    note.write_text("local only")
    git(root, "commit", "-am", "unpublished")
    git(root, "tag", "local")
    note.write_text("staged")
    git(root, "add", "draft")
    note.write_text("unstaged")
    (root / "extra").write_text("untracked")
    (root / "ignored").write_text("local settings")
    (root / "jobs").write_text("synthetic scheduled job")
    hook = root / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("inert fixture")
    hook.chmod(0o700)
    return root


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("linked recovery input")
        if path.is_file():
            files[path.relative_to(root)] = (
                path.stat().st_mode,
                hashlib.sha256(path.read_bytes()).digest(),
            )
    return (
        files,
        git(root, "show-ref"),
        git(root, "ls-files", "--stage"),
        git(root, "status", "--porcelain", "--ignored"),
        git(root, "remote", "-v"),
        git(root, "worktree", "list", "--porcelain").replace(
            os.fsencode(root), b"<root>"
        ),
    )


@dataclass
class Rehearsal:
    frozen: bool = False
    verified: bool = False
    configuration: str = "legacy"

    def verify_freeze(self, *, writer, restart, credential, pending):
        self.frozen = not (writer or restart or credential or pending)
        self.verified = False

    def restore(self, root, stop=None):
        self.verified = False
        if not self.frozen:
            raise PermissionError("freeze required")
        baseline = inventory(root)
        if stop == "inventory":
            return
        backup = root.parent.parent / "backup"
        if not backup.exists():
            shutil.copytree(root, backup, symlinks=True)
        if stop == "copy":
            return
        if stop == "corrupt":
            (backup / "draft").write_text("changed")
        restored = backup.with_name("restored")
        if not restored.exists():
            shutil.copytree(backup, restored, symlinks=True)
        if stop == "restore":
            return
        if any(inventory(tree) != baseline for tree in (backup, restored, root)):
            raise ValueError("inventory mismatch")
        self.verified = True

    def rehearse_switch(self):
        if not (self.frozen and self.verified):
            raise PermissionError("restore required")
        self.configuration = "synthetic outside path"


@pytest.mark.parametrize("blocker", ["writer", "restart", "credential", "pending"])
def test_incomplete_freeze(legacy, blocker):
    trial = Rehearsal()
    conditions = {
        "writer": False,
        "restart": False,
        "credential": False,
        "pending": False,
    }
    conditions[blocker] = True
    trial.verify_freeze(**conditions)
    with pytest.raises(PermissionError):
        trial.restore(legacy)
    assert trial.configuration == "legacy"


@pytest.mark.parametrize("stop", ["freeze", "inventory", "copy", "restore", "corrupt"])
def test_interruption_keeps_configuration(legacy, stop):
    trial = Rehearsal(frozen=stop != "freeze")
    if stop == "freeze":
        with pytest.raises(PermissionError):
            trial.restore(legacy)
        assert not (legacy.parent.parent / "backup").exists()
    elif stop == "corrupt":
        with pytest.raises(ValueError, match="inventory mismatch"):
            trial.restore(legacy, stop)
    else:
        trial.restore(legacy, stop)
    with pytest.raises(PermissionError):
        trial.rehearse_switch()
    assert trial.configuration == "legacy"
    restarted = Rehearsal()
    restarted.verify_freeze(
        writer=False, restart=False, credential=False, pending=False
    )
    if stop == "corrupt":
        with pytest.raises(ValueError, match="inventory mismatch"):
            restarted.restore(legacy)
    else:
        restarted.restore(legacy)
        assert restarted.verified and restarted.configuration == "legacy"


def test_restored_inventory_and_switch(legacy, tmp_path):
    trial = Rehearsal(frozen=True)
    trial.restore(legacy)
    restored = tmp_path / "restored"
    assert git(restored, "rev-list", "--count", "origin/main..HEAD").strip() == b"1"
    assert git(restored, "show", ":draft") == b"staged"
    assert (restored / "draft").read_bytes() == b"unstaged"
    assert b"saved" == git(restored, "show", "stash:draft")
    trial.rehearse_switch()
    assert trial.frozen and trial.configuration != "legacy"


def validate_layout(public, stores):
    for path in public:
        resolved = path.resolve(strict=True)
        for store in stores:
            if resolved.is_relative_to(
                store.resolve()
            ) or store.resolve().is_relative_to(resolved):
                raise PermissionError("private overlap")


@pytest.mark.parametrize("store", ["vault", "evidence"])
@pytest.mark.parametrize("component", ["tree", "gitdir", "common", "objects", "cache"])
def test_private_alias(tmp_path, store, component):
    stores = [tmp_path / name for name in ("vault", "evidence")]
    for root in stores:
        root.mkdir()
    public = tmp_path / "public"
    public.mkdir()
    validate_layout([public], stores)
    alias = public / component
    alias.symlink_to(tmp_path / store, target_is_directory=True)
    with pytest.raises(PermissionError):
        validate_layout([public, alias], stores)


MARKER = b"PRIVATE-FIXTURE"
TOKEN = b"FAKE-CREDENTIAL"


def export(entries):
    # Fixed allowlist and synthetic sentinels, not a general secret detector.
    if set(entries) != {"recipe", "metadata", "attachment"}:
        raise PermissionError("unexpected file")
    bundle = bytearray()
    for name, data in sorted(entries.items()):
        for field in (name.encode(), data):
            if MARKER in field or TOKEN in field:
                raise PermissionError("private data")
            bundle.extend(len(field).to_bytes(8, "big") + field)
    return bytes(bundle)


@pytest.fixture
def entries():
    return {
        "recipe": b"example",
        "metadata": b"fixture author",
        "attachment": b"sample",
    }


@pytest.mark.parametrize(
    "field", ["path", "metadata", "attachment", "logs", ".git", "recipe"]
)
def test_private_export_denied(entries, field):
    if field == "path":
        entries[MARKER.decode()] = entries.pop("recipe")
    else:
        entries[field] = TOKEN if field == "recipe" else MARKER
    with pytest.raises(PermissionError):
        export(entries)


@dataclass(frozen=True)
class Intent:
    destination: str
    ref: str
    commit: str
    digest: str


@pytest.fixture
def approved(entries):
    digest = hashlib.sha256(export(entries)).hexdigest()
    return Intent("fixture/private", "refs/heads/new", "synthetic-commit", digest)


class Remote:
    def __init__(self):
        self.lock = Lock()
        self.refs = {}
        self.attempts = 0
        self.unavailable = False

    def create(self, intent, bundle):
        with self.lock:
            self.attempts += 1
            key = (intent.destination, intent.ref)
            if key in self.refs:
                raise FileExistsError
            self.refs[key] = (intent.commit, bundle)

    def read(self, intent):
        if self.unavailable:
            raise ConnectionError
        return self.refs.get((intent.destination, intent.ref))


@pytest.fixture
def ledger(tmp_path, approved):
    path = tmp_path / "claims.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE approvals (
            id TEXT PRIMARY KEY, destination TEXT, ref TEXT, revision TEXT, digest TEXT,
            state TEXT, UNIQUE(destination, ref))""")
        db.execute("""CREATE TABLE receipts (
            id TEXT PRIMARY KEY, destination TEXT, ref TEXT, revision TEXT, digest TEXT)""")
        db.execute(
            "INSERT INTO approvals VALUES ('one', ?, ?, ?, ?, 'ready')",
            (approved.destination, approved.ref, approved.commit, approved.digest),
        )
    return path


def reconcile(path, remote):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        *fields, state = db.execute(
            "SELECT destination, ref, revision, digest, state FROM approvals WHERE id='one'"
        ).fetchone()
        if state != "claimed":
            return state
        intent = Intent(*fields)
        try:
            found = remote.read(intent)
        except ConnectionError:
            return "held"
        if (
            not found
            or found[0] != intent.commit
            or hashlib.sha256(found[1]).hexdigest() != intent.digest
        ):
            return "held"
        db.execute("INSERT INTO receipts VALUES ('one', ?, ?, ?, ?)", fields)
        db.execute("UPDATE approvals SET state='complete' WHERE id='one'")
        return "complete"


def send(path, remote, request, bundle, interrupt=False):
    if hashlib.sha256(bundle).hexdigest() != request.digest:
        raise PermissionError("changed bundle")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        *fields, state = db.execute(
            "SELECT destination, ref, revision, digest, state FROM approvals WHERE id='one'"
        ).fetchone()
        if request != Intent(*fields):
            raise PermissionError("changed approval")
        if state != "ready":
            return state
        db.execute("UPDATE approvals SET state='claimed' WHERE id='one'")
    remote.create(request, bundle)
    if interrupt:
        raise InterruptedError
    return reconcile(path, remote)


@pytest.mark.parametrize("change", ["destination", "ref", "commit", "digest", "bytes"])
def test_binding(ledger, entries, approved, change):
    remote = Remote()
    bundle = export(entries)
    request = approved
    if change in ("bytes", "digest"):
        bundle += b"!"
        if change == "digest":
            request = replace(approved, digest=hashlib.sha256(bundle).hexdigest())
    else:
        request = replace(approved, **{change: "changed"})
    with pytest.raises(PermissionError):
        send(ledger, remote, request, bundle)
    assert remote.attempts == 0
    assert send(ledger, remote, approved, export(entries)) == "complete"


def test_concurrent_send_and_receipt_recovery(ledger, entries, approved):
    remote = Remote()
    bundle = export(entries)
    barrier = Barrier(2, timeout=5)

    def race():
        barrier.wait()
        try:
            return send(ledger, remote, approved, bundle, interrupt=True)
        except InterruptedError:
            return "interrupted"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(race) for _ in range(2)]
        assert sorted(f.result() for f in results) == ["claimed", "interrupted"]
    assert remote.read(approved) == (approved.commit, bundle)
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT * FROM receipts").fetchall() == []
    assert reconcile(ledger, remote) == "complete"
    assert reconcile(ledger, remote) == "complete"
    assert send(ledger, remote, approved, bundle) == "complete"
    assert remote.attempts == 1
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT * FROM receipts").fetchall() == [
            (
                "one",
                approved.destination,
                approved.ref,
                approved.commit,
                approved.digest,
            )
        ]


@pytest.mark.parametrize("fault", ["missing", "unreadable", "commit", "bytes"])
def test_ambiguous_write_never_retries(ledger, entries, approved, fault):
    remote = Remote()
    bundle = export(entries)
    with pytest.raises(InterruptedError):
        send(ledger, remote, approved, bundle, interrupt=True)
    key = (approved.destination, approved.ref)
    if fault == "missing":
        del remote.refs[key]
    elif fault == "unreadable":
        remote.unavailable = True
    elif fault == "commit":
        remote.refs[key] = ("other", bundle)
    else:
        remote.refs[key] = (approved.commit, b"other")
    assert reconcile(ledger, remote) == "held"
    assert send(ledger, remote, approved, bundle) == "claimed"
    assert remote.attempts == 1
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT * FROM receipts").fetchall() == []


def test_existing_ref_cannot_be_overwritten(ledger, entries, approved):
    remote = Remote()
    remote.refs[approved.destination, approved.ref] = ("existing", b"original")
    with pytest.raises(FileExistsError):
        send(ledger, remote, approved, export(entries))
    assert remote.read(approved) == ("existing", b"original")
    assert reconcile(ledger, remote) == "held"
