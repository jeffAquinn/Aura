"""A lesson's plan, and the check that a finished lesson cites it. The agent writes the lesson: this can
tell whether a source is cited, not whether the lesson teaches well.

A lesson is held to a small form, line by line. Markdown has many ways to hide a task, or to show a number that
cites nothing, and a list of them had a gap in every review. So what isn't in the form is refused, by its line."""

import re
import unicodedata

RULES = """Write the lesson in your own words, with nothing copied from a source, in this form and no other:
A title if you like, as "# …". Then two sections, each once:
## Explanation
What the idea is and why it matters, with at least one number from the list, as [1] or [1, 2]. A numbered item here cites its source too.
## Exercises
One numbered item each, in reading order, of at least three words. Each ends with the number of the source that teaches what it practises, as [2].
Indent what belongs to an exercise, such as its steps, to the start of its text, and number its steps from 1.
No other heading, no link, table, quotation or HTML. Code stands between single backticks, or between lines of three backticks.
Use only numbers from the list. Pages it links to are read with your own tools and their cards.
Then give the lesson here as text, with the same language and topic, to check it."""
LEAST_WORDS = 3
UNSPACED = r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]"  # scripts written without spaces: each character counts
CITED = re.compile(r"\[(\d{1,3}(?:, ?\d{1,3})*)\]")


def unseen(line):
    """Whether it holds a character nobody sees, or a space that isn't an ordinary one."""
    return any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") or (unicodedata.category(c) == "Zs" and c != " ") for c in line)


def sentence_problem(line, start):
    """(what in a line's text could be read in another way than it stands, or "", the text without its code)."""
    if "``" in line or line.count("`") % 2 or "\\`" in line:
        return "put code between single backticks that open and close on the same line", line
    text = re.sub(r"`[^`]*`", "`", line)
    if re.search(r"<[A-Za-z/!?]", text):
        return "HTML isn't read; put code such as List<int> between backticks", text
    if re.search(r"&#?\w+;|\\[^\w\s]", text):
        return "write each character as itself, without a code or a backslash", text
    rest = CITED.sub(lambda found: " " * len(found[0]), text)
    if "[" in rest or "]" in rest or re.search(r"[\w!]\[\d|\]\(", text) or re.match(r"\[[\d, ]+\]:", text[start:]):
        return "square brackets only cite, as [1] or [1, 2] after a space; leave links out, and put code between backticks", text
    return "", text


def read(text):
    """([(kind, indent, what follows, whether the line above is empty)], problems). A kind is "heading" (with its
    name), "item" (with its number or None, where its text starts, and its text), "text" or "rule"."""
    lines, problems, open_items, fence, above = [], [], [], None, True
    for number, line in enumerate(re.sub(r"\r\n?", "\n", text).expandtabs(4).split("\n"), 1):
        def no(why, number=number):
            problems.append(f"Line {number}: {why}.")
        if unseen(line):
            no("it holds a character that can't be seen, or an unusual space; use ordinary ones")
            continue
        indent, bare = len(line) - len(line.lstrip()), line.strip()
        if fence:
            if bare == fence[0] and indent == fence[1]:
                fence, above = None, True
            elif bare and (indent < fence[2] or re.match(r"`{3}|~{3}", bare)):
                no("the code block above isn't closed: close it with the same backticks, at the same indent")
                fence = None
            continue
        if not bare:
            above = True
            continue
        while open_items and open_items[-1] > indent:
            open_items.pop()
        base = open_items[-1] if open_items else 0
        item = re.match(r" *(?:(\d{1,9})[.)]|[-*+])( +)(?=\S)", line)
        if indent - base > 3 or (item and len(item[2]) > 4):
            no("it is indented so far that it reads as code; indent it to the start of the text it belongs to")
        elif opened := re.fullmatch(r"(`{3,})[\w+#.-]*", bare):
            fence = (opened[1], indent, base)
        elif re.match(r"`{3}|~{3}", bare):
            no("open a code block with three backticks on a line of their own")
        elif re.fullmatch(r"(?:[-*_=] *)+", bare):
            if bare == "---" and above and not indent:
                lines.append(("rule", 0, None, above))
            else:
                no("a line of marks makes a heading or a rule of what stands above it; leave it out")
        elif re.match(r"#{1,6}(?: |$)", bare):
            name = bare.strip("# ")
            problem, name = sentence_problem(name, 0)
            if indent or problem:
                no(problem or "a heading starts at the beginning of its line")
            lines.append(("heading", 0, name, above))
        elif bare[0] in ">|" or re.fullmatch(r"(?:\d{1,9}[.)]|[-*+])", bare):
            no("leave out quotations, tables and empty list items")
        else:
            start = item.end() if item else indent
            if item and re.match(r"#{1,6}(?: |$)|[>|]|`{3}|~{3}|(?:\d{1,9}[.)]|[-*+])(?: |$)", line[start:]):
                no("after a list mark comes plain text")
            problem, _ = sentence_problem(line, start)
            if problem:
                no(problem)
            words = re.sub(r"`[^`]*`", "`", line[start:])
            lines.append(("item", indent, (int(item[1]) if item[1] else None, start, words), above) if item else ("text", indent, words, above))
            if item:
                open_items.append(start)
        above = False
    if fence:
        problems.append("The last code block isn't closed.")
    return lines, problems


def wrong(part, name, last):
    """What keeps this part from being sourced, if anything."""
    if len(re.findall(UNSPACED + "|(?:(?!" + UNSPACED + r")[^\W\d_])+", part)) < LEAST_WORDS:
        return [f"{name} is empty or too short: at least three words besides code and numbers."]
    cited = [int(number) for found in CITED.finditer(part) for number in found[1].split(",")]
    if not cited:
        return [f"{name} cites no source from the list, as [1]."]
    if any(not 1 <= number <= last for number in cited):
        return [f"{name} cites a number that isn't on the list. The list is made again for the check: give the same language and topic as for the plan."]
    return []


def lesson_problems(text, last):
    """Everything that keeps a finished lesson from passing. `last`: how many sources the list has."""
    if not last:
        return ["There is no reading list for it, so nothing can be cited."]
    lines, problems = read(text)
    parts, now, items, outside, inner, steps = {}, "", [], False, 0, {}
    told, within = [], []  # the explanation's numbered items, and (where its text starts, its place) of each that is open
    for place, (kind, indent, what, above) in enumerate(lines):
        if kind == "heading":
            name = what.strip(" :*_").lower()
            if name in ("explanation", "exercises") and name not in parts:
                now, parts[name] = name, []
            elif place or re.match(r"\W*exercises?\b", name):  # a title is the first line, and no task
                outside = True
        elif not now or (kind == "rule" and now == "exercises"):
            outside = True
        elif kind == "rule":
            within = []  # it ends every item above it
        elif now == "explanation":
            said = what if kind == "text" else what[2]
            outside = outside or bool(re.fullmatch(r"(?i)\W*exercises?\b[\W\d]*", said) and (above or re.search(r"[*_:]", said)))
            # A line that is all emphasis, on its own, is a heading under another name.
            alone = kind == "text" and (above or lines[place - 1][0] in ("heading", "rule"))
            outside = outside or bool(alone and re.fullmatch(r"\W*(?:\*[^*]+\*|_+[^_]+_+)\W*", said))
            parts[now].append(said)
            while within and indent < within[-1][0] and (kind == "item" or above):
                within.pop()
            if kind == "item" and what[0] is not None:
                within.append((what[1], len(told)))
                told.append("")
            for _, one in within:  # a step's source counts for the item it belongs to
                told[one] += said + "\n"
        else:
            number = what[0] if kind == "item" else None
            # An item belongs to the exercise before it when it is indented to that one's text. A numbered step
            # counts from 1 as well: one that goes on from the exercise's own number is the next exercise.
            step = items and indent >= inner and (number is None or number == 1 or steps.get(indent) == number - 1)
            if kind == "item" and not step:
                items.append(what[2])
                inner, steps = what[1], {}
            elif not items or indent < inner:
                outside = True
            else:
                items[-1] += "\n" + (what if kind == "text" else what[2])
                if number is not None:
                    steps[indent] = number
    if outside:
        problems.append("Something stands outside the form: a lesson is a title, one Explanation and one Exercises, where each exercise is a "
                        "numbered item and what belongs to one is indented to the start of its text.")
    if "explanation" not in parts:
        problems.append("There is no Explanation section.")
    else:
        problems += wrong("\n".join(parts["explanation"]), "The explanation", last)
        if not all(CITED.search(one) for one in told):
            problems.append("A numbered item in the explanation cites no source. A task belongs under Exercises; anything else there ends with its number, as [1].")
    if "exercises" not in parts:
        return [*problems, "There is no Exercises section."]
    if not items:
        problems.append("There are no exercises.")
    for number, exercise in enumerate(items, 1):
        problems += wrong(exercise, f"Exercise {number}", last)
    return problems
