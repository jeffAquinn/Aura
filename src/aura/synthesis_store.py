"""Private immutable packages. A directory has no authority without its audit anchor."""

import fcntl
import json
import os
import re
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from aura.intent_store import canonical, digest

LIMIT = 512 * 1024
STATES = ("candidate", "verified", "accepted", "superseded")


class Broken(ValueError):
    """A provenance check failed. Keep the bytes for inspection, never reuse them."""


def require(ok, reason="Broken package provenance"):
    if not ok:
        raise Broken(reason)


def read_file(path, limit=LIMIT):
    require(not path.is_symlink() and path.is_file(), "Missing or linked file")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, "File exceeds the verification limit")
    return data


class SynthesisStore:
    def __init__(self, records):
        self.project = records.project
        self.audit = records.audit
        self.root = records.root.parents[1] / "synthesis" / self.project

    @contextmanager
    def transaction(self):
        for folder in (self.root.parent, self.root):
            require(not folder.is_symlink())
            folder.mkdir(exist_ok=True, mode=0o700)
        with open(os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield Catalog(self)


def index_terms(meta):
    """Opaque lookup terms keep file names, goals and topic text out of the Observer."""
    fields = {"topic": meta["topics"], "root": meta["roots"], "source": list(meta["source_revisions"]),
              "ticket": meta["tickets"], "trace": [meta["Trace_ID"]], "workflow": [meta["workflow"]],
              "commit": [meta["commit"]], "kind": [meta["kind"]], "matrix": [meta["matrix"]],
              "parent": [p["id"] for p in meta["parents"]]}
    return sorted({digest([key, v]) for key, values in fields.items() for v in values if v})


class Catalog:
    """One verified view of the project under its lock. Rebuild indexes from anchors."""

    def __init__(self, store):
        self.store = store
        self.history = {}
        self.ledgers = {}
        self.approvals = defaultdict(list)
        self.ships = set()
        self.index = defaultdict(set)
        self.completed = set()

        def collect(e):
            if "prev" not in e:
                return
            if e.get("event") == "plan_ended" and e.get("complete") and e.get("state") == "complete":
                self.completed.add((e["plan"], e.get("recipe")))
            if e.get("event") == "hol_intent_bound":
                self.approvals[e["session"], e["workflow"]].append(e)
            if e.get("event") == "ledger_anchor":
                self.ledgers[e["session"], e["workflow"]] = e["sha256"]
            if e.get("event") == "hol_ship" and e.get("reviewed") and not e.get("override"):
                self.ships.add((e["session"], e["commit"]))
            if e.get("event") != "plan_synthesis_anchor" or e.get("project") != store.project:
                return
            key = e["package"]
            require(re.fullmatch("[0-9a-f]{64}", key))
            chain = self.history.setdefault(key, [])
            require(e["version"] == len(chain) + 1 <= len(STATES))
            if not chain:
                for term in e["terms"]:
                    self.index[term].add(key)
            chain.append({"project": store.project, "id": key, "version": e["version"], "digest": e["digest"]})

        require(store.audit.verify(seen=collect)["intact"], "Audit unavailable")

    def read(self, ref):
        key = ref["id"]
        chain = self.history.get(key)
        require(chain and type(ref["version"]) is int and 1 <= ref["version"] <= len(chain)
                and ref == chain[ref["version"] - 1], "Unknown package version")
        folder = self.store.root / key
        require(not folder.is_symlink())
        require({p.name for p in folder.iterdir() if p.name.isdecimal()}
                == {str(i) for i in range(1, len(chain) + 1)}, "Unanchored or missing version")
        previous = ""
        for anchor in chain[:ref["version"]]:
            directory = folder / str(anchor["version"])
            require(not directory.is_symlink())
            data = {}
            for name in ("manifest", "resolution", "evidence"):
                raw = read_file(directory / (name + ".json"))
                data[name] = json.loads(raw)
                require(canonical(data[name]) == raw)
            m = data["manifest"]
            require(digest(m) == anchor["digest"] and m["previous"] == previous
                    and m["schema"] == 1 and m["version"] == anchor["version"]
                    and m["id"] == key and m["project"] == self.store.project
                    and m["disposition"] == STATES[m["version"] - 1]
                    and m["hashes"] == {k: digest(data[k]) for k in ("resolution", "evidence")})
            previous = anchor["digest"]
        return data

    def append(self, metadata, resolution, evidence, state, decision):
        hashes = {"resolution": digest(resolution), "evidence": digest(evidence)}
        base = {**metadata, "schema": 1, "project": self.store.project, "hashes": hashes}
        key = digest(base)
        version = STATES.index(state) + 1
        chain = self.history.get(key, [])
        require(version <= len(chain) + 1, "Skipped disposition")
        previous = chain[version - 2]["digest"] if version > 1 else ""
        manifest = {**base, "id": key, "version": version, "previous": previous,
                    "disposition": state, "decision": decision}
        ref = {"project": self.store.project, "id": key, "version": version, "digest": digest(manifest)}
        if version <= len(chain):
            self.read(ref)
            return ref
        root = self.store.root / key
        require(not root.is_symlink())
        root.mkdir(mode=0o700, exist_ok=True)
        target = root / str(version)
        require(not target.exists() and not target.is_symlink(), "Unanchored package. Quarantine required.")
        with tempfile.TemporaryDirectory(dir=root) as temp:
            for name, obj in (("manifest", manifest), ("resolution", resolution), ("evidence", evidence)):
                data = canonical(obj)
                require(len(data) <= LIMIT, "Package too large")
                with (Path(temp) / (name + ".json")).open("xb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
            os.rename(temp, target)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        self.store.audit.record("plan_synthesis_anchor", project=self.store.project, package=key,
                                version=version, digest=ref["digest"], terms=index_terms(metadata) if version == 1 else [])
        self.history = Catalog(self.store).history
        self.read(ref)
        return ref
