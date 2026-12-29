"""Every field an audit row is written with has been read by someone (packet 21, Aura's ruling 3).

Packets 16 to 20 each closed one place where a skill's inputs or result, or a credential, reached the audit log,
and each was found by a review of something else. This test parses every place under `src/aura` that writes an
audit row and compares each (file, function, event, field, expression) with `audit_rows_reviewed.txt`. A field
that isn't on the list fails: read what it can hold, then add its line.

What to ask of a new field: can it hold a skill's inputs or result, a tool's result, text a model or an agent
chose (a value, a key, or a name), or an error's own words? If so, record a length, a count, a type or a fixed
word in its place, as `skills.recorded_call`, `skills.outcome_of` and `brain._brief` do.

The list is rewritten from the code with `AURA_AUDIT_ROWS_WRITE=1 uv run pytest -q tests/test_audit_rows.py`;
the commit's diff of the list is then what a reviewer reads.

Two ways a row is written. Directly: `<something audit>.record(...)`. Through another name: the log's `record`
is handed to a class that calls it as `self._record("event", ...)` (Aura found 46 such calls that the first
build of this test, and the hand read before it, did not see). WRAPPERS names those, file by file, so a call
with a computed event is found too. HANDED_ON lists every place the log's `record` is passed on as a value: a
new one fails until its receiver's name is in WRAPPERS. A field given by position is listed as `#1`, `#2`.

What this cannot see, so a reviewer must:
- what a variable holds. `reason=reason` is one line whatever `reason` was set to above it; and two calls
  spelled alike in one function are one line.
- the keys of a mapping spread into a row (`**fields`): the spread is one line (packet 22 traced the 44 there are).
- a wrapper reached in a way HANDED_ON doesn't look for: the log's `record` stored in a container, or returned.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Iterator
from pathlib import Path

SOURCE = Path(__file__).parents[1] / "src" / "aura"
REVIEWED = Path(__file__).with_name("audit_rows_reviewed.txt")
HEAD = ("# file<TAB>function<TAB>event<TAB>field<TAB>expression: every field an audit row is written with, as\n"
        "# tests/test_audit_rows.py reads them from src/aura. `**` is a mapping spread into the row; `#1` is a field\n"
        "# given by position. A line here says the field was read.\n")

# Where the audit log's `record` goes by another name: the file, and the names it is called by there. In these
# files a call of that name on `self`, or bare, is an audit row whatever its first argument is.
WRAPPERS = {
    "audit.py": {"record"},
    "developer/container.py": {"record"},
    "developer/microvm_call.py": {"_record"},
    "hol_agent.py": {"_sandbox_audit"},
    "llama_server.py": {"_record"},
    "middleware.py": {"_record"},
    "neo_agents.py": {"_record_review"},
    "owner_check.py": {"record"},  # the owner command hands it the log's record (holds.py main, off the Mac)
    "read_claims.py": {"record"},
    "sandbox_pulls.py": {"_record"},
    "secrets.py": {"record"},
    "synthesis_check.py": {"record"},
    "tools/egress.py": {"_record"},
}
# Every place the log's `record` is passed on as a value: the file, and how. Each receiver is in WRAPPERS.
HANDED_ON = {
    ("agency/__main__.py", "positional to run_report"),
    ("brain.py", "positional to ReadClaims"),
    ("brain.py", "positional to SynthesisCheck"),
    ("hol_agent.py", "record="),
    ("holds.py", "record="),
    ("tools/__init__.py", "audit_record="),
    ("tools/__init__.py", "record="),
    ("tools/web.py", "record="),
}
# Calls named like a row's that are another store's: the file, and the owner as that file writes it (a plan
# store, the agents' own log, a ledger). By file, so an audit log kept under one of these names in a new file
# fails the last-but-one test (Aura on packet 21).
OTHER_OWNERS = {
    "brain.py": {"self.toolbox.state", "state"},
    "chats.py": {"toolbox.state"},
    "developer/microvm_call.py": {"self.outcomes"},
    "developer/workflow.py": {"build", "self.state", "t"},
    "hol_agent.py": {"ledger", "self.log", "self.outcomes", "session.ledger"},
    "neo_blueprints.py": {"outcomes"},
    "plans.py": {"self.state"},
    "server.py": {"hol_agent.log"},
    "tools/__init__.py": {"state"},
    "tools/plans.py": {"self.store.state"},
    "tools/vault.py": {"self.changes"},
    "transcripts.py": {"self.state"},
    "trinity_agent.py": {"self.hol_agent.log"},
}
# The files where a call of that name on `self`, or bare, is the file's own method or function, not the log's.
OWN_METHODS = {
    "outcomes.py": {"record"}, "hol_agent.py": {"_record", "record"}, "developer/workflow.py": {"_record"},
    "server.py": {"record"}, "trinity_agent.py": {"record"}, "developer/decide_mcp.py": {"record"},
    "architect_review.py": {"record"},  # a caller's own function for the sources read, never the log's
}
NAMES = {"record", "_record", "_sandbox_audit", "_record_review"}


def _files() -> Iterator[tuple[str, str, ast.AST]]:
    for path in sorted(SOURCE.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        yield path.relative_to(SOURCE).as_posix(), text, ast.parse(text)


def _called(node: ast.Call) -> tuple[str, str]:
    """(owner, name) of what a call calls: `self.toolbox.audit.record(` is ("self.toolbox.audit", "record").
    Read from the tree, not the source text: finding a node's text is slow, and every call is asked this."""
    func = node.func
    if isinstance(func, ast.Attribute):
        return ast.unparse(func.value), func.attr
    return "", func.id if isinstance(func, ast.Name) else ""


def _audit_call(file: str, node: ast.Call) -> bool:
    owner, name = _called(node)
    if name == "record" and "audit" in owner:
        return True
    return owner in ("self", "") and name in WRAPPERS.get(file, ())


def _calls(tree: ast.AST) -> Iterator[tuple[str, ast.Call]]:
    """Every call in a file with the name of the function it sits in ("" at module level)."""
    def walk(node: ast.AST, inside: str) -> Iterator[tuple[str, ast.Call]]:
        for child in ast.iter_child_nodes(node):
            here = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
            if isinstance(child, ast.Call):
                yield here, child
            yield from walk(child, here)

    yield from walk(tree, "")


def _said(text: str, part: ast.AST) -> str:
    """The source's own text with its spaces folded: it doesn't change with the Python that parses it."""
    return " ".join((ast.get_source_segment(text, part) or "").split())


def written() -> set[str]:
    found = set()
    for file, text, tree in _files():
        for inside, node in _calls(tree):
            if not _audit_call(file, node):
                continue
            event = _said(text, node.args[0]) if node.args else "?"
            row = f"{file}\t{inside}\t{event}"
            found.add(f"{row}\t\t")  # a row with no fields is still a row
            for number, value in enumerate(node.args[1:], start=1):
                found.add(f"{row}\t#{number}\t{_said(text, value)}")
            for keyword in node.keywords:
                found.add(f"{row}\t{keyword.arg or '**'}\t{_said(text, keyword.value)}")
    return found


def test_every_audit_field_has_been_reviewed():
    found = written()
    if os.environ.get("AURA_AUDIT_ROWS_WRITE") == "1":
        REVIEWED.write_text(HEAD + "\n".join(sorted(found)) + "\n", encoding="utf-8")
    reviewed = {line for line in REVIEWED.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")}
    new, gone = sorted(found - reviewed), sorted(reviewed - found)
    assert not new, ("an audit row is written with a field nobody has reviewed. Read what it can hold (this file's "
                     "first lines say what to ask), then add its line to tests/audit_rows_reviewed.txt:\n" + "\n".join(new))
    assert not gone, ("tests/audit_rows_reviewed.txt lists a field the code no longer writes. Remove its line:\n"
                      + "\n".join(gone))


def test_the_logs_record_is_handed_on_only_where_this_test_knows():
    """A class that is given the log's `record` writes rows under its own name for it. Each such place is in
    HANDED_ON, and the name it is called by there is in WRAPPERS. A new one: add both, and its rows to the list."""
    found = set()
    for file, _text, tree in _files():
        for node in ast.walk(tree):
            def is_record(value: ast.AST) -> bool:
                return isinstance(value, ast.Attribute) and value.attr == "record" and "audit" in ast.unparse(value.value)

            if isinstance(node, ast.Call):
                found |= {(file, f"{keyword.arg}=") for keyword in node.keywords if is_record(keyword.value)}
                found |= {(file, f"positional to {ast.unparse(node.func)}") for value in node.args if is_record(value)}
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return, ast.NamedExpr)) and node.value is not None \
                    and is_record(node.value):
                found.add((file, f"kept by {type(node).__name__.lower()}"))
    assert found == HANDED_ON, sorted(found ^ HANDED_ON)


def test_no_call_named_like_a_rows_goes_unaccounted_for():
    """Every call of `record`, `_record` and the other wrapper names is one this test reads as an audit row, or
    one of another store's, by its file and the owner as written there (OTHER_OWNERS), or a file's own method
    (OWN_METHODS). An audit log held under another name, such as `log = AuditLog(...)`, is neither, and fails."""
    unknown = set()
    for file, _text, tree in _files():
        for _inside, node in _calls(tree):
            owner, name = _called(node)
            if name not in NAMES or _audit_call(file, node) or owner in OTHER_OWNERS.get(file, ()):
                continue
            if owner in ("self", "") and name in OWN_METHODS.get(file, ()):
                continue
            unknown.add(f"{file}: {owner}.{name}(")
    assert not unknown, sorted(unknown)


def test_the_reader_finds_the_rows_it_should():
    found = written()
    assert len(found) > 1000 and len({line.split("\t")[2] for line in found}) > 250
    assert 'skills.py\trun_checked\t"skill_run_refused"\treason\trefused.reason' in found
    assert any(line.startswith('brain.py\t_decided\t"approval"\targs\t_brief(') for line in found)
    # Rows written through another name: the log's record handed to a class (Aura, packet 21).
    assert 'secrets.py\tset\t"secret_set"\tname\tname' in found
    assert any(line.startswith('tools/egress.py\t') and '\t"egress_granted"\tquery\tquery' in line for line in found)
    assert any(line.startswith('developer/microvm_call.py\t') and '\t"microvm_run"\texit\t' in line for line in found)
    # A field given by position, and a wrapper whose first argument isn't an event's name (code review).
    assert any(line.startswith("hol_agent.py\t") and '\t"hol_sandbox_recovery"\t#2\treport' in line for line in found)
    assert any(line.startswith("neo_agents.py\t") and "\t#1\t" in line for line in found)
    events = {line.split("\t")[2] for line in found}
    assert not events & {'"vault_task"', '"build"', '"sandbox-miss"', '"microvm-run"', "root", "build"}  # other stores' records
