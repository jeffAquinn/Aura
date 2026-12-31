"""W4a and W4c: Aura's server runs the agreed check itself, and only that run becomes Verify evidence.

The check runs in its own container: no engine, no credentials, no network, and a throwaway copy of
the workspace, which itself is mounted read-only
(design: Aura/docs/specs/w4-verify-gate-design.md, section 3a).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from aura.developer import container as dc
from aura.developer.container import (
    CHECK_OUTPUT,
    CheckOutcome,
    check_argv,
    execute_check,
)
from aura.developer.engines import VERIFY_HOOK, ClaudeCodeWithCrew


def test_the_check_container_has_no_network_no_credentials_and_a_throwaway_copy_of_the_workspace(tmp_path):
    """Third live run, 2026-12-07: a check that writes beside its script could never pass on the
    read-only mount. The workspace is still mounted read-only, at /src; the check runs in a copy
    of it held in the container's memory, which is gone when the container is."""
    argv = check_argv("docker", "aura-check-1", tmp_path, "python3 -m unittest -q")
    joined = " ".join(argv)
    assert argv[argv.index("--network") + 1] == "none"
    assert f"{tmp_path}:/src:ro" in argv and argv[argv.index("-w") + 1] == "/work"
    assert not any(a.startswith(f"{tmp_path}:") and not a.endswith(":ro") for a in argv)  # the host copy is never writable
    work = next(a for a in argv if a.startswith("/work:"))
    assert argv[argv.index(work) - 1] == "--tmpfs" and "rw" in work and "exec" in work and "size=" in work
    assert "--read-only" in argv and "ALL" == argv[argv.index("--cap-drop") + 1]
    assert "no-new-privileges" in argv
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in joined and "OPENAI" not in joined and "--add-host" not in joined
    assert argv[-1] == "python3 -m unittest -q"  # the agreed command, as one argument, never spliced into the script
    assert argv[-5:-3] == ["sh", "-c"] and argv[-2] == "aura-check" and "cp -a /src/. /work/" in argv[-3] and 'sh -c "$1"' in argv[-3]
    assert argv[argv.index("--name") + 1] == "aura-check-1"


def test_the_check_copy_leaves_out_the_generated_folders_the_snapshot_leaves_out(tmp_path):
    """Third fpb run at The ONE (2026-12-07): Neo's own run of check.py left a __pycache__ beside it.
    The workspace snapshot and the change list ignore such folders, but the check's copy held it, so a
    check that pinned the file list failed, and deleting the folder changed nothing the server could
    see: the check never ran again. A check now sees what the snapshot sees."""
    from aura.developer import vault_tasks as vt

    script = check_argv("docker", "aura-check-1", tmp_path, "true")[-3]
    copy, clean, run = script.index("cp -a /src/. /work/"), script.index("find /work"), script.index('exec sh -c "$1"')
    assert copy < clean < run  # copied, cleaned, then the agreed command
    for name in vt.GENERATED:
        assert f"-name {name}" in script, name
    assert "-type d" in script and "-prune" in script and "rm -rf" in script
    assert "$1" not in script[clean:run]  # the agreed command is never part of the clean-up


@pytest.mark.parametrize(("command", "status", "code"), [
    ("echo ok", "passed", 0),
    ("echo broken >&2; exit 3", "failed", 3),
])
def test_the_exit_code_decides_passed_or_failed_and_output_is_kept(command, status, code):
    outcome = execute_check(["sh", "-c", command], 10, threading.Event(), kill=lambda: None)
    assert (outcome.status, outcome.exit_code) == (status, code)
    assert ("ok" if code == 0 else "broken") in outcome.output


def test_a_check_that_runs_too_long_is_timed_out_and_killed():
    killed: list[bool] = []
    outcome = execute_check(["sh", "-c", "sleep 5"], 0.3, threading.Event(), kill=lambda: killed.append(True))
    assert outcome.status == "timed_out" and killed


def test_stop_interrupts_the_check():
    stop = threading.Event()
    stop.set()
    outcome = execute_check(["sh", "-c", "sleep 5"], 10, stop, kill=lambda: None)
    assert outcome.status == "interrupted"


def test_long_output_keeps_its_end_where_test_failures_are():
    outcome = execute_check(["sh", "-c", "seq 1 20000"], 10, threading.Event(), kill=lambda: None)
    assert outcome.output.endswith("20000\n") and len(outcome.output) <= CHECK_OUTPUT


def test_when_docker_is_unavailable_the_check_is_interrupted_not_passed(tmp_path, monkeypatch):
    def down(self, on_status):
        raise dc.SandboxUnavailable("Docker isn't running.")

    monkeypatch.setattr(dc.DevContainer, "ensure_image", down)
    box = dc.DevContainer.__new__(dc.DevContainer)
    box.audit = type("A", (), {"record": lambda *a, **k: None})()
    outcome = box.run_check(Path(tmp_path), "true", 10, threading.Event())
    assert outcome == CheckOutcome("interrupted", None, "Docker isn't running.", outcome.seconds)


# ── W4c: the Stop-hook reminder in Claude Code's read-only managed settings ───────────────────


def test_managed_settings_are_mounted_read_only_and_only_managed_hooks_run(tmp_path):
    engine = ClaudeCodeWithCrew({}, verify={"ticket": "T-1", "check": "python3 -m unittest -q"})
    engine.prepare(tmp_path)
    folder = tmp_path / ClaudeCodeWithCrew.MANAGED
    assert (folder, "/etc/claude-code:ro") in engine.mounts(tmp_path)  # outside /work, read-only
    settings = json.loads((folder / "managed-settings.json").read_text())
    assert settings["allowManagedHooksOnly"] is True  # a hook Neo writes in /work is ignored
    (hook,) = settings["hooks"]["Stop"][0]["hooks"]
    assert hook["command"] == "python3 /etc/claude-code/verify_hook.py"
    assert json.loads((folder / "aura-check.json").read_text()) == {"ticket": "T-1", "check": "python3 -m unittest -q",
                                                                    "cwd": "/work"}
    assert (folder / "verify_hook.py").read_text() == VERIFY_HOOK.read_text()
    engine.finish(tmp_path)
    assert not folder.exists()


def test_without_an_agreed_check_there_is_no_hook_but_other_hooks_stay_off(tmp_path):
    engine = ClaudeCodeWithCrew({})
    engine.prepare(tmp_path)
    settings = json.loads((tmp_path / ClaudeCodeWithCrew.MANAGED / "managed-settings.json").read_text())
    assert settings == {"allowManagedHooksOnly": True}


def _hook(tmp_path, check, event, env=None, **more):
    """Run the hook script as Claude Code would, from a copy beside its aura-check.json."""
    folder = tmp_path / "managed"
    folder.mkdir(exist_ok=True)
    shutil.copyfile(VERIFY_HOOK, folder / "verify_hook.py")
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (folder / "aura-check.json").write_text(json.dumps({"ticket": "T-1", "check": check, "cwd": str(work), **more}))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    return subprocess.run([sys.executable, str(folder / "verify_hook.py")],
                          input=json.dumps({"cwd": str(elsewhere), **event}), env=env,
                          capture_output=True, text=True, timeout=30, check=False)


def test_a_failing_check_blocks_the_stop_once_with_its_output(tmp_path):
    run = _hook(tmp_path, "echo 'AssertionError: expected hello' >&2; exit 1", {"stop_hook_active": False})
    assert run.returncode == 2  # Claude Code keeps Neo working
    assert "T-1" in run.stderr and "fails (exit code 1)" in run.stderr and "expected hello" in run.stderr


def test_stop_hook_names_the_earlier_ticket_whose_check_this_one_broke(tmp_path):
    earlier = {"ticket": "T-0", "check": "echo 'AssertionError: the first one broke' >&2; exit 3"}
    run = _hook(tmp_path, "true", {"stop_hook_active": False}, earlier=earlier)
    assert run.returncode == 2 and "your own check passes" in run.stderr
    assert "earlier ticket T-0" in run.stderr and "fails (exit code 3)" in run.stderr and "the first one broke" in run.stderr
    own_first = _hook(tmp_path, "exit 1", {"stop_hook_active": False}, earlier=earlier)
    assert own_first.returncode == 2 and "T-1" in own_first.stderr and "T-0" not in own_first.stderr
    assert _hook(tmp_path, "true", {"stop_hook_active": False}, earlier={**earlier, "check": "true"}).returncode == 0
    assert _hook(tmp_path, "true", {"stop_hook_active": True}, earlier=earlier).returncode == 0


def test_stop_hook_never_blames_the_change_for_an_earlier_check_that_was_cut_short(tmp_path):
    from time import monotonic

    from aura.developer.verify_hook import fails

    soon = monotonic() + 1.5  # his own check used up the rest of the time both share
    assert fails("sleep 5", str(tmp_path), soon, cut_counts=False) is None
    assert "did not finish" in fails("sleep 5", str(tmp_path), monotonic() + 1.5)[0]


def test_after_one_reminder_the_turn_may_end_so_neo_can_explain(tmp_path):
    run = _hook(tmp_path, "exit 1", {"stop_hook_active": True})
    assert run.returncode == 0 and run.stderr == ""


def test_the_hook_runs_on_a_copy_of_the_servers_folder_not_where_claude_says(tmp_path):
    """Aura's W4 review, finding 6: the folder comes from the server's read-only file, not the event.
    Fourth live run, 2026-12-07: the hook ran the check in Neo's real workspace as his turn ended, so
    a file the check wrote (stamp.txt) became part of his change after he had removed it, and a
    reviewer blocked the ticket for it. The hook runs in a throwaway copy, as the server's run does."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "marker.txt").write_text("the server's folder")
    run = _hook(tmp_path, "test -f marker.txt && echo stamped > stamp.txt && test -f stamp.txt",
                {"stop_hook_active": False})
    assert run.returncode == 0, run.stderr
    assert sorted(p.name for p in work.iterdir()) == ["marker.txt"]  # what the check wrote is gone
    assert not (tmp_path / "elsewhere" / "stamp.txt").exists()


def test_neos_container_writes_no_python_cache_and_reviewers_are_told_caches_are_not_the_change(tmp_path):
    """Fourth fpb run at The ONE (2026-12-07): the server's check passed, then Agent Smith blocked the
    ticket because __pycache__ sat beside the script in /work. It can never reach the Vault. Python in
    Neo's container writes no bytecode cache, and a reviewer is told that such folders aren't the change."""
    from aura.developer import vault_tasks as vt
    from aura.developer.engines import Codex
    from aura.neo_agents import review_prompt

    box = dc.DevContainer.__new__(dc.DevContainer)
    argv = box.argv("docker", "aura-dev-x", Codex(), tmp_path, tmp_path, ["true"], proxy_ip="172.30.99.2",
                    network="e5" * 32)
    assert "PYTHONDONTWRITEBYTECODE=1" in argv and argv[argv.index("PYTHONDONTWRITEBYTECODE=1") - 1] == "-e"
    prompt = review_prompt("Agent Smith", "spec", "diff", "evidence", {})
    for name in vt.GENERATED:
        assert name in prompt, name
    assert "never reach the Vault" in prompt and "not a reason to BLOCK" in prompt


@pytest.mark.parametrize("command, code, output, names", [
    ("python -m pytest -q t.py", 127, "sh: 1: python: not found\n", "python"),             # live run h-88f2d0d5
    ("jq . a.json", 127, "/bin/sh: line 3: jq: command not found\n", "jq"),
    ("python -m pytest -q", 1, "/usr/bin/python3: No module named pytest\n", "pytest"),     # -m has no runner
    ("pytest -q || exit 1", 1, "sh: 1: pytest: not found\n", "pytest"),                     # a wrapper hid the 127
    ("timeout 10 pytest -q", 127, "timeout: failed to run command \u2018pytest\u2019: No such file or directory\n", "pytest"),
    ("env pytest -q", 127, "env: 'pytest': No such file or directory\n", "pytest"),
    ("make test", 126, "sh: 1: make: Permission denied\n", "make"),
    ("anything", 127, "", "127"),                                                         # nothing printed at all
    ("true", 125, "Aura could not copy the workspace for the check: cp: cannot stat\n", "copy"),
])
def test_a_check_whose_command_never_ran_is_told_from_one_that_failed(command, code, output, names):
    """N7 (Aura's ruling, 2026-12-09): in live run h-88f2d0d5 `python: not found` was taken for the
    failing check a ticket starts from. A tool the check calls, missing where checks run, is the
    sandbox's failure."""
    why = dc.could_not_run(code, output, command)
    assert why and names in why


@pytest.mark.parametrize("command, code, output", [
    ("python -m pytest -q", 1, "E   ModuleNotFoundError: No module named 'tally'\n1 failed in 0.02s\n"),
    ("python -m tally a.txt", 1, "/usr/bin/python3: No module named tally\n"),          # the ticket's own module
    ("python3 -m build", 1, "/usr/bin/python3: No module named build\n"),               # ... whatever its name
    ("./build/tally --json a", 127, "sh: 1: ./build/tally: not found\n"),               # the product, by its path
    ("timeout 10 ./build/tally", 127, "timeout: failed to run command './build/tally': No such file or directory\n"),
    ("./tally.sh", 126, "sh: 1: ./tally.sh: Permission denied\n"),
    ("python3 test_wc.py", 2, "python3: can't open file '/work/test_wc.py': [Errno 2] No such file or directory\n"),
    ("test -f missing.txt", 1, ""),
    ("python -m pytest -q", 1, "AssertionError: expected 3 lines, got 2\n"),
    # Code review, 2026-12-09: what the check's own programs print is the work's, not the sandbox's.
    ("python -m pytest -q", 1, "----- Captured stderr -----\n/bin/sh: 1: tally: not found\n1 failed\n"),
    ("python -m pytest -q", 1, "E   FileNotFoundError: [Errno 2] No such file or directory: 'jq'\n"),
    ("bash run.sh", 1, "bash: line 1: out.txt: Permission denied\n"),                   # a redirect, not a tool
    ("ruff --version || true; python -m pytest -q", 0, "sh: 1: ruff: not found\n7 passed in 0.06s\n"),  # tolerated
    ("python -m pytest -q", 0, "7 passed in 0.06s\n"),
    ("exit 125", 125, "the command chose 125 itself\n"),
])
def test_a_check_that_ran_is_never_called_unrunnable(command, code, output):
    """The product the ticket builds may be what is missing: that is the failure Check first wants."""
    assert dc.could_not_run(code, output, command) == ""


def test_the_runner_reports_an_unrunnable_check_with_its_reason(monkeypatch):
    class Proc:
        stdout = iter(["sh: 1: python: not found\n"])

        def poll(self):
            return 127

        def wait(self):
            return 127

        def kill(self):
            pass

    monkeypatch.setattr(dc.subprocess, "Popen", lambda *args, **kwargs: Proc())
    outcome = dc.execute_check(["docker", "run", "python -m pytest -q"], 10, threading.Event(), kill=lambda: None)
    assert outcome.status == "unrunnable" and outcome.exit_code == 127
    assert "python" in outcome.problem and "not found" in outcome.output


def test_the_image_turns_bytecode_caches_off_for_every_python_run_and_has_its_own_tag():
    """`python3 -I`, which Neo and the checks use, ignores PYTHONDONTWRITEBYTECODE. The image sets it
    in a .pth file, which site reads under -I too, and the tag changes so the image is rebuilt."""
    assert "sys.dont_write_bytecode = True" in dc.DOCKERFILE and ".pth" in dc.DOCKERFILE
    assert dc.DOCKERFILE.index("npm install") < dc.DOCKERFILE.index(".pth") < dc.DOCKERFILE.index("USER 1000")
    assert dc.IMAGE.endswith("-tools1")


def test_the_image_has_python_pytest_and_the_common_tools_pinned():
    """Live run h-88f2d0d5 (2026-12-09): Trinity planned `python -m pytest` checks and the image had
    neither name, so ticket 1 could never pass Verify. The user's decision: the image carries the
    tools and libraries most work needs, each at a fixed version, installed before USER 1000."""
    df = dc.DOCKERFILE
    for package in ("python-is-python3", "python3-pip", "make", "jq", "unzip", "sqlite3"):
        assert f" {package}" in df, package
    assert dict(dc.PYTHON_PACKAGES)["pytest"] and len(dc.PYTHON_PACKAGES) >= 6
    for name, version in dc.PYTHON_PACKAGES:
        assert f"{name}=={version}" in df, name
    assert "--only-binary=:all:" in df and "--no-deps" in df  # the listed set and nothing pip adds to it
    assert df.index("apt-get install") < df.index("pip install") < df.index("USER 1000")
    # No .pytest_cache or .ruff_cache in the workspace: a reviewer takes a cache for a new folder.
    assert 'PYTEST_ADDOPTS="-p no:cacheprovider"' in df and "RUFF_NO_CACHE=true" in df


def test_the_hooks_copy_leaves_out_generated_folders_too(tmp_path):
    from aura.developer import vault_tasks as vt
    from aura.developer import verify_hook

    assert set(verify_hook.GENERATED) == set(vt.GENERATED)  # the hook is copied alone into the container
    work = tmp_path / "work"
    (work / "tools" / "__pycache__").mkdir(parents=True)
    (work / "tools" / "__pycache__" / "curate.cpython-311.pyc").write_bytes(b"\0")
    (work / "tools" / "curate.py").write_text("x = 1\n")
    run = _hook(tmp_path, "test -f tools/curate.py && test ! -e tools/__pycache__", {"stop_hook_active": False})
    assert run.returncode == 0, run.stderr
    assert (work / "tools" / "__pycache__").is_dir()  # Neo's own folder is untouched


def test_the_check_never_sees_the_claude_token(tmp_path):
    """Finding 6 / R-h: the hook runs the check with a bare environment, as the server's run has."""
    import os

    token = "sk-ant-" + "oat01-" + "x" * 20
    env = {**os.environ, "CLAUDE_CODE_OAUTH_TOKEN": token}
    run = _hook(tmp_path, 'test -z "$CLAUDE_CODE_OAUTH_TOKEN" && test "$HOME" = /tmp', {"stop_hook_active": False},
                env=env)
    assert run.returncode == 0, run.stderr


def test_the_server_writes_the_check_folder_into_the_read_only_file(tmp_path):
    engine = ClaudeCodeWithCrew({}, verify={"ticket": "T-1", "check": "true"})
    engine.prepare(tmp_path)
    agreed = json.loads((tmp_path / ClaudeCodeWithCrew.MANAGED / "aura-check.json").read_text())
    assert agreed == {"ticket": "T-1", "check": "true", "cwd": "/work"}


# ── W6: the reviewer's Claude Code can only read ──────────────────────────────────────────────


def test_a_reviewer_can_only_read_and_can_neither_delegate_nor_run_hooks(tmp_path):
    from aura.developer.engines import ClaudeCodeReviewer

    engine = ClaudeCodeReviewer()
    argv = engine.command(0.0)
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    refused = argv[argv.index("--disallowedTools") + 1:argv.index("--strict-mcp-config")]
    assert allowed == ["Read", "Glob", "Grep"]  # a denied write: Edit and Write aren't allowed
    assert {"Edit", "Write", "NotebookEdit", "Bash", "Agent", "WebFetch", "WebSearch"} <= set(refused)
    assert "--agents" not in argv  # a delegated write: there is no one to delegate to
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"  # anything not allowed is refused
    assert argv[argv.index("--mcp-config") + 1] == '{"mcpServers": {}}'
    # Found in the live boundary check (2026-12-11, Claude Code 2.1.330): dontAsk and the allow list left
    # other built-in tools callable (ToolSearch, ListAgents, CronList, …). `--tools` names the only built-in
    # tools the client makes available at all.
    assert argv[argv.index("--tools") + 1:argv.index("--allowedTools")] == ["Read,Glob,Grep"]

    engine.prepare(tmp_path)
    settings = json.loads((tmp_path / "claude-managed" / "managed-settings.json").read_text())
    assert settings == {"allowManagedHooksOnly": True}  # no hooks, and none from /work
    assert (tmp_path / "claude-managed", "/etc/claude-code:ro") in engine.mounts(tmp_path)
    engine.finish(tmp_path)
    assert not (tmp_path / "claude-managed").exists()


def test_outside_review_neo_and_the_crew_keep_their_full_tools():
    from aura.developer.engines import ClaudeCodeWithCrew
    from aura.neo_agents import crew_agents

    agents = crew_agents()
    argv = ClaudeCodeWithCrew(agents).command(0.0)
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert {"Edit", "Write", "Bash", "Agent"} <= set(allowed)
    assert all("tools" not in agent for agent in agents.values())  # the crew inherit all of Neo's tools


def test_under_rootless_docker_the_developers_containers_run_as_their_root_and_differ_in_nothing_else(tmp_path):
    """Rootless Docker maps a container's root to the user the daemon runs as, and uid 1000 to a spare id
    that owns nothing: the image's own user can't write the workspace or read a private one (shown by
    hand on the PC, 2026-12-30). There the container runs as its root, with every capability dropped."""
    from aura.audit import AuditLog
    from aura.developer.container import NETWORK_ID, DevContainer
    from aura.developer.engines import Codex
    from aura.secrets import Secrets
    from aura.tools.sandbox import Sandbox

    def rest(argv: list[str], added: list[str]) -> list[str]:
        at = argv.index("--user")
        assert argv[at:at + len(added)] == added
        return [a for a in argv[:at] + argv[at + len(added):] if "uid=" not in a]

    usual, root = check_argv("docker", "aura-check-1", tmp_path, "true"), check_argv("docker", "aura-check-1", tmp_path, "true", rootless=True)
    assert "--user" not in usual and "/work:rw,exec,size=768m,uid=1000,gid=1000" in usual
    assert "/work:rw,exec,size=768m,uid=0,gid=0" in root
    assert rest(root, ["--user", "0:0"]) == [a for a in usual if "uid=" not in a]

    audit = AuditLog(tmp_path / "audit.jsonl")
    box = DevContainer(Sandbox("aura-sandbox:1", tmp_path / "vault", 30, audit), Secrets(), audit)
    network = "a" * 64
    assert NETWORK_ID.fullmatch(network)

    def run(**more) -> list[str]:
        return box.argv("docker", "aura-dev-x", Codex(), tmp_path, tmp_path, ["true"], proxy_ip="172.30.99.2", network=network, **more)

    usual, root = run(), run(rootless=True)
    assert "--user" not in usual and "/home/node:rw,size=512m,uid=1000,gid=1000" in usual
    assert "/home/node:rw,size=512m,uid=0,gid=0" in root
    # The image's user has this home; root's own is on the read-only disk.
    assert rest(root, ["--user", "0:0", "-e", "HOME=/home/node"]) == [a for a in usual if "uid=" not in a]
    assert "--cap-drop ALL --security-opt no-new-privileges" in " ".join(root)


@pytest.mark.live
def test_live_the_developers_containers_can_write_the_workspace_and_read_a_private_one(tmp_path):
    """With the real daemon, whichever kind it is: an engine's container writes /work, and the file is
    the server's own on the host; a check reads a workspace only the server's user may read. No
    account is used. Under rootless Docker both failed before the containers ran as their root."""
    import os
    import uuid

    from test_governor import _docker_up

    from aura.audit import AuditLog
    from aura.developer.container import DevContainer
    from aura.developer.engines import Codex
    from aura.secrets import Secrets
    from aura.tools.sandbox import Sandbox, rootless

    if not _docker_up():
        pytest.skip("Docker isn't running")
    audit = AuditLog(tmp_path / "audit.jsonl")
    box = DevContainer(Sandbox("aura-sandbox:1", tmp_path / "vault", 30, audit), Secrets(), audit)
    docker = box.ensure(lambda s: None)
    work = tmp_path / "work"
    work.mkdir(mode=0o700)
    (work / "a.txt").write_text("kept\n", encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], **{k: v for k, v in os.environ.items() if k.startswith("DOCKER_")}}
    engine = Codex()
    proxy = box._start_proxy(docker, engine.hosts)
    try:
        argv = box.argv(docker, f"aura-dev-probe-{uuid.uuid4().hex[:6]}", engine, work, tmp_path,
                        ["sh", "-c", "echo made > /work/b.txt && touch $HOME/c && grep Cap /proc/self/status"],
                        proxy_ip=proxy.ip, network=proxy.network, rootless=rootless(docker, env))
        ran = subprocess.run(argv, capture_output=True, text=True, timeout=180, env=env, check=False)
    finally:
        box._stop_proxy(docker, proxy)
    assert ran.returncode == 0, ran.stderr
    assert (work / "b.txt").read_text(encoding="utf-8") == "made\n" and (work / "b.txt").stat().st_uid == os.getuid()
    caps = dict(line.split(":\t") for line in ran.stdout.splitlines())
    assert set(caps.values()) == {"0000000000000000"}, caps  # whoever it runs as, it holds no capability
    check = subprocess.run(check_argv(docker, f"aura-check-{uuid.uuid4().hex[:8]}", work, "cat a.txt && echo more > new.txt",
                                      rootless=rootless(docker, env)), capture_output=True, text=True, timeout=180, env=env, check=False)
    assert check.returncode == 0 and "kept" in check.stdout, check.stdout + check.stderr
    assert not (work / "new.txt").exists()  # a check writes its own copy, never the workspace


def test_the_developers_containers_ask_the_daemon_with_the_environment_they_are_started_with(tmp_path, monkeypatch):
    """A question asked with the server's whole environment and a container started with PATH and HOME
    alone could reach two daemons (DOCKER_HOST set, the CLI's context another): the rootless one says
    yes and the one run by root gets `--user 0:0` (code review, 2026-12-30)."""
    import inspect

    asked, started = [], []
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/user/1000/docker.sock")
    monkeypatch.setattr(dc, "rootless", lambda docker, env=None: asked.append(env) or False)

    def start(argv, **given):
        started.append(given.get("env"))
        raise OSError("no docker here")

    monkeypatch.setattr(dc.subprocess, "Popen", start)
    monkeypatch.setattr(dc.subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0, "", ""))  # the tidying up
    with pytest.raises(OSError, match="no docker here"):
        dc.run_report("docker", tmp_path, "true", 5)
    assert asked == [dc.docker_env()] and started[0] == dc.docker_env() and set(dc.docker_env()) == {"PATH", "HOME"}
    # Every place the Developer asks, it asks that way.
    source = inspect.getsource(dc)
    assert source.count("rootless(docker, docker_env())") == 4 and "rootless(docker)" not in source
