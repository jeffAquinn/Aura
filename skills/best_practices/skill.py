"""Best practices: look on the shelf first, say when a search is needed, hold a note to the rules, plan a
lesson (docs/specs/best-practices-tickets.md in the Vault). It reads the Vault and writes nothing. It can't
search either: the agent does that with its own tools, approvals and cards, and stays responsible for it."""

import re
from datetime import date

from lesson import RULES, lesson_problems
from notes import Note, covers, due, numbers, problems, unclear
from query import build, record
from shelf import (
    EVERY_LANGUAGE,
    LISTS,
    MAX_ANSWER,
    PLACE,
    SHELF,
    VAULT,
    Folder,
    block,
    canonical,
    clean,
    entries,
    fitting,
    guides_for,
    link,
    need,
    notes,
    one_note,
    present,
    sections,
    words,
)

TRIGGERS = ("routine", "unfamiliar", "recurring_bug", "competing_approaches", "architecture", "new_pattern", "security", "dependency",
            "broken_assumption", "conflict", "asked")
MODES = ("decide", "check_note", "tutor")
PER_LIST, SECTIONS = 5, 8
MOST_PROBLEMS = 12
# A lesson goes from doing to depth: a tour, then tutorials, courses and books.
LESSON_ORDER = tuple(sorted((item for item in LISTS if item[0] != "cheat sheet"), key=lambda item: ("tutorial", "course", "book").index(item[0])))
TOURS = "Guides/learn-x-in-y-minutes"
TOUR_FILES = {"c#": "csharp", "f#": "fsharp", "node.js": "javascript", "version control systems": "git"}


def say(*lines):
    return "\n".join(line for line in lines if line)


def opened(vault, pins, names):
    """(the folders that may be used, a line for each that is refused, a data line for each missing file)."""
    usable, refused, missing = {}, [], []
    for name in dict.fromkeys(names):
        if not present(vault, name):
            continue
        folder = Folder(vault, name, pins)
        if folder.refused:
            refused.append(f"Refused: {name}, because {folder.refused}. Nothing in it was used.")
            continue
        usable[name] = folder
        missing += [clean(f"Unavailable here: {name}/{rel}") for rel in folder.missing]
    return usable, refused, missing


def matching(vault, language, topic, version, today):
    """The notes about this language and topic: (data lines, how many are current, why the others aren't, how many
    leave a conflict open, what of the shelf wasn't looked at). A note leaves one open when its latest decision
    rejected it, or when its decisions can't be read. Two such notes come first, so that they are shown."""
    current, open_, others = [], [], []
    wanted = need(topic, language)
    version = re.sub(r"^[vV](?=\d)", "", version.strip())
    read, unseen = notes(vault)
    for path, text in read:
        note = Note(text or "")
        if not wanted or canonical(note.language) != language or not wanted <= set(words(f"{note.title} {note.summary} {note.library}")):
            continue
        last, why, where = note.last_use(today), "", others
        if note.library and not set(words(note.library)) <= set(words(topic)):  # whole: its name may hold the language's
            why = "it is about a library; name the library in the topic, and give its version"
        elif last and last[2] == "rejected" and numbers(version) is None:  # it may well be about this version
            why, where = "the latest decision that used it rejected it, and the version given can't be compared with its own", open_
        elif not covers(note.versions, version):
            why = "it doesn't cover the version given" if version.strip() else "it names versions, and none was given"
        elif last and last[2] == "rejected":  # before its age: an old rejection is as much of a conflict
            why, where = "the latest decision that used it rejected it, so the conflict has to be settled first", open_
        elif "Used in" in unclear(note, today):
            why, where = "its Used in list can't be read, so it may have been rejected; check_note names what to repair", open_
        elif not note.is_checked(today):
            why = "it wasn't checked against documentation in the last 180 days"
        elif problems(text, today)[0]:
            why = "it breaks the shelf's rules; check_note names how"
        else:
            where = current
        where.append((path, note, why))
    data, against = [], []
    for number, (path, note, why) in enumerate([*open_[:2], *current, *open_[2:], *others], 1):
        if why:
            against.append(f"note {number}: {why}")
        if number > 5:  # the rest by their paths, so that each can be read
            data.append(f"Note {number} ({'current' if not why else 'not current'}): {clean(f'{PLACE}/{path}')}")
            continue
        data += [f"Note {number} ({'current' if not why else 'not current'}): {clean(f'{PLACE}/{path}')}", clean(note.title), clean(note.summary),
                 f"Applies to: {clean(note.fields.get('Applies to', ''))}", f"Checked against: {clean(note.fields.get('Checked against', ''))}"]
        data += [f"Source: {clean(source)}" for source in note.lists.get("Sources", [])[:2]]
    return data, len(current), against, len(open_), unseen


def library(folder, language, lists=LISTS, most=PER_LIST):
    """(the language's heading in the Library, data lines): its own entries and no others."""
    name, data = "", []
    for kind, rel in lists:
        heading, found = entries(folder.text(rel), language)
        name = name or heading
        found = [(title, url, rest) for title, url, rest in found if link(url) == url]
        data += [f"{kind.capitalize()}: {clean(title, 150)} — {url}" + (f" — {clean(rest, 100)}" if rest else "") for title, url, rest in found[:most]]
        if len(found) > most and most == PER_LIST:
            data.append(f"({len(found) - most} more in Library/{rel})")
    return name, data


def guidance(usable, guides, topic, language, most):
    """Data lines: the guides' sections about the topic. The language's own guides come first, then the closest."""
    about = sorted(((name in EVERY_LANGUAGE, *rank), name, rel, title) for name, only in guides if name in usable
                   for rank, rel, title in sections(usable[name], only, topic, language))[:most]
    return [f"Guide: {clean(f'{name}/{rel}')} — section: {clean(title, 150)}" for _, name, rel, title in about]


def licenses(usable, data):
    return [f"License of {name}: {clean(folder.license)}" for name, folder in usable.items() if any(name in line for line in data)]


def decide(args, vault, today, pins):
    if outcome := args["outcome"].strip().lower():
        return record(outcome, args["text"])
    trigger = args["trigger"].strip().lower()
    if trigger not in TRIGGERS:
        return "Give a trigger: " + ", ".join(TRIGGERS) + "."
    if trigger == "routine":
        return "Decision: routine\nNo research is needed for a routine change."
    language, topic = canonical(args["language"]), args["topic"]
    if not language or not words(topic):
        return "Give a language or subject, and a topic: the need in a few public words."
    found, current, against, unsettled, unseen = matching(vault, language, topic, args["version"], today)
    guides = list(guides_for(language))
    usable, refused, missing = opened(vault, pins, ["Library", *(name for name, _ in guides)])
    heading, listed = library(usable["Library"], language) if "Library" in usable else ("", [])
    about = guidance(usable, guides, topic, language, SECTIONS)
    data = [*found, *about, *listed, *licenses(usable, [*about, *listed]), *missing[:20]]
    if missing:  # outside the data, which is cut at its limit
        refused = [*refused, f"{len(missing)} files of the shelf that belong to this aren't here, so it may hold more than is shown."]
    partly = f"Not looked at: {'; '.join(unseen)}." if unseen else ""
    if current and not unsettled and trigger != "conflict":
        return say("Decision: shelf", f"Research isn't needed: {current} current note{'s' if current > 1 else ''} on the shelf answer{'' if current > 1 else 's'} it."
                   + (" Read them all. If they disagree, treat it as a conflict." if current > 1 else ""),
                   *refused, partly, "Cite the note, and record the decision in its Used in list.") + block(data)
    if current:
        which = {1: "note 1", 2: "notes 1 and 2"}.get(unsettled, f"notes 1 and 2 and {unsettled - 2} others")
        why = ("You named a conflict, so a note alone doesn't settle it." if not unsettled else
               f"There is a conflict to settle: {which} {'was' if unsettled == 1 else 'were'} rejected by the latest decision, or can't be read on it, "
               f"and {current} current note{' says' if current == 1 else 's say'} otherwise.")
    else:
        why = "No current note in this copy of the shelf answers it" + (f" ({'; '.join(against[:5])})." if against else ".")
    query, left = build(heading, language, topic, args["version"], args["error"])
    return say("Decision: research", why, f"Query: {query}" if query else "There are no public words to search with: say the need in general terms, and ask again.",
               f"Left out of the query: {'; '.join(left)}." if left else "",
               "Search with that query as it is, confirm the answer in current documentation, and check the note with check_note before you save it." if query else "",
               *refused, partly,
               "" if listed else "The Library has no entries under that name.") + block(data)


def check_note(args, vault, today):
    text = args["text"]
    if not text.strip():
        return every_note(vault, today)
    path = text.strip().removeprefix(PLACE + "/")
    if "\n" not in path and (path != text.strip() or re.fullmatch(r"(?:Notes|Drafts)/\S.*", path)):
        text = one_note(vault, path)
        if text is None:
            return f"There is no such note that can be read: give a path under {PLACE}/Notes or {PLACE}/Drafts, or the note itself."
    found, hosts = problems(text, today)
    told = ["Note: fails. Nothing is saved until this is repaired:", *(f"- {problem}" for problem in found[:MOST_PROBLEMS]),
            f"- and {len(found) - MOST_PROBLEMS} more" if len(found) > MOST_PROBLEMS else ""] if found else ["Note: passes."]
    if hosts:
        told.append("Check that each source's stated level is right: a blog on a site this skill doesn't know can't be told apart by a rule.")
    return say(*told, *due(text, today)) + block([f"Source {number}: {clean(host)}: {level}" for number, (host, level) in enumerate(hosts, 1)])


def every_note(vault, today):
    """What is due or broken on the whole shelf. The agent does what is due, with its own approvals."""
    (read, unseen), data = notes(vault), []
    for path, text in read:
        if text is None:
            data.append(f"{clean(f'{PLACE}/{path}')}: not read (a link, or too large for a note)")
            continue
        told = due(text, today) + (["It breaks the rules: check it by its path."] if problems(text, today)[0] else [])
        data += [f"{clean(f'{PLACE}/{path}')}: {line}" for line in told]
    if unseen:
        told = f"This isn't the whole shelf. Not looked at: {'; '.join(unseen)}. Check those by their paths. "
        return told + (f"Of the {len(read)} read, these need something:" if data else f"None of the {len(read)} read needs anything.") + block(data)
    return (f"{len(read)} notes in this copy of the shelf; {'nothing is due.' if not data else 'these need something:'} A copy made for an agent leaves "
            "out a note whose name looks private, and one that is being uploaded.") + block(data)


def tutor(args, vault, pins):
    """The reading list is worked out again for the check, so a lesson is held to what is on the shelf now."""
    language, topic = canonical(args["language"]), args["topic"]
    if not language:
        return "Give a language or subject."
    guides = list(guides_for(language)) if words(topic) else []
    usable, refused, missing = opened(vault, pins, ["Library", TOURS, *(name for name, _ in guides)])
    asked = args["language"].strip().lower()
    tour = next((f"{name}.md" for name in (asked, TOUR_FILES.get(language, language)) if TOURS in usable and f"{name}.md" in usable[TOURS].files), "")
    data = [f"Tour: {clean(f'{TOURS}/{tour}')}"] if tour else []
    if "Library" in usable:
        data += library(usable["Library"], language, LESSON_ORDER, 3)[1]
    data += guidance(usable, guides, topic, language, 3)
    whole = len(data)
    data = fitting([f"[{number}] {line}" for number, line in enumerate(data, 1)])  # what is shown is what can be cited
    if missing:
        refused = [*refused, f"{len(missing)} files of the shelf that belong to this aren't here, so the list may be shorter than it should be."]
    if args["text"].strip():
        found = lesson_problems(args["text"], len(data))
        return say("Lesson: fails. Repair it, then check it again:" if found else "Lesson: passes. The explanation and every exercise cite the reading list.",
                   *(f"- {problem}" for problem in found[:MOST_PROBLEMS]), *refused)
    if not data:
        return say("The shelf has no entries for that language or subject, so there is no lesson to plan. Invent no source.", *refused)
    return say("Lesson plan: read in this order.", *refused, "The shelf has more on it: more was left out, because the answer is at its limit." if len(data) < whole else "", RULES) + block(data)


def run(args, vault=VAULT, today=None, pins=SHELF):
    given = {name: str(args.get(name) or "") for name in ("mode", "trigger", "language", "topic", "version", "error", "outcome", "text")}
    mode = given["mode"].strip().lower()
    if mode not in MODES:
        return "Give a mode: " + ", ".join(MODES) + "."
    told = answer(mode, given, vault, today or date.today(), pins)
    if len(told) > MAX_ANSWER:  # never a cut block: the sandbox would show one without its end
        return "The answer is too long to show. Ask for a narrower topic, or check one note at a time."
    return told


def answer(mode, given, vault, today, pins):
    if mode == "tutor":
        return tutor(given, vault, pins)
    return check_note(given, vault, today) if mode == "check_note" else decide(given, vault, today, pins)
