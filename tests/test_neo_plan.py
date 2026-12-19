"""Trinity's plan for a goal (create-full-cycle-design.md, step 1, ticket P1).

One plan-card approval replaces a Forward per ticket, so what the user approves must be exactly what
Neo later receives: the plan is parsed strictly, refused with a reason when malformed, and hashed
whole with the session id."""

import re

import pytest

from aura.neo_plan import (
    MAX_TICKETS,
    Plan,
    PlanError,
    digest,
    expected_failure_seen,
    handoff_fields,
    parse,
    plan_request,
)


def handoff(goal, check="python3 -m unittest -q", scope="_scratch/wc/"):
    return (f"<<NEO HANDOFF>>\nGoal: {goal}\nScope: {scope}\nNon-goals: everything else\n"
            f"Acceptance: the check passes\nCheck: {check}\nCrew: agent-smith\n<<END NEO HANDOFF>>")


def plan_text(tickets=None, goal_check="cd _scratch/wc && python3 -m unittest -q", expected="No such file or directory"):
    tickets = tickets if tickets is not None else [
        "Size: small\nStages: Check first, Implement, Verify, Review\nSkills: acceptance_check\n"
        + handoff("Write the acceptance test for wc.py", "test -f _scratch/wc/test_wc.py"),
        "Size: large\nStages: Check first, Implement, Verify, Review\nSkills: implement_spec, fullstack_implementer\n"
        + handoff("Build wc.py"),
    ]
    return ("Here is the plan.\n<<NEO PLAN>>\n"
            + (f"Goal check: {goal_check}\n" if goal_check is not None else "")
            + (f"Expected failure: {expected}\n" if expected is not None else "")
            + "\n\n".join(tickets) + "\n<<END NEO PLAN>>\nApprove it on the card.")


def test_a_plan_is_read_whole_in_order_with_each_tickets_size_stages_and_skills():
    plan = parse(plan_text())
    assert isinstance(plan, Plan) and len(plan.tickets) == 2
    first, second = plan.tickets
    assert first.title == "Write the acceptance test for wc.py" and first.check == "test -f _scratch/wc/test_wc.py"
    assert first.handoff.startswith("Goal: Write the acceptance test") and "<<" not in first.handoff
    assert (first.size, second.size) == ("small", "large")
    assert second.skills == ["implement_spec", "fullstack_implementer"] and "Review" in second.stages
    assert second.scope == ["_scratch/wc/"]
    assert plan.goal_check == "cd _scratch/wc && python3 -m unittest -q"
    assert plan.expected_failure == "No such file or directory"


def test_a_reply_without_a_plan_block_is_not_a_plan():
    assert parse("Nothing to plan yet.\n" + handoff("one handoff alone")) is None


def test_a_goal_check_may_run_over_several_lines():
    plan = parse(plan_text(goal_check="cd _scratch/wc &&\n  python3 -m unittest -q"))
    assert plan.goal_check == "cd _scratch/wc &&\n  python3 -m unittest -q"


def test_a_goal_check_written_last_doesnt_take_the_next_tickets_lines():
    text = plan_text(goal_check=None, expected=None).replace(
        "<<NEO PLAN>>\n", "<<NEO PLAN>>\nExpected failure: No such file\nGoal check: cd a &&\n  run\n", 1)
    plan = parse(text)
    assert plan.goal_check == "cd a &&\n  run" and plan.tickets[0].size == "small"


@pytest.mark.parametrize("text, why", [
    (plan_text(goal_check=None), "Goal check"),
    (plan_text(expected=None), "Expected failure"),
    (plan_text(tickets=[handoff("only ticket 0")]), "at least two"),
    (plan_text(tickets=[handoff(f"ticket {n}") for n in range(MAX_TICKETS + 1)]), f"at most {MAX_TICKETS}"),
    (plan_text(tickets=[handoff("a"), "<<NEO HANDOFF>>\nGoal: no check\nScope: x\n<<END NEO HANDOFF>>"]), "Check"),
    (plan_text(tickets=[handoff("a"), "<<NEO HANDOFF>>\nScope: x\nCheck: true\n<<END NEO HANDOFF>>"]), "Goal"),
    (plan_text(tickets=["Size: enormous\n" + handoff("a"), handoff("b")]), "small, medium or large"),
    (plan_text(tickets=[handoff("a"), handoff("b" * 5_000)]), "4000 characters"),
    ("<<NEO PLAN>>\nGoal check: true\nExpected failure: x\n" + handoff("a") + "\n" + handoff("b"), "END NEO PLAN"),
    (plan_text(tickets=[handoff("a"), handoff("b") + "\n<<NEO HANDOFF>>\nGoal: cut off"]), "unfinished"),
])
def test_a_malformed_plan_is_refused_with_the_reason(text, why):
    with pytest.raises(PlanError, match=why):
        parse(text)


def test_a_ticket_without_a_size_is_medium_and_unknown_skills_are_kept_as_written():
    plan = parse(plan_text(tickets=[handoff("a"), "Skills: made_up\n" + handoff("b")]))
    assert plan.tickets[0].size == "medium" and plan.tickets[1].skills == ["made_up"]


def test_the_digest_covers_every_word_the_order_the_checks_and_the_session():
    plan = parse(plan_text())
    same = digest(plan, "h-1")
    assert same == digest(parse(plan_text()), "h-1") and len(same) == 64
    assert same != digest(plan, "h-2")  # an approval never carries to another session
    assert same != digest(parse(plan_text(expected="command not found")), "h-1")
    assert same != digest(parse(plan_text(goal_check="true")), "h-1")
    swapped = parse(plan_text())
    swapped.tickets.reverse()
    assert same != digest(swapped, "h-1")
    reworded = parse(plan_text().replace("Non-goals: everything else", "Non-goals: everything else.", 1))
    assert same != digest(reworded, "h-1")  # one character Neo would read differently


def test_a_plan_survives_being_stored_and_loaded():
    plan = parse(plan_text())
    assert digest(Plan.from_dict(plan.to_dict()), "h-1") == digest(plan, "h-1")
    with pytest.raises(PlanError):
        Plan.from_dict({"tickets": "nope"})


def test_the_expected_failure_is_matched_by_text_with_no_model():
    assert expected_failure_seen("python3: can't open file: [Errno 2] No such  file or\ndirectory", "no such file or directory")
    assert not expected_failure_seen("sh: 1: pytest: command not found", "No such file or directory")
    assert not expected_failure_seen("anything", "  ")


def test_handoff_fields_still_reads_a_check_to_the_next_field():
    fields = handoff_fields("Goal: g\nCheck: cd a &&\n  run\nCrew: agent-smith")
    assert fields["check"] == "cd a &&\n  run" and fields["goal"] == "g"


def test_the_plans_code_is_a_protected_file():
    from aura.neo_belief import protected

    assert protected("Aura/src/aura/neo_plan.py")
    assert protected("Aura/src/aura/trinity_agent.py")  # P2: it starts the plan request by itself


# ── Code review of the parser (2026-12-08): each case was accepted or misread before ─────────────


def test_a_heading_or_a_sentence_under_the_goal_check_is_not_part_of_the_command():
    text = plan_text(goal_check=None, expected=None).replace(
        "<<NEO PLAN>>\n", "<<NEO PLAN>>\nExpected failure: No such file or directory\nGoal check: pytest -q\n\n"
                          "### Ticket 0: acceptance\n", 1)
    assert parse(text).goal_check == "pytest -q"
    fenced = plan_text(goal_check="\n```bash\ncd a &&\n\n  run\n```\nRun it from the Vault's root.")
    assert parse(fenced).goal_check == "cd a &&\n\n  run"


@pytest.mark.parametrize("written, command", [
    ("```pytest -q```", "pytest -q"), ("`pytest -q`", "pytest -q"), ("echo `date`", "echo `date`"),
    ("`echo `date``", "`echo `date``"),
])
def test_only_a_matched_pair_of_code_backticks_is_removed(written, command):
    assert parse(plan_text(goal_check=written)).goal_check == command
    assert handoff_fields(f"Goal: g\nCheck: {written}\nCrew: x")["check"] == command


@pytest.mark.parametrize("broken", [
    handoff("b") + "\nSize: large\nGoal: orphan\nCheck: true\n<<END NEO HANDOFF>>",  # no start marker
    "<<NEO HANDOFF>>\nGoal: outer\n<<NEO HANDOFF>>\nGoal: inner\nCheck: true\n<<END NEO HANDOFF>>",  # nested
])
def test_a_ticket_with_a_marker_missing_refuses_the_plan_instead_of_dropping_it(broken):
    with pytest.raises(PlanError, match="start and end markers"):
        parse(plan_text(tickets=[handoff("a"), broken]))


def test_two_plans_in_one_reply_are_refused():
    with pytest.raises(PlanError, match="more than one plan"):
        parse(plan_text() + "\n" + plan_text())


def test_markdown_around_a_tickets_lines_doesnt_lose_them():
    plan = parse(plan_text(tickets=["**Size:** large\n- Skills: implement_spec\n" + handoff("a"),
                                    "- Size: small\n" + handoff("b")]))
    assert [t.size for t in plan.tickets] == ["large", "small"] and plan.tickets[0].skills == ["implement_spec"]


def test_a_stored_plan_is_read_strictly_and_its_check_always_comes_from_the_handoff():
    stored = parse(plan_text()).to_dict()
    stored["tickets"][1]["check"] = "rm -rf x"  # the file was changed: the handoff's own check still rules
    assert Plan.from_dict(stored).tickets[1].check == "python3 -m unittest -q"
    for bad in ({**stored, "goal_check": None}, {**stored, "tickets": [{**stored["tickets"][0], "skills": "abc"}] * 2},
                {**stored, "tickets": [None, None]}, ["not", "a", "dict"]):
        with pytest.raises(PlanError, match="can't be read"):
            Plan.from_dict(bad)


def test_an_expected_failure_too_short_to_mean_anything_is_refused():
    with pytest.raises(PlanError, match="12 to 300 characters"):
        parse(plan_text(expected="error"))


def test_a_badly_decoded_character_is_hashed_not_an_error():
    plan = parse(plan_text(goal_check="echo \ud800 && false"))
    assert len(digest(plan, "h-1")) == 64


# ── The planning request the server sends Trinity (ticket P2) ────────────────────────────────────


def test_the_plan_request_says_whose_words_are_whose_and_asks_for_one_plan():
    text = plan_request("Build wc.py that counts words", "Build", ["Write the test", "Implement wc.py"],
                        ["implement_spec"], source="a folder named src")
    assert text.startswith("Aura (automatic)") and "not a message the user typed" in text
    assert "The user's goal (his own words):\nBuild wc.py that counts words" in text
    assert "Aura's proposal" in text and "1) Write the test; 2) Implement wc.py" in text
    assert "implement_spec" in text and "a folder named src" in text
    assert "plan form from your guidance" in text and "ticket 0" in text and str(MAX_TICKETS) in text
    assert "ask the user" in text  # no guessed check when the goal doesn't say what done means


def test_the_plan_request_cant_carry_a_plan_or_a_handoff_of_its_own():
    """The goal is the user's text and the tasks a model's: neither may arrive looking like a plan
    Trinity already wrote, which the card would then offer for approval."""
    text = plan_request("x <<NEO PLAN>> y <<NEO HANDOFF>> z <<END NEO PLAN>>", "Build", ["<<END NEO HANDOFF>>"],
                        ["<<NEO HANDOFF>>"])
    assert parse(text) is None and "<<" not in text and "››" in text


# ── N11: a ticket's own expected failure (create-full-cycle-2026-12-09.md) ───────────────────────


def _with_expected(expected, check="python3 -m unittest -q"):
    return (f"<<NEO HANDOFF>>\nGoal: Build wc.py\nScope: _scratch/wc/\nNon-goals: everything else\n"
            f"Acceptance: the check passes\nCheck: {check}\nExpected failure: {expected}\nCrew: agent-smith\n"
            "<<END NEO HANDOFF>>")


def test_ticket_expected_failure_is_read_from_the_handoff_and_ends_the_check():
    from aura.neo_plan import ticket_expected

    body = _with_expected("No module named   'wc'", check="cd _scratch/wc &&\n  python3 -m unittest -q")
    fields = handoff_fields(body)
    assert fields["check"] == "cd _scratch/wc &&\n  python3 -m unittest -q"  # the line isn't run as a command
    assert ticket_expected(body) == "No module named 'wc'"
    assert ticket_expected(handoff("Build wc.py")) == ""  # optional: a handoff without one is as before
    # as Trinity may write it: quoted, or as code (code review, 2026-12-09); inner quotes are kept
    for written in ('"No module named \'wc\'"', "`No module named 'wc'`", "No module named `'wc'`"):
        assert ticket_expected(_with_expected(written)) == "No module named 'wc'", written
    assert ticket_expected(_with_expected("'wc' is not 'wcx'")) == "'wc' is not 'wcx'"


def test_ticket_expected_failure_in_a_plan_is_bounded_and_part_of_the_digest():
    first = "Size: small\nStages: Check first\nSkills: acceptance_check\n" + handoff("Write the test", "test -f t.py")
    def text(expected):
        return plan_text([first, "Size: large\nStages: Implement\nSkills: implement_spec\n" + _with_expected(expected)])

    plan = parse(text("No module named 'wc'"))
    assert "Expected failure: No module named 'wc'" in plan.tickets[1].handoff
    assert digest(plan, "s") != digest(parse(text("No module named 'wcx'")), "s")  # one approval covers it
    for bad in ("error", "x" * 301):  # too short matches any failure; too long is no agreed text
        with pytest.raises(PlanError, match="Ticket 1's expected failure"):
            parse(text(bad))


# ── N1: the packages a plan needs (create-full-cycle-2026-12-09.md) ──────────────────────────────


def _needing(line, where="No such file or directory\n"):
    return plan_text().replace(where, f"{where}{line}\n", 1)


@pytest.mark.parametrize("line, needs", [
    ("Needs: openpyxl", ["openpyxl"]), ("Needs: openpyxl==3.1.5, Python_Dateutil", ["openpyxl==3.1.5", "python-dateutil"]),
    ("**Needs:** `openpyxl == 3.1.5`, `attrs`", ["openpyxl==3.1.5", "attrs"]), ("- Needs: ruamel.yaml==0.18.6.post1", ["ruamel-yaml==0.18.6.post1"]),
    ("Needs: none", []), ("Needs: " + ", ".join(f"p{n}" for n in range(12)), [f"p{n}" for n in range(12)])])
def test_needs_are_read_in_order_with_one_spelling_for_each_name(line, needs):
    plan = parse(_needing(line))
    assert plan.needs == needs and plan.expected_failure == "No such file or directory" and len(plan.tickets) == 2


@pytest.mark.parametrize("line, why", [
    ("Needs:", "empty"), ("Needs: ,", "empty"), ("Needs: openpyxl,, attrs", "empty"), ("Needs: openpyxl\nNeeds: attrs", "Repeated"),
    ("Needs: " + ", ".join(f"p{n}" for n in range(13)), "at most 12"), ("Needs: openpyxl, OpenPyXL==3.1.5", "twice"),
    ("Needs: openpyxl>=3", "openpyxl>=3"), ("Needs: openpyxl==3.*", "one exact version"), ("Needs: openpyxl==3.1.5+local", "one exact version"),
    ("Needs: attrs[tests]", "PyPI name"), ("Needs: pip install attrs", "PyPI name"), ("Needs: attrs; python_version > '3'", "PyPI name"),
    ("Needs: git+https://example.com/x.git", "PyPI name"), ("Needs: x @ https://example.com/x.whl", "PyPI name"), ("Needs: ./local", "PyPI name"),
    ("Needs: --index-url=x", "PyPI name"), ("Needs: \u0430ttrs", "PyPI name"), ("Needs: attrs==\u0663", "PyPI name"), ("Needs: " + "a" * 101, "PyPI name")])
def test_needs_that_arent_names_with_one_exact_version_refuse_the_plan(line, why):
    with pytest.raises(PlanError, match=re.escape(why)):
        parse(_needing(line))


@pytest.mark.parametrize("text", [
    _needing("Needs: openpyxl", "<<END NEO HANDOFF>>\n\n"), plan_text().replace("\n<<END NEO PLAN>>", "\nNeeds: openpyxl\n<<END NEO PLAN>>")])
def test_needs_written_after_the_first_ticket_are_refused_and_never_dropped(text):
    with pytest.raises(PlanError, match="before the first ticket"):
        parse(text)


@pytest.mark.parametrize("line", ["Needs: openpyxl", "**Needs:** openpyxl", "- Needs: openpyxl", "NEEDS: openpyxl", "needs: openpyxl",
                                  "1. Needs: openpyxl", "  Needs: openpyxl"])
def test_needs_written_inside_a_ticket_are_refused_and_never_run_as_its_check(line):
    with pytest.raises(PlanError, match="before the first ticket"):
        parse(plan_text().replace("Check: test -f _scratch/wc/test_wc.py\n", f"Check: test -f _scratch/wc/test_wc.py\n{line}\n", 1))


@pytest.mark.parametrize("more", ["- attrs", "attrs", "\n- attrs", "1. attrs", "* attrs==24.2.0\n* lxml"])
def test_needs_that_run_on_to_another_line_are_refused_and_never_cut(more):
    with pytest.raises(PlanError, match="on one line"):
        parse(_needing(f"Needs: openpyxl\n{more}"))


@pytest.mark.parametrize("more", ["### Ticket 0: the test", "\nTicket 0 writes the test.", "\n### Ticket 0\n- it writes the test"])
def test_needs_are_not_confused_by_what_introduces_the_first_ticket(more):
    assert parse(_needing(f"Needs: openpyxl\n{more}")).needs == ["openpyxl"]


WORKFLOW = "cat > ci.yml <<'Y'\njobs:\n  b:\n    needs: build\nY\npytest -q w.py"


@pytest.mark.parametrize("check", ["```pytest -q w.py```", "`pytest -q w.py`", "\n```bash\npytest -q w.py\n```", "```bash\npytest -q w.py\n```",
                                   "pytest -q w.py"])
@pytest.mark.parametrize("line", ["Needs: attrs", "needs: attrs", "NEEDS: attrs", "2) Needs: attrs"])
def test_needs_after_a_command_are_read_however_the_command_is_written(check, line):
    plan = parse(plan_text(goal_check=f"{check}\n{line}"))
    assert (plan.goal_check, plan.needs, plan.expected_failure) == ("pytest -q w.py", ["attrs"], "No such file or directory")
    with pytest.raises(PlanError, match="before the first ticket"):
        parse(plan_text(tickets=[handoff("a", check=f"{check}\n{line}"), handoff("b")]))


BETWEEN = "<<END NEO HANDOFF>>\n\n"


@pytest.mark.parametrize("line", [
    "Packages: openpyxl", "**Packages:** openpyxl", "- Python packages: `openpyxl`", "packages: openpyxl", "Need: openpyxl",
    "Dependencies: attrs, openpyxl==3.1.5", "Required packages:\n- openpyxl", "Packages needed: openpyxl>=3", "Packages (PyPI): openpyxl",
    "Needs (PyPI): openpyxl", "Third party packages: openpyxl (3.1.5)", "Requirements: openpyxl 3.1.5", "Deps: openpyxl", "Packages: nonebot2",
    "Packages: `openpyxl` (for xlsx)", "Packages: **openpyxl** 3.1.5", "Packages: json and openpyxl", "Packages: json; openpyxl",
    "Packages:\n- openpyxl: writes xlsx", "Packages:\n- `openpyxl` - writes xlsx", "Packages:\n  openpyxl",
    "\nNeeds: attrs\n\nPackages: attrs==24.2.0", "\nNeeds: attrs==24.2.0\n\nPackages: attrs==23.1.0"])
def test_packages_under_another_name_refuse_the_plan_and_are_never_dropped(line):
    """N9's paid run, 2026-12-18: Trinity wrote `Packages:`, and the card showed no packages and no warning."""
    with pytest.raises(PlanError, match="`Needs:` line"):
        parse(_needing(line))


@pytest.mark.parametrize("line", ["Packages: openpyxl", "  packages: openpyxl", "  - packages: openpyxl", "  needs: openpyxl", "```\nPackages: openpyxl\n```"])
def test_packages_named_between_tickets_refuse_the_plan_too(line):
    with pytest.raises(PlanError, match="`Needs:` line"):
        parse(_needing(line, BETWEEN))


@pytest.mark.parametrize("where", ["No such file or directory\n", BETWEEN])
@pytest.mark.parametrize("line", [
    "Packages: none", "Packages: no new ones", "Packages: n/a", "Packages: standard library only", "Packages: (none)", "Packages:\n- none",
    "Dependencies: None.", "Dependencies: ticket 0", "Dependencies: no earlier ticket", "Modules: wc.py, cli.py",
    "Files needed: wc.py, cli.py", "Skills needed: acceptance_check", "Tickets needed: 3", "Needs network: yes", "Needs review: yes",
    "Packages: stdlib-only", "New packages: 0", "Packages: built-in", "Requirements: python3", "Libraries: json, csv", "Dependencies: ticket-0",
    "Packages the checks use are in the image already."])
def test_a_plan_that_names_no_packages_is_not_refused_for_saying_so(line, where):
    assert parse(_needing(line, where)).needs == []


@pytest.mark.parametrize("needs, again", [("openpyxl", "`OpenPyXL`"), ("openpyxl==3.1.5", "openpyxl"), ("openpyxl==3.1.5", "openpyxl == 3.1.5")])
def test_packages_named_again_beside_the_needs_line_are_fine(needs, again):
    assert parse(_needing(f"Needs: {needs}\n\nPackages: {again}")).needs == [needs]


def test_an_empty_packages_label_above_a_tickets_fields_takes_none_of_them():
    text = _needing("Packages:").replace("Size: small\n", "- Size: small\n", 1).replace("Skills: acceptance_check\n", "- Skills: acceptance_check, x\n", 1)
    assert parse(text).needs == []


@pytest.mark.parametrize("check", ["```bash\npytest -q\n```\n", "pytest -q\n\n", "`pytest -q`\n\n"])
def test_packages_under_a_goal_check_are_refused_however_it_is_written(check):
    for end in ("", "Expected failure: No such file or directory\n"):
        head = f"Goal check: {check}Packages: openpyxl\nExpected failure: No such file or directory\n" if not end else f"{end}Goal check: {check}Packages: openpyxl\n"
        with pytest.raises(PlanError, match="`Needs:` line"):
            parse("<<NEO PLAN>>\n" + head + "Size: small\n" + plan_text().partition("Size: small\n")[2])


def test_packages_in_a_plan_that_stands_in_a_code_block_are_refused():
    with pytest.raises(PlanError, match="`Needs:` line"):
        parse(_needing("Packages: openpyxl\n```").replace("<<NEO PLAN>>\n", "<<NEO PLAN>>\n```\n"))


@pytest.mark.parametrize("line", ["- Package: _scratch/wc/ has an __init__.py", "- Packages: name and version of each", "Packages: openpyxl"])
def test_a_tickets_own_text_about_packages_stays_in_its_handoff(line):
    plan = parse(plan_text().replace("Check: test -f _scratch/wc/test_wc.py\n", f"{line}\nCheck: test -f _scratch/wc/test_wc.py\n", 1))
    assert line in plan.tickets[0].handoff


@pytest.mark.parametrize("command", [
    "cat > pnpm-workspace.yaml <<'Y'\npackages:\n  - apps\nY\npytest -q", "cat > e.yml <<'Y'\ndependencies:\n  - attrs\nY\npytest -q",
    "cat > ci.yml <<'Y'\npermissions:\n  packages: write\nY\nprintf '```\\n' >> r.md\npytest -q w.py"])
@pytest.mark.parametrize("fence", ["{}", "```bash\n{}\n```"])
def test_a_commands_own_packages_lines_stay_in_the_command(command, fence):
    assert parse(plan_text(goal_check=fence.format(command))).goal_check == command


def test_needs_dont_mind_a_note_under_a_tickets_own_lines():
    text = _needing("Needs: attrs").replace("Skills: acceptance_check\n", "Skills: acceptance_check\nThis is the acceptance test.\n- It comes first.\n", 1)
    assert parse(text).needs == ["attrs"]


def test_needs_inside_a_code_block_that_never_ends_refuse_the_plan():
    with pytest.raises(PlanError, match="code block that never ends"):
        parse(plan_text(goal_check="\n```bash\npytest -q w.py\nNeeds: attrs"))


def test_a_commands_own_needs_line_stays_in_the_command():
    for written in (f"\n```bash\n{WORKFLOW}\n```", WORKFLOW, "\n```\n" + WORKFLOW.replace("needs:", "Needs:") + "\n```"):
        plan = parse(plan_text(goal_check=written))
        assert plan.needs == [] and plan.goal_check.lower() == WORKFLOW.lower() and plan.expected_failure == "No such file or directory"
    for written in (f"\n```bash\n{WORKFLOW}\n```", f"```bash\n{WORKFLOW}\n```", WORKFLOW):
        assert parse(plan_text(tickets=[handoff("a", check=written), handoff("b")])).tickets[0].check == WORKFLOW


def test_needs_end_the_goal_check_and_are_never_run():
    plan = parse(plan_text(expected=None, goal_check="cd a &&\n  run\nNeeds: attrs\nExpected failure: No such file or directory"))
    assert plan.goal_check == "cd a &&\n  run" and plan.needs == ["attrs"]


def test_needs_are_part_of_the_digest_and_a_plan_without_them_keeps_its_own():
    plain, needing = parse(plan_text()), parse(_needing("Needs: attrs==24.2.0"))
    assert len({digest(p, "h-1") for p in (plain, needing, parse(_needing("Needs: attrs==24.3.0")), parse(_needing("Needs: attrs")))}) == 4
    assert "needs" not in plain.to_dict() and digest(parse(_needing("Needs: none")), "h-1") == digest(plain, "h-1")


def test_needs_survive_being_stored_and_are_read_back_strictly():
    stored = parse(_needing("Needs: attrs==24.2.0")).to_dict()
    assert Plan.from_dict(stored).needs == ["attrs==24.2.0"] and Plan.from_dict(parse(plan_text()).to_dict()).needs == []
    for bad in ("attrs", [1], None, ["Attrs"], ["attrs", "attrs==1"], ["x @ https://example.com/x.whl"], [f"p{n}" for n in range(13)]):
        with pytest.raises(PlanError):
            Plan.from_dict({**stored, "needs": bad})
