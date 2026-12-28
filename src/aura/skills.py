"""The Skill Registry: Aura's library of approved, sandboxed capabilities.

Each skill is one folder in skills/: skill.toml (manifest), skill.py (def run(args) -> str) and
test_skill.py. Skill code is never imported on the host: the host only reads, hashes and scans
it. It runs only inside its own sandbox image. A skill loads only if the user approved this exact
content (by hash); approvals live in Aura's data folder, outside the repository, so nothing written
into skills/ can approve itself.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Collection, Mapping
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import Field, create_model

from aura import personal_data, private_places
from aura.audit import AuditLog
from aura.capabilities import Capability, skill_capability
from aura.sandbox_inputs import InputRefused
from aura.tools.sandbox import (
    RunResult,
    Sandbox,
    SandboxUnavailable,
    format_result,
    vault_mount,
)
from aura.tools.vault import BUILD_OUTPUT

log = logging.getLogger(__name__)

NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}\Z")  # \Z: `$` would also let a final newline through
PIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9.+!-]+$")
MAX_BYTES = 256 * 1024
BASE_IMAGE = "aura-sandbox:1"

# Runs inside the skill's container: call run() with the given arguments.
CALL = """
import json, sys
sys.path.insert(0, "/skill")
from skill import run
out = run(json.loads({args!r}))
print(out if isinstance(out, str) else json.dumps(out))
"""
# Runs inside the skill's container: every test_* function in test_skill.py, as JSON results.
TESTS = """
import importlib, json, sys, traceback
sys.path.insert(0, "/skill")
mod = importlib.import_module("test_skill")
results = []
for name in sorted(n for n in dir(mod) if n.startswith("test_")):
    try:
        getattr(mod, name)()
        results.append({"name": name, "status": "passed", "detail": ""})
    except Exception:
        results.append({"name": name, "status": "failed", "detail": traceback.format_exc(limit=3)[-800:]})
# A fresh line: an unfinished print from the tests can't swallow it (Aura's HOLD on 9cc4d41).
print("\\nAURA_TESTS " + json.dumps(results))
"""


RESULT_MARK = "AURA_TESTS "
RESULT_LIMIT = 1_000_000  # characters: far above any real run (Aura's skills: under 4,000)


def read_test_results(result: RunResult) -> list[dict[str, str]]:
    """A skill's test run, read strictly: its results only from a run that exited 0 in time and printed
    exactly one well-formed, non-empty result line; anything else is one failed result saying why.

    A timeout, a crash, a second result line (the skill printed one, before or after the harness), a
    malformed line or no tests at all never reads as a pass (code review, 2026-12-15). The tests run in
    the harness's own process, so code written to forge a result can still do it: the risk scan and
    the sandbox remain the defences against hostile code."""

    def failed(detail: str) -> list[dict[str, str]]:
        return [{"name": "test_skill.py", "status": "failed", "detail": detail}]

    if result.timed_out:
        return failed("timed out")
    lines = [line for line in result.stdout.splitlines() if line.startswith(RESULT_MARK)]
    if result.exit_code != 0 or not lines:
        output = (result.stderr or result.stdout)[-800:]
        return failed(output or f"no result line (exit {result.exit_code})")
    if len(lines) > 1:
        return failed(f"more than one result line ({len(lines)}): only the test harness may print one")
    if len(lines[0]) > RESULT_LIMIT:
        return failed(f"the result line is over {RESULT_LIMIT:,} characters")
    try:
        results = json.loads(lines[0][len(RESULT_MARK):])
    except (ValueError, RecursionError, MemoryError):  # RecursionError: a deeply nested line (code review)
        return failed("the result line isn't JSON")
    if not isinstance(results, list) or not all(
        isinstance(r, dict) and isinstance(r.get("name"), str) and isinstance(r.get("status"), str)
        and isinstance(r.get("detail", ""), str) for r in results
    ):
        return failed("the result line isn't a list of test results")
    if not results:
        return failed("no test_* functions found in test_skill.py (module-level functions only)")
    return results


class SkillError(ValueError):
    pass


class SkillNotInstalled(SkillError):
    pass


class SkillFlagged(SkillError):
    pass


class SkillChanged(SkillError):
    """Its live files aren't what was approved any more."""


class SkillRefused(SkillError):
    """A container's skill run refused before anything ran (R13). `reason` is the audit's word for it:
    role, unknown, invalid, unapproved, changed, disabled, flagged, symlink, no_image_id, image,
    image_missing, workspace."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class CheckedRun:
    """A container's skill run: which revision ran, and what the sandbox returned."""

    skill: str
    version: str
    digest: str  # 12 characters, as audited
    result: RunResult


@dataclass(frozen=True)
class Reading:
    """A skill's folder as it was read, once: whatever is judged, hashed or run from it is about the same bytes."""

    files: dict[str, bytes]  # by path, without compiled code and Finder's own file
    cache: bool  # whether it held compiled code, which is part of nothing that was approved

    def digest(self) -> tuple[str, bool]:
        """These files' digest, and whether no others could have it (no NUL, and no compiled code beside them)."""
        h, exact = hashlib.sha256(), not self.cache
        for rel in sorted(self.files, key=lambda rel: rel.split("/")):  # as content_digest does
            exact = exact and b"\0" not in self.files[rel]
            h.update(rel.encode() + b"\0" + self.files[rel] + b"\0")
        return h.hexdigest(), exact

    def write(self, destination: Path) -> None:
        destination.mkdir(parents=True)
        for rel, data in self.files.items():
            place = destination / rel
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(data)


def read_skill(folder: Path) -> Reading:
    """Every regular file of a skill, into memory: a skill is small, and a full drive must not take one away. No
    link is followed: one, or anything but a file or folder, is refused (R13 condition 1). OSError for what can't
    be read, so nothing is left out without a word. Finder's .DS_Store is left out: it is in no copy that runs."""
    if not stat.S_ISDIR(os.lstat(folder).st_mode):  # the folder itself too: os.walk would follow a link to it
        raise SkillRefused("symlink", f"{folder.name} is a symbolic link or not a folder; the skill didn't run")

    def unread(error: OSError) -> None:
        raise error
    found: dict[str, bytes] = {}
    size, cache = 0, False
    for current, dirs, files in os.walk(folder, followlinks=False, onerror=unread):
        here = Path(current)
        for name in dirs + files:
            rel, about = (here / name).relative_to(folder).as_posix(), os.lstat(here / name)
            if stat.S_ISLNK(about.st_mode):
                raise SkillRefused("symlink", f"{rel} is a symbolic link; the skill didn't run")
            if not (stat.S_ISDIR(about.st_mode) or stat.S_ISREG(about.st_mode)):
                raise SkillRefused("symlink", f"{rel} isn't a regular file; the skill didn't run")
            if stat.S_ISREG(about.st_mode) and name != ".DS_Store":
                with personal_data.open_plain(here / name) as handle:
                    found[rel] = handle.read(MAX_BYTES - size + 1)  # never more than a skill may hold, even when it grows now
                size += len(found[rel])
                if size > MAX_BYTES:
                    raise SkillError(f"the skill is larger than {MAX_BYTES // 1024} KB")
        cache = cache or "__pycache__" in dirs
        dirs[:] = [d for d in dirs if d != "__pycache__"]
    return Reading(found, cache)


def checked_copy(folder: Path, destination: Path) -> None:
    """Copy a skill folder's regular files into `destination` (which must not exist), by `read_skill`'s rules. The
    caller hashes the copy, never the live folder, so a later change to the live folder can't reach the run."""
    read_skill(folder).write(destination)


# The one fixed, declarative HOL runner, by every name it has had. "aura_session_review" is its
# name before da389e4 (2026-12-01); skills offered as HOL sessions then still carry it, and their
# approvals are bound to those exact bytes, so the old name stays valid instead of forcing an edit.
# Step 4e of the skills audit (2026-12-12) moved every manifest off it and retired the live skill of
# that name, but kept this alias: manifest rules never reject a shape Aura has written (built-in
# sessions 1.0.0-1.3.0, restore points, older Inbox copies; tests/test_manifest_compat.py).
HOL_RUNNER = "neo_session_protocol"
HOL_RUNNERS = {HOL_RUNNER: HOL_RUNNER, "aura_session_review": HOL_RUNNER}


# Held while the live registry's folder is swapped or written: a restore of the project, a deploy and an
# uninstall each touch it, from different threads of the one server.
LIVE_SKILLS = threading.RLock()


def real_folder(vault_dir: Path, folder: Path) -> Path:
    """`folder`, which is inside the Vault, unless any level of it is a link: a candidate reached through one
    could be a folder from anywhere on the Mac, and a write through one would leave the Vault."""
    try:
        real = folder.resolve() == vault_dir.resolve() / folder.relative_to(vault_dir)
    except (OSError, RuntimeError):  # a link that leads back to itself
        real = False
    if not real:
        raise SkillError(f"'{folder.name}' is reached through a link, and it must be a real folder in the Vault")
    return folder


def outcome_of(result: object) -> str:
    """What became of a skill's call, in one of a few fixed phrases: "exit code 1", "timed out", "couldn't run",
    "disabled by the Continuous Audit", "changed after its approval", or "returned" when it is none of those.
    It is read from the first line of the result only, which Aura writes herself (format_result's line, or the
    skill tool's own refusal); the skill's output comes after it and can't stand in for it. This is what a record
    may keep of a skill's result in place of its text (packet 17): a blocked or crashed skill must not read as a
    working one, and no word of its output is kept."""
    first = result.split("\n", 1)[0] if isinstance(result, str) else ""
    if code := re.match(r"Exit code (-?\d{1,4}) \(", first):
        return f"exit code {code.group(1)}"
    if first.startswith("Timed out after "):
        return "timed out"
    if first.startswith("Couldn't run the skill:"):
        return "couldn't run"
    if first.startswith("The ") and " skill was disabled by the Continuous Audit" in first:
        return "disabled by the Continuous Audit"
    if first.startswith("The ") and " skill's files changed after the user approved them" in first:
        return "changed after its approval"
    return "returned"


def recorded_call(inputs: Mapping[str, Any], host: Collection[str] = ()) -> str:
    """What the audit keeps of a skill's call: the code that ran, with each input's name and length in place of
    its value. The sandbox records the code of every run, and a skill call's code holds its inputs: text the
    model copied from a private note, or a page Aura filled in, must not be written to the log that way
    (Aura's ruling on packet 15; packet 16). The container is handed the real call."""
    def said(name: str, value: object) -> str:
        size = f"{len(value):,} characters" if isinstance(value, str) else type(value).__name__
        return f"[{'filled by Aura, ' if name in host else ''}{size}, not recorded]"

    return CALL.format(args=json.dumps({name: said(name, value) for name, value in inputs.items()}))


# The conversation's own values for those sources, for the one skill call running now, or None where no
# conversation vouched for the call. Set around each skill call by that conversation's middleware
# (PlanStepMiddleware), as tools.web.GOAL_BARRED is, and read in _run_in_sandbox against the approved
# manifest. Never the model's arguments: with the filled inputs out of the tool's schema, a value the
# model sends for one is dropped, and here it is overwritten (packet 15, Aura's ruling).
HOST_FILL: ContextVar[Mapping[str, str] | None] = ContextVar("aura_host_fill", default=None)

# What a manifest's [host_inputs] may ask Aura to fill, from the conversation's own read_page results and
# nowhere else: the newest page's text (one part), the address it was finally read from, where its next
# part starts, and the addresses read so far, oldest first.
HOST_SOURCES = ("last_page_text", "last_page_address", "last_page_next_start", "pages_read_addresses")


def load_manifest(folder: Path) -> dict[str, Any]:
    """Validate a skill folder's structure and manifest; raise SkillError explaining any problem."""
    for required in ("skill.toml", "skill.py", "test_skill.py"):
        if not (folder / required).is_file():
            raise SkillError(f"missing {required}")
    try:
        return manifest_of(folder.name, read_skill(folder).files)
    except SkillRefused as error:
        raise SkillError("skills may not contain symbolic links") from error


def manifest_of(folder_name: str, files: dict[str, bytes]) -> dict[str, Any]:
    """The manifest in files that were read already, validated with them."""
    for required in ("skill.toml", "skill.py", "test_skill.py"):
        if required not in files:
            raise SkillError(f"missing {required}")
    try:
        text, code = files["skill.toml"].decode("utf-8"), files["skill.py"].decode("utf-8")
        m = tomllib.loads(text.replace("\r\n", "\n"))
    except UnicodeDecodeError as e:
        raise SkillError("skill.toml and skill.py must be UTF-8 text") from e
    except tomllib.TOMLDecodeError as e:
        raise SkillError(f"skill.toml is not valid TOML: {e}") from e
    except (RecursionError, MemoryError) as e:
        raise SkillError("skill.toml is nested too deeply to read") from e

    name = m.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        raise SkillError("name must be lowercase letters, digits and underscores (2-40 characters)")
    if name != folder_name:
        raise SkillError(f"name '{name}' must match the folder name '{folder_name}'")
    if not isinstance(m.get("version"), str) or not re.match(r"^\d+\.\d+\.\d+$", m["version"]):
        raise SkillError("version must look like 1.0.0")
    if not isinstance(m.get("purpose"), str) or not 10 <= len(m["purpose"]) <= 300:
        raise SkillError("purpose must be a sentence of 10-300 characters")
    inputs = m.get("inputs", {})
    if not isinstance(inputs, dict) or len(inputs) > 8 or not all(
        isinstance(k, str) and k.isidentifier() and isinstance(v, str) for k, v in inputs.items()
    ):
        raise SkillError("inputs must be up to 8 'name = \"description\"' entries")
    perms = m.get("permissions", {})
    if not isinstance(perms, dict):
        raise SkillError("[permissions] must be a table")
    if perms.get("network", False) is not False:
        raise SkillError("network access is not allowed for skills (Sprint 5 policy)")
    if perms.get("vault", "none") not in ("read", "none"):
        raise SkillError("vault permission must be 'read' or 'none'")
    # Inputs Aura fills from the conversation, so the model doesn't copy them (packet 15, Aura's ruling D1). Each
    # names one of the skill's own inputs and one fixed source; nothing else can be asked for. Never on a skill
    # that reads the Vault: what is filled is web page text, and it must not reach the places that stage Vault files.
    host = m.get("host_inputs", {})
    if not isinstance(host, dict):
        raise SkillError("[host_inputs] must be a table")
    for key, source in host.items():
        if key not in inputs:
            raise SkillError(f"[host_inputs] names '{key}', which isn't one of its inputs")
        if not isinstance(source, str) or source not in HOST_SOURCES:
            raise SkillError(f"[host_inputs].{key} must be one of: {', '.join(HOST_SOURCES)}")
    if host and perms.get("vault", "none") != "none":
        raise SkillError("a skill that reads the Vault can't have [host_inputs]")
    deps = m.get("dependencies", [])
    if not isinstance(deps, list) or not all(isinstance(d, str) and PIN.match(d) for d in deps):
        raise SkillError("every dependency must be pinned exactly, like 'pypdf==7.1.1'")
    try:
        tree = ast.parse(code)
    except (ValueError, RecursionError, MemoryError) as e:  # a SyntaxError goes on: its own message is the best one
        if isinstance(e, SyntaxError):
            raise
        raise SkillError("skill.py can't be read as Python") from e
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        raise SkillError("skill.py must define run(args)")
    # A HOL session is deliberately declarative.  It may select one of Aura's fixed runners and
    # provide a task brief, but it cannot smuggle a shell command or a host path through a skill
    # review.  This keeps the source checkout outside the HOL's authority.
    hol = m.get("hol")
    if hol is not None:
        if not isinstance(hol, dict):
            raise SkillError("[hol] must be a table")
        if set(hol) != {"runner", "prompt"}:
            raise SkillError("[hol] permits only runner and prompt")
        if not isinstance(hol.get("runner"), str) or hol["runner"] not in HOL_RUNNERS:
            raise SkillError("[hol].runner must be 'neo_session_protocol'")
        prompt = hol.get("prompt")
        if not isinstance(prompt, str) or not 10 <= len(prompt) <= 12_000:
            raise SkillError("[hol].prompt must be 10-12000 characters")
    return {"name": name, "version": m["version"], "purpose": m["purpose"], "inputs": inputs,
            "permissions": {"network": False, "vault": perms.get("vault", "none")}, "dependencies": deps,
            "hol": hol, "host_inputs": dict(host)}  # fmt: skip


def migratable(approvals: dict[str, Any]) -> dict[str, str | None]:
    """Each approval's digest, for Vault.migrate_skill_registry. None where the approval doesn't say that its
    digest was exact: files nobody approved could share it, so that skill is offered for a new audit."""
    return {name: entry.get("digest") if entry.get("exact") is True else None for name, entry in approvals.items()}


def content_digest(folder: Path) -> tuple[str, bool, str]:
    """A skill's or agent's digest, whether it can only be this content's, and why it is empty when it is.
    It joins names and bytes with NUL and no lengths, so a file holding NUL could stand for
    several files; and it passes over a __pycache__, so it can't stand for a folder that holds one. The
    digest is empty for what the manifest gate refuses unread: a link, which would be read through, or a
    folder over its size. Each file is read once: what is judged exact is what was hashed."""
    if folder.is_symlink():
        return "", False, "link"
    everything = list(folder.rglob("*")) if folder.is_dir() else []
    files = [p for p in everything if "__pycache__" not in p.parts]
    if not files:
        return "", False, "empty"
    if any(p.is_symlink() for p in files):
        return "", False, "link"
    if sum(p.stat().st_size for p in files if p.is_file()) > MAX_BYTES:
        return "", False, "size"
    h, exact = hashlib.sha256(), len(files) == len(everything)
    for path in sorted(p for p in files if p.is_file()):  # the order every stored approval has
        data = personal_data.read_plain(path)
        exact = exact and b"\0" not in data
        h.update(path.relative_to(folder).as_posix().encode() + b"\0" + data + b"\0")
    return h.hexdigest(), exact, ""


def is_approved(folder: Path, digest: str | None) -> bool:
    """Whether a folder, itself no link, holds what was approved under this digest, and nothing else could."""
    try:
        return bool(digest) and read_skill(folder).digest() == (digest, True)
    except (SkillError, OSError):
        return False


def image_for(name: str, digest: str) -> str:
    """Legacy per-skill image tag for approvals created before shared dependency bundles."""
    return f"aura-skill-{name.replace('_', '-')}:{digest[:12]}"


def dependency_image_for(pins: list[tuple[str, str]], hashes: dict[tuple[str, str], str]) -> str:
    """The reusable image for one exact, resolved dependency set.

    Skills are mounted read-only at run time, so their code does not belong in an image.  This tag
    is based solely on the resolved packages, allowing two approved skills with the same library
    set to share one image.  It is deliberately separate from the skill content hash: editing a
    skill without changing its dependencies does not create another package copy.  The files' hashes
    are part of it, so an image built from another file of the same version is never taken for this one.
    """
    normalized = "\n".join(f"{name}=={version} {hashes.get((name, version), '')}".rstrip() for name, version in sorted(set(pins)))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"aura-deps:{digest}"


def dockerfile(pins: list[tuple[str, str]], hashes: dict[tuple[str, str], str]) -> str:
    """A runtime image with exactly the files that were read: each package by its hash.

    Fetching and installing are two steps, because an installed package can place a command or replace a
    part of Python. Nothing is installed while the network is on, and nothing runs after the one install.
    ``--no-deps`` is safe because ``pins`` holds the complete transitive resolution from the Governor.
    """
    lines = [f"FROM {BASE_IMAGE}"]
    if pins:
        exact = " ".join(f"'{name}=={version} --hash=sha256:{hashes[name, version]}'" for name, version in sorted(set(pins)))
        lines += [(f"RUN printf '%s\\n' {exact} > /tmp/pins.txt && pip download --no-cache-dir --only-binary=:all: --no-deps "
                  "--require-hashes -d /tmp/wheels -r /tmp/pins.txt"),
                  ("RUN --network=none pip install --no-cache-dir --no-index --no-deps --require-hashes "
                  "--find-links /tmp/wheels -r /tmp/pins.txt")]
    return "\n".join(lines) + "\n"


# T3: what a Vault-reading skill is given. The runner decides it from the approved manifest and the
# call's inputs; the skill's own files are not changed. Two skills read a place their inputs don't name.
SKILL_SHELVES = {"best_practices": "Knowledge/Best_Practices"}  # its shelf (skills/best_practices/shelf.py PLACE)
SKILL_FILE_FOLDERS = {"vault_integrity": "path"}  # the plain files beside its input file, not the tree
VAULT_INPUT = "vault-relative"  # an input whose description says this names a Vault file or folder


def vault_inputs(name: str, manifest: dict[str, Any], inputs: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(files and folders, shallow folders) a Vault-reading skill's /vault holds for this call. A value is
    read as the skills read it: a leading slash dropped, and a comma-separated list as its parts too.
    Raises InputRefused when nothing names a place: a skill never gets an empty /vault without a word."""
    def given(key: str) -> str:
        value = inputs.get(key)
        return value.strip() if isinstance(value, str) else ""

    if name in SKILL_SHELVES:
        return [SKILL_SHELVES[name]], []
    if name in SKILL_FILE_FOLDERS:
        path = given(SKILL_FILE_FOLDERS[name]).lstrip("/")  # as the skill reads it
        return [], [PurePosixPath(path).parent.as_posix()] if path else []
    described = [key for key, text in manifest.get("inputs", {}).items() if VAULT_INPUT in str(text).lower()]
    if not described:
        raise InputRefused(f"{name} reads the Vault, but none of its inputs is described as '{VAULT_INPUT}', so "
                           "there is nothing to supply to it. Its manifest needs such an input.")
    entries: list[str] = []
    for key in described:
        value = given(key)
        for part in ([value, *value.split(",")] if "," in value else [value]):
            part = part.strip().lstrip("/")
            if part and part not in entries:
                entries.append(part)
    if not entries:
        raise InputRefused("The whole Vault can't be supplied. Name the file or folder the skill should read.")
    return entries, []


def read_approvals(path: Path) -> dict[str, dict[str, Any]]:
    """The approvals of skills or of agents. None yet is an empty record; one that can't be read is an error."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise SkillError(f"the approvals can't be read, so nothing was changed: {getattr(error, 'strerror', None) or 'the file is damaged'}") from error
    if not isinstance(found, dict):
        raise SkillError("the approvals can't be read, so nothing was changed: the file is damaged")
    return found


@dataclass
class Skill:
    name: str
    path: Path
    status: str  # "approved" | "changed" (edited since approval) | "unapproved" | "invalid"
    manifest: dict[str, Any] | None = None
    digest: str = ""
    enabled: bool = False  # the user's switch
    error: str | None = None
    flag: dict[str, Any] | None = None  # set by the Continuous Audit when the skill turns red

    @property
    def loaded(self) -> bool:
        """Available to Aura: approved, unchanged, switched on, and not flagged."""
        return self.status == "approved" and self.enabled and not self.flag

    def public(self) -> dict[str, Any]:
        m = self.manifest or {}
        return {"name": self.name, "status": self.status, "enabled": self.enabled, "loaded": self.loaded,
                "error": self.error, "flag": self.flag,
                "version": m.get("version", ""), "purpose": m.get("purpose", ""),
                "hol": isinstance(m.get("hol"), dict),
                "permissions": m.get("permissions", {}), "dependencies": m.get("dependencies", [])}  # fmt: skip


class SkillManager:
    def __init__(self, skills_dir: Path, data_dir: Path, sandbox: Sandbox, audit: AuditLog, vault_dir: Path | None = None):
        self.dir, self.vault_dir = skills_dir, vault_dir
        self.approvals_path = data_dir / "skills.json"
        self.sandbox = sandbox
        self.audit = audit
        self._lock = threading.RLock()  # the server and the Continuous Audit both update approvals

    # ── approvals (outside the repository) ─────────────────────────────────────────────────

    def approvals(self) -> dict[str, dict[str, Any]]:
        """What is approved. None when it can't be read: then nothing loads."""
        try:
            return self.kept_approvals()
        except SkillError:
            return {}

    def kept_approvals(self) -> dict[str, dict[str, Any]]:
        """The same, for a write or a removal, which must never take "can't be read" for "none": an approval
        would replace all the others, and an approved skill would be removed (Aura, quarantine round 4)."""
        return read_approvals(self.approvals_path)

    def _save(self, approvals: dict[str, dict[str, Any]]) -> None:
        self.approvals_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.approvals_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(approvals, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.approvals_path)  # atomic: never a half-written approvals file

    def _update(self, name: str, change: Callable[[dict[str, Any]], None], digest: str | None = None) -> bool:
        """`digest`: only while this is the approved content. `approve` holds the same lock."""
        with self._lock:
            approvals = self.approvals()
            if name not in approvals or (digest is not None and approvals[name].get("digest") != digest):
                return False
            change(approvals[name])
            self._save(approvals)
            return True

    def approve(self, name: str, digest: str, version: str, image: str,
                packages: list[tuple[str, str]] | None = None, image_id: str = "", exact: bool = False) -> None:  # fmt: skip
        """Record the user's approval of this exact content, and the exact packages in its image
        (direct and indirect), which the Continuous Audit re-checks. `image_id` binds the image by its
        immutable ID (R13); an approval without one is audited again before a container runs it. `exact`: the
        audit found that the digest can only be this content's (governor/evidence.py)."""
        with self._lock:
            approvals = self.kept_approvals()
            approvals[name] = {"digest": digest, "version": version, "image": image, "image_id": image_id,
                               "enabled": True, "exact": exact,
                               "packages": [list(p) for p in packages or []],
                               "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}  # fmt: skip
            self._save(approvals)
        self.audit.record("skill_approved", skill=name, version=version, digest=digest[:12])

    def set_enabled(self, name: str, enabled: bool, digest: str | None = None) -> bool:
        """The user's switch, or, with `digest`, a check's: that one touches only the approval it was about."""
        if enabled and (self.approvals().get(name) or {}).get("flag"):
            raise SkillError(f"'{name}' was flagged by the Continuous Audit and can't be switched on")
        if not self._update(name, lambda a: a.update(enabled=enabled), digest):
            return False
        self.audit.record("skill_enabled" if enabled else "skill_disabled", skill=name)
        return True

    def flag(self, name: str, kind: str, findings: list[dict[str, Any]], digest: str) -> bool:
        """Red at a re-check: unloaded at once (red blocks, no override) until it's cleared or removed. False, and
        nothing changes, when `digest`, the content it is about, isn't what is approved now."""
        since = datetime.now(timezone.utc).isoformat(timespec="seconds")

        def change(a: dict[str, Any]) -> None:
            old = a.get("flag") or {}
            a["flag"] = {"since": old.get("since", since), "kind": kind, "findings": findings,
                         "acknowledged": old.get("acknowledged", False) and old.get("findings") == findings}  # fmt: skip

        return self._update(name, change, digest)

    def clear_flag(self, name: str, digest: str) -> bool:
        return self._update(name, lambda a: a.pop("flag", None), digest)

    def acknowledge(self, name: str) -> bool:
        """The user chose to keep a flagged skill (disabled): stop alerting about it."""
        if not (self.approvals().get(name) or {}).get("flag"):
            return False
        return self._update(name, lambda a: a["flag"].update(acknowledged=True))

    def forget(self, name: str) -> None:
        with self._lock:
            approvals = self.approvals()
            if approvals.pop(name, None) is not None:
                self._save(approvals)

    def image_use(self, image: str, excluding: str = "") -> str:
        """Whether an approved skill other than `excluding` needs this exact dependency image: "used",
        "unused", or "unknown" when the approvals can't be read, or are missing while skills are
        installed (an iCloud-evicted file)."""
        try:
            approvals = json.loads(self.approvals_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            installed = any(p.is_dir() and not p.name.startswith((".", "_")) for p in self.dir.glob("*"))
            return "unknown" if installed else "unused"
        except (OSError, ValueError):
            return "unknown"
        if not isinstance(approvals, dict):
            return "unknown"
        used = any(skill != excluding and isinstance(approval, dict) and approval.get("image") == image
                   for skill, approval in approvals.items())
        return "used" if used else "unused"

    def image_is_referenced_elsewhere(self, image: str, excluding: str) -> bool:
        """Whether another approved skill still needs this exact dependency image. A removal fails
        closed: when the approvals can't be read, every image counts as needed."""
        return self.image_use(image, excluding) != "unused"

    def vouch(self, sources: dict[str, Path | dict[str, bytes]]) -> list[str]:
        """Mark an older approval as exact when there is proof: Aura's own source of that skill, outside the Vault,
        is exact and has the approved digest, and holds only Python files and skill.toml. Other files with that digest
        would hold a NUL byte in one of these, under its own name, and neither can be read with one: no audit ever
        passed them, so these are the files that were approved (Aura, entry round 5). It approves nothing: without
        proof the skill waits for a new audit. What can't be read or written now, as on a full drive, is tried again
        at the next start."""
        done = []
        for name, entry in self.approvals().items():
            if entry.get("exact") is True or name not in sources:
                continue
            try:
                source = sources[name]
                # A checkout where the tests were run holds compiled code, which is in no digest and never installed.
                files = source if isinstance(source, dict) else read_skill(source).files
                digest, exact = Reading(files, cache=False).digest()
                exact = exact and all(rel == "skill.toml" or rel.endswith(".py") for rel in files)
                if exact and digest == entry.get("digest") and self._update(name, lambda a: a.update(exact=True), digest):
                    done.append(name)
            except (SkillError, OSError) as error:
                log.warning("the approval of %s couldn't be vouched for: %s", name, type(error).__name__)
        if done:
            with suppress(OSError):  # the approvals say it too
                self.audit.record("skill_approvals_exact", skills=done)
        return done

    def _linked(self, folder: Path) -> bool:
        """Whether the live folder, or anything above it in the Vault, is a link: it would be somebody else's files."""
        if folder.is_symlink() or self.dir.is_symlink():
            return True
        try:
            return self.vault_dir is not None and real_folder(self.vault_dir, folder) is None
        except (SkillError, ValueError):
            return True

    # ── discovery ──────────────────────────────────────────────────────────────────────────

    def scan(self, approvals: dict[str, dict[str, Any]] | None = None) -> list[Skill]:
        """Every live skill and its standing. Each is read once, so the manifest, the digest and the standing are all
        about the same bytes, whatever is written to the folder meanwhile (security review, 2026-12-17)."""
        approvals = self.approvals() if approvals is None else approvals
        skills = []
        for folder in sorted(p for p in self.dir.glob("*") if p.is_dir() and not p.name.startswith((".", "_"))):
            approved = approvals.get(folder.name)
            if self._linked(folder):  # somebody else's files: nothing of them is read
                skills.append(Skill(folder.name, folder, "changed" if approved else "unapproved", flag=(approved or {}).get("flag")))
                continue
            try:
                read = read_skill(folder)
                manifest = manifest_of(folder.name, read.files)
            except SkillRefused:
                skills.append(Skill(folder.name, folder, "invalid", error="skills may not contain symbolic links"))
                continue
            except (SkillError, OSError, SyntaxError, ValueError) as e:
                skills.append(Skill(folder.name, folder, "invalid", error=str(e)))
                continue
            digest, exact = read.digest()
            if approved is None:
                status = "unapproved"
            elif approved.get("exact") is not True or (digest, exact) != (approved["digest"], True):
                # Edited after its approval, or approved before digests were known to be exact and never vouched
                # for: not loaded until it is audited again.
                status = "changed"
            else:
                status = "approved"
            skills.append(Skill(folder.name, folder, status, manifest, digest,
                                enabled=status == "approved" and approved.get("enabled", True),
                                flag=(approved or {}).get("flag")))  # fmt: skip
        return skills

    def loaded(self) -> list[Skill]:
        return [s for s in self.scan() if s.loaded]

    def tools(self, emit_status: Callable[[str], None] = lambda s: None,
              loaded: list[Skill] | None = None) -> list[BaseTool]:  # fmt: skip
        return [self._tool(s, emit_status) for s in (self.loaded() if loaded is None else loaded)]

    def capabilities(self, loaded: list[Skill] | None = None) -> list[Capability]:
        """The Capability Registry rows of the skills `tools()` offers, from their manifests."""
        return [skill_capability(s.name, s.manifest or {}) for s in (self.loaded() if loaded is None else loaded)]

    # ── running inside the sandbox ─────────────────────────────────────────────────────────

    def _tool(self, skill: Skill, emit_status: Callable[[str], None]) -> BaseTool:
        m = skill.manifest or {}
        filled = m.get("host_inputs") or {}  # Aura fills these: the model is never asked for them
        fields = {k: (str, Field(description=v)) for k, v in m["inputs"].items() if k not in filled}
        Args = create_model(f"{skill.name}_args", **fields)  # noqa: N806
        image = self.approvals()[skill.name]["image"]

        def call(**kwargs: Any) -> str:
            try:
                result = self._run_in_sandbox(skill, image, kwargs)
            except SkillFlagged:
                return f"The {skill.name} skill was disabled by the Continuous Audit (a new security problem). It didn't run."
            except SkillChanged:
                return f"The {skill.name} skill's files changed after the user approved them, so it didn't run. The user can audit the change in the Workshop."
            except SandboxUnavailable as e:
                return f"Couldn't run the skill: {e}"  # a failure to a step's check (path_checks.NOT_OK)
            return format_result(result, self.sandbox.timeout)

        return StructuredTool.from_function(
            func=call, name=f"skill_{skill.name}", args_schema=Args,
            description=f"{m['purpose']} (an installed skill; runs in the sandbox)",
        )  # fmt: skip

    def _run_call(self, inputs: Mapping[str, Any], host: Collection[str], **how: Any):
        """The one way a skill's call is handed to the sandbox: the real call for the container, and with it what
        the audit keeps of it, each input's name and length (recorded_call). Every path that runs a skill comes
        through here, so none can record an input's value by leaving that out (packet 16)."""
        return self.sandbox.run(CALL.format(args=json.dumps(inputs)), logged=recorded_call(inputs, host), **how)

    def _run_in_sandbox(self, skill: Skill, image: str, inputs: dict[str, Any]):
        """Every skill run goes through here. A skill flagged since it loaded never runs."""
        if (self.approvals().get(skill.name) or {}).get("flag"):
            raise SkillFlagged(f"{skill.name} was disabled by the Continuous Audit")
        # What was approved, read once, and nothing else: the live folder is in the Vault, where anything may write,
        # and this skill was looked at when the turn began (found beside Aura's F6, 2026-12-17). The approval is read
        # now too, so it is never compared with a digest that itself came from the Vault, and after the files, so a
        # flag that arrived meanwhile counts.
        if self._linked(skill.path):
            raise SkillChanged(f"{skill.name} is reached through a link")
        try:
            read = read_skill(skill.path)
        except (SkillError, OSError) as error:
            raise SkillChanged(f"{skill.name} changed and can't be read") from error
        approval = self.approvals().get(skill.name) or {}
        if approval.get("flag"):
            raise SkillFlagged(f"{skill.name} was disabled by the Continuous Audit")
        if approval.get("exact") is not True or approval.get("digest") != skill.digest or read.digest() != (approval["digest"], True):
            raise SkillChanged(f"{skill.name} changed after its approval")
        manifest = manifest_of(skill.name, read.files)  # what it may do is what these files say: they were approved
        host = manifest.get("host_inputs") or {}
        if host:  # from the approved manifest: whatever was sent for a filled input is replaced, "" if nothing vouched
            given = HOST_FILL.get() or {}
            inputs = {**{k: v for k, v in inputs.items() if k not in host},
                      **{name: str(given.get(source, "")) for name, source in host.items()}}
        holds = getattr(self.sandbox, "holds", None)
        if holds:
            policy = holds.snapshot()
            if any(policy.blocks(skill.path / rel, data) for rel, data in read.files.items()):
                raise SandboxUnavailable("This material is unavailable.")
        try:
            with tempfile.TemporaryDirectory(prefix="aura-skill-run-") as private:
                copy = Path(private) / skill.name
                read.write(copy)
                if manifest["permissions"]["vault"] != "read":
                    result = self._run_call(inputs, host, image=image, mounts=((copy, "/skill"),))
                else:  # T3: only its declared inputs, as copies; Neo: no personal files
                    files, shallow = vault_inputs(skill.name, manifest, inputs)
                    named = private_places.named(inputs)  # brain marked the chat
                    with vault_mount(self.sandbox, files, private=named, missing_ok=True, shallow=shallow) as staged:
                        result = self._run_call(inputs, host, image=image, staged=True,
                                                mounts=((copy, "/skill"), (staged.folder, "/vault")),
                                                **({"private": True} if named else {}))
                        if staged.left_out:  # never a partial input without a word (stderr: stdout is the answer)
                            result = replace(result, stderr=result.stderr + (
                                f"\n[{staged.left_out} item(s) in the named folders couldn't be supplied and were left out]"))
        except InputRefused as refused:
            raise SandboxUnavailable(str(refused)) from refused
        except OSError as error:  # a full drive
            raise SandboxUnavailable(f"its files couldn't be made ready: {error.strerror or type(error).__name__}") from error
        self.audit.record("skill_run", skill=skill.name, exit_code=result.exit_code)
        return result

    def run_json(self, name: str, inputs: dict[str, str]) -> dict[str, Any]:
        """Run one loaded skill with its string inputs and return its JSON answer (W8b: the server's
        own advisory runs at Review and Ship). Raises SkillError when the skill isn't loaded, can't
        run, or doesn't answer with a JSON object."""
        skill = next((s for s in self.loaded() if s.name == name), None)
        if skill is None:
            raise SkillNotInstalled(f"{name} isn't installed")
        approved = self.approvals().get(name) or {}
        wanted = set((skill.manifest or {}).get("inputs", {}))
        try:
            result = self._run_in_sandbox(skill, approved["image"], {k: v for k, v in inputs.items() if k in wanted})
        except SandboxUnavailable as e:
            raise SkillError(f"the sandbox isn't available: {e}") from e
        if result.timed_out or result.exit_code != 0:
            raise SkillError(f"{name} failed (exit code {result.exit_code})")
        try:
            answer = json.loads(result.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError) as e:
            raise SkillError(f"{name} didn't answer with JSON") from e
        if not isinstance(answer, dict):
            raise SkillError(f"{name} didn't answer with a JSON object")
        return answer

    # ── a run for an agent container (R13, skills-in-containers-design.md) ─────────────────────

    def run_checked(self, name: str, inputs: dict[str, Any], *, allowed: set[str], workspace: Path | None = None,
                    actor: str = "", ticket: str = "", container: str = "aura", claimed: str = "") -> CheckedRun:
        """Run one skill for an agent container, from a private copy of its exact approved bytes, on its
        approved image ID, never building or pulling. `allowed` is the role's skills, and actor, ticket
        and container are the server's own (never a request's). `actor` is the container's own agent;
        `claimed` is the member of a shared container the call named, which that container could have
        forged (Aura's ruling Z1, 2026-12-24). Raises SkillRefused, audited as `skill_run_refused`,
        before anything runs; SandboxUnavailable when Docker is down."""
        try:
            return self._run_checked(name, inputs, allowed, workspace, actor, ticket, container, claimed)
        except SkillRefused as refused:
            self.audit.record("skill_run_refused", skill=name[:80], reason=refused.reason, actor=actor,
                              claimed=claimed, ticket=ticket, container=container)
            raise

    def _run_checked(self, name: str, inputs: dict[str, Any], allowed: set[str], workspace: Path | None,
                     actor: str, ticket: str, container: str, claimed: str = "") -> CheckedRun:
        if name not in allowed:
            raise SkillRefused("role", f"{name} isn't one of this role's skills")
        skill = next((s for s in self.scan() if s.name == name), None)
        if skill is None:
            raise SkillRefused("unknown", f"{name} isn't installed")
        if self._linked(skill.path):
            raise SkillRefused("symlink", f"{name} is reached through a link; the skill didn't run")
        if skill.status != "approved":
            reason = {"changed": "changed", "invalid": "invalid"}.get(skill.status, "unapproved")
            raise SkillRefused(reason, f"{name} isn't the approved version (it is {skill.status})")
        approval = self.approvals().get(name) or {}
        if approval.get("flag"):
            raise SkillRefused("flagged", f"{name} was disabled by the Continuous Audit")
        if not approval.get("enabled", True):
            raise SkillRefused("disabled", f"{name} is switched off")
        image_id = str(approval.get("image_id") or "")
        if not image_id:
            raise SkillRefused("no_image_id", f"{name}'s approval doesn't name its image ID; audit it again in the Workshop")
        manifest = skill.manifest or {}
        # Aura's ruling Z2 (2026-12-24): what an agent's container may start is only ever offline and
        # read-only. load_manifest refuses anything else today; this is the same rule at the run.
        asked = manifest.get("permissions", {})
        if asked.get("network", False) is not False or asked.get("vault", "none") not in ("none", "read"):
            raise SkillRefused("permissions", f"{name} asks for more than an offline, read-only run")
        # A host-filled input is never the caller's to set. No conversation's middleware stands around this
        # path (an agent's container), so nothing vouches for a page: each one is empty, and the skill asks.
        host = manifest.get("host_inputs") or {}
        wanted = {key: value for key, value in inputs.items() if key in manifest.get("inputs", {}) and key not in host}
        wanted.update(dict.fromkeys(host, ""))
        reads = asked.get("vault") == "read"
        if reads and workspace is None:
            raise SkillRefused("workspace", f"{name} reads files, and this run has no workspace")
        holds = getattr(self.sandbox, "holds", None)
        if holds and holds.snapshot().restricted:
            raise SkillRefused("unavailable", "This material is unavailable.")
        with tempfile.TemporaryDirectory(prefix="aura-skill-run-") as scratch:
            copy = Path(scratch) / "skill"
            checked_copy(skill.path, copy)
            if not is_approved(copy, approval.get("digest")):
                raise SkillRefused("changed", f"{name} changed after its approval")
            digest = str(approval["digest"])  # the copy's own, exactly: that was just checked
            found = self.sandbox.image_id(str(approval.get("image") or ""))
            if not found:
                raise SkillRefused("image_missing", "the skill's image is missing; open the Workshop")
            if found != image_id:
                raise SkillRefused("image", f"{name}'s image isn't the one approved")
            mounts: tuple[tuple[Path, str], ...] = ((copy, "/skill"),)
            if reads and workspace is not None:
                snapshot = Path(scratch) / "vault"
                left_out = personal_data.public_copy(workspace, snapshot, skip_dirs=BUILD_OUTPUT)
                if left_out:
                    self.audit.record("personal_data_refused", path=f"{len(left_out)} file(s) in /vault",
                                      reason="left out of the skill's copy", actor=actor)
                mounts = (*mounts, (snapshot, "/vault"))
            started = time.monotonic()
            result = self._run_call(wanted, host, image=image_id, mounts=mounts, pull_never=True)
        self.audit.record("skill_run", skill=name, digest=digest[:12], container=container, actor=actor,
                          claimed=claimed, ticket=ticket, exit_code=result.exit_code,
                          duration_s=round(time.monotonic() - started, 2))
        return CheckedRun(name, str(manifest.get("version", "")), digest[:12], result)

    def run_tests(self, folder: Path, image: str, digest: str) -> list[dict[str, str]]:
        """The skill's own tests, inside its own image. They run on a private copy outside the Vault, and only when
        it holds exactly `digest`, before and after: a result is never about other files (Aura, T1c round 4). The
        Vault is never mounted (T3): a skill's tests build their own disposable fixtures."""
        other = [{"name": "the skill's files", "status": "failed", "detail": "they aren't the ones that were audited"}]
        try:
            read = read_skill(folder)
            if read.digest() != (digest, True):
                return other
            manifest_of(folder.name, read.files)  # a manifest that can't be read is never tested
        except (SkillError, OSError, SyntaxError):
            return other
        holds = getattr(self.sandbox, "holds", None)
        if holds:
            policy = holds.snapshot()
            if any(policy.blocks(folder / rel, data) for rel, data in read.files.items()):
                return other
        with tempfile.TemporaryDirectory(prefix="aura-skill-tests-") as private:  # only the user can open it
            copy = Path(private) / folder.name
            read.write(copy)
            result = self.sandbox.run(TESTS, image=image, mounts=((copy, "/skill"),))
            return read_test_results(result) if is_approved(copy, digest) else other
