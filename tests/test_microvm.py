"""The `sbx` command lines for a session's microVM (docker-sandboxes-design.md, tickets S1, S1b, S1c).
No test here runs `sbx`: the lines were checked against the real CLI on 2026-12-09 (S0 and S1c in
the spec)."""

import json
from pathlib import Path

import pytest

from aura.developer import microvm

NAME = "aura-h-88f2d0d5"
MARK = "a" * 32


def test_the_name_is_the_sessions_and_nothing_else_is_ours():
    assert microvm.name_for("h-88f2d0d5") == NAME
    assert microvm.is_ours(NAME)
    for other in ("claude-myproject", "aura-spike", "aura-h-88f2d0d5-x", "aura-h-XYZ", "", "default"):
        assert not microvm.is_ours(other), other


@pytest.mark.parametrize("session", ["", "h-1", "../etc", "h-88f2d0d5; rm -rf /", "h-88F2D0D5", "h-88f2d0d5\n"])
def test_a_session_id_that_isnt_one_gets_no_name(session):
    with pytest.raises(microvm.MicroVMError):
        microvm.name_for(session)


def test_create_caps_the_microvm_and_mounts_the_workspace_read_only_second():
    """S0: the first mount can't be read-only and memory defaults to half the Mac's, so the first path
    is the session's empty folder and the caps are always given."""
    scratch, work = Path("/data/microvm scratch/h-88f2d0d5"), Path("/data/hol sessions/h-88f2d0d5/work")
    argv = microvm.create_argv("/bin/sbx", NAME, scratch, work)
    assert argv[:3] == ["/bin/sbx", "--no-input", "create"]
    assert argv[argv.index("--name") + 1] == NAME
    assert argv[argv.index("--memory") + 1] == microvm.MEMORY and argv[argv.index("--cpus") + 1] == str(microvm.CPUS)
    assert argv[-3:] == ["shell", str(scratch), f"{work}:ro"]  # a path with a space stays one argument
    assert "--skills" in argv and argv[argv.index("--skills") + 1] == "off"  # none of the user's skills store


def test_a_workspace_path_that_would_change_the_mount_is_refused():
    with pytest.raises(microvm.MicroVMError):
        microvm.create_argv("/bin/sbx", NAME, Path("/a/microvm"), Path("/a/work:rw"))
    with pytest.raises(microvm.MicroVMError):
        microvm.create_argv("/bin/sbx", NAME, Path("relative"), Path("/a/work"))
    with pytest.raises(microvm.MicroVMError):
        microvm.create_argv("/bin/sbx", "claude-mine", Path("/a/microvm"), Path("/a/work"))


def test_setup_is_the_one_privileged_run_and_takes_no_text_from_anyone():
    """S1c: right after create, as the kit's own user: link /work and delete the kit's sudo rule.
    Its whole command is a constant of this module."""
    argv = microvm.setup_argv("/bin/sbx", NAME)
    assert argv[:5] == ["/bin/sbx", "--no-input", "exec", NAME, "--"] and "-u" not in argv
    assert argv[5:] == ["sudo", "sh", "-c", microvm.SETUP_SCRIPT]
    assert "/etc/sudoers.d" in microvm.SETUP_SCRIPT and "ln -sfn /tmp/aura-work /work" in microvm.SETUP_SCRIPT
    with pytest.raises(microvm.MicroVMError):
        microvm.setup_argv("/bin/sbx", "claude-mine")


def test_a_run_has_no_root_and_no_docker_unless_the_profile_is_elevated():
    """S1c (Aura's ruling 6): `-u 1000:1000` drops the sudo and docker groups sbx gives a run."""
    work = Path("/data/hol sessions/h-88f2d0d5/work")
    plain = microvm.exec_argv("/bin/sbx", NAME, work, "pytest -q")
    assert plain[:7] == ["/bin/sbx", "--no-input", "exec", "-i", "-u", microvm.PLAIN_USER, NAME] and plain[7] == "--"
    assert microvm.PLAIN_USER == "1000:1000"
    elevated = microvm.exec_argv("/bin/sbx", NAME, work, "docker compose up -d", elevated=True)
    assert elevated[:6] == ["/bin/sbx", "--no-input", "exec", "-i", NAME, "--"] and "-u" not in elevated
    assert "sudo" not in microvm.RUN_SCRIPT  # a run never asks for root, whatever its profile


def test_exec_passes_the_command_as_one_argument_and_the_mark_on_standard_input():
    """The mark is never an argument or an environment variable, where the command could read it:
    the wrapper reads it from standard input, and the command gets an empty one."""
    work = Path("/data/hol sessions/h-88f2d0d5/work")
    command = "docker compose up -d && pytest -q 'tests/it test.py'; echo \"$HOME\""
    argv = microvm.exec_argv("/bin/sbx", NAME, work, command)
    script = argv.index("--") + 1
    assert argv[script:script + 3] == ["sh", "-c", microvm.RUN_SCRIPT] and argv[script + 3] == "aura-microvm"
    assert argv[script + 4:] == [str(work), command]
    assert command not in microvm.RUN_SCRIPT
    assert "read -r mark" in microvm.RUN_SCRIPT and "</dev/null" in microvm.RUN_SCRIPT
    for positional in ('"$1"', '"$2"'):  # each used inside double quotes, as data
        assert positional in microvm.RUN_SCRIPT
    assert "exec sh" not in microvm.RUN_SCRIPT  # the wrapper stays, to report the command's end itself
    assert microvm.stdin_for(MARK) == MARK + "\n"
    for mark in ("", "short", "has space " * 4, "$(rm -rf /)aaaaaaaaaaaaaaaaaaaaaa"):
        with pytest.raises(microvm.MicroVMError):
            microvm.stdin_for(mark)


def test_exec_refuses_an_empty_command_and_a_sandbox_that_isnt_ours():
    work = Path("/a/work")
    with pytest.raises(microvm.MicroVMError):
        microvm.exec_argv("/bin/sbx", NAME, work, "  ")
    with pytest.raises(microvm.MicroVMError):
        microvm.exec_argv("/bin/sbx", "claude-mine", work, "true")


def test_every_call_gets_a_mark_of_its_own():
    marks = {microvm.new_mark() for _ in range(50)}
    assert len(marks) == 50 and all(microvm.MARK.fullmatch(mark) for mark in marks)


@pytest.mark.parametrize("code, stderr, timed_out, cancelled, kind, exit_code", [
    (0, f"{MARK}:started\n{MARK}:exit:0\n", False, False, "completed", 0),
    (3, f"{MARK}:started\nboom\n{MARK}:exit:3\n", False, False, "completed", 3),
    (125, f"{MARK}:started\n{MARK}:exit:125\n", False, False, "completed", 125),      # the command's own 125
    (125, f"cp: cannot stat\n{MARK}:setup-failed\n", False, False, "setup_failed", None),
    (125, "error: sandbox not found\n", False, False, "launch_failed", None),          # sbx's own 125
    (1, "error: not signed in to Docker\n", False, False, "launch_failed", None),
    (0, "", False, False, "launch_failed", None),                                       # no mark: nothing proves it ran
    # Measured 2026-12-09: the sandbox stopped mid-command. sbx exits 143 and only the start line arrives.
    (143, f"{MARK}:started\n", False, False, "interrupted", None),
    (0, f"{MARK}:started\n", False, False, "interrupted", None),                        # even with a clean exit status
    (7, f"{MARK}:started\n{MARK}:exit:0\n", False, False, "interrupted", None),         # the two disagree: trust neither
    (None, f"{MARK}:started\n", True, False, "timed_out", None),
    (None, f"{MARK}:started\n", False, True, "cancelled", None),
    (0, f"{MARK}:started\n{MARK}:exit:0\n", True, True, "cancelled", None),             # the user's Stop wins
])
def test_a_runs_outcome_says_what_happened_not_just_a_number(code, stderr, timed_out, cancelled, kind, exit_code):
    """S1b and Aura's second review: exit 125 has three sources, and the start line only proves the
    wrapper reached the command. A run is completed only when the wrapper also reported the command's
    end, with the same status sbx returned. Anything less never looks like the command's result."""
    outcome = microvm.outcome(code, "out\n", stderr, MARK, timed_out=timed_out, cancelled=cancelled)
    assert (outcome.kind, outcome.exit_code) == (kind, exit_code)
    assert MARK not in outcome.stderr and outcome.stdout == "out\n"
    assert outcome.ran == (kind == "completed")


def test_a_command_cannot_forge_another_calls_lines():
    other = "b" * 32
    forged = microvm.outcome(0, "", f"{other}:started\n{other}:exit:0\n", MARK)  # it doesn't know this call's mark
    assert forged.kind == "launch_failed"
    assert forged.stderr.count(other) == 2  # someone else's lines are just output


@pytest.mark.parametrize("kind, code, stdout, denied", [
    ("completed", 0, "aura-sudo:1:sudo: a password is required\n", True),          # measured after setup
    ("completed", 0, "\naura-sudo:1:sudo: a password is required\n", True),
    ("completed", 0, "aura-sudo:0:\n", False),                                     # sudo worked: setup didn't hold
    # Aura's seventh review: a non-zero status alone is not a refusal.
    ("completed", 0, "aura-sudo:127:sh: 1: sudo: not found\n", False),             # sudo couldn't be invoked
    ("completed", 0, "aura-sudo:1:sudo: unable to resolve host\n", False),         # failed, but not a refusal
    ("completed", 0, "aura-sudo:1:\n", False),
    ("completed", 0, "aura-sudo:126:sudo: a password is required\n", False),
    ("completed", 1, "aura-sudo:1:sudo: a password is required\n", False),         # the probe itself always exits 0
    ("completed", 0, "", False),
    ("completed", 0, "aura-sudo:1:sudo: a password is required\nsomething else\n", False),
    ("launch_failed", None, "", False),                                            # never reached the guest
    ("interrupted", None, "aura-sudo:1:sudo: a password is required\n", False),
    ("timed_out", None, "", False),
    ("setup_failed", None, "", False),
])
def test_the_sudo_probe_counts_only_when_sudo_itself_refused_in_the_guest(kind, code, stdout, denied):
    assert "sudo -n true 2>&1" in microvm.SUDO_PROBE and "aura-sudo:$?:$said" in microvm.SUDO_PROBE
    assert microvm.sudo_denied(microvm.Outcome(kind, code, stdout, "")) is denied


def test_stop_and_remove_name_one_of_ours_and_never_everything():
    assert microvm.stop_argv("/bin/sbx", NAME) == ["/bin/sbx", "--no-input", "stop", NAME]
    remove = microvm.remove_argv("/bin/sbx", NAME)
    assert remove == ["/bin/sbx", "--no-input", "rm", "--force", NAME] and "--all" not in remove
    for build in (microvm.stop_argv, microvm.remove_argv):
        with pytest.raises(microvm.MicroVMError):
            build("/bin/sbx", "claude-mine")


def test_the_environment_is_a_fixed_short_list_and_never_the_servers_own():
    """S1b (Aura's finding): the server's environment holds its tokens and whatever the user's shell
    had. `sbx` needs a home for its sign-in and a PATH; it gets those and the telemetry switch."""
    env = microvm.environment(Path("/Users/someone"))
    assert env == {"HOME": "/Users/someone", "PATH": microvm.PATH, "SBX_NO_TELEMETRY": "1"}
    assert "homebrew" not in microvm.PATH and microvm.PATH.startswith("/usr/bin:")


def test_sbx_is_taken_from_a_known_place_and_never_from_the_path(tmp_path, monkeypatch):
    fake = tmp_path / "sbx"
    fake.write_text("#!/bin/sh\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(microvm, "CANDIDATES", ())
    assert microvm.find_sbx() is None  # one on the PATH is not trusted
    monkeypatch.setattr(microvm, "CANDIDATES", (str(fake),))
    assert microvm.find_sbx() == str(fake)


def test_the_listing_gives_only_our_sandboxes_with_their_ids():
    listing = json.dumps([{"name": NAME, "id": "57c775c3", "status": "running"}, {"name": "claude-mine", "status": "stopped"},
                          {"name": "aura-h-0000aaaa", "id": "9d1e", "status": "stopped"}])  # the user's own needs no id
    assert microvm.ours(listing) == {NAME: {"id": "57c775c3", "status": "running"},
                                     "aura-h-0000aaaa": {"id": "9d1e", "status": "stopped"}}
    assert microvm.ours("[]") == {}  # what `sbx ls --json` prints when there is none (measured)


@pytest.mark.parametrize("broken", ["", "No sandboxes found", "{}", "null", "error: not signed in to Docker", "[1, 2"])
def test_a_listing_that_cannot_be_read_is_an_error_not_an_empty_inventory(broken):
    """S1b (Aura's finding): "nothing of ours is left" and "I couldn't tell" must never look alike
    to the code that removes leftovers."""
    with pytest.raises(microvm.MicroVMError):
        microvm.ours(broken)


@pytest.mark.parametrize("rows", [
    [{"name": NAME, "id": "a1", "status": "running"}, {"name": NAME, "id": "b2", "status": "stopped"}],  # two of one name
    [{"name": NAME, "status": "running"}],                                                                # no id
    [{"name": NAME, "id": "", "status": "running"}],
    [{"name": NAME, "id": 7, "status": "running"}],
])
def test_a_listing_with_a_duplicate_name_or_a_missing_id_is_refused(rows):
    """Aura's second review: `ours()` let a later row overwrite an earlier one and accepted a row with
    no id. Stop and removal need one unambiguous name and its immutable id."""
    with pytest.raises(microvm.MicroVMError):
        microvm.ours(json.dumps(rows))


@pytest.mark.parametrize("rows", [
    [{"name": NAME, "id": "a1", "status": "running"}, "odd"],             # a row that isn't an object
    [{"name": NAME, "id": "a1", "status": "running"}, {"status": "running"}],   # a row with no name
    [{"id": "a1"}],
    [{"name": 7, "id": "a1"}],
    [{"name": "", "id": "a1"}],
    [None],
])
def test_a_listing_with_a_row_it_cannot_read_is_refused_whoever_the_row_belongs_to(rows):
    """Aura's third review: a dropped row could have been Aura's own sandbox, and the listing would
    then read as a confirmed absence."""
    with pytest.raises(microvm.MicroVMError, match="couldn't be read"):
        microvm.ours(json.dumps(rows))
    with pytest.raises(microvm.MicroVMError):
        microvm.owned(json.dumps(rows), NAME, "a1")


def test_ownership_is_the_name_and_the_recorded_id_together():
    listing = json.dumps([{"name": NAME, "id": "ba1cacb6", "status": "stopped"}])
    assert microvm.owned(listing, NAME, "ba1cacb6") == "stopped"
    assert microvm.owned("[]", NAME, "ba1cacb6") is None  # gone: removal is confirmed
    with pytest.raises(microvm.MicroVMError, match="another id"):
        microvm.owned(listing, NAME, "ffffffff")  # the same name, made by someone else or made again
    with pytest.raises(microvm.MicroVMError):
        microvm.owned(listing, NAME, "")
    with pytest.raises(microvm.MicroVMError):
        microvm.owned("error: daemon not running", NAME, "ba1cacb6")


RULES = [  # `sbx policy ls NAME --json` on 2026-12-09, deny-all preset, cut to the fields that matter
    {"scope": "global", "applies_to": "all", "resource_type": "filesystem:read", "decision": "allow", "resources": ["**"], "status": "active"},
    {"scope": "global", "applies_to": "all", "resource_type": "filesystem:write", "decision": "allow", "resources": ["**"], "status": "active"},
    {"scope": "global", "applies_to": "all", "resource_type": "network", "decision": "deny", "resources": ["**"], "status": "active"},
]
ALLOW = {"scope": f"sandbox:{NAME}", "applies_to": f"sandbox:{NAME}", "resource_type": "network", "decision": "allow",
         "resources": ["example.com"], "status": "active"}


def test_the_policy_is_offline_only_when_it_is_exactly_the_three_defaults():
    """Aura's fifth review: the check accepted extra rules of a known type and skipped filesystem
    rules. It is now an exact match, for the namespace and for one sandbox's read-back alike
    (measured: a sandbox with nothing scoped to it prints the same three rules)."""
    assert microvm.policy_argv("/bin/sbx", NAME) == ["/bin/sbx", "--no-input", "policy", "ls", NAME, "--json"]
    assert microvm.policy_argv("/bin/sbx") == ["/bin/sbx", "--no-input", "policy", "ls", "--json"]
    with pytest.raises(microvm.MicroVMError):
        microvm.policy_argv("/bin/sbx", "claude-mine")
    microvm.require_offline(json.dumps({"rules": RULES}))  # no error
    microvm.require_offline(json.dumps({"rules": list(reversed(RULES))}))  # in any order


@pytest.mark.parametrize("rules, why", [
    (RULES + [ALLOW], "beyond"),                                                    # one host opened for this sandbox
    (RULES + [{**ALLOW, "scope": "global", "applies_to": "all"}], "beyond"),        # or for every sandbox
    (RULES + [{**ALLOW, "status": "disabled"}], "beyond"),                          # whatever its status says
    (RULES + [{**ALLOW, "resource_type": "network:udp"}], "beyond"),                # a type never measured
    (RULES + [{**RULES[2], "resource_type": "network:udp"}], "beyond"),             # ... even as a deny
    (RULES + [{**RULES[2], "resources": ["*.example.com"]}], "beyond"),             # an extra deny of a known type
    (RULES + [{**RULES[0], "scope": f"sandbox:{NAME}"}], "beyond"),                 # a default, but scoped
    (RULES + [{**RULES[1], "resources": ["/Users/someone"]}], "beyond"),            # a filesystem rule of another shape
    (RULES + [{**RULES[1], "decision": "deny"}], "beyond"),
    (RULES + [RULES[2]], "missing or repeated"),                                    # a default twice
    (RULES[:2], "missing or repeated"),                                             # no default deny at all
    (RULES[1:], "missing or repeated"),                                             # a filesystem default gone
    (RULES[:2] + [{**RULES[2], "status": "disabled"}], "beyond"),
    (RULES[:2] + [{k: v for k, v in RULES[2].items() if k != "status"}], "beyond"),
    (RULES + [{"scope": "global", "decision": "allow"}], "read"),                   # a rule with no resource type
    (RULES + [{**RULES[2], "resources": [7]}], "read"),
    (RULES + [{**RULES[2], "resources": "**"}], "read"),
    (RULES + ["odd"], "read"),
])
def test_anything_else_is_refused_with_the_reason(rules, why):
    with pytest.raises(microvm.MicroVMError, match=why):
        microvm.require_offline(json.dumps({"rules": rules}))


@pytest.mark.parametrize("answer", ["", "[]", "{}", "error: sandbox 'aura-h-0000ffff' not found\n  try: sbx ls",
                                    '{"rules": "none"}', '{"rules": []}', "null"])
def test_a_policy_answer_that_cannot_be_read_is_refused(answer):
    with pytest.raises(microvm.MicroVMError):
        microvm.require_offline(answer)


def test_no_secret_may_be_stored_for_sbx_at_all():
    """`sbx secret ls --json` with nothing stored, as measured. A global secret would be injected
    into Aura's sandboxes, so any entry of any kind refuses."""
    assert microvm.secrets_argv("/bin/sbx") == ["/bin/sbx", "--no-input", "secret", "ls", "--json"]
    empty = {"secrets": [], "custom_secrets": [], "shadowed_services": [], "env_only_count": 0}
    microvm.require_no_secrets(json.dumps(empty))  # no error
    for change in ({"secrets": [{"service": "anthropic"}]}, {"custom_secrets": [{"name": "x"}]},
                   {"shadowed_services": ["openai"]}, {"env_only_count": 1}, {"new_kind_of_secret": ["x"]}):
        with pytest.raises(microvm.MicroVMError):
            microvm.require_no_secrets(json.dumps({**empty, **change}))
    for unreadable in ("", "No secrets", "[]", '{"secrets": []}', "null", "error: daemon not running"):
        with pytest.raises(microvm.MicroVMError):  # a missing field is not an empty one
            microvm.require_no_secrets(unreadable)
    # Aura's third review: an unknown field or a wrong type is refused even when it is falsy.
    for change in ({"new_kind_of_secret": []}, {"future_count": 0}, {"secrets": None}, {"secrets": ""}, {"secrets": {}},
                   {"env_only_count": False}, {"env_only_count": "0"}, {"custom_secrets": 0}):
        with pytest.raises(microvm.MicroVMError, match="couldn't be listed"):
            microvm.require_no_secrets(json.dumps({**empty, **change}))


def test_only_a_default_deny_preset_counts_as_offline():
    """S0: `sbx policy ls` under deny-all, as printed on 2026-12-09."""
    deny = ("POLICY             SOURCE   APPLIES TO   SUMMARY\n"
            "default-deny-all   local    all          network: deny when no rule decides\n"
            "local-policy       local    all          filesystem read: 1 allow; filesystem write: 1 allow\n")
    assert microvm.denies_by_default(deny)
    assert not microvm.denies_by_default(deny.replace("deny when no rule decides", "allow when no rule decides"))
    assert not microvm.denies_by_default("error: global network policy has not been initialized")
    assert not microvm.denies_by_default("")
