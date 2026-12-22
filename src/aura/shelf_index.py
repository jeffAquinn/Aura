"""The Best Practices shelf, searchable on a complex turn (Aura/docs/specs/reflective-synthesis.md).

The shelf's Guides (pinned, scanned open-source guides) and Notes (practices the user's decisions kept) are about
12,500 sections in 11 MB. A scan per turn would take seconds, so their sections are indexed once in memory, as
Wisdom's are, and a file is read again only when its size or time changes. Drafts and the Library's book lists are
left out: a draft isn't settled practice and a list isn't one.

Matching is by words (BM25, as for Wisdom), on an inverted index so only the sections that share words with the
task are scored. At most one section per file is returned, so two passages bring two sources.
"""

from __future__ import annotations

import logging
import math
import os
import stat
import threading
from collections import Counter
from pathlib import Path

from aura.holds import EMPTY, HoldStore
from aura.personal_data import open_plain
from aura.wisdom import (
    _B,
    _K1,
    BM25_COVER,
    BM25_MOST,
    QUERY_CHARS,
    Passage,
    _words,
    split,
)

log = logging.getLogger(__name__)
FOLDERS = ("Knowledge/Best_Practices/Guides", "Knowledge/Best_Practices/Notes")
FILE_BYTES = 512_000  # a guide's first half MB; the rest of a longer one is left out
MAX_FILES = 5_000


class ShelfIndex:
    def __init__(self, vault_root: Path, folders: tuple[str, ...] = FOLDERS, *, holds: HoldStore | None = None):
        self.holds = holds
        self._revision = ""
        self.root, self.folders = Path(vault_root), folders
        self._lock = threading.Lock()
        self._stamps: dict[str, tuple[int, int]] = {}
        self._passages: list[Passage] = []
        self._counts: list[Counter[str]] = []
        self._lengths: list[int] = []
        self._postings: dict[str, list[int]] = {}

    def _files(self) -> dict[str, tuple[int, int]]:
        """Each shelf file's size and time, without opening it. Links are not followed."""
        out: dict[str, tuple[int, int]] = {}
        for folder in self.folders:
            base = self.root / folder
            if base.is_symlink() or not base.is_dir():
                continue
            for top, dirs, names in os.walk(base):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for name in sorted(names):
                    if name.endswith(".md") and len(out) < MAX_FILES:
                        path = Path(top) / name
                        info = os.lstat(path)
                        if not stat.S_ISREG(info.st_mode):  # a link, a pipe or a device
                            continue
                        out[path.relative_to(self.root).as_posix()] = (info.st_size, info.st_mtime_ns)
        return out

    def _refresh(self) -> None:
        stamps = self._files()
        policy = self.holds.snapshot() if self.holds else EMPTY
        if stamps == self._stamps and self._revision == policy.revision:
            return
        passages: list[Passage] = []
        for rel in stamps:
            try:  # O_NOFOLLOW, O_NONBLOCK and plain files only: a link or a pipe is skipped (code review)
                with open_plain(self.root / rel) as handle:
                    data = handle.read(FILE_BYTES + int(policy.restricted))
                    longer = len(data) > FILE_BYTES  # checked whole; its first FILE_BYTES are indexed, as before
                    if (policy.blocks_long(self.root / rel, data, handle) if longer
                            else policy.blocks(self.root / rel, data)):
                        continue
                    text = data[:FILE_BYTES].decode("utf-8", errors="replace")
            except OSError:
                continue
            passages += split(rel, text)
        counts = [Counter(_words(f"{p.heading} {p.text}")) for p in passages]
        postings: dict[str, list[int]] = {}
        for i, words in enumerate(counts):
            for word in words:
                postings.setdefault(word, []).append(i)
        self._passages, self._counts, self._postings = passages, counts, postings
        self._lengths = [sum(c.values()) for c in counts]
        self._stamps = stamps
        self._revision = policy.revision

    def search(self, query: str, limit: int) -> list[Passage]:
        """At most `limit` sections that share enough words with the task, best first, one per file."""
        terms = set(_words(query[:QUERY_CHARS]))
        if not terms or limit < 1:
            return []
        with self._lock:
            self._refresh()
            total = len(self._passages)
            if not total:
                return []
            needed = min(len(terms), max(2, min(BM25_MOST, math.ceil(len(terms) / BM25_COVER))))
            average = sum(self._lengths) / total or 1.0
            hits: Counter[int] = Counter()
            for term in terms:
                hits.update(self._postings.get(term, ()))
            scored = []
            for i, shared in hits.items():
                if shared < needed:
                    continue
                score = 0.0
                for term in terms & self._counts[i].keys():
                    held = len(self._postings[term])
                    idf = math.log(1 + (total - held + 0.5) / (held + 0.5))
                    tf = self._counts[i][term]
                    score += idf * tf * (_K1 + 1) / (tf + _K1 * (1 - _B + _B * self._lengths[i] / average))
                scored.append((score, i))
            out, seen = [], set()
            for _, i in sorted(scored, key=lambda pair: (-pair[0], pair[1])):
                passage = self._passages[i]
                if passage.path not in seen:
                    seen.add(passage.path)
                    out.append(passage)
                if len(out) == limit:
                    break
            return out
