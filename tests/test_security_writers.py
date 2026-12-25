"""Security T4i-6: the inventory of every place the backend writes a file (docs/security-writers.toml).

Aura's ruling (review 5, 2026-12-23): this is T4i's goal check. A function that writes, renames, copies
or moves a file must be listed, with where it writes and, for the Vault, who answers for what it
writes. So a new writer can't appear without that decision being made."""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "aura"
INVENTORY = tomllib.loads((ROOT / "docs" / "security-writers.toml").read_text(encoding="utf-8"))
HOLDERS = {"recorded", "user", "generated", "ship script", "moves out"}
# Tickets that still owe a Vault writer its holder. This set only shrinks: when a ticket ships, its name
# comes out, and the test then fails until its writers say "recorded". Empty before any tag.
OPEN: set[str] = set()

# What counts as a call that writes, renames, copies or moves a file. Read from the syntax tree, so a
# call split over lines or spelled with a dotted argument is still seen (code review, 2026-12-23).
SHUTIL = {"copy", "copy2", "copyfile", "copytree", "move", "copystat", "copymode", "unpack_archive"}
OS = {"replace", "rename", "renames", "link", "symlink", "pwrite", "truncate", "ftruncate", "mkfifo"}
METHODS = {"write_atomic", "write_generated", "write_text", "write_bytes", "rename", "extractall", "extract",
           "symlink_to", "hardlink_to"}
CREATES = ("O_CREAT", "O_WRONLY", "O_APPEND", "O_TRUNC")
MODE = re.compile(r"[rwxabt+]{1,4}")
# `.replace(x)` with one argument is Path.replace everywhere but here: ModelRouting.replace(choices).
NOT_A_FILE = {"server.py:create_app.update_models", "server.py:create_app.use_advice"}


def _called(call: ast.Call) -> tuple[str, str]:
    """(what it is called on, the name called): ("shutil", "copy"), ("", "open"), ("?", "write_text")."""
    if isinstance(call.func, ast.Attribute):
        return (call.func.value.id if isinstance(call.func.value, ast.Name) else "?"), call.func.attr
    return "", getattr(call.func, "id", "")


def _write_mode(call: ast.Call) -> bool:
    words = [a.value for a in [*call.args, *(k.value for k in call.keywords)]
             if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return any(MODE.fullmatch(word) and set(word) & set("wxa+") for word in words)


def _writes(call: ast.Call) -> bool:
    on, name = _called(call)
    if on == "shutil":
        return name in SHUTIL
    if on == "os":
        return name in OS or (name == "open" and any(flag in ast.unparse(call) for flag in CREATES))
    # remove_to (platform_paths) is the move out of the Vault to the Trash or, off the Mac, to the folder
    # beside it; the Workshop reaches it through its own _trash.
    if name in METHODS or name in ("copytree", "fresh_copy", "remove_to", "_trash") or "clonefile" in name:
        return True
    if name == "replace":
        return bool(on) and len(call.args) == 1 and not call.keywords  # Path.replace(target); str.replace takes two
    if name == "touch":  # a file's, not a server's own touch(): (folder / NAME).touch()
        return not isinstance(call.func.value, ast.Name | ast.Attribute)
    return name == "open" and _write_mode(call)


def _spans(node: ast.AST, spans: list[tuple[int, int, str, ast.AST]], prefix: str = "") -> None:
    """Every function under `node`, with the lines it covers and its dotted name."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            name = f"{prefix}{child.name}"
            if not isinstance(child, ast.ClassDef):
                spans.append((child.lineno, child.end_lineno or child.lineno, name, child))
            _spans(child, spans, name + ".")
        else:
            _spans(child, spans, prefix)


def _each_call(*names: str):
    """Every call in the backend (to one of `names`, if given), with the function it is in."""
    for file in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        spans: list[tuple[int, int, str, ast.AST]] = []
        _spans(tree, spans)
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
            if names and _called(call)[1] not in names:
                continue
            inside = [span for span in spans if span[0] <= call.lineno <= span[1]]
            name, node = min(inside, key=lambda s: s[1] - s[0])[2:] if inside else ("<module>", None)
            yield f"{file.relative_to(SOURCE).as_posix()}:{name}", node, call


def functions() -> dict[str, ast.AST | None]:
    """Every (file, function) in the backend that makes such a call, as "path:Class.method"."""
    return {name: node for name, node, call in _each_call() if _writes(call) and name not in NOT_A_FILE}


def test_every_function_that_writes_a_file_is_listed_once():
    listed_vault, listed_elsewhere = set(INVENTORY["vault"]), set(INVENTORY["elsewhere"])
    assert not listed_vault & listed_elsewhere
    writing = set(functions())
    unlisted = sorted(writing - listed_vault - listed_elsewhere)
    assert not unlisted, ("these functions write a file and aren't in docs/security-writers.toml; decide where each "
                          f"writes and, for the Vault, who answers for it: {unlisted}")
    stale = sorted((listed_vault | listed_elsewhere) - writing)
    assert not stale, f"listed in docs/security-writers.toml but no longer writing a file: {stale}"


def test_every_vault_writer_says_who_answers_for_what_it_writes():
    for name, entry in INVENTORY["vault"].items():
        holder = entry["holder"]
        owed = holder.removeprefix("open:") if holder.startswith("open:") else None
        assert holder in HOLDERS or owed in OPEN, f"{name}: '{holder}' is not a holder, or its ticket has shipped"
        assert entry["writes"] and entry["by"], name
    for name, entry in INVENTORY["elsewhere"].items():
        assert entry["where"] and entry["from"], name


def _calls(node: ast.AST | None, *names: str):
    for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)) if node is not None else ():
        if _called(call)[1] in names:
            yield call


def test_a_generated_file_says_what_it_reads():
    """"Generated" names a source, not a holder (Aura, review 6): it is allowed only for a writer that
    reads no Vault file's text, and each one says what it does read. A function that reads a file's
    text itself can't be listed as generated at all, unless what it reads is the source checkout."""
    found = functions()
    for name, entry in INVENTORY["vault"].items():
        if entry["holder"] != "generated":
            continue
        assert entry.get("reads"), f"{name}: a generated file must say what it is made from"
        reading = [call.lineno for call in _calls(found[name], "read_text", "read_bytes", "read", "open")
                   if not (_called(call)[1] == "open" and _write_mode(call))]
        assert not reading or "source checkout" in entry["reads"] or "only to compare" in entry["reads"], (
            f"{name} reads a file (line {reading}): a writer made from a Vault file's text needs a holder, not 'generated'")


def test_only_the_listed_functions_set_a_files_time():
    """A hold's line is drawn by file times, so os.utime is how a file would be moved out from behind
    it. Every function that calls it is listed under [times], and none of them writes into the Vault."""
    setting = {name for name, _, _ in _each_call("utime", "futimes", "lutimes", "copystat")}
    assert setting == set(INVENTORY["times"]), (
        f"functions that set a file's time, against docs/security-writers.toml [times]: "
        f"unlisted {sorted(setting - set(INVENTORY['times']))}, stale {sorted(set(INVENTORY['times']) - setting)}")
    assert not set(INVENTORY["times"]) & set(INVENTORY["vault"])
    for entry in INVENTORY["times"].values():
        assert entry["why"]


# A command that copies, moves or re-times files, or checks files out of a repository, run from the
# backend: it would write past every check here. None exists today; one that is added must be given
# its own listing and review first.
COPIES = {"cp", "mv", "rsync", "ditto", "touch", "install", "tar", "unzip"}
CHECKS_OUT = {"checkout", "restore", "worktree", "stash", "reset", "clone", "pull", "apply", "am", "switch", "merge", "rebase"}


def test_no_command_copies_or_retimes_files_behind_the_inventory():
    """An argument list that starts with such a command, a git command that writes a working tree, or
    a call to a command runner (`_run`, `_git`, `run`) whose first word is one."""
    found = []
    for file in sorted(SOURCE.rglob("*.py")):
        where = file.relative_to(SOURCE).as_posix()
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.List | ast.Tuple) and node.elts:
                words = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                first = words[0] if words and isinstance(node.elts[0], ast.Constant) else ""
                if first in COPIES | CHECKS_OUT or ("git" in words and CHECKS_OUT & set(words)):
                    found.append(f"{where}:{node.lineno}: {words[:4]}")
            elif isinstance(node, ast.Call) and _called(node)[1] in ("_run", "_git", "git", "run", "check_output", "check_call", "Popen"):
                first = node.args[0] if node.args else None
                if isinstance(first, ast.Constant) and first.value in COPIES | CHECKS_OUT:
                    found.append(f"{where}:{node.lineno}: {first.value}")
    assert not found, f"a command that writes files outside the inventory's reach: {found}"


def test_a_copy_into_the_vault_gets_a_new_time_and_keeps_its_creation_time():
    """Decision 6 draws its line by file times. A file copied into the Vault must not arrive with an old
    modification time (Aura's ruling D), nor lose the creation time of what it is a copy of (a restored
    savepoint). holds.fresh_copy does both; shutil's own copies do one or neither."""
    found = functions()
    wrong = []
    for name in INVENTORY["vault"]:
        for call in _calls(found[name], "copy", "copy2", "copyfile", "copytree", "copystat"):
            on, called = _called(call)
            fresh = any(k.arg == "copy_function" and getattr(k.value, "id", "") == "fresh_copy" for k in call.keywords)
            if (on == "shutil" or called == "copytree") and not fresh:
                wrong.append(f"{name}:{call.lineno}")
    assert not wrong, f"these copies into the Vault don't go through holds.fresh_copy: {wrong}"
