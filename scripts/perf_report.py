"""A per-request timing table from the local model servers' own logs (docs/perf-baseline.md).

Read-only. Prints one row per model request: when it ran, how many prompt tokens the server had to
process (a cache miss processes them all), how many tokens it generated, and how long each part
took. Then a summary: the slowest requests, the replies that ran to their cap, and the cache misses.

    uv run python scripts/perf_report.py llama   [--since HH:MM] [--until HH:MM]
    uv run python scripts/perf_report.py ollama  [--since HH:MM] [--until HH:MM]   (today's date)

llama-server's log (~/Library/Logs/Aura/llama-server.log) keeps every run of the server and stamps
lines with minutes.seconds since that run started: the report shows the latest run (--sessions N
for more), and --since and --until apply to Ollama only.
"""

from __future__ import annotations

import argparse
import re
from datetime import date
from pathlib import Path

LLAMA_LOG = Path.home() / "Library/Logs/Aura/llama-server.log"
OLLAMA_LOG = Path.home() / ".ollama/logs/server.log"

_TIMING = re.compile(r"^(\S+) I slot print_timing: id +\d+ \| task (\d+) \| +(prompt eval|eval|total) time = +([\d.]+) ms / +(\d+) tokens")
_RELEASE = re.compile(r"^(\S+) I slot +release: .* task (\d+) \| stop processing: n_tokens = (\d+)")
_LOAD = re.compile(r"srv +load_model: loading model")
_SELECT = re.compile(r"selected slot by (LCP similarity|LRU)")
_GIN = re.compile(r"\[GIN\] (\S+) - (\S+) \| (\d+) \| +(\S+) \| .*POST +\"(/v1/chat/completions|/api/chat)\"")
_CACHE = re.compile(r"time=(\S+) .*msg=\"cache (hit|miss)\" total=(\d+) matched=(\d+) cached=(\d+) left=(\d+)")


def _seconds(text: str) -> float:
    """A Go duration ("1m50s", "12.31s", "450ms") in seconds."""
    total = 0.0
    for value, unit in re.findall(r"([\d.]+)(ms|µs|m|s|h)", text):
        total += float(value) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001, "µs": 1e-6}[unit]
    return total


def llama(cap: int, sessions: int = 1) -> list[dict]:
    """The requests of the last `sessions` server runs (the log keeps every run, and task numbers
    start again at each one)."""
    runs: list[list[str]] = [[]]
    for line in LLAMA_LOG.read_text(errors="replace").splitlines():
        if _LOAD.search(line):
            runs.append([])
        runs[-1].append(line)
    out: list[dict] = []
    for number, lines in enumerate(runs[-sessions:], start=max(1, len(runs) - sessions)):
        out += [{**row, "run": number} for row in _llama_run(lines, cap)]
    return out


def _llama_run(lines: list[str], cap: int) -> list[dict]:
    rows: dict[str, dict] = {}
    how = "?"
    for line in lines:
        if m := _SELECT.search(line):
            how = "reused" if m.group(1).startswith("LCP") else "cold"
        elif m := _TIMING.match(line):
            row = rows.setdefault(m.group(2), {"at": m.group(1), "task": m.group(2), "cache": how})
            kind = {"prompt eval": "prompt", "eval": "gen", "total": "total"}[m.group(3)]
            row[f"{kind}_s"], row[f"{kind}_tokens"] = float(m.group(4)) / 1000, int(m.group(5))
        elif (m := _RELEASE.match(line)) and m.group(2) in rows:
            rows[m.group(2)]["context"] = int(m.group(3))
    out = [r for r in rows.values() if "total_s" in r]
    for r in out:
        r["capped"] = r.get("gen_tokens", 0) >= cap
    return out


def ollama(since: str, until: str) -> list[dict]:
    today = date.today().strftime("%Y/%m/%d")
    iso = date.today().isoformat()
    starts, rows = [], []
    for path in sorted(OLLAMA_LOG.parent.glob("server*.log")):
        for line in path.read_text(errors="replace").splitlines():
            if (m := _CACHE.search(line)) and m.group(1).startswith(iso):
                at = m.group(1)[11:19]
                if since <= at <= until:
                    starts.append({"at": at, "cache": m.group(2), "prompt_tokens": int(m.group(3)),
                                   "processed": int(m.group(6))})
            elif (m := _GIN.search(line)) and m.group(1) == today and since <= m.group(2) <= until:
                rows.append({"ended": m.group(2), "total_s": _seconds(m.group(4))})
    starts.sort(key=lambda r: r["at"])
    rows.sort(key=lambda r: r["ended"])
    ends = iter(rows)
    for start in starts:  # requests run one at a time: each ends at the first end after it starts
        start.update(next((e for e in ends if e["ended"] >= start["at"]), {}))
    return starts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("server", choices=["llama", "ollama"])
    parser.add_argument("--since", default="00:00")
    parser.add_argument("--until", default="23:59:59")
    parser.add_argument("--cap", type=int, default=8192, help="the reply cap, to flag replies that hit it")
    parser.add_argument("--sessions", type=int, default=1, help="llama: how many of the latest server runs")
    args = parser.parse_args()
    if args.server == "llama":
        rows = llama(args.cap, args.sessions)
        print(f"{'at':>12} {'task':>6} {'cache':>6} {'new prompt':>10} {'prompt s':>8} {'generated':>9} {'gen s':>7} {'total s':>7} {'context':>7}")
        for r in rows:
            print(f"{r['at']:>12} {r['task']:>6} {r['cache']:>6} {r.get('prompt_tokens', 0):>10} {r.get('prompt_s', 0):>8.1f} "
                  f"{r.get('gen_tokens', 0):>9} {r.get('gen_s', 0):>7.1f} {r['total_s']:>7.1f} {r.get('context', 0):>7}"
                  + ("  CAPPED" if r["capped"] else ""))
        total = sum(r["total_s"] for r in rows)
        gen = sum(r.get("gen_s", 0) for r in rows)
        capped = [r for r in rows if r["capped"]]
        print(f"\n{len(rows)} requests, {total / 60:.1f} min: prompt {sum(r.get('prompt_s', 0) for r in rows) / 60:.1f} min, "
              f"generation {gen / 60:.1f} min; {len(capped)} ran to the cap ({sum(r['total_s'] for r in capped) / 60:.1f} min); "
              f"{sum(r['cache'] == 'cold' for r in rows)} cold starts")
    else:
        rows = ollama(args.since, args.until)
        print(f"{'started':>9} {'cache':>5} {'prompt':>7} {'processed':>9} {'total s':>8}")
        for r in rows:
            print(f"{r['at']:>9} {r['cache']:>5} {r['prompt_tokens']:>7} {r['processed']:>9} {r.get('total_s', 0):>8.1f}")
        total = sum(r.get("total_s", 0) for r in rows)
        print(f"\n{len(rows)} requests, {total / 60:.1f} min; {sum(r['cache'] == 'miss' for r in rows)} cache misses")


if __name__ == "__main__":
    main()
