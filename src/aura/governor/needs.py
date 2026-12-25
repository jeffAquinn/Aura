"""What a Create plan needs, checked before the plan can be approved (create-full-cycle-2026-12-09.md, N2).

A plan may name PyPI packages its work must have (`Needs:`, neo_plan.py). They are resolved for the
Python of Create's container, held to every package it already has, so a need can add a package and
never replace one. Each package that comes in, those pulled in by others too, goes through the checks
a Workshop module gets, on the exact file the container would load, and that file's own words about what
it needs are held against the whole set, as `pip check` does. A red finding, a conflict, or anything that
can't be checked refuses the plan.

Nothing is installed here and no code of a package runs: the files are read in memory.
"""

from __future__ import annotations

import functools
import hashlib
import json
import subprocess
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

import httpx
from packaging.metadata import parse_email
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import Version

from aura.developer.container import (
    COMMANDS,
    PYTHON_PACKAGES,
    PYTHON_VERSION,
    SYSTEM_PACKAGES,
    already_there,
)
from aura.governor import AuditReport, Finding, provenance
from aura.governor.module_audit import Result, audit_package
from aura.governor.provenance import normalize, resolve
from aura.governor.quarantine import FILLERS

PYTHON = ".".join(map(str, PYTHON_VERSION))
MAX_PACKAGES = 40  # each one is fetched and read whole


@functools.cache
def _tags(machine: str) -> frozenset[Tag]:
    """The file tags Create's container can load on a machine of this architecture. The same range
    as the resolver's: what it resolves for is what may be chosen. x86-64 files go back further than
    ARM ones, to manylinux1, and are still published under those names."""
    oldest, names = (5, ("manylinux2014", "manylinux2010", "manylinux1")) if machine == "x86_64" else (17, ("manylinux2014",))
    platforms = [*(f"manylinux_2_{minor}_{machine}" for minor in range(28, oldest - 1, -1)), *(f"{name}_{machine}" for name in names)]
    return frozenset({*cpython_tags(PYTHON_VERSION, platforms=platforms),
                      *compatible_tags(PYTHON_VERSION, f"cp{PYTHON.replace('.', '')}", platforms)})


# Where a package's "only on" conditions are judged: Create's container. Its machine is added where
# they are judged (`_requires`), since that is this machine's and not a constant.
RUNTIME = {"python_version": PYTHON, "python_full_version": f"{PYTHON}.2", "os_name": "posix", "sys_platform": "linux",
           "platform_system": "Linux", "platform_release": "", "platform_version": "",
           "implementation_name": "cpython", "implementation_version": f"{PYTHON}.2",
           "platform_python_implementation": "CPython", "extra": ""}


class NeedsProblem(ValueError):
    """Why a plan's needs can't be met; the message is for the user and for Trinity."""


def fingerprint(found: dict[str, Any]) -> str:
    """One hash over everything the plan card shows of the packages to add: the user's approval names it,
    so it covers each file, licence and warning exactly as they were read (N3), and the image they are added to (N4)."""
    covered = {key: found.get(key, "") for key in ("packages", "base", "platform")}
    return hashlib.sha256(json.dumps(covered, sort_keys=True).encode("ascii")).hexdigest()


# The audit's own words are about a skill in its sandbox. A need runs in the check container alone, never
# beside an engine (Aura's ruling 1 on N4, 2026-12-18).
_REACH = ("It runs only in this goal's checks, on a throwaway copy of the files, with no sign-in and no network. "
          "There it could make a check pass that should fail.")
_WHY = {"its own code": f"It shows what this package is able to do. {_REACH}",
        "holds compiled code": f"Nobody can read what compiled code does. {_REACH}"}


def _for_card(finding: Finding) -> dict[str, str]:
    """A finding as the plan card shows it. Its text can hold a package's own file names: one line, and
    nothing a screen would hide."""
    said = finding.public()
    if said["why"]:
        said["why"] = next((why for start, why in _WHY.items() if finding.message.startswith(start)), said["why"])
    said["message"] = said["message"].replace("a skill imports it as", "imported as")
    return {key: _line(text, 500) for key, text in said.items()}


def _line(text: str, most: int) -> str:
    text = "".join(c if c.isprintable() and ord(c) not in FILLERS else " " for c in text)
    return text if len(text) <= most else text[:most - 1] + "…"


def wheel_for(files: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The ready-built file Create's container can load. One without compiled code comes first, because
    it can be read in full."""
    plain, built = [], []
    for entry in files:
        if entry.get("packagetype") != "bdist_wheel" or entry.get("yanked"):
            continue
        try:
            tags = parse_wheel_filename(str(entry.get("filename") or ""))[3]
        except InvalidWheelFilename:
            continue
        if tags & _tags(provenance.MACHINE):
            (plain if all((t.abi, t.platform) == ("none", "any") for t in tags) else built).append(entry)
    return next(iter(plain + built), None)


def _resolved(needs: list[str]) -> list[tuple[str, str]]:
    return resolve([*(f"{n}=={v}" for n, v in PYTHON_PACKAGES), *needs], python=PYTHON,
                   constraints=[f"{n}=={v}" for n, v in SYSTEM_PACKAGES])


class NeedsCheck:
    """One for the server's life: it keeps what each file held, by its hash."""

    def __init__(self, resolver: Callable[[list[str]], list[tuple[str, str]]] = _resolved,
                 client: Callable[[], httpx.Client] = lambda: httpx.Client(timeout=60)):
        self.resolver, self.client = resolver, client
        self._known: dict[str, Result] = {}

    def check(self, needs: list[str], wanted: Callable[[], bool] = lambda: True) -> dict[str, Any] | None:
        """The packages to add, each with its file, hash, licence and findings, and the needs the
        container already meets. None when nobody wants the answer any more."""
        try:
            pins = self.resolver(needs)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            raise NeedsProblem(f"They can't be added to Create's container: {' '.join(str(error).split())[:400]}") from error
        base, asked = dict(SYSTEM_PACKAGES + PYTHON_PACKAGES), {need.split("==")[0] for need in needs}
        added = [(name, version) for name, version in pins if base.get(name) != version]
        if len(added) > MAX_PACKAGES:
            raise NeedsProblem(f"They pull in {len(added)} packages, more than {MAX_PACKAGES}.")
        complete = base | dict(added)
        results = []
        with self.client() as http:
            for name, version in sorted(added, key=lambda pin: (pin[0] not in asked, pin[0])):
                if not wanted():
                    return None
                try:
                    found = audit_package(name, version, client=http, choose=wheel_for, known=self._known)
                except Exception as error:
                    raise NeedsProblem(f"{name} {version} couldn't be checked ({type(error).__name__}). Ask Trinity "
                                       "for the plan again to repeat the check.") from error
                results.append(found)
        before: list[Result] = []
        for found in results:
            who = f"{found.name} {found.version}" + ("" if found.name in asked else f", which {_puller(found.name, results)} pulls in,")
            red = next((f for f in found.findings if f.severity == "red"), None)
            if red is not None:
                raise NeedsProblem(f"{who} {red.message.removeprefix(f'{found.name} {found.version} ')}" + (f" ({red.detail[:200]})" if red.detail else ""))
            if why := _misfit(found, complete) or _replaces(found, before) or _hooks(found):
                raise NeedsProblem(f"{who} {why}")
            before.append(found)
        if not wanted():
            return None
        return {"packages": [{"name": r.name, "version": r.version, "direct": r.name in asked, "file": r.file, "url": r.url, "sha256": r.sha256,
                              "licence": _line(r.licence, 80), "risk": AuditReport(r.name, findings=r.findings).risk,
                              "findings": [_for_card(f) for f in r.findings]} for r in results],
                "present": [f"{name}=={base[name]}" for name in sorted(asked) if name in base]}


def _requires(found: Result) -> list[Requirement]:
    """What its file says it needs here. Raises ValueError or KeyError when that can't be read."""
    wanted = [Requirement(line) for line in parse_email(found.metadata)[0].get("requires_dist", [])]
    here = {**RUNTIME, "platform_machine": provenance.MACHINE}
    return [r for r in wanted if r.marker is None or r.marker.evaluate(here)]


def _puller(name: str, results: list[Result]) -> str:
    """Which package asks for `name`, in its file's own words."""
    for found in results:
        try:
            if any(normalize(r.name) == name for r in _requires(found)):
                return found.name
        except (ValueError, KeyError):
            continue
    return "another package"


def _misfit(found: Result, complete: dict[str, str]) -> str:
    """Why this file doesn't fit the container, or "". The resolver goes by what the index says about a
    version; the file that would be installed can say something else."""
    about = parse_email(found.metadata)[0]
    try:
        if normalize(about.get("name", "")) != found.name or Version(about.get("version", "")) != Version(found.version):
            return "says it is another package"
        if not SpecifierSet(about.get("requires_python", "")).contains(RUNTIME["python_full_version"]):
            return f"needs another Python ({about['requires_python'][:60]}); Create's container has {PYTHON}"
        for wanted in _requires(found):
            have = complete.get(normalize(wanted.name))
            if have is None or not wanted.specifier.contains(have, prereleases=True):
                return f"needs {wanted.name}{wanted.specifier}, and Create's container would have {have or 'none'}"
    except (ValueError, KeyError):  # a version, a requirement or a marker that packaging can't read
        return "says what it is or needs in a way that can't be read"
    return ""


def _hooks(found: Result) -> str:
    """pytest loads every installed plugin by itself, so one could change what a check reports (N4)."""
    return "adds a pytest plugin, which would run by itself in every check" if found.pytest_plugin else ""


def _shown(texts: list[str]) -> str:
    """A package's own words for a refusal: short, and on one line."""
    return ", ".join(_line(text, 60) for text in texts[:3])


def _modules(places: list[str]) -> tuple[set[str], set[str]]:
    """The modules that are one file, by path without the ending, and every folder. Compared without case."""
    paths = [PurePosixPath(place.lower()) for place in places]
    return ({str(p.with_name(p.name.split(".")[0])) for p in paths if p.suffix in (".py", ".so")},
            {str(folder) for p in paths for folder in p.parents if folder.name})


def _replaces(found: Result, before: list[Result]) -> str:
    """What of another package this one would replace or hide, or "". An installer overwrites without a word."""
    placed = {place.lower() for other in before for place in other.places}
    files, folders = _modules(found.places)
    their_files, their_folders = _modules([place for other in before for place in other.places])
    hidden = files & (their_files | their_folders) | folders & their_files
    over = []
    for place in found.places:
        top = place.split("/")[0]
        foreign = top.endswith((".dist-info", ".egg-info")) and normalize(top.split("-")[0]) != found.name
        if foreign or already_there(top) or place.lower() in placed:
            over.append(place)
    if over or hidden:
        return f"places files over another package's ({_shown(over or sorted(hidden))})"
    if taken := [command for command in found.commands if command.lower() in COMMANDS]:
        return f"adds a command that Create's container already has ({_shown(taken)})"
    theirs = {command.lower() for other in before for command in other.commands}
    if taken := [command for command in found.commands if command.lower() in theirs]:
        return f"adds a command that another package adds too ({_shown(taken)})"
    return ""
