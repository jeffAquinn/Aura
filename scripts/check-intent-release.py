"""Replay synthetic Phase 7 cases in the installed offline Workshop image."""

import argparse
import json
from pathlib import Path
from time import perf_counter
from uuid import UUID

from aura.audit import AuditLog
from aura.config import Settings
from aura.intent import latency_passes, resolve
from aura.intent_store import IntentStore
from aura.skills import SkillManager
from aura.tools.sandbox import Sandbox

CASES = [
    ("Create a public API that responds in under 100 ms.", "needs_clarification"),
    ("Create a public API that responds in under 100 ms at p95 and 50 requests/s so that previews stay responsive",
     "resolved"),
    ("Keep every record private and let anyone read every record.", "conflict"),
    ("Use open-source encryption so that records remain private", "resolved"),
    ("Guarantee zero network delay between continents.", "needs_clarification"),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New private evidence directory outside the Vault")
    root = parser.parse_args().output.resolve()
    settings = Settings.from_env()
    if root.is_relative_to(settings.vault_dir.resolve()):
        parser.error("Use a temporary directory outside the Vault")
    root.mkdir(mode=0o700)
    audit = AuditLog(root / "audit.jsonl")
    sandbox = Sandbox(settings.sandbox_image, root, settings.sandbox_timeout, audit)
    manager = SkillManager(settings.skills_dir, settings.data_dir, sandbox, audit, vault_dir=settings.vault_dir)
    skill = next((s for s in manager.loaded() if s.name == "resolve_why"), None)
    if not skill or skill.manifest["permissions"] != {"network": False, "vault": "none"}:
        raise SystemExit("Enable the approved offline resolve_why skill in Workshop.")
    image = manager.approvals()[skill.name]["image"]
    checks = manager.run_tests(skill.path, image, skill.digest)
    (root / "workshop.json").write_text(json.dumps(checks, indent=2))
    if not checks or any(c["status"] != "passed" for c in checks):
        raise SystemExit(f"Workshop tests failed. See {root / 'workshop.json'}")
    print(f"{len(checks)} Workshop checks passed")
    store = IntentStore(root, "release", audit)
    fixtures = Path(__file__).resolve().parents[1] / "tests/fixtures/intent/release.json"
    samples = json.loads(fixtures.read_text())
    results = []
    for number, (target, expected) in enumerate(CASES, 1):
        start = perf_counter()
        record = resolve(manager, target, trace=str(UUID(int=number)))
        elapsed = round((perf_counter() - start) * 1000, 1)
        ref = store.save(record)
        actual = store.current(ref)["resolution"]["status"]
        path = store.root / ref["trace"] / "1.json"
        result = {"expected": expected, "actual": actual, "reference": ref, "evidence": str(path), "ms": elapsed}
        results.append(result)
        print(json.dumps(result))
        if actual != expected or record != samples[number - 1]:
            raise SystemExit("Unexpected resolution. Compare the archived evidence with the test fixture.")
        if number == 2:
            conditions = {"percentile": 95, "requests_per_second": 50}
            if not latency_passes(record, **conditions, milliseconds=99.9) or latency_passes(
                record, **conditions, milliseconds=100
            ):
                raise SystemExit("The strict boundary failed")
    (root / "release.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
