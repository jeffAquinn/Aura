"""The `sbx` command lines for a session's microVM (docker-sandboxes-design.md, ticket S1). No test here
runs `sbx`: the lines were checked against the real CLI on 2026-12-09 (S0 in the spec)."""

import json
from pathlib import Path

import pytest

from aura.developer import microvm


def test_the_name_is_the_sessions_and_nothing_else_is_ours():
    assert microvm.name_for("h-88f2d0d5") == "aura-h-88f2d0d5"
    assert microvm.is_ours("aura-h-88f2d0d5")
    for other in ("claude-myproject", "aura-spike", "aura-h-88f2d0d5-x", "aura-h-XYZ", "", "default"):
        assert not microvm.is_ours(other), other


@pytest.mark.parametrize("session", ["", "h-1", "../etc", "h-88f2d0d5; rm -rf /", "h-88F2D0D5", "h-88f2d0d5\n"])
def test_a_session_id_that_isnt_one_gets_no_name(session):
    with pytest.raises(microvm.MicroVMError):
        microvm.name_for(session)


def test_create_caps_the_microvm_and_mounts_the_workspace_read_only_second():
    """S0: the first mount can't be read-only and memory defaults to half the Mac's, so the first path
    is the session's empty folder and the caps are always given."""
    scratch, work = Path("/data/hol sessions/h-88f2d0d5/microvm"), Path("/data/hol sessions/h-88f2d0d5/work")
    argv = microvm.create_argv("/bin/sbx", "aura-h-88f2d0d5", scratch, work)
    assert argv[:3] == ["/bin/sbx", "--no-input", "create"]
    assert argv[argv.index("--name") + 1] == "aura-h-88f2d0d5"
    assert argv[argv.index("--memory") + 1] == microvm.MEMORY and argv[argv.index("--cpus") + 1] == str(microvm.CPUS)
    assert argv[-3:] == ["shell", str(scratch), f"{work}:ro"]  # a path with a space stays one argument
    assert "--skills" in argv and argv[argv.index("--skills") + 1] == "off"  # none of the user's skills store


def test_a_workspace_path_that_would_change_the_mount_is_refused():
    with pytest.raises(microvm.MicroVMError):
        microvm.create_argv("/bin/sbx", "aura-h-88f2d0d5", Path("/a/microvm"), Path("/a/work:rw"))
    with pytest.raises(microvm.MicroVMError):
        microvm.create_argv("/bin/sbx", "aura-h-88f2d0d5", Path("relative"), Path("/a/work"))
    with pytest.raises(microvm.MicroVMError):
        microvm.create_argv("/bin/sbx", "claude-mine", Path("/a/microvm"), Path("/a/work"))


def test_exec_passes_the_command_as_one_argument_the_script_never_reads_as_code():
    work = Path("/data/hol sessions/h-88f2d0d5/work")
    command = "docker compose up -d && pytest -q 'tests/it test.py'; echo \"$HOME\""
    argv = microvm.exec_argv("/bin/sbx", "aura-h-88f2d0d5", work, command)
    assert argv[:5] == ["/bin/sbx", "--no-input", "exec", "aura-h-88f2d0d5", "--"]
    assert argv[5:8] == ["sh", "-c", microvm.RUN_SCRIPT] and argv[8] == "aura-microvm"
    assert argv[9:] == [str(work), command]
    assert command not in microvm.RUN_SCRIPT and '"$1"' in microvm.RUN_SCRIPT and '"$2"' in microvm.RUN_SCRIPT
    assert f"exit {microvm.SETUP_FAILED}" in microvm.RUN_SCRIPT  # a failed copy is told from the command's own exit


def test_exec_refuses_an_empty_command_and_a_sandbox_that_isnt_ours():
    with pytest.raises(microvm.MicroVMError):
        microvm.exec_argv("/bin/sbx", "aura-h-88f2d0d5", Path("/a/work"), "  ")
    with pytest.raises(microvm.MicroVMError):
        microvm.exec_argv("/bin/sbx", "claude-mine", Path("/a/work"), "true")


def test_stop_and_remove_name_one_of_ours_and_never_everything():
    assert microvm.stop_argv("/bin/sbx", "aura-h-88f2d0d5") == ["/bin/sbx", "--no-input", "stop", "aura-h-88f2d0d5"]
    remove = microvm.remove_argv("/bin/sbx", "aura-h-88f2d0d5")
    assert remove == ["/bin/sbx", "--no-input", "rm", "--force", "aura-h-88f2d0d5"] and "--all" not in remove
    for build in (microvm.stop_argv, microvm.remove_argv):
        with pytest.raises(microvm.MicroVMError):
            build("/bin/sbx", "claude-mine")


def test_the_environment_turns_telemetry_off_whatever_the_callers_says():
    env = microvm.environment({"PATH": "/usr/bin", "SBX_NO_TELEMETRY": "0"})
    assert env["SBX_NO_TELEMETRY"] == "1" and env["PATH"] == "/usr/bin"


def test_the_listing_gives_only_our_sandboxes_and_survives_anything_else():
    listing = json.dumps([{"name": "aura-h-88f2d0d5", "status": "running"}, {"name": "claude-mine", "status": "stopped"},
                          {"name": "aura-h-0000aaaa", "status": "stopped"}, {"status": "running"}, "odd"])
    assert microvm.ours(listing) == {"aura-h-88f2d0d5": "running", "aura-h-0000aaaa": "stopped"}
    for broken in ("", "No sandboxes found", "{}", "null"):
        assert microvm.ours(broken) == {}


def test_only_a_default_deny_preset_counts_as_offline():
    """S0: `sbx policy ls` under deny-all, as printed on 2026-12-09."""
    deny = ("POLICY             SOURCE   APPLIES TO   SUMMARY\n"
            "default-deny-all   local    all          network: deny when no rule decides\n"
            "local-policy       local    all          filesystem read: 1 allow; filesystem write: 1 allow\n")
    assert microvm.denies_by_default(deny)
    assert not microvm.denies_by_default(deny.replace("deny when no rule decides", "allow when no rule decides"))
    assert not microvm.denies_by_default("error: global network policy has not been initialized")
    assert not microvm.denies_by_default("")
