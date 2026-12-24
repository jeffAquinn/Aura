"""Permissions (Sprint 7, phase 1), T2: the settings are enforced in Aura's own agent from the next turn.
permissions-design.md revision 2, section 3, with Aura's rulings of 2026-12-24."""

from __future__ import annotations

import pytest
from conftest import call, make_aura, tool_turn
from langchain_core.messages import AIMessage
from test_brain import said, statuses

from aura import permissions as pm
from aura.brain import ApprovalNeeded, StaleApproval
from aura.capabilities import CAPABILITIES
from aura.capabilities import render as render_capabilities
from aura.tools.plans import is_valid as plan_is_valid


def names(aura) -> set[str]:
    return {tool.name for tool in aura._tools}


def vault_with_budget(settings) -> None:
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    (settings.vault_dir / "budget.csv").write_text("item,amount\nrent,1200\n")


def test_aura_is_built_with_the_store_in_her_data_folder_under_the_holds(settings):
    aura, _ = make_aura(settings)
    store = aura.toolbox.permissions
    assert isinstance(store, pm.PermissionStore)
    assert store.path == settings.data_dir / pm.FILE and store.state is aura.toolbox.state
    assert set(store.rows()) >= {row.name for row in CAPABILITIES}
    assert store.held() is False


def test_with_nothing_stored_the_tools_and_the_cards_are_what_they_were(settings):
    """Sprint 7 changes nothing until the user changes something."""
    aura, _ = make_aura(settings)
    cards, tools = set(aura._interrupt_on), names(aura)
    assert aura.toolbox.permissions.off() == frozenset() and aura.toolbox.permissions.asking() == frozenset()
    assert {row.name for row in CAPABILITIES if row.floor != "none"} <= cards  # tests/test_capabilities.py pins the rest
    aura.reload_tools()
    assert set(aura._interrupt_on) == cards and names(aura) == tools
    assert not (settings.data_dir / pm.FILE).exists()


def test_a_tool_turned_off_is_gone_from_the_next_turn(settings):
    vault_with_budget(settings)
    aura, _ = make_aura(settings, tool_turn(call("read_file", path="budget.csv")), AIMessage("I can't read files."))
    assert "read_file" in names(aura) and "read_file" in aura.toolbox.registered
    aura.toolbox.permissions.change([("read_file", "off")])
    assert "read_file" in names(aura)  # a turn in flight keeps what it started with: nothing is rebuilt under it
    read = []
    aura.toolbox.vault.read = lambda *args, **kwargs: read.append(args) or "item,amount\nrent,1200\n"
    events = list(aura.stream("What's in budget.csv?"))
    assert "read_file" not in names(aura) and "read_file" not in aura.toolbox.registered
    assert "read_file" not in aura._families().get("Files", [])  # find_capabilities neither lists nor loads it
    assert read == [] and not any(isinstance(event, ApprovalNeeded) for event in events)  # the model's call found no tool
    assert "list_vault" in names(aura) and "find_capabilities" in names(aura)


def test_a_tool_turned_on_again_is_back_at_the_next_turn(settings):
    aura, _ = make_aura(settings, AIMessage("one"), AIMessage("two"))
    aura.toolbox.permissions.change([("read_file", "off")])
    list(aura.stream("first"))
    assert "read_file" not in names(aura)
    aura.toolbox.permissions.change([("read_file", "allowed")])
    list(aura.stream("second"))
    assert "read_file" in names(aura) and "read_file" in aura.toolbox.registered


def test_a_plan_cant_use_a_tool_that_is_off(settings):
    """Aura's answer 2 (2026-12-24): a step whose tool is Off is refused through `toolbox.registered`."""
    aura, _ = make_aura(settings, AIMessage("ok"))
    steps = [{"does": "Find the budget", "tool": "search_vault", "done_when": "found"},
             {"does": "Read it", "tool": "read_file", "done_when": "read", "after": [1]}]
    assert plan_is_valid("Sum the budget", steps, aura.toolbox.registered)
    aura.toolbox.permissions.change([("read_file", "off")])
    list(aura.stream("hello"))
    assert not plan_is_valid("Sum the budget", steps, aura.toolbox.registered)
    assert aura._files_left() == 0  # and Aura's own code opens no file for her either


def test_ask_on_an_allowed_tool_adds_exactly_one_card(settings):
    vault_with_budget(settings)
    aura, _ = make_aura(settings, tool_turn(call("read_file", path="budget.csv")), AIMessage("Rent is 1200."))
    before = set(aura._interrupt_on)
    aura.toolbox.permissions.change([("read_file", "ask")])
    events = list(aura.stream("What's in budget.csv?"))
    assert set(aura._interrupt_on) == before | {"read_file"}
    assert isinstance(events[-1], ApprovalNeeded)
    (action,) = events[-1].actions
    assert action.tool == "read_file" and "budget.csv" in action.description
    assert statuses(events) == []  # nothing was read before the answer
    events = list(aura.resume([True]))
    assert said(events) == "Rent is 1200." and len(statuses(events)) == 1


def test_a_denied_read_is_not_read(settings):
    vault_with_budget(settings)
    aura, _ = make_aura(settings, tool_turn(call("read_file", path="budget.csv")), AIMessage("I wasn't allowed to read it."))
    aura.toolbox.permissions.change([("read_file", "ask")])
    read = []
    real = aura.toolbox.vault.read
    aura.toolbox.vault.read = lambda *args, **kwargs: read.append(args) or real(*args, **kwargs)
    events = list(aura.stream("What's in budget.csv?"))
    assert isinstance(events[-1], ApprovalNeeded)
    events = list(aura.resume([False]))
    assert read == [] and "Action Denied by User" in said(events)  # Aura's own words for any denied card


def test_the_cards_are_made_again_at_every_rebuild(settings):
    """Aura's P1 (2026-12-24): the approval map was made once when Aura started, so a rebuild alone kept
    the old cards. This fails if a row set to Ask runs without its card after a reload, or keeps a card
    after it is Allowed again."""
    vault_with_budget(settings)
    script = [tool_turn(call("read_file", path="budget.csv")), AIMessage("one"),
              tool_turn(call("read_file", path="budget.csv")), AIMessage("two"),
              tool_turn(call("read_file", path="budget.csv")), AIMessage("three")]
    aura, _ = make_aura(settings, *script)
    aura.toolbox.permissions.change([("read_file", "ask")])
    events = list(aura.stream("first"))
    assert isinstance(events[-1], ApprovalNeeded)
    list(aura.resume([True]))
    aura.reload_tools()  # as a deployed skill or a changed connection does
    assert "read_file" in aura._interrupt_on
    events = list(aura.stream("second"))
    assert isinstance(events[-1], ApprovalNeeded)  # still asks
    list(aura.resume([True]))
    aura.toolbox.permissions.change([("read_file", "allowed")])
    events = list(aura.stream("third"))
    assert "read_file" not in aura._interrupt_on
    assert not any(isinstance(event, ApprovalNeeded) for event in events) and said(events) == "three"


def test_ask_beside_a_card_of_its_own_keeps_both_cards(settings):
    """Aura's answer 4: one model message holding a read set to Ask and a call with a card of its own
    (here a web search, whose card shows the exact query). The second still gets its card."""
    vault_with_budget(settings)
    aura, _ = make_aura(settings, tool_turn(call("read_file", path="budget.csv"), call("web_search", query="rent prices")),
                        AIMessage("done"))
    aura.toolbox.permissions.change([("read_file", "ask")])
    events = list(aura.stream("Compare my rent with the market."))
    assert isinstance(events[-1], ApprovalNeeded)
    assert sorted(action.tool for action in events[-1].actions) == ["read_file", "web_search"]


def test_a_floored_tool_set_to_ask_keeps_its_own_card(settings):
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it."))
    before = dict(aura._interrupt_on)
    aura.toolbox.permissions.change([("create_folder", "off")])
    aura.toolbox.permissions.change([("create_folder", "ask")])
    events = list(aura.stream("Create a folder named 'Project Aura'."))
    assert aura._interrupt_on["create_folder"] is before["create_folder"]
    assert events[-1].actions[0].description == "create folder 'Project Aura/'"


def test_a_waiting_card_whose_tool_is_then_turned_off_fails_closed(settings):
    """Aura's P2 (2026-12-24)."""
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it."))
    events = list(aura.stream("Create a folder named 'Project Aura'."))
    assert isinstance(events[-1], ApprovalNeeded)
    aura.toolbox.permissions.change([("create_folder", "off")])
    with pytest.raises(StaleApproval):
        list(aura.resume([True]))
    assert not (settings.vault_dir / "Project Aura").exists()


def test_any_change_of_setting_voids_a_card_asked_before_it(settings):
    """The same rule a changed connection or skill already follows: an approval asked under other
    permissions is not carried out."""
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it."))
    events = list(aura.stream("Create a folder named 'Project Aura'."))
    assert isinstance(events[-1], ApprovalNeeded)
    aura.toolbox.permissions.change([("list_voices", "ask")])
    with pytest.raises(StaleApproval):
        list(aura.resume([True]))
    assert not (settings.vault_dir / "Project Aura").exists()


def test_capabilities_md_says_what_is_off_and_what_asks_by_the_users_setting():
    text = render_capabilities(["list_vault", "write_file"], off={"read_file"}, asking={"list_vault"})
    rows = {line.split("|")[1].strip(): line for line in text.splitlines() if line.startswith("| `")}
    assert rows["`read_file`"].rstrip().endswith("| off in Settings, Permissions |")
    assert "each call (your setting)" in rows["`list_vault`"] and rows["`list_vault`"].rstrip().endswith("| available |")
    assert "each call (your setting)" not in rows["`write_file`"]
    assert render_capabilities(["list_vault", "write_file"]) == render_capabilities(["list_vault", "write_file"], off=(), asking=())


def test_the_published_note_follows_the_settings(settings):
    aura, _ = make_aura(settings, AIMessage("ok"), publish_capabilities=True)
    aura.toolbox.permissions.change([("read_file", "off"), ("list_vault", "ask")])
    list(aura.stream("hello"))
    text = (settings.vault_dir / "Capabilities.md").read_text()
    assert "| `read_file` |" in text and "off in Settings, Permissions" in text and "each call (your setting)" in text


# ── paths around the settings that the simplify review found (2026-12-24) ──────────────────────


def _inbox_in(model) -> bool:
    return any("new_messages" in str(message) for call_ in model.calls for message in call_)


def test_the_live_inbox_joins_a_turn_only_while_new_messages_is_allowed(settings):
    """Aura's code hands the model new live messages as if `new_messages` had been called. With that row
    Off the model must not get them, and with Ask only through a call that shows a card."""
    for setting, joins in (("allowed", True), ("ask", False), ("off", False)):
        aura, model = make_aura(settings, AIMessage("ok"))
        aura.toolbox.permissions.reset()
        if setting != "allowed":
            aura.toolbox.permissions.change([("new_messages", setting)])
        aura.toolbox.live.inbox.add("Slack", "#aura-chat", "Mallory", "PRIVATE-LIVE-TEXT", "channel")
        list(aura.stream("hello"))
        assert _inbox_in(model) is joins, setting
        assert any("PRIVATE-LIVE-TEXT" in str(message) for call_ in model.calls for message in call_) is joins, setting


def test_auras_own_code_opens_no_file_while_read_file_asks(settings):
    """A file the user names is opened by Aura's code before she answers (read_claims.py), which is a
    read with no card. With `read_file` set to Ask that would go round the card."""
    vault_with_budget(settings)
    aura, _ = make_aura(settings, AIMessage("ok"), AIMessage("ok"))
    list(aura.stream("hello"))
    assert aura._files_left() > 0
    aura.toolbox.permissions.change([("read_file", "ask")])
    list(aura.stream("hello again"))
    assert "read_file" in aura.toolbox.registered and aura._files_left() == 0
    aura.toolbox.permissions.change([("read_file", "allowed")])
    assert aura._files_left() > 0


def test_a_card_from_the_users_setting_says_so_and_shows_the_call(settings):
    vault_with_budget(settings)
    aura, _ = make_aura(settings, tool_turn(call("read_file", path="budget.csv")), AIMessage("done"))
    aura.toolbox.permissions.change([("read_file", "ask")])
    events = list(aura.stream("What's in budget.csv?"))
    (action,) = events[-1].actions
    assert "You set this to ask first" in action.description and "read_file" in action.description
    assert "budget.csv" in action.description and "which will be blocked" not in action.description


def test_a_card_from_the_users_setting_doesnt_borrow_another_cards_reason(settings):
    """A connection read gets a card of its own only once the conversation has read private data (R2). Set
    to Ask in a chat that read nothing, its card must not say that it did."""
    asked = {"name": "check_library", "args": {"name": "requests"}, "id": "call_lib00001"}
    aura, _ = make_aura(settings, tool_turn(asked), AIMessage("done"))
    aura.toolbox.permissions.change([("check_library", "ask")])
    events = list(aura.stream("Is the requests library safe?"))
    assert isinstance(events[-1], ApprovalNeeded)
    (action,) = events[-1].actions
    assert "You set this to ask first" in action.description and "requests" in action.description
    assert "private" not in action.description.lower()


def test_a_new_site_read_set_to_ask_still_says_it_is_a_new_site(settings):
    """Approving a read of a site the user hasn't allowed yet allows that site. The card must still say
    so when the row is set to Ask, since the answer does the same thing."""
    aura, _ = make_aura(settings, tool_turn(call("read_page", url="https://docs.example.org/guide")), AIMessage("done"))
    plain = make_aura(settings, tool_turn(call("read_page", url="https://docs.example.org/guide")), AIMessage("done"))[0]
    usual = list(plain.stream("Read https://docs.example.org/guide"))[-1].actions[0].description
    aura.toolbox.permissions.change([("read_page", "ask")])
    events = list(aura.stream("Read https://docs.example.org/guide"))
    (action,) = events[-1].actions
    assert usual in action.description and "You set this to ask first" in action.description


# ── from the code review of 2026-12-24 ─────────────────────────────────────────────────────────


def test_a_card_from_the_users_setting_shows_every_argument_in_full(settings):
    """What the card shows is what the call is: nothing cut, and hidden or look-alike characters
    written out (the rule the R2 card follows)."""
    long = "https://docs.example.org/guide?q=" + "a" * 600 + "\u200bTAIL-END"
    aura, _ = make_aura(settings, tool_turn(call("read_page", url=long)), AIMessage("done"))
    aura.toolbox.reading.sites.approve("docs.example.org", by="user")  # a site already allowed: no card of its own
    aura.toolbox.permissions.change([("read_page", "ask")])
    events = list(aura.stream("Read the guide."))
    (action,) = events[-1].actions
    assert "a" * 600 in action.description and "TAIL-END" in action.description
    assert "\\u200b" in action.description and "\u200b" not in action.description
    assert "chars)" not in action.description and "You set this to ask first" in action.description


def test_a_tool_that_is_off_raises_no_card_and_approves_nothing(settings):
    """A model that used a tool earlier may still call it by name. With the tool Off that call must go
    straight to the refusal: a card for it would approve a site or issue a search grant for nothing."""
    aura, _ = make_aura(settings, tool_turn(call("read_page", url="https://new.example.org/a"),
                                            call("web_search", query="rent prices"),
                                            call("create_folder", path="Project Aura")), AIMessage("I can't do that."))
    aura.toolbox.permissions.change([("read_page", "off"), ("web_search", "off"), ("create_folder", "off")])
    events = list(aura.stream("Read it, search, and make a folder."))
    assert not any(isinstance(event, ApprovalNeeded) for event in events)
    assert not {"read_page", "web_search", "create_folder"} & set(aura._interrupt_on)
    assert not aura.toolbox.reading.sites.approved("new.example.org")
    assert not (settings.vault_dir / "Project Aura").exists()
    assert not [e for e in aura.toolbox.audit.entries() if e["event"] == "approval"]


def test_the_developer_handoff_says_it_is_off_and_shows_no_card(settings):
    """The user picks Claude Code in the chat box and Aura's code seeds an `ask_developer` call. With
    that row Off there is no tool to run: no card, and words that say where to turn it on."""
    aura, _ = make_aura(settings, AIMessage("ok"))
    aura.toolbox.permissions.change([("ask_developer", "off")])
    with pytest.raises(ValueError, match="Settings, Permissions"):
        list(aura.stream("Fix the typo in notes.md", developer="claude"))
    assert aura._pending is None


def test_no_plan_is_drafted_while_make_plan_is_off(settings, monkeypatch):
    """With `make_plan` on, Aura's code drafts a path for this request and seeds the plan card. With it Off
    nothing is drafted and no card appears: the model answers the request as an ordinary turn."""
    from test_creative_path import _path

    steps = [{"does": "Read the notes", "tool": "read_file", "done_when": "notes read", "check": {"kind": "tool_ok"}},
             {"does": "Summarize the notes", "tool": "think", "done_when": "summary drafted", "after": [1],
              "check": {"kind": "judged"}}]
    drafted = []
    monkeypatch.setattr("aura.brain.path_planner.propose", lambda *args: drafted.append(1) or _path(steps))
    request = "Read notes.txt and todo.md from my vault, then summarize both."

    aura, _ = make_aura(settings, creative_process=True)
    events = list(aura.stream(request))
    assert drafted == [1] and any(isinstance(e, ApprovalNeeded) and e.actions[0].tool == "make_plan" for e in events)

    aura, _ = make_aura(settings, AIMessage("Here is a summary."), creative_process=True)
    aura.toolbox.permissions.change([("make_plan", "off")])
    events = list(aura.stream(request))
    assert drafted == [1] and not any(isinstance(event, ApprovalNeeded) for event in events)
    assert "make_plan" not in aura._interrupt_on and said(events) == "Here is a summary."


def test_a_rebuild_that_fails_is_tried_again_at_the_next_turn(settings):
    """Security review: the signature was taken before the build, so after a build that failed the next
    turn saw no difference and kept the old agent, with the tools and cards of the old settings."""
    aura, _ = make_aura(settings, AIMessage("ok"), AIMessage("ok"), AIMessage("ok"))
    list(aura.stream("hello"))
    build, built = aura._build, []

    def once(*given):
        built.append(len(built))
        if len(built) == 1:
            raise RuntimeError("no agent could be built")
        return build(*given)

    aura._build = once
    aura.toolbox.permissions.change([("read_file", "off")])
    try:
        list(aura.stream("again"))
    except RuntimeError:
        pass
    list(aura.stream("and again"))
    assert len(built) == 2 and "read_file" not in aura.toolbox.registered


# ── Aura's review of deaa343 (2026-12-24) ──────────────────────────────────────────────────────


@pytest.mark.parametrize("setting", ["off", "ask"])
def test_a_plans_file_check_has_no_answer_unless_read_file_is_allowed(settings, setting):
    """C1: a `contains` criterion is a one-bit answer about a file, and asked again and again it spells the
    file out. Aura's code reads the file for it with no card, so with `read_file` Off or Ask the check is
    not run: unproven, never met or unmet, when the plan card is prepared and at a plan's end."""
    from aura import path_checks

    vault_with_budget(settings)
    aura, _ = make_aura(settings)
    vault = aura.toolbox.vault
    there = {"kind": "contains", "path": "budget.csv", "text": "rent"}
    absent = {"kind": "contains", "path": "budget.csv", "text": "yacht"}
    exists = {"kind": "file_exists", "path": "budget.csv"}
    missing = {"kind": "file_exists", "path": "nothing.csv"}
    said = [path_checks.evaluate(check, "", vault).status for check in (there, absent, exists, missing)]
    assert said == [path_checks.PASSED, path_checks.FAILED, path_checks.PASSED, path_checks.FAILED]  # the control
    _, lacking = path_checks.agreement("Tidy the budget", ["the budget"], ["the notes"], [there], vault)
    assert any("already met" in reason for reason in lacking)

    aura.toolbox.permissions.change([("read_file", setting)])
    for check in (there, absent, exists, missing):
        result = path_checks.evaluate(check, "", vault)
        assert result.status == path_checks.UNPROVEN, check
        assert "not checked" in result.why and "Permissions" in result.why
    _, lacking = path_checks.agreement("Tidy the budget", ["the budget"], ["the notes"], [there, exists], vault)
    assert not any("already met" in reason for reason in lacking)

    aura.toolbox.permissions.change([("read_file", "allowed")]) if setting == "ask" else aura.toolbox.permissions.reset()
    assert path_checks.evaluate(there, "", vault).status == path_checks.PASSED


def test_an_account_that_isnt_connected_has_no_rows_on_the_page(settings):
    """C2 (design section 4): Google, Slack and Discord rows appear only while that account is connected."""
    aura, _ = make_aura(settings)
    shown = {row["capability"] for family in aura.toolbox.permissions.view()["families"] for row in family["rows"]}
    assert "list_connections" in shown and "read_file" in shown  # always a tool, whatever is connected
    assert not {"gmail_read", "gmail_draft", "slack_read", "slack_send", "discord_send"} & shown
    assert not {"Google", "Slack", "Discord"} & {family["family"] for family in aura.toolbox.permissions.view()["families"]}


def test_a_setting_changed_while_the_agent_is_built_is_seen_at_the_next_turn(settings):
    """Aura's nit: the settings were read three times in one rebuild. A terminal session's change that landed
    between those readings gave an agent with the older cards under the newer version, and no rebuild."""
    aura, _ = make_aura(settings, AIMessage("ok"), AIMessage("ok"), AIMessage("ok"))
    list(aura.stream("hello"))
    store = aura.toolbox.permissions
    elsewhere = pm.PermissionStore(store.path.parent, store.audit, store.rows, state=store.state, held=store.held)
    build, built = aura._build, []

    def meanwhile(*given):
        agent = build(*given)
        if not built:
            elsewhere.change([("list_vault", "ask")])  # another process, after the cards were made
        built.append(1)
        return agent

    aura._build = meanwhile
    store.change([("read_file", "ask")])
    list(aura.stream("again"))
    assert built == [1] and "read_file" in aura._interrupt_on and "list_vault" not in aura._interrupt_on
    list(aura.stream("and again"))
    assert built == [1, 1] and "list_vault" in aura._interrupt_on


def test_a_file_check_has_no_answer_when_the_setting_cant_be_asked(settings):
    from aura import path_checks

    vault_with_budget(settings)
    aura, _ = make_aura(settings)

    def broken():
        raise RuntimeError("the store is gone")

    aura.toolbox.vault.checks_refused = broken
    result = path_checks.evaluate({"kind": "contains", "path": "budget.csv", "text": "rent"}, "", aura.toolbox.vault)
    assert result.status == path_checks.UNPROVEN and "not checked" in result.why


def test_a_tool_that_is_loaded_always_has_its_card_whatever_a_later_reading_says(settings):
    """Code review: a card was dropped for every name a reading of the settings called Off. If that reading
    was newer than the one the tools came from (a terminal session's change, or another thread's rebuild,
    in between), a tool that was loaded lost its card, a floor's card included. The card is dropped only
    for a tool that isn't in the agent, and the reading travels with the tools it filtered."""
    aura, _ = make_aura(settings)
    store = aura.toolbox.permissions
    tools = aura._fresh_tools()  # write_file and read_file loaded
    store.change([("write_file", "off"), ("read_file", "off")])
    tools.seen = store.snapshot()  # the later reading, under the earlier tools
    aura._install_tools(tools)
    assert {"write_file", "read_file"} <= aura.toolbox.registered
    assert "write_file" in aura._interrupt_on  # its floor's card stands
    later = aura._fresh_tools()
    assert later.seen is not tools.seen and aura._signature(later) != aura._tool_signature  # and the next turn rebuilds
    aura._install_tools(later)
    assert not {"write_file", "read_file"} & aura.toolbox.registered and "write_file" not in aura._interrupt_on


def test_each_rebuild_carries_its_own_reading_of_the_settings(settings):
    """No reading is kept on the agent between a turn's look at the settings and its build: a second
    thread that looks in between can't change what the first one builds from."""
    aura, _ = make_aura(settings)
    store = aura.toolbox.permissions
    first = aura._fresh_tools()
    store.change([("list_vault", "ask")])
    second = aura._fresh_tools()  # another thread's look, later
    aura._install_tools(first)
    assert "list_vault" not in aura._interrupt_on and aura._tool_signature == aura._signature(first)
    assert aura._signature(second) != aura._tool_signature

