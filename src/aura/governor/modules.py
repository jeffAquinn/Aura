"""The modules a skill may use (the user, 2026-12-17; Aura/docs/specs/module-allowlist-design.md).

Two tiers. The core list stands here, in code, so a change to it is a reviewed commit. Every other module
is requested once in the Workshop, audited and approved by the user, and then stays on the user's list
(`modules.json` in Aura's data folder). Whatever is on neither list is red, so a module nobody thought of
no longer passes because no rule knows its name.

The list says what a skill may name. What code can do is still held by the sandbox, and the static scan's
rules apply to listed modules too.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import sysconfig
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from aura.developer.computer import write_json_atomic
from aura.governor import Finding
from aura.governor.provenance import normalize
from aura.governor.scan import NETWORK, SYSTEM
from aura.personal_data import open_plain

FILE = "modules.json"
MAX_BYTES = 1_000_000
# What the live skills used on 2026-12-17, and modules that only compute or handle text.
CORE = frozenset({
    "__future__", "abc", "base64", "bisect", "calendar", "collections", "copy", "csv", "dataclasses", "datetime",
    "decimal", "difflib", "enum", "fractions", "functools", "hashlib", "heapq", "html", "itertools", "json", "math",
    "numbers", "operator", "pathlib", "random", "re", "statistics", "string", "textwrap", "time", "typing",
    "unicodedata", "uuid", "zoneinfo",
})
TESTS_ONLY = frozenset({"os", "tempfile"})  # for the skill's own test_skill.py, which no other file may import
PATHS = frozenset({"posixpath", "ntpath", "genericpath"})  # what os.path is
# 7.2.0 fixes GHSA-vxwm-8m4v-3m2w (2026-12-22); pdf_text 1.1.2 pins it. The user approved it in the
# Workshop, and its wheel's SHA-256 matches PyPI's. 7.1.1 stays for the example skill the tests use.
CORE_PACKAGES = {("pypdf", "7.1.1"): ("pypdf",), ("pypdf", "7.2.0"): ("pypdf",)}  # with the names each is imported by
CORE_HASHES = {("pypdf", "7.1.1"): "04c5680d4b4cfa04ab505b09393fc949860c34a4dad6565284d11a2f5c3ce8b1",
               ("pypdf", "7.2.0"): "5edb9b033dd55cecead9303370e6854c1a3b979669bde1c46024cde0228405b1"}
REFUSED = frozenset(NETWORK) | frozenset(SYSTEM)  # red in the static scan when imported, and never requestable
# Taken from a package, these names can only be modules; `numpy.trace` or `numpy.array` is its own function.
KNOWN = (REFUSED | {"os", "posix", "sys", "shutil", "codecs", "asyncio"}) - {"code", "trace", "profile", "requests"}
FUNCTIONS = {"array", "code", "platform", "profile", "queue", "requests", "resource", "select", "signal", "test", "token", "trace", "types"}
# Private names are red unless the skill defines them itself. These hold a module in an ordinary object, so they always are.
HOLDERS = {"_flavour", "_convert_", "__closure__", "cell_contents"}
PLAIN = {"__name__", "__qualname__", "__doc__", "__class__", "__init__", "__post_init__", "__version__", "__file__", "__len__",
         "__repr__", "__str__", "__eq__", "__hash__", "__enter__", "__exit__", "_replace", "_asdict", "_fields", "_make"}
EVALUATES = {"get_type_hints", "ForwardRef", "singledispatch", "singledispatchmethod"}  # they run text in an annotation as code


def brief() -> str:
    """The rule for whoever writes a skill, with today's core list."""
    names = ", ".join(f"`{name}`" for name in sorted(CORE - {"__future__"}))
    packages = ", ".join(f"`{name}=={version}`" for name, version in sorted(CORE_PACKAGES))
    return (f"Use only these modules: {names}; in `test_skill.py` also `os` and `tempfile`; and the package {packages}. "
            "The audit blocks any other until the user has approved it in the Workshop. If the skill can't work "
            "without one, use it, name a package in skill.toml with its exact version, and say why in your summary. "
            "The user then gets its card. Use a module only with a dot (`json.loads`): never pass one to a function, "
            "assign it, give a variable a module's name, or use its private parts (names that start with _).")


class ModuleListError(RuntimeError):
    pass


@dataclass(frozen=True)
class Allowed:
    """The core list with the user's own additions."""

    standard: frozenset[str] = frozenset()
    packages: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)
    hashes: dict[tuple[str, str], str] = field(default_factory=dict)  # of the file that was read, for the sandbox

    def listed(self) -> dict[tuple[str, str], tuple[str, ...]]:
        return {**self.packages, **CORE_PACKAGES}

    def package(self, name: str, version: str) -> bool:
        return (normalize(name), version) in self.listed()

    def standard_module(self, module: str, test: bool = False) -> bool:
        return module in CORE or module in self.standard or (test and module in TESTS_ONLY | PATHS)

    def every_hash(self) -> dict[tuple[str, str], str]:
        return {**self.hashes, **CORE_HASHES}


class ModuleList:
    """The user's list. It is written only after the user approved a module's card."""

    _lock = threading.Lock()

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict[str, Any]:
        """None yet is an empty list. One that can't be read is an error, so it is never replaced by a new one."""
        try:
            with open_plain(self.path) as handle:
                raw = handle.read(MAX_BYTES + 1)
            found = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
        except FileNotFoundError:
            return {"standard": {}, "packages": {}}
        except (OSError, ValueError, RecursionError) as error:
            raise ModuleListError("the list of approved modules can't be read, so nothing was changed") from error
        if not self._sound(found):
            raise ModuleListError("the list of approved modules can't be read, so nothing was changed: the file is damaged")
        return found

    @staticmethod
    def _sound(found: Any) -> bool:
        """Every entry holds its whole approval, as add_standard and add_package write it (Aura, 2026-12-18): one
        that doesn't was never approved here, so the list counts for nothing and isn't written to."""
        if not isinstance(found, dict) or not all(isinstance(found.get(part), dict) for part in ("standard", "packages")):
            return False
        return all(name in sys.stdlib_module_names - REFUSED and isinstance(entry, dict) and _approved(entry)
                   for name, entry in found["standard"].items()) and all(
            name and name == normalize(name) and isinstance(versions, dict) and versions and all(
                version and isinstance(entry, dict) and _approved(entry) and isinstance(entry.get("licence"), str) and entry["licence"]
                and isinstance(entry.get("imports"), list) and entry["imports"]
                and all(isinstance(n, str) and n.isidentifier() and n not in sys.stdlib_module_names for n in entry["imports"])
                and re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256"))) for version, entry in versions.items())
            for name, versions in found["packages"].items())

    def allowed(self) -> Allowed:
        found = self._read()
        listed = {(name, version): entry for name, versions in found["packages"].items() for version, entry in versions.items()}
        return Allowed(frozenset(found["standard"]), {pin: tuple(entry["imports"]) for pin, entry in listed.items()},
                       {pin: entry["sha256"] for pin, entry in listed.items()})

    def _write(self, found: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.path, found, 0o600)

    def add_standard(self, name: str) -> None:
        with self._lock:
            found = self._read()
            found["standard"][name] = {"approved_at": _now()}
            self._write(found)

    def add_package(self, name: str, version: str, imports: Iterable[str], licence: str, sha256: str) -> None:
        with self._lock:
            found = self._read()
            found["packages"].setdefault(normalize(name), {})[version] = {
                "imports": sorted(imports), "licence": licence, "sha256": sha256, "approved_at": _now()}
            self._write(found)


def _approved(entry: dict[str, Any]) -> bool:
    """Whether the entry says when the user approved it."""
    try:
        return datetime.fromisoformat(entry["approved_at"]).tzinfo is not None
    except (KeyError, TypeError, ValueError):
        return False


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def check_imports(folder: Path, allowed: Allowed, dependencies: Iterable[str]) -> list[Finding]:
    """Every module the skill's files name must be its own, on the core list, or on the user's. A package also
    has to be in the skill's own `dependencies`: the sandbox image holds some that nobody approved."""
    files = [p for p in sorted(folder.rglob("*")) if p.suffix.lower() == ".py" and "__pycache__" not in p.parts]
    reader = _Reader(folder, allowed, {tuple(d.split("==", 1)) for d in dependencies})
    findings = [finding for path in files for finding in reader.read(path)]
    return findings or [Finding("modules", "pass", "every module it uses is on the approved list")]


class _Reader:
    """Which modules a skill's files reach.

    A module may only be used with a dot (or a getattr that names what it takes), and what a dot reaches is looked
    up in the source of the module it is taken from. Handing a module to anything else is refused. So nothing
    has to be followed through the code, where each reviewer found one more way to hide it (2026-12-17)."""

    def __init__(self, folder: Path, allowed: Allowed, pins: set[tuple[str, ...]]):
        self.folder, self.allowed = folder, allowed
        # Only what Python would take first from the skill's folder: `numpy/x.py` or `numpy.PY` is a decoy for the
        # image's own numpy. A file named like a standard module hides nothing either.
        self.own = ({p.name[:-3] for p in folder.glob("*.py")} | {p.parent.name for p in folder.glob("*/__init__.py")}) - sys.stdlib_module_names
        self.own = {name for name in self.own if _file(folder, name)}
        self.packages = {name for pin, names in allowed.listed().items() for name in names if pin in {(normalize(n), v) for n, v in pins}} - self.own
        self.unpinned = {name for names in allowed.listed().values() for name in names} - self.packages - self.own

        self.defined = {name for path in folder.rglob("*") if path.suffix.lower() == ".py" for name in _defined(_parsed(path))}

    def read(self, path: Path) -> list[Finding]:
        tree = _parsed(path)
        if tree is None:
            return []  # red in the static scan: it can't be read as Python
        rel = path.relative_to(self.folder.parent).as_posix()
        test = path == self.folder / "test_skill.py"
        package = ".".join(path.relative_to(self.folder).parent.parts)
        names = _bound(tree, package, self._reach)
        parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        findings: list[Finding] = []

        def red(message: str, node: ast.AST, module: str = "") -> None:
            wanted = module in sys.stdlib_module_names and not module.startswith("_") and module not in REFUSED
            found = Finding("modules", "red", message, f"{rel}:{getattr(node, 'lineno', '?')}", module if wanted else "")
            if found not in findings:
                findings.append(found)

        def judge(module: str, node: ast.AST, direct: bool = False) -> None:
            if self._may(module, test) or (direct and module.lstrip("_") in REFUSED):  # red in the static scan
                return
            if module in self.unpinned:
                red(f"uses a package that skill.toml doesn't name in its approved version ({module})", node)
            else:
                red(f"uses a module that isn't on the approved list ({module})", node, module)

        def modules_of(node: ast.AST) -> set[str]:
            if isinstance(node, ast.Name):
                found = names.get(node.id, set())
            elif (taken := _taken(node)) is not None:
                found = {r for module in modules_of(taken[0]) for r in self._reach(module, taken[1])}
            else:
                return set()
            return {module for module in found if self._may(module.split(".")[0], test)}  # any other is red where it is taken

        def private(name: str, node: ast.AST, foreign: bool = False) -> None:
            """`foreign`: taken from a module that isn't the skill's, where its own name of that spelling is no leave."""
            if name in HOLDERS or (name.startswith("_") and name not in PLAIN and (foreign or name not in self.defined)):
                red(f"reaches a private part that isn't the skill's own ({name})", node)
            elif name in EVALUATES:
                red(f"runs the text of an annotation as code ({name})", node)

        for name in {"getattr", "hasattr"} & _names_given(tree):
            red(f"gives {name} a meaning of its own, so nobody can see what it takes", tree.body[0])
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                taken_names = [part for a in node.names for part in a.name.split(".")]
                if isinstance(node, ast.ImportFrom):
                    taken_names += (node.module or "").split(".")
                if not test and "test_skill" in taken_names:
                    red("uses its own tests, which may do what a skill may not (test_skill)", node)
                for a in node.names:
                    path = a.name if isinstance(node, ast.Import) else f"{'' if node.level else node.module}.{a.name}"
                    root = path.split(".")[0]  # "" for the skill's own, by a relative import
                    foreign = root not in self.own | {"", "test_skill"}
                    for part in path.split(".") if not getattr(node, "level", 0) else [*(node.module or "").split("."), a.name]:
                        known = part.lstrip("_") in sys.stdlib_module_names and root not in self.packages  # judged as that module
                        if part != "__future__" and (foreign or part not in self.own) and not known:
                            private(part, node, foreign)
                if isinstance(node, ast.Import):
                    for a in node.names:
                        judge(a.name.split(".")[0], node, direct=True)
                else:
                    source = _source(node, package)
                    if not node.level:
                        judge(source.split(".")[0], node, direct=True)
                    for a in node.names:
                        if a.name == "*":
                            red(f"hides which names it takes from a module ({source}.*)", node)
                        elif self._may(source.split(".")[0], test) or node.level:
                            for module in self._reach(source, a.name):
                                judge(module.split(".")[0], node)
                if _in_a_class(node, parents):
                    red("hands a module on, so nobody can see what is taken from it (an import inside a class)", node)
                continue
            if (taken := _taken(node)) is not None:
                held = modules_of(taken[0])
                private(taken[1], node, any(module.split(".")[0] not in self.own for module in held))
                for module in held:
                    for reached in self._reach(module, taken[1]):
                        judge(reached.split(".")[0], node)
            elif isinstance(node, ast.MatchClass):
                for name in node.kwd_attrs:
                    private(name, node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and HOLDERS & set(node.value.split(".")):
                red(f"reaches a private part that isn't the skill's own ({node.value[:40]})", node)
            held = {m for m in modules_of(node) if self._is_module(m)} if isinstance(node, (ast.Name, ast.Attribute, ast.Call)) else set()
            if held and isinstance(getattr(node, "ctx", ast.Load()), ast.Load) and not _used_plainly(node, parents.get(id(node))):
                red(f"hands a module on, so nobody can see what is taken from it ({min(held)})", node)
        return findings

    def _may(self, module: str, test: bool) -> bool:
        return module in self.own or module in self.packages or self.allowed.standard_module(module, test)

    def _is_module(self, path: str) -> bool:
        """A package's own parts may be functions: what is in it was read once, at its request."""
        return path.split(".")[0] not in self.packages or "." not in path

    def _reach(self, path: str, name: str) -> set[str]:
        """The modules that `name` may be when it is taken from the module at `path`."""
        root = path.split(".")[0] if path else ""
        if root in self.packages:
            if name in KNOWN or (name in sys.stdlib_module_names and name not in FUNCTIONS and not self.allowed.standard_module(name)):
                return {name}
            return {f"{path}.{name}"} | ({name} if name in sys.stdlib_module_names - FUNCTIONS else set())
        where = self.folder if not path or root in self.own else LIBRARY if root in sys.stdlib_module_names else None
        if where is None:
            return set()
        inside = f"{path}.{name}" if path else name
        file = _file(where, path) if path else None
        found = {inside} if _file(where, inside) else set()
        return found | _bindings(file, path if file is not None and file.name == "__init__.py" else path.rpartition(".")[0],
                                 self._reach if where is self.folder else _standard).get(name, set()) if file else found


LIBRARY = Path(sysconfig.get_path("stdlib"))


def _file(root: Path, path: str) -> Path | None:
    place = root.joinpath(*path.split("."))
    return next((p for p in (place / "__init__.py", place.with_name(f"{place.name}.py")) if p.name in _entries(p.parent)), None)


def _entries(folder: Path) -> list[str]:
    """Names as they are written: the Mac's disk finds `__INIT__.py` for `__init__.py`, and Linux doesn't."""
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _parsed(path: Path) -> ast.Module | None:
    try:
        with open_plain(path) as handle:
            return ast.parse(handle.read())
    except (SyntaxError, ValueError, OSError, RecursionError):
        return None


def _source(node: ast.ImportFrom, package: str) -> str:
    parts = package.split(".") if package else []
    base = parts[: len(parts) - node.level + 1] if node.level else []
    return ".".join([*base, *([node.module] if node.module else [])])


def _bound(tree: ast.Module, package: str, reach: Callable[[str, str], set[str]]) -> dict[str, set[str]]:
    """Each name a file's imports give to a module, with the modules it may be."""
    names: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                names.setdefault(a.asname or a.name.split(".")[0], set()).add(a.name if a.asname else a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name != "*" and (found := reach(_source(node, package), a.name)):
                    names.setdefault(a.asname or a.name, set()).update(found)
    return names


def _bindings(file: Path, package: str, reach: Callable[[str, str], set[str]]) -> dict[str, set[str]]:
    tree = _parsed(file)
    return _bound(tree, package, reach) if tree else {}


@lru_cache(maxsize=1024)
def _library_names(path: str) -> dict[str, set[str]]:
    file = _file(LIBRARY, path)
    return _bindings(file, path if file.name == "__init__.py" else path.rpartition(".")[0], _submodule) if file else {}


def _submodule(path: str, name: str) -> set[str]:
    inside = f"{path}.{name}" if path else name
    return {inside} if _file(LIBRARY, inside) else set()


def _standard(path: str, name: str) -> set[str]:
    return _submodule(path, name) | _library_names(path).get(name, set())


def _taken(node: ast.AST) -> tuple[ast.expr, str] | None:
    """What an expression takes a name from, and the name: `json.loads`, or `getattr(json, "loads")`."""
    if isinstance(node, ast.Attribute):
        return node.value, node.attr
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and len(node.args) > 1
            and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
        return node.args[0], node.args[1].value
    return None


def _used_plainly(node: ast.AST, parent: ast.AST | None) -> bool:
    """Whether a module only has something taken from it here, or is only compared (`if json is None`)."""
    if isinstance(parent, ast.Attribute):
        return True
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id in ("getattr", "hasattr"):
        return parent.args[:1] == [node] and (parent.func.id == "hasattr" or _taken(parent) is not None)
    if isinstance(parent, ast.Compare):  # `in` and `==` hand it to the other side's own methods
        return all(isinstance(op, (ast.Is, ast.IsNot)) for op in parent.ops)
    return isinstance(parent, ast.Expr) or (isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not))


def _names_given(tree: ast.Module | None) -> set[str]:
    """Every name a file gives a meaning to."""
    found = set()
    for node in ast.walk(tree) if tree else ():
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            found.add(node.id)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif isinstance(node, ast.alias):
            found.add(node.asname or node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar, ast.ExceptHandler)) and node.name:
            found.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            found.add(node.rest)
    return found


def _defined(tree: ast.Module | None) -> set[str]:
    """The same with the attributes it sets, and without its imports: what is the skill's own."""
    imported = {a.asname or a.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)) for a in node.names} if tree else set()
    return (_names_given(tree) - imported) | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)} if tree else set()


def _in_a_class(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    above = parents.get(id(node))
    while above is not None and not isinstance(above, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        above = parents.get(id(above))
    return isinstance(above, ast.ClassDef)


def check_tree(pins: list[tuple[str, str]], allowed: Allowed) -> list[Finding]:
    """Every package a skill pulls in, the indirect ones too, must be listed in that exact version."""
    return [Finding("modules", "red", f"needs a package that isn't on the approved list: {name} {version}", request=f"{normalize(name)}=={version}")
            for name, version in pins if not allowed.package(name, version)]
