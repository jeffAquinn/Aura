"""Write INDEX.md for the specs folder in the Vault (ticket F1 of sop-md-audit.md), with a copy in the
Vault's _scratch folder, which Aura's whole-Vault reviews read. Run it after adding or changing a spec:

    uv run python scripts/spec-index.py            # write both copies and list the files over one read
    uv run python scripts/spec-index.py --print    # print the index and write nothing

It exits 1 when a file is over one read and can't be given section rows (no headings, or a section
longer than a read): that file has to be split.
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
    if len(text) > spec_index.INDEX_LIMIT:
        print(f"The index is {len(text):,} characters, more than its limit ({spec_index.INDEX_LIMIT:,}).", file=sys.stderr)
        return 1
    for folder in (args.specs, args.copy_to):
        if folder.is_dir():
            (folder / spec_index.INDEX).write_text(text, encoding="utf-8")
            print(f"wrote {folder / spec_index.INDEX} ({len(text):,} characters)")
    stuck = spec_index.unindexable(args.specs)
    for name, characters in spec_index.over_one_read(args.specs):
        print(f"over one read: {name} ({characters:,} characters)"
              + (": NO SECTION ROWS POSSIBLE, split it or give it headings" if name in stuck else ", sections listed"))
    return 1 if stuck else 0  # F2: one read, or a row per section; anything else fails


if __name__ == "__main__":
    raise SystemExit(main())
