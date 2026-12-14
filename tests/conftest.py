"""Shared fixtures. Every test gets a throwaway vault and audit log; nothing touches the real ones."""

from __future__ import annotations

import dataclasses
import fcntl
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from aura.audit import AuditLog
from aura.brain import Aura
from aura.config import Settings
from aura.tools import Toolbox
from aura.tools.web import Hit, WebSearch

TEST_TMP = Path("/private/tmp")
FSEVENTSD_LIMIT_KB = 1024 * 1024  # restart fseventsd once it holds more than 1 GB


def removable_basetemp(basetemp: str | None) -> Path | None:
    """The run's --basetemp, if it is one of ours (/private/tmp/aura-pytest-*); otherwise None,
    so a mistyped --basetemp can never delete anything else."""
    if not basetemp:
        return None
    path = Path(basetemp).expanduser().resolve()
    if path.parent == TEST_TMP and path.name.startswith("aura-pytest-"):
        return path
    return None


def restart_fseventsd(run=subprocess.run) -> str:
    """Restart macOS's fseventsd when test churn has bloated it (2026-12-08: 54 GB after 9 days of
    runs). launchd starts it again at once. Needs a passwordless sudo rule for exactly
    `/usr/bin/killall fseventsd`; without one, `sudo -n` fails and this only reports it."""
    try:
        pid = run(["/usr/bin/pgrep", "-x", "fseventsd"], capture_output=True, text=True, timeout=5).stdout.split()
        rss = run(["/bin/ps", "-o", "rss=", "-p", pid[0]], capture_output=True, text=True, timeout=5).stdout.strip() if pid else ""
        if not rss or int(rss) <= FSEVENTSD_LIMIT_KB:
            return "fseventsd: under 1 GB, left alone"
        done = run(["/usr/bin/sudo", "-n", "/usr/bin/killall", "fseventsd"], capture_output=True, text=True, timeout=10)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"fseventsd: not checked ({e})"
    if done.returncode == 0:
        return f"fseventsd: restarted (was {int(rss) // 1024} MB)"
    return (f"fseventsd: {int(rss) // 1024} MB, NOT restarted: sudo needs a password. "
            "Run `sudo killall fseventsd`, or add the sudoers rule (see CLAUDE.md).")


STALE_AFTER_S = 30 * 60  # a left-behind folder must also have been quiet this long
_run_lock: tuple[Path, int] | None = None  # this run's folder and its hold on the folder's lock file


def lock_path(folder: Path) -> Path:
    """The lock file beside a run's folder; the run holds it for as long as it goes on."""
    return folder.with_name(folder.name + ".lock")


def _is_file_at(fd: int, path: Path) -> bool:
    """Whether `path` still names the file `fd` has open (another run may have replaced it)."""
    try:
        here, held = os.stat(path, follow_symlinks=False), os.fstat(fd)
    except OSError:
        return False
    return (here.st_dev, here.st_ino) == (held.st_dev, held.st_ino)


def hold_run_lock(folder: Path, wait_s: float = 120.0) -> int | None:
    """Mark this run's folder as in use: the lock goes when the process ends, however it ends. A sweep
    holds a lock only while it checks or removes that folder, so this waits for it; if the lock is
    still held after `wait_s`, another live run uses this folder and None is returned. None too if
    the lock file can't be made at all."""
    lock, deadline = lock_path(folder), time.monotonic() + wait_s
    while True:
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        except OSError:
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)
            continue
        if _is_file_at(fd, lock):
            return fd
        os.close(fd)  # a sweep removed that lock file while we waited: make a new one


def _newest_change(folder: Path) -> float:
    """The latest change anywhere in the folder. Walked whole: it runs only on a folder whose run is
    gone. Anything that changes under the walk (an entry gone, a stat that fails) counts as a change
    now, since something is still at work there."""
    newest, pending = folder.lstat().st_mtime, [folder]
    while pending:
        try:
            with os.scandir(pending.pop()) as found:
                for item in found:
                    newest = max(newest, item.stat(follow_symlinks=False).st_mtime)
                    if item.is_dir(follow_symlinks=False):
                        pending.append(Path(item.path))
        except OSError:
            return time.time()
    return newest


def sweep_stale_basetemps(tmp: Path = TEST_TMP, now: float | None = None,
                          quiet_s: float = STALE_AFTER_S) -> list[Path]:
    """Remove the folders stopped or killed runs left behind; they never reach pytest_sessionfinish
    (the user, 2026-12-13: eight such folders held 106 GB). Only a folder whose lock file exists, is
    held by nobody and could be opened is removed, and only once nothing in it has changed for
    `quiet_s` (a server a killed test started may still be writing). A folder without a lock file,
    or whose lock another run holds or another user owns, is kept. A folder to remove is renamed to
    `<name>.trash-<id>` under its lock and deleted after every lock is released, so a run waiting for
    that lock never waits on a long removal; a `.trash-` folder an interrupted sweep left is removed
    too. A lock file left without its folder goes as well."""
    now = time.time() if now is None else now
    removed: list[Path] = []
    trashed = [p for p in tmp.glob("aura-pytest-*.trash-*") if p.is_dir() and not p.is_symlink()]
    for path in sorted(tmp.glob("aura-pytest-*")):
        if ".trash-" in path.name:
            continue  # set aside by a sweep: removed below, never used again
        is_lock = path.name.endswith(".lock")
        if is_lock and path.with_name(path.name[: -len(".lock")]).exists():
            continue  # handled with its folder
        if path.is_symlink() or (not is_lock and not path.is_dir()):
            continue
        lock = path if is_lock else lock_path(path)
        try:
            fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
        except OSError:
            continue  # no lock file, or not ours to open: kept
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue  # its run is still going
            if not is_lock:
                # The walk can take minutes on a big folder: done without the lock, so a run starting
                # with this --basetemp isn't kept waiting. A run that starts meanwhile takes the lock,
                # and the second try below then fails.
                fcntl.flock(fd, fcntl.LOCK_UN)
                try:
                    if _newest_change(path) > now - quiet_s:
                        continue
                except OSError:
                    continue  # removed meanwhile
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    continue
            if not _is_file_at(fd, lock):
                continue  # another sweep or run replaced it meanwhile: not ours to judge
            if not is_lock:
                trash = path.with_name(f"{path.name}.trash-{uuid.uuid4().hex[:8]}")
                try:
                    path.rename(trash)  # set aside under the lock; the long removal runs after it's released
                except OSError:
                    continue
                trashed.append(trash)
                removed.append(path)
            lock.unlink(missing_ok=True)  # safe: we hold the lock on the file at this path
        finally:
            os.close(fd)
    for trash in trashed:  # outside every lock: a run waiting for one never waits on a removal
        shutil.rmtree(trash, ignore_errors=True)
    return removed


def pytest_sessionstart(session):
    """Before every run: mark this run's folder as in use, then sweep what stopped runs left."""
    global _run_lock
    config = session.config
    if hasattr(config, "workerinput"):  # an xdist worker: the controller does this
        return
    own = removable_basetemp(config.getoption("basetemp", None))
    if own is not None:
        fd = hold_run_lock(own)
        if fd is None and os.path.lexists(lock_path(own)):
            pytest.exit(f"{own} is in use by another test run; give this run its own --basetemp", returncode=4)
        if fd is None:  # no lock file could be made: if this run is killed, its folder won't be swept
            print(f"\n[cleanup] warning: couldn't lock {own}; remove it by hand if this run is stopped",
                  file=sys.stderr)
        else:
            _run_lock = (own, fd)
    for path in sweep_stale_basetemps():
        print(f"\n[cleanup] removed {path}, left by a run that was stopped", file=sys.stderr)



@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    """After every run, pass or fail: delete our --basetemp, then check fseventsd. The user, 2026-12-12:
    the drive is nearly full, so a failed run's files aren't kept; its details are in the test output."""
    config = session.config
    if hasattr(config, "workerinput"):  # an xdist worker: the controller cleans up
        return
    notes = []
    path = removable_basetemp(config.getoption("basetemp", None))
    if path is not None:
        shutil.rmtree(path, ignore_errors=True)
        notes.append(f"removed {path}")
        global _run_lock
        if _run_lock is not None and _run_lock[0] == path:
            fd = _run_lock[1]
            if not path.exists() and _is_file_at(fd, lock_path(path)):
                lock_path(path).unlink(missing_ok=True)  # else the lock stays for a later sweep
            os.close(fd)
            _run_lock = None
    if sys.platform == "darwin":
        notes.append(restart_fseventsd())
    for note in notes:
        print(f"\n[cleanup] {note}", file=sys.stderr)


class MemoryKeyring:
    """Stands in for the macOS Keychain: tests never read or write the real one."""

    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, name):
        return self.items.get((service, name))

    def set_password(self, service, name, value):
        self.items[(service, name)] = value

    def delete_password(self, service, name):
        if (service, name) not in self.items:
            raise KeyError(name)
        del self.items[(service, name)]


def real_key(name: str) -> str | None:
    """A key from the real macOS Keychain, where Aura's Settings → Keys stores it: for live tests
    only. Call it inside a test or fixture, never at import, so offline runs and the Governor's
    suite gate never touch the Keychain."""
    try:
        from keyring.backends.macOS import Keyring

        return Keyring().get_password("local.aura", name) or None
    except Exception:  # noqa: BLE001: no Keychain, locked, or not on macOS
        return None


@pytest.fixture(autouse=True)
def _isolate_from_real_keychain(monkeypatch):
    import keyring

    monkeypatch.setattr(keyring, "get_keyring", lambda: MemoryKeyring())


@pytest.fixture(autouse=True)
def _isolate_from_real_ollama(request, monkeypatch):
    """No ordinary test may reach the Ollama on this Mac. Settings default to localhost:11434, and a
    test that picked or switched a model could otherwise unload the user's loaded models (code
    review, 2026-12-02). A blocked call fails like an Ollama that isn't running. `live` tests are
    exempt: they use the real services on purpose."""
    if request.node.get_closest_marker("live"):
        return
    import httpx

    def guard(real):
        def call(*args, **kwargs):
            url = str(kwargs.get("url") or (args[1] if real is httpx.request and len(args) > 1 else args[0] if args else ""))
            if ":11434" in url:
                raise httpx.ConnectError(f"tests never reach the real Ollama ({url})")
            return real(*args, **kwargs)
        return call

    for name in ("get", "post", "request", "stream"):
        monkeypatch.setattr(httpx, name, guard(getattr(httpx, name)))


@pytest.fixture(autouse=True)
def _no_shared_wisdom_index(monkeypatch):
    # The Toolbox installs one WisdomIndex per process for every prompt builder; it must not outlive a test.
    import aura.wisdom

    monkeypatch.setattr(aura.wisdom, "_index", None)


@pytest.fixture(autouse=True)
def _isolate_from_real_vault(tmp_path, monkeypatch):
    # Settings.from_env() (used by live tests) must never resolve to the real vault or log.
    monkeypatch.setenv("AURA_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("AURA_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("AURA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AURA_DEV_DIR", str(tmp_path / "dev"))


@pytest.fixture
def settings(tmp_path) -> Settings:
    # No real llama.cpp models or llama-server: a test that needs them makes its own.
    return Settings(vault_dir=tmp_path / "vault", audit_log=tmp_path / "audit.jsonl", data_dir=tmp_path / "data",
                    dev_dir=tmp_path / "dev", llamacpp_models_dir=tmp_path / "models",
                    llama_server=str(tmp_path / "no-llama-server"),
                    # Existing suites exercise the pre-T6 direct-turn contract; T6 tests opt in
                    # explicitly while production Settings keeps Creative Process on by default.
                    creative_process=False,
                    # One message, one turn, as before Create's automatic loop (test_create_loop.py opts in).
                    create_auto_turns=0,
                    # A fixed window, as before the default became "auto" (test_context_capacity.py
                    # covers auto): these suites size their conversations against it.
                    context_tokens=16384, omlx_context_tokens=32768, llamacpp_context_tokens=32768, max_reply_tokens=8192, omlx_max_reply_tokens=1024, fit_requests=False,
                    # These suites script the model's own finish_step calls; test_guided_path.py covers
                    # steps that code finishes.
                    guided_path=False,
                    # Never the Mac's real model caches: a test may clear them.
                    omlx_cache_dir=tmp_path / "omlx-cache", huggingface_dir=tmp_path / "huggingface",
                    omlx_models_dir=tmp_path / "omlx-models")


def call(name: str, **args: Any) -> dict:
    return {"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}"}


class ScriptedModel(BaseChatModel):
    """Plays back scripted replies (e.g. tool calls), then answers 'reply N'. Records every
    message list it is shown. With report_usage=True it reports token usage the way a real
    server does: counting the *whole* prompt, system prompt included."""

    script: list[AIMessage] = Field(default_factory=list)
    calls: list[list[BaseMessage]] = Field(default_factory=list)
    report_usage: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedModel:
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kw: Any):
        self.calls.append(list(messages))
        is_agent = isinstance(messages[0], SystemMessage) and "You are Aura" in messages[0].text
        if self.script and is_agent:
            reply = self.script.pop(0)
        else:
            reply = AIMessage(content=f"reply {len(self.calls)}")
        if self.report_usage:
            used = count_tokens_approximately(messages)
            reply.usage_metadata = {"input_tokens": used, "output_tokens": 2, "total_tokens": used + 2}
            reply.response_metadata = {"model_provider": self._get_ls_params()["ls_provider"]}
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def agent_calls(self) -> list[list[BaseMessage]]:
        """Calls made by Aura's agent loop (as opposed to the memory summarizer)."""
        return [c for c in self.calls if isinstance(c[0], SystemMessage) and "You are Aura" in c[0].text]


def fake_ddg(query: str, n: int) -> list[Hit]:
    return [Hit("London weather", "https://example.com/london", "12°C and light rain.")]


class Recorder:
    """A search backend that records every query it would have sent."""

    def __init__(self):
        self.queries: list[str] = []

    def __call__(self, query: str, n: int) -> list[Hit]:
        self.queries.append(query)
        return [Hit("Result", "https://example.com/r", "text")]


def approving(aura: Aura, events) -> list:
    """A turn whose cards the user approves (every web search has one: tools/egress.py)."""
    from aura.brain import ApprovalNeeded

    seen = list(events)
    while seen and isinstance(seen[-1], ApprovalNeeded):
        seen += list(aura.resume([True] * len(seen[-1].actions)))
    return seen


def make_aura(
    settings: Settings, *script: AIMessage, report_usage: bool = False, tavily=None, duckduckgo=fake_ddg,
    fresh: bool = True, publish_capabilities: bool = False, **overrides: Any,
) -> tuple[Aura, ScriptedModel]:
    """`fresh`: start a new conversation even if the data folder has one saved (a test that builds
    several Auras in one folder wants each to start clean; a restart test passes False)."""
    s = dataclasses.replace(settings, **overrides)
    search = WebSearch(s.tavily_api_key, AuditLog(s.audit_log), tavily=tavily, duckduckgo=duckduckgo)
    model = ScriptedModel(script=list(script), report_usage=report_usage)
    aura = Aura(settings=s, model=model, toolbox=Toolbox.from_settings(s, search=search),
                publish_capabilities=publish_capabilities)
    if fresh:
        aura.new_conversation()
    return aura, model


def tool_turn(*calls: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=list(calls))


@pytest.fixture
def editing_turns(monkeypatch):
    """Treat every Neo turn as one in Implement, with the workspace writable (W5).

    For tests about something other than the loop (the approval flow, kept changes, staged sources,
    the crew), which predate plan-only turns. The plan-only rule itself is tested without this."""
    from aura.hol_agent import HolAgent

    monkeypatch.setattr(HolAgent, "_plan_only", staticmethod(lambda session: (False, "")))
