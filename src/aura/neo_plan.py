"""Trinity's plan for a goal: its format, the reasons one is refused, and its digest.

Spec: Aura/docs/specs/create-full-cycle-design.md, step 1 (the user's decision of 2026-12-08: one
plan-card approval replaces a Forward per ticket). What the user approves must be exactly what Neo
later receives, so the plan is parsed strictly here, refused with a reason when it is malformed, and
hashed whole with the session id (Aura's ruling Q2). The server stores the parsed plan and forwards
its own copy; it never compares a text Trinity sends again.

A plan in Trinity's reply:

    <<NEO PLAN>>
    Goal check: one command that fails now and passes when the whole goal is done
    Expected failure: text the failing output must contain before the first ticket
    Needs: openpyxl, attrs==24.2.0      (optional: PyPI packages the sandbox must have)
    Size: small | medium | large        (these three lines describe the handoff that follows)
    Stages: the loop stages the ticket goes through
    Skills: the skills it needs
    <<NEO HANDOFF>>
    Goal: … Scope: … Non-goals: … Acceptance: … Check: … Crew: …
    <<END NEO HANDOFF>>
    … one to seven more tickets …
    <<END NEO PLAN>>

The first ticket is ticket 0, the acceptance test the whole-goal check runs. Pure: no I/O.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from typing import Any

from aura.persona import NEO_HANDOFF_END, NEO_HANDOFF_START
from aura.persona import NEO_PLAN_END as PLAN_END
from aura.persona import NEO_PLAN_START as PLAN_START

MAX_TICKETS = 8  # one Create cycle (the user's decision 4); a larger goal is a chain of cycles
MIN_TICKETS = 2  # ticket 0 (the acceptance test) and at least one ticket that builds
MAX_HANDOFF = 4_000  # NeoHandoff.maximum in the app: a handoff is never cut, which would change it
MAX_CHECK = 4_000
MAX_EXPECTED = 300
MIN_EXPECTED = 12
MAX_NEEDS = 12
SIZES = ("small", "medium", "large")
# Trinity's handoff lines. `Expected failure` is optional (N11): the text the ticket's check must
# print while the ticket isn't built. Being a field, it also ends the check, so it is never run.
HANDOFF_FIELDS = frozenset({"goal", "scope", "non-goals", "acceptance", "check", "expected failure", "crew"})
PLAN_FIELDS = frozenset({"goal check", "expected failure"})
TICKET_FIELDS = frozenset({"size", "stages", "skills"})
_BLOCK = re.compile(re.escape(NEO_HANDOFF_START) + r"(.*?)" + re.escape(NEO_HANDOFF_END), re.DOTALL)

# A need is a PyPI name, or a name and one exact version: never a range, an extra, a link or an option.
_NEED = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?)(?:\s*==\s*(\S+))?")
_VERSION = re.compile(r"(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?")
_NEEDS_LINE = re.compile(r"(?:[-*•+#>`\s]|[0-9]+[.)]\s)*(needs)[*`\s]*:[*\s]*(.*)", re.IGNORECASE)
# A label about packages ("Packages", "Needs (PyPI)", never "Files needed"), and an entry that names one:
# "openpyxl", "openpyxl>=3", "openpyxl (3.1.5)", "openpyxl - writes xlsx". Prose names none.
_ABOUT_PACKAGES = re.compile(r".*\b(?:packages?|librar(?:y|ies)|dependenc(?:y|ies)|deps|requirements)\b.*|needs?(?: *\(.*)?|needed")
_NAMES_ONE = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?:\s*[<>=~!(\[:].*|\s+(?:v?[0-9]+\.|[-\u2013\u2014]\s).*)?")
_NO_PACKAGE = re.compile(r"[0-9.]+|t(?:icket)?-?[0-9]+|none|nothing|no|na|nil|python3?|built-?in|pre-?installed|unchanged|std-?lib.*|standard-library.*")
_LISTED = re.compile(r"[-*•+]\s|[0-9]+[.)]\s")


class PlanError(ValueError):
    """A plan the server refuses; the message is for the user and for Trinity."""


def handoff_fields(handoff: str, *, strict: bool = False) -> dict[str, str]:
    """The fields of Trinity's handoff, the first of each. Every field is its own line, except the
    check: it runs from `Check:` to the next field, so a command written over several lines, or in a
    code fence under the field, is read whole and never cut (second live run at The ONE, 2026-12-07:
    only the first line ran, a command with an open quote). `NeoHandoff.check` in the app reads it
    the same way, so the Forward card shows the command that will run."""
    fields: dict[str, str] = {}
    check: list[str] | None = None  # the check's lines while it is being read
    for raw in handoff.splitlines():
        key, sep, value = raw.strip().partition(":")
        name = key.strip().lower()
        if sep and name in HANDOFF_FIELDS:
            check = None
            if strict and name in fields:
                raise PlanError(f"Repeated handoff field {name!r}. Give one unambiguous value.")
            if name not in fields:
                fields[name] = value.strip()
                if name == "check":
                    check = [value.strip()]
        elif check is not None:
            check.append(raw.rstrip())
            fields["check"] = "\n".join(check)
    if "check" in fields:
        fields["check"] = _command(fields["check"])
    return fields


def ticket_expected(handoff: str) -> str:
    """A ticket's own expected failure (N11), on one line, or "" when its handoff has none."""
    text = " ".join(handoff_fields(handoff).get("expected failure", "").split())
    # As Trinity may write it: in code backticks, or in one pair of quotes. The output has neither
    # around it, so they'd never match (code review, 2026-12-09). Quotes inside the text are kept.
    text = _INLINE.sub(lambda found: found.group(2), text)
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'" and text.count(text[0]) == 2:
        text = text[1:-1].strip()
    return text


def expected_problem(expected: str) -> str:
    """Why an expected failure can't be used, or "". Too short and any failing output holds it
    ("e", "error"), so the check would count for any reason."""
    if not MIN_EXPECTED <= len(expected) <= MAX_EXPECTED:
        return (f"must be {MIN_EXPECTED} to {MAX_EXPECTED} characters of the output the check prints while the "
                "work isn't built")
    return ""


_INLINE = re.compile(r"(`+)([^`]+)\1")  # one run of backticks each side, none inside: inline code


def _command(text: str) -> str:
    """A command as it will run: without the code fence or the inline-code backticks around it.
    A fenced block ends at its closing fence, so a sentence written under it is never run. Only a
    matched pair of backtick runs is removed, so a command substitution keeps its own backticks
    (code review, 2026-12-08)."""
    text = text.strip()
    lines = text.splitlines()
    if len(lines) > 1 and lines[0].lstrip().startswith("```"):  # a fenced block: its fence lines aren't the command
        body: list[str] = []
        for line in lines[1:]:
            if line.strip().startswith("```"):
                break
            body.append(line)
        return "\n".join(body).strip()
    if not text.strip("`"):
        return ""  # nothing but backticks: no command
    inline = _INLINE.fullmatch(text)
    return inline.group(2).strip() if inline else text


def _goal_command(text: str) -> str:
    """The whole-goal check: a fenced block, or else the lines up to the first blank one, so a
    heading or a sentence under the command is never taken into it."""
    text = text.strip()
    if not text.startswith("```") or "\n" not in text:
        text = text.split("\n\n", 1)[0] if "\n\n" in text else re.split(r"\n[ \t]*\n", text, maxsplit=1)[0]
    return _command(text)


@dataclass
class PlanTicket:
    handoff: str  # the text Neo receives, exactly as approved
    title: str
    check: str
    scope: list[str] = field(default_factory=list)
    size: str = "medium"
    stages: str = ""
    skills: list[str] = field(default_factory=list)


@dataclass
class Plan:
    tickets: list[PlanTicket]
    goal_check: str
    expected_failure: str
    needs: list[str] = field(default_factory=list)  # "name" or "name==version", in PyPI's own spelling

    def to_dict(self) -> dict[str, Any]:
        record = asdict(self)
        if not self.needs:
            del record["needs"]  # a plan without needs keeps the digest it had before N1
        return record

    @classmethod
    def from_dict(cls, raw: Any, *, forwarded: bool = False) -> Plan:
        """A stored plan, read back. Anything that isn't one is refused, never guessed at."""
        unreadable = PlanError("The stored plan can't be read.")
        if not isinstance(raw, dict) or not isinstance(raw.get("tickets"), list):
            raise unreadable
        if not all(isinstance(raw.get(name), str) for name in ("goal_check", "expected_failure")):
            raise unreadable
        tickets = []
        for item in raw["tickets"]:
            if not isinstance(item, dict) or not all(isinstance(item.get(name), str) for name in ("handoff", "size", "stages")):
                raise unreadable
            skills = item.get("skills")
            if not isinstance(skills, list) or not all(isinstance(skill, str) for skill in skills):
                raise unreadable
            # The title, check and scope are read from the handoff again, never taken from the file:
            # the check the server runs is always the one in the text Neo receives.
            tickets.append(_ticket(item["handoff"], item["size"], item["stages"], skills))
        needs = raw.get("needs", [])
        if not isinstance(needs, list) or not all(isinstance(need, str) for need in needs) or needs != _needs(needs):
            raise unreadable
        plan = cls(tickets, raw["goal_check"], raw["expected_failure"], needs)
        _validate(plan, forwarded=forwarded)
        return plan


def _ticket(handoff: str, size: str, stages: str, skills: list[str]) -> PlanTicket:
    fields = handoff_fields(handoff, strict=True)
    return PlanTicket(handoff=handoff, title=fields.get("goal", ""), check=fields.get("check", ""),
                      scope=[part.strip() for part in fields.get("scope", "").split(",") if part.strip()],
                      size=size, stages=stages, skills=skills)


def _needs(entries: list[str]) -> list[str]:
    """The plan's needs, each name in PyPI's own spelling. Anything else refuses the plan."""
    if len(entries) > MAX_NEEDS:
        raise PlanError(f"A plan needs at most {MAX_NEEDS} packages.")
    needs: dict[str, str] = {}
    for entry in entries:
        entry = entry.strip().strip("`").strip()
        if not entry:
            raise PlanError("The plan's `Needs:` line has an empty place. Name the packages, or leave the line out.")
        found = _NEED.fullmatch(entry)
        if found is None or not entry.isascii():
            raise PlanError(f"The plan's `Needs:` line holds {entry[:60]!r}, which isn't a PyPI name, or a name and "
                            "`==version`.")
        name, version = re.sub(r"[-_.]+", "-", found[1]).lower(), found[2]
        if version is not None and not _VERSION.fullmatch(version):
            raise PlanError(f"The plan needs {name} at {version[:40]!r}, which isn't one exact version.")
        if name in needs:
            raise PlanError(f"The plan names {name} twice in `Needs:`.")
        needs[name] = f"{name}=={version}" if version else name
    return list(needs.values())


def _field_name(raw: str) -> str:
    """The name before the colon, whatever Markdown is around it ("**Size:** large", "- Size: large")."""
    key, sep, _ = raw.strip().lstrip("-*#> \t").partition(":")
    return " ".join(key.replace("*", "").replace("_", " ").lower().split()) if sep else ""


def _needs_lines(text: str, fields: frozenset[str] = frozenset(), command: str = "") -> list[int]:
    """Which lines of `text` are a `Needs:` line. One inside the field `command` is the command's own when
    it stands in its code block, or is indented and lower-case, as in a workflow file (`needs: build`)."""
    found, held, current, fenced, closed = [], False, "", False, False
    for number, raw in enumerate(text.splitlines()):
        name = _field_name(raw)
        if name in fields and not fenced:
            current, closed = name, False
        if line := _NEEDS_LINE.fullmatch(raw):
            if current == command and fenced:
                held = True
            elif current != command or closed or not (raw[:1].isspace() and line[1] == "needs"):
                found.append(number)
        if raw.count("```") % 2:
            fenced, closed = not fenced, fenced
    if held and fenced:
        raise PlanError("The plan has a `Needs:` line inside a code block that never ends.")
    return found


def _take_needs(head: str) -> tuple[list[str], str]:
    """The plan's needs, and the lines before the first ticket without them."""
    lines, found = head.splitlines(), _needs_lines(head, PLAN_FIELDS | TICKET_FIELDS, "goal check")
    if not found:
        return [], head
    if len(found) > 1:
        raise PlanError("Repeated plan field 'needs'. Give one unambiguous value.")
    at, gap = found[0], False
    for raw in lines[at + 1:]:  # a list that runs on is refused, never cut
        line = raw.strip()
        if _field_name(raw) in PLAN_FIELDS | TICKET_FIELDS or line.startswith("#"):
            break
        if _LISTED.match(line) or (line and not gap):
            raise PlanError("The plan's `Needs:` go on one line, with commas between them.")
        if line:
            break
        gap = True
    listed = _NEEDS_LINE.fullmatch(lines[at])[2]
    lines[at] = ""  # it ends a command above it, as any field does
    return [] if listed.strip("`. ").lower() == "none" else _needs(listed.split(",")), "\n".join(lines)


def _refuse_misnamed(text: str, needs: list[str], command: str = "") -> None:
    """Outside the handoffs a line that isn't a field is dropped, so one that names packages in other words
    (`Packages: openpyxl`) refuses the plan: otherwise the card would show none (N9's paid run). The lines of
    `command` are left alone, and so are the handoffs: the card shows both as they are."""
    own, lines = {line.strip() for line in command.splitlines()}, text.splitlines()
    for at, raw in enumerate(lines):
        name = _field_name(raw)
        if raw.strip() in own or len(name.split()) > 5 or not _ABOUT_PACKAGES.fullmatch(name):
            continue
        listed = [raw.partition(":")[2].strip("*` ")]
        for number, more in enumerate(lines[at + 1:] if not listed[0] else []):  # a list under the label
            line = more.strip()
            if _field_name(more) in PLAN_FIELDS | TICKET_FIELDS or (line and number and not _LISTED.match(line)):
                break
            listed.append(_LISTED.sub("", line, count=1))
        for entry in re.split(r"[,;]|\sand\s", ",".join(listed)):
            entry = re.sub(r"[`*\"']", "", entry).strip(" .\t")
            found = _NAMES_ONE.fullmatch(entry)
            if not found or _NO_PACKAGE.fullmatch(found[1].lower()) or found[1] in sys.stdlib_module_names:
                continue
            package = re.sub(r"[-_.]+", "-", found[1]).lower()
            version = entry.partition("==")[2].strip()
            if (f"{package}=={version}" in needs) if version else (package in {need.partition("==")[0] for need in needs}):
                continue  # named on the `Needs:` line too
            raise PlanError(f"The plan names packages under `{name[:60]}:`, which isn't read. Put them on one `Needs:` line "
                            "before the first ticket, under `Expected failure:`, as in `Needs: openpyxl`.")


def _fields(text: str, names: frozenset[str], multiline: str = "") -> dict[str, str]:
    """Each unique `Name: value` line in `text`. `multiline` names the one field whose
    value runs on to the next line that starts any of the plan's fields (a command over several
    lines), so a goal check written last never takes the next ticket's Size line into the command."""
    found: dict[str, str] = {}
    running: list[str] | None = None
    for raw in text.splitlines():
        # "**Size:** large" and "- Size: large" are the Size line too (code review, 2026-12-08)
        key, sep, value = raw.strip().lstrip("-*#> \t").partition(":")
        name = " ".join(key.replace("*", "").replace("_", " ").lower().split())
        value = value.strip().strip("*").strip()
        if sep and name in PLAN_FIELDS | TICKET_FIELDS and name not in names:
            running = None
        elif sep and name in names:
            running = None
            if name in found:
                raise PlanError(f"Repeated plan field {name!r}. Give one unambiguous value.")
            found[name] = value.strip()
            if name == multiline:
                running = [value.strip()]
        elif running is not None:
            running.append(raw.rstrip())
            found[multiline] = "\n".join(running)
    return found


def parse(reply: str) -> Plan | None:
    """The plan in Trinity's reply; None when the reply holds no plan block. A block that is there
    but malformed raises PlanError with the reason, so nothing half-read is ever shown for approval."""
    start = reply.find(PLAN_START)
    if start < 0:
        return None
    if reply.count(PLAN_START) > 1:
        raise PlanError("The reply holds more than one plan. Send one plan for this cycle.")
    end = reply.find(PLAN_END, start)
    if end < 0:
        raise PlanError(f"The plan has no {PLAN_END} line, so it may be cut short.")
    body = reply[start + len(PLAN_START):end]
    blocks = list(_BLOCK.finditer(body))
    rest = _BLOCK.sub("", body)
    if NEO_HANDOFF_START in rest or NEO_HANDOFF_END in rest or any(NEO_HANDOFF_START in b.group(1) for b in blocks):
        # a ticket with one marker missing would be dropped, or merged into its neighbour, unseen
        raise PlanError("The plan holds an unfinished handoff: every ticket needs its start and end markers.")
    needs, lead = _take_needs(body[:blocks[0].start()] if blocks else body)
    if blocks and (_needs_lines(_BLOCK.sub("\n", body[blocks[0].start():]))
                   or any(_needs_lines(block.group(1), HANDOFF_FIELDS, "check") for block in blocks)):
        raise PlanError("The plan's `Needs:` line goes before the first ticket, under `Expected failure:`.")
    head = _fields(lead, PLAN_FIELDS, multiline="goal check")
    _refuse_misnamed(lead, needs, _goal_command(head.get("goal check", "")))
    if blocks:
        _refuse_misnamed(_BLOCK.sub("\n", body[blocks[0].start():]), needs)
    tickets, before = [], blocks[0].start() if blocks else 0
    for number, block in enumerate(blocks):
        lead = body[before:block.start()] if number else body[:block.start()]
        meta = _fields(lead, TICKET_FIELDS)
        size = meta.get("size", "medium").strip().lower() or "medium"
        tickets.append(_ticket(block.group(1).strip(), size, " ".join(meta.get("stages", "").split())[:300],
                               [s.strip() for s in meta.get("skills", "").split(",") if s.strip()][:12]))
        before = block.end()
    plan = Plan(tickets, _goal_command(head.get("goal check", "")), " ".join(head.get("expected failure", "").split()),
                needs)
    _validate(plan)
    return plan


def forwarded_plan(handoff: str) -> Plan:
    ticket = _ticket(handoff.strip(), "medium", "", [])
    plan = Plan([ticket], ticket.check, ticket_expected(handoff))
    _validate(plan, forwarded=True)
    return plan


def _validate(plan: Plan, *, forwarded: bool = False) -> None:
    if not plan.goal_check:
        raise PlanError("The plan has no `Goal check:` line: one command that proves the whole goal.")
    if len(plan.goal_check) > MAX_CHECK:
        raise PlanError(f"The plan's goal check is longer than {MAX_CHECK} characters.")
    if not plan.expected_failure:
        raise PlanError("The plan has no `Expected failure:` line: the text the goal check's output must "
                        "contain while the goal isn't built.")
    if not MIN_EXPECTED <= len(plan.expected_failure) <= MAX_EXPECTED:
        # too short and any failing output holds it ("e", "error"): the check would pass for any reason
        raise PlanError(f"The plan's expected failure must be {MIN_EXPECTED} to {MAX_EXPECTED} characters of the "
                        "output the goal check prints while the goal isn't built.")
    if forwarded and len(plan.tickets) != 1:
        raise PlanError("Forward one handoff at a time.")
    if not forwarded and len(plan.tickets) < MIN_TICKETS:
        raise PlanError("A plan has at least two tickets: ticket 0, the acceptance test, and one that builds.")
    if len(plan.tickets) > MAX_TICKETS:
        raise PlanError(f"A plan has at most {MAX_TICKETS} tickets. Plan the first cycle now; the next cycle is "
                        "planned when this one ships.")
    for number, ticket in enumerate(plan.tickets):
        if len(ticket.handoff) > MAX_HANDOFF:
            raise PlanError(f"Ticket {number}'s handoff is longer than {MAX_HANDOFF} characters.")
        if not ticket.title:
            raise PlanError(f"Ticket {number} has no `Goal:` line.")
        if not ticket.check:
            raise PlanError(f"Ticket {number} has no `Check:` line, so it could never complete Verify.")
        if ticket.size not in SIZES:
            raise PlanError(f"Ticket {number}'s size must be small, medium or large.")
        expected = ticket_expected(ticket.handoff)
        if expected and (problem := expected_problem(expected)):
            raise PlanError(f"Ticket {number}'s expected failure {problem}.")


def digest(plan: Plan, session_id: str, intent: dict | None = None) -> str:
    """What one approval covers: every handoff's whole text, the order, each ticket's size, stages
    and skills, the whole-goal check, its expected failure, the needs, and the session. One changed character
    is another plan."""
    return plan_record_digest(plan.to_dict(), session_id, intent)


def plan_record_digest(record: dict, session_id: str, intent: dict | None = None) -> str:
    """Check the exact stored fields before interpreting potentially changed handoffs."""
    # ASCII-escaped, so a lone surrogate from a badly decoded reply is hashed, never an encoding error
    payload = [session_id, record]
    if intent is not None:
        payload.extend(["intent-v1", intent])
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("ascii")).hexdigest()


def expected_failure_seen(output: str, expected: str) -> bool:
    """Whether a failing check's output holds the plan's expected failure: the same words, whatever
    the case or the line breaks. No model judges it (Aura's second review, finding 1)."""
    wanted = " ".join(expected.lower().split())
    return bool(wanted) and wanted in " ".join(output.lower().split())


MARKERS = (PLAN_START, PLAN_END, NEO_HANDOFF_START, NEO_HANDOFF_END)


def _plain(text: str) -> str:
    """Text for the planning request with no plan or handoff marker left in it. The goal is the
    user's and the tasks a model's: neither may arrive looking like a plan Trinity already wrote."""
    for marker in MARKERS:
        text = text.replace(marker, marker.replace("<<", "‹‹").replace(">>", "››"))
    return text


def plan_request(goal: str, kind: str, tasks: list[str], skills: list[str], source: str = "", cycle: int = 1) -> str:
    """What Aura's server asks Trinity when a session with a confirmed blueprint starts (ticket P2;
    Aura's ruling Q5: the server builds it from its stored blueprint, and it is recorded as the
    server's, never as the user's message). The goal is labelled as the user's words and the tasks
    as Aura's proposal, since her local model wrote them. The plan's form is in Trinity's guidance;
    the request holds no plan marker itself, so it can never be read as a plan."""
    listed = "; ".join(f"{n}) {_plain(task)}" for n, task in enumerate(tasks, 1)) or "none listed"
    return (
        "Aura (automatic): this request comes from Aura's server because a Create session started with a "
        "confirmed blueprint. It is not a message the user typed.\n\n"
        f"Plan Create cycle {cycle} for this goal.\n\n"
        f"The user's goal (his own words):\n{_plain(goal)}\n\n"
        f"Kind of work: {_plain(kind)}.\n"
        f"Tasks (Aura's proposal, which the user confirmed; they are a starting point, not the plan): {listed}\n"
        f"Skills in /work/.claude/skills for this session: {', '.join(_plain(skill) for skill in skills) or 'none'}.\n"
        + (f"Staged source: {_plain(source)}\n" if source else "")
        + "\nReply with one plan in the plan form from your guidance: ticket 0 is the acceptance test, "
        f"then the tickets that build, {MAX_TICKETS} tickets at most in all. The user approves the plan once, on "
        "its card. If the goal doesn't say what done means, ask the user for it instead of planning.")
