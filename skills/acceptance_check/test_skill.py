"""W8a: acceptance_check returns the agreed check, its kind, and the evidence Verify needs."""

import json

from skill import run


def result(**kwargs):
    return json.loads(run(kwargs))


def test_a_focused_command_is_ready_and_lists_the_evidence_verify_needs():
    out = result(goal="Keep digits in tickets", check="Check: `uv run pytest -q tests/test_tickets.py`",
                 scope='["src/aura/tickets.py"]')
    assert out["valid"] and out["ready"] and out["kind"] == "command"
    assert out["command"] == "uv run pytest -q tests/test_tickets.py"
    assert out["problems"] == []
    assert any("exit code" in item for item in out["evidence_required"])
    assert any("fails" in item for item in out["evidence_required"])
    assert any("revision" in item for item in out["evidence_required"])
    assert "summary" in out and out["summary"].startswith("#")


def test_a_missing_check_is_never_ready():
    out = result(goal="x", check="")
    assert out["valid"] and out["kind"] == "missing" and not out["ready"]
    assert "Verify" in out["problems"][0]


def test_vague_words_are_not_a_check():
    out = result(goal="x", check="It works and looks right")
    assert out["kind"] == "scenario" and not out["ready"]
    assert any("vague" in p for p in out["problems"])


def test_an_observable_scenario_can_be_ready():
    out = result(goal="x", check="In the HOL Terminal, Stop greys out the Send button within one second")
    assert out["kind"] == "scenario" and out["ready"]


def test_a_test_piped_into_a_commit_is_refused():
    out = result(goal="x", check="uv run pytest -q tests/test_a.py && git commit -am wip")
    assert not out["ready"] and any("commit" in p for p in out["problems"])


def test_live_or_network_checks_need_the_users_go_ahead():
    for check in ("uv run pytest -m live tests/test_a.py", "curl https://example.com/health"):
        out = result(goal="x", check=check)
        assert not out["ready"] and any("go-ahead" in p for p in out["problems"]), check


def test_a_command_naming_none_of_the_scope_is_flagged():
    out = result(goal="x", check="uv run pytest -q tests/test_other.py", scope=["src/aura/tickets.py"])
    assert not out["ready"] and any("scope" in p for p in out["problems"])


def test_a_whole_suite_command_is_allowed_with_a_warning():
    out = result(goal="x", check="scripts/verify.sh", scope=["src/aura/tickets.py"])
    assert out["ready"] and any("focused" in w for w in out["warnings"])


def test_bad_input_is_reported_not_raised():
    assert result(goal="x", check=["not", "text"])["valid"] is False
    assert result(goal="x", check="uv run pytest", scope="not json")["valid"] is False
    assert result(goal="x", check="a" * 2_001)["valid"] is False


def test_prose_starting_like_a_runner_is_a_scenario():
    """Code review: "Shows…" matched `sh`, "make sure" matched `make`."""
    for check in ("Shows the approval card defaulting to Deny", "Make sure Stop greys out Send",
                  "Goes back to Implement after a BLOCK"):
        assert result(goal="x", check=check)["kind"] == "scenario", check
    assert result(goal="x", check="make test")["kind"] == "command"


def test_a_short_stem_inside_another_name_is_not_the_scope():
    out = result(goal="x", check="uv run pytest -q tests/test_hol_agent.py", scope=["src/aura/hol.py"])
    assert any("scope" in p for p in out["problems"])
    assert result(goal="x", check="uv run pytest -q tests/test_hol.py", scope=["src/aura/hol.py"])["ready"]


def test_a_local_url_is_not_network_use():
    out = result(goal="x", check="curl http://127.0.0.1:8765/v1/health returns 200")
    assert not any("go-ahead" in p for p in out["problems"])
