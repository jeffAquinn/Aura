"""Read-only: is a packet ready to send to Aura? (retro, 2026-12-31)

    uv run python scripts/check-packet.py <file> [<file> ...]

Aura's review session reads a copy of the Vault, and the copier leaves out what it takes for
personal: a file by its name, and a file whose contents hold something shaped like a credential.
A 3,000-line diff was left out that way for one fake token in a test, and she reviewed the packet
without the code. A file Google Drive is still uploading is skipped too. And a clock time written
into a Status line from a guess was wrong three times in one day.

For each file it fails when:
  - the file isn't there, or is empty;
  - its name, its folder or its contents would be left out of Aura's copy (aura.personal_data);
  - Drive still holds a hard link on it (wait, and run this again);
  - it is in the Vault's specs folder or its _scratch and its twin in the other differs, or Drive
    still holds the twin (a file that is only in _scratch, such as a diff, needs no twin);
  - its Status paragraph names a time later than now.

It changes nothing. Exit 1 on any finding.
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from aura import personal_data
from aura.config import Settings

SPECS, SCRATCH = Path("Aura/docs/specs"), Path("_scratch")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
CLOCK = re.compile(r"(?<![\d:])(\d{1,2}:\d{2})(?![\d:])")
SLACK = timedelta(minutes=2)  # a packet written and checked in the same minute


def _vault() -> Path:
    return Settings.from_env().vault_dir.resolve()


def _twin(path: Path, vault: Path) -> Path | None:
    """The same file in the other of the Vault's two folders Aura reads, when `path` is in one of
    them. Anchored to the Vault: the repository's own docs/specs, or a _scratch elsewhere, has none."""
    if path.parent == vault / SPECS:
        return vault / SCRATCH / path.name
    if path.parent == vault / SCRATCH:
        return vault / SPECS / path.name
    return None


def later_than_now(text: str, now: datetime) -> list[str]:
    """Times in the Status paragraph that haven't happened yet. The paragraph runs from the line
    that begins "Status:" to the next empty line. Each date is paired with every clock time written
    after it and before the next date, however it is written: "2026-12-31 14:44", "2026-12-31
    (00:46)", "2026-12-26 (sent 01:42, answered 01:45)"."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("Status:")), None)
    if start is None:
        return []
    status = []
    for line in lines[start:]:
        if not line.strip():
            break
        status.append(line)
    paragraph = " ".join(status)
    days = list(DAY.finditer(paragraph))
    found = []
    for i, day in enumerate(days):
        until = days[i + 1].start() if i + 1 < len(days) else len(paragraph)
        for clock in CLOCK.findall(paragraph[day.end():until]):
            try:
                when = datetime.strptime(f"{day.group()} {clock}", "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            if when > now + SLACK:
                found.append(f"{day.group()} {clock}")
    return found


def problems(path: Path, now: datetime | None = None, vault: Path | None = None) -> list[str]:
    now = now or datetime.now()
    vault = (vault or _vault()).resolve()
    path = path.expanduser().resolve()  # as typed it may be a bare name, which says nothing of its folder
    if not path.is_file():
        return ["it isn't there"]
    found = []
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        found.append("it is empty")
    # As Aura's copier judges it: by its place in the Vault, folder and all, where it is in the Vault.
    rel = path.relative_to(vault).as_posix() if path.is_relative_to(vault) else path.name
    if why := personal_data.personal_path(rel):
        found.append(f"its name or its folder would be left out of Aura's copy ({why})")
    elif why := personal_data.personal_file(path, rel):
        found.append(f"its contents would be left out of Aura's copy ({why}): find the line and split or remove it")
    if path.stat().st_nlink > 1:
        found.append("Google Drive still holds a link on it: wait for the upload, then check again")
    twin = _twin(path, vault)
    if twin is not None and (path.parent == vault / SPECS or twin.is_file()):
        if not twin.is_file():
            found.append(f"it has no copy at {twin}")
        else:
            if twin.read_bytes() != path.read_bytes():
                found.append(f"it differs from {twin}")
            if twin.stat().st_nlink > 1:  # the copy Aura reads may be the other one
                found.append(f"Google Drive still holds a link on its copy at {twin}: wait for the upload, then check again")
    for stamp in later_than_now(text, now):
        found.append(f"its Status line says {stamp}, which is later than now ({now:%Y-%m-%d %H:%M}): run `date`")
    return found


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    bad = 0
    for name in argv:
        path = Path(name).expanduser().resolve()
        found = problems(path)
        bad += bool(found)
        print(f"{'NOT READY' if found else 'ready'}  {path}")
        for line in found:
            print(f"    {line}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
