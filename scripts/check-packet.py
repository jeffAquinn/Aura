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
  - it is a link or sits behind one, or a name on its way is hidden: her copier takes neither;
  - Drive still holds a hard link on it (wait, and run this again);
  - it is in the Vault's specs folder or its _scratch and its twin in the other differs, or Drive
    still holds the twin (a file that is only in _scratch, such as a diff, needs no twin);
  - its Status paragraph names a time later than now, by this Mac's clock (packets give local time).

It changes nothing. Exit 1 on any finding.
"""

from __future__ import annotations

import os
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
    return Settings.from_env().vault_dir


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
    start = next((i for i, line in enumerate(lines) if line.lstrip("*_ ").startswith("Status:")), None)  # "**Status:**" too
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


def _place(path: Path, vault: Path) -> tuple[Path, str] | None:
    """The Vault root as this path is written under it, and the path below that root; None outside the
    Vault. The path is NOT resolved: a link on the way must stay visible, because Aura's copier never
    copies one. The root is tried as configured and as resolved, since either may be what was typed."""
    for root in dict.fromkeys((Path(os.path.abspath(vault)), vault.resolve())):
        if path.is_relative_to(root):
            return root, path.relative_to(root).as_posix()
    return None


def problems(path: Path, now: datetime | None = None, vault: Path | None = None) -> list[str]:
    now = now or datetime.now()
    vault = vault or _vault()
    # Absolute, so a bare name says which folder it is in; never resolved, so a link stays a link.
    path = Path(os.path.abspath(path.expanduser()))
    if not path.is_file():
        return ["it isn't there"]
    found = []
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        found.append("it is empty")
    # As Aura's copier judges it (personal_data.public_copy_files): by its place in the Vault, folder
    # and all, where it is in the Vault; no link, as the file or as a folder on its way; no hidden name.
    place = _place(path, vault)
    if place is None and path.resolve().is_relative_to(vault.resolve()):
        # In the Vault, but typed by a way that isn't under its root as written: a link above the root,
        # or another spelling of it. Its folder and its twin can't be judged from here (code review, 2026-12-31).
        return [f"it is in the Vault but was reached by another way in: give its path under {vault}"]
    root, rel = place if place else (path.parent, path.name)
    parts = Path(rel).parts
    links = [root.joinpath(*parts[: n + 1]) for n in range(len(parts)) if root.joinpath(*parts[: n + 1]).is_symlink()]
    if links:
        found.append(f"{links[0]} is a link, and Aura's copy never holds a link or what is behind one: send the real file")
    if any(part.startswith(".") for part in parts):
        found.append("its name or a folder on its way is hidden (starts with a dot), and Aura's copy leaves hidden names out")
    if why := personal_data.personal_path(rel):
        found.append(f"its name or its folder would be left out of Aura's copy ({why})")
    elif why := personal_data.personal_file(path, rel):
        found.append(f"its contents would be left out of Aura's copy ({why}): find the line and split or remove it")
    if path.stat().st_nlink > 1:
        found.append("Google Drive still holds a link on it: wait for the upload, then check again")
    twin = _twin(path, root) if place else None
    if twin is not None and (path.parent == root / SPECS or twin.is_file() or twin.is_symlink()):
        if twin.is_symlink():  # the copy Aura reads may be the other one, and her copier takes no link
            found.append(f"its copy at {twin} is a link, and Aura's copy never holds a link: make it a real file")
        elif not twin.is_file():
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
        path = Path(os.path.abspath(Path(name).expanduser()))
        found = problems(path)
        bad += bool(found)
        print(f"{'NOT READY' if found else 'ready'}  {path}")
        for line in found:
            print(f"    {line}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
