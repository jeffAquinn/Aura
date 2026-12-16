"""Check that the best-practices shelf's imported files are what was imported from their pinned commit
(ticket T2a of best-practices-tickets.md). Read-only.

    uv run python scripts/shelf-integrity.py            # the Vault's files against docs/shelf-sources.toml
    uv run python scripts/shelf-integrity.py --fetch    # and against GitHub's own hashes at that commit

The offline check is in `scripts/verify.sh`. `--fetch` asks GitHub's public API for the commit's file
list and is for an import or a refresh. Exit 0 when everything matches, 1 when something differs or
couldn't be compared, 2 when the record itself can't be followed.

It shows that the files are unchanged, not that what they say is right or harmless: that is the scan
before an import, and the rule that the shelf is data, never instructions.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
import tomllib
import unicodedata
import urllib.request
from pathlib import Path, PurePosixPath

from aura.personal_data import read_plain

REPO = Path(__file__).resolve().parent.parent
SHELF = Path.home() / "Documents" / "Aura_Vault" / "Knowledge" / "Best_Practices"
LIST, SOURCE = "FILES.sha256", "SOURCE.md"
OURS = {LIST, SOURCE}  # beside an import's files, not among them
NOTES = {"Notes", "Drafts"}  # the agents' own notes, never imported
GUIDES = "Guides"  # holds one folder per import
MAX_ANSWER = 32 * 1024 * 1024
_FOLDER = re.compile(r"Library|Guides/[A-Za-z0-9][A-Za-z0-9._-]*")
_REPOSITORY = re.compile(r"https://github\.com/([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)")
_PATH = re.compile(r"\.|[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*")  # "." is the whole repository
_LINE = re.compile(r"([0-9a-f]{64})  (.+)")


class RecordError(Exception):
    """docs/shelf-sources.toml can't be followed as written."""


def shown(name: str) -> str:
    """A file name, safe to print: control and invisible formatting characters escaped."""
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} else c for c in name)


def load(path: Path) -> list[dict]:
    try:
        sources = tomllib.loads(path.read_text(encoding="utf-8")).get("source", [])
    except (OSError, ValueError) as error:
        raise RecordError(f"{path.name}: {error}") from error
    rules = {"folder": _FOLDER, "repository": _REPOSITORY, "commit": re.compile(r"[0-9a-f]{40}"),
             "files_sha256": re.compile(r"[0-9a-f]{64}"), "source_sha256": re.compile(r"[0-9a-f]{64}")}
    if not isinstance(sources, list) or not sources:
        raise RecordError(f"{path.name} records no source.")
    for source in sources:
        for key, rule in rules.items():
            value = source.get(key) if isinstance(source, dict) else None
            if not isinstance(value, str) or not rule.fullmatch(value):
                raise RecordError(f"{path.name}: {key} {value!r} isn't valid.")
        paths = source.get("paths")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and _PATH.fullmatch(p) for p in paths):
            raise RecordError(f"{path.name}: paths {paths!r} isn't valid.")
        left_out = source.setdefault("left_out", [])
        if not isinstance(left_out, list) or not all(isinstance(p, str) and p.strip("*/ ") or p == "*/*" for p in left_out):
            raise RecordError(f"{path.name}: left_out {left_out!r} isn't valid.")
    if len({source["folder"] for source in sources}) != len(sources):
        raise RecordError(f"{path.name} records a folder twice.")
    return sources


def parse(listed: bytes) -> dict[str, str]:
    """A FILES.sha256: each file's path and hash. ValueError for anything but plain relative paths, once each."""
    files: dict[str, str] = {}
    for line in listed.decode("utf-8").splitlines():
        match = _LINE.fullmatch(line)
        if match is None:
            raise ValueError("a line isn't a hash and a path")
        path = PurePosixPath(match[2])
        if path.is_absolute() or ".." in path.parts or path.as_posix() != match[2] or match[2] in files:
            raise ValueError("a path is repeated or leaves the folder")
        files[match[2]] = match[1]
    if not files:
        raise ValueError("it lists no files")
    return files


def plain(path: Path) -> bool:
    """A regular file itself, not a link to one."""
    return path.is_file() and not path.is_symlink()


def walk(folder: Path) -> tuple[dict[str, Path], list[str]]:
    """Every entry under an import but its folders and our own files (a linked folder is an entry), and
    the folders that couldn't be read: os.walk passes over those in silence unless it is told not to."""
    found: dict[str, Path] = {}
    unread: list[str] = []
    for base, folders, names in os.walk(folder, onerror=lambda e: unread.append(
            f"{Path(e.filename).relative_to(folder).as_posix()}: can't be read")):
        links = [name for name in folders if (Path(base) / name).is_symlink()]
        for name in names + links:
            path = Path(base) / name
            rel = path.relative_to(folder).as_posix()
            if rel not in OURS and not (name == ".DS_Store" and plain(path)):
                found[rel] = path
    return found, unread


def left_out(rel: str, source: dict) -> bool:
    """Whether the record says this file was left out on purpose (a translation, say). `*` crosses folders."""
    return any(fnmatch.fnmatchcase(rel, pattern) for pattern in source["left_out"])


def compare(shelf: Path, source: dict) -> tuple[list[str], dict[str, bytes]]:
    """What differs from the record in one folder, and the bytes of the files that match it."""
    folder = shelf / source["folder"]
    if not folder.is_dir() or any(p.is_symlink() for p in (folder, folder.parent)):
        return ["no such folder"], {}
    problems: list[str] = []
    try:
        raw = read_plain(folder / SOURCE)
        if hashlib.sha256(raw).hexdigest() != source["source_sha256"]:
            problems.append(f"{SOURCE} isn't the one recorded in git")
        about = raw.decode("utf-8")
        for key in ("commit", "repository"):  # its own line, once: the scan verdict below it names a commit too
            if re.findall(rf"(?m)^- {key.title()}: (\S+)", about) != [source[key]]:
                problems.append(f"{SOURCE} doesn't name the recorded {key}")
    except (OSError, UnicodeError):
        problems.append(f"{SOURCE} can't be read")
    try:
        listed = read_plain(folder / LIST)
    except OSError:
        return [*problems, f"{LIST} can't be read"], {}
    if hashlib.sha256(listed).hexdigest() != source["files_sha256"]:
        return [*problems, f"{LIST} isn't the list recorded in git"], {}
    try:
        wanted = parse(listed)
    except ValueError as error:
        return [*problems, f"{LIST} can't be used: {error}"], {}
    found, unread = walk(folder)
    problems += unread + [f"{rel}: recorded as left out, and listed" for rel in wanted if left_out(rel, source)]
    matching: dict[str, bytes] = {}
    for rel in sorted(wanted.keys() | found.keys()):
        if rel not in found:
            problems.append(f"{rel}: missing")
            continue
        if rel not in wanted:
            problems.append(f"{rel}: " + ("added" if plain(found[rel]) else "not a plain file"))
            continue
        try:
            data = read_plain(found[rel])
        except OSError:
            problems.append(f"{rel}: not a plain file, or unreadable")
            continue
        if hashlib.sha256(data).hexdigest() == wanted[rel]:
            matching[rel] = data
        else:
            problems.append(f"{rel}: changed")
    return problems, matching


def unrecorded(shelf: Path, sources: list[dict]) -> list[str]:
    """What is on the shelf beside the notes and the recorded imports: a folder, a loose file or a link.
    It has no source, commit or scan, and an agent searching the shelf could still cite it."""
    known = {source["folder"] for source in sources}
    known |= {name for name in ("README.md", ".DS_Store", f"{GUIDES}/.DS_Store") if plain(shelf / name)}
    own = {name for name in NOTES | {GUIDES} if (shelf / name).is_dir() and not (shelf / name).is_symlink()}
    entries = [p.name for p in shelf.iterdir() if p.name not in own]
    if GUIDES in own:
        entries += [f"{GUIDES}/{p.name}" for p in (shelf / GUIDES).iterdir()]
    return sorted(set(entries) - known)


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "shelf-integrity", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=60) as answer:  # an https address built from the checked record
        data = answer.read(MAX_ANSWER + 1)
    if len(data) > MAX_ANSWER:
        raise ValueError("the answer is too large")
    return data


def against_github(source: dict, files: dict[str, bytes]) -> list[str]:
    """The files that aren't what GitHub holds at the pinned commit, by git's own hash of each, the
    Markdown files under the record's `paths` that the import left out, and paths that don't fit it. The
    commit must be in the default branch's history: GitHub also serves one from an unmerged pull request."""
    repository = _REPOSITORY.fullmatch(source["repository"])[1]
    try:
        place = json.loads(download(f"https://api.github.com/repos/{repository}/compare/HEAD...{source['commit']}?per_page=1"))
        if place.get("status") not in ("behind", "identical"):
            return [f"{source['commit'][:7]} isn't in the repository's own history"]
        answer = json.loads(download(f"https://api.github.com/repos/{repository}/git/trees/{source['commit']}?recursive=1"))
        if answer.get("truncated") is not False:
            raise ValueError("GitHub's list is cut short")
        theirs = {entry["path"]: entry["sha"] for entry in answer["tree"]
                  if entry["type"] == "blob" and entry["mode"] in ("100644", "100755")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return [f"couldn't be compared with GitHub: {shown(str(error)[:200])}"]
    def under(rel: str, path: str) -> bool:
        return rel.endswith(".md") and (path == "." or rel == path or rel.startswith(f"{path}/"))

    problems = [f"{path}: no Markdown there on GitHub" for path in source["paths"] if not any(under(r, path) for r in theirs)]
    problems += [f"{rel}: outside the recorded paths" for rel in files if not any(under(rel, p) for p in source["paths"])]
    skipped = [rel for rel in theirs if any(under(rel, p) for p in source["paths"]) and left_out(rel, source)]
    problems += [f"{pattern}: leaves nothing out" for pattern in source["left_out"]
                 if not any(fnmatch.fnmatchcase(rel, pattern) for rel in skipped)]
    return problems + [f"{rel}: differs from GitHub" for rel, data in files.items()
            if theirs.get(rel) != hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()] + [
                f"{rel}: on GitHub, and not imported" for rel in sorted(theirs.keys() - files.keys())
                if any(under(rel, path) for path in source["paths"]) and not left_out(rel, source)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shelf", type=Path, default=SHELF)
    parser.add_argument("--record", type=Path, default=REPO / "docs" / "shelf-sources.toml")
    parser.add_argument("--fetch", action="store_true", help="also compare with GitHub at the pinned commit")
    args = parser.parse_args(argv)
    try:
        sources = load(args.record)
    except RecordError as error:
        print(f"shelf-integrity: {shown(str(error))}", file=sys.stderr)
        return 2
    if not args.shelf.is_dir():
        print(f"shelf-integrity: no shelf at {args.shelf}")
        return 1
    failed = False
    for source in sources:
        problems, files = compare(args.shelf, source)
        if args.fetch and files:
            problems += against_github(source, files)
        for problem in problems:
            print(f"{source['folder']}: {shown(problem)}")
        failed = failed or bool(problems)
        if not problems:
            print(f"{source['folder']}: {len(files)} files as imported from {source['commit'][:7]}"
                  + (", and as GitHub holds them" if args.fetch else ""))
    for folder in unrecorded(args.shelf, sources):
        print(f"{shown(folder)}: not recorded in {args.record.name}")
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
