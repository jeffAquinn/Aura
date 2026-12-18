"""Static scan of skill code (AST only: the code is never imported or run on the host)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from aura.governor import Finding
from aura.personal_data import open_plain

NETWORK = {"socket", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "poplib", "imaplib",
           "nntplib", "socketserver", "telnetlib", "websocket", "websockets", "paramiko", "xmlrpc", "webbrowser"}  # fmt: skip
SYSTEM = {"subprocess": "runs other programs", "ctypes": "calls native code directly", "cffi": "calls native code directly",
          "multiprocessing": "starts other processes", "pty": "opens terminals", "runpy": "runs other code",
          "importlib": "imports code by name", "pkgutil": "imports code by name", "pickle": "rebuilds objects that can run code",
          "shelve": "rebuilds objects that can run code", "dill": "rebuilds objects that can run code",
          "marshal": "loads compiled code", "builtins": "reaches Python's built-in functions by another route",
          "code": "runs text as code", "codeop": "runs text as code",
          "timeit": "runs text as code", "cProfile": "runs text as code", "profile": "runs text as code",
          "lsprof": "runs other code", "trace": "runs other code", "pdb": "runs other code", "bdb": "runs other code",
          "doctest": "runs text as code", "posixsubprocess": "runs other programs", "zipimport": "imports code by name",
          "inspect": "reaches code and names by another route", "gc": "reaches objects by another route"}  # fmt: skip
SYSTEM_CALLS = {"system", "popen", "fork", "forkpty", "kill", "killpg", "startfile"}
SYSTEM_STARTS = ("exec", "spawn", "posix_spawn")
DYNAMIC = {"eval": "evaluates text as code", "exec": "runs text as code", "__import__": "imports by name at runtime",
           "compile": "turns text into code", "__builtins__": "reaches Python's built-in functions by another route",
           "globals": "reaches a name by another route", "locals": "reaches a name by another route",
           "breakpoint": "opens a debugger that runs other code"}  # fmt: skip
ROUTES = {"__subclasses__", "__globals__", "__builtins__", "__bases__", "__base__", "__mro__", "__code__", "__loader__",
          "__self__", "__getattribute__", "__call__", "__import__", "__spec__", "f_builtins", "f_globals", "f_locals"}
ASYNC_NETWORK = {"open_connection", "start_server", "create_connection", "open_unix_connection"}
# Modules taken from another module that happened to import them.
BORROWED = {"subprocess", "ctypes", "multiprocessing", "pty", "importlib", "pickle", "marshal", "builtins", "runpy"}
# Called on something that can't be told apart from os, these can only mean one thing.
SURE_CALLS = {"system", "popen", "fork", "forkpty", "startfile", "posix_spawn", "posix_spawnp", "execv", "execve", "execvp", "execvpe",
              "execl", "execle", "execlp", "execlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "spawnl", "spawnle", "spawnlp",
              "spawnlpe"}
# Reached through another module or object (`shutil.os`, `random._os`), these are what they are anywhere.
REACHED = BORROWED | {"os", "posix", "sys"}
FOLLOWED = REACHED | {"asyncio", "operator"}
GETTERS = {"attrgetter", "methodcaller"}
UNSURE = "takes something called system, which can be a name or a system command"  # the user sees where, and judges
ALLOWED_ROOTS = ("/vault", "/tmp", "/skill")


@dataclass(frozen=True)
class FileUse:
    """A file use the scan saw in the code: an absolute path it names (in full), or "tempfile"."""

    what: str
    where: str  # "pdf_text/skill.py:12", as on the scan's findings


def _system_call(name: str) -> bool:
    return name in SYSTEM_CALLS or name.startswith(SYSTEM_STARTS)


def _names(tree: ast.AST) -> dict[str, set[str]]:
    """Every module each name in the file may stand for: `import os as o`, `from shutil import os`, `p = o`,
    `x = shutil.os`. Kept for the whole file, so a later import under the same name never hides an earlier one."""
    names: dict[str, set[str]] = {own: {own} for own in ("os", "posix", "asyncio", "sys")}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                names.setdefault(a.asname or a.name.split(".")[0], set()).add(a.name.split(".")[0].lstrip("_"))
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name.lstrip("_") in FOLLOWED:
                    names.setdefault(a.asname or a.name, set()).add(a.name.lstrip("_"))
    follows: dict[str, set[str]] = {}  # each name, with the names that were given its value
    for name, value in (pair for node in ast.walk(tree) for pair in _given(node)):
        found, others = _parts(value)
        names.setdefault(name, set()).update(found)
        for other in others:
            follows.setdefault(other, set()).add(name)
    waiting = list(names)
    while waiting:
        old = waiting.pop()
        for new in follows.get(old, ()):
            if names.setdefault(new, set()) < names[new] | names[old]:
                names[new] |= names[old]
                waiting.append(new)
    return names


def _given(node: ast.AST) -> list[tuple[str, ast.expr]]:
    """Each name this statement gives a value to, with the value (or, in a loop, what it goes through)."""
    if isinstance(node, ast.Assign):
        return [pair for target in node.targets for pair in _paired(target, node.value)]
    if isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
        return _paired(node.target, node.value) if node.value else []
    if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
        return _paired(node.target, node.iter)
    if isinstance(node, ast.withitem) and node.optional_vars:
        return _paired(node.optional_vars, node.context_expr)
    if isinstance(node, ast.arguments):
        placed = [*node.posonlyargs, *node.args]
        return [(arg.arg, value) for arg, value in (*zip(placed[len(placed) - len(node.defaults):], node.defaults, strict=True),
                                                    *zip(node.kwonlyargs, node.kw_defaults, strict=True)) if value]
    return []


def _paired(target: ast.expr, value: ast.expr) -> list[tuple[str, ast.expr]]:
    if isinstance(target, (ast.Tuple, ast.List)):
        one_each = isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) and not any(
            isinstance(item, ast.Starred) for item in (*value.elts, *target.elts))
        values = value.elts if one_each else [value] * len(target.elts)
        return [pair for item, own in zip(target.elts, values, strict=True) for pair in _paired(item, own)]
    if isinstance(target, ast.Starred):
        return _paired(target.value, value)
    return [(target.id, value)] if isinstance(target, ast.Name) else []


def _parts(node: ast.AST) -> tuple[set[str], set[str]]:
    """What an expression may be: the modules it names through something else, and the plain names in it.
    A call's result is not followed: nothing here can know it."""
    found: set[str] = set()
    names: set[str] = set()
    waiting: list[ast.AST | None] = [node]
    while waiting:
        node = waiting.pop()
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            found |= {node.attr.lstrip("_")} & FOLLOWED
        elif isinstance(node, ast.IfExp):
            waiting += [node.body, node.orelse]
        elif isinstance(node, (ast.Subscript, ast.NamedExpr, ast.Starred)):
            waiting.append(node.value)
        elif isinstance(node, (ast.BoolOp, ast.Dict)):
            waiting += node.values
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            waiting += node.elts
    return found, names


def _meant(node: ast.AST, names: dict[str, set[str]]) -> set[str]:
    """The modules an expression may be."""
    found, others = _parts(node)
    return found.union(*(names.get(other, set()) for other in others))


def _through_a_module(start: ast.expr, names: dict[str, set[str]]) -> bool:
    """Whether the dotted name starts at a module, as `shutil.os` does and `self.os` doesn't."""
    while isinstance(start, ast.Attribute):
        start = start.value
    return bool(_meant(start, names))


def _wrong(name: str, base: set[str], through: bool) -> str | None:
    """What is wrong with taking this name from something, if anything: the one rule for a dot, a getattr, a
    getter, an import and a match. `base`: the modules it may be; `through`: whether it starts at a module."""
    if base & {"os", "posix"} and _system_call(name):
        return f"runs system commands (os.{name})"
    if name in SURE_CALLS:
        return f"looks like it runs system commands ({name})"
    if through and name.lstrip("_") in REACHED:
        return f"reaches a module by another route ({name})"
    if name in ASYNC_NETWORK:
        return f"uses the network ({name})"
    if name.startswith("create_subprocess"):
        return f"runs other programs ({name})"
    if "sys" in base and name == "modules" or name == "__dict__":
        return f"reaches a module by another route ({name})"
    if name in ROUTES:
        return f"reaches Python's internals by another route ({name})"
    return f"{DYNAMIC[name]} ({name})" if name in ("exec", "eval") else None


def _plain_getter(call: ast.Call | None, every: bool) -> bool:
    """`attrgetter("name")`: it says in full what it gets, and that is nothing a dot couldn't take from any
    module. `every` argument of attrgetter is a name; of methodcaller only the first is."""
    wanted = call.args if call and every else call.args[:1] if call else []
    for arg in wanted:
        if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
            return False
        *way, last = arg.value.split(".")
        if any(part.lstrip("_") in REACHED for part in way) or any(
                part != "system" and (part.startswith("__") or part in SYSTEM_CALLS or _wrong(part, {"sys"}, through=False))
                for part in (*way, last)):
            return False
    return bool(wanted)


def scan_file(path: Path, rel: str, uses: list[FileUse] | None = None) -> list[Finding]:
    """The file's findings. `uses`, when given, also collects its file uses (for Mechanics)."""
    try:
        with open_plain(path) as handle:  # never waits on a pipe, and follows no link
            source = handle.read()
    except OSError as e:
        return [Finding("static-scan", "red", "is not valid Python", f"{rel}: it can't be read: {type(e).__name__}")]
    return scan_source(source, rel, uses)


def scan_source(source: bytes, rel: str, uses: list[FileUse] | None = None) -> list[Finding]:
    """The same for a file's bytes, for one that is in no folder (a package's, module_audit.py)."""
    try:
        tree = ast.parse(source, filename=rel)  # bytes: decoded as Python will when it runs it
    except SyntaxError as e:
        return [Finding("static-scan", "red", "is not valid Python", f"{rel}:{e.lineno}: {e.msg}")]
    except (ValueError, RecursionError) as e:  # not UTF-8, a NUL byte, unreadable
        return [Finding("static-scan", "red", "is not valid Python", f"{rel}: it can't be read: {type(e).__name__}")]
    findings: list[Finding] = []

    def flag(severity: str, message: str, node: ast.AST) -> None:
        findings.append(Finding("static-scan", severity, message, f"{rel}:{getattr(node, 'lineno', '?')}"))

    modules = _names(tree)
    calls = {id(node.func): node for node in ast.walk(tree) if isinstance(node, ast.Call)}
    getters = {a.asname or a.name: a.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
               and (node.module or "").lstrip("_") == "operator" for a in node.names if a.name in GETTERS}
    if any(isinstance(node, ast.ImportFrom) and (node.module or "").lstrip("_") == "operator"
           and any(a.name == "*" for a in node.names) for node in ast.walk(tree)):
        getters |= {name: name for name in GETTERS}
    def takes(name: str, owner: ast.expr, node: ast.AST, instead: str = "") -> None:
        """Judge the taking of one attribute, by a dot, a getattr or a match. `node` is what gives its value;
        `instead`, the message when the way it is taken is what is wrong."""
        base, call = _meant(owner, modules), calls.get(id(node))
        if name == "system" and not base & {"os", "posix"}:  # a word or a function of its own as often as os.system
            if call is None or call.args or call.keywords:  # `platform.system()` is called with nothing
                flag("yellow", UNSURE, node)
        elif wrong := _wrong(name, base, _through_a_module(owner, modules)):
            flag("red", instead or wrong, node)

    def getter(node: ast.AST, name: str) -> None:
        call = calls.get(id(node))
        if not _plain_getter(call, name == "attrgetter"):
            flag("red", f"hides which function it calls (operator.{name})", node)
        elif call and any("system" in str(getattr(arg, "value", "")).split(".") for arg in call.args):
            flag("yellow", UNSURE, node)

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if isinstance(node, ast.ImportFrom):  # a module borrowed through another: `from shutil import subprocess`
                names += [a.name.lstrip("_") for a in node.names if a.name.lstrip("_") in NETWORK | BORROWED]
            for name in names:
                root = name.split(".")[0].lstrip("_")  # `_socket` is what socket is made of
                if root == "tempfile" and uses is not None:
                    uses.append(FileUse("tempfile", f"{rel}:{node.lineno}"))
                if root in NETWORK:
                    flag("red", f"uses the network ({name})", node)
                elif root in SYSTEM:
                    flag("red", f"{SYSTEM[root]} ({name})", node)
            if isinstance(node, ast.ImportFrom):
                source = (node.module or "").split(".")[0].lstrip("_")
                for taken in (a.name for a in node.names):
                    if taken == "*" and source in ("os", "posix", "sys", "asyncio"):
                        flag("red", f"hides what it takes from a module ({source}.*)", node)
                    elif taken == "system" and source not in ("os", "posix"):
                        if source != "platform":
                            flag("yellow", UNSURE, node)
                    elif wrong := _wrong(taken, {source}, through=True):
                        flag("red", wrong, node)
        elif isinstance(node, ast.Match):  # `case object(system=f)` takes an attribute too
            for part in (part for case in node.cases for part in ast.walk(case.pattern) if isinstance(part, ast.MatchClass)):
                for taken in part.kwd_attrs:
                    takes(taken, node.subject, part)
        elif isinstance(node, ast.Attribute):
            if isinstance(node.ctx, ast.Load):
                takes(node.attr, node.value, node)
            if "operator" in _meant(node.value, modules) and node.attr in GETTERS:
                getter(node, node.attr)
            if not node.attr.isascii():
                flag("yellow", "uses a look-alike letter in a name", node)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in DYNAMIC:
                flag("red", f"{DYNAMIC[node.id]} ({node.id})", node)
            elif node.id in ROUTES:
                flag("red", f"reaches Python's internals by another route ({node.id})", node)
            elif node.id in ("getattr", "vars") and id(node) not in calls:
                flag("red", f"hides which function it calls ({node.id})", node)
            elif node.id in getters:
                getter(node, getters[node.id])
            elif not node.id.isascii():
                flag("yellow", "uses a look-alike letter in a name", node)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "vars":
                flag("red", "reaches a module by another route (vars)", node)
            elif node.func.id == "getattr" and node.args:
                # A name that is put together, whatever it is taken from: what an object is can't be followed.
                wanted = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else None
                if not isinstance(wanted, str) or isinstance(node.args[0], ast.Starred) or wanted in GETTERS:
                    flag("red", "hides which function it calls (getattr)", node)
                else:
                    takes(wanted, node.args[0], node, "hides which function it calls (getattr)")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value
            if v.startswith("/") and len(v) > 1 and " " not in v:
                if uses is not None:
                    uses.append(FileUse(v, f"{rel}:{node.lineno}"))
                if not v.startswith(ALLOWED_ROOTS):
                    flag("yellow", f"refers to a path outside the vault ({v[:60]})", node)
    return findings


def scan_skill(skill_dir: Path, uses: list[FileUse] | None = None) -> list[Finding]:
    findings = []
    for path in sorted(skill_dir.rglob("*")):
        if path.suffix.lower() == ".py" and "__pycache__" not in path.parts:
            findings += scan_file(path, path.relative_to(skill_dir.parent).as_posix(), uses)
    if not [f for f in findings if f.severity in ("yellow", "red")]:
        findings.append(Finding("static-scan", "pass", "no network, system or dynamic-code use found"))
    return findings
