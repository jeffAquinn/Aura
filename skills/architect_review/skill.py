"""Plan how an architect review's files are split among readers.

An architect review has to read some files whole, and a single run can't hold several files of
3,000 lines or more. This skill takes the list of files with their line counts and sizes and
returns slices: each slice is what one reader reads in full. It only plans. It opens no file,
starts no reader and calls no model.

Aura's server makes this same split itself for each review, with no run of this skill, and then
starts one fresh, read-only reader per slice (src/aura/architect_review.py). The two are held
level by one table of cases that both must reproduce: GOLDEN in test_skill.py is the same text as
in the project's tests.

Rules of the split:
- a reader takes at most `max_lines` lines and `max_bytes` bytes. A file's bytes are spread evenly
  over its lines, so a file of short lines gives a reader more of them;
- a file that fits is never cut. A longer one is cut into consecutive ranges of whole lines, each
  ending at a natural break in the last fifth of the reader's room when the file has one there;
- a part goes to the first slice with room for it, so small files and short tails fill the gaps and
  fewer readers are needed;
- when the files need more readers than allowed, the rest is listed under `unread` with its line
  ranges. Every line is in exactly one slice or one unread part: nothing is dropped.
"""

import json
import re

MAX_FILES = 200
MAX_FILE_LINES = 200_000
MAX_FILE_BYTES = 50_000_000
MAX_PATH = 300
MAX_BREAKS = 20_000
DEFAULT_LINES, MIN_LINES, MAX_LINES = 2000, 200, 3000
DEFAULT_BYTES, MIN_BYTES, MAX_BYTES = 110_000, 10_000, 200_000
DEFAULT_READERS, MIN_READERS, MAX_READERS = 10, 1, 12
CUT_BACK = 0.8  # a long file is cut at a natural break in the last fifth of a reader's room, if there is one
PATH = re.compile(r"[A-Za-z0-9_.+@=,() -]+(/[A-Za-z0-9_.+@=,() -]+)*")


def _error(message: str) -> str:
    return json.dumps({"valid": False, "errors": [message], "slices": [], "unread": [], "summary": ""})


def _number(args: dict, name: str, default: int, low: int, high: int) -> tuple[int, str]:
    raw = args.get(name)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default, ""
    text = str(raw).strip()
    if not text.isdigit() or not low <= int(text) <= high:
        return 0, f"{name} must be a whole number from {low} to {high}."
    return int(text), ""


def _files(listing: object) -> tuple[list[tuple[str, int, int, tuple[int, ...]]], str]:
    """Each line: a path, a tab, its number of lines; then, optionally, a tab and its size in bytes,
    and a tab and the lines it may be cut after, separated by commas."""
    empty = "listing must name at least one file: its path, a tab, its number of lines."
    if not isinstance(listing, str) or not listing.strip():
        return [], empty
    files: list[tuple[str, int, int, tuple[int, ...]]] = []
    seen: set[str] = set()
    for number, line in enumerate(listing.splitlines(), 1):
        if not line.strip():
            continue
        columns = [column.strip() for column in line.split("\t")]
        path = columns[0]
        if len(columns) < 2 or len(columns) > 4 or not columns[1].isdigit():
            return [], f"line {number} of the listing is not a path, a tab and a number of lines."
        if len(path) > MAX_PATH or not PATH.fullmatch(path) or any(part in ("", ".", "..") for part in path.split("/")):
            return [], f"line {number} of the listing does not name a plain relative path."
        if path in seen:
            return [], f"line {number} of the listing names a file a second time."
        lines = int(columns[1])
        if lines > MAX_FILE_LINES:
            return [], f"line {number} of the listing names a file of more than {MAX_FILE_LINES:,} lines."
        size = columns[2] if len(columns) > 2 else ""
        if size and (not size.isdigit() or int(size) > MAX_FILE_BYTES):
            return [], f"line {number} of the listing gives a size that is not a number of bytes."
        cuts = [cut for cut in (columns[3].split(",") if len(columns) > 3 and columns[3] else [])]
        if len(cuts) > MAX_BREAKS or any(not cut.strip().isdigit() for cut in cuts):
            return [], f"line {number} of the listing gives breaks that are not line numbers."
        seen.add(path)
        files.append((path, lines, int(size) if size else 0, tuple(sorted({int(cut) for cut in cuts}))))
        if len(files) > MAX_FILES:
            return [], f"the listing names more than {MAX_FILES} files."
    return (files, "") if files else ([], empty)


def split(files: list, max_lines: int, max_bytes: int, max_readers: int) -> tuple[list, list]:
    """The slices and what no reader can take. The same rule, case for case, as the server's."""
    parts: list[dict] = []
    for name, lines, size, cuts in files:
        if lines == 0:  # an empty file is read too: its reader says that it is empty
            parts.append({"path": name, "start": 0, "end": 0, "whole": True, "lines": 0, "bytes": 0})
            continue
        per_line = size / lines
        room = max(1, min(max_lines, int(max_bytes / per_line))) if per_line > 0 else max_lines
        start = 1
        while start <= lines:
            end = min(lines, start + room - 1)
            if end < lines:
                natural = [cut for cut in cuts if start + int(room * CUT_BACK) <= cut <= end]
                end = max(natural) if natural else end
            count = end - start + 1
            parts.append({"path": name, "start": start, "end": end, "whole": start == 1 and end == lines,
                          "lines": count, "bytes": round(count * per_line)})
            start = end + 1
    slices: list[dict] = []
    unread: list[dict] = []
    for part in parts:
        entry = {key: part[key] for key in ("path", "start", "end", "whole")}
        home = next((one for one in slices if one["lines"] + part["lines"] <= max_lines and one["bytes"] + part["bytes"] <= max_bytes), None)
        if home is None and len(slices) < max_readers:
            home = {"reader": len(slices) + 1, "lines": 0, "bytes": 0, "parts": []}
            slices.append(home)
        if home is None:
            unread.append({**entry, "lines": part["lines"]})
            continue
        home["parts"].append(entry)
        home["lines"] += part["lines"]
        home["bytes"] += part["bytes"]
    return slices, unread


def run(args: dict) -> str:
    """Return the split as JSON. Plans only: reads no file and starts nothing."""
    max_lines, problem = _number(args, "max_lines", DEFAULT_LINES, MIN_LINES, MAX_LINES)
    if problem:
        return _error(problem)
    max_bytes, problem = _number(args, "max_bytes", DEFAULT_BYTES, MIN_BYTES, MAX_BYTES)
    if problem:
        return _error(problem)
    max_readers, problem = _number(args, "max_readers", DEFAULT_READERS, MIN_READERS, MAX_READERS)
    if problem:
        return _error(problem)
    files, problem = _files(args.get("listing"))
    if problem:
        return _error(problem)

    slices, unread = split(files, max_lines, max_bytes, max_readers)
    total = sum(lines for _, lines, _, _ in files)
    assigned = sum(one["lines"] for one in slices)
    summary = (f"{len(files)} file{'' if len(files) == 1 else 's'}, {total:,} lines, in {len(slices)} "
               f"slice{'' if len(slices) == 1 else 's'} of at most {max_lines:,} lines and {max_bytes:,} bytes.")
    if unread:
        summary += (f" {total - assigned:,} lines in {len(unread)} part{'' if len(unread) == 1 else 's'} are left unread: "
                    f"they need more than {max_readers} reader{'' if max_readers == 1 else 's'}.")
    return json.dumps({"valid": True, "errors": [], "slices": slices, "unread": unread, "total_lines": total,
                       "assigned_lines": assigned, "max_lines": max_lines, "max_bytes": max_bytes, "max_readers": max_readers,
                       "summary": summary})
