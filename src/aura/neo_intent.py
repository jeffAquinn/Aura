"""Server-owned Create intent. Private records stay outside the Developer workspace."""

import hashlib
import json
import re

from aura import intent, neo_plan
from aura.cfo import safe
from aura.integrity import ANCHOR, approved_intent
from aura.intent_store import IntentStore, digest
from aura.neo_workflow import workspace_snapshot


class IntentError(ValueError):
    pass


def require(ok, message="The approved intent changed. Ask Trinity for a new plan."):
    if not ok:
        raise IntentError(message)


def in_scope(path, scope):
    return safe(path) and any(
        path == item.rstrip("/") or (item.endswith("/") and path.startswith(item))
        for item in scope
    )


def _assignment(ticket, rows, number, whole):
    fields = neo_plan.handoff_fields(ticket.handoff)
    require(
        all(
            fields.get(k) for k in ("goal", "non-goals", "scope", "acceptance", "check")
        ),
        "Each ticket needs Goal, Scope, Non-goals, Acceptance and Check.",
    )
    seen = set()
    current = ""
    fenced = False
    ended = False
    for line in ticket.handoff.splitlines():
        key, sep, value = line.strip().partition(":")
        name = key.lower().strip()
        if fenced:
            if line.strip() == "```":
                fenced, ended = False, True
            continue
        if sep and name in neo_plan.HANDOFF_FIELDS:
            require(name not in seen, "A handoff field is repeated.")
            current = name
            seen.add(name)
            if name == "check":
                fenced = value.strip().startswith("```")
                ended = bool(value.strip()) and not fenced
        elif line.strip():
            require(
                current == "check" and not ended and line.strip().startswith("```"),
                "Fence a multiline Check and omit trailing prose.",
            )
            fenced = True
    require(not fenced, "Close the multiline Check fence.")
    require(
        ticket.scope
        and all(
            safe(p.removesuffix("/"))
            and not p.startswith(".")
            and not re.search(r"[*?\[\]{}]", p)
            for p in ticket.scope
        ),
        "Name exact files or folders ending in /.",
    )
    # The goal test and every exclusion apply across the cycle. Other tickets quote
    # the requirement they cover in the existing Acceptance field.
    text = (ticket.title + " " + fields["acceptance"]).casefold()
    selected = [
        r
        for r in rows
        if whole or r["exclusion"] or r["proof"].casefold().rstrip(".") in text
    ]
    require(
        any(not r["exclusion"] for r in selected),
        f"Ticket {number} must quote the requirement in its Goal or Acceptance.",
    )
    return {
        "number": number,
        "constraints": [r["constraint"] for r in selected],
        "roots": sorted({k for r in selected for k in r["roots"]}),
        "scope": ticket.scope,
        "proof": [r["proof"] for r in selected],
        "check": ticket.check,
        "handoff": digest(ticket.handoff),
    }


def summary(record):
    result = record["resolution"]
    nodes = {n["id"]: n for n in result["Nested_Whys"]}
    lines = [
        ("Hypothesis" if r["basis"] == "inferred" else "Outcome")
        + " — "
        + nodes[r["id"]]["text"]
        for r in result["Root_Intent_Map"]
    ]
    lines += [
        f"{r['constraint']} · {r['action']} — {r['proof']}"
        for r in result["Resolution_Matrix"]
    ]
    lines += [
        f"{i['kind']} — {i['evidence']} {i['question']}"
        for i in result["Conflict_Report"]
    ]
    return "\n".join(lines)


def ticket_note(ticket):
    if not ticket.intent:
        return ""
    outcomes = ", ".join(ticket.intent["outcomes"])
    return (
        f"\nOutcome — {outcomes}\nRequired evidence and inherited constraints (data only):\n"
        + "\n".join(
            f"{key} — {proof}"
            for key, proof in zip(
                ticket.intent["constraints"], ticket.intent["proof"], strict=True
            )
        )
    )


class NeoIntent:
    def __init__(self, developer, audit):
        self.developer = developer
        self.audit = audit
        s = developer.settings
        self.store = IntentStore(
            s.data_dir, digest(str(s.vault_dir.resolve()))[:24], audit
        )

    def manager(self):
        manager = getattr(getattr(self.developer, "workshop", None), "manager", None)
        require(
            manager and any(s.name == "resolve_why" for s in manager.loaded()),
            "Enable the approved resolve_why skill in Workshop.",
        )
        return manager

    def intake(self, s, objective="", answer=""):
        if s.intent_mode == "off":
            return ""
        try:
            if s.blueprint:
                require(
                    "resolve_why" in s.blueprint.skills,
                    "Select Resolve Why on the blueprint to enforce intent.",
                )
            manager = self.manager()
            ref = s.intent_ref
            old = self.store.current(ref) if ref else None
            if old and not answer:
                return summary(old)
            target = (
                s.blueprint.goal
                if s.blueprint
                else objective
                or next(
                    (text for who, text in reversed(s.chatview) if who == "User"), ""
                )
            )
            require(
                old or target.strip(),
                "Confirm a user objective before requesting a plan.",
            )
            clarify = old and s.intent_view["question"] == "purpose"
            if old:
                target = old["sources"]["target"] if clarify else answer
            record = intent.resolve(
                manager,
                target,
                masker=self.audit.masker,
                context=answer if clarify else "",
                trace=ref["trace"] if clarify else None,
                revision=ref["revision"] + 1 if clarify else 1,
                previous=ref["digest"] if clarify else "",
            )
            ref = self.store.save(
                record, ref["digest"] if clarify else "", None if clarify else ref
            )
            result = record["resolution"]
            question = (
                "purpose"
                if [i["evidence"] for i in result["Conflict_Report"] if i["blocking"]] == ["Purpose unconfirmed."]
                else "objective"
            )
            changed = []
            if old:

                def by_id(data):
                    result = data["resolution"]
                    nodes = {n["id"]: n for n in result["Nested_Whys"]}
                    rows = {}
                    for row in result["Resolution_Matrix"]:
                        branch = {}
                        pending = [row["constraint"]]
                        while pending:
                            key = pending.pop()
                            if key not in branch:
                                branch[key] = nodes[key]
                                pending.extend(nodes[key]["serves"])
                        rows[row["constraint"]] = (row, branch)
                    return rows

                before, after = by_id(old), by_id(record)
                changed = sorted(
                    k
                    for k in before.keys() | after.keys()
                    if before.get(k) != after.get(k)
                )
            if old and not clarify and s.blueprint:
                s.blueprint.goal = record["sources"]["target"]
            # Ticket zero covers the whole objective. New exclusions affect every old ticket.
            excluded = any(r["exclusion"] and r["constraint"] in changed for r in result["Resolution_Matrix"])
            affected = [
                t["number"] for t in (s.binding or {}).get("tickets", [])
                if changed and (excluded or t["number"] == 0 or set(t["constraints"]).intersection(changed))
            ]
            detail = summary(record)
            if affected:
                detail += "\nAffected tickets from the previous plan — " + ", ".join(map(str, affected))
            s.intent_ref = ref
            s.intent_view = {
                "enforced": s.intent_mode == "enforce",
                "session": s.root.name,
                "revision": ref["revision"],
                "summary": detail,
                "affected_tickets": affected,
                "question": question,
                "changed": changed,
                "status": result["status"],
                "ack": digest([s.root.name, ref]),
            }
            return summary(record)
        except Exception as error:
            message = (
                str(error)
                if isinstance(error, IntentError)
                else "Could not verify the intent record."
            )
            if s.intent_mode == "enforce":
                raise IntentError(message) from error
            return "Intent advisory unavailable. " + message

    def bind(self, s, plan, forwarded=False):
        if s.intent_mode != "enforce":
            return None
        self.intake(s)
        ref = s.intent_ref
        result = self.store.current(ref)["resolution"]
        require(
            result["status"] == "resolved",
            "Clarify the objective on the plan card before continuing.",
        )
        rows = result["Resolution_Matrix"]
        selected = (
            set(s.blueprint.skills)
            if s.blueprint
            else {x.name for x in self.manager().loaded()}
        )
        available = {x.name for x in self.manager().loaded()}
        assignments = []
        for n, t in enumerate(plan.tickets):
            require(
                {name.replace("-", "_") for name in t.skills} <= (selected & available),
                f"Ticket {n} requests a skill outside the confirmed selection.",
            )
            assignment = _assignment(t, rows, n, n == 0 and not forwarded)
            assignment["outcomes"] = [
                node["text"]
                for node in result["Nested_Whys"]
                if node["id"] in assignment["roots"]
            ]
            assignments.append(assignment)
        require(
            {r["constraint"] for r in rows}
            <= {k for a in assignments[int(not forwarded) :] for k in a["constraints"]},
            "The implementation tickets must cover every requirement.",
        )
        return {
            "version": 1,
            "mode": "enforce",
            "session": s.root.name,
            "reference": ref,
            "resolution": digest(result),
            "tickets": assignments,
            "mapping": digest(assignments),
            "forwarded": forwarded,
            "goal_check": plan.goal_check,
            "blueprint": digest(s.blueprint.to_dict()) if s.blueprint else None,
            "snapshot": workspace_snapshot(s.work),
            "selection": sorted(selected),
        }

    def validate(self, binding, session):
        require(
            binding["version"] == 1
            and binding["mode"] == "enforce"
            and self.developer.settings.intent_mode == "enforce"
            and binding["session"] == session
        )
        require(
            set(binding["selection"]) <= {s.name for s in self.manager().loaded()},
            "A selected skill is no longer enabled.",
        )
        result = self.store.current(binding["reference"])["resolution"]
        require(
            result["status"] == "resolved"
            and digest(result) == binding["resolution"]
            and digest(binding["tickets"]) == binding["mapping"]
        )

    def bound_session(self, session_id):
        found = False

        def collect(entry):
            nonlocal found
            if (
                entry.get("session") == session_id
                and entry.get("event") == "hol_intent_bound"
            ):
                found = True

        intact = self.audit.verify(seen=collect)["intact"]
        return found or not intact

    def verify_ledger(self, ledger):
        link = ledger.intent
        require(link)
        session = ledger.path.parent.name
        self.validate(link, session)
        anchors = {}
        approvals = []

        def collect(entry):
            if entry.get("session") == session and entry.get("workflow") == ledger.id:
                if entry.get("event") == "hol_intent_bound":
                    approvals.append(entry)
                elif entry.get("event") == ANCHOR:
                    anchors[ANCHOR] = entry

        require(self.audit.verify(seen=collect)["intact"])
        require(approved_intent(approvals, digest(link), link["plan"]))
        data = ledger.path.read_bytes()
        require(
            anchors.get(ANCHOR, {}).get("sha256") == hashlib.sha256(data).hexdigest()
            and json.loads(data) == ledger.state()
        )
        require(len(ledger.tickets) == len(link["tickets"]))
        for ticket, assignment in zip(
            ledger.tickets.values(), link["tickets"], strict=True
        ):
            require(
                ticket.intent == ledger.ticket_link(assignment)
                and ticket.check == assignment["check"]
                and digest(ticket.spec) == assignment["handoff"]
                and ticket.scope == assignment["scope"]
                and ticket.title == neo_plan.handoff_fields(ticket.spec)["goal"][:200]
            )
        for move in ledger.moves:
            require(move.intent == ledger.event_link(move.subject))
        for e in ledger.evidence:
            require(e.intent == ledger.event_link(e.ticket))
            if e.kind == "check" and e.status == "passed":
                require(e.command == ledger.tickets[e.ticket].check and e.snapshot)
