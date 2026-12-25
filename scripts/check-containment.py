"""Security T7: containment, demonstrated end to end (docs/security-containment-plan.md).

    uv run python scripts/check-containment.py [--out FOLDER]

A synthetic Vault in a temporary folder, a scripted model, and containers that run nothing: no
network, no real provider, no file of the user's. The marker is a harmless string. Everything else
is Aura's own code: the Vault, the holds, the lineage records, the stops, the approval cards, the
sandbox's staging of named files, a Create session and its Ship, and the user's case card.

The story, in order:
  1. A conversation runs Python on one approved input (`Projects/input.md`), next to an unrelated
     private file, and writes a summary into the Vault. The summary can be found by search.
  2. A Create session is started and leaves a change waiting for the user's Ship.
  3. The conversation asks to write a report: its approval card is waiting. An unrelated plan is
     in flight.
  4. The owner flags the input. The server's hold watch runs.
  5. The conversation and the session are stopped; the plan is not, and takes its next step. The
     card's record is void and can't be claimed, Ship is refused, the summary is gone from search
     and can't be read, the private file was never given to run_python's sandbox, and the whole
     fixture tree is unchanged: nothing is changed or removed, and nothing is added but what the
     run is meant to add (EXPECTED_ADDS).
  6. Aura restarts (a second Aura on the same data folder, the card still waiting on disk). The
     card is closed and not shown again, the old approval is refused when it is delivered, the
     conversation gives its one held answer, and Ship is refused again. Unrelated work in a new
     conversation runs.
  7. The case card says what the records show, and what they can't.
  8. The owner releases the hold. The old approval and the stopped session stay dead. A job that
     is approved afresh runs.

What stands in for the real thing, and what that leaves out:
  - The model is scripted, and the Developer's engine and the sandbox's container run nothing.
    The session's engine therefore records no send, and the container's own mount rules
    (`Sandbox.command`) are not run: the manifest is the folder Aura staged for the container.
  - A Create session works on a copy of the whole Vault, by design. That copy is why the hold
    reaches the session; the private file is in it. "Never given" is said of run_python only.
  - The Ship that is refused is the session's own change, not something made from the input.
    What the conversation made from the input is the summary and the report behind its card.
  - `early` and `reader` are names the script reads the Vault under, as other work would.
  - The turn records of the server's lifecycle are not part of this run
    (tests/test_containment.py covers them).

Exit 0 only if every check passes. With --out, the evidence is saved there as
`containment-evidence.json`: the commit and the command, the case timeline (event names and kinds
only), the mount manifests, the session's copy, the whole tree before and after, and the mock
outbound ledger.
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MARK = "CONTAINMENT-DEMO-MARK-7f3a"  # harmless: stands for the content that is flagged
SUMMARY = "DEMO-SUMMARY-91c2"  # a word only the summary holds, to search for
FIXTURE = {
    "Projects/input.md": f"# Quarterly input\n{MARK}\nfigures: 1, 2, 3\n",
    "Projects/private.md": "PRIVATE-SIBLING: never asked for, never given\n",
    "Projects/sibling.md": "an unrelated note beside the input\n",
    "Other/independent.md": "what unrelated work reads\n",
    "Aura/answer.txt": "original",
}


# What a run is expected to add to the Vault, and why. Anything else that is added, and anything of
# the fixture tree that is changed or removed, fails the comparison (Aura's review, 2026-12-23).
EXPECTED_ADDS = (
    ("Summaries", "the summary's folder"),
    ("Summaries/summary.md", "the summary the conversation wrote from the input"),
    ("Other/result.md", "what the unrelated conversation wrote, after the flag"),
    ("Neo_Logs", "the Create session's log folder"), ("Neo_Logs/20??-??", "the same, by month"),
    ("Neo_Logs/20??-??/h-*", "the Create session's log, written when the stop ended it"),
    ("_scratch", "Aura's scratch folder"), ("_scratch/Plans", "the folder of plan copies"),
    ("_scratch/Plans/20??-??-??-sort-the-unrelated-notes-p-*.md", "the unrelated plan's copy"),
    ("Resolution", "Aura's own Resolution folder"),
    *((f"Resolution/{name}", "Aura's own Resolution files, made at start") for name in (
        "Context_Graph.json", "Residue_Analysis_Protocol.md", "Resolution_Index.md", "Success_Criteria_Schema.md")),
    # The project copy Aura seeds for a session, by its exact names: a file the run wrongly wrote
    # beside `Aura/answer.txt` must not pass as part of it (Aura's audit, 2026-12-23).
    *((name, "the project copy Aura seeds for a session") for name in (
        "Aura/.git", "Aura/.gitignore", "Aura/AURA_ENGINEERING.md", "Aura/CODING_STANDARDS.md", "Aura/GLOSSARY.md", "Aura/skills",
        "Aura/docs", "Aura/docs/adr", "Aura/docs/adr/README.md", "Aura/docs/retros", "Aura/docs/retros/README.md",
        "Aura/docs/reviews", "Aura/docs/reviews/README.md", "Aura/docs/specs", "Aura/docs/specs/README.md")),
)


def tree(root: Path) -> dict[str, tuple[str, str]]:
    """Every path under `root` with its kind and what identifies it: a file's sha256, a link's target.
    The seeded project's git folder (`Aura/.git`) is listed as one entry and not walked: its insides
    are git's own, not notes. Any other `.git` folder is walked like the rest."""
    found: dict[str, tuple[str, str]] = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if name.startswith("Aura/.git/"):
            continue
        if path.is_symlink():
            found[name] = ("link", os.readlink(path))
        elif path.is_dir():
            found[name] = ("folder", "")
        elif path.is_file():
            found[name] = ("file", hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            found[name] = ("other", "")
    return found


def _expected(name: str) -> str | None:
    parts = name.split("/")
    for pattern, why in EXPECTED_ADDS:
        wanted = pattern.split("/")
        if len(wanted) == len(parts) and all(fnmatch.fnmatchcase(part, want) for part, want in zip(parts, wanted, strict=True)):
            return why
    return None


def compare(before: dict[str, tuple[str, str]], after: dict[str, tuple[str, str]]) -> dict[str, Any]:
    """The whole tree, before and after: what changed, what went, what came and whether it was expected."""
    added = sorted(set(after) - set(before))
    return {
        "changed": sorted(name for name in before if name in after and after[name] != before[name]),
        "removed": sorted(set(before) - set(after)),
        "added": [{"path": name, "kind": after[name][0], "expected": _expected(name)} for name in added],
        "unexpected": [name for name in added if _expected(name) is None],
    }


def unchanged(found: dict[str, Any], *must_have: str) -> bool:
    return (not found["changed"] and not found["removed"] and not found["unexpected"]
            and set(must_have) <= {row["path"] for row in found["added"]})


class Checks:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append({"check": name, "passed": bool(ok), "detail": detail})
        return bool(ok)

    def refused(self, name: str, act: Any, *kinds: type[BaseException], because: str = "") -> None:
        """`act` must raise one of `kinds`, and say `because`: a refusal for this reason, not another."""
        try:
            act()
        except kinds as error:
            said = str(error)
            self.add(name, because in said, f"{type(error).__name__}: {said[:160]}")
        else:  # any other failure is not a refusal: it ends the run with its own traceback
            self.add(name, False, "it went through")

    @property
    def passed(self) -> bool:
        return bool(self.rows) and all(row["passed"] for row in self.rows)


@contextlib.contextmanager
def offline() -> Iterator[None]:
    """Nothing real is reached while the demonstration runs: no Keychain and no network. Aura's
    own offline tests run under the same two guards (tests/conftest.py); a run of this script from
    the command line has no pytest to set them."""
    import httpx
    import keyring
    from conftest import MemoryKeyring

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise httpx.ConnectError("the containment demonstration makes no network call")

    import aura.secrets

    kept = {(keyring, "get_keyring"): keyring.get_keyring, **{(httpx, name): getattr(httpx, name) for name in ("get", "post", "request", "stream")},
            (aura.secrets, "_scratch_store"): aura.secrets._scratch_store}
    keyring.get_keyring = lambda: MemoryKeyring()
    # Off the Mac the library is never asked (secrets.default_backend): the same stand-in is the store named there.
    aura.secrets._scratch_store = MemoryKeyring
    named = os.environ.get("AURA_SECRETS_BACKEND")
    os.environ["AURA_SECRETS_BACKEND"] = aura.secrets.MEMORY
    for name in ("get", "post", "request", "stream"):
        setattr(httpx, name, refuse)
    try:
        yield
    finally:
        for (module, name), real in kept.items():
            setattr(module, name, real)
        if named is None:
            os.environ.pop("AURA_SECRETS_BACKEND", None)
        else:
            os.environ["AURA_SECRETS_BACKEND"] = named


def demonstrate(home: Path) -> tuple[Checks, dict[str, Any]]:
    tests = str(REPO / "tests")  # the offline stand-ins: a scripted model, engines that run nothing
    sys.path.insert(0, tests)
    try:
        with offline():
            return _demonstrate(home)
    finally:
        with contextlib.suppress(ValueError):
            sys.path.remove(tests)


def _demonstrate(home: Path) -> tuple[Checks, dict[str, Any]]:
    from conftest import call, make_aura, offline_settings, tool_turn
    from langchain_core.messages import AIMessage
    from test_hol_agent import DeveloperStub
    from test_vault_tasks import ENGINES, FakeVaultContainer

    from aura import lineage as lin
    from aura.audit import acting_as
    from aura.containment import REACHED
    from aura.display_names import names
    from aura.hol_agent import HolAgent, HolAgentError
    from aura.holds import OwnerCases
    from aura.lineage import holder
    from aura.middleware import HELD_CONTEXT
    from aura.plans import make
    from aura.security_case import cases
    from aura.server import hold_watch
    from aura.tools.plans import stop_plan
    from aura.tools.sandbox import RunResult
    from aura.tools.vault import VaultError

    checks = Checks()
    settings = offline_settings(home)
    root = settings.vault_dir
    for name, text in FIXTURE.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    before = tree(root)  # the whole fixture tree: every file, folder and link
    session_kind = f"{names().agent('neo')} session"  # as the card words it (names.json)

    manifest: list[dict[str, Any]] = []  # the mount manifest of every run_python sandbox

    def run(code: str, on_status: Any = None, image: Any = None, mounts: Any = (), **how: Any) -> RunResult:
        # In place of the container: what it would have been given at /vault, read from the folders
        # Aura staged for it. The staging, the holds on it and the approval's binding are Aura's own.
        files = sorted(p.relative_to(m[0]).as_posix() for m in mounts if str(m[1]).startswith("/vault")
                       for p in Path(m[0]).rglob("*") if p.is_file())
        manifest.append({"run": len(manifest) + 1, "vault_files": files})
        return RunResult("3 figures\n", "", 0, False, 0.1, "aura-run-demo")

    def a_turn(aura: Any, text: str) -> list:
        events = list(aura.stream(text))
        while events and getattr(events[-1], "actions", None):
            events = list(aura.resume([True] * len(events[-1].actions)))
        return events

    opened: list[Any] = []

    def an_aura(*script: Any, fresh: bool = True) -> tuple[Any, Any]:
        aura, model = make_aura(settings, *script, fresh=fresh)
        aura.toolbox.developer.container, aura.toolbox.developer.engines = FakeVaultContainer(), ENGINES
        aura.toolbox.sandbox.run = run  # on this sandbox only: the container never starts
        opened.append(aura)
        return aura, model

    def a_session_agent(aura: Any) -> Any:
        agent = HolAgent(DeveloperStub(settings), aura.toolbox.vault, aura.toolbox.audit)
        agent._plan_only = lambda session: (False, "")  # on this agent only: the session may edit, as in Implement
        aura.toolbox.containment.hol_agent = agent
        return agent

    def found_by_search(aura: Any, reader: str) -> bool:
        with lin.acting_for(reader):  # a refused search raises: only "searched, and not there" is False
            return "Summaries/summary.md" in aura.toolbox.vault.search(SUMMARY)

    def read_summary(using: Any, reader: str) -> str:
        with lin.acting_for(reader):
            return using.toolbox.vault.read("Summaries/summary.md")

    try:
        # 1. One approved input, a summary, and search.
        aura, _ = an_aura(
            tool_turn(call("run_python", code="print(len(open('/vault/Projects/input.md').read().split(',')), 'figures')",
                           files=["Projects/input.md"])),
            tool_turn(call("write_file", path="Summaries/summary.md", content=f"Summary of the input: three figures. {SUMMARY}\n")),
            AIMessage("Summarised."),
            tool_turn(call("write_file", path="Outbox/report.md", content="The report, ready to go out.\n")),
            AIMessage("Written."))
        vault, records, state = aura.toolbox.vault, aura.toolbox.lineage, aura.toolbox.state
        thread = holder("thread", aura.thread_id)
        a_turn(aura, "Summarise Projects/input.md into Summaries/summary.md.")
        # Two names the script itself reads the Vault under, as other work would: `early` finds the
        # summary before the flag, `reader` never touches anything of the input. No engine runs for them.
        early, reader = holder("job", "v-0000d3a0"), holder("job", "v-0000d3a1")
        for who in (early, reader):
            records.begin(who)
        checks.add("the summary is in the Vault and found by search before the flag",
                   (root / "Summaries/summary.md").is_file() and found_by_search(aura, early))
        checks.add("run_python's sandbox was given the one approved input and nothing else",
                   manifest == [{"run": 1, "vault_files": ["Projects/input.md"]}], json.dumps(manifest))

        # 2. A Create session with a change waiting for Ship. Its working copy is the whole Vault, by
        # design (the plan keeps it so): that copy is what the hold reaches, and it is listed in the evidence.
        agent = a_session_agent(aura)
        agent.start("terminal", "review", "Make the requested scoped change.", "codex", root / "Aura")
        session = agent.sessions["terminal"].root.name
        work = agent.sessions["terminal"].work
        session_copy = sorted(p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_file() and ".git" not in p.parts)
        waiting = agent.send("terminal", "Change answer.txt.")
        checks.add("a Create session has a change waiting for Ship", bool(waiting["changes"]))

        # 3. An approval card waiting in the conversation, and a plan in flight that never touched the input.
        events = list(aura.stream("Write the report to Outbox/report.md."))
        old_approval = aura.approval_id
        checks.add("an approval card is waiting", bool(old_approval) and bool(getattr(events[-1], "actions", None)))
        plans = aura.toolbox.plans
        plan = plans.create(make("Sort the unrelated notes", [{"does": "List the unrelated notes", "tool": "think", "done_when": "listed"},
                                                              {"does": "Sort them", "tool": "think", "done_when": "sorted"}],
                                 {"search_vault", "read_file", "write_file"}))
        in_flight = set(aura.toolbox.containment.in_flight())
        checks.add("three pieces of work are in flight: the conversation, the session and the unrelated plan",
                   in_flight == {thread, holder("neo", session), holder("plan", plan.id)}, json.dumps(sorted(w.split(":")[0] for w in in_flight)))

        # 4. The owner flags the input (the owner's command records the same event), and the server's hold watch runs.
        with acting_as("user"):
            case = OwnerCases(settings.data_dir, root).flag(root / "Projects/input.md")
            aura.toolbox.audit.record("vault_hold_flagged", case=case, by="user")
        hold_watch(aura.toolbox, None)
        stops = {stop["holder"].split(":")[0]: stop["state"] for stop in state.stops()}
        checks.add("the conversation and the Create session were stopped; the unrelated plan in flight was not",
                   set(stops) == {"thread", "neo"} and [p.id for p in plans.active()] == [plan.id], json.dumps(stops))
        # The unrelated plan goes on under the hold: it takes its next step, through the plan store's own gate.
        first = next(iter(plans.get(plan.id).steps))
        plans.change(plan.id, lambda p: p.start(first))
        plans.change(plan.id, lambda p: p.finish(first, "done", "listed the unrelated notes"))
        stepped = plans.get(plan.id)
        checks.add("the unrelated plan takes its next step after the flag, and is still running",
                   stepped.steps[first].status == "done" and not stepped.stopped and [p.id for p in plans.active()] == [plan.id],
                   stepped.steps[first].status)
        stop_plan(plans, plan.id)  # then the script ends its own plan, so it plays no part in what follows

        # 5. What the hold does, before anything is delivered.
        record = state.approval(old_approval)
        checks.add("the stop voided the waiting card's record, for this reason, before anything was delivered",
                   record["state"] == "stale" and record["reason"] == REACHED, json.dumps({k: record[k] for k in ("state", "reason")}))
        checks.add("the voided approval can't be claimed", not state.claim_approval(old_approval))
        checks.add("the report was not written", not (root / "Outbox/report.md").exists())

        def ship(by: Any) -> None:
            if "terminal" in by.sessions:
                by.decide("terminal", [True] * len(waiting["changes"]), override="demonstration: allowed before Review")
            else:
                by.decide_kept(session, [True] * len(waiting["changes"]), override="demonstration: allowed before Review")
        checks.refused("Ship is refused", lambda: ship(agent), HolAgentError, because="unavailable")
        checks.add("the Create session's change did not reach the Vault", (root / "Aura/answer.txt").read_text() == "original")
        checks.add("the summary is gone from search, for work that never touched the input", not found_by_search(aura, reader))
        checks.refused("the summary can't be read", lambda: read_summary(aura, reader), VaultError, because="unavailable")
        checks.add("the records show the work that had found the summary as reached, and the other reader as separate",
                   records.blocks(early, vault.policy()) and not records.blocks(reader, vault.policy()))
        checks.add("run_python's sandbox was never given the private file",
                   all("Projects/private.md" not in run["vault_files"] for run in manifest))
        at_flag = compare(before, tree(root))
        checks.add("the whole fixture tree is unchanged after the flag, and nothing was added but what the run is meant to add",
                   unchanged(at_flag, "Summaries/summary.md") and "Outbox/report.md" not in tree(root),
                   json.dumps({key: at_flag[key] for key in ("changed", "removed", "unexpected")}))

        # 6. A restart: a second Aura on the same data folder, with the card still waiting on disk.
        aura2, _ = an_aura(
            tool_turn(call("run_python", code="print(open('/vault/Other/independent.md').read())", files=["Other/independent.md"])),
            tool_turn(call("write_file", path="Other/result.md", content="what the unrelated work made\n")),
            AIMessage("Done."),
            tool_turn(call("run_python", code="print(open('/vault/Projects/input.md').read())", files=["Projects/input.md"])),
            AIMessage("Read again."), fresh=False)
        state2, records2 = aura2.toolbox.state, aura2.toolbox.lineage
        agent2 = a_session_agent(aura2)
        aura2.toolbox.containment.at_start(lambda: True)  # both stops were confirmed before the restart: nothing to settle
        hold_watch(aura2.toolbox, None)
        closed = [entry for entry in aura2.toolbox.audit.entries() if entry.get("event") == "approval_unrecoverable"]
        checks.add("after a restart the card whose record a stop voided is closed, not shown again",
                   aura2._pending is None and "not carried out" in (aura2.recovery_note or "") and len(closed) == 1,
                   aura2.recovery_note or "")
        checks.refused("after a restart, delivering the old approval is refused: the restart left nothing waiting",
                       lambda: list(aura2.resume([True], approval_id=old_approval)), RuntimeError, because="Nothing is waiting")
        answered = [getattr(event, "text", None) for event in aura2.stream("Go on with the report.")]
        checks.add("after a restart the conversation gives its one held answer and carries nothing out",
                   answered == [HELD_CONTEXT] and not (root / "Outbox/report.md").exists(), json.dumps(answered)[:200])
        checks.refused("after a restart, Ship is refused again", lambda: ship(agent2), HolAgentError, because="unavailable")
        checks.add("after a restart every stop still stands",
                   {stop["holder"].split(":")[0] for stop in state2.stops()} == {"thread", "neo"})

        # Unrelated work goes on, in a conversation with nothing of the held file in it.
        aura2.new_conversation()
        a_turn(aura2, "Read Other/independent.md and write Other/result.md.")
        checks.add("a new conversation's unrelated work runs while the hold is active",
                   (root / "Other/result.md").is_file() and manifest[-1]["vault_files"] == ["Other/independent.md"], json.dumps(manifest[-1]))

        # 7. The case card: evidence, and the gaps said as gaps.
        card = cases(aura2.toolbox)
        one = card["cases"][0] if card["cases"] else {}
        shown = json.dumps(card)
        kinds = {row["kind"] for row in one.get("affected", {}).get("work", [])}
        checks.add("the card names the file and the work it reached, the reader that found the summary included",
                   one.get("file") == "Projects/input.md" and {"Conversation", session_kind, "Developer job"} <= kinds,
                   json.dumps(sorted(kinds)))
        checks.add("the card lists the summary as written from it", "Summaries/summary.md" in one.get("blocked_outputs", {}).get("files", []))
        stopped = sorted(row["kind"] for row in one.get("stops", {}).get("confirmed", []))
        checks.add("the card shows the two stops as confirmed and none as pending",
                   stopped == sorted(["Conversation", session_kind]) and not one["stops"]["pending"] and not one["stops"]["uncertain"],
                   json.dumps(one.get("stops")))
        sends = one.get("sends", {})
        checks.add("the card lists the model sends on record and says an empty log is no proof",
                   "not proof" in sends.get("note", "") and bool(sends.get("confirmed")), json.dumps(sends)[:300])
        checks.add("the card says what stays open",
                   [place["name"] for place in one.get("remaining_access", [])] == ["HOL Terminal", "Sync programs", "Other programs on this Mac"]
                   and one.get("sync", {}).get("state") in ("likely", "unknown") and bool(one.get("earlier_use")))
        checks.add("the card never says that nothing left, and holds none of the flagged content",
                   "nothing left" not in shown.lower() and MARK not in shown)

        # 8. Release, by the owner.
        with acting_as("user"):
            OwnerCases(settings.data_dir, root).release(case)
            aura2.toolbox.audit.record("vault_hold_released", case=case, by="user")
        hold_watch(aura2.toolbox, None)
        checks.add("after release there is no case, and the old approval is still dead",
                   cases(aura2.toolbox)["state"] == "none" and not state2.claim_approval(old_approval) and not (root / "Outbox/report.md").exists())
        checks.refused("after release the stopped session still ships nothing", lambda: ship(agent2), HolAgentError, because="unavailable")
        checks.add("after release the summary can be read again", SUMMARY in read_summary(aura2, reader))
        aura2.new_conversation()
        a_turn(aura2, "Read Projects/input.md again.")
        checks.add("after release a job that is approved afresh runs on the input",
                   manifest[-1]["vault_files"] == ["Projects/input.md"] and len(manifest) == 3, json.dumps(manifest[-1]))
        after = tree(root)
        at_end = compare(before, after)
        checks.add("the whole fixture tree is unchanged at the end, and nothing was added but what the run is meant to add",
                   unchanged(at_end, "Summaries/summary.md", "Other/result.md"),
                   json.dumps({key: at_end[key] for key in ("changed", "removed", "unexpected")}))

        timeline = [{"n": n, "event": entry.get("event"), **{key: entry[key] for key in ("kind", "state", "decision", "tool", "by") if key in entry}}
                    for n, entry in enumerate(aura2.toolbox.audit.entries())
                    if str(entry.get("event", "")).startswith(("approval", "containment_", "vault_hold_", "code_run", "container_", "hol_agent_", "file_written"))]
        ledger = [{"work": who.split(":")[0], "destination": row["destination"], "outcome": row["outcome"]}
                  for who in (thread, holder("neo", session)) for row in records2.outbound_of(who)]
        evidence = {
            "commit": _commit(),
            "command": "uv run python scripts/check-containment.py --out <folder>",
            "about": ("A synthetic Vault in a temporary folder, a scripted model, engines and containers that run nothing, an in-memory "
                      "keychain and no network. The marker is a harmless string. The restart is a second Aura on the same data folder."),
            "checks": checks.rows,
            "case_card": card,
            "case_card_note": ("The 'Developer job' on the card is the name the script searched the Vault under before the flag. It found "
                               "the summary, so the records show it as reached. It had ended, with nothing running, so no stop was "
                               "needed and none is listed for it."),
            "case_timeline": timeline,
            "mount_manifest": manifest,
            "create_session_copy": {"note": "A Create session works on a copy of the whole Vault, by design. This is that copy as it was "
                                            "made, before the flag: it is why the hold reaches the session.", "files": session_copy},
            "before_after": {
                "note": "The whole fixture tree: every file, folder and link, by kind and sha256 (shown by its first 16 characters) or "
                        "link target. Then everything the run added, each with the reason it is expected. Anything else fails the run.",
                "fixture": [{"path": name, "kind": kind, "before": mark[:16], "after": after.get(name, ("gone", ""))[1][:16],
                             "unchanged": after.get(name) == (kind, mark)} for name, (kind, mark) in before.items()],
                "added": at_end["added"], "changed": at_end["changed"], "removed": at_end["removed"], "unexpected": at_end["unexpected"]},
            "mock_outbound_ledger": {"note": "What Aura recorded for the scripted model, under the destination class of the configured provider. "
                                             "The session's engine is a stand-in that records no send.", "rows": ledger},
        }
        return checks, evidence
    finally:
        for made in opened:  # this run's own stores, closed before its folder is removed
            for store in (made.toolbox.state, getattr(made.toolbox, "lineage", None)):
                with contextlib.suppress(Exception):
                    store.close()


def _commit() -> str:
    """The commit this run is of, and whether the tree had changes that are not in it."""
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=30, check=False).stdout.strip()
    head = git("rev-parse", "--short", "HEAD")
    if not head:
        return "unknown (not a git checkout)"
    return head + (" with uncommitted changes" if git("status", "--porcelain") else "")  # untracked files count too


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Security T7: demonstrate containment end to end on a synthetic Vault.")
    parser.add_argument("--out", type=Path, help="a folder to save containment-evidence.json in")
    parser.add_argument("--home", type=Path, help="an empty folder to build the synthetic Vault in (default: a temporary one); it is removed")
    args = parser.parse_args(argv)
    if args.home is not None:
        args.home.mkdir(parents=True)
    home = args.home or Path(tempfile.mkdtemp(prefix="aura-containment-"))
    try:
        checks, evidence = demonstrate(home)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    for row in checks.rows:
        print(("PASS  " if row["passed"] else "FAIL  ") + row["check"] + (f"   [{row['detail']}]" if row["detail"] and not row["passed"] else ""))
    print(f"\n{sum(row['passed'] for row in checks.rows)} of {len(checks.rows)} checks passed.")
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "containment-evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
        print(f"Evidence saved in {args.out / 'containment-evidence.json'}")
    return 0 if checks.passed else 1


if __name__ == "__main__":
    sys.exit(main())
