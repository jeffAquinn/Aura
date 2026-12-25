"""The one audit of a module the user asked for (Aura/docs/specs/module-allowlist-design.md, M4).

It answers two questions for the user's decision: where does this module come from, and what is in it. A
package's ready-built file is fetched from the index, matched to the hash the index names, and read in
memory. It is never unpacked to disk, installed or imported here. The hash goes on the list with the
approval, and the sandbox installs only the file that has it, so what was read is what runs.
"""

from __future__ import annotations

import hashlib
import io
import re
import sys
import sysconfig
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import httpx

from aura.governor import Finding, provenance
from aura.governor.modules import REFUSED
from aura.governor.provenance import check_package, normalize
from aura.governor.quarantine import hidden
from aura.governor.scan import scan_source
from aura.personal_data import read_plain

FILES_HOST = "files.pythonhosted.org"
MAX_FILE = 60_000_000
MAX_UNPACKED = 300_000_000
MAX_ENTRIES = 20_000
SHOWN = 5  # places named for each kind of use; the count covers the rest
COMPILED = (".so", ".pyd", ".dylib", ".dll", ".a", ".o", ".pyc", ".exe")
MAGIC = (b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
ROUTINE = r"by another route|hides wh"  # disguises in a skill, and ordinary in a published library
HOOKS = ("sitecustomize", "usercustomize")  # Python runs these, and every .pth file, when it starts
REACHES = r"uses the network|runs other programs|runs system commands|starts other processes|calls native code"
NEEDED = re.compile(r"(?:python|pip|sh|bash|env)[\d.]*")  # commands the sandbox itself runs


@dataclass
class Result:
    name: str
    version: str = ""
    findings: list[Finding] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)  # the names a skill imports it by
    licence: str = ""
    sha256: str = ""
    file: str = ""  # the ready-built file that was read
    url: str = ""  # where the index serves it
    metadata: str = ""  # what that file says about itself, when it says it once
    places: list[str] = field(default_factory=list)  # where its files land in the packages folder
    commands: list[str] = field(default_factory=list)  # the commands it adds
    pytest_plugin: bool = False  # it names itself to pytest, which would load it in every run


def audit_standard(name: str) -> Result:
    """A module that is part of Python itself: the same reading, of the copy on this Mac."""
    result = Result(name, licence="PSF-2.0", imports=[name])
    if name in REFUSED | {"posix", "nt"}:
        result.findings.append(Finding("modules", "red", f"can't be requested: it reaches the network, other programs or hidden code ({name})"))
        return result
    result.findings.append(Finding("modules", "pass", f"{name} is one of Python's own modules, under Python's own licence"))
    library = Path(sysconfig.get_path("stdlib"))
    folder = library / name
    files = sorted(p for p in folder.rglob("*.py") if "__pycache__" not in p.parts) if folder.is_dir() else [library / f"{name}.py"]
    read = {p.relative_to(library).as_posix(): read_plain(p) for p in files if p.is_file()}
    if not read:
        result.findings.append(Finding("modules", "info", "it is built into Python in compiled form, so there is no file to read"))
    found = _read_files(read)
    reaches = [f for f in found if re.search(REACHES, f.message)]
    if reaches:
        result.findings.append(Finding("modules", "red", f"can't be requested: it reaches the network, other programs or hidden code ({name})",
                                       "; ".join(f"{f.message} ({f.detail})" for f in reaches)[:400]))
    result.findings += found
    return result


def audit_package(name: str, version: str, client: httpx.Client | None = None,
                  choose: Callable[[list[dict[str, Any]]], dict[str, Any] | None] | None = None,
                  known: dict[str, Result] | None = None) -> Result:
    """Where a package comes from, its licence, and what its ready-built file holds. `choose` picks the
    file (`for_sandbox` unless told otherwise). `known` keeps what a file held, by its hash, so an
    unchanged file isn't read twice; what the index says about the package is asked every time."""
    http = client or httpx.Client(timeout=60)
    report = check_package(name, version, client=http)
    result = Result(normalize(name), version, list(report.findings), licence=report.licence)

    def red(message: str, detail: str = "") -> Result:
        result.findings.append(Finding("modules", "red", message, detail))
        return result

    if any(f.severity == "red" for f in result.findings):
        return result  # nothing of it is fetched
    listed = http.get(f"https://pypi.org/pypi/{normalize(name)}/json")
    listed.raise_for_status()
    chosen = (choose or for_sandbox)((listed.json().get("releases") or {}).get(version) or [])
    if chosen is None:
        return red("has no ready-built file that the sandbox can install")
    address, sha256 = str(chosen.get("url") or ""), str((chosen.get("digests") or {}).get("sha256") or "")
    parts = urlsplit(address)
    if (parts.scheme, parts.netloc) != ("https", FILES_HOST) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        return red("its file isn't served by the package index itself", address[:200])
    if known is not None and (seen := known.get(sha256)) is not None and (seen.name, seen.version) == (result.name, version):
        return replace(seen, findings=result.findings + seen.findings, licence=result.licence)
    data = _fetch(http, address)
    if data is None:
        return red("its file is too large to be read", str(chosen["filename"]))
    if hashlib.sha256(data).hexdigest() != sha256:
        return red("the file that came isn't the one the index names", str(chosen["filename"]))
    try:
        files = _unpacked(data)
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError, ValueError) as error:
        return red("its file can't be read", type(error).__name__)
    if files is None:
        return red("its file is too large to be read", str(chosen["filename"]))
    strays = [n for n in files if not _installed(n)]
    if strays:
        return red("places files outside the packages folder, where they can replace a part of Python", ", ".join(strays[:SHOWN]))
    hooks = [n for n in files if n.lower().endswith(".pth") or _installed(n)[0].split(".")[0] in HOOKS]
    if hooks:
        return red("has a start-up hook, which runs by itself whenever Python starts", ", ".join(hooks[:SHOWN]))
    odd = [n for n in files if (top := _installed(n)[0]).lower().endswith((".egg-info", ".dist-info")) and not top.endswith(".dist-info")]
    if odd:
        return red("describes itself in a folder that Python reads and this check doesn't", ", ".join(odd[:SHOWN]))
    commands = [m[1] for n, data in files.items() if n.endswith(".dist-info/entry_points.txt")
                for m in re.finditer(r"(?m)^\s*([^\s=\[#;]+)\s*=", data.decode("utf-8", errors="replace"))]
    if taken := [c for c in commands if NEEDED.fullmatch(c.lower()) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", c)]:
        return red("adds a command that could replace one the sandbox runs", ", ".join(taken[:SHOWN]))
    result.imports = _import_names(files)
    if not result.imports:
        return red("holds nothing that can be imported")
    about = [n for n in files if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
    result.metadata = files[about[0]].decode("utf-8", errors="replace") if len(about) == 1 else ""
    result.sha256, result.file, result.url = sha256, str(chosen["filename"]), address
    result.places = ["/".join(_installed(n)) for n in files]
    result.commands = _scripts(files)
    # By its name alone: Python's reader of these files is looser than any rule written here (security review, 2026-12-18).
    result.pytest_plugin = any(b"pytest11" in data for n, data in files.items() if _installed(n)[-1].lower() == "entry_points.txt")
    result.findings.append(Finding("modules", "info", f"a skill imports it as {', '.join(result.imports)}", str(chosen["filename"])))
    result.findings += _read_files(files)
    if known is not None:
        known[sha256] = replace(result, findings=result.findings[len(report.findings):])
    return result


def _scripts(files: dict[str, bytes]) -> list[str]:
    """The commands an installer would add: the entries of two sections only, not a plugin's, and only of the
    package's own description, not of one carried in its folders."""
    found, section = [], ""
    for name, data in files.items():
        for line in data.decode("utf-8", errors="replace").splitlines() if re.fullmatch(r"[^/]+\.dist-info/entry_points\.txt", name) else ():
            line = line.strip()
            if line.startswith("["):
                section = line.strip("[] \t")
            elif section in ("console_scripts", "gui_scripts") and "=" in line and line[0] not in "#;":
                found.append(line.split("=")[0].strip())
    return found


def for_sandbox(files: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The ready-built file the sandbox can use (Linux on this machine's architecture, Python 3.12). One
    without compiled code comes first, because it can be read in full."""
    plain, built = [], []
    for entry in files:
        tags = str(entry.get("filename") or "").removesuffix(".whl").split("-")[-3:]
        if entry.get("packagetype") != "bdist_wheel" or entry.get("yanked") or len(tags) != 3:
            continue
        python, abi, platform = tags
        if (abi, platform) == ("none", "any") and {"py3", "py312", "cp312"} & set(python.split(".")):
            plain.append(entry)
        elif provenance.for_machine(platform) and (
                "cp312" in abi.split(".") or ("abi3" in abi and _until_312(python)) or (abi == "none" and "py3" in python.split("."))):
            built.append(entry)
    return next(iter(plain + built), None)


def _until_312(python: str) -> bool:
    return any(int(m[1]) <= 12 for m in re.finditer(r"cp3(\d+)", python))


def contents(data: bytes) -> tuple[set[str], set[str]]:
    """Where the files of an archive that passed the audit land in the packages folder, and its commands."""
    files = _unpacked(data) or {}
    return {"/".join(_installed(name)) for name in files}, set(_scripts(files))


def fetch_file(address: str) -> bytes:
    """A package's file from the index's own file host, for an install whose hash is already known (N4)."""
    parts = urlsplit(address)
    if (parts.scheme, parts.netloc) != ("https", FILES_HOST):
        raise ValueError("not the package index's file host")
    with httpx.Client(timeout=60) as http:
        data = _fetch(http, address)
    if data is None:
        raise ValueError("the file is too large")
    return data


def _fetch(http: httpx.Client, address: str) -> bytes | None:
    data = bytearray()
    with http.stream("GET", address, follow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise httpx.HTTPError(f"the index answered {response.status_code}")
        for piece in response.iter_bytes():
            data += piece
            if len(data) > MAX_FILE:
                return None
    return bytes(data)


def _unpacked(data: bytes) -> dict[str, bytes] | None:
    """Every file in the archive, in memory. None when there is more than may be read: the sizes an archive
    states can be false, so what comes out is counted."""
    files, total = {}, 0
    # What is read here is installed by another Python (the image's). An archive they could read differently is
    # refused: one that doesn't end in the plain record alone, or a file with a second name (reviews, 2026-12-18).
    if data[-22:-18] != b"PK\x05\x06" or data[-2:] != b"\x00\x00" or data[-42:-38] == b"PK\x06\x07":
        raise ValueError("it ends in a way that can be read differently")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if any(e.filename != e.orig_filename for e in archive.infolist()):
            raise ValueError("a file with two names")
        entries = [e for e in archive.infolist() if not e.is_dir()]
        if len(entries) > MAX_ENTRIES:
            return None
        for entry in entries:
            if entry.filename in files:
                raise ValueError("two files with one name")  # an installer could take the one that isn't read
            with archive.open(entry) as handle:
                files[entry.filename] = handle.read(MAX_UNPACKED - total + 1)
            total += len(files[entry.filename])
            if total > MAX_UNPACKED:
                return None
    return files


def _installed(name: str) -> tuple[str, ...]:
    """Where a file lands in the packages folder, or nothing when it would land anywhere else."""
    parts = PurePosixPath(name).parts
    if name.startswith("/") or "\\" in name or ".." in parts:
        return ()
    if parts[0].endswith(".data"):
        return parts[2:] if len(parts) > 2 and parts[1] in ("purelib", "platlib") else ()
    return parts


def _import_names(files: dict[str, bytes]) -> list[str]:
    names = set()
    for name in files:
        parts = _installed(name)
        if parts[0].endswith(".dist-info") or not parts[-1].endswith((".py", ".so")):
            continue
        names.add(parts[0] if len(parts) > 1 else parts[0].split(".")[0])
    return sorted(n for n in names if n.isidentifier() and n not in sys.stdlib_module_names)


def _read_files(files: dict[str, bytes]) -> list[Finding]:
    """What the user has to judge, one line for each kind of use with its places. These are facts about
    published code, not proof of harm, so none of them blocks."""
    places: dict[str, list[str]] = {}
    code = routine = 0
    for name, data in sorted(files.items()):
        if name.lower().endswith(COMPILED) or data.startswith(MAGIC):
            places.setdefault("holds compiled code, which can't be read here", []).append(name)
            continue
        if not name.lower().endswith((".py", ".pyi")):
            continue
        code += 1
        text = data.decode("utf-8", errors="replace")
        for at, char in hidden(text)[:1]:
            line = text.count("\n", 0, at) + 1
            places.setdefault("has hidden characters", []).append(f"{name}:{line} ({char})")
        for flag in scan_source(data, name):
            if flag.severity != "red":
                continue  # about a skill's own limits, such as a path outside the Vault
            if re.search(ROUTINE, flag.message):
                routine += 1
            else:
                places.setdefault(f"its own code {flag.message}", []).append(flag.detail)
    found = [Finding("modules", "yellow", message if len(where) == 1 else f"{message}, in {len(where)} places",
                     ", ".join(where[:SHOWN]) + (f" and {len(where) - SHOWN} more" if len(where) > SHOWN else ""))
             for message, where in sorted(places.items())]
    if routine:
        found.append(Finding("modules", "info", f"its own code reaches Python's internals in {routine} places, as many libraries do"))
    if files:
        found.append(Finding("modules", "info", f"{code} Python files were read, and {len(files) - code} files of other kinds weren't"))
    return found
