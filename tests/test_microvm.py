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
    plain = microvm.exec_argv("/bin/sbx", NAME, work, "pytest -q", MARK)
    assert plain[:6] == ["/bin/sbx", "--no-input", "exec", "-u", microvm.PLAIN_USER, NAME] and plain[6] == "--"
    assert microvm.PLAIN_USER == "1000:1000"
    elevated = microvm.exec_argv("/bin/sbx", NAME, work, "docker compose up -d", MARK, elevated=True)
    assert elevated[:5] == ["/bin/sbx", "--no-input", "exec", NAME, "--"] and "-u" not in elevated
    assert "sudo" not in microvm.RUN_SCRIPT  # a run never asks for root, whatever its profile


def test_exec_passes_the_command_as_one_argument_the_script_never_reads_as_code():
    work = Path("/data/hol sessions/h-88f2d0d5/work")
    command = "docker compose up -d && pytest -q 'tests/it test.py'; echo \"$HOME\""
    argv = microvm.exec_argv("/bin/sbx", NAME, work, command, MARK)
    script = argv.index("--") + 1
    assert argv[script:script + 3] == ["sh", "-c", microvm.RUN_SCRIPT] and argv[script + 3] == "aura-microvm"
    assert argv[script + 4:] == [str(work), command, MARK]
    assert command not in microvm.RUN_SCRIPT and MARK not in microvm.RUN_SCRIPT
    for positional in ('"$1"', '"$2"', '"$3:'):  # each used inside double quotes, as data
        assert positional in microvm.RUN_SCRIPT


def test_exec_refuses_an_empty_command_a_bad_mark_and_a_sandbox_that_isnt_ours():
    work = Path("/a/work")
    with pytest.raises(microvm.MicroVMError):
        microvm.exec_argv("/bin/sbx", NAME, work, "  ", MARK)
    with pytest.raises(microvm.MicroVMError):
        microvm.exec_argv("/bin/sbx", "claude-mine", work, "true", MARK)
    for mark in ("", "short", "has space " * 4, "$(rm -rf /)aaaaaaaaaaaaaaaaaaaaaa"):
        with pytest.raises(microvm.MicroVMError):
            microvm.exec_argv("/bin/sbx", NAME, work, "true", mark)


def test_every_call_gets_a_mark_of_its_own():
    marks = {microvm.new_mark() for _ in range(50)}
    assert len(marks) == 50 and all(microvm.MARK.fullmatch(mark) for mark in marks)


@pytest.mark.parametrize("code, stderr, timed_out, cancelled, kind, exit_code", [
    (0, f"{MARK}:started\n", False, False, "completed", 0),
    (3, f"{MARK}:started\nboom\n", False, False, "completed", 3),
    (125, f"{MARK}:started\n", False, False, "completed", 125),          # the command's own 125
    (125, f"cp: cannot stat\n{MARK}:setup-failed\n", False, False, "setup_failed", None),
    (125, "error: sandbox not found\n", False, False, "launch_failed", None),   # sbx's own 125
    (1, "error: not signed in to Docker\n", False, False, "launch_failed", None),
    (0, "", False, False, "launch_failed", None),                        # no mark at all: nothing proves it ran
    (None, f"{MARK}:started\n", True, False, "timed_out", None),
    (None, f"{MARK}:started\n", False, True, "cancelled", None),
    (0, f"{MARK}:started\n", True, True, "cancelled", None),             # the user's Stop wins over the clock
])
def test_a_runs_outcome_says_what_happened_not_just_a_number(code, stderr, timed_out, cancelled, kind, exit_code):
    """S1b (Aura's finding): exit 125 has three sources (the command, sbx, the copy of the workspace).
    The wrapper marks each call, so they are told apart and an infrastructure failure never looks
    like the command's result."""
    outcome = microvm.outcome(code, "out\n", stderr, MARK, timed_out=timed_out, cancelled=cancelled)
    assert (outcome.kind, outcome.exit_code) == (kind, exit_code)
    assert MARK not in outcome.stderr and outcome.stdout == "out\n"
    assert outcome.ran == (kind == "completed")


def test_a_command_cannot_forge_a_setup_failure_or_a_start():
    """Only the first mark line counts, and the wrapper prints it before the command starts: whatever
    the command prints afterwards, even with the mark, changes nothing."""
    forged = microvm.outcome(0, "", f"{MARK}:started\n{MARK}:setup-failed\n", MARK)
    assert forged.kind == "completed" and forged.exit_code == 0
    other = microvm.outcome(0, "", "b" * 32 + ":started\n", MARK)  # some other call's mark
    assert other.kind == "launch_failed"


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
                          {"name": "aura-h-0000aaaa", "id": "9d1e", "status": "stopped"}, {"status": "running"}, "odd"])
    assert microvm.ours(listing) == {NAME: {"id": "57c775c3", "status": "running"},
                                     "aura-h-0000aaaa": {"id": "9d1e", "status": "stopped"}}
    assert microvm.ours("[]") == {}  # what `sbx ls --json` prints when there is none (measured)


@pytest.mark.parametrize("broken", ["", "No sandboxes found", "{}", "null", "error: not signed in to Docker", "[1, 2"])
def test_a_listing_that_cannot_be_read_is_an_error_not_an_empty_inventory(broken):
    """S1b (Aura's finding): "nothing of ours is left" and "I couldn't tell" must never look alike
    to the code that removes leftovers."""
    with pytest.raises(microvm.MicroVMError):
        microvm.ours(broken)


def test_only_a_default_deny_preset_counts_as_offline():
    """S0: `sbx policy ls` under deny-all, as printed on 2026-12-09."""
    deny = ("POLICY             SOURCE   APPLIES TO   SUMMARY\n"
            "default-deny-all   local    all          network: deny when no rule decides\n"
            "local-policy       local    all          filesystem read: 1 allow; filesystem write: 1 allow\n")
    assert microvm.denies_by_default(deny)
    assert not microvm.denies_by_default(deny.replace("deny when no rule decides", "allow when no rule decides"))
    assert not microvm.denies_by_default("error: global network policy has not been initialized")
    assert not microvm.denies_by_default("")
