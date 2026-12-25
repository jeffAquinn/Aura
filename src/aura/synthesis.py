"""Private evidence library. No model tools, external publication or execution authority."""

import hashlib
import json

from aura import cfo
from aura.integrity import approved_intent
from aura.intent_store import IntentRevised, digest, file_identity
from aura.neo_agents import REVIEW_CHAIN, USER
from aura.neo_intent import in_scope
from aura.neo_workflow import workspace_snapshot
from aura.ship_records import ShipRecords
from aura.synthesis_store import (
    STATES,
    Broken,
    SynthesisStore,
    index_terms,
    read_file,
    require,
)
from aura.tools.vault import VaultError

ERRORS = (OSError, ValueError, KeyError, TypeError, RecursionError, VaultError)
VERSION = "aura-intent-v1"


class Reconcile(ValueError):
    """The user's objective or a cited source changed."""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _texts(items, limit):
    require(isinstance(items, (tuple, list)) and len(items) <= 16)
    require(all(isinstance(i, str) and 0 < len(i.strip()) <= limit for i in items))
    return sorted(set(items))


def _checks(ledger, snapshot):
    rows = []
    for t in ledger.tickets.values():
        require(t.stage == "passed" and not t.override)
        verdicts = ledger.verdicts(t)
        require(set(verdicts) == set(REVIEW_CHAIN) and all(v.status == "PASS" for v in verdicts.values()))
        final = next(e for e in reversed(ledger.evidence) if e.ticket == t.id and e.kind == "check")
        require(final.stage == "ship" and final.snapshot == snapshot
                and final.status == "passed" and final.command == t.check)
        rows.append({"ticket": t.id, "command": t.check, "final": final.id,
                     "constraints": t.intent["constraints"], "scope": t.scope,
                     "verdicts": {a: {"id": v.id, "snapshot": v.snapshot, "status": v.status}
                                  for a, v in verdicts.items()}})
    require(rows)
    return rows


def recipe_evidence(plan):
    """Only previously executed, checked reads. Never preserve a tool result or executable command."""
    if not (plan.intent and plan.intent.get("routing") and plan.state == "complete"
            and plan.criteria and all(s.tool == "read_file" and s.evidence and s.check_status == "passed"
                                      and s.outcome == "done" for s in plan.steps.values())):
        return None
    steps = [{"does": s.does, "done_when": s.done_when, "tool": s.tool, "check": s.check,
              "after": [int(a[1:]) for a in s.after], "covers": plan.intent["coverage"][s.id]}
             for s in plan.steps.values()]
    return {"plan": plan.id, "approval": plan.intent["ticket"], "goal": plan.goal, "steps": steps,
            "criteria": plan.criteria, "checks": [s.evidence for s in plan.steps.values()]}


class Synthesis:
    def __init__(self, records, vault):
        require(records.project == digest(str(vault.root))[:24], "Wrong Vault")
        self.records, self.vault = records, vault
        self.store = SynthesisStore(records)
        self.data = self.store.root.parents[1]

    def _source(self, name):
        require(cfo.safe(name) and self.vault.resolve(name) == self.vault.root / name, "Invalid source")
        return self.vault.root / name

    def _fingerprint(self, name):
        path = self._source(name)
        if not path.exists():
            return "absent"
        return "directory" if path.is_dir() else _sha(read_file(path, 16 * 1024 * 1024))

    def _submit(self, ref, kind, topics, evidence, sources, parents=(), workflow="", tickets=(), commit=""):
        record = self.records.current(ref)
        result = record["resolution"]
        require(result["status"] == "resolved" and result["Trace_ID"] == ref["trace"]
                and result["revision"] == ref["revision"])
        require(set(ref) == {"trace", "project", "revision", "digest"})
        require(0 < len(sources) <= 64 and len(parents) <= 8)
        require(len({p["id"] for p in parents}) == len(parents))
        meta = {"kind": kind, "reference": ref, "Trace_ID": ref["trace"], "revision": ref["revision"],
                "matrix": digest(result["Resolution_Matrix"]), "topics": _texts(topics, 80),
                "roots": sorted(r["id"] for r in result["Root_Intent_Map"]),
                "parents": sorted(parents, key=lambda p: p["id"]), "source_revisions": sources,
                "compatible": [VERSION], "workflow": workflow, "tickets": list(tickets), "commit": commit}
        require(meta["topics"] and self.records.audit.masker.mask_value(meta) == meta, "Unsafe metadata")
        with self.store.transaction() as catalog:
            seen = set()
            for parent in parents:
                self._validate(catalog, parent, ref, seen=seen, ancestors=("candidate",))
            require(len(seen) < 48, "Too many parents")
            return catalog.append(meta, record, self.records.audit.masker.mask_value(evidence),
                                  "candidate", "submitted")

    def research(self, ref, *, topics, finding, kind, citations, counterevidence=(), parents=()):
        """Host-only submission. Cite an exact, short passage from each named local source."""
        require(kind in {"observation", "analogy", "hypothesis", "counterevidence"})
        require(isinstance(citations, dict) and 1 <= len(citations) <= 16)
        record = self.records.current(ref)
        require(record["resolution"]["status"] == "resolved", "Resolve intent before reading sources")
        for row in record["resolution"]["Resolution_Matrix"]:
            if row["exclusion"]:
                guard = row["predicate"]
                require(guard.get("op") == "forbid" and guard.get("tool")
                        and guard["tool"] != "read_file", "Unresolved or prohibited read")
        allowed = cfo.paths(record["sources"]["target"])
        require(set(citations) <= allowed, "Citation outside the objective")
        require(kind != "analogy" or set(citations) == allowed, "Cite all sources of an analogy")
        sources = {}
        for name, quote in citations.items():
            _texts([quote], 2000)
            raw = read_file(self._source(name))
            require(quote in raw.decode("utf-8"), "Citation not found")
            sources[name] = _sha(raw)
        evidence = {"kind": kind, "finding": _texts([finding], 4000)[0], "citations": citations,
                    "counterevidence": _texts(counterevidence, 2000)}
        return self._submit(ref, "research", topics, evidence, sources, parents)

    def completed_plan(self, policy, plan, evidence):
        policy.check_active(plan)
        require(recipe_evidence(plan) == evidence and evidence)
        require(self.records.audit.masker.mask_value(evidence) == evidence, "Cannot replay masked steps")
        sources = plan.intent["inputs"]
        require(not policy.stale(plan))
        candidate = self._submit(plan.intent["reference"], "recipe", ["read_file"], evidence, sources,
                                 workflow=plan.id)
        return self.verify(candidate)

    def recipes(self, record, limit):
        """Exact goal, context and obligations only. Planner still applies the current policy."""
        from aura.path_planner import Path

        if limit <= 0 or not self.store.root.exists():
            return
        matrix = digest(record["resolution"]["Resolution_Matrix"])
        for ref in self.find(kind="recipe", state="accepted", matrix=matrix):
            try:
                package = self.reuse(ref)
            except ERRORS:
                continue
            old = package["resolution"]
            if old["sources"] != record["sources"] or any(
                old["resolution"][k] != record["resolution"][k] for k in ("Root_Intent_Map", "Nested_Whys")
            ):
                continue
            e = package["evidence"]
            yield Path(e["goal"], "", e["criteria"], e["steps"], source="model"), ref
            limit -= 1
            if not limit:
                return

    def reviewed_ship(self, neo, ledger, work, changes, commit, snapshot):
        """Capture only the user's fully reviewed Ship, after the ordinary Ship gates."""
        neo.verify_ledger(ledger)
        require(ledger.stage == "learn" and ledger.intent and ledger.intent["reference"])
        checks = _checks(ledger, snapshot)
        scope = [p for t in ledger.tickets.values() for p in t.scope]
        sources = {}
        for change in changes:
            require(in_scope(change.path, scope))
            stamp = self._fingerprint(change.path)
            if change.kind in ("create", "modify"):
                require(cfo.safe(change.source) and (work / change.source).resolve() == work.resolve() / change.source)
                require(stamp == _sha(read_file(work / change.source, 16 * 1024 * 1024)))
            else:
                require(stamp == ("directory" if change.kind == "create_folder" else "absent"))
            sources[change.path] = stamp
        require(workspace_snapshot(work) == snapshot)
        evidence = {"session": ledger.path.parent.name, "plan": ledger.intent["plan"],
                    "snapshot": snapshot, "checks": checks, "link": ledger.event_link()}
        item = self._submit(ledger.intent["reference"], "code", ["ship"], evidence, sources,
                            workflow=ledger.id, tickets=ledger.tickets, commit=commit)
        return self._advance(self.verify(item), "accepted", "reviewed user Ship")

    def _check_ship(self, catalog, m, e):
        session, commit, workflow = e["session"], m["commit"], m["workflow"]
        require((session, commit) in catalog.ships and cfo.safe(session) and "/" not in session)
        if commit:
            ship = ShipRecords(self.data / "ships.json").all()[commit]
            require(ship["session"] == session and ship["reviewed"] and not ship["override"]
                    and ship["snapshot"] == e["snapshot"] and ship["intent"] == e["link"]
                    and ship["approved_by"] == USER and set(ship["tickets"]) == set(m["tickets"]))
        anchor = catalog.ledgers[session, workflow]
        for name in ("hol-sessions", "hol-workflows"):
            folder = self.data / name / session
            require(not folder.is_symlink() and not folder.parent.is_symlink())
            for path in folder.glob("workflow*.json"):
                raw = read_file(path, 16 * 1024 * 1024)
                if _sha(raw) != anchor:
                    continue
                state = json.loads(raw)
                require(approved_intent(catalog.approvals[session, workflow], digest(state["intent"]), e["plan"]))
                require(state["id"] == workflow and state["intent"]["plan"] == e["plan"]
                        and state["intent"]["reference"] == m["reference"]
                        and any(x["stage"] == "ship" and x["status"] == "shipped"
                                and x["snapshot"] == e["snapshot"] for x in state["evidence"]))
                return
        raise Broken("Missing or changed workflow")

    def _validate(self, catalog, item, expected=None, *, seen=None, ancestors=(), state="accepted"):
        if seen is None:
            seen = set()
        require(len(ancestors) <= 6 and (item["id"] in seen or len(seen) < 48), "Package graph exceeds limits")
        require(item["id"] not in ancestors, "Cyclic provenance")
        package = catalog.read(item)
        m = package["manifest"]
        require(m["disposition"] == state and VERSION in m["compatible"])
        if catalog.history[item["id"]][-1] != item:
            raise Reconcile("Package superseded")
        ref = m["reference"]
        if expected and ref != expected:
            raise Reconcile("Reconcile inherited constraints")
        if item["id"] in seen:
            return package
        seen.add(item["id"])
        try:
            current = self.records.current(ref)
        except IntentRevised as error:
            raise Reconcile("Reconcile the changed intent") from error
        require(current == package["resolution"] and digest(current["resolution"]["Resolution_Matrix"]) == m["matrix"])
        for name, stamp in m["source_revisions"].items():
            actual = file_identity(self._source(name)) if m["kind"] == "recipe" else self._fingerprint(name)
            if actual != stamp:
                raise Reconcile("Source changed. Review dependent packages.")
        if m["kind"] == "recipe":
            require((m["workflow"], digest(package["evidence"])) in catalog.completed)
        if m["kind"] == "code":
            self._check_ship(catalog, m, package["evidence"])
        for parent in m["parents"]:
            self._validate(catalog, parent, ref, seen=seen, ancestors=(*ancestors, item["id"]))
        return package

    def _advance(self, item, state, decision):
        with self.store.transaction() as catalog:
            package = catalog.read(item)
            m = package["manifest"]
            require(m["version"] == STATES.index(state), "Invalid transition")
            chain = catalog.history[item["id"]]
            if state == "verified" and len(chain) == 3:
                self._validate(catalog, chain[-1])
                return chain[1]
            if len(chain) == item["version"] + 1:
                self._validate(catalog, chain[-1], state=state)
                return chain[-1]
            self._validate(catalog, item, state=m["disposition"])
            meta = {k: v for k, v in m.items() if k not in
                    ("id", "version", "previous", "disposition", "decision", "hashes", "schema", "project")}
            return catalog.append(meta, package["resolution"], package["evidence"], state, decision)

    def verify(self, candidate):
        return self._advance(candidate, "verified", "checked sources")

    def accept(self, verified, *, confirmation):
        """Trusted human action on the exact inspected version. Never register as a tool."""
        require(confirmation == verified["digest"], "Confirm the verified version")
        return self._advance(verified, "accepted", "explicit user acceptance")

    def supersede(self, accepted):
        return self._advance(accepted, "superseded", "retired")

    def inspect(self, item):
        with self.store.transaction() as catalog:
            return catalog.read(item)

    def reuse(self, item):
        with self.store.transaction() as catalog:
            return self._validate(catalog, item)

    def status(self, item):
        try:
            with self.store.transaction() as catalog:
                state = catalog.read(item)["manifest"]["disposition"]
                if catalog.history[item["id"]][-1] != item:
                    return "superseded"
                self._validate(catalog, item, state=state)
                return state
        except Reconcile:
            return "reconciliation"
        except ERRORS:
            return "quarantined"

    def find(self, *, state=None, **filters):
        """Select pinned references only. Revalidate before trusting any result."""
        require(filters.keys() <= {"topic", "root", "trace", "workflow", "ticket", "source", "commit",
                                   "kind", "matrix", "parent"})
        with self.store.transaction() as catalog:
            terms = {digest([key, value]) for key, value in filters.items()}
            keys = set(catalog.history)
            for term in terms:
                keys &= catalog.index[term]
            if not state and not filters:
                # Operators must also see anchored IDs with corrupt or missing files.
                return [catalog.history[key][-1] for key in sorted(keys)]
            matches = []
            for key in sorted(keys):
                item = catalog.history[key][-1]
                try:
                    m = catalog.read(item)["manifest"]
                    if (not state or state == m["disposition"]) and terms.issubset(index_terms(m)):
                        matches.append(item)
                except ERRORS:
                    continue
            return matches

    def dependents(self, source):
        with self.store.transaction() as catalog:
            affected = set()
            todo = list(catalog.index[digest(["source", source])])
            while todo:
                key = todo.pop()
                if key not in affected:
                    affected.add(key)
                    todo.extend(catalog.index[digest(["parent", key])])
            return [catalog.history[key][-1] for key in sorted(affected)]

    def markdown(self, item):
        """A preview only. No Vault mutation or approval is performed here."""
        package = self.reuse(item)
        m, e = package["manifest"], package["evidence"]
        lines = ["# " + ", ".join(m["topics"]), "", f"Accepted {m['kind']} · revision {m['revision']}",
                 "", "## Purpose"]
        result = package["resolution"]["resolution"]
        lines += [n["text"] for n in result["Nested_Whys"] if n["id"] in m["roots"]]
        if m["kind"] == "research":
            lines += ["", "## " + e["kind"].capitalize(), e["finding"], "", "## Citations"]
            lines += [f"- {name} — {quote}" for name, quote in e["citations"].items()]
            if e["counterevidence"]:
                lines += ["", "## Counterevidence", *e["counterevidence"]]
        else:
            lines += ["", "## Verification", f"Workflow {m['workflow']}", f"Plan {e['plan']}"]
            if m["commit"]:
                lines.append(f"Commit {m['commit']}")
            if m["kind"] == "code":
                lines += [f"- {row['ticket']} · {row['final']} passed" for row in e["checks"]]
        if m["parents"]:
            lines += ["", "## Supporting packages"]
            lines += [f"- {p['id']} · version {p['version']}" for p in m["parents"]]
        lines += ["", f"Trace {m['Trace_ID']}", f"Package {item['digest']}"]
        return "\n".join(lines) + "\n"


def main():
    """Local operator only. No listener, model endpoint or tool registration."""
    import argparse
    import sys

    from aura.audit import AuditLog
    from aura.config import Settings
    from aura.intent_store import IntentStore
    from aura.tools.vault import Vault

    parser = argparse.ArgumentParser(description="Review private Aura Synthesis packages locally.")
    parser.add_argument("action", choices=["find", "inspect", "research", "verify", "accept",
                                           "supersede", "markdown", "dependents"])
    parser.add_argument("id", nargs="?", help="Full package ID from find")
    parser.add_argument("--confirm", help="Exact inspected version digest for accept or supersede")
    parser.add_argument("--source", help="Vault-relative source for dependents")
    args = parser.parse_args()
    settings = Settings.from_env()
    if problem := settings.start_problem():  # off the Mac: the wrong disk, or no store for Aura's keys
        parser.error(problem)
    audit = AuditLog(settings.audit_log)
    vault = Vault(settings.vault_dir, audit)
    lib = Synthesis(IntentStore(settings.data_dir, digest(str(vault.root))[:24], audit), vault)
    try:
        if args.action == "research":
            from aura.masking import Masker
            from aura.secrets import Secrets

            audit.masker = Masker.for_secrets(Secrets())
            raw = sys.stdin.buffer.read(65537)
            require(len(raw) <= 65536, "Submission too large")
            payload = json.loads(raw)
            result = lib.research(**payload)
        elif args.action in {"find", "dependents"}:
            if args.action == "dependents" and not args.source:
                parser.error("dependents needs --source")
            items = lib.find() if args.action == "find" else lib.dependents(args.source)
            result = [{**item, "status": lib.status(item)} for item in items]
        else:
            with lib.store.transaction() as catalog:
                item = catalog.history[args.id][-1]
            if args.action == "inspect":
                result = {"reference": item, "status": lib.status(item), **lib.inspect(item)}
            elif args.action == "markdown":
                print(lib.markdown(item), end="")
                return
            elif args.action == "verify":
                result = lib.verify(item)
            elif args.action == "accept":
                result = lib.accept(item, confirmation=args.confirm)
            else:
                require(args.confirm == item["digest"], "Confirm the exact package")
                result = lib.supersede(item)
        print(json.dumps(result, indent=2))
    except ERRORS as error:
        parser.error(f"Cannot complete {args.action} ({type(error).__name__}). Check the ID, version and sources.")


if __name__ == "__main__":
    main()
