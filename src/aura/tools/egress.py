"""The Egress Gatekeeper: nothing Aura searches for leaves this Mac without the user's approval.

Every web_search query gets its own approval card (brain.py), and nothing is remembered: the same
query asked twice gets two cards. When the user approves one, `Aura.resume` asks this gate for a
grant bound to that approval, that tool call and the exact query. `WebSearch.search` uses the
grant up before any backend runs, so a call that skipped the card, changed the query, or reused a
grant is refused (PermissionDenied) and opens no connection.

Grants live in memory only, keyed by the tool call they answer: a restart drops any that were
approved but not yet used, and the search fails closed. (No signature: in one process, a key would
sit beside the grants it signs and protect nothing. Gemma's review, 2026-11-26.)

A query with characters the user can't see on the card (control, format such as zero-width and
bidi, unassigned, private-use, surrogates, line or paragraph separators, spaces other than U+0020,
and the default-ignorable characters such as variation selectors) is refused before any card is
shown: what the user reads is then exactly what would be sent.
"""

from __future__ import annotations

import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from aura.capabilities import CAPABILITIES

# Unicode general categories a reader can't see or can't trust on a card. Checked on the raw code
# points: normalizing first (NFKC) would turn U+00A0 into a space and let it through.
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"})
# Characters that draw nothing although their category looks harmless: Unicode's
# Default_Ignorable_Code_Point set (DerivedCoreProperties.txt; Python's unicodedata doesn't expose
# it), e.g. variation selectors (Mn), which can carry any bytes invisibly after an emoji, and the
# Hangul fillers (Lo). Plus U+2800 BRAILLE PATTERN BLANK (So), which draws as a space.
INVISIBLE_RANGES = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
    (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x2800, 0x2800),
    (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)


def _invisible(ch: str) -> bool:
    code = ord(ch)
    return any(low <= code <= high for low, high in INVISIBLE_RANGES)


# Tool -> the argument that leaves the Mac. Only these get grants (from the Capability Registry:
# the rows whose floor is "egress"; Phase 1: web search).
GATED: dict[str, str] = {c.name: c.gated_arg for c in CAPABILITIES if c.floor == "egress" and c.gated_arg}

EGRESS_WARNING = "Warning: This action will send a query to the internet. This request leaves your local Mac mini."
QUERY_LINE = "    │ "  # the query follows exactly as it will be sent: not quoted, trimmed or wrapped


class PermissionDenied(PermissionError):
    """An egress the user did not approve, exactly as asked: nothing was sent."""


class HiddenCharacters(PermissionDenied):
    """The query has characters a card can't show (`codes`, e.g. ["U+200B"]): never sent."""

    def __init__(self, codes: list[str]):
        super().__init__(f"The query has characters the card can't show ({', '.join(codes)}).")
        self.codes = codes


def hidden_characters(text: str) -> list[str]:
    """The code points in `text` the user couldn't see on a card, as "U+200B" labels (in order,
    without repeats). Empty means every character is visible (or an ordinary space)."""
    found: list[str] = []
    for ch in text:
        category = unicodedata.category(ch)
        if category in HIDDEN_CATEGORIES or (category == "Zs" and ch != " ") or _invisible(ch):
            label = f"U+{ord(ch):04X}"
            if label not in found:
                found.append(label)
    return found


def visible(query: object) -> bool:
    """Can this query be shown on a card exactly as it would be sent?"""
    return isinstance(query, str) and not hidden_characters(query)


def describe_search(query: str, destinations: str, private: bool = False) -> str:
    """The Egress Gatekeeper's card: the warning, where it goes, and the exact query. (A query with
    characters a card can't show never reaches a card.)"""
    lines = [EGRESS_WARNING,
             f"search the web ({destinations}) for this exact query ({len(query)} characters):",
             QUERY_LINE + query]  # fmt: skip
    if private:
        lines.append("This turn read your private data: check the query contains none of it.")
    return "\n".join(lines)


@dataclass(frozen=True)
class Grant:
    approval_id: str
    tool_call_id: str
    query: str


class EgressGate:
    """Single-use grants for approved egress, one per approved tool call."""

    def __init__(self, record: Callable[..., None] = lambda *a, **k: None) -> None:
        self._grants: dict[str, Grant] = {}
        self._lock = threading.Lock()
        # The audit log (the Observer shows these): a grant and its use carry the query the card
        # showed. A refusal is recorded by the web_search tool, with its reason only.
        self._record = record

    def grant(self, approval_id: str, tool_call_id: str, query: str) -> Grant:
        """Called only by `Aura.resume`, for a web_search the user has just approved."""
        if not (approval_id and tool_call_id):
            raise PermissionDenied("A grant needs the approval and the tool call it answers.")
        if not visible(query):
            raise PermissionDenied("That query has characters the card can't show.")
        made = Grant(approval_id, tool_call_id, query)
        with self._lock:
            self._grants[tool_call_id] = made
        self._record("egress_granted", tool="web_search", query=query, approval=approval_id)
        return made

    def grant_for(self, tool: str, args: dict, approval_id: str | None, tool_call_id: str | None) -> None:
        """Called by `Aura.resume` for every action the user approved: only GATED tools get a grant."""
        if tool in GATED and approval_id and tool_call_id:
            self.grant(approval_id, tool_call_id, args.get(GATED[tool]))

    def revoke(self, tool_call_id: str) -> None:
        """Drop the grant of a tool call that will never run (a stopped or settled turn)."""
        with self._lock:
            self._grants.pop(tool_call_id, None)

    def consume(self, tool_call_id: str | None, query: str) -> Grant:
        """Use up the grant for this tool call, or raise PermissionDenied. The query must be the
        exact one approved (compared code point for code point) and fully visible."""
        if hidden := hidden_characters(query):  # grant() refuses these too: a second line of defence
            raise HiddenCharacters(hidden)
        with self._lock:
            held = self._grants.pop(tool_call_id, None) if tool_call_id else None
        if held is None:
            raise PermissionDenied("No approval for this search: the user hasn't approved it on a card.")
        if held.query != query:
            raise PermissionDenied("This query isn't the one the user approved.")
        self._record("egress_used", tool="web_search", query=held.query, approval=held.approval_id)
        return held

    def pending(self) -> int:
        """How many grants are approved but not yet used (the tests check none are left over)."""
        with self._lock:
            return len(self._grants)


# ── Site grants: the Web Reader (spec firecrawl-web-reader-design.md, T3) ──────────────────────
# The user chose "Ask per site" (2026-12-03): a host is read only once the user has approved it, and
# an approval lasts until they remove it in Settings. The list lives in Aura's data folder, never
# the Vault (ruling D6: an approved Vault write must not widen Aura's reach). An agent without a
# chat card (Neo, Trinity, the Workshop) asks through `ask`, which the app shows as a card; no answer
# in time is a Deny.

SITE_READS = {"read_page": "read this one page", "map_site": "list up to 500 of the site's addresses",
              "crawl_site": "read up to 50 pages under this address"}


# ── a search asked for by an agent with no chat card (search under Claude Code, T1) ───────────────────────

SEARCH_QUERY_CHARS = 300  # a query longer than the card shows whole is refused, never cut (Aura's ruling)
SEARCH_WHO_CHARS = 40
SEARCH_PRIVATE_NOTE = "This session holds your private data: check the query contains none of it."
NOTHING_LEFT = " Nothing left this Mac."


class SearchRequests:
    """Searches an agent's session asks for, each waiting for the user's own answer on a card in the app.

    Apart from the site requests on purpose (Aura's ruling, 2026-12-28): allowing a site request approves its
    host for good, and what it shows is cut to 300 characters. A search is one query, shown whole, allowed
    once. Allow makes a single-use grant for that request and that query, exactly as the chat's card does
    (`EgressGate`); it approves no site, and there is no way to allow searches in general. No answer, Deny, or
    the run ending: refused, and nothing is sent. The row of a request and of a refusal keeps the query's
    length; the query itself is recorded where the chat records it, at the grant and its use."""

    def __init__(self, gate: EgressGate, destinations: Callable[[], str], record: Callable[..., None] = lambda *a, **k: None):
        self.gate, self._destinations, self._record = gate, destinations, record
        self._lock = threading.Lock()
        self._decided = threading.Condition(self._lock)
        self._requests: dict[str, dict] = {}
        self._answers: dict[str, bool] = {}

    @staticmethod
    def shown(query: object) -> str:
        """The query as a card can show it, whole and exactly, or PermissionDenied saying why not."""
        if not isinstance(query, str) or not query.strip():
            raise PermissionDenied("There is no query to search for." + NOTHING_LEFT)
        if len(query) > SEARCH_QUERY_CHARS:  # first: nothing longer is looked through (the code review)
            raise PermissionDenied(f"The query is longer than the card can show ({len(query):,} characters; at most "
                                   f"{SEARCH_QUERY_CHARS}). Ask for a shorter one." + NOTHING_LEFT)  # fmt: skip
        if hidden := hidden_characters(query):  # a line break is one of these: a query is one line
            raise PermissionDenied(f"The query has characters the card can't show ({', '.join(hidden[:5])}); a query is "
                                   "one line of plain text." + NOTHING_LEFT)  # fmt: skip
        return query

    def ask(self, query: object, who: str, timeout: float, stop) -> str:
        """The name of a single-use grant for this query, once the user allowed it on its card. PermissionDenied
        otherwise, with the reason in a sentence: a query that can't be shown, a run that has ended, a Deny, or
        no answer in `timeout` seconds. Only an Allow of this request makes the grant."""
        import time
        import uuid

        query = self.shown(query)
        if stop.is_set():
            raise PermissionDenied("The run ended before the search." + NOTHING_LEFT)
        who = " ".join(str(who).split())[:SEARCH_WHO_CHARS]
        request_id = uuid.uuid4().hex[:12]
        goes_to = self._destinations()  # what the card says: an Allow is for this, and for nothing else
        with self._lock:
            self._requests[request_id] = {"id": request_id, "who": who, "query": query,
                                          "destinations": goes_to, "note": SEARCH_PRIVATE_NOTE}  # fmt: skip
        deadline = time.monotonic() + timeout
        try:
            # Inside the try: a row that can't be written must not leave the request on screen with nobody
            # waiting on it (the code review). Then nothing was asked, and the error is the caller's to say.
            self._record("search_requested", who=who, chars=len(query))
            with self._decided:
                while request_id not in self._answers and not stop.is_set():
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self._decided.wait(min(left, 0.25))
                # In the one hold of the lock that reads the answer: an answer given a moment after the wait
                # ended was taken as given and then dropped (the security review). Now it is refused as late.
                answer = self._answers.pop(request_id, None)
                self._requests.pop(request_id, None)
        finally:
            with self._lock:
                self._requests.pop(request_id, None)
                self._answers.pop(request_id, None)
        if answer is not True:
            why = "denied" if answer is False else "run ended" if stop.is_set() else "no answer"
            self._record("search_denied", who=who, chars=len(query), why=why)
            raise PermissionDenied({"denied": "The user didn't allow this search.", "run ended": "The run ended before the search.",
                                    "no answer": "The user didn't answer the search's card in time."}[why] + NOTHING_LEFT)  # fmt: skip
        if self._destinations() != goes_to:
            # A search key saved or removed while the card waited: the Allow was for the service the card
            # named, and the search would now go elsewhere (Aura's architect review). Asked again, the card is right.
            self._record("search_denied", who=who, chars=len(query), why="destinations changed")
            raise PermissionDenied("Where the search goes changed while its card waited, so it wasn't made. Ask again: "
                                   "the card will say where it goes now." + NOTHING_LEFT)  # fmt: skip
        name = f"search-request:{request_id}"
        try:
            self.gate.grant(name, name, query)
        except BaseException:  # the grant is kept before its row is written: one whose row failed is taken back
            self.gate.revoke(name)
            raise
        return name

    def unsent(self, granted: str, who: str, query: str, why: str) -> None:
        """An allowed search that is not made after all (a hold, or the run ending, after the Allow): its grant
        is given back, and a row says so. Without it the log held an approved query and no word of its end,
        which reads as sent (Aura's architect review)."""
        self.gate.revoke(granted)
        self._record("search_denied", who=" ".join(str(who).split())[:SEARCH_WHO_CHARS], chars=len(query), why=why)

    def pending(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._requests.values()]

    def decide(self, request_id: str, allow: bool) -> bool:
        """The user's answer to a waiting search. False if it's no longer waiting. Nothing is approved here:
        the asking side makes the one grant when it sees the Allow."""
        with self._decided:
            if request_id not in self._requests or request_id in self._answers:
                return False
            self._answers[request_id] = bool(allow)
            self._decided.notify_all()
        return True


def describe_site(tool: str, url: str, host: str, private: bool = False, goal: str = "") -> str:
    """The approval card for a first read from a host: the warning, the exact host, and what's read
    (and, as for a search, a warning when the turn read private data: the address could carry it).
    A crawl's goal is shown too: its words stay here, but it chooses which of the site's pages are
    asked for, and the site sees that choice (code review, 2026-12-27)."""
    goal = " ".join("".join(c if c.isprintable() else " " for c in goal).split())[:200] if isinstance(goal, str) else ""
    checked = "the address and the goal contain" if goal else "the address contains"
    return "\n".join([*([f"This turn read your private data: check {checked} none of it."] if private else []),
        "Warning: This action reads a website. The request leaves your local Mac.",
        f"allow reading from {host} (from now on, until you remove it in Settings):",
        QUERY_LINE + url,
        *([f"Goal (not sent, but it chooses which of the site's pages are read): {goal}"] if goal else []),
        (f"This time: {SITE_READS.get(tool, 'read it')}. Only {host} is reachable; "
         "links to other sites are refused."),
    ])


class SiteGrants:
    """The hosts the user approved for the Web Reader."""

    def __init__(self, path, record: Callable[..., None] = lambda *a, **k: None) -> None:
        self.path = path
        self._record = record
        self._lock = threading.RLock()  # decide() approves under it, and approve() takes it too
        self._decided = threading.Condition(self._lock)
        self._requests: dict[str, dict] = {}  # id → a waiting agent's request
        self._answers: dict[str, bool] = {}
        self._hosts = self._load()

    def _load(self) -> dict[str, dict]:
        from aura.developer.web_reader import WebReaderError, host_of

        try:
            import json

            raw = json.loads(self.path.read_text()).get("hosts", {}) if self.path and self.path.exists() else {}
        except (OSError, ValueError, AttributeError):
            return {}
        kept = {}
        for host, info in raw.items() if isinstance(raw, dict) else ():
            try:
                if host_of(f"https://{host}/") == host:
                    kept[host] = info if isinstance(info, dict) else {}
            except (WebReaderError, TypeError):
                continue
        return kept

    def _save(self) -> None:
        import json
        import os

        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"hosts": self._hosts}, indent=2, sort_keys=True))
        os.replace(tmp, self.path)

    def approved(self, host: str) -> bool:
        with self._lock:
            return host.lower() in self._hosts

    def hosts(self) -> list[str]:
        with self._lock:
            return sorted(self._hosts)

    def approve(self, host: str, by: str) -> None:
        from datetime import UTC, datetime

        from aura.developer.web_reader import host_of

        host = host_of(f"https://{host.strip().lower()}/")  # a host the reader would refuse is never kept
        with self._lock:
            before = dict(self._hosts)
            self._hosts[host] = {"approved_at": datetime.now(UTC).isoformat(timespec="seconds"), "by": by}
            self._keep(before)
        self._record("site_approved", host=host, by=by)

    def _keep(self, before: dict) -> None:
        """Save the hosts, or leave them as they were: what is approved here is what the file says.
        A host written into memory before a save that failed stayed approved until a restart."""
        try:
            self._save()
        except Exception:
            self._hosts = before
            raise

    def remove(self, host: str) -> None:
        with self._lock:
            before = dict(self._hosts)
            removed = self._hosts.pop(host.strip().lower(), None)
            self._keep(before)
        if removed is not None:
            self._record("site_removed", host=host.strip().lower())

    # ── agents without a chat card ───────────────────────────────────────────────────────────

    def ask(self, host: str, who: str, purpose: str, timeout: float, stop, always: bool = False) -> bool:
        """True once `host` is approved: at once if it already is (unless `always`: this one read needs
        the user's answer anyway), else after the user allows the request the app shows. A Deny, a
        Stop (`stop.is_set()`) or no answer in `timeout` seconds is False."""
        import time
        import uuid

        from aura.developer.web_reader import host_of

        host = host_of(f"https://{host.strip().lower()}/")
        if self.approved(host) and not always:
            return True
        request_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._requests[request_id] = {"id": request_id, "host": host, "who": who[:40], "purpose": purpose[:300]}
        self._record("site_requested", host=host, who=who[:40])
        deadline = time.monotonic() + timeout
        try:
            with self._decided:
                while request_id not in self._answers and not stop.is_set():
                    # The user allowed this site on another request's card while this one waited: several
                    # reads of one new site each raise a request, and allowing one is the answer to them all
                    # (code review, packet 24). Not for a read that needs its own answer (`always`).
                    if not always and self.approved(host):
                        break
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self._decided.wait(min(left, 0.25))
                # The user's own answer to this request stands, a Deny included; with none, the site's approval
                # on another request's card is the answer (security review, packet 24).
                answer = self._answers.pop(request_id, None)
                allowed = answer if answer is not None else (not always and self.approved(host))
        finally:
            with self._lock:
                self._requests.pop(request_id, None)
                self._answers.pop(request_id, None)
        if not allowed:
            self._record("site_denied", host=host, who=who[:40])
        return allowed

    def pending(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._requests.values()]

    def decide(self, request_id: str, allow: bool) -> bool:
        """The user's answer to a waiting request. False if it's no longer waiting."""
        with self._decided:  # one step: a request that stopped waiting gets no approval and no answer
            request = self._requests.pop(request_id, None)
            if request is None:
                return False
            if allow:
                self.approve(request["host"], by=f"user, for {request['who']}")
            self._answers[request_id] = bool(allow)
            self._decided.notify_all()
        return True
