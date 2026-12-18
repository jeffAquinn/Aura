"""The search query, built only from words known to be public, and what to record when research fails.

Nothing is stripped from free text: a word goes in because it is on a list here, or is a heading of the
verified Library. Everything else stays out, and the agent is told so. A version never goes in, because its
digits could be private. This can't stop an agent from typing another query: the Egress Gatekeeper's card,
which shows the query to the user, is the control."""

import re

from notes import host_of, is_blog, is_lead
from shelf import block, clean, fitting, link, words

TOPICS = """access control|accessibility|algorithm|alerting|api|api design|api versioning|architecture|async|asynchronous|atomic write
authentication|authorization|backpressure|backup|benchmark|branching|build|cache|caching|certificate|cli|clean architecture|code review
code style|comment|compatibility|compiler|concurrency|configuration|connection pool|containers|continuous delivery|continuous integration
cookie|cors|coverage|cross-site request forgery|cross-site scripting|cryptography|csrf|data structure|data validation|database|deadlock
debugging|dependency|dependency injection|dependency management|deployment|deserialization|design pattern|docker|documentation
domain-driven design|encryption|environment variable|error|error handling|event loop|event-driven|exception|exception handling|feature flag
file handling|file upload|formatting|functional programming|garbage collection|generics|graceful shutdown|graphql|hashing|health check
http|idempotency|immutability|import|index|infrastructure as code|inheritance|input validation|integration testing|interface|iterator
json|kubernetes|latency|layout|lifetime|linting|load balancing|localization|locking|logging|memory leak|memory management|memory safety
message queue|metric|microservice|middleware|migration|mocking|monitoring|monorepo|naming|networking|null safety|oauth|object-oriented
observability|optimization|orm|ownership|package|packaging|pagination|parallelism|parsing|password|password storage|path traversal
performance|permission|project structure|property-based testing|race condition|rate limiting|readability|recursion|refactoring
regular expression|release|replication|resource management|rest|retry|rollback|sandboxing|scaling|schema|secret management|secret
secure coding|security|semantic versioning|serialization|session management|sharding|sql injection|state management|static analysis
streaming|string formatting|structured logging|subprocess|supply chain|tdd|test|testing|thread|thread safety|timeout|tls|tracing
transaction|type|type checking|type hint|unicode|unit testing|validation|version control|virtual environment|web security|websocket|xss"""
ERRORS = """ArithmeticError AssertionError AttributeError BlockingIOError BrokenPipeError ChildProcessError ConnectionAbortedError
ConnectionError ConnectionRefusedError ConnectionResetError EOFError FileExistsError FileNotFoundError FloatingPointError ImportError
IndentationError IndexError InterruptedError IsADirectoryError KeyError KeyboardInterrupt LookupError MemoryError ModuleNotFoundError
NameError NotADirectoryError NotImplementedError OSError OverflowError PermissionError ProcessLookupError RecursionError ReferenceError
RuntimeError StopIteration SyntaxError SystemError TimeoutError TypeError UnboundLocalError UnicodeDecodeError UnicodeEncodeError
ValueError ZeroDivisionError AggregateError RangeError URIError ArrayIndexOutOfBoundsException ClassCastException ClassNotFoundException
ConcurrentModificationException IllegalArgumentException IllegalStateException IOException NoSuchElementException NullPointerException
NullReferenceException NumberFormatException OutOfMemoryError StackOverflowError UnsupportedOperationException EACCES EADDRINUSE EAGAIN
ECONNREFUSED ECONNRESET EEXIST EINVAL EMFILE ENOENT ENOMEM ENOSPC EPERM EPIPE ETIMEDOUT SIGABRT SIGBUS SIGKILL SIGSEGV SIGTERM"""
# With commas: a run of codes and spaces reads as a card number to the Vault's privacy screen.
STATUSES = (400, 401, 403, 404, 405, 408, 409, 410, 412, 413, 415, 422, 425, 426, 428, 429, 431, 500, 501, 502, 503, 504, 505, 507, 508)
# The order of trust for what an agent cites (the plan's source order; the project's own constraints come before all of them).
LEVELS = ("documentation", "project", "reference", "other")
OUTCOMES = ("denied", "unavailable", "obsolete", "conflict")

_PHRASES = {tuple(words(phrase)): phrase for phrase in re.split(r"[|\n]", TOPICS)}
_ERRORS = {name.lower(): name for name in (*ERRORS.split(), *map(str, STATUSES))}


def topics(text):
    """(the listed topics found in it, longest first at each place; whether anything else was in it)."""
    said, found, other, at = words(text), [], False, 0
    while at < len(said):
        size = next((n for n in (4, 3, 2, 1) if tuple(said[at: at + n]) in _PHRASES and len(said[at: at + n]) == n), 0)
        if size:
            found.append(_PHRASES[tuple(said[at: at + size])])
        else:
            other = True
        at += size or 1
    return list(dict.fromkeys(found))[:3], other


def build(heading, language, topic, version, error):
    """(the query, or "" when nothing public is left to ask; what was left out of it, by field)."""
    found, other = topics(topic)
    known = _ERRORS.get(error.strip().lower(), "")
    name = re.sub(r"[^\w .+#&/-]", "", heading, flags=re.ASCII).strip()[:60]  # of the Library once it was verified, never of the input
    left = []
    if language and not name:
        left.append("the language or subject (it isn't a heading of the verified Library)")
    if other:
        left.append("words of the topic that aren't on the skill's list")
    if version.strip():
        left.append("the version (check it in the documentation you open)")
    if error.strip() and not known:
        left.append("the error (it isn't a standard name or code)")
    asked = [part for part in (name, *found, known) if part]
    return (" ".join([*asked, "best practices documentation"]) if asked else ""), left


def given_sources(text):
    """([(number, level, data line)] for each source the agent gave as `level | title | link`, how many were
    left out: a lead, such as a Stack Overflow page, a blog given as anything but `other`, or one whose link
    doesn't plainly name its site)."""
    found, left, pages = [], 0, set()
    for line in text.splitlines():
        level, _, rest = line.partition("|")
        title, _, address = rest.rpartition("|")  # a page's title may hold the separator too
        parts = [level.strip(), title.strip(), address.strip()]
        if not line.strip():
            continue
        if parts[0].lower() not in LEVELS or not parts[1] or link(parts[2]) != parts[2] or not host_of(parts[2]) or is_lead(parts[2]) or (
                is_blog(parts[2]) and parts[0].lower() != "other"):
            left += 1
            continue
        page = re.sub(r"^https?://(?:www\.)?|[#].*$|/$", "", re.sub(r"#.*$", "", parts[2])).lower()
        if page in pages:  # the same page again is no second source
            continue
        pages.add(page)
        number = len(found) + 1
        found.append((number, parts[0].lower(), f"Source {number} ({parts[0].lower()}): {clean(parts[1], 150)} — {parts[2]}"))
    return found, left


def record(outcome, text):
    """What the agent must record. Only sources it gave are ever named."""
    if outcome not in OUTCOMES:
        return "Give an outcome: " + ", ".join(OUTCOMES) + "."
    start = f"Outcome: {outcome}\n"
    if outcome in ("denied", "unavailable"):
        why = "the search was denied" if outcome == "denied" else "research wasn't available"
        return (f"{start}Record the limit: {why}, so established practice wasn't checked. Cite nothing new. "
                "Decide from the project's own constraints and what the shelf already holds, and say that this is what you did.")
    sources, left = given_sources(text)
    if left:
        start += (f"{left} of the sources given {'was' if left == 1 else 'were'} left out: a question-and-answer site or a forum is only a lead, a blog stands at level other, "
                  "and each source needs a level, a title and a plain web address.\n")
    if outcome == "obsolete":
        documents = [line for _, level, line in sources if level == "documentation"]
        if not documents:
            return (f"{start}Current documentation wins over an older answer. No documentation was given, so nothing is cited: "
                    "open the current documentation first, and give it here as: documentation | title | link.")
        return (f"{start}Current documentation wins. Record that the older answer is out of date, and why, and cite the documentation below."
                + block(documents))
    if len(sources) < 2:
        return f"{start}Name the two sources that disagree, one a line: level | title | link. Levels: {', '.join(LEVELS)}."
    shown = [line for _, _, line in sources]
    if fitting(shown) != shown:  # a ruling never rests on a source the answer has no room to show
        return f"{start}These sources are too long to show together, so none is ruled on. Give only the sources that disagree: two always fit."
    best = min(LEVELS.index(level) for _, level, _ in sources)
    first = [number for number, level, _ in sources if LEVELS.index(level) == best]
    if len(first) == 1:
        rule = f"Follow source {first[0]}, which stands highest in the source order, and say why the other doesn't apply."
    else:
        rule = "The highest of them are on the same level, so the order doesn't settle it: give both to whoever decides, and record the choice and its reason."
    return f"{start}Record both sources and the disagreement. {rule} The project's own constraints come before any of them." + block(shown)
