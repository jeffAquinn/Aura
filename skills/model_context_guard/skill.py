"""Return a deterministic evidence-collection policy for a local model review.

The host enforces the actual filesystem and evidence budgets. This skill gives Aura a concise,
repeatable planning cue before it starts reading files; it does not inspect the filesystem or claim
that a review is complete.
"""

import re


def clean(value: object, limit: int = 1_000) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def run(args: dict) -> str:
    model = clean(args.get("model")) or "local model"
    task = clean(args.get("task")) or "the requested review"
    try:
        context = max(2_048, int(args.get("context_budget", 0)))
    except (TypeError, ValueError):
        context = 2_048
    evidence = max(2_048, min(12_000, int(context * 0.35)))
    return "\n".join([
        "# Model Context Guard",
        "",
        f"**Model:** {model}",
        f"**Context window:** {context:,} tokens",
        f"**Evidence budget:** about {evidence:,} tokens",
        f"**Target:** {task}",
        "",
        "## Operating rules",
        "1. Choose one bounded target before using a filesystem tool.",
        "2. Search narrowly, then read only the files or excerpts that answer the target.",
        "3. Prefer one precise search or batched read over path-by-path exploration.",
        "4. Summarize evidence and unresolved questions before starting another target.",
        "5. If Aura reports a review limit, stop exploring and report the evidence already collected; continue only in a new turn with a narrower target.",
        "",
        "The host guard is authoritative; this policy does not grant filesystem, network, or execution access.",
        "",
    ])
