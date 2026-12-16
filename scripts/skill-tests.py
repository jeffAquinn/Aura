"""Run one skill's own tests in its sandbox image, the way the Workshop's audit does, never on the host.

    uv run python scripts/skill-tests.py skills/best_practices

For writing a skill in skills/ (ticket T1 of best-practices-plan.md): skill code and its tests never
run on the host (CLAUDE.md). This hands test_skill.py to Aura's Sandbox: no network, a read-only
root, the skill folder mounted read-only at /skill, no Vault, a small /tmp, user nobody. A skill's
tests build any vault they need in /tmp. It approves, installs and deploys nothing: the Skills Inbox
and the Workshop's audit remain the only way a skill reaches Aura.

A skill with dependencies needs the image the Workshop builds for it, so it is left to the audit.
Exit 0 when every test passed, 1 when any failed or no result came back, 2 when the skill was refused.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from aura.audit import AuditLog
from aura.skills import SkillError, SkillManager, load_manifest
from aura.tools.sandbox import Sandbox

IMAGE = "aura-sandbox:1"  # the base image: Python and nothing else, as a skill without dependencies runs
TIMEOUT = 120.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="a skill folder, such as skills/best_practices")
    folder = parser.parse_args(argv).folder.resolve()
    try:
        manifest = load_manifest(folder)
    except (SkillError, OSError, SyntaxError) as error:
        print(f"skill-tests: {folder.name} refused: {error}", file=sys.stderr)
        return 2
    if manifest["dependencies"]:
        print(f"skill-tests: {folder.name} has dependencies ({', '.join(manifest['dependencies'])}); its image "
              "is built by the Workshop's audit, so run its tests there.", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="aura-skill-tests-") as scratch:
        audit = AuditLog(Path(scratch) / "audit.jsonl")  # a developer run: kept out of Aura's own log
        sandbox = Sandbox(IMAGE, Path(scratch), TIMEOUT, audit)
        manager = SkillManager(Path(scratch) / "skills", Path(scratch), sandbox, audit)
        original = sandbox.run
        sandbox.run = lambda code, **kw: original(code, **{**kw, "pull_never": True})  # a local image, never fetched
        results = manager.run_tests(folder, IMAGE, vault=False)
    failed = [r for r in results if r["status"] != "passed"]
    for result in results:
        print(f"{'ok' if result['status'] == 'passed' else 'FAILED'} {result['name']}")
    for result in failed:
        print(f"\n--- {result['name']}\n{result['detail']}")
    print(f"\n{folder.name}: {len(results) - len(failed)} passed, {len(failed)} failed (in {IMAGE}, no network)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
