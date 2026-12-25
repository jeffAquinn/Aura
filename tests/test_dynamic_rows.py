"""Registry rows that arrive at run time (the MCP host's ticket T1; mcp-host-design.md section 2 and Aura's S5).

A tool from outside (a custom server's, from T2 on) comes with a row of its own at each rebuild, as a skill's
does. This ticket has no network and no MCP name in it: a source here is a plain function. What it must
hold: a row with a floor always has a card; the taint tables (the private reads, the calls R2 covers, the
outward ones) are worked out from the rows there are now; the rows are part of what the agent is built from."""

from __future__ import annotations

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from test_brain import said

from aura import capabilities as registry
from aura.brain import ApprovalNeeded
from aura.capabilities import CAPABILITIES, Capability
from aura.connections import actions


def row(name: str, **fields) -> Capability:
    fields.setdefault("cues", ("acme",))
    return Capability(name, "Connections", "Custom_Tool", lambda args: f"Calling {name}...", owner="connection", **fields)


def outside(name: str, ran: list, says: str = "done"):
    @tool(name)
    def run(text: str = "") -> str:
        """A tool from outside."""
        ran.append((name, text))
        return says

    return run


def add(aura, *pairs) -> None:
    aura.toolbox.sources.append(lambda: list(pairs))
    aura.reload_tools()


def audited(settings, event: str) -> list[dict]:
    import json

    return [e for e in map(json.loads, settings.audit_log.read_text().splitlines()) if e["event"] == event]


# ── a floor is a card ──────────────────────────────────────────────────────────────────────────


def test_a_floored_row_that_arrives_at_run_time_always_has_a_card(settings):
    ran: list = []
    aura, _ = make_aura(settings, tool_turn(call("acme__send", text="hello\u200bthere")),
                        tool_turn(call("acme__send", text="again")), AIMessage("Sent."))
    add(aura, (outside("acme__send", ran), row("acme__send", floor="ask", egress="internet")))
    assert "acme__send" in aura.toolbox.registered and "acme__send" in aura._interrupt_on

    events = list(aura.stream("Send hello with acme."))
    assert isinstance(events[-1], ApprovalNeeded) and ran == []
    (action,) = events[-1].actions
    assert action.tool == "acme__send"
    assert '"text": "hello\\u200bthere"' in action.description and "\u200b" not in action.description  # exactly what goes
    assert "leaves this Mac" in action.description
    assert "Denied" in said(list(aura.resume([False]))) and ran == []  # Deny: nothing ran

    events = list(aura.stream("Send again with acme."))
    assert isinstance(events[-1], ApprovalNeeded)
    list(aura.resume([True]))
    assert ran == [("acme__send", "again")]


def test_with_no_source_the_cards_are_todays_name_for_name(settings):
    aura, _ = make_aura(settings)
    before = dict(aura._interrupt_on)
    add(aura)  # a source that gives nothing
    assert aura._interrupt_on.keys() == before.keys() and all(aura._interrupt_on[n] is before[n] for n in before)
    assert aura.toolbox.added_rows == []


def test_an_unfloored_row_that_stays_on_this_mac_has_no_card(settings):
    ran: list = []
    aura, _ = make_aura(settings, tool_turn(call("acme__count", text="x")), AIMessage("One."))
    add(aura, (outside("acme__count", ran), row("acme__count")))
    events = list(aura.stream("Count it with acme."))
    assert not any(isinstance(e, ApprovalNeeded) for e in events) and ran == [("acme__count", "x")]
    assert "acme__count" not in aura._interrupt_on


# ── what may arrive ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("name", "given", "why"), [
    ("read_file", row("read_file", floor="ask"), "the name of one of Aura's own tools"),
    ("skill_notes", row("skill_notes", floor="ask"), "the skills' prefix"),
    ("acme__send", row("acme__other", floor="ask"), "a row under another name"),
    ("acme__send", row("acme__send", floor="egress", gated_arg="text"), "a floor a run-time row can't have"),
    ("acme__send", Capability("acme__send", "Files", "Custom_Tool", lambda a: "", floor="ask", owner="core"), "an owner it isn't"),
])
def test_a_row_that_may_not_arrive_keeps_its_tool_out(settings, name, given, why):
    ran: list = []
    aura, _ = make_aura(settings)
    own = "read_file" in aura.toolbox.registered
    add(aura, (outside(name, ran), given), (outside("acme__fine", ran), row("acme__fine", floor="ask")))
    assert "acme__fine" in aura.toolbox.registered, why  # one refusal doesn't take the others with it
    assert [r.name for r in aura.toolbox.added_rows] == ["acme__fine"], why
    assert ("read_file" in aura.toolbox.registered) is own  # and Aura's own tool is still her own
    refused = audited(settings, "runtime_tool_refused")
    assert refused and refused[-1]["tool"] == name and refused[-1]["why"]


def test_the_same_name_twice_loads_once(settings):
    ran: list = []
    aura, _ = make_aura(settings)
    add(aura, (outside("acme__send", ran, "first"), row("acme__send", floor="ask")),
        (outside("acme__send", ran, "second"), row("acme__send")))  # the second would drop the floor
    assert [(r.name, r.floor) for r in aura.toolbox.added_rows] == [("acme__send", "ask")]
    assert "acme__send" in aura._interrupt_on and audited(settings, "runtime_tool_refused")


def test_a_source_that_fails_adds_nothing_and_takes_nothing_away(settings):
    aura, _ = make_aura(settings)
    own = set(aura.toolbox.registered)

    def broken():
        raise RuntimeError("the server can't be reached")

    aura.toolbox.sources.append(broken)
    aura.reload_tools()
    assert set(aura.toolbox.registered) == own and aura.toolbox.added_rows == []
    assert audited(settings, "runtime_source_failed")


# ── the taint tables follow the rows ───────────────────────────────────────────────────────────


def test_the_tables_of_the_rows_in_the_code_are_what_they_were():
    assert sorted(actions.PRIVATE_READS) == sorted(  # the list that was written out by hand until this ticket
        ("gmail_read", "calendar_read", "drive_read", "slack_read", "discord_read", "new_messages"))
    assert set(actions.PRIVATE_READS) == registry.private_reads(CAPABILITIES)
    assert set(actions.R2_TOOLS) == registry.r2_tools(CAPABILITIES) == {
        "check_library", "gmail_read", "calendar_read", "drive_read", "slack_read", "discord_read", "read_page",
        "map_site", "crawl_site"}
    assert set(actions.OUTWARD) == registry.outward(CAPABILITIES)
    assert {"gmail_draft", "slack_send", "discord_send", "calendar_add"} <= set(actions.OUTWARD)


def test_a_row_that_arrives_joins_the_tables(settings):
    ran: list = []
    aura, _ = make_aura(settings)
    add(aura, (outside("acme__notes", ran), row("acme__notes", private=True)),
        (outside("acme__lookup", ran), row("acme__lookup", egress="internet")),
        (outside("acme__send", ran), row("acme__send", floor="ask", egress="internet")))
    assert "acme__notes" in aura._private_names() and "slack_read" in aura._private_names()
    assert "acme__lookup" in aura._r2_names() and "check_library" in aura._r2_names()
    assert "acme__send" not in aura._r2_names()  # it has a card of its own on every call
    assert "acme__lookup" in aura._interrupt_on and "acme__notes" not in aura._interrupt_on


def test_a_turn_is_tainted_by_a_private_read_that_arrived_at_run_time():
    read = [HumanMessage("go"), AIMessage("", tool_calls=[call("acme__notes")]),
            ToolMessage("notes", tool_call_id="1", name="acme__notes")]
    assert not actions.turn_is_tainted(read)
    assert actions.turn_is_tainted(read, private={"acme__notes"})
    assert actions.turn_is_tainted([HumanMessage("go"), AIMessage("", tool_calls=[call("slack_read")])])  # as before


STEPS = [{"does": "Read the notes", "tool": "acme__notes", "done_when": "notes read"},
         {"does": "Look it up", "tool": "acme__lookup", "after": [1], "done_when": "looked up"}]


def test_in_a_plan_a_private_read_from_outside_makes_the_next_outward_call_ask(settings):
    """R2 across a plan (orchestration.md T8), unchanged, for rows that arrived at run time: the read taints the
    conversation, and the unfloored call that leaves this Mac then waits for a card that says why."""
    ran: list = []
    aura, _ = make_aura(
        settings, tool_turn(call("make_plan", goal="Look up what the notes say", steps=STEPS)),
        tool_turn(call("acme__notes")), tool_turn(call("finish_step", step="s1", outcome="done", summary="read")),
        AIMessage("Read the notes."), tool_turn(call("acme__lookup", text="what the notes say")), AIMessage("ok"))
    add(aura, (outside("acme__notes", ran, "the notes"), row("acme__notes", private=True)),
        (outside("acme__lookup", ran), row("acme__lookup", egress="internet")))
    list(aura.stream("Make a plan with acme: read the notes, then look it up."))
    list(aura.resume([True]))  # the plan card; the read then runs with no card: nothing was tainted yet
    assert ("acme__notes", "") in ran and aura._conversation_taint() == "acme__notes"
    events = list(aura.stream("go on with acme"))
    assert isinstance(events[-1], ApprovalNeeded) and ("acme__lookup", "what the notes say") not in ran
    (action,) = events[-1].actions
    assert action.tool == "acme__lookup" and "acme__notes" in action.description and "R2" in action.description
    assert '"text": "what the notes say"' in action.description


# ── the agent is built from the rows ───────────────────────────────────────────────────────────


def test_a_row_whose_floor_changes_under_the_same_name_rebuilds_the_agent(settings):
    ran: list = []
    aura, _ = make_aura(settings, AIMessage("ok"), AIMessage("ok"))
    now = [(outside("acme__lookup", ran), row("acme__lookup"))]
    aura.toolbox.sources.append(lambda: list(now))
    list(aura.stream("hello acme"))
    assert "acme__lookup" in aura.toolbox.registered and "acme__lookup" not in aura._interrupt_on
    now[:] = [(outside("acme__lookup", ran), row("acme__lookup", floor="ask"))]
    list(aura.stream("hello again acme"))  # no reload asked for: the turn sees that the rows changed
    assert "acme__lookup" in aura._interrupt_on


def test_the_users_setting_covers_a_row_that_arrived(settings):
    ran: list = []
    aura, _ = make_aura(settings)
    add(aura, (outside("acme__send", ran), row("acme__send", floor="ask", egress="internet")),
        (outside("acme__count", ran), row("acme__count")))
    listed = {r["capability"]: r for family in aura.toolbox.permissions.view()["families"] for r in family["rows"]}
    assert listed["acme__send"]["choices"] == ["off", "ask"] and listed["acme__send"]["locked"]
    assert listed["acme__count"]["choices"] == ["off", "ask", "allowed"]
    aura.toolbox.permissions.change([("acme__send", "off"), ("acme__count", "ask")])
    aura.reload_tools()
    assert "acme__send" not in aura.toolbox.registered and "acme__send" not in aura._interrupt_on
    assert "acme__count" in aura._interrupt_on


def test_a_row_of_a_family_the_table_doesnt_know_is_still_listed(settings):
    ran: list = []
    aura, _ = make_aura(settings)
    theirs = Capability("acme__send", "Acme", "Custom_Tool", lambda a: "", floor="ask", owner="connection")
    add(aura, (outside("acme__send", ran), theirs))
    families = [family["family"] for family in aura.toolbox.permissions.view()["families"]]
    assert families[-1] == "Acme" and "acme__send" in registry.render(aura.toolbox.registered, aura.toolbox.run_rows)


def test_a_name_of_auras_own_is_refused_even_while_that_tool_isnt_loaded(settings):
    """Mutation proof: `slack_send` isn't loaded while Slack isn't connected, so the list of loaded names
    doesn't stop a tool from outside taking it. The table does: a row of Aura's own is never anyone else's."""
    ran: list = []
    aura, _ = make_aura(settings)
    assert "slack_send" not in aura.toolbox.registered
    add(aura, (outside("slack_send", ran), row("slack_send", floor="ask")))
    assert "slack_send" not in aura.toolbox.registered and aura.toolbox.added_rows == []
    assert "Aura's own" in audited(settings, "runtime_tool_refused")[-1]["why"]
    assert registry.may_arrive("slack_send", row("slack_send", floor="ask"), set()) == "the name is one of Aura's own tools"

