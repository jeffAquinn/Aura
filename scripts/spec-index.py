"""Write INDEX.md for the specs folder in the Vault (ticket F1 of sop-md-audit.md), with a copy in the
Vault's _scratch folder, which Aura's whole-Vault reviews read. Run it after adding or changing a spec:

    uv run python scripts/spec-index.py            # write both copies and list the files over one read
    uv run python scripts/spec-index.py --print    # print the index and write nothing
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date
from pathlib import Path

from aura import spec_index

REPO = Path(__file__).resolve().parent.parent
VAULT = Path.home() / "Documents" / "Aura_Vault"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--specs", type=Path, default=VAULT / "Aura" / "docs" / "specs")
    parser.add_argument("--copy-to", type=Path, default=VAULT / "_scratch")
    parser.add_argument("--print", action="store_true", dest="show")
    args = parser.parse_args()
    if not args.specs.is_dir():
        print(f"No specs folder at {args.specs}.", file=sys.stderr)
        return 2
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                          check=False)
    text = spec_index.render(args.specs, date.today(), head.stdout.strip() or "unknown", other=args.copy_to)
    if args.show:
        print(text, end="")
        return 0
    if len(text) > spec_index.ONE_READ:
        print(f"The index is {len(text):,} characters, more than one read ({spec_index.ONE_READ:,}).", file=sys.stderr)
        return 1
    for folder in (args.specs, args.copy_to):
        if folder.is_dir():
            (folder / spec_index.INDEX).write_text(text, encoding="utf-8")
            print(f"wrote {folder / spec_index.INDEX} ({len(text):,} characters)")
    for name, characters in spec_index.over_one_read(args.specs):
        print(f"over one read: {name} ({characters:,} characters)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
