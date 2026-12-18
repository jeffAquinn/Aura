"""A note's fields, read by the template in the shelf's README."""

import re
from datetime import date
from itertools import pairwise

FIELDS = ("Status", "Applies to", "Written", "Summary", "Sources", "Found via", "Used in", "Checked against")
CURRENT_DAYS = 180


def day(text):
    """A date written 2026-12-16, or None."""
    try:
        return date.fromisoformat(text) if re.fullmatch(r"\d{4}-\d\d-\d\d", text) else None
    except ValueError:
        return None


class Note:
    """What a note says. Reading it never fails: what is missing or malformed is left empty."""

    def __init__(self, text):
        self.title, self.fields, self.lists, self.repeated, self.stray = "", {}, {}, [], False
        field = ""
        for line in text.lstrip("\ufeff").splitlines():
            named = re.match("(" + "|".join(FIELDS) + r"):\s*(.*)$", line)
            if not self.title and not self.fields and re.match(r"#\s+\S", line):
                self.title = line[1:].strip()
            elif named:
                field = named[1]
                if field in self.fields:
                    self.repeated.append(field)
                self.fields[field], self.lists[field] = named[2].strip(), []
            elif field and (mark := re.match(r"-\s*| {1,3}[-*+](?:\s+|$)|[*+](?:\s+|$)", line)):  # however Markdown marks an item
                self.lists[field].append(line[mark.end():].strip())
                self.stray = self.stray or field not in ("Sources", "Used in")
            elif field and line.strip():
                if self.lists[field]:
                    self.lists[field][-1] += " " + line.strip()
                else:
                    self.fields[field] = (self.fields[field] + " " + line.strip()).strip()
                    self.stray = self.stray or field != "Summary"
            elif line.strip():
                self.stray = True
        self.status = self.fields.get("Status", "")
        self.summary = self.fields.get("Summary", "")
        self.written = day(self.fields.get("Written", ""))
        applies = [part.strip() for part in self.fields.get("Applies to", "").split(",")]
        self.language, self.versions = applies[0], applies[-1] if len(applies) > 1 else ""
        self.library = "" if " ".join(applies[1:-1]).lower() in ("", "any", "none", "standard library", "stdlib") else " ".join(applies[1:-1])
        link, _, when = self.fields.get("Checked against", "").rpartition(",")
        self.checked_link, self.checked = link.strip(), day(when.strip())
        self.uses = []  # (date or None, the decision, the verdict or "")
        for line in self.lists.get("Used in", []):
            use = re.match(r"(\S+)\s+(.*?)\s+[—–-]\s+(adopted|adapted|rejected)$", line)
            self.uses.append((day(use[1]), use[2], use[3]) if use else (None, line, ""))

    def last_use(self, today):
        """The latest recorded decision up to today: the last line of the latest date."""
        dated = [use for use in self.uses if use[0] and use[0] <= today and use[2]]
        latest = max((use[0] for use in dated), default=None)
        return next((use for use in reversed(dated) if use[0] == latest), None)

    def is_checked(self, today):
        return self.checked is not None and 0 <= (today - self.checked).days <= CURRENT_DAYS


def numbers(text):
    return tuple(int(part) for part in text.split(".")) if re.fullmatch(r"\d{1,6}(?:\.\d{1,6}){0,3}", text) else None


def covers(span, version):
    """Whether a note's version range holds this version. What can't be read never matches."""
    span, found = " ".join(span.lower().split()), numbers(version.strip())
    if span in ("any", "all", "any version", "all versions"):
        return True
    if found is None:
        return False
    ends = re.fullmatch(r"([\d.]+)\s*(?:-|–|to)\s*([\d.]+)", span)
    if ends:
        low, high = numbers(ends[1]), numbers(ends[2])
        return bool(low and high) and low <= found and found[: len(high)] <= high
    least = re.fullmatch(r"(?:>=\s*)?([\d.]+?)(\+?)", span)
    if least and (span.startswith(">=") or least[2]):
        low = numbers(least[1])
        return bool(low) and found >= low
    same = numbers(re.sub(r"(?:\.x)+$", "", span))
    return bool(same) and found[: len(same)] == same


# --- the rules ---

LEADS = ("stackoverflow.com", "stackexchange.com", "superuser.com", "serverfault.com", "askubuntu.com", "mathoverflow.net", "stackapps.com",
         "reddit.com", "redd.it", "quora.com", "news.ycombinator.com", "experts-exchange.com", "answers.microsoft.com", "codeproject.com",
         "csdn.net", "segmentfault.com", "teratail.com", "qna.habr.com", "phind.com", "answers.com", "qr.ae", "groups.google.com")
LEAD_NAMES = ("forum.", "forums.", "answers.", "discuss.", "discussion.", "discussions.", "community.", "discourse.")  # how such a site's address usually begins
BLOGS = ("medium.com", "dev.to", "substack.com", "blogspot.com", "wordpress.com", "hashnode.dev", "hashnode.com", "tumblr.com", "ghost.io",
         "hackernoon.com", "towardsdatascience.com", "dzone.com", "c-sharpcorner.com", "livejournal.com", "typepad.com", "blogger.com",
         "bearblog.dev", "write.as", "svbtle.com", "telegra.ph", "mataroa.blog", "stackoverflow.blog")
HIDING = ("translate.goog", "bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "ow.ly", "buff.ly", "rebrand.ly", "cutt.ly", "lnkd.in", "t.ly", "rb.gy",
          "tiny.cc", "shorturl.at", "s.tk", "v.gd")  # their addresses lead to another site without naming it plainly
OPAQUE = ("archive.ph", "archive.today", "archive.is", "archive.li", "archive.vn", "archive.md", "archive.fo")  # a copy whose short link names no original
COPIES = (*OPAQUE, "archive.org", "googleusercontent.com", "12ft.io", "r.jina.ai")  # they show another site's page
LEVELS = ("documentation", "project", "reference", "other")
UNUSED_DAYS, KEPT_DAYS, PROMOTED_AT = 90, 180, 3


def on(host, sites):
    return any(host == site or host.endswith("." + site) for site in sites)


def addresses(link):
    """[(site, what follows it)]: the one a link leads to, then each one named inside it, as in a copy or a
    redirect, however it is escaped. Empty when the link isn't a plain web address to a named site, or when an
    address inside it isn't one."""
    own = re.fullmatch(r"https?://((?:[A-Za-z0-9-]+\.)+[A-Za-z][A-Za-z0-9-]*)\.?(?::\d+)?(?:[/?#][^\s]*)?", link)
    if not own or not link.isprintable():
        return []
    within = link[own.end(1):].lower()
    for _ in range(3):  # an address inside this one may be escaped, and escaped again
        within = re.sub(r"%([0-7][0-9a-f])", lambda code: chr(int(code[1], 16)), re.sub(r"%(?:25)+", "%", within)).lower()
    # Where a visitor came from, named by its site alone, isn't an address the link leads to.
    within = re.sub(r"(?<=[?&])(?:utm_[a-z]+|ref|referrer|source|via)=[a-z0-9.-]*(?=[&#]|$)", "", within)
    found = [(own[1].lower(), within)]
    for inner in re.finditer(r"https?:/+(?:[^/?#@]*@)?", within):
        if not re.match(r"(?:[a-z0-9-]+\.)+[a-z]", within[inner.end():]):
            return []
    for named in re.finditer(r"((?::/+|//)(?:[^/?#@]*@)?)?(?<![a-z0-9.-])((?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*)", within):
        site, rest = named[2], within[named.end():]
        # Without a scheme it may be a file or a package. It counts where an address is expected, or with a page of a listed site.
        copied = any(on(outer, COPIES) for outer, _ in found)
        expected = within[named.start(2) - 1 : named.start(2)] in ("=", ":") or copied
        if named[1] or (expected and site.count(".") > 1) or (on(site, (*BLOGS, *HIDING, *OPAQUE)) and (copied or re.match(r"/[\w@~]", rest))):
            found.append((site, rest))
    return found


def host_of(link):
    """The site an address leads to, or "" when that can't be told: a user name, an escaped letter, a bare
    number, a link shortener or a copy's short link in its place could hide which site it is."""
    found = addresses(link)
    hidden = not found or any(on(site, HIDING) or (on(site, ("bing.com",)) and rest.startswith("/ck/")) for site, rest in found)
    # A copy's short link names its original in its own path, or nowhere: what follows a ?, # or & is only said about it.
    original = r"/(?:[^?#&]*?https?:/|(?:\d{4,14}|newest|oldest)/[a-z0-9-]+\.)"
    return "" if hidden or any(on(site, OPAQUE) and not re.match(original, rest) for site, rest in found) else found[0][0]


def is_lead(link):
    """A question, a forum or a copy of one: it may point to an answer, and is never the source of it. A link
    with no site that can be told (host_of) is no source either, and each caller refuses it first."""
    found = addresses(link)
    if found and any(re.search(r"(?<![a-z0-9-])" + re.escape(site) + r"(?![a-z0-9-])", found[0][1]) for site in LEADS):
        return True
    return any(on(site, LEADS) or site.startswith(LEAD_NAMES) or re.search(r"/forums?(?:[/?#]|$)", rest) or (on(site, ("microsoft.com",)) and "/answers/" in rest) for site, rest in found)


def is_blog(link):
    return any(on(site, BLOGS) for site, _ in addresses(link))


def dated(text):
    """The first day of a date given as 2026, 2026-10 or 2026-10-01, or None."""
    return day(text + {4: "-01-01", 7: "-01"}.get(len(text), ""))


def source_problems(number, line, today):
    """(what is wrong with one source, its level or "", its host)."""
    parts = [part.strip() for part in line.split(" — ")]
    at = next((at for at, part in enumerate(parts) if re.match(r"https?://", part)), 1)
    parts = [" — ".join(parts[:at]), *parts[at:]]  # a page's title may hold the separator too
    if len(parts) != 6 or not all(parts):
        return [f"Source {number} needs six parts with ' — ' between them: title, link, author or maintainer, 'site, date', 'license: …' and 'level: …'."], "", ""
    _, link, author, where, license_, stated = parts
    found, host = [], host_of(link)
    site, _, when = where.rpartition(",")
    first = dated(when.strip())
    if not host:
        found.append(f"Source {number} has no usable link: it must be a plain http or https address that names its site.")
    if not site.strip() or first is None or first > today:
        found.append(f"Source {number} needs its site and its date, as 'site, 2026-10-01', and the date can't be in the future.")
    if not re.fullmatch(r"license:\s*\S.*", license_):
        found.append(f"Source {number} needs its license. If there is none, write 'license: none stated'.")
    match = re.fullmatch(r"level:\s*(documentation|project|reference|other)(?:\s*\((publication|maintainer):\s*([^()]*\S)\s*\))?", stated)
    level = match[1] if match else ""
    if not level:
        found.append(f"Source {number} needs its level: {', '.join(LEVELS)}.")
    if host and is_lead(link):
        found.append(f"Source {number} is a lead (a question-and-answer site or a forum), never a source. Cite what confirms it, and keep only its link under Found via.")
    elif is_blog(link):
        if not (level == "other" and match[2] == "maintainer" and match[3].casefold() == author.casefold()):
            found.append(f"Source {number} is on a blog site. It passes only as a maintainer's own writing: 'level: other (maintainer: <the author named>)'.")
    elif level == "other" and not match[2]:
        found.append(f"Source {number} is at level other: name the publication or the maintainer who wrote it, as 'level: other (publication: …)'.")
    return found, level, host


def form_problems(text):
    found, lines = [], text.splitlines()
    # Indented text is code, unless it goes on from a list item above it.
    within, code = False, bool(re.search(r"(?m)^\s*(?:```|~~~)", text))
    for line in lines:
        indented = re.match(r"(?: {4}|\t)\s*\S", line)
        code = code or bool(indented and not within)
        within = bool(line.strip()) and (bool(re.match(r" {0,3}[-*+]", line)) or (within and not re.match(r"\S", line)))
    if code:
        found.append("It holds a code block. A note is a summary in your own words.")
    # A quotation runs on until an empty line, with or without a mark on each. The next field ends it here.
    quoted = any(one.lstrip().startswith(">") and two.strip() and not two.startswith(tuple(f"{name}:" for name in FIELDS)) for one, two in pairwise(lines))
    pairs = any(line.count(opens) != line.count(closes) for line in lines for opens, closes in ("“”", "«»", "‹›", "「」", "『』"))
    # The same between straight single marks, which are apostrophes too: one that opens after a space or a bracket and closes after a word.
    # A mark after an s may be a possessive's, so it is read both ways. After one word ('settings') it closes a term.
    plain = re.sub(r"`[^`\n]*`", "`", text).replace("‘", " '").replace("’", "'")
    opens, ends = r"(?<![^\s(\[{\"“—–-])'(?=[^\s'])(?!\d\ds\b)", rf"(?!\n(?:{'|'.join(FIELDS)}):)"
    inside = rf"(?:(?<=\w)'(?=\w)|(?<=s)'(?!\w)|{ends}[^'])*"
    for way in (rf"(?:(?<=\w)'(?=\w)|{ends}[^'])*(?<=\S)'(?!\w)", rf"{inside}(?<=[^\ss])'(?!\w)", rf"(?![^\s']+'(?!\w)){inside}(?<=s)'(?!\w)"):
        pairs = pairs or any("\n" in span[0] for span in re.finditer(opens + way, plain))
    if quoted or pairs or any(line.count('"') % 2 or line.count("‘") > len(re.findall(r"’(?!\w)|(?<!\w)’", line)) for line in lines) or re.search(r"(?i)</?(?:blockquote|q|pre)\b", text):
        found.append("It holds a quotation over more than one line.")
    return found


def unclear(note, today):
    """Which records that advice about a note rests on are missing, repeated or can't be read."""
    uses = "Used in" not in note.fields or note.fields["Used in"] or any(
        not use[2] or not use[1] or use[0] is None or use[0] > today for use in note.uses)
    return [name for name, bad in (("Status", note.status not in ("draft", "shelf")), ("Written", note.written is None or note.written > today),
                                   ("Used in", uses)) if bad or name in note.repeated]


def decisions(note, today):
    """The distinct specs, tickets and reviews whose latest verdict, up to today, adopted or adapted it."""
    latest = {}
    for when, what, verdict in sorted((use for use in note.uses if use[0] and use[0] <= today and use[2]), key=lambda use: use[0]):
        latest[" ".join(re.findall(r"\w+", what.lower()))] = verdict
    return {what for what, verdict in latest.items() if what and verdict != "rejected"}


def problems(text, today):
    """(everything that keeps this note from being saved, [(host, level)] of its sources)."""
    note, found, hosts = Note(text), form_problems(text), []
    if not note.title:
        found.append("It has no title: the first line is '# <the practice, in one line>'.")
    for name in FIELDS:
        if name not in note.fields and name != "Found via":
            found.append(f"{name} is missing.")
    found += [f"{name} stands there more than once." for name in dict.fromkeys(note.repeated)]
    if note.stray:
        found.append("It holds text outside the template's fields: only Sources and Used in are lists, and only Summary runs over lines.")
    if "Status" in note.fields and note.status not in ("draft", "shelf"):
        found.append("Status must be draft or shelf.")
    if note.status == "shelf" and len(decisions(note, today)) < PROMOTED_AT:
        found.append("Status is shelf, which takes three distinct decisions that adopted or adapted it.")
    if "Applies to" in note.fields and (not note.language or not readable(note.versions)):
        found.append("Applies to needs a language, a library if there is one, and a version range: 3.10+, 3.10-3.12, 3.x, 3.12 or any.")
    if "Written" in note.fields and (note.written is None or note.written > today):
        found.append("Written needs a date, as 2026-12-16, that isn't in the future.")
    if "Summary" in note.fields and not note.summary:
        found.append("Summary is empty.")
    found += [f"{name} is a list: nothing stands on the line of its name." for name in ("Sources", "Used in") if note.fields.get(name)]
    if "Sources" in note.fields and not note.lists["Sources"]:
        found.append("Sources is empty.")
    levels = []
    for number, line in enumerate(note.lists.get("Sources", []), 1):
        wrong, level, host = source_problems(number, line, today)
        found += wrong
        levels.append("" if wrong else level)
        hosts.append((host or "no usable link", level or "no level"))
    if "other" in levels and not {"documentation", "project", "reference"} & set(levels):
        found.append("A source at level other needs one at a higher level that confirms it.")
    if any(not use[2] or not use[1] or use[0] is None or use[0] > today for use in note.uses):
        found.append("Used in: each line is '<date> <spec, ticket or review> — adopted', adapted or rejected, with a date that isn't in the future.")
    if "Found via" in note.fields and not host_of(note.fields["Found via"]):
        found.append("Found via holds a link and nothing else.")
    if "Checked against" in note.fields:
        host = host_of(note.checked_link)
        if not host or note.checked is None or note.checked > today or is_lead(note.checked_link) or is_blog(note.checked_link):
            found.append("Checked against needs a link to current official documentation and the date it was checked: '<link>, 2026-12-16'.")
    return found, hosts


def readable(span):
    return covers(span, "0") or any(covers(span, number) for number in re.findall(r"\d+(?:\.\d+)*", span))


def due(text, today):
    """What is due. Promotion and removal are only named when every record they rest on can be read."""
    note, found = Note(text), []
    doubt = unclear(note, today)
    if doubt:
        found.append(f"Nothing is said about promotion or removal: {', '.join(doubt)} can't be relied on until repaired.")
    else:
        promoted = note.status == "draft" and len(decisions(note, today)) >= PROMOTED_AT
        age = (today - note.written).days
        used = [use[0] for use in note.uses if use[2] in ("adopted", "adapted")]
        unused = age >= KEPT_DAYS and bool(used) and (today - max(used)).days >= UNUSED_DAYS
        if promoted and unused:
            found.append("Two rules disagree: three distinct decisions adopted or adapted it, which calls for promotion, but it is 180 days old or more "
                         "and 90 days have passed without a use, which calls for removal. Do neither: the user decides.")
        elif promoted:
            found.append("Due for promotion: three distinct decisions adopted or adapted it. Move it to Notes and set Status: shelf.")
        elif unused:
            found.append("Due for removal: it is 180 days old or more, and 90 days have passed without a use.")
        elif not used and age >= UNUSED_DAYS:
            found.append("Due for removal: it was written 90 days ago or more and never used.")
    if note.checked and "Checked against" not in note.repeated and (today - note.checked).days > CURRENT_DAYS:
        found.append("Due for a new check against current documentation: the last one was more than 180 days ago.")
    return found
