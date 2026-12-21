"""Local coaching for Aura's own Mac turns. The model receives only fixed guidance.
The private index stores topic words and evidence counts, never transcripts or journal notes.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from aura import onion

log = logging.getLogger(__name__)
FILE = onion.FILE + ".flow"
# Seed terms are supplemented by acronyms and concepts the user has already explained.
def _vocabulary(words: str) -> set[str]:
    return set(words.split())



_DOMAIN = _vocabulary("""sharding shard latency throughput database replication partitioning consistency availability
concurrency deadlock indexing cache consensus contention quorum durability isolation transaction cardinality
gradient inference embeddings embedding attention transformer quantization tokenization entropy curvature
derivative variance covariance regression recursion complexity architecture governance ethics alignment
agency autonomy moral ethical frameworks counterpoint harmony perspective aperture exposure pigment""")
_COMMON = _vocabulary("""how what when where why which who does did do will would could should this that these those is are
was were and but for with from into without about can you please explain teach show help understand learn
want need know more less again still the has had have any all get got just like example use using now new
really work works affect affects difference between relate relates connect compare unlike similar project
previous useful lie wisdom called earlier makes sense means realize figured out finally confused lost stuck
simpler simple terms analogy basic basics first principles trade offs tradeoffs implications same there
their our your does not don click clicked clicks aha thanks because clear another something concept
then been scratch start down over following try break got follow deeper mechanism
aura jump today make much direct section point old previously read chapter part called""")
_BRIDGE = re.compile(r"\b(?:confused|stuck|lost|struggling|don'?t (?:get|understand|follow)|doesn'?t (?:click|make sense)|"
                     r"not (?:clear|following|clicking)|simpler|simplify|analogy|from (?:scratch|the beginning)|"
                     r"i still don't understand|slow down|start over|back to basics|plain (?:english|language)|explain again|break (?:it|this|that) down)\b")
_CLICK = re.compile(r"\b(?:it clicks|that clicks|it clicked|now i (?:get it|understand|see)|i (?:finally )?(?:understand|"
                    r"figured out|realized|learned)|got it|that makes sense|so (?:that|this) means|aha)\b")
_INQUIRY = re.compile(r"\b(?:explain|teach me|walk me through|help me understand|how does|how do|why does|"
                      r"why is|go deeper|skip (?:the )?basics|what (?:is|are|if|about)|compare|trade[- ]?offs?|implications)\b")
_FOLLOW = re.compile(r"^(?:why\??|how so\??|go deeper[.!]?|another example\??|what about that\??)$")
_SENSITIVE = re.compile(r"https?://|@|[\\/]|password|passphrase|secret|api[ _-]?key|token\b|\d{7,}|[a-z0-9_-]{32,}")
_GUIDE = {
    "bridge": "Offer a bridge. Change representation with one simple analogy or concrete example, then map it back to the sticking point. Avoid a quiz.",
    "body": "Start with one concrete mechanism and why it matters. Keep the answer short and follow their question.",
    "deep": "Skip introductory definitions. Lead with the new trade-off and a concrete failure case. Do not assume full mastery.",
    "core": "Skip familiar mechanics. Focus on the new structural implications, trade-offs and what would change the decision.",
}
# A small set of equivalent expressions helps match references without linking unrelated disciplines.
_CONCEPTS = ({"moral code", "ethical framework", "ethical frameworks"}, {"shard", "sharding", "shards"})


def _related(text: str, words: list[str]) -> bool:
    title = " ".join(words)
    return any(any(re.search(r"\b" + re.escape(term) + r"\b", text) for term in group)
               and any(re.search(r"\b" + re.escape(term) + r"\b", title) for term in group)
               for group in _CONCEPTS)


def _recent_pivot(journal: dict, scope: str) -> bool:
    """Same 30-day window as Inhibitory Momentum. No pivot content enters a prompt."""
    for event in onion._logs(journal):
        if not event.get("pivot") or str(event.get("interest", "")).casefold() != scope:
            continue
        try:
            stamp = datetime.fromisoformat(str(event.get("ts")))
            if 0 <= (datetime.now(UTC) - stamp).days < 30:
                return True
        except (ValueError, TypeError, OverflowError):
            continue
    return False


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    if path.stat().st_size > 5_000_000:
        raise ValueError("oversized review")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _words(text: str) -> list[str]:
    return list(dict.fromkeys(w for w in re.findall(r"\b[a-z]{3,24}\b", text.casefold()) if w not in _COMMON))


@dataclass
class Flow:
    guidance: str
    index: dict

    def commit(self, folder: Path) -> None:
        """The server serializes turns. Publish only after an uninterrupted answer."""
        try:
            current = _read(folder / onion.FILE)
            if current.get("autoGrowth") is False or current.get("flowEpoch", "") != self.index["epoch"]:
                return
            with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False, encoding="utf-8") as stream:
                temp = Path(stream.name)
                try:
                    json.dump(self.index, stream, ensure_ascii=False)
                    stream.flush()
                    os.replace(temp, folder / FILE)
                finally:
                    temp.unlink(missing_ok=True)
        except (OSError, ValueError, RecursionError):
            log.warning("Couldn't update the local Onion review.")


def plan(folder: Path, message: str, thread: str, *, wisdom: str = "") -> Flow | None:
    """Decide once per user turn. No model call, index write or XP change during inference."""
    text = message.strip().casefold().replace("’", "'")
    if not text or len(text) > 1000 or _SENSITIVE.search(text):
        return None
    friction = bool(_BRIDGE.search(text))
    click = bool(_CLICK.search(text)) and not friction and not text.endswith("?")
    follow = bool(_FOLLOW.fullmatch(text))
    if not (friction or click or follow or _INQUIRY.search(text)):
        return None
    if re.match(r"^(?:how (?:do|can) i (?:open|install|rename|delete|save|export|run)|why did|run |write |fix )", text):
        return None
    try:
        journal = _read(folder / onion.FILE)
        # A damaged journal must not silently opt the user back in.
        if not journal and (folder / onion.FILE).exists():
            return None
        if journal.get("autoGrowth") is False:
            return None
        active = journal.get("activeInterest", "AI Architecture")
        names = journal.get("interests", [active])
        if not isinstance(active, str) or not isinstance(names, list) or active not in names:
            return None
        named = [n for n in names if isinstance(n, str) and n and re.search(r"(?<!\w)" + re.escape(n.casefold()) + r"(?!\w)", text)]
        if len(named) > 1:
            return None
        interest = named[0] if named else active
        epoch = journal.get("flowEpoch", "")
        saved = _read(folder / FILE)
        rows = saved.get("topics", []) if saved.get("epoch") == epoch else []
        if not isinstance(rows, list) or not isinstance(epoch, str):
            return None
        return _decide(text, message, interest, thread, journal, rows, epoch, friction, click, follow, wisdom)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, KeyError, IndexError):
        log.warning("Skipped unreadable Onion context.")
        return None


def _decide(text, message, interest, thread, journal, rows, epoch, friction, click, follow, wisdom):
    scope = interest.casefold()
    session = hashlib.sha256(thread.encode()).hexdigest()[:16]
    mine = [r for r in rows if r["interest"].casefold() == scope]
    recent = next((r for r in mine if r["session"] == session), None)
    words = _words(re.sub(r"(?<!\w)" + re.escape(scope) + r"(?!\w)", " ", text)) or _words(text)
    deeper = bool(re.search(r"\b(?:go deeper|skip (?:the )?basics)\b", text))
    synthesis = click and len(words) >= 2 and bool(re.search(
        r"\b(?:because|therefore|means|so|instead|if|causes?|leads? to|depends? on|which is why)\b", text))
    # Match explicit project titles locally. Neither titles nor notes are interpolated into prompts.
    projects = {e["project"].strip().casefold() for e in onion._logs(journal)
                if str(e.get("interest", "")).casefold() == scope and isinstance(e.get("project"), str)
                and len(e["project"].strip()) >= 3}
    links = {"project:" + name for name in projects if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text)}
    # Only sources already admitted by Wisdom's existing fence, and explicitly named by the user.
    for source in re.findall(r"^\[source: ([^\]\n]+)\]$", wisdom, re.MULTILINE):
        path, _, heading = source.partition(", ")
        title = Path(path).stem.casefold()
        if any(len(term) >= 3 and term in text for term in (title, heading.casefold())):
            links.add("wisdom:" + source)
    if "useful lie" in text and any(r["resolved"] and set(r["words"]).intersection(words) for r in mine):
        links.add("model")
    known = {w for r in mine if r["resolved"] for w in r["words"]}
    domain = _DOMAIN | known | {x.lower() for x in re.findall(r"\b[A-Z]{2,8}\b", message)}
    terms = [w for w in words if w in domain]
    dense = len(terms) >= 2 and len(terms) / max(1, len(words)) >= 0.35
    # Prefer a specific repeated concept over a shared domain word such as "database".
    def overlap(row):
        return len(set(row["words"]) & set(words))
    prior = max(mine, key=overlap, default=None)
    if not prior or not overlap(prior) or (len(words) > 1 and overlap(prior) == 1 and words[0] != prior["words"][0]):
        prior = None
    if prior and prior["resolved"] and len(words) > 1 and overlap(prior) == 1 and words[0] in _DOMAIN and len(prior["words"]) > 1:
        prior = None
    if follow or ((click or friction or deeper) and (not words or text.startswith(("so ", "now ", "that ", "aha")))):
        prior = recent or prior
    if not prior and (not words or follow):
        if friction or deeper:
            return Flow(_GUIDE["bridge" if friction else "deep"], {"epoch": epoch, "topics": rows})
        return None
    topic = prior["words"] if prior else words[:4]
    for row in mine:
        if row is not prior and row["resolved"] and (set(row["words"]).issubset(words) or _related(text, row["words"])):
            links.add("topic:" + " ".join(row["words"]))
    connections = set(prior["links"] if prior else [])
    connections.update(hashlib.sha256(link.encode()).hexdigest()[:16] for link in links)
    continuing = prior is not None and prior["session"] == session and not prior["resolved"]
    turns = (prior["turns"] if continuing else 0) + 1
    quick = click and continuing and turns <= 2
    # Connections and demonstrated synthesis outweigh jargon. A request for help always wins.
    resolved = click or bool(prior and prior["resolved"] and not friction)
    demonstrated = synthesis or bool(prior and prior.get("synthesis") and not friction)
    resistance = friction or (turns >= 3 and not click and not links and not deeper and
                              (follow or set(words) <= set(topic)))
    if resistance:
        mode = "bridge"
    elif deeper:
        mode = "core" if prior and prior["mode"] in ("deep", "core") else "deep"
    elif len(connections) >= 2 or (connections and (dense or demonstrated)) or (demonstrated and (quick or dense)):
        mode = "core"
    elif dense or connections or demonstrated or quick or (prior and prior["mode"] in ("deep", "core") and not resistance):
        mode = "deep"
    else:
        mode = "body"
    summary = not prior or mode != prior["mode"] or (click and not prior["resolved"])
    guide = _GUIDE[mode]
    if resistance and _recent_pivot(journal, scope):
        guide += " Help them set aside one blocking assumption and try a contrasting case without assigning blame."
    if click:
        guide = "Acknowledge the insight briefly. Check any inference for accuracy. Answer any new question without launching another lesson."
    elif summary and mode in ("deep", "core"):
        guide += " In one short sentence connect the familiar part to what is new, then answer. Never announce a score or level."
    row = {
        "interest": interest, "session": session, "words": topic, "mode": mode, "turns": turns,
        "resolved": resolved, "links": sorted(connections)[:16], "connections": min(16, len(connections)),
        "dense": dense, "synthesis": demonstrated, "quick": quick, "resistance": resistance,
        "lastResolution": turns if click else (prior or {}).get("lastResolution", 0),
    }
    return Flow(guide, {"epoch": epoch, "topics": [row, *[r for r in rows if r is not prior][:199]]})
