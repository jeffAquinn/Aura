"""Run one skill's own tests in its sandbox image, the way the Workshop's audit does, never on the host.

    uv run python scripts/skill-tests.py skills/best_practices

For writing a skill in skills/ (ticket T1 of best-practices-plan.md): skill code and its tests never
run on the host (CLAUDE.md). This hands test_skill.py to Aura's Sandbox: no network, a read-only
root, the skill folder mounted read-only at /skill, no Vault, a small /tmp, user nobody. A skill's
tests build any vault they need in /tmp. It approves, installs and deploys nothing: the Skills Inbox
and the Workshop's audit remain the only way a skill reaches Aura.

A skill with dependencies needs the image the Workshop builds for it, so it is left to the audit.
Exit 0 when every test passed, 1 when any failed or no result came back, 2 when the skill was refused.

A run is read by skills.read_test_results, the audit's own rule: a timeout, a crash, a second
result line or no tests at all is never a pass.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

from aura.audit import AuditLog
from aura.skills import TESTS, SkillError, load_manifest, read_test_results
from aura.tools.sandbox import Sandbox

IMAGE = "aura-sandbox:1"  # the base image: Python and nothing else, as a skill without dependencies runs
TIMEOUT = 120.0
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # what reaches the terminal: no escape sequences
_INVISIBLE = {"Cf", "Zl", "Zp"}  # bidi overrides, zero-width and line-separator characters (code review)


def shown(text: object) -> str:
    """Text from inside the container, safe to print: control characters (bar newline and tab) and
    invisible formatting characters escaped, so nothing hides, reorders or rewrites what is shown."""
    text = _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", str(text))
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in _INVISIBLE else c for c in text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="a skill folder, such as skills/best_practices")
    folder = parser.parse_args(argv).folder.resolve()
    try:
        manifest = load_manifest(folder)
    except (SkillError, OSError, SyntaxError, ValueError, RecursionError, MemoryError) as error:
        print(f"skill-tests: {folder.name} refused: {error}", file=sys.stderr)
        return 2
    if manifest["dependencies"]:
        print(f"skill-tests: {folder.name} has dependencies ({', '.join(manifest['dependencies'])}); its image "
              "is built by the Workshop's audit, so run its tests there.", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="aura-skill-tests-") as scratch:
        audit = AuditLog(Path(scratch) / "audit.jsonl")  # a developer run: kept out of Aura's own log
        sandbox = Sandbox(IMAGE, Path(scratch), TIMEOUT, audit)
        # The Workshop's own test harness, in the base image, which is local and never fetched.
        run = sandbox.run(TESTS, image=IMAGE, mounts=((folder, "/skill"),), vault=False, pull_never=True)
    results = read_test_results(run)
    failed = [r for r in results if r["status"] != "passed"]
    for result in results:
        print(f"{'ok' if result['status'] == 'passed' else 'FAILED'} {shown(result['name'])}")
    for result in failed:
        print(f"\n--- {shown(result['name'])}\n{shown(result.get('detail', ''))}")
    print(f"\n{folder.name}: {len(results) - len(failed)} passed, {len(failed)} failed (in {IMAGE}, no network)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
