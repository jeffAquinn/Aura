"""Write or check the read-only mirror of Aura's source in the Vault (ticket F4 of sop-md-audit.md).

    uv run python scripts/source-mirror.py            # rewrite Aura_Vault/Aura_Source from the commit at HEAD
    uv run python scripts/source-mirror.py --check    # exit 1 unless the mirror is exactly that commit

Only committed files are mirrored, read from git, never from the working tree. `scripts/after-commit.sh`
runs this after each commit, and `verify.sh` runs the check.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from aura import source_mirror
from aura.tools.vault import SOURCE_MIRROR

REPO = Path(__file__).resolve().parent.parent
VAULT = Path.home() / "Documents" / "Aura_Vault"


def git(*args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, check=False)
    if done.returncode != 0:
        raise OSError(done.stderr.decode("utf-8", "replace").strip()[:200])
    return done.stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--vault", type=Path, default=VAULT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.vault.is_dir():
        print(f"No Vault at {args.vault}.", file=sys.stderr)
        return 2
    target = args.vault / SOURCE_MIRROR
    commit = git("rev-parse", "HEAD").decode().strip()  # the full hash: a short one changes length as objects grow
    tracked, links = source_mirror.parse_tree(git("ls-tree", "-r", "-l", "-z", "HEAD").decode("utf-8"))
    if args.check:
        problems = source_mirror.check(target, tracked, commit)
        for problem in problems[:25]:
            print(f"MIRROR {problem}")
        print(f"{'ok' if not problems else 'BEHIND OR WRONG'}: {SOURCE_MIRROR} at {commit}"
              + ("" if not problems else ". Write it again: uv run python scripts/source-mirror.py"))
        return 1 if problems else 0
    date = git("show", "-s", "--format=%cs", "HEAD").decode().strip()
    with subprocess.Popen(["git", "-C", str(REPO), "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as batch:  # one git process for every file

        def read(item: source_mirror.Tracked) -> bytes:
            batch.stdin.write(item.blob.encode() + b"\n")
            batch.stdin.flush()
            header = batch.stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob":
                raise OSError(f"git couldn't give {item.path}")
            data = batch.stdout.read(int(header[2]))
            batch.stdout.read(1)  # the newline after the content
            return data

        copied, skipped = source_mirror.write(target, tracked, read, commit, date, links)
        batch.stdin.close()
    print(f"wrote {target} at {commit}: {copied:,} files" + (f", {skipped} over the size limit left out" if skipped else ""))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, source_mirror.MirrorError) as error:
        print(f"source-mirror: {error}", file=sys.stderr)
        raise SystemExit(2) from error
