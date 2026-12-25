"""Vault tasks: Claude Code or Codex does a job in the user's vault, asked for from the chat.

1. Aura asks (ask_developer). Its approval card shows the task, the Developer, and exactly what
   leaves this Mac: the task and a copy of one vault folder (how many files, how large).
2. That copy, and nothing else, goes into a scratch workspace. The Developer works on it in the
   Developer container (container.py): it sees no other file on this Mac, and reaches only its
   own vendor.
3. Every file it created, changed or deleted is shown with its diff, each with its own Allow /
   Deny (default Deny). Only allowed changes reach the vault, and only where the vault's file is
   still exactly as it was copied: anything changed meanwhile is left alone.

The vault is the only place a task can change: never Aura's own code (the Integrity Rule).
"""

from __future__ import annotations

import difflib
import errno
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from aura import private_places
from aura.holds import EMPTY, REFUSAL, Policy
from aura.moral_code import with_code
from aura.personal_data import open_plain, read_plain
from aura.tools.vault import (
    BUILD_OUTPUT,
    RESOLUTION,
    SOURCE_MIRROR,
    Vault,
    VaultError,
    folded_parts,
    human_size,
    within,
)

MAX_FILES = 10_000  # files copied into a task's workspace
MAX_BYTES = 300 * 1024 * 1024  # ... and their total size (the user's choice, 2026-11-27)
MAX_CHANGES = 200  # changes one task may bring back for approval
MAX_FILE_BYTES = 50 * 1024 * 1024  # a single file it may write
DIFF_LINES = 60  # diff lines shown per change
SKIP = {".DS_Store"}  # Finder's files: never copied, never compared
# What opening a listed file says when it isn't that file any more: deleted or moved, or a link, a pipe or a
# folder now. The user tidies notes while a copy is made, so that is no failure. Any other error still is one.
GONE = {errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EINVAL}
# Build output and caches (tools/vault.BUILD_OUTPUT) are never copied, compared or written back, so
# they can't fill a task's limits or clutter the vault (a stale app/.build once made the Aura sandbox
# 397 MB).
GENERATED = BUILD_OUTPUT
# A task aimed at the whole Vault is for the user's content, not Aura's runtime machinery. A user
# can still explicitly choose `Aura/` when they want a Developer to work on the project sandbox.
SYSTEM_ROOTS = {"Aura", "Audit_Staging", "Audit_Temp", "Skills Inbox", "Neo_Logs", SOURCE_MIRROR, RESOLUTION}
# A Neo (HOL) session snapshots the whole Vault, Aura's project included, minus what Aura owns or
# guards: its audit staging, the Skills Inbox, the live skill registry (Workshop-only), the app's
# conversation store, the Neo intake lane (mounted read-only on its own), and top-level dot-folders
# such as `.aura-hol` savepoints. These paths are never copied, compared, or written back.
# The source mirror too (Aura's ruling on F4, 2026-12-09): it is for Aura's reading, and Neo's copy,
# and so every check's copy of his workspace, never holds it.
HOL_EXCLUDED_ROOTS = {"Audit_Staging", "Audit_Temp", "Skills Inbox", "Chats", "Conversations", "Neo_Logs",
                      SOURCE_MIRROR, RESOLUTION}
HOL_EXCLUDED_PATHS = {"Aura/skills", "Workstation/Agents", "Workstation/Agent Inbox", "Workstation/Retired Agents",
                      "Workstation/Agent_Lifecycle.jsonl", "The_Interface_Many/Neo/Incoming"}
PROFILES = ("task", "hol")
TASK_LIMITS = (10, 20_000)  # characters


class VaultTaskError(ValueError):
    pass


@dataclass
class Change:
    path: str  # vault-relative, e.g. "The_Absolute_R/forms.md"
    kind: str  # "create" | "modify" | "delete" | "create_folder" | "delete_folder"
    source: str = ""  # workspace-relative file holding the new content
    before: str | None = None  # the vault file's sha256 when it was copied (None: it didn't exist)
    after: str = ""  # the new content's sha256 when it was listed ("": no new content, or not known)
    added: int = 0
    removed: int = 0
    size: int = 0
    binary: bool = False
    diff: list[str] = field(default_factory=list)

    def headline(self) -> str:
        what = {"create": "create", "modify": "change", "delete": "delete", "create_folder": "create folder",
                "delete_folder": "delete folder"}[self.kind]  # fmt: skip
        shown = self.path + ("/" if self.kind.endswith("folder") else "")
        if self.kind.endswith("folder"):
            detail = " (only if empty)" if self.kind == "delete_folder" else ""
        elif self.binary:
            detail = f" (binary, {human_size(self.size)})"
        elif self.kind == "delete":
            detail = f" ({human_size(self.size)}, −{self.removed} lines)"
        elif self.kind == "create":
            detail = f" ({human_size(self.size)}, +{self.added} lines)"
        else:
            detail = f" (+{self.added} −{self.removed})"
        return f"{what} '{shown}'{detail}"

    def digest(self) -> str:
        """Names this exact change, content included (the card's diff may be trimmed): an answer sends back
        the digests its card showed, so it can't decide other files."""
        return hashlib.sha256(json.dumps([self.path, self.kind, self.before, self.after]).encode()).hexdigest()

    def describe(self) -> str:
        """The approval card's text: the headline, then the diff (the card colors + and −)."""
        return "\n".join([self.headline() + (":" if self.diff else ""), *(f"    │ {line}" for line in self.diff)])


@dataclass
class Copy:
    folder: str  # vault-relative ("." for the whole vault)
    files: dict[str, str]  # workspace-relative path -> sha256 at copy time
    folders: set[str]
    bytes: int
    profile: str = "task"  # which paths _walk leaves out: "task" (Vault tasks) or "hol" (Neo sessions)
    left_out: dict[str, str] = field(default_factory=dict)  # Vault path -> why the copy doesn't hold it (HOL: personal data)
    # workspace-relative path -> the file's modification time (ns) when it was copied. A hold's line is
    # judged by this, not by the Vault path now (T4i-2). A copy from before this has none, and while a
    # line is drawn such a file counts as inside it: the path now can't say what was copied then.
    times: dict[str, int] = field(default_factory=dict)


def unified(vault: Vault, copy: Copy, work: Path, changes: list[Change]) -> str:
    """The changes as one complete unified diff, read from the files, for the offline skills (W8b).
    Not the card's diff: that one is trimmed, so its hunk counts don't match its lines, and a skill
    parsing it would read the next file's headers as content. Binary files and folders have no lines."""
    _, origin = source_folder(vault, copy.folder)
    out: list[str] = []
    for c in changes:
        if c.binary or c.kind.endswith("folder"):
            continue
        rel = c.source or (c.path if copy.folder == "." else PurePosixPath(c.path).relative_to(copy.folder).as_posix())
        old = _text(origin / rel) if c.kind != "create" and (origin / rel).is_file() else []
        new = _text(work / rel) if c.kind != "delete" and (work / rel).is_file() else []
        if old is None or new is None:
            continue
        out.extend(difflib.unified_diff(old, new, "/dev/null" if c.kind == "create" else f"a/{c.path}",
                                        "/dev/null" if c.kind == "delete" else f"b/{c.path}", lineterm=""))
    return "\n".join(out)


def _sha(path: Path) -> str:
    return hashlib.sha256(read_plain(path)).hexdigest()  # a pipe swapped in raises, never blocks


def _excluded(root: Path, folder: Path, name: str, profile: str) -> bool:
    if profile == "hol":
        if folder == root and (name in HOL_EXCLUDED_ROOTS or name.startswith(".")):
            return True
        return (folder / name).relative_to(root).as_posix() in HOL_EXCLUDED_PATHS
    # Hidden folders at the top of the copy (`.aura-hol` savepoints, `.obsidian`, ...) are never
    # task content: a review once read an old savepoint there as if it were current code (12-02).
    return folder == root and (name in SYSTEM_ROOTS or name.startswith("."))


def _guarded(vault: Vault, folder: str) -> frozenset[tuple[str, ...]]:
    """The skill folders inside a vault folder, relative to it. Only the Workshop changes them, so a copy
    never holds one: the user would be asked to approve a change that can't be applied. Nor the folders of
    saved chats and plan copies, unless the job is aimed at one: the Developer's answer could quote them (R2)."""
    return frozenset(rest for guarded in (*vault.skill_folders, *private_places.PARTS, private_places.MOMENT_PARTS) if (rest := within(folder, guarded)))


def _left_out(vault: Vault, copy: Copy) -> frozenset[tuple[str, ...]]:
    """What a copy was made without. A Neo session's leaves out HOL_EXCLUDED_PATHS instead (_excluded), so
    comparing it any other way would show files as deleted that he never touched."""
    return frozenset() if copy.profile == "hol" else _guarded(vault, copy.folder)


def left_behind(vault: Vault, copy: Copy, work: Path) -> str:
    """What to tell the user about work in a folder the copy was made without, which is never brought back. Empty
    when none."""
    def has_files(folder: Path) -> bool:  # on the host, in what a container left: no link is followed
        if any(path.is_symlink() for path in (folder, *folder.parents) if path != work and path.is_relative_to(work)):
            return False
        return any(names for _, _, names in os.walk(folder))

    def spelled(rest: tuple[str, ...]) -> list[Path]:
        """The folders in `work` that `rest` names. It is kept folded to lower case, as the folders are
        compared, and a disk that tells letter case apart (Linux) has the folder under its own spelling,
        or under several."""
        found = [work]
        for part in rest:
            found = [entry for folder in found if folder.is_dir() and not folder.is_symlink()
                     for entry in folder.iterdir() if folded_parts((entry.name,)) == folded_parts((part,))]
        return found

    held = sorted("/".join(rest) for rest in _left_out(vault, copy) if any(has_files(folder) for folder in spelled(rest)))
    if not held:
        return ""
    private = {"/".join(rest) for parts in private_places.PARTS if (rest := within(copy.folder, parts))}
    why = ([" Only the Workshop changes Aura's skills."] if set(held) - private else []) + (
        [" A job changes saved chats or plan copies only when its folder is set to theirs."] if private & set(held) else [])
    return "Not brought back: files in " + ", ".join(f"'{name}/'" for name in held) + "." + "".join(why)


def _walk(root: Path, profile: str = "task",
          leave_out: frozenset[tuple[str, ...]] = frozenset()) -> tuple[list[Path], list[Path]]:
    """Regular files and folders under root, without the folders named in `leave_out` (_guarded). Links are
    skipped, never followed."""
    if profile not in PROFILES:
        raise ValueError(f"unknown copy profile: {profile}")
    files, folders = [], []
    for dirpath, dirnames, filenames in os.walk(root):  # followlinks=False: a linked folder isn't entered
        base = Path(dirpath)
        for d in list(dirnames):
            # .git (Aura/'s Neo Protocol history, vault_git.py) is never copied, compared or written.
            if (base / d).is_symlink() or d in GENERATED or d == ".git" or _excluded(root, base, d, profile) \
                    or (leave_out and folded_parts((base / d).relative_to(root).parts) in leave_out):
                dirnames.remove(d)
            else:
                folders.append(base / d)
        files += [base / f for f in filenames if f not in SKIP and not (base / f).is_symlink() and (base / f).is_file()
                  and not (profile == "hol" and (base / f).relative_to(root).as_posix() in HOL_EXCLUDED_PATHS)
                  and not (leave_out and folded_parts((base / f).relative_to(root).parts) in leave_out)]
    return sorted(files), sorted(folders)


def check_task(task: str, folder: str = ".") -> None:
    if not TASK_LIMITS[0] <= len(task.strip()) <= TASK_LIMITS[1]:
        raise VaultTaskError(f"the task must be {TASK_LIMITS[0]}-{TASK_LIMITS[1]} characters")
    check_scope(task, folder)


# A path inside one of Aura's own folders, written the way a task names it ("Aura/docs/specs/x.md").
_SYSTEM_PATH = re.compile(r"(?<![\w/.-])(" + "|".join(re.escape(root) for root in sorted(SYSTEM_ROOTS)) + r")/")


def check_scope(task: str, folder: str) -> None:
    """Refuse a whole-Vault task that names a path the whole-Vault copy leaves out.

    Aura's own folders (SYSTEM_ROOTS) aren't in a "." copy, so a task about, say, a spec in
    Aura/docs/specs would run on a copy without it (2026-12-02: a review read an old savepoint
    instead). The fix is the folder, so say which one."""
    if (folder or ".").strip().strip("/").split("/")[0].casefold() == SOURCE_MIRROR.casefold():
        raise VaultTaskError(f"'{SOURCE_MIRROR}' is a read-only mirror of Aura's source: nothing a task changes "
                             "there is kept. Change the repository, and the mirror follows the next commit")
    for place, parts in zip(private_places.PLACES, private_places.PARTS):  # left out by _guarded
        if within((folder or ".").strip(), parts) and re.search(rf"(?<![\w.-]){re.escape(place)}(?![\w-])/?", task):
            raise VaultTaskError(f"'{place}/' isn't part of this job's copy (saved chats and plan copies can hold private "
                                 f"text); set the folder to '{place}' to work on it")
    if (folder or ".").strip() not in ("", "."):
        return
    if match := _SYSTEM_PATH.search(task):
        root = match.group(1)
        if root == SOURCE_MIRROR:
            raise VaultTaskError(f"'{SOURCE_MIRROR}/' is a read-only mirror of Aura's source and isn't part of a "
                                 "task's copy. Change the repository, and the mirror follows the next commit")
        raise VaultTaskError(f"'{root}/' isn't part of a whole-vault copy (Aura's own folders are left out); "
                             f"set the folder to '{root}' to work on it")


def source_folder(vault: Vault, folder: str) -> tuple[str, Path]:
    """The vault folder a task copies: (its vault-relative name, its real path)."""
    try:
        path = vault.resolve(folder or ".")
    except VaultError as e:
        raise VaultTaskError(str(e)) from e
    if not path.is_dir():
        raise VaultTaskError(f"'{folder}' is not a folder in the vault")
    rel = path.relative_to(vault.root).as_posix()
    if any(within(rel, guarded) == () for guarded in vault.skill_folders):
        raise VaultTaskError(f"'{rel}' holds Aura's skills or their audits, which only the Workshop changes")
    return ("." if rel in ("", ".") else rel), path


def measure(vault: Vault, folder: str) -> tuple[str, int, int]:
    """(folder, files, bytes) of what a task would copy, refused beyond the limits."""
    name, path = source_folder(vault, folder)
    files, _ = _walk(path, leave_out=_guarded(vault, name))
    size = total_size(files)
    if len(files) > MAX_FILES or size > MAX_BYTES:
        raise VaultTaskError(f"'{name}' is too large to hand over ({len(files)} files, {human_size(size)}; the limit is "
                             f"{MAX_FILES} files and {human_size(MAX_BYTES)}): choose a smaller folder")  # fmt: skip
    return name, len(files), size


def total_size(files: list[Path]) -> int:
    """The bytes of listed files, without any that went since."""
    size = 0
    for path in files:
        try:
            size += path.lstat().st_size
        except OSError as error:
            if error.errno not in GONE:
                raise
    return size


def copy_listed(path: Path, target: Path, policy: Policy = EMPTY,
                derived: Callable[[Path, bytes], bool] | None = None) -> tuple[str, int, int] | None:
    """Copy one listed file, opened once: the sha256 and size of what was written and the modification
    time (ns) the file had, or None when it went since it was listed. A link in the file's own place
    isn't followed; a folder above it swapped for one is (accepted). `derived`: the Vault's own question
    about a file whose bytes alone don't say it is held (`Vault._chat_on_hold`: a chat's file, a plan's
    or a concept's copy); asked while a hold is active, like the policy."""
    try:
        source = open_plain(path)
    except OSError as error:
        if error.errno in GONE:
            return None
        raise
    if policy.restricted:
        # Check before writing any bytes to an agent-visible workspace.
        with source:
            modified = os.fstat(source.fileno()).st_mtime_ns
            data = source.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES or policy.blocks(path, data) or (derived is not None and derived(path, data)):
            raise VaultTaskError(REFUSAL)
        target.write_bytes(data)
        return hashlib.sha256(data).hexdigest(), len(data), modified
    digest, size = hashlib.sha256(), 0
    with source, open(target, "wb") as out:
        modified = os.fstat(source.fileno()).st_mtime_ns
        while chunk := source.read(1 << 20):
            out.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size, modified


def prepare(vault: Vault, folder: str, work: Path) -> Copy:
    """Copy the folder into a fresh workspace; remember exactly what was copied."""
    name, path = source_folder(vault, folder)
    measure(vault, folder)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    files, folders = _walk(path, leave_out=_guarded(vault, name))
    copy = Copy(name, {}, set(), 0)
    policy = vault.policy()
    for d in folders:
        rel = d.relative_to(path).as_posix()
        (work / rel).mkdir(parents=True, exist_ok=True)
        copy.folders.add(rel)
    for f in files:
        rel = f.relative_to(path).as_posix()
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        if copied := copy_listed(f, work / rel, policy, vault._chat_on_hold):
            copy.files[rel] = copied[0]
            copy.bytes += copied[1]
            copy.times[rel] = copied[2]
    # Security T4: the conversation whose tool call started this job was given these versions. On
    # record before the Developer sees the copy; a job started outside a conversation records nothing.
    vault._record_inputs([(path / rel, digest) for rel, digest in copy.files.items()])
    return copy


def vault_changes(vault: Vault, copy: Copy, walk=None) -> tuple[list[tuple[str, Path]], list[str]]:
    """Every file of a copy's source that changed or appeared since the copy was made, with its path
    in the Vault, and every file of the copy that is gone. baseline_drift's comparison, unbounded and
    files only: Trinity reads the current versions without the copy being touched (2026-12-15)."""
    _, origin = source_folder(vault, copy.folder)
    files, _ = walk(origin) if walk else _walk(origin, copy.profile, _left_out(vault, copy))
    current = {path.relative_to(origin).as_posix(): path for path in files}
    def differs(rel: str) -> bool:
        try:
            return rel not in copy.files or _sha(current[rel]) != copy.files[rel]
        except OSError:  # moved or unreadable since the walk: changed, and the copy step decides (code review)
            return True

    changed = [(rel, current[rel]) for rel in sorted(current) if differs(rel)]
    gone = []
    for rel in sorted(set(copy.files) - set(current)):
        try:  # still there, only left out by the walk now (personal, unreadable): changed, never "gone"
            (origin / rel).lstat()
            changed.append((rel, origin / rel))
        except FileNotFoundError:
            gone.append(rel)
        except OSError:
            changed.append((rel, origin / rel))
    return sorted(changed), gone


def baseline_drift(vault: Vault, copy: Copy, walk=None) -> list[str]:
    """Bounded, synchronous differences between a session's copy and its Vault source.

    This is deliberately a just-in-time check, not a watcher.  HOL already bounds a copied
    project at session start, so checking that same bounded baseline before another connected
    turn prevents an external edit from silently becoming part of the agent's mental model.
    `walk(origin)` is the caller's own choice of files and folders, when its copy leaves out more
    than the profile does: what a copy never holds is not a change to it.
    """
    try:
        _, origin = source_folder(vault, copy.folder)
    except VaultTaskError as error:
        return [str(error)]
    files, folders = walk(origin) if walk else _walk(origin, copy.profile, _left_out(vault, copy))
    current = {path.relative_to(origin).as_posix(): path for path in files}
    current_folders = {path.relative_to(origin).as_posix() for path in folders}
    changed = []
    for rel in sorted(set(copy.files) & set(current)):
        try:
            if _sha(current[rel]) != copy.files[rel]:
                changed.append(rel)
        except OSError as error:
            if error.errno not in GONE:
                raise
            del current[rel]  # it went since the walk, so it is missing
    missing = sorted(set(copy.files) - set(current))
    added = sorted(set(current) - set(copy.files))
    missing_folders = sorted(copy.folders - current_folders)
    added_folders = sorted(current_folders - copy.folders)
    findings = ([f"changed file: {rel}" for rel in changed]
                + [f"missing file: {rel}" for rel in missing]
                + [f"new file: {rel}" for rel in added]
                + [f"missing folder: {rel}" for rel in missing_folders]
                + [f"new folder: {rel}" for rel in added_folders])
    return findings[:8]


def prompt(task: str, folder: str = ".", vault: Vault | None = None) -> str:
    """The Developer's brief. `folder`: the vault folder copied as the current directory, so a
    vault path in the task ("The_Interface_Many/models/") lands where it belongs instead of one
    level too deep (seen 2026-11-27: The_Interface_Many/The_Interface_Many/models)."""
    where = ("It is the current directory, and it is the vault's top folder"
             if folder in ("", ".") else
             f"It is the current directory, and it is the vault folder '{folder}'. A path in the task that starts "
             f"with '{folder}/' means the same place here without that prefix: for '{folder}/notes/a.md', write "
             "'notes/a.md'. Never create a folder of that name inside this one")
    limits = sorted("/".join(rest) for guarded in vault.skill_folders if (rest := within(folder, guarded))) if vault and folder not in ("", ".") else []
    limit = (f"Never put anything in {', '.join(f"'{name}/'" for name in limits)}: Aura's skills change only through "
             "her Workshop, and files there are not brought back.\n\n") if limits else ""
    return with_code(
        "You are working for Aura, the user's personal AI agent, on a copy of a folder from the user's notes "
        f"vault. {where}; nothing else on the user's computer is available to you.\n\n"
        "The task, written by Aura from the user's request:\n"
        f"{task.strip()}\n\n{limit}"
        "Put a temporary file (a plan, notes, a scratch script) in this folder's `_scratch/` folder: Aura "
        "clears it a week after it was last changed. Make the changes directly in the files here. Afterwards the user sees every file you created, changed "
        "or deleted, with its diff, and allows or denies each one, so change only what the task needs. Don't "
        "use the network.\n\n"
        "If AURA_ENGINEERING.md is present, this is an Aura project sandbox: read it before changing code and "
        "follow its strategic workflow. In particular, use the glossary and relevant ADRs, avoid inventing "
        "product decisions, verify behavior with the repository's checks, and record evidence and risks for "
        "non-trivial changes. This workflow does not authorize any access outside this workspace.\n\n"
        "When you're done, reply with a short summary of what you changed, the checks you ran, and any remaining "
        "risks or unanswered questions.",
        agent="aura",  # the Developer works for Aura: her corrections apply (Trust Ledger B3)
        task=task,  # the Wisdom passages are chosen for the task, not the whole brief
        at_vault_root=folder in ("", "."),  # in a subfolder, a proposals path would land inside it
    )


def _text(path: Path) -> list[str] | None:
    data = path.read_bytes()
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None


def _trim(lines: list[str]) -> list[str]:
    lines = [line[:200] for line in lines]
    return lines if len(lines) <= DIFF_LINES else [*lines[:DIFF_LINES], f"… ({len(lines) - DIFF_LINES} more lines)"]


def _vault_path(copy: Copy, rel: str) -> str:
    return rel if copy.folder == "." else str(PurePosixPath(copy.folder) / rel)


def collect(vault: Vault, copy: Copy, work: Path) -> list[Change]:
    """What the Developer changed in the workspace, compared with what was copied."""
    _, origin = source_folder(vault, copy.folder)
    files, folders = _walk(work, copy.profile, _left_out(vault, copy))
    now = {f.relative_to(work).as_posix(): f for f in files}
    changes: list[Change] = []
    for rel, f in now.items():
        old_sha = copy.files.get(rel)
        sha = _sha(f)
        if sha == old_sha:
            continue
        new = _text(f)
        old = _text(origin / rel) if old_sha is not None and (origin / rel).is_file() else []
        c = Change(_vault_path(copy, rel), "modify" if old_sha else "create", source=rel, before=old_sha, after=sha,
                   size=f.stat().st_size)  # fmt: skip
        if new is None or old is None:
            c.binary = True
        else:
            body = list(difflib.unified_diff(old, new, lineterm="", n=2))[2:] if old_sha else [f"+{x}" for x in new]
            c.added = sum(1 for x in body if x.startswith("+"))
            c.removed = sum(1 for x in body if x.startswith("-"))
            c.diff = _trim(body)
        changes.append(c)
    for rel, sha in copy.files.items():
        if rel not in now:
            old = _text(origin / rel) if (origin / rel).is_file() else None
            c = Change(_vault_path(copy, rel), "delete", before=sha,
                       size=(origin / rel).stat().st_size if (origin / rel).is_file() else 0)  # fmt: skip
            c.binary = old is None
            c.removed = len(old or [])
            changes.append(c)
    have = {d.relative_to(work).as_posix() for d in folders}
    for rel in sorted(have - copy.folders):
        if not any(k.startswith(rel + "/") for k in now):  # a new folder with files appears with them
            changes.append(Change(_vault_path(copy, rel), "create_folder"))
    for rel in sorted(copy.folders - have, key=lambda r: -r.count("/")):  # deepest first
        changes.append(Change(_vault_path(copy, rel), "delete_folder"))
    return changes


ORDER = {"modify": 0, "create": 0, "create_folder": 1, "delete": 2, "delete_folder": 3}


NO_TIME = 2**63 - 1  # no time was recorded for a copied file: later than any line


def blocked(vault: Vault, copy: Copy, changes: list[Change], allowed: list[bool]) -> bool:
    """A held input invalidates the whole proposal. Never partly apply a blocked batch."""
    if not any(allowed):
        return False
    policy = vault.policy()
    if not policy.restricted:
        return False
    return (policy.unavailable
            # what the job was given, as it was when it was copied: its bytes and the time they had then
            or any(policy.matches(vault.root / copy.folder / rel, digest, modified=copy.times.get(rel, NO_TIME))
                   for rel, digest in copy.files.items())
            # what is about to be written: a path with nothing at it is a new file (write_atomic asks again)
            or any(policy.matches(vault.root / c.path, c.after or "", missing_ok=True)
                   for c, ok in zip(changes, allowed) if ok))


def apply(vault: Vault, copy: Copy, work: Path, changes: list[Change], allowed: list[bool],
          **context: Any) -> list[str]:
    """Write the allowed changes to the vault. Returns one line per change, for the model. Each file
    written or deleted keeps its earlier content in the change store, recorded with `context` (who
    made it, who approved it, the session and tickets: Trust Ledger B1)."""
    if blocked(vault, copy, changes, allowed):
        return [f"Not applied: {REFUSAL}" for _ in changes]
    lines: list[str] = []
    for change, ok in sorted(zip(changes, allowed), key=lambda pair: ORDER[pair[0].kind]):
        if not ok:
            lines.append(f"Denied (left as it was): {change.headline()}")
            vault.audit.record("vault_change_denied", path=change.path, kind=change.kind)
            continue
        try:
            done = _apply_one(vault, work, change, context)
        except (VaultError, OSError) as e:
            done = f"Not applied: {change.headline()}: {e}"
        lines.append(done)
        if not done.startswith("Not applied"):
            vault.audit.record("vault_change_applied", path=change.path, kind=change.kind)
    return lines


def _apply_one(vault: Vault, work: Path, c: Change, context: dict[str, Any]) -> str:
    """Files are written and deleted through the Vault, which holds the user's fences (B3) and keeps
    the earlier content (B1); a refusal there is a VaultError, reported as "Not applied"."""
    target = vault.writable(c.path)  # generated files (Capabilities.md) are never changed
    if target == vault.root:
        raise VaultError("that is the vault itself")
    if c.kind in ("create", "modify"):
        src = work / c.source
        if src.is_symlink() or not src.is_file():
            return f"Not applied: {c.headline()}: the new file is missing"
        if src.stat().st_size > MAX_FILE_BYTES:
            return f"Not applied: {c.headline()}: larger than {human_size(MAX_FILE_BYTES)}"
        current = _sha(target) if target.is_file() else None
        if target.exists() and not target.is_file():
            return f"Not applied: {c.headline()}: a folder is in the way"
        if current != c.before:
            return f"Not applied: {c.headline()}: the vault's copy changed after the task started"
        data = src.read_bytes()
        if c.after and hashlib.sha256(data).hexdigest() != c.after:
            return f"Not applied: {c.headline()}: the new file changed after it was listed"
        # create: the Vault publishes it without clobbering a file that appeared meanwhile;
        # modify: it rechecks the approved state just before replacing.
        vault.write_atomic(c.path, data, overwrite=current is not None, expected_sha256=current, change=context)
        if not target.is_file() or _sha(target) != hashlib.sha256(data).hexdigest():
            # Do not try to restore a value after a concurrent writer won the race: that would
            # overwrite an external change.  The caller refreshes its workspace before another turn.
            return f"Not applied: {c.headline()}: the vault's copy did not match the approved content after writing"
        return ("Created" if c.kind == "create" else "Updated") + f" '{c.path}'"
    if c.kind == "delete":
        if not target.is_file():
            return f"Not applied: {c.headline()}: it's already gone"
        if _sha(target) != c.before:
            return f"Not applied: {c.headline()}: the vault's copy changed after the task started"
        vault.delete(c.path, change=context)
        return f"Deleted '{c.path}'"
    if c.kind == "create_folder":
        if not target.is_dir():
            vault.make_folder(c.path, change=context)
        return f"Created folder '{c.path}/'"
    if not target.is_dir():
        return f"Not applied: {c.headline()}: it's already gone"
    if any(target.iterdir()):
        return f"Not applied: {c.headline()}: it isn't empty"
    vault.delete(c.path, change=context)
    return f"Deleted folder '{c.path}/'"
