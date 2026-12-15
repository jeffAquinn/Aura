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


# ── S5: the pull window (docker-sandboxes-s5.md, ticket T1) ──────────────────────────────────────

DIGEST = "sha256:" + "ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
IDS = {"registry-1.docker.io": "02c0ca9f-c135-44ad-8e33-5221c5447849",
       "auth.docker.io": "888444d2-7e07-49d3-9513-cc361dc3b160",
       "production.cloudfront.docker.com": "0334216b-8259-4e59-93b8-d437d74046ae"}


def _window_rule(host, name=NAME, **changes):
    """One of the three rules `sbx policy allow network --sandbox NAME …` added, as measured (M1)."""
    rule = {"id": IDS[host], "name": IDS[host], "policy_id": "9aaa6ba6-4307-4255-a4dc-3c30ecd2cc53",
            "scope": f"sandbox:{name}", "applies_to": f"sandbox:{name}", "resource_type": "network",
            "decision": "allow", "resources": [host], "origin": "scoped", "layer": "local", "status": "active",
            "editable": True, "sandbox_id": name, "provenance": {"created_via": "added"},
            "actions": ["net:connect:tcp"]}
    rule.update(changes)
    return rule


WINDOW = [_window_rule(host) for host in IDS]


@pytest.mark.parametrize("text, repository, tag, digest", [
    ("postgres:16", "library/postgres", "16", None),
    ("docker.io/library/postgres:16", "library/postgres", "16", None),
    ("bitnami/redis:7.2.4-debian-12-r0", "bitnami/redis", "7.2.4-debian-12-r0", None),
    ("postgres@" + DIGEST, "library/postgres", None, DIGEST),
    ("docker.io/my-org/sub.path/app_x:v1", "my-org/sub.path/app_x", "v1", None),
])
def test_an_image_reference_is_read_as_a_docker_hub_repository_with_a_tag_or_a_digest(text, repository, tag, digest):
    ref = microvm.image_reference(text)
    assert (ref.repository, ref.tag, ref.digest) == (repository, tag, digest)
    assert microvm.image_reference(ref.shown).repository == repository  # what the card shows reads back the same


@pytest.mark.parametrize("text", [
    "postgres",                                   # no tag or digest: nothing is assumed
    "ghcr.io/owner/app:1",                        # another registry's host
    "registry-1.docker.io/library/postgres:16",   # even Docker's own, spelt as a host
    "localhost:5000/app:1", "index.docker.io/library/postgres:16", "quay.io/x/y:1",
    "Postgres:16",                                # upper case in the repository
    "postgres:16@" + DIGEST,                      # both a tag and a digest
    "postgres:-16", "postgres:" + "a" * 129,      # a tag Docker wouldn't take
    "postgres@sha256:abc", "postgres@sha512:" + "a" * 128, "postgres@" + DIGEST.upper(),
    "postgres:16\n", " postgres:16", "postgres:16 ", "post\u200bgres:16", "postgrés:16",  # hidden or non-ASCII
    "library//postgres:16", "/postgres:16", "postgres/:16", "a..b:1", "-x:1",
    "x/" * 130 + "y:1",                           # over 255 characters
    "", ":16", "@" + DIGEST,
])
def test_any_other_image_reference_is_refused_before_a_card(text):
    with pytest.raises(microvm.MicroVMError):
        microvm.image_reference(text)


def test_a_reference_is_pinned_to_a_digest_and_only_to_one():
    ref = microvm.image_reference("postgres:16")
    assert ref.shown == "docker.io/library/postgres:16"
    assert ref.pinned(DIGEST) == f"docker.io/library/postgres@{DIGEST}"
    pinned = microvm.image_reference("postgres@" + DIGEST)
    assert pinned.pinned() == f"docker.io/library/postgres@{DIGEST}"
    with pytest.raises(microvm.MicroVMError):
        ref.pinned()  # a tag alone is never pulled
    with pytest.raises(microvm.MicroVMError):
        pinned.pinned("sha256:" + "0" * 64)  # a digest given with the request can't be swapped
    with pytest.raises(microvm.MicroVMError):
        ref.pinned("sha256:abc")


def test_the_window_lines_name_only_this_sandbox_and_docker_hubs_three_hosts():
    """M1 and M2: one allow names the three hosts; each rule is removed by its id, with --force,
    since --no-input refuses the confirmation otherwise and the rule stays."""
    assert microvm.PULL_HOSTS == ("registry-1.docker.io", "auth.docker.io", "production.cloudfront.docker.com")
    assert microvm.pull_window_argv("/bin/sbx", NAME) == [
        "/bin/sbx", "--no-input", "policy", "allow", "network", "--sandbox", NAME,
        "registry-1.docker.io,auth.docker.io,production.cloudfront.docker.com"]
    rule = IDS["auth.docker.io"]
    assert microvm.close_window_argv("/bin/sbx", NAME, rule) == [
        "/bin/sbx", "--no-input", "policy", "rm", "network", "--sandbox", NAME, "--id", rule, "--force"]
    for bad in ("", "default-net-deny", "0334216b; rm -rf /", "--all", rule.upper()):
        with pytest.raises(microvm.MicroVMError):
            microvm.close_window_argv("/bin/sbx", NAME, bad)
    for line in (microvm.pull_window_argv, microvm.policy_log_argv):
        with pytest.raises(microvm.MicroVMError):
            line("/bin/sbx", "claude-mine")


def test_the_pull_runs_the_servers_own_line_on_the_elevated_profile():
    ref = microvm.image_reference("postgres:16")
    argv = microvm.pull_argv("/bin/sbx", NAME, ref, DIGEST)
    assert argv == ["/bin/sbx", "--no-input", "exec", NAME, "--", "docker", "pull", f"docker.io/library/postgres@{DIGEST}"]
    assert "-u" not in argv  # Docker inside: the kit's docker group stays
    with pytest.raises(microvm.MicroVMError):
        microvm.pull_argv("/bin/sbx", NAME, ref, None)


def test_a_window_is_proved_only_when_it_is_the_offline_three_and_exactly_the_three_scoped_allows():
    """Both reads during the window (M1: the namespace's listing shows the scoped rules too)."""
    for rules in (RULES + WINDOW, list(reversed(RULES + WINDOW)), WINDOW[1:] + RULES + WINDOW[:1]):
        assert microvm.require_pull_window(json.dumps({"rules": rules}), NAME) == IDS


@pytest.mark.parametrize("rules", [
    RULES,                                                                         # no window at all
    RULES + WINDOW[:2],                                                            # a partial window
    RULES + WINDOW + [WINDOW[0]],                                                  # a rule twice
    RULES + WINDOW + [{**ALLOW, "resources": ["pypi.org"]}],                       # a fourth host
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", resources=["pypi.org"])],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", resources=["*.docker.com"])],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", resources=["production.cloudfront.docker.com:443"])],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com",
                                       resources=["production.cloudfront.docker.com", "pypi.org"])],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", scope="global", applies_to="all")],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", name="aura-h-0000ffff")],  # another sandbox's
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", sandbox_id="aura-h-0000ffff")],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", status="pending")],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", decision="deny")],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", resource_type="network:udp")],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", actions=["net:connect:tcp", "net:connect:udp"])],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", id="not-a-uuid")],
    RULES + WINDOW[:2] + [_window_rule("production.cloudfront.docker.com", id=IDS["auth.docker.io"])],  # two rules, one id
    RULES[:2] + WINDOW,                                                            # the default deny gone
    RULES + [{**RULES[2], "status": "disabled"}] + WINDOW,
    RULES + [{**ALLOW, "scope": "global", "applies_to": "all", "resources": ["**"]}] + WINDOW,
    RULES + WINDOW + ["odd"],
])
def test_anything_else_is_not_a_window(rules):
    with pytest.raises(microvm.MicroVMError):
        microvm.require_pull_window(json.dumps({"rules": rules}), NAME)


@pytest.mark.parametrize("answer", ["", "[]", "{}", "null", '{"rules": []}', "error: daemon not running"])
def test_a_window_read_that_cannot_be_read_is_not_a_window(answer):
    with pytest.raises(microvm.MicroVMError):
        microvm.require_pull_window(answer, NAME)


LOG = {  # `sbx policy log NAME --json --limit 0`, as measured (M4), cut to the fields read
    "allowed": [
        {"sandbox_id": NAME, "host": "production.cloudfront.docker.com:443", "proxy_type": "forward-bypass", "count": 2},
        {"sandbox_id": NAME, "host": "registry-1.docker.io:443", "proxy_type": "forward", "count": 2},
        {"sandbox_id": NAME, "host": "auth.docker.io:443", "proxy_type": "forward", "count": 1},
    ],
    "blocked": [
        {"sandbox_id": NAME, "host": "registry-1.docker.io:443", "proxy_type": "forward", "count": 2,
         "rule": "no applicable policies", "reason": "No matching allow rule (default deny)"},
    ],
}


def test_the_policy_log_is_read_as_counts_per_host():
    assert microvm.policy_log_argv("/bin/sbx", NAME) == ["/bin/sbx", "--no-input", "policy", "log", NAME, "--json",
                                                         "--limit", "0"]
    counts = microvm.policy_log_counts(json.dumps(LOG), NAME)
    assert counts == {("allowed", "production.cloudfront.docker.com:443"): 2, ("allowed", "registry-1.docker.io:443"): 2,
                      ("allowed", "auth.docker.io:443"): 1, ("blocked", "registry-1.docker.io:443"): 2}
    twice = {"allowed": LOG["allowed"] + [{**LOG["allowed"][0], "proxy_type": "forward"}], "blocked": []}
    assert microvm.policy_log_counts(json.dumps(twice), NAME)[("allowed", "production.cloudfront.docker.com:443")] == 4
    for empty in ('{"allowed": [], "blocked": []}', '{"allowed": null, "blocked": null}', "{}"):
        assert microvm.policy_log_counts(empty, NAME) == {}


@pytest.mark.parametrize("answer", [
    "", "[]", "null", "error: daemon not running", '{"allowed": "x"}', '{"allowed": [7]}',
    json.dumps({"allowed": [{**LOG["allowed"][0], "count": -1}]}),
    json.dumps({"allowed": [{**LOG["allowed"][0], "count": "2"}]}),
    json.dumps({"allowed": [{**LOG["allowed"][0], "count": True}]}),
    json.dumps({"allowed": [{k: v for k, v in LOG["allowed"][0].items() if k != "host"}]}),
    json.dumps({"blocked": [{**LOG["blocked"][0], "sandbox_id": "aura-h-0000ffff"}]}),  # another sandbox's entry
])
def test_a_policy_log_that_cannot_be_read_is_refused(answer):
    with pytest.raises(microvm.MicroVMError):
        microvm.policy_log_counts(answer, NAME)


def test_the_windows_record_is_the_policy_logs_difference_from_its_baseline():
    """Aura's condition 2: the log is kept per sandbox name and outlives the sandbox (M4), so one
    window is what the counts gained since the baseline; with no baseline the record says cumulative."""
    before = microvm.policy_log_counts(json.dumps(LOG), NAME)
    after = dict(before)
    after[("allowed", "registry-1.docker.io:443")] += 2
    after[("allowed", "production.cloudfront.docker.com:443")] += 6
    after[("blocked", "pypi.org:443")] = 1
    record = microvm.policy_log_difference(before, after)
    assert record == {"cumulative": False,
                      "allowed": {"production.cloudfront.docker.com:443": 6, "registry-1.docker.io:443": 2},
                      "blocked": {"pypi.org:443": 1}}
    assert microvm.policy_log_difference(before, before) == {"cumulative": False, "allowed": {}, "blocked": {}}
    whole = microvm.policy_log_difference(None, after)
    assert whole["cumulative"] is True and whole["blocked"] == {"pypi.org:443": 1, "registry-1.docker.io:443": 2}
    shrunk = {key: 0 for key in before}  # a log that went backwards isn't a difference: it is said whole
    assert microvm.policy_log_difference(before, shrunk)["cumulative"] is True


# ── S5 code review, finding 1: the pulled image gets the name Neo asked for ─────────────────────

def test_s5_tag_argv_names_the_pinned_image_by_the_tag_neo_asked_for():
    ref = microvm.image_reference("postgres:16")
    digest = "sha256:" + "c" * 64
    assert ref.tagged == "docker.io/library/postgres:16"
    assert microvm.tag_argv("/usr/local/bin/sbx", "aura-h-0000000a", ref, digest) == [
        "/usr/local/bin/sbx", "--no-input", "exec", "aura-h-0000000a", "--", "docker", "tag",
        f"docker.io/library/postgres@{digest}", "docker.io/library/postgres:16"]
    assert microvm.image_reference("postgres@" + digest).tagged is None  # by digest: nothing to name
    with pytest.raises(microvm.MicroVMError):
        microvm.tag_argv("/usr/local/bin/sbx", "someone-else", ref, digest)


def test_s5_a_foreign_registry_is_refused_without_quoting_neos_text():
    """Aura's post-build review: the refusal came before masking, so it names nothing of his."""
    with pytest.raises(microvm.MicroVMError) as refused:
        microvm.image_reference("ghcr.io/owner/app:1")
    assert "ghcr" not in str(refused.value) and "Docker Hub" in str(refused.value)
