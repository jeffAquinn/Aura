"""A diagnosis protocol. This does not run commands, alter code, or claim a root cause.

A supplied root-cause chain is reviewed as data and always reported as a proposal.
"""

import json
import re

FIELD_LIMIT = 500
MAX_LINKS = 12
MAX_BRANCHES = 5
FLAG_LINKS = 7
RAW_LIMIT = 1_000_000
OUTPUT_LIMIT = 7_900
PROPOSAL = "This chain is a proposal. It is not a proven cause."
PERSON_WORDS = frozenset(
    "he she they someone somebody nobody user developer engineer reviewer operator author"
    " maintainer team neo trinity aura".split()
)
BLAME_PHRASES = tuple(
    tuple(phrase.split())
    for phrase in (
        "forgot", "forgets", "forgotten", "careless", "carelessly", "lazy", "sloppy", "negligent",
        "neglected", "overlooked", "mistake", "mistakes", "mistaken", "missed", "should have",
        "failed to", "did not", "didn't", "never checked",
    )
)
ERROR_PHRASES = (("human", "error"), ("user", "error"), ("operator", "error"))
BLAME_WINDOW = 4


def words(text: str) -> list:
    """Lower-case whole words; an apostrophe inside a word keeps it whole (didn't, user's)."""
    return re.findall(r"\w+(?:'\w+)*", text.lower().replace("’", "'"))


def is_person(word: str) -> bool:
    # "user's" or "they're" still mention the person, as a whole-word match would.
    return word.split("'")[0] in PERSON_WORDS


def blame_at(tokens: list, start: int) -> int:
    """Return the length of the blame phrase starting at start, or 0."""
    for phrase in BLAME_PHRASES:
        if tuple(tokens[start:start + len(phrase)]) == phrase:
            return len(phrase)
    return 0


def blames_someone(root: str) -> bool:
    tokens = words(root)
    for start in range(len(tokens)):
        if tuple(tokens[start:start + 2]) in ERROR_PHRASES:
            return True
        size = blame_at(tokens, start)
        if not size:
            continue
        # a) a person-or-role word within the four words before the blame word
        if any(is_person(word) for word in tokens[max(0, start - BLAME_WINDOW):start]):
            return True
        # b) blame word, "by", optional "the" or "a", person-or-role word
        after = tokens[start + size:start + size + 3]
        if after[:1] == ["by"]:
            rest = after[2:] if after[1:2] in (["the"], ["a"]) else after[1:2]
            if rest and is_person(rest[0]):
                return True
    return False


def clean(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:5_000]


def plan(symptom: str, scope: str) -> list:
    phases = [
        ("1. Reproduce", "Define the smallest repeatable input, environment, and expected versus actual result."),
        ("2. Minimise", "Remove unrelated inputs until the failure still occurs at the smallest useful seam."),
        ("3. Hypothesise", "List competing causes and state what evidence would falsify each one."),
        ("4. Instrument", "Add or inspect the narrowest safe observation needed to distinguish the hypotheses."),
        ("5. Root cause", "Work back from the symptom, one why at a time. Give each answer the observation that supports it. Split independent causes into branches. Read the chain backwards with 'therefore' to test it."),
        ("6. Fix", "Choose the smallest change justified by the evidence; do not broaden scope."),
        ("7. Regression proof", "Demonstrate the original reproduction is now green and nearby behavior still works."),
        ("8. Retro", "If discovery or proof was difficult, propose one guardrail for review."),
    ]
    lines = ["# Diagnosis Plan", "", f"**Symptom:** {symptom}", f"**Scope:** {scope}", "", "## Gated phases"]
    for title, instruction in phases:
        lines += [f"### {title}", f"- {instruction}", "- Gate: record evidence before continuing."]
    lines += ["", "## Constraint", "A plausible explanation is not a diagnosis. Do not implement a fix until the reproduction and discriminating evidence exist."]
    return lines


def parse_chain(value: object) -> list:
    """Return a list of links (dicts of cleaned strings). Raise ValueError or TypeError with a short reason."""
    if not isinstance(value, list):
        raise TypeError("a chain must be a JSON array")
    links = []
    for number, item in enumerate(value, 1):
        if not isinstance(item, dict):
            raise TypeError(f"link {number} is not an object")
        link = {}
        for field in ("why", "answer", "evidence"):
            text = item.get(field, "")
            if not isinstance(text, str):
                raise TypeError(f"link {number} field '{field}' is not a string")
            link[field] = clean(text)[:FIELD_LIMIT]
        links.append(link)
    return links


def load(raw: str) -> object:
    if len(raw) > RAW_LIMIT:
        raise ValueError(f"the value is longer than {RAW_LIMIT:,} characters")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("it is not valid JSON") from None


def review(links: list) -> list:
    shown = links[:MAX_LINKS]
    lines = []
    if len(links) > MAX_LINKS:
        lines.append(f"Only the first {MAX_LINKS} of {len(links)} links were reviewed; the rest were left out.")
    for number, link in enumerate(shown, 1):
        lines.append(f"{number}. Why: {link['why']} / Answer: {link['answer']} / Evidence: {link['evidence'] or '(none)'}")
    if not shown:
        lines.append("(no links)")
    answers = [link["answer"] for link in reversed(shown) if link["answer"]]
    lines.append("Read backwards: " + (" therefore ".join(answers) if answers else "(nothing to read)"))
    flags = [f"Link {n} has no evidence. Say what to measure next." for n, link in enumerate(shown, 1) if not link["evidence"]]
    root = links[-1]["answer"] if links else ""
    if root and blames_someone(root):
        flags.append("The root names a person or role. Look for the condition that allowed it.")
    if not root:
        flags.append("This branch has no root. Leave it open and say what is unknown.")
    if len(links) > FLAG_LINKS:
        flags.append("More than seven links. Stop where the evidence runs out.")
    lines += ["Flags:"] + [f"- {flag}" for flag in flags] if flags else ["Flags: none"]
    return lines


def chain_section(chain_raw: str, branches_raw: str) -> list:
    lines = []
    if chain_raw:
        try:
            lines += review(parse_chain(load(chain_raw)))
        except (ValueError, TypeError) as error:
            lines.append(f"The chain could not be read: {error}.")
    if branches_raw:
        try:
            value = load(branches_raw)
            if not isinstance(value, list):
                raise TypeError("branches must be a JSON array of chains")
            branches = []
            for number, branch in enumerate(value, 1):
                try:
                    branches.append(parse_chain(branch))
                except (ValueError, TypeError) as error:
                    raise ValueError(f"branch {number}: {error}") from None
        except (ValueError, TypeError) as error:
            lines.append(f"The chain could not be read: {error}.")
        else:
            if len(branches) > MAX_BRANCHES:
                lines.append(f"Only the first {MAX_BRANCHES} of {len(branches)} branches were reviewed; the rest were left out.")
            for number, links in enumerate(branches[:MAX_BRANCHES], 1):
                lines += ["", f"### Branch {number}"] + review(links)
            if not branches:
                lines.append("(no branches)")
    return lines


def fit(head: list, body: list) -> str:
    """Join, shortening the review body so the whole text stays under Aura's limit."""
    tail = ["", PROPOSAL]
    note = "[The review was shortened to fit the output limit; later lines were left out.]"
    text = "\n".join(head + body + tail) + "\n"
    while len(text) > OUTPUT_LIMIT and body:
        body = body[:-1]
        text = "\n".join(head + body + [note] + tail) + "\n"
    return text


def run(args: dict) -> str:
    if not isinstance(args, dict):
        args = {}
    symptom = clean(args.get("symptom")) or "No symptom was supplied."
    scope = clean(args.get("scope")) or "not yet bounded"
    head = plan(symptom, scope)
    chain_raw = str(args.get("chain") or "").strip()
    branches_raw = str(args.get("branches") or "").strip()
    if not chain_raw and not branches_raw:
        return "\n".join(head) + "\n"
    try:
        body = chain_section(chain_raw, branches_raw)
    except Exception:  # noqa: BLE001 - never raise on any input
        body = ["The chain could not be read: unexpected input."]
    return fit(head + ["", "## Chain review"], body)
