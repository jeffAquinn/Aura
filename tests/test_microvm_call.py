"""S2, a sandbox per call (docker-sandboxes-s2.md revision 19), offline: a fake `sbx`, a fake
`hdiutil` and a fake clock. Every test name holds "sandbox", so `-k sandbox` selects them all."""

from __future__ import annotations

import fcntl
import inspect
import json
import math
import os
import plistlib
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aura.developer import microvm
from aura.developer import microvm_call as mc

SBX, HDI = "/fake/sbx", "/fake/hdiutil"
S1, S2 = "h-0000000a", "h-0000000b"
OFFLINE = {"rules": [{"resource_type": kind, "decision": decision, "resources": list(res), "status": "active",
                      "scope": "global"} for kind, decision, res in sorted(microvm.OFFLINE_RULES)]}
def window_rule(name, host, rule_id):
    """One rule of a pull window, as `sbx policy ls --json` printed it (S5, M1)."""
    return {"id": rule_id, "name": rule_id, "scope": f"sandbox:{name}", "applies_to": f"sandbox:{name}",
            "resource_type": "network", "decision": "allow", "resources": [host], "origin": "scoped",
            "status": "active", "sandbox_id": name, "actions": ["net:connect:tcp"]}


NO_SECRETS = {"secrets": [], "custom_secrets": [], "shadowed_services": [], "env_only_count": 0}


class FakeClock:
    def __init__(self):
        self.t = 1_800_000_000.0
        self.ns = None  # when set, the exact reading now_ns gives
        self.slept = []

    def now(self):
        return self.t

    def now_ns(self):
        return self.ns if self.ns is not None else round(self.t * 1_000_000_000)

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


class Audit:
    def __init__(self):
        self.rows = []

    def record(self, event, **fields):
        self.rows.append((event, fields))

    def events(self):
        return [event for event, _ in self.rows]

    def all(self):
        return list(self.rows)

    def fields(self, event):
        """The fields of the last record of `event`."""
        return [fields for name, fields in self.rows if name == event][-1]


class World:
    """sbx and hdiutil as one fake machine. `hooks[verb]` may change a reply; `log` keeps every argv."""

    def __init__(self, clock):
        self.clock, self.log = clock, []
        self.signed_in, self.secrets, self.extra_rule, self.preset = True, dict(NO_SECRETS), None, False
        self.rows: dict[str, dict] = {}  # name -> row
        self.attached: dict[str, str] = {}  # image path -> device
        self.next_disk = 4
        self.hooks: dict[str, object] = {}
        self.listing_broken = 0  # this many next listings are unreadable
        self.ids = 0
        # S5 (M1 to M5): rules scoped to a sandbox show in its read and in the namespace's; they go with the
        # sandbox; the policy log is kept per name and outlives it; each new sandbox starts with no image.
        self.window: dict[str, dict[str, str]] = {}  # name -> {host: rule id}
        self.logs: dict[str, dict[tuple[str, str], int]] = {}  # name -> {(allowed|blocked, host): count}
        self.images: dict[str, set[str]] = {}  # name -> references pulled into the sandbox of that name
        self.window_survives_rm = False
        self.rule_ids = 0

    # ── replies ──
    def __call__(self, argv, *, env, timeout, stdin=None, stop=None):
        self.log.append(list(argv))
        if argv[0] == HDI:
            return self.hdiutil(argv[1:])
        assert argv[0] == SBX and env["HOME"].endswith("sbx-home") and "PATH" in env
        args = [a for a in argv[1:] if a != "--no-input"]
        verb = " ".join(args[:2]) if args[0] in ("policy", "secret", "daemon") else args[0]
        if hook := self.hooks.get(verb):
            reply = hook(args, stdin, stop)
            if reply is not None:
                return reply
        if not self.signed_in and verb != "secret ls":  # measured 2026-12-11: `secret ls` answers signed out too
            return mc.Ran(1, "", "error: not signed in to Docker\n   try: sbx login\n")
        return getattr(self, "do_" + verb.replace(" ", "_"))(args, stdin, stop)

    def do_secret_ls(self, args, stdin, stop):
        return mc.Ran(0, json.dumps(self.secrets), "")

    def do_policy_init(self, args, stdin, stop):
        self.preset = True
        return mc.Ran(0, "", "")

    def do_policy_ls(self, args, stdin, stop):
        if not self.preset:
            return mc.Ran(1, "", "global network policy has not been initialized")
        rules = json.loads(json.dumps(OFFLINE))
        if self.extra_rule:
            rules["rules"].append(self.extra_rule)
        asked = args[2] if len(args) > 2 and not args[2].startswith("--") else None
        for name, hosts in self.window.items():
            if asked is None or asked == name:
                rules["rules"].extend(window_rule(name, host, rule_id) for host, rule_id in hosts.items())
        return mc.Ran(0, json.dumps(rules), "")

    def do_policy_allow(self, args, stdin, stop):
        name, hosts = args[args.index("--sandbox") + 1], args[-1].split(",")
        for host in hosts:
            self.rule_ids += 1
            self.window.setdefault(name, {})[host] = f"{self.rule_ids:08x}-0000-4000-8000-000000000000"
        return mc.Ran(0, "".join(f"Added rule {i} to policy local\n" for i in self.window[name].values()), "")

    def do_policy_rm(self, args, stdin, stop):
        if "--force" not in args:  # M2: --no-input refuses the confirmation and the rule stays
            return mc.Ran(1, "", "error: prompts are disabled by --no-input; pass --force to skip the confirmation")
        name, rule_id = args[args.index("--sandbox") + 1], args[args.index("--id") + 1]
        hosts = self.window.get(name, {})
        for host in [h for h, i in hosts.items() if i == rule_id]:
            del hosts[host]
        if not hosts:
            self.window.pop(name, None)
        return mc.Ran(0, f"Removed rule from policy local: id={rule_id}\n", "")

    def do_policy_log(self, args, stdin, stop):
        name = args[2]
        log: dict[str, list] = {"allowed": [], "blocked": []}
        for (kind, host), count in self.logs.get(name, {}).items():
            log[kind].append({"sandbox_id": name, "host": host, "proxy_type": "forward", "count": count})
        return mc.Ran(0, json.dumps(log), "")

    def do_ls(self, args, stdin, stop):
        if self.listing_broken:
            self.listing_broken -= 1
            return mc.Ran(0, "not json", "")
        return mc.Ran(0, json.dumps(list(self.rows.values())), "")

    def do_create(self, args, stdin, stop):
        name = args[args.index("--name") + 1]
        self.ids += 1
        self.rows[name] = {"name": name, "id": f"id-{self.ids}", "status": "running",
                           "created_at": self.clock.t + 0.5}
        return mc.Ran(0, "", "")

    def do_exec(self, args, stdin, stop):
        if args[-4:-2] == ["docker", "tag"]:  # the server's own tag: local to the sandbox's Docker
            name = args[args.index("--") - 1]
            if hook := self.hooks.get("tag"):
                reply = hook(args, stdin, stop)
                if reply is not None:
                    return reply
            if args[-2] not in self.images.get(name, set()):
                return mc.Ran(1, "", "Error response from daemon: No such image")
            self.images[name].add(args[-1])
            return mc.Ran(0, "", "")
        if args[-3:-1] == ["docker", "pull"]:  # the server's own pull, on the elevated profile
            name = args[args.index("--") - 1]
            if hook := self.hooks.get("pull"):
                reply = hook(args, stdin, stop)
                if reply is not None:
                    return reply
            open_hosts = self.window.get(name, {})
            log = self.logs.setdefault(name, {})
            for host in microvm.PULL_HOSTS:
                kind = "allowed" if host in open_hosts else "blocked"
                log[(kind, host + ":443")] = log.get((kind, host + ":443"), 0) + 1
            if set(open_hosts) != set(microvm.PULL_HOSTS):
                return mc.Ran(1, "", "Error response from daemon: 403 Forbidden")
            self.images.setdefault(name, set()).add(args[-1])
            return mc.Ran(0, f"Digest: {args[-1].split('@')[1]}\n", "")
        if "sudo" in args and "-i" not in args:
            return mc.Ran(0, "", "")  # setup
        mark = stdin.strip()
        command = args[-1]
        if command == microvm.SUDO_PROBE:
            return mc.Ran(0, "aura-sudo:1:sudo: a password is required\n", f"{mark}:started\n{mark}:exit:0\n")
        if stop is not None and stop.is_set():
            return mc.Ran(None, "", f"{mark}:started\n", cancelled=True)
        return mc.Ran(0, f"ran {command}\n", f"{mark}:started\n{mark}:exit:0\n")

    def do_rm(self, args, stdin, stop):
        self.rows.pop(args[-1], None)
        self.images.pop(args[-1], None)
        if not self.window_survives_rm:
            self.window.pop(args[-1], None)  # measured: the scoped rules go with the sandbox
        return mc.Ran(0, "", "")

    def do_stop(self, args, stdin, stop):
        if args[-1] in self.rows:
            self.rows[args[-1]]["status"] = "stopped"
        return mc.Ran(0, "", "")

    def do_daemon_restart(self, args, stdin, stop):
        return mc.Ran(0, "", "")

    def hdiutil(self, args):
        if hook := self.hooks.get("hdiutil " + args[0]):
            reply = hook(args, None, None)
            if reply is not None:
                return reply
        if args[0] == "create":
            Path(args[-1]).write_bytes(b"image")
            return mc.Ran(0, "", "")
        if args[0] == "attach":
            device = f"/dev/disk{self.next_disk}"
            self.next_disk += 1
            self.attached[args[-1]] = device
            entities = [{"dev-entry": device}, {"dev-entry": device + "s1", "mount-point": args[args.index("-mountpoint") + 1]}]
            return mc.Ran(0, plistlib.dumps({"system-entities": entities}).decode(), "")
        if args[0] == "info":
            images = [{"image-path": path, "system-entities": [{"dev-entry": dev}]} for path, dev in self.attached.items()]
            return mc.Ran(0, plistlib.dumps({"images": images}).decode(), "")
        if args[0] == "detach":
            self.attached = {p: d for p, d in self.attached.items() if d != args[-1]}
            return mc.Ran(0, "", "")
        raise AssertionError(args)

    def verbs(self):
        return [" ".join([a for a in argv[1:] if a != "--no-input"][:2]) for argv in self.log]

    def count(self, verb):
        return sum(1 for argv in self.log if argv[0] == SBX and verb in argv)


@pytest.fixture
def env(tmp_path):
    clock = FakeClock()
    world = World(clock)
    audit = Audit()
    calls = mc.SandboxCalls(tmp_path / "data", sbx=SBX, audit=audit, runner=world, clock=clock, hdiutil=HDI,
                            lock_wait=0.2)
    work = tmp_path / "work"
    work.mkdir()
    return calls, world, audit, work


def _journal(calls, session=S1):
    path = calls.sessions / session / mc.JOURNAL
    return json.loads(path.read_text()) if path.exists() else None


def _clean(calls, world, session=S1):
    """Nothing left: no sandbox, no attached image, no image file, no mount folder, no journal."""
    return (not world.rows and not world.attached and _journal(calls, session) is None
            and not (calls.scratch_root / f"{session}.dmg").exists() and not (calls.scratch_root / session).exists())


# ── a whole call ──────────────────────────────────────────────────────────────────────────────────


def test_a_sandbox_call_runs_one_command_and_leaves_nothing(env):
    calls, world, audit, work = env
    result = calls.call(S1, work, "pytest -q")
    assert result.outcome.ran and result.outcome.stdout == "ran pytest -q\n" and result.cleanup == "removed"
    assert _clean(calls, world)
    assert (calls.home.stat().st_mode & 0o777) == 0o700 and world.preset
    order = [e for e in audit.events() if e.startswith("microvm_")]
    assert order == ["microvm_preset_initialised", "microvm_created", "microvm_run", "microvm_removed", "microvm_cleaned"]
    # nothing of the agent's ran before the probe, and the run is the last exec
    execs = [argv for argv in world.log if argv[0] == SBX and "exec" in argv]
    assert len(execs) == 3 and execs[-1][-1] == "pytest -q" and execs[1][-1] == microvm.SUDO_PROBE


def test_a_sandbox_call_records_its_outcome(env, tmp_path):
    calls, _world, _audit, work = env
    seen = []
    calls.outcomes = type("O", (), {"record": lambda self, *a, **k: seen.append((a, k)) or True})()
    calls.call(S1, work, "true")
    # T4i-2: the line is the session's, for the lineage records
    assert seen == [(("microvm-run", "aura-" + S1, "completed, exit 0; cleanup: removed"), {"holder": "neo:" + S1})]


# ── preflight: nothing is made ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("breaks, words", [
    (lambda w: setattr(w, "signed_in", False), "no keychain to read your Docker sign-in from"),
    (lambda w: w.secrets.update(secrets=["github"]), "stored secret"),
    (lambda w: setattr(w, "extra_rule", {"resource_type": "network", "decision": "allow", "resources": ["x.com"],
                                         "status": "active", "scope": "global"}), "beyond the three"),
    (lambda w: w.hooks.update({"policy ls": lambda *a: mc.Ran(0, "{", "")}), "couldn't be read"),
    (lambda w: w.hooks.update({"secret ls": lambda *a: mc.Ran(0, "[]", "")}), "couldn't be listed"),
])
def test_a_sandbox_preflight_refusal_makes_nothing(env, breaks, words):
    calls, world, _audit, work = env
    breaks(world)
    result = calls.call(S1, work, "true")
    assert result.outcome is None and words in result.message and result.cleanup == "nothing was made"
    assert not world.attached and not any(argv[0] == HDI for argv in world.log) and world.count("create") == 0
    assert _journal(calls) is None


def test_a_signed_out_home_is_told_the_step_that_is_missing(env):
    """Measured at the live gate (2026-12-11): sbx keeps the Docker sign-in in the macOS Keychain, which
    macOS finds through HOME, and it is the policy read that says "not signed in", never `secret ls`.
    A home with no keychain link needs the link; a home that has one needs a plain `sbx login`."""
    calls, world, _audit, work = env
    world.signed_in = False
    result = calls.call(S1, work, "true")
    home, link = calls.home, calls.home / mc.KEYCHAIN_LINK
    assert result.outcome is None and result.cleanup == "nothing was made"
    for verb in ("list-keychains", "default-keychain"):  # pasted as it stands: quoted, and no home path in it
        assert (f'HOME={mc._pasted(home)} security {verb} -d user -s "$HOME"/Library/Keychains/login.keychain-db'
                in result.message)
    assert "sbx login" not in result.message  # it would fail there: Keychain error -60008
    assert str(Path.home()) not in result.message.replace(str(home), "")

    # Half a link (the first command alone writes the file) is still no link.
    link.parent.mkdir(parents=True)
    link.write_bytes(plistlib.dumps({"DLDBSearchList": [{"DbName": "~/Library/Keychains/login.keychain"}]}))
    assert "security default-keychain" in calls.call(S1, work, "true").message

    link.write_bytes(plistlib.dumps({key: [{"DbName": "~/Library/Keychains/login.keychain"}]
                                     for key in ("DLDBSearchList", "DefaultKeychain")}))
    result = calls.call(S1, work, "true")
    assert result.message == "Docker Sandboxes isn't signed in. Run once in Terminal: sbx login"
    assert result.cleanup == "nothing was made" and world.count("create") == 0 and _journal(calls) is None

    world.signed_in = True
    assert calls.call(S1, work, "true").outcome.ran  # signed in: the link changes nothing else


@pytest.mark.parametrize("folder", ["Library/Application Support/Aura/sbx-home", "a $(touch pwned) `id` $X 'q' \"d\" dir/sbx-home"],
                         ids=["a space", "shell metacharacters"])
@pytest.mark.parametrize("under_home", [True, False], ids=["under the home", "elsewhere"])
def test_a_command_for_the_user_to_paste_gives_the_shell_the_exact_path(tmp_path, monkeypatch, folder, under_home):
    """Aura's condition on 51608b4: the path is quoted literally, so a `$`, a backtick or a quote in a
    configured data folder is never read by the shell, and "$HOME" still expands. Checked with a real
    shell, in both forms the text is pasted in: an argument, and the command's own HOME."""
    import subprocess

    home = tmp_path / "the user's home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    path = (home if under_home else tmp_path / "other disk") / folder
    pasted = mc._pasted(path)
    assert pasted.startswith('"$HOME"/') is under_home and (str(home) not in pasted or not under_home)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "X": "expanded"}
    as_argument = subprocess.run(["/bin/sh", "-c", f"printf %s {pasted}"], env=env, cwd=tmp_path, capture_output=True,
                                 text=True, check=True)
    as_home = subprocess.run(["/bin/sh", "-c", f"HOME={pasted} /usr/bin/printenv HOME"], env=env, cwd=tmp_path,
                             capture_output=True, text=True, check=True)
    assert as_argument.stdout == str(path) and as_home.stdout == str(path) + "\n"
    assert not (tmp_path / "pwned").exists() and not (home / "pwned").exists()


def test_a_home_signed_out_after_its_preset_was_set_is_told_the_same(env):
    """Aura's review: with the preset already set, it is the policy read, not `policy init`, that says it."""
    calls, world, _audit, work = env
    assert calls.call(S1, work, "true").outcome.ran  # the first call sets the preset
    assert (calls.home / mc.PRESET_DONE).exists()
    world.signed_in = False
    result = calls.call(S1, work, "true")
    assert "no keychain to read your Docker sign-in from" in result.message and result.cleanup == "nothing was made"
    assert world.count("init") == 1 and world.count("create") == 1  # nothing more was asked of sbx's daemon


def test_the_removal_hint_is_a_command_that_survives_a_space_in_the_path(env):
    calls, _world, _audit, _work = env
    hint = calls._rm_hint("aura-" + S1, "id-1")
    home = mc._pasted(calls.home)
    assert f"`HOME={home} sbx ls`" in hint and f"HOME={home} sbx rm --force aura-{S1}" in hint


# ── create and ownership ──────────────────────────────────────────────────────────────────────────


def test_a_sandbox_name_already_listed_is_never_adopted(env):
    calls, world, _audit, work = env
    world.rows["aura-" + S1] = {"name": "aura-" + S1, "id": "someone-else", "status": "running", "created_at": 1}
    result = calls.call(S1, work, "true")
    assert result.outcome is None and "already exists" in result.message and result.cleanup == "removed"
    assert world.rows["aura-" + S1]["id"] == "someone-else"  # untouched
    assert world.count("create") == 0 and world.count("rm") == 0 and world.count("daemon") == 0
    assert not world.attached and _journal(calls) is None  # the scratch it made is gone


@pytest.mark.parametrize("create", [
    lambda w: (lambda a, s, t: (w.do_create(a, s, t), mc.Ran(1, "", "boom"))[1]),  # fails, leaves a row
    lambda w: (lambda a, s, t: mc.Ran(1, "", "boom")),  # fails, no row
    lambda w: (lambda a, s, t: mc.Ran(None, "", "", timed_out=True)),  # killed
    lambda w: (lambda a, s, t: mc.Ran(0, "", "")),  # exit 0, no row
    lambda w: (lambda a, s, t: (w.do_create(a, s, t), w.rows["aura-" + S1].update(created_at=1.0), mc.Ran(0, "", ""))[2]),
    lambda w: (lambda a, s, t: (w.do_create(a, s, t), setattr(w, "listing_broken", 1), mc.Ran(0, "", ""))[2]),
])
def test_a_sandbox_create_without_a_recorded_id_takes_the_unresolved_path(env, create):
    """Every create that ends without a recorded id: restart Aura's daemon before absence counts."""
    calls, world, audit, work = env
    world.hooks["create"] = create(world)
    result = calls.call(S1, work, "true")
    assert result.outcome is None and world.count("exec") == 0
    assert "microvm_created" not in audit.events() and world.count("rm") == 0  # never the id path
    assert world.count("daemon") == 1
    if world.rows:  # a row of the name after a failed create: not adopted, not removed, reported
        assert "kept" in result.cleanup and _journal(calls)["state"] == "uncertain" and _journal(calls).get("id") is None
        assert world.attached  # its scratch stays with it
    else:
        assert result.cleanup == "removed" and _clean(calls, world)


def test_a_sandbox_listing_with_two_rows_or_another_id_is_not_ours(env):
    calls, world, _audit, work = env
    name = "aura-" + S1

    def swap(args, stdin, stop):  # between the two checks of step 5 the id changes
        if world.rows.get(name, {}).get("id") == "id-1" and world.count("exec") == 2:
            world.rows[name]["id"] = "id-other"
    world.hooks["ls"] = swap
    result = calls.call(S1, work, "true")
    assert result.outcome is None and world.count("exec") == 2  # setup and probe only, no command
    assert "kept" in result.cleanup and _journal(calls)["state"] == "uncertain"
    assert world.rows[name]["id"] == "id-other" and world.count("rm") == 0 and world.count("stop") == 0


# ── ready ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("probe", [
    mc.Ran(0, "aura-sudo:0:\n", "{m}:started\n{m}:exit:0\n"),  # sudo still works
    mc.Ran(1, "", "sbx: no such sandbox"),  # never launched
    mc.Ran(0, "aura-sudo:127:sh: sudo: not found\n", "{m}:started\n{m}:exit:0\n"),  # sudo can't be invoked
])
def test_a_sandbox_that_fails_its_probe_is_removed_and_runs_nothing(env, probe):
    calls, world, _audit, work = env

    def exec_(args, stdin, stop):
        if args[-1] == microvm.SUDO_PROBE:
            mark = stdin.strip()
            return mc.Ran(probe.code, probe.stdout, probe.stderr.replace("{m}", mark))
        return None
    world.hooks["exec"] = exec_
    result = calls.call(S1, work, "true")
    assert result.outcome is None and "sudo" in result.message and result.cleanup == "removed"
    assert world.count("exec") == 2 and _clean(calls, world)


def test_a_sandbox_whose_setup_fails_is_removed(env):
    calls, world, _audit, work = env
    world.hooks["exec"] = lambda a, s, t: mc.Ran(1, "", "no") if "-i" not in a else None
    result = calls.call(S1, work, "true")
    assert result.outcome is None and "setup" in result.message and _clean(calls, world)


# ── run ───────────────────────────────────────────────────────────────────────────────────────────


def test_a_sandbox_rule_appearing_during_the_run_withholds_the_result(env):
    calls, world, audit, work = env

    def exec_(args, stdin, stop):
        if args[-1] == "curl x.com":
            world.extra_rule = {"resource_type": "network", "decision": "allow", "resources": ["x.com"],
                                "status": "active", "scope": "aura-" + S1}
    world.hooks["exec"] = exec_
    result = calls.call(S1, work, "curl x.com")
    assert result.outcome is None and "void" in result.message and "microvm_run_void" in audit.events()
    assert result.cleanup == "removed" and _clean(calls, world)


@pytest.mark.parametrize("read", [mc.Ran(1, "", "daemon gone"), mc.Ran(None, "", "", timed_out=True), mc.Ran(0, "??", "")])
def test_a_sandbox_policy_read_after_the_run_that_fails_withholds_the_result(env, read):
    calls, world, audit, work = env
    ran = []
    world.hooks["exec"] = lambda a, s, t: ran.append(a[-1]) and None
    world.hooks["policy ls"] = lambda a, s, t: read if ran and ran[-1] == "true" else None
    result = calls.call(S1, work, "true")
    assert result.outcome is None and "withheld" in result.message
    assert "microvm_run_void" in audit.events() and "microvm_run" not in audit.events()


@pytest.mark.parametrize("ran, kind", [
    (lambda m: mc.Ran(143, "", f"{m}:started\n"), "interrupted"),
    (lambda m: mc.Ran(None, "", f"{m}:started\n", timed_out=True), "timed_out"),
])
def test_a_sandbox_run_that_never_ends_cleanly_is_not_completed(env, ran, kind):
    calls, world, _audit, work = env
    world.hooks["exec"] = lambda a, s, t: ran(s.strip()) if a[-1] == "long" else None
    result = calls.call(S1, work, "long")
    assert result.outcome.kind == kind and result.outcome.exit_code is None and _clean(calls, world)


def test_a_sandbox_stop_during_the_run_cancels_it_and_cleans_up(env):
    calls, world, _audit, work = env
    stop = threading.Event()
    world.hooks["exec"] = lambda a, s, t: stop.set() if a[-1] == "sleep 100" else None
    result = calls.call(S1, work, "sleep 100", stop=stop)
    assert result.outcome.kind == "cancelled" and result.cleanup == "removed" and _clean(calls, world)


def test_a_second_sandbox_call_waits_and_is_refused_after_the_limit(env):
    calls, world, _audit, work = env
    told = []
    calls.notify = told.append
    inside, release = threading.Event(), threading.Event()

    def slow(args, stdin, stop):
        if args[-1] == "slow":
            inside.set()
            release.wait(5)
    world.hooks["exec"] = slow
    first = []
    thread = threading.Thread(target=lambda: first.append(calls.call(S1, work, "slow")))
    thread.start()
    assert inside.wait(5)
    second = calls.call(S2, work, "true")  # waits lock_wait (0.2 s), then refused
    release.set()
    thread.join(5)
    assert second.outcome is None and "refused" in second.message and told
    assert first[0].outcome.ran and _clean(calls, world) and _journal(calls, S2) is None
    assert world.count("create") == 1


# ── cleanup that is retained ──────────────────────────────────────────────────────────────────────


def _removal_never_lands(world):
    world.hooks["rm"] = lambda a, s, t: mc.Ran(0, "", "")


@pytest.mark.parametrize("stop_effect, report", [
    ("stopped", "stopped but not removed"),
    ("running", "still listed as running"),
])
def test_a_sandbox_whose_removal_is_unconfirmed_is_stopped_and_kept(env, stop_effect, report):
    calls, world, audit, work = env
    _removal_never_lands(world)
    world.hooks["stop"] = lambda a, s, t: (world.rows["aura-" + S1].update(status=stop_effect), mc.Ran(0, "", ""))[1]
    result = calls.call(S1, work, "true")
    assert result.outcome.ran and report in result.cleanup and "removed" not in result.cleanup.replace("not removed", "")
    assert _journal(calls)["state"] == "removing" and world.attached  # journal and scratch kept
    assert "microvm_removal_unconfirmed" in audit.events()
    refused = calls.call(S2, work, "true")  # the namespace is closed, A named
    assert refused.outcome is None and S1 in refused.message and world.count("create") == 1


@pytest.mark.parametrize("trouble", ["another id", "two rows", "unreadable"])
def test_a_sandbox_fallback_stop_needs_the_recorded_id(env, trouble):
    calls, world, _audit, work = env
    name = "aura-" + S1
    removed = []

    def rm(args, stdin, stop):
        removed.append(1)
        return mc.Ran(0, "", "")

    def ls(args, stdin, stop):
        if not removed:
            return None
        if trouble == "another id":
            world.rows[name]["id"] = "id-x"
        elif trouble == "two rows":
            return mc.Ran(0, json.dumps([world.rows[name], world.rows[name]]), "")
        else:
            return mc.Ran(0, "nope", "")
        return None
    world.hooks.update(rm=rm, ls=ls)
    result = calls.call(S1, work, "true")
    assert "unknown" in result.cleanup and world.count("stop") == 0
    assert _journal(calls) is not None and world.attached


def test_a_sandbox_fallback_stop_never_says_removed_from_one_listing(env):
    calls, world, _audit, work = env
    _removal_never_lands(world)
    world.hooks["stop"] = lambda a, s, t: (world.rows.pop("aura-" + S1), mc.Ran(0, "", ""))[1]
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and "unknown" in result.cleanup and _journal(calls) is not None


# ── an unresolved create ──────────────────────────────────────────────────────────────────────────


def test_a_sandbox_unresolved_create_restarts_the_daemon_before_anything_is_cleaned(env):
    calls, world, _audit, work = env
    world.hooks["create"] = lambda a, s, t: mc.Ran(None, "", "", timed_out=True)
    calls.call(S1, work, "true")
    sbx = [v for v in world.verbs() if not v.startswith(("create", "attach", "info", "detach"))]
    restart = sbx.index("daemon restart")
    assert sbx[restart + 1:restart + 3] == ["ls --json", "ls --json"]  # listed only after the restart, twice
    assert world.count("rm") == 0 and _clean(calls, world)


@pytest.mark.parametrize("failure", ["restart", "listing", "row appears"])
def test_a_sandbox_unresolved_create_is_retained_when_it_cant_be_proven(env, failure):
    calls, world, _audit, work = env
    name = "aura-" + S1
    world.hooks["create"] = lambda a, s, t: mc.Ran(1, "", "boom")
    if failure == "restart":
        world.hooks["daemon restart"] = lambda a, s, t: mc.Ran(1, "", "no")
    elif failure == "listing":
        world.hooks["daemon restart"] = lambda a, s, t: (setattr(world, "listing_broken", 1), mc.Ran(0, "", ""))[1]
    else:
        world.hooks["daemon restart"] = lambda a, s, t: (world.rows.update(
            {name: {"name": name, "id": "late", "status": "running", "created_at": 1}}), mc.Ran(0, "", ""))[1]
    result = calls.call(S1, work, "true")
    journal = _journal(calls)
    assert result.cleanup.startswith("kept") and world.attached and journal.get("id") is None
    assert journal["state"] == ("uncertain" if failure == "row appears" else "creating")
    assert world.count("rm") == 0 and world.count("stop") == 0
    assert calls.call(S2, work, "true").outcome is None and world.count("create") == 1  # closed for B


def test_a_sandbox_retained_create_needs_a_restart_even_after_the_user_removed_it(env):
    """Round 19: absence counts only after a successful daemon restart, also after a server restart
    and after the user removed the sandbox by hand."""
    calls, world, _audit, work = env
    name = "aura-" + S1
    world.hooks["create"] = lambda a, s, t: mc.Ran(1, "", "boom")
    world.hooks["daemon restart"] = lambda a, s, t: (world.rows.update(
        {name: {"name": name, "id": "late", "status": "running", "created_at": 1}}), mc.Ran(0, "", ""))[1]
    calls.call(S1, work, "true")
    assert _journal(calls)["state"] == "uncertain"
    assert set(calls.recover()) == {S1} and _journal(calls)["state"] == "uncertain"  # nothing automatic
    world.rows.clear()  # the user removed it
    world.hooks["daemon restart"] = lambda a, s, t: mc.Ran(1, "", "no")
    assert calls.check_again(S1).startswith("kept") and _journal(calls) is not None  # no restart, no absence
    del world.hooks["daemon restart"]
    restarts = world.count("daemon")
    assert calls.check_again(S1) == "removed" and world.count("daemon") == restarts + 1 and _clean(calls, world)
    del world.hooks["create"]
    assert calls.call(S2, work, "true").outcome.ran  # B admitted only now


def test_a_sandbox_journal_keeps_creating_when_the_listing_fails_validation_and_the_server_dies(env):
    """Evidence kept: create exits 0, the listing fails validation, the server dies as cleanup begins."""
    calls, world, audit, work = env
    world.hooks["create"] = lambda a, s, t: (world.do_create(a, s, t), setattr(world, "listing_broken", 1), mc.Ran(0, "", ""))[2]
    world.hooks["daemon restart"] = lambda a, s, t: (_ for _ in ()).throw(SystemExit("server died"))
    with pytest.raises(SystemExit):
        calls.call(S1, work, "true")
    journal = _journal(calls)
    assert journal["state"] == "creating" and "id" not in journal
    del world.hooks["daemon restart"]
    world.rows.clear()  # the restart ended the pending create
    fresh = mc.SandboxCalls(calls.data_dir, sbx=SBX, audit=audit, runner=world, clock=world.clock, hdiutil=HDI)
    assert fresh.recover() == {S1: "removed"} and _clean(fresh, world)


# ── across sessions and admission ─────────────────────────────────────────────────────────────────


def test_a_sandbox_session_b_issues_no_create_while_a_journal_survives(env):
    calls, world, audit, work = env
    world.hooks["create"] = lambda a, s, t: mc.Ran(1, "", "boom")
    world.hooks["daemon restart"] = lambda a, s, t: mc.Ran(1, "", "no")
    calls.call(S1, work, "true")
    creates = world.count("create")
    for attempt in (lambda: calls.call(S2, work, "true"),
                    lambda: mc.SandboxCalls(calls.data_dir, sbx=SBX, audit=audit, runner=world, clock=world.clock,
                                            hdiutil=HDI).call(S2, work, "true")):  # also after a server restart
        refused = attempt()
        assert refused.outcome is None and S1 in refused.message
    calls.check_again(S1)  # fails again: the restart still fails
    assert calls.call(S2, work, "true").outcome is None and world.count("create") == creates


def test_a_sandbox_recovery_holds_the_namespace_before_any_call(env):
    calls, world, audit, work = env
    world.hooks["create"] = lambda a, s, t: mc.Ran(1, "", "boom")
    world.hooks["daemon restart"] = lambda a, s, t: mc.Ran(1, "", "no")
    calls.call(S1, work, "true")
    del world.hooks["create"], world.hooks["daemon restart"]
    order = []
    world.hooks["daemon restart"] = lambda a, s, t: order.append("restart") and None
    world.hooks["create"] = lambda a, s, t: order.append("create") and None
    fresh = mc.SandboxCalls(calls.data_dir, sbx=SBX, audit=audit, runner=world, clock=world.clock, hdiutil=HDI)
    thread = threading.Thread(target=fresh.recover)
    with fresh._lock:  # a call arriving during recovery waits for it
        thread.start()
    thread.join(5)
    assert fresh.call(S2, work, "true").outcome.ran and order == ["restart", "create"]


def test_a_sandbox_check_again_with_the_sandbox_still_listed_stays_closed(env):
    calls, world, _audit, work = env
    name = "aura-" + S1
    world.hooks["ls"] = lambda a, s, t: (world.rows[name].update(id="id-other") if world.count("exec") >= 3 else None)
    calls.call(S1, work, "true")
    assert _journal(calls)["state"] == "uncertain"
    del world.hooks["ls"]
    assert calls.check_again(S1).startswith("kept") and world.count("rm") == 0
    world.rows.clear()  # the user removed it
    assert calls.check_again(S1) == "removed" and _clean(calls, world)
    assert calls.call(S2, work, "true").outcome.ran


# ── cleanup's own steps ───────────────────────────────────────────────────────────────────────────


def test_a_sandbox_cleanup_run_twice_does_nothing_the_second_time(env):
    calls, world, _audit, work = env
    calls.call(S1, work, "true")
    before = len(world.log)
    assert calls.cleanup(S1) == "nothing was made" and len(world.log) == before


def test_a_sandbox_failed_detach_or_delete_keeps_the_journal_and_blocks_admission(env, monkeypatch):
    calls, world, _audit, work = env
    world.hooks["hdiutil detach"] = lambda a, s, t: mc.Ran(1, "", "busy")
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and not world.rows and _journal(calls) is not None
    assert calls.call(S2, work, "true").outcome is None
    del world.hooks["hdiutil detach"]
    real = Path.unlink
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(OSError("busy"))
                        if self.suffix == ".dmg" else real(self, missing_ok))
    assert calls.check_again(S1).startswith("kept") and _journal(calls) is not None
    monkeypatch.undo()
    assert calls.check_again(S1) == "removed" and _clean(calls, world)


@pytest.mark.parametrize("state", ["preparing", "attached"])
def test_a_sandbox_journal_before_create_takes_scratch_only_recovery(env, state):
    """A crash right after the attach, before its device was recorded, included."""
    calls, world, _audit, _work = env
    image, mount = calls.scratch_root / f"{S1}.dmg", calls.scratch_root / S1
    mount.mkdir(parents=True)
    image.write_bytes(b"x")
    world.attached[str(image)] = "/dev/disk9"
    journal = {"session": S1, "name": "aura-" + S1, "image": str(image), "mount": str(mount)}
    calls._write(journal, state)
    assert calls.recover() == {S1: "removed"} and _clean(calls, world)
    assert world.count("daemon") == 0 and world.count("rm") == 0 and world.count("ls") == 0


@pytest.mark.parametrize("state", ["created", "ready", "running", "removing"])
def test_a_sandbox_journal_with_an_id_is_removed_at_server_start_without_running_anything(env, state):
    calls, world, _audit, _work = env
    name = "aura-" + S1
    world.rows[name] = {"name": name, "id": "id-7", "status": "running", "created_at": 1}
    image, mount = calls.scratch_root / f"{S1}.dmg", calls.scratch_root / S1
    mount.mkdir(parents=True)
    image.write_bytes(b"x")
    world.attached[str(image)] = "/dev/disk9"
    calls._write({"session": S1, "name": name, "image": str(image), "mount": str(mount), "id": "id-7"}, state)
    assert calls.recover() == {S1: "removed"} and _clean(calls, world) and world.count("exec") == 0


def test_a_sandbox_already_gone_at_recovery_is_a_valid_end(env):
    """A crash after the removal and before the scratch: two listings without the name suffice."""
    calls, world, _audit, _work = env
    image, mount = calls.scratch_root / f"{S1}.dmg", calls.scratch_root / S1
    mount.mkdir(parents=True)
    calls._write({"session": S1, "name": "aura-" + S1, "image": str(image), "mount": str(mount), "id": "id-7"},
                 "removing")
    assert calls.recover() == {S1: "removed"} and world.clock.slept == [mc.GONE_GAP] and _clean(calls, world)


def test_a_sandbox_journal_that_cant_be_read_closes_the_namespace(env):
    calls, world, _audit, work = env
    path = calls.sessions / S1 / mc.JOURNAL
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    assert calls.recover()[S1].startswith("kept") and path.exists()
    refused = calls.call(S2, work, "true")
    assert refused.outcome is None and S1 in refused.message and world.count("create") == 0


def test_a_sandbox_removed_report_needs_two_listings_two_seconds_apart(env):
    calls, world, _audit, work = env
    calls.call(S1, work, "true")
    after_rm = world.verbs()[world.verbs().index("rm --force"):]
    assert after_rm[1:3] == ["ls --json", "ls --json"] and mc.GONE_GAP in world.clock.slept


# ── the real runner ───────────────────────────────────────────────────────────────────────────────


def test_a_sandbox_runner_passes_stdin_and_kills_on_its_limit_or_a_stop():
    """run_process with real processes: stdin arrives, a limit or a Stop kills, output is kept."""
    env = {"PATH": microvm.PATH}
    done = mc.run_process(["/bin/sh", "-c", "read x; echo got $x; echo err >&2"], env=env, timeout=5, stdin="hi\n")
    assert (done.code, done.stdout, done.stderr) == (0, "got hi\n", "err\n")
    slow = mc.run_process(["/bin/sh", "-c", "echo before; sleep 5"], env=env, timeout=0.3)
    assert slow.timed_out and slow.code is None and slow.stdout == "before\n"
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    stopped = mc.run_process(["/bin/sh", "-c", "sleep 5"], env=env, timeout=5, stop=stop)
    assert stopped.cancelled and not stopped.timed_out and stopped.code is None


# ── code review, 2026-12-10 ───────────────────────────────────────────────────────────────────────


def test_a_sandbox_call_cleans_up_after_any_error(env):
    """An error no step expects (here: a guest exit line int() can't read) still ends in cleanup."""
    calls, world, _audit, work = env
    world.hooks["exec"] = lambda a, s, t: mc.Ran(0, "", f"{s.strip()}:started\n{s.strip()}:exit:²\n") \
        if a[-1] == "odd" else None
    result = calls.call(S1, work, "odd")
    assert result.outcome is None and result.cleanup == "removed" and _clean(calls, world)


def test_a_sandbox_namespace_lock_holds_across_instances(env):
    calls, world, audit, work = env
    other = mc.SandboxCalls(calls.data_dir, sbx=SBX, audit=audit, runner=world, clock=world.clock, hdiutil=HDI,
                            lock_wait=0.2)
    with calls._held() as held:
        assert held
        refused = other.call(S2, work, "true")
    assert refused.outcome is None and "refused" in refused.message and world.count("create") == 0
    assert other.call(S2, work, "true").outcome.ran


@pytest.mark.parametrize("journal", [
    {"state": "created", "name": "aura-" + S1, "image": "x", "mount": "y"},  # an id state without an id
    {"state": "attached", "name": "aura-" + S1},  # no image or mount
    {"state": "attached", "name": "aura-h-0000000c", "image": "x", "mount": "y"},  # another session's name
    {"state": "attached", "name": "aura-" + S1, "image": "OUTSIDE", "mount": "OUTSIDE_DIR"},  # paths not its own
])
def test_a_sandbox_journal_missing_or_foreign_fields_is_unreadable_and_recovery_goes_on(env, journal, tmp_path):
    calls, _world, _audit, _work = env
    outside = tmp_path / "keep.dmg"
    outside.write_bytes(b"mine")
    (tmp_path / "keep-dir").mkdir()
    journal = {k: {"OUTSIDE": str(outside), "OUTSIDE_DIR": str(tmp_path / "keep-dir")}.get(v, v) for k, v in journal.items()}
    path = calls.sessions / S1 / mc.JOURNAL
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"session": S1, **journal}))
    image, mount = calls.scratch_root / f"{S2}.dmg", calls.scratch_root / S2
    mount.mkdir(parents=True)
    calls._write({"session": S2, "name": "aura-" + S2, "image": str(image), "mount": str(mount)}, "preparing")
    report = calls.recover()
    assert report[S1].startswith("kept") and report[S2] == "removed" and path.exists()
    assert outside.exists() and (tmp_path / "keep-dir").exists()


def test_a_sandbox_created_at_without_an_offset_is_utc(env, monkeypatch):
    import time as _time
    from datetime import UTC, datetime
    calls, world, _audit, work = env
    monkeypatch.setenv("TZ", "Europe/Paris")  # east of UTC: a naive UTC time read as local is an hour early
    _time.tzset()
    monkeypatch.setattr(_time, "tzset", _time.tzset)
    stamp = datetime.fromtimestamp(world.clock.t + 1, UTC).replace(tzinfo=None).isoformat()

    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows["aura-" + S1]["created_at"] = stamp
        return mc.Ran(0, "", "")
    world.hooks["create"] = create
    try:
        assert calls.call(S1, work, "true").outcome.ran and world.count("daemon") == 0
    finally:
        monkeypatch.undo()
        _time.tzset()


def test_a_sandbox_journal_write_failing_in_cleanup_is_reported_not_raised(env, monkeypatch):
    calls, world, _audit, work = env
    world.hooks["create"] = lambda a, s, t: (world.do_create(a, s, t), mc.Ran(1, "", "boom"))[1]
    real = mc.SandboxCalls._write

    def write(self, journal, state, **fields):
        if state == "uncertain":
            raise OSError("disk full")
        return real(self, journal, state, **fields)
    monkeypatch.setattr(mc.SandboxCalls, "_write", write)
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and "disk full" in result.cleanup


def test_a_sandbox_detach_that_works_on_its_second_try_is_confirmed(env):
    calls, world, _audit, work = env
    tries = []
    world.hooks["hdiutil detach"] = lambda a, s, t: (tries.append(1), mc.Ran(1, "", "busy"))[1] if not tries else None
    assert calls.call(S1, work, "true").cleanup == "removed" and _clean(calls, world) and len(tries) == 1


def test_a_sandbox_stop_before_create_makes_no_sandbox(env):
    calls, world, _audit, work = env
    stop = threading.Event()
    stop.set()
    result = calls.call(S1, work, "true", stop=stop)
    assert result.outcome is None and "Stop" in result.message and world.count("create") == 0 and _clean(calls, world)


def test_a_sandbox_runner_returns_when_a_detached_child_keeps_its_pipes():
    """A child that left the process group and holds stdout open can't hang the call."""
    import time as _time
    started = _time.monotonic()
    ran = mc.run_process(["/usr/bin/perl", "-e", "use POSIX; fork and exit; POSIX::setsid(); sleep 6"],
                         env={"PATH": microvm.PATH}, timeout=0.3)
    assert _time.monotonic() - started < 5 and ran.code in (0, None)


# ── Aura's post-build review, round 1 (2026-12-10) ────────────────────────────────────────────────


def _hold_file_lock(calls):
    """The namespace's file lock, held as another server process would hold it."""
    calls.home.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = os.open(calls.home / mc.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return handle


def test_a_sandbox_recovery_waits_for_another_servers_file_lock(env):
    """Finding 1: startup recovery takes the file lock, so it never acts during another server's call."""
    calls, world, _audit, work = env
    world.hooks["create"] = lambda a, s, t: mc.Ran(1, "", "boom")
    world.hooks["daemon restart"] = lambda a, s, t: mc.Ran(1, "", "no")
    calls.call(S1, work, "true")  # leaves a retained create
    world.hooks.clear()
    seen = len(world.log)
    handle = _hold_file_lock(calls)
    try:
        fresh = mc.SandboxCalls(calls.data_dir, sbx=SBX, audit=Audit(), runner=world, clock=world.clock,
                                hdiutil=HDI, lock_wait=0.2)
        report = fresh.recover()
    finally:
        os.close(handle)
    assert report == {S1: "not run: the namespace is busy"}
    assert world.log[seen:] == []  # no daemon restart, no removal, no detach
    assert _journal(calls)["state"] == "creating" and world.attached
    assert fresh.recover() == {S1: "removed"}  # once the other server lets go


def test_a_sandbox_wait_for_another_servers_lock_is_said(env):
    """Finding 1: a wait on the file lock is said as a wait on the thread lock is."""
    calls, world, _audit, work = env
    told = []
    calls.notify = told.append
    handle = _hold_file_lock(calls)
    try:
        refused = calls.call(S1, work, "true")
    finally:
        os.close(handle)
    assert refused.outcome is None and world.count("create") == 0
    assert len(told) == 1 and "waiting" in told[0]


@pytest.mark.parametrize("entry", ["not a dict", {"system-entities": []}, {"image-path": 7}],
                         ids=["not a dict", "no image-path", "image-path not text"])
def test_a_sandbox_inventory_entry_that_cant_be_read_keeps_the_scratch(env, entry):
    """Finding 2: an image entry that can't be read is no proof the scratch is detached."""
    calls, world, _audit, work = env
    world.hooks["hdiutil info"] = lambda a, s, t: mc.Ran(0, plistlib.dumps({"images": [entry]}).decode(), "")
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and "couldn't be listed" in result.cleanup
    assert (calls.scratch_root / f"{S1}.dmg").exists() and _journal(calls) is not None


def test_a_sandbox_device_entry_that_isnt_text_is_kept_not_raised(env):
    """Finding 2: a matching entry whose dev-entry isn't text keeps the journal; nothing is raised."""
    calls, world, _audit, work = env
    image = str(calls.scratch_root / f"{S1}.dmg")
    odd = {"images": [{"image-path": image, "system-entities": [{"dev-entry": 5}]}]}
    world.hooks["hdiutil info"] = lambda a, s, t: mc.Ran(0, plistlib.dumps(odd).decode(), "")
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and _journal(calls) is not None
    assert calls.recover()[S1].startswith("kept") and Path(image).exists()


def test_a_sandbox_error_of_any_kind_in_recovery_is_reported(env, monkeypatch):
    """Finding 2: an unexpected error in cleanup is reported as kept; recovery doesn't raise."""
    calls, world, _audit, work = env
    _removal_never_lands(world)
    calls.call(S1, work, "true")  # a journal kept for recovery

    def boom(self, journal):
        raise TypeError("odd inventory")
    monkeypatch.setattr(mc.SandboxCalls, "_remove", boom)
    report = calls.recover()
    assert report[S1].startswith("kept") and "odd inventory" in report[S1] and _journal(calls) is not None


@pytest.mark.parametrize("status", ["paused", "", None, "x\nRemove it with: sbx rm --force other"],
                         ids=["paused", "empty", "missing", "with a line break"])
def test_a_sandbox_fallback_with_an_unknown_status_says_unknown(env, status):
    """Finding 3: only a status Aura knows is named; any other is `unknown`."""
    calls, world, _audit, work = env
    _removal_never_lands(world)

    def stop_hook(args, stdin, stop):
        row = world.rows["aura-" + S1]
        if status is None:
            row.pop("status", None)
        else:
            row["status"] = status
        return mc.Ran(0, "", "")
    world.hooks["stop"] = stop_hook
    result = calls.call(S1, work, "true")
    assert "unknown" in result.cleanup and "stopped but not removed" not in result.cleanup
    assert result.cleanup.isprintable()  # sbx's text can't start a line of its own in the report
    assert "remove it with" not in result.cleanup  # a state Aura can't name may be mid-change: no force-remove


@pytest.mark.parametrize("case", ["another id", "row appears"])
def test_a_sandbox_not_shown_to_be_aura_s_gets_no_removal_hint(env, case):
    """Finding 3: when the listed sandbox may not be Aura's, nobody is told to force-remove it."""
    calls, world, _audit, work = env
    name = "aura-" + S1
    if case == "another id":
        def swap(args, stdin, stop):
            if world.rows.get(name, {}).get("id") == "id-1" and world.count("exec") == 2:
                world.rows[name]["id"] = "id-other"
        world.hooks["ls"] = swap
    else:
        world.hooks["create"] = lambda a, s, t: mc.Ran(1, "", "boom")
        world.hooks["daemon restart"] = lambda a, s, t: (world.rows.update(
            {name: {"name": name, "id": "late", "status": "running", "created_at": 1}}), mc.Ran(0, "", ""))[1]
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and "rm --force" not in result.cleanup
    assert "rm --force" not in calls.cleanup(S1)  # the retained journal says the same later


@pytest.mark.parametrize("case", ["listing unreadable", "missing, then listed again"])
def test_a_sandbox_whose_ownership_is_unknown_now_gets_no_removal_hint(env, case):
    """Round 2: no hint unless a listing has just shown the recorded id; ambiguity is not ownership."""
    calls, world, _audit, work = env
    hidden = []

    def ls_hook(args, stdin, stop):
        if world.count("exec") < 3:  # setup, probe, run: the removal's listings come after
            return None
        if case == "listing unreadable":
            return mc.Ran(0, "not json", "")
        if not hidden:
            hidden.append(1)
            return mc.Ran(0, "[]", "")  # missing from the first listing only
        return None
    world.hooks["ls"] = ls_hook
    result = calls.call(S1, work, "true")
    assert result.cleanup.startswith("kept") and "rm --force" not in result.cleanup
    assert "rm --force" not in calls.cleanup(S1)


@pytest.mark.parametrize("foreign", [None, True, False], ids=["no foreign field", "foreign", "not foreign"])
def test_a_sandbox_journal_never_carries_a_removal_hint(env, foreign):
    """Round 2: a kept journal, from any build and with or without `foreign`, gives no hint by itself."""
    calls, _world, _audit, _work = env
    image, mount = calls.scratch_root / f"{S1}.dmg", calls.scratch_root / S1
    journal = {"session": S1, "name": "aura-" + S1, "image": str(image), "mount": str(mount), "id": "id-9"}
    extra = {} if foreign is None else {"foreign": foreign}
    calls._write(journal, "uncertain", reason="a sandbox named aura-x is listed with another id than Aura recorded",
                 **extra)
    assert "rm --force" not in calls.cleanup(S1)


def test_a_sandbox_listed_with_its_recorded_id_after_the_stop_gets_the_hint(env):
    """Round 2: the one place a force-remove is suggested: the listing just showed Aura's own id."""
    calls, world, _audit, work = env
    _removal_never_lands(world)
    result = calls.call(S1, work, "true")
    assert "stopped but not removed" in result.cleanup and "rm --force aura-" + S1 in result.cleanup
    assert "id-1" in result.cleanup  # the id to check in `sbx ls` first: the name alone proves nothing later


@pytest.mark.parametrize("made", [
    lambda before: before - 0.3,  # earlier in the same second, to the tenth
    lambda before: int(before * 1000) - 300,  # the same, in milliseconds
    lambda before: float("nan"),
    lambda before: float("inf"),
    lambda before: 10**400,  # no float holds it
], ids=["same second in tenths", "same second in ms", "NaN", "infinity", "too large"])
def test_a_sandbox_row_made_before_the_call_or_without_a_real_time_is_refused(env, made):
    """Finding 4: created_at is compared at its own precision, never truncated, and must be finite."""
    calls, world, audit, work = env
    world.clock.t += 0.6  # `before` falls mid-second

    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows[args[args.index("--name") + 1]]["created_at"] = made(world.clock.t)
        return mc.Ran(0, "", "")
    world.hooks["create"] = create
    result = calls.call(S1, work, "true")
    assert result.outcome is None and world.count("exec") == 0 and "microvm_created" not in audit.events()
    readable = mc._created_at(made(world.clock.t)) is not None  # an unreadable time is said as such
    assert ("wasn't made by this call" if readable else "couldn't be read") in result.message


def test_a_sandbox_row_with_a_whole_second_time_in_the_call_s_second_is_ours(env):
    """Finding 4, the other side: a time in whole seconds can't say more than its second; the name
    was absent from a listing taken after `before`, so a row of that second is this call's."""
    calls, world, _audit, work = env
    world.clock.t += 0.6
    second = datetime.fromtimestamp(math.floor(world.clock.t), UTC).replace(tzinfo=None).isoformat()

    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows[args[args.index("--name") + 1]]["created_at"] = second
        return mc.Ran(0, "", "")
    world.hooks["create"] = create
    assert calls.call(S1, work, "true").outcome.ran


@pytest.mark.parametrize("before, made", [
    (1765360000.6004, 1765360000600),
    (datetime(2026, 12, 10, 10, 0, 0, 600400, UTC).timestamp(), "2026-12-10T10:00:00.600+00:00"),
], ids=["milliseconds", "ISO time to the millisecond"])
def test_a_sandbox_row_made_in_the_call_s_own_unit_is_ours(env, before, made):
    """Finding 4, code review: a time is compared in its own unit exactly, with no float error."""
    calls, world, _audit, work = env
    world.clock.t = before

    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows[args[args.index("--name") + 1]]["created_at"] = made
        return mc.Ran(0, "", "")
    world.hooks["create"] = create
    assert calls.call(S1, work, "true").outcome.ran


@pytest.mark.parametrize("fraction, ours", [
    ("6000000", False),  # 0.5 microseconds before `before`
    ("6000004", False),  # 0.1 microseconds before it: a float `before` (.60000038) would let it pass
    ("6000005", True),  # `before` itself
    ("600000900", True),  # nanoseconds
], ids=["7 digits, earlier", "7 digits, just earlier", "7 digits, equal", "9 digits, later"])
def test_a_sandbox_iso_time_finer_than_microseconds_keeps_its_precision(env, fraction, ours):
    """Round 2: an ISO fraction is read exactly, not through a datetime's microseconds."""
    calls, world, _audit, work = env
    whole = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
    world.clock.ns = int(whole.timestamp()) * 1_000_000_000 + 600_000_500
    world.clock.t = world.clock.ns / 1e9

    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows[args[args.index("--name") + 1]]["created_at"] = f"2026-12-10T10:00:00.{fraction}+00:00"
        return mc.Ran(0, "", "")
    world.hooks["create"] = create
    result = calls.call(S1, work, "true")
    assert (result.outcome is not None) == ours


@pytest.mark.parametrize("created, after_ns", [
    ("20261210T100000.6", 700_000_000),  # 0.1 s before `before`: refused (fcfe9cb rounded it up to 10:00:01)
    ("20261210T100000.0000001", 700),  # 600 ns before it: truncated to the whole second (Aura's round 3)
], ids=["tenths", "below a microsecond"])
def test_a_sandbox_iso_time_in_basic_format_is_not_rounded_up(env, created, after_ns):
    """Round 3 review: a fraction the reader can't place is refused, never rounded or truncated."""
    calls, world, _audit, work = env
    world.clock.ns = int(datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC).timestamp()) * 1_000_000_000 + after_ns
    world.clock.t = world.clock.ns / 1e9

    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows[args[args.index("--name") + 1]]["created_at"] = created
        return mc.Ran(0, "", "")
    world.hooks["create"] = create
    result = calls.call(S1, work, "true")
    assert result.outcome is None and "couldn't be read" in result.message  # unreadable, not "earlier"


def _create_with(world, created):
    def create(args, stdin, stop):
        world.do_create(args, stdin, stop)
        world.rows[args[args.index("--name") + 1]]["created_at"] = created
        return mc.Ran(0, "", "")
    world.hooks["create"] = create


def test_a_sandbox_fraction_on_the_utc_offset_is_not_read_as_the_time_s(env):
    """Round 4 review: `+05:30:00.5` is the offset's fraction; taken as the time's, the row reads 1 s late."""
    calls, world, _audit, work = env
    world.clock.ns = int(datetime(2026, 12, 10, 4, 30, 0, tzinfo=UTC).timestamp()) * 1_000_000_000 + 200_000_000
    world.clock.t = world.clock.ns / 1e9
    _create_with(world, "2026-12-10T10:00:00+05:30:00.5")  # 04:29:59.5Z, before `before`
    result = calls.call(S1, work, "true")
    assert result.outcome is None and "couldn't be read" in result.message


@pytest.mark.parametrize("created", [
    "20261210T100001",  # basic format, no fraction
    "2026-12-10T10:00:00,9+00:00",  # a comma fraction
    "2026-12-10T15:30:00+05:30:00",  # an offset with seconds, no fraction
], ids=["basic, no fraction", "comma fraction", "offset with seconds"])
def test_a_sandbox_iso_time_the_reader_can_place_is_still_ours(env, created):
    """Round 4 review: the refusal of unplaceable fractions leaves readable times alone."""
    calls, world, _audit, work = env
    world.clock.ns = int(datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC).timestamp()) * 1_000_000_000
    world.clock.t = world.clock.ns / 1e9
    _create_with(world, created)
    assert calls.call(S1, work, "true").outcome.ran


def test_a_sandbox_free_name_is_checked_after_before_is_taken(env):
    """Finding 4: the listing that shows the name free comes after `before`, so a row made earlier
    in the same second would have been listed and refused."""
    calls, world, _audit, work = env
    times = []
    real = calls.clock.now_ns
    calls.clock.now_ns = lambda: (times.append(len(world.log)), real())[1]
    calls.call(S1, work, "true")
    create = next(i for i, argv in enumerate(world.log) if argv[0] == SBX and "create" in argv)
    taken = max(at for at in times if at <= create)  # the log's length when `before` was read
    between = [argv for argv in world.log[taken:create] if argv[0] == SBX]
    assert any(argv[1:3] == ["--no-input", "ls"] or argv[1] == "ls" for argv in between)


def test_a_sandbox_call_has_no_elevated_profile(env):
    """Finding 5: S2 runs on the plain profile only; Docker-group approval is S5's."""
    calls, world, _audit, work = env
    assert "elevated" not in inspect.signature(mc.SandboxCalls.call).parameters
    calls.call(S1, work, "true")
    run = [argv for argv in world.log if argv[0] == SBX and "exec" in argv][-1]
    assert run[run.index("-u") + 1] == microvm.PLAIN_USER


# ── S5: the pull window (docker-sandboxes-s5.md, ticket T3) ──────────────────────────────────────

DIGEST = "sha256:" + "ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
PINNED = f"docker.io/library/postgres@{DIGEST}"


def _pull(text="postgres:16", digest=DIGEST):
    return mc.Pull(microvm.image_reference(text), digest)


def _offline(world):
    return not world.window and microvm.require_offline(world.do_policy_ls(["policy", "ls"], None, None).stdout) is None


def _sbx(world, *words):
    return [argv for argv in world.log if argv[0] == SBX and all(w in argv for w in words)]


def test_a_sandbox_pull_opens_proves_pulls_closes_and_proves_before_the_command_runs(env):
    calls, world, audit, work = env
    result = calls.call(S1, work, "pytest -q tests/integration", pull=_pull())
    assert result.outcome.ran and result.cleanup == "removed" and _clean(calls, world) and _offline(world)
    verbs = [v for v in world.verbs() if v.startswith(("policy", "exec"))]
    pull_at = next(i for i, argv in enumerate(world.log) if argv[-3:-1] == ["docker", "pull"])
    run_at = next(i for i, argv in enumerate(world.log) if "pytest -q tests/integration" in argv)
    assert world.log[pull_at][-1] == PINNED and "-u" not in world.log[pull_at]
    removals = _sbx(world, "policy", "rm")
    assert len(removals) == 3 and all("--force" in argv for argv in removals)
    assert all(world.log.index(argv) < run_at for argv in removals)  # closed before the command
    assert "-u" not in world.log[run_at]  # the run has Docker inside: the pull was allowed
    assert verbs.count("policy log") == 2  # the baseline, and the read after the window closed
    events = audit.events()
    assert ["microvm_window_opened", "microvm_pull", "microvm_window_closed", "microvm_network"] == [
        e for e in events if e in ("microvm_window_opened", "microvm_pull", "microvm_window_closed", "microvm_network")]
    opened = audit.fields("microvm_window_opened")
    assert len(opened["rules"]) == 3  # all three rule ids recorded (condition 2)
    assert audit.fields("microvm_window_closed")["proved"] is True
    network = audit.fields("microvm_network")
    assert network["cumulative"] is False and set(network["allowed"]) == {h + ":443" for h in microvm.PULL_HOSTS}


def test_a_sandbox_image_pulled_by_tag_is_named_by_it_after_the_window_closes(env):
    """Code review, finding 1: `docker run postgres:16` must find the image without the network."""
    calls, world, audit, work = env
    result = calls.call(S1, work, "docker run postgres:16", pull=_pull())
    assert result.outcome.ran
    (tag,) = [argv for argv in world.log if argv[-4:-2] == ["docker", "tag"]]
    assert tag[-2:] == [PINNED, "docker.io/library/postgres:16"] and "-u" not in tag
    last_removal = max(world.log.index(argv) for argv in _sbx(world, "policy", "rm"))
    run_at = next(i for i, argv in enumerate(world.log) if "docker run postgres:16" in argv)
    assert last_removal < world.log.index(tag) < run_at  # local, after the window, before the command
    assert audit.fields("microvm_image_tagged")["name"] == "docker.io/library/postgres:16"


def test_a_sandbox_image_pulled_by_digest_is_not_tagged(env):
    calls, world, _audit, work = env
    assert calls.call(S1, work, "pytest -q", pull=_pull("postgres@" + DIGEST, None)).outcome.ran
    assert not [argv for argv in world.log if argv[-4:-2] == ["docker", "tag"]]


def test_a_sandbox_image_that_cant_be_tagged_runs_nothing(env):
    calls, world, _audit, work = env
    world.hooks["tag"] = lambda args, stdin, stop: mc.Ran(1, "", "Error: no such image")
    result = calls.call(S1, work, "docker run postgres:16", pull=_pull())
    assert result.outcome is None and "postgres:16" in result.message and "didn't run" in result.message
    assert not any("docker run postgres:16" in argv for argv in world.log)
    assert result.cleanup == "removed" and _clean(calls, world) and _offline(world)


def test_a_sandbox_call_without_a_pull_never_opens_a_window_and_runs_plain(env):
    calls, world, _audit, work = env
    calls.call(S1, work, "pytest -q")
    assert not _sbx(world, "policy", "allow") and not _sbx(world, "policy", "log")
    run = next(argv for argv in world.log if "pytest -q" in argv)
    assert run[run.index("-u") + 1] == microvm.PLAIN_USER


@pytest.mark.parametrize("trouble, said", [
    (mc.Ran(1, "", "Error response from daemon: manifest unknown"), "failed"),
    (mc.Ran(None, "", "", timed_out=True), "out of time"),
    (mc.Ran(None, "", "", cancelled=True), "stopped"),
])
def test_a_sandbox_pull_that_fails_closes_the_window_and_runs_nothing(env, trouble, said):
    calls, world, audit, work = env
    world.hooks["pull"] = lambda args, stdin, stop: trouble
    result = calls.call(S1, work, "pytest -q", pull=_pull())
    assert result.outcome is None and said in result.message and "postgres" in result.message
    assert not any("pytest -q" in argv for argv in world.log)
    assert len(_sbx(world, "policy", "rm")) == 3 and _offline(world)
    assert result.cleanup == "removed" and _clean(calls, world)
    assert audit.fields("microvm_window_closed")["proved"] is True


def test_a_sandbox_stop_pressed_during_the_pull_is_passed_to_it(env):
    calls, world, _audit, work = env
    stop = threading.Event()

    def pull(args, stdin, given):
        assert given is stop  # the pull watches the call's Stop
        stop.set()
        return mc.Ran(None, "", "", cancelled=True)

    world.hooks["pull"] = pull
    result = calls.call(S1, work, "pytest -q", stop=stop, pull=_pull())
    assert result.outcome is None and _offline(world) and _clean(calls, world)


@pytest.mark.parametrize("trouble", ["extra host", "timed out allow", "partial allow", "malformed read", "another sandbox"])
def test_a_sandbox_window_that_isnt_proved_is_never_used_and_the_sandbox_goes(env, trouble):
    """Aura's condition 1: without the three ids proved, no rule is removed by guess; the sandbox,
    and with it every rule scoped to it, is removed, and the namespace is proved offline."""
    calls, world, audit, work = env
    name = microvm.name_for(S1)

    def allow(args, stdin, stop):
        if trouble == "extra host":
            world.do_policy_allow(args[:-1] + [args[-1] + ",pypi.org"], stdin, stop)
            return mc.Ran(0, "", "")
        if trouble in ("timed out allow", "partial allow"):
            world.do_policy_allow(args[:-1] + [",".join(microvm.PULL_HOSTS[:2])], stdin, stop)
            return mc.Ran(None, "", "", timed_out=True) if trouble == "timed out allow" else mc.Ran(0, "", "")
        if trouble == "another sandbox":
            world.do_policy_allow(args[:-1] + [args[-1]], stdin, stop)
            world.window["aura-h-0000ffff"] = {"pypi.org": "0000ffff-0000-4000-8000-000000000000"}
            return mc.Ran(0, "", "")
        return None

    def ls(args, stdin, stop):
        if trouble == "malformed read" and world.window.get(name):
            return mc.Ran(0, "{not json", "")
        return None

    world.hooks.update({"policy allow": allow, "policy ls": ls})
    result = calls.call(S1, work, "pytest -q", pull=_pull())
    assert result.outcome is None
    assert not any(argv[-3:-1] == ["docker", "pull"] for argv in world.log)
    assert not _sbx(world, "policy", "rm")  # nothing removed by guess
    assert not any("pytest -q" in argv for argv in world.log)
    assert name not in world.rows and name not in world.window
    assert audit.fields("microvm_window_closed")["proved"] is False
    if trouble != "another sandbox":
        assert result.cleanup == "removed" and _clean(calls, world) and _offline(world)
    else:  # a rule not of this sandbox keeps the namespace closed until it is gone
        assert result.cleanup.startswith("kept:") and _journal(calls)["state"] == "uncertain"


def test_a_sandbox_window_rule_that_wont_go_stops_the_run_and_the_sandbox_takes_it(env):
    calls, world, audit, work = env
    first = {"n": 0}

    def rm(args, stdin, stop):
        first["n"] += 1
        return mc.Ran(1, "", "error: rule busy") if first["n"] == 1 else None

    world.hooks["policy rm"] = rm
    result = calls.call(S1, work, "pytest -q", pull=_pull())
    assert result.outcome is None and "closed" in result.message
    assert not any("pytest -q" in argv for argv in world.log)
    assert audit.fields("microvm_window_closed")["proved"] is False
    assert result.cleanup == "removed" and _clean(calls, world) and _offline(world)


def test_a_sandbox_window_rule_that_outlives_the_sandbox_keeps_every_session_out(env):
    calls, world, _audit, work = env
    world.window_survives_rm = True
    world.hooks["policy rm"] = lambda args, stdin, stop: mc.Ran(1, "", "error")
    result = calls.call(S1, work, "pytest -q", pull=_pull())
    assert result.cleanup.startswith("kept:") and "outlive" in result.cleanup
    assert _journal(calls)["state"] == "uncertain"
    refused = calls.call(S2, work, "ls")
    assert refused.outcome is None and "closed" in refused.message
    world.window.clear()  # the user removes the rule; Check again proves it
    assert calls.check_again(S1) == "removed" and _journal(calls) is None


@pytest.mark.parametrize("survives", [False, True])
def test_a_sandbox_pulling_journal_left_by_a_dead_server_is_recovered_and_the_namespace_proved(env, survives):
    calls, world, _audit, work = env
    def die(args, stdin, stop):  # a killed server runs no `finally`: the removal dies with it
        raise SystemExit("the server died")

    world.hooks.update({"pull": die, "policy rm": die})
    with pytest.raises(SystemExit):
        calls.call(S1, work, "pytest -q", pull=_pull())
    journal = _journal(calls)
    assert journal["state"] == "pulling" and journal["window"] is True and len(journal["rules"]) == 3
    assert len(world.window[microvm.name_for(S1)]) == 3  # the window was left open
    world.hooks.clear()
    world.window_survives_rm = survives
    report = calls.recover()[S1]
    if survives:
        assert report.startswith("kept:") and _journal(calls)["state"] == "uncertain"
    else:
        assert report == "removed" and _clean(calls, world) and _offline(world)


def test_a_sandbox_windows_network_record_is_the_difference_from_its_baseline(env):
    """Condition 2: the log outlives the sandbox and every call of a session reuses its name."""
    calls, _world, audit, work = env
    calls.call(S1, work, "pytest -q", pull=_pull())
    calls.call(S1, work, "pytest -q", pull=_pull())
    second = [f for e, f in audit.all() if e == "microvm_network"][-1]
    assert second["cumulative"] is False
    assert second["allowed"] == {h + ":443": 1 for h in microvm.PULL_HOSTS}  # this window's, not both calls'


def test_a_sandbox_windows_network_record_without_a_baseline_says_cumulative(env):
    calls, world, audit, work = env
    reads = {"n": 0}

    def log(args, stdin, stop):
        reads["n"] += 1
        return mc.Ran(1, "", "error: daemon busy") if reads["n"] == 1 else None

    world.hooks["policy log"] = log
    calls.call(S1, work, "pytest -q", pull=_pull())
    assert audit.fields("microvm_network")["cumulative"] is True


def test_a_sandbox_pulled_image_never_reaches_the_next_call(env):
    """No cache (the user's decision): each call's sandbox is new, and a call without a pull runs plain."""
    calls, world, _audit, work = env
    calls.call(S1, work, "pytest -q", pull=_pull())
    assert world.images == {}  # gone with its sandbox
    world.log.clear()
    calls.call(S1, work, "docker images")
    run = next(argv for argv in world.log if "docker images" in argv)
    assert "-u" in run and not world.images


@pytest.mark.parametrize("pull", [
    lambda: mc.Pull(microvm.image_reference("postgres:16"), None),                       # a tag and no digest
    lambda: mc.Pull(microvm.image_reference("postgres@" + DIGEST), "sha256:" + "0" * 64),  # a digest swapped
])
def test_a_sandbox_pull_without_an_allowed_digest_makes_nothing(env, pull):
    calls, world, _audit, work = env
    result = calls.call(S1, work, "pytest -q", pull=pull())
    assert result.outcome is None and result.cleanup == "nothing was made"
    assert not world.log
