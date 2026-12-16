"""Write or check the code packets for specs in the Vault (ticket F3 of sop-md-audit.md).

    uv run python scripts/spec-packets.py            # write the packets whose quotes changed, from HEAD
    uv run python scripts/spec-packets.py --check    # compare each packet's quotes with its own commit

A packet quotes committed code only: it is read with `git show <commit>:<path>`, never from the
working tree. `--check` exits 1 when a quote differs from the repository at the commit it names, and
only reports a packet that is behind HEAD; with `--strict`, which `verify.sh` uses, being behind fails
too. "Behind" compares with committed code, so a change still in the working tree doesn't fail it: the
packet is written again after the commit, and the next verify checks that it was.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from aura import spec_packets

REPO = Path(__file__).resolve().parent.parent
VAULT = Path.home() / "Documents" / "Aura_Vault"


def git(*args: str) -> str:
    done = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise OSError(done.stderr.strip()[:200])
    return done.stdout


def in_history(commit: str, head: str) -> bool:
    """Whether `commit` is `head` or behind it: git still reads a commit that never landed."""
    return subprocess.run(["git", "-C", str(REPO), "merge-base", "--is-ancestor", commit, head],
                          capture_output=True, check=False).returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--specs", type=Path, default=VAULT / "Aura" / "docs" / "specs")
    parser.add_argument("--copy-to", type=Path, default=VAULT / "_scratch")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--strict", action="store_true", help="with --check: a packet behind HEAD fails too")
    args = parser.parse_args()
    head = git("rev-parse", "--short", "HEAD").strip()
    packets = spec_packets.load(git("show", f"{head}:docs/spec-packets.toml"))
    failed = False
    for packet in packets:
        target = args.specs / packet.file
        if args.check:
            if not target.is_file():
                print(f"missing: {packet.file}")
                failed = True
                continue
            text = target.read_text(encoding="utf-8")
            problems = spec_packets.check(text, lambda commit, path: git("show", f"{commit}:{path}"))
            for problem in problems:
                print(f"WRONG {packet.file}: {problem}")
            failed = failed or bool(problems)
            behind = spec_packets.stale(packet, text, lambda path: git("show", f"{head}:{path}"))
            if behind and not problems:
                print(f"{'BEHIND' if args.strict else 'ok, but behind'} {head}: {packet.file} ({', '.join(behind)}). "
                      "Write it again: uv run python scripts/spec-packets.py")
                failed = failed or args.strict
            else:
                print(f"{'ok' if not problems else 'WRONG'}: {packet.file}")
            continue
        # A packet cut mid-character reads as changed, so it is written again, never a crash here.
        old = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
        kept = spec_packets.keeps(packet, old, lambda commit, path: git("show", f"{commit}:{path}"), head,
                                  lambda commit: in_history(commit, head))
        text = old if kept else spec_packets.render(packet, lambda path: git("show", f"{head}:{path}"), head)
        for folder in (args.specs, args.copy_to):
            if folder.is_dir():
                (folder / packet.file).write_text(text, encoding="utf-8")
        print(f"kept {packet.file}: its quotes haven't changed" if kept
              else f"wrote {packet.file} at {head} ({len(text):,} characters)")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, spec_packets.PacketError) as error:
        print(f"spec-packets: {error}", file=sys.stderr)
        raise SystemExit(2) from error
