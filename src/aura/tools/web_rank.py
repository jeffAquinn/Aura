"""Which pages of a site to read for a goal, and how good a read page is (the goal-directed read).

Pure functions: nothing here reads the web. A goal is matched, on this Mac, against the words in
each address the site map gave (the map has addresses only), so it suits sites whose paths say what
a page is about, as documentation does. The goal's text is never sent; the site still sees which of
its pages are read, as it does for any read. A page's flags are plain words for the person and the
model; a flagged page is still returned, never rewritten.
"""

from __future__ import annotations

import math
import re
from urllib.parse import urlsplit

MAX_RANKED = 50  # the reader's page limit: a goal never raises it
GOAL_CHARS = 2_000
TEXT_CHARS = 40_000  # of a page, for its flags and for telling copies: enough to judge, and bounded work
FEW_CHARS = 200
MANY_LINKS = 10
LINK_SHARE = 0.6
SAME_SHARE = 0.9  # of two pages' five-word runs
RUN = 5

# Pages that are about the site, not its subject.
NOISE = frozenset({"login", "logout", "signin", "signup", "register", "account", "cart", "checkout", "tag", "tags",
                   "author", "authors", "feed", "rss", "print", "share", "search", "privacy", "terms", "cookies",
                   "legal", "unsubscribe"})  # fmt: skip
# Pictures, fonts, styles and downloads. Not ".js", ".json" or ".xml": "/guides/next.js" is a page.
FILES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".map", ".zip", ".gz", ".tar", ".dmg",
         ".exe", ".mp3", ".mp4", ".mov", ".woff", ".woff2", ".ttf")  # fmt: skip
STOP = frozenset({"a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how", "i", "in",
                  "is", "it", "my", "of", "on", "or", "that", "the", "this", "to", "what", "when", "where", "which", "who",
                  "why", "will", "with", "you", "your"})  # fmt: skip
NEEDS_SCRIPT = re.compile(r"(?:enable|requires?|need(?:s)? to enable|turn on) (?:javascript|js\b)|javascript is (?:disabled|required)",
                          re.IGNORECASE)  # fmt: skip
# What a page says when it stands in for the one asked for and wants the reader shown to be a person. On a page
# of very little text one such phrase is enough, wherever it stands, a link's label included (BOT_CHECK). A
# check's page can run a little longer, with a line about the connection and an id (packet 34): up to
# SHORT_CHARS of the page's own words, two different ones of the phrases only such a page says are asked for
# (CHECK_PHRASES). "Security check" and "captcha" are not among those: a page of help for signing in says both.
SHORT_CHARS = 600
BOT_CHECK = re.compile(r"just a moment|checking your browser|(?:verify(?:ing)?|confirm) (?:that )?you are (?:a )?human|"
                       r"are you a robot|not a robot|press (?:and|&) hold|attention required|security check|captcha|"
                       r"cookies to continue", re.IGNORECASE)  # fmt: skip
CHECK_PHRASES = tuple(re.compile(phrase, re.IGNORECASE) for phrase in (
    r"just a moment", r"checking your browser", r"(?:verify(?:ing)?|confirm) (?:that )?you are (?:a )?human",
    r"are you a robot|not a robot", r"press (?:and|&) hold", r"attention required", r"cookies to continue",
    r"review the security of your connection", r"\bray id:? ?[0-9a-f]{8,}"))  # fmt: skip
# What a short page says when the site has no such page but answers as if it had (a "not found" page sent with
# 200). Each phrase is about this page: "this page", "that URL", "the requested link"... "Our office has moved",
# "your file has been deleted", "the export link has been removed", "a page that has been deleted stays in the
# bin" and "can't find the right page?" say nothing of the kind (Aura's two reviews of packet 34). Or a line of
# the page is nothing but "404" or "Not found" ("# 404 Squadron" is not one). Judged a line at a time on the
# page's own words, without the labels of its links: a menu ahead of the message doesn't hide it, and a phrase
# can't be pieced together from a heading and the sentence after it. Only the lines that begin in the page's
# opening are judged, and only where its own words are few, since an article about the 404 status is long.
OPENING_CHARS = 200
_THING = r"(?:page|url|link|document|resource|content)"
_THIS = r"\b(?:this|that|the(?: requested)?) "
_CANT = r"(?:could ?n[o'\u2019]t|can(?:['\u2019]t| ?not)|unable to|did ?n[o'\u2019]t)"
NOT_FOUND = re.compile(
    rf"{_THIS}{_THING}\b[^.!?]{{0,60}}?(?:not found|{_CANT} be found|does ?n[o'\u2019]t exist|no longer exists?|"
    rf"is (?:no longer|not|n[o'\u2019]t) available|(?:has|have|may have) (?:been )?(?:moved|removed|deleted))|"
    rf"{_CANT}(?: seem to)? find {_THIS}{_THING}\b(?![^.!?]{{0,80}}\?)", re.IGNORECASE)  # fmt: skip
NOT_FOUND_LINE = re.compile(r"^(?:#+[ \t]+)?(?:(?:error[ \t]*)?404(?:[ \t]*[-:\u2013\u2014]?[ \t]*(?:error|(?:page[ \t]+)?not[ \t]+found))?|"
                            r"(?:page[ \t]+)?not[ \t]+found)[ \t]*[.!]?[ \t]*$", re.IGNORECASE)  # fmt: skip
# A bounded, possessive label: a page of "[" with no "]" can't make this look again and again (code review).
LINK = re.compile(r"\[([^\]\n]{0,300}+)\]\([^)\s]{0,2000}+\)")


def _stem(word: str) -> str:
    """A word without its common endings, so 'errors' meets 'error' and 'handling' meets 'handle'."""
    for ending in ("ies", "ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)] + ("y" if ending == "ies" else "")
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def _words(text: str) -> list[str]:
    return [_stem(word) for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in STOP]


def _place(link: object) -> tuple[str, str, str] | None:
    """An address the Web Reader would read, as (host, path, query), or None for anything else: its
    own rule decides (https, a site's name, the standard port, no sign-in part, no hidden characters),
    so one odd entry in a site's map is left out here and never fails the whole read."""
    from aura.developer.web_reader import WebReaderError, host_of

    if not isinstance(link, str):
        return None
    try:
        host = host_of(link)
        parts = urlsplit(link.strip())
    except (WebReaderError, ValueError):
        return None
    return host, parts.path or "/", parts.query


def rank(goal: str, links: list[str], under: str, limit: int) -> list[str]:
    """Up to `limit` of `links` to read for `goal`, best first. See `ranked`, which also says how many matched."""
    return ranked(goal, links, under, limit)[0]


def ranked(goal: str, links: list[str], under: str, limit: int) -> tuple[list[str], int]:
    """Up to `limit` of `links` to read for `goal`, best first, and how many of the site's addresses
    matched the goal at all. Only addresses the Web Reader would read, on `under`'s site and in its
    section, without pictures, downloads, repeats or pages about the site itself (a login, a tag list)
    unless the goal names one. `under` itself comes first, as the page asked for. Where nothing
    matches, or the goal has no usable word, the site's own order is kept and the count is 0."""
    start = _place(under)
    limit = min(limit, MAX_RANKED) if isinstance(limit, int) else 0
    if start is None or limit <= 0:
        return [], 0
    host, start_path, _ = start
    places = [(place, link) for link in (links if isinstance(links, list) else [])
              if (place := _place(link)) is not None and place[0] == host]  # fmt: skip
    # The section: what lies under the address as a folder ("/3" means "/3/…", as a crawl of it does). An
    # address that names a page ("/guide/intro.html"), or has nothing under it, means the folder it is in.
    folder = start_path if start_path.endswith("/") else start_path + "/"
    last = start_path.rstrip("/").rsplit("/", 1)[-1]
    if not start_path.endswith("/") and ("." in last or not any(place[1].startswith(folder) for place, _ in places)):
        folder = start_path.rsplit("/", 1)[0] + "/"
    wanted = set(_words(goal[:GOAL_CHARS] if isinstance(goal, str) else ""))
    kept: dict[tuple[str, str], str] = {(start_path.rstrip("/"), start[2]): under.strip()}
    for place, link in places:
        if not place[1].startswith(folder) or place[1].lower().endswith(FILES):
            continue
        steps = [step for step in place[1].lower().split("/") if step]
        if any(step in NOISE and _stem(step) not in wanted for step in steps):
            continue
        kept.setdefault((place[1].rstrip("/"), place[2]), link.strip().split("#", 1)[0])
    first, *rest = kept.items()
    matched = 0
    if wanted and rest:
        told = [_words(f"{path} {query}") for (path, query), _ in rest]
        average = sum(map(len, told)) / len(told) or 1.0
        seen = {word: sum(word in words for words in told) for word in wanted}

        def score(words: list[str]) -> float:  # BM25: a rare word counts for more, a long address for less
            total = 0.0
            for word in wanted:
                count = words.count(word)
                if count:
                    rarity = math.log(1 + (len(told) - seen[word] + 0.5) / (seen[word] + 0.5))
                    total += rarity * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * len(words) / average))
            return total

        scores = [score(words) for words in told]
        matched = sum(1 for value in scores if value > 0)
        # Among matches, the better then the shallower; what didn't match keeps the site's own order.
        order = sorted(range(len(rest)), key=lambda i: (-scores[i], rest[i][0][0].count("/") if scores[i] > 0 else 0, i))
        rest = [rest[i] for i in order]
    return [link for _, link in [first, *rest]][:limit], matched


def in_order(chosen: list[str], urls: list[str]) -> list[int]:
    """The places of `urls` (pages as they came back) put in the order of `chosen` (as they were asked for):
    several are read at once, so they can come back in any order. A page not asked for by that address goes last."""
    asked = {address.split("#", 1)[0].rstrip("/"): place for place, address in enumerate(chosen)}
    return sorted(range(len(urls)), key=lambda i: (asked.get(urls[i].split("#", 1)[0].rstrip("/"), len(chosen)), i))


def _text(markdown: object) -> str:
    return markdown[:TEXT_CHARS] if isinstance(markdown, str) else ""


def quality(markdown: str) -> list[str]:
    """What is wrong with a read page, in plain words, or [] when nothing is: 'very little text',
    'mostly links', 'may need JavaScript', 'may be a bot check', "may be a 'not found' page"."""
    text = _text(markdown)
    labels = LINK.findall(text)
    visible = " ".join(LINK.sub(lambda m: m.group(1), text).split())
    flags = []
    if len(visible) < FEW_CHARS:
        flags.append("very little text")
    elif len(labels) >= MANY_LINKS and sum(map(len, labels)) > LINK_SHARE * len(visible):
        flags.append("mostly links")
    if flags == ["very little text"] and NEEDS_SCRIPT.search(visible):
        flags.append("may need JavaScript")
    prose = " ".join(LINK.sub(" ", text).split())  # the page's own words, without its links' labels
    if "very little text" in flags and BOT_CHECK.search(visible):  # as shipped: one phrase, a link's label included
        flags.append("may be a bot check")
    elif len(prose) < SHORT_CHARS:
        if sum(bool(phrase.search(prose)) for phrase in CHECK_PHRASES) >= 2:
            flags.append("may be a bot check")
        elif _says_not_found(LINK.sub(" ", text)):
            flags.append("may be a 'not found' page")
    return flags


def _says_not_found(words: str) -> bool:
    """Does a short page say, in its opening, that it is not the page asked for? `words`: the page without the
    labels of its links, line breaks kept. A line at a time, and only lines that begin within OPENING_CHARS of
    the page's own words."""
    seen = 0
    for line in words.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if seen >= OPENING_CHARS:
            break
        if NOT_FOUND_LINE.search(line) or NOT_FOUND.search(line):
            return True
        seen += len(line) + 1
    return False


def _runs(markdown: object) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", _text(markdown).lower())
    return {tuple(words[i : i + RUN]) for i in range(len(words) - RUN + 1)}


def near_duplicates(pages: list[str]) -> set[int]:
    """The places of pages that say nearly what an earlier page in the list said (the later copies)."""
    seen: list[set[tuple[str, ...]]] = []
    copies: set[int] = set()
    for place, page in enumerate(pages if isinstance(pages, list) else []):
        runs = _runs(page)
        # Of the LARGER page: a long article that merely contains a short earlier page (a header, a stub) is no copy.
        if runs and any(len(runs & earlier) >= SAME_SHARE * max(len(runs), len(earlier)) for earlier in seen):
            copies.add(place)
        elif runs:
            seen.append(runs)
    return copies
