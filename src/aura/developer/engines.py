"""The Developers: Claude Code and Codex, as zero-trust external agents.

Each engine runs only inside the Developer container (see container.py). That container sees the
build's workspace and nothing else on this Mac, and its only network route is an allowlist of the
engine's own vendor. Here: how to invoke each engine, which hosts it may reach, which credential it
gets, and how its event stream becomes status lines for the Workshop.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aura.developer.computer import INSIDE as COMPUTER_INSIDE
from aura.developer.computer import MAILBOX as COMPUTER_MAILBOX
from aura.secrets import Secrets

CODEX_VERSION = "0.171.0"
CLAUDE_VERSION = "2.1.330"
CODEX_HOME = Path("~/.codex").expanduser()
VERIFY_HOOK = Path(__file__).with_name("verify_hook.py")  # the Stop-hook reminder (W4c), run only in the container
COMPUTER_MCP = Path(__file__).with_name("computer_mcp.py")  # Neo's Phase 5 tools (computer.py)
WEB_MCP = Path(__file__).with_name("web_mcp.py")  # read_page and map_site over a mailbox (web_reader.py)
WEB_MAILBOX, WEB_INSIDE, WEB_TOOL_DIR = "web", "/aura-web", "/opt/aura-web"
CONSULT_MCP = Path(__file__).with_name("consult_mcp.py")  # consult_trinity over a mailbox (neo_consult.py)
CONSULT_MAILBOX, CONSULT_INSIDE, CONSULT_TOOL_DIR = "consult", "/aura-consult", "/opt/aura-consult"
SANDBOX_MCP = Path(__file__).with_name("sandbox_mcp.py")  # run_in_sandbox over a mailbox (sandbox_tool.py)
SANDBOX_MAILBOX, SANDBOX_INSIDE, SANDBOX_TOOL_DIR = "sandbox", "/aura-sandbox", "/opt/aura-sandbox"
SKILL_MCP = Path(__file__).with_name("skill_mcp.py")  # run_skill over one mailbox per crew member (skill_tool.py, R13)
SKILL_MAILBOX, SKILL_INSIDE, SKILL_TOOL_DIR = "skill", "/aura-skill", "/opt/aura-skill"
SKILL_SERVER = "aura-skill-"  # + the actor's slug: one server per actor, none a prefix of another's "__"
SKILL_CALL = re.compile(r"^mcp__aura-skill-([a-z][a-z0-9-]{0,39})__run_skill$")
SKILL_SERVER_NAME = re.compile(r"^aura-skill-([a-z][a-z0-9-]{0,39})$")  # as Codex's stream names the server
DECIDE_MCP = Path(__file__).with_name("decide_mcp.py")  # Neo's decide_changes (belief levels, T3)
DECIDE_FOLDER, DECIDE_INSIDE, DECIDE_TOOL_DIR = "decide", "/aura-decide", "/opt/aura-decide"
# Neo's own notes and his blocker report (create-process-review.md, C2 and C7): a folder in the run
# directory, outside the workspace, so nothing in it is collected as a change or reaches the Vault.
NOTES_FOLDER, NOTES_INSIDE = "notes", "/aura-notes"


# The most of a final reply that is kept. It was 2,000 characters, which cut Trinity's handoff inside
# its Check line and ended a reviewer's report before its last lines (fourth live run, 2026-12-07).
# Callers bound what they store or show; this only stops a runaway reply.
RESULT_CAP = 32_000


@dataclass
class EngineEvent:
    kind: str  # "status" (an action), "message" (the engine's own words), "result", "error",
    #            "delegate" (Neo handed work to a crew subagent), "report" (a tool result for the lead),
    #            "model" (the model the engine runs on, when it says), "skill" (a Skill tool call:
    #            the skill's slug; tool_id is the crew member's Agent call, or "" for the lead's own;
    #            `call` is its own id), "tool_result" (a tool call's result: `call` and `ok`),
    #            "failed_command" (what a command that failed printed; only the container reads it, N6)
    text: str = ""
    cost_usd: float | None = None  # on "result" (Claude Code)
    ok: bool = True
    agent: str = ""  # on "delegate": the subagent's name
    tool_id: str = ""  # "delegate"/"report": the tool call; on status/message: the subagent it came from
    call: str = ""  # "skill"/"tool_result": the tool call's own id, to pair a Skill call with its result
    # "skill_call" (R13): a run_skill call; text is the server's crew slug, tool_id the crew member's
    # Agent call, call its own id, and `arguments` the call's input as the model sent it
    arguments: Any = None


def _short(path: str) -> str:
    return path.split("/work/", 1)[-1] if "/work/" in path else path


class Engine:
    name: str
    label: str
    vendor: str
    hosts: tuple[str, ...]
    plan: str = "its own plan"  # how it's paid for, in the user's terms ("your Claude plan")
    caps_cost: bool  # whether a dollar budget is enforced by the engine itself
    # The model and effort chosen for this run (model_choice.ModelChoices.apply sets them on a copy);
    # None: the engine's own default.
    model: str | None = None
    effort: str | None = None

    def problem(self, secrets: Secrets) -> str | None:
        """Why this engine can't run right now (None: ready)."""
        raise NotImplementedError

    def command(self, budget_usd: float) -> list[str]:
        """The engine's command in the container. The prompt is never in it: the container gets the
        prompt on stdin (`docker run -i`). Linux refuses any one argument of 128 KiB or more, which a
        review of a large diff passed (2026-12-11), and a command line shows in `ps`."""
        raise NotImplementedError

    def env_names(self) -> list[str]:
        """Variables passed by name into the container (values never appear in a command line)."""
        return []

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        return {}

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        return []

    def prepare(self, run_dir: Path) -> None:
        pass

    def finish(self, run_dir: Path) -> None:
        pass

    def parse(self, line: str) -> list[EngineEvent]:
        raise NotImplementedError


FAILED_TAIL = 4000  # characters kept of what a failed command printed


class ClaudeCode(Engine):
    """Claude Code on the user's Claude plan (the user's choice, 2026-11-23; it replaced Gemma's
    dedicated API key). It signs in with a long-lived token from `claude setup-token`, kept in the
    Keychain and passed only into the Developer container. No --bare: that mode accepts only an API
    key. The container gives the isolation --bare gave (no hooks, plugins, CLAUDE.md or memory of
    the user's: its home folder is empty and thrown away), and an API key is never passed, so
    nothing is billed per use."""

    name, label, vendor, plan = "claude", "Claude Code", "Anthropic", "your Claude plan"
    hosts = ("api.anthropic.com",)
    caps_cost = False  # a plan, not a bill: the limits are time and rounds, as for Codex
    # Named in every run (the user, 2026-12-11): with no --model the CLI takes the plan's default,
    # which was Sonnet 5.5. Neo, his crew's turn and the reviewers run on Opus 5.5.
    MODEL = "claude-opus-5-5"

    def problem(self, secrets: Secrets) -> str | None:
        if not secrets.get("claude_oauth_token"):
            return "Sign in with your Claude plan in Settings → Keys (run `claude setup-token` in Terminal)."
        return None

    def chosen(self) -> list[str]:
        """`--model` and, when one was chosen, `--effort`."""
        return ["--model", self.model or self.MODEL, *(["--effort", self.effort] if self.effort else [])]

    def command(self, budget_usd: float) -> list[str]:
        return [
            "claude", "-p", *self.chosen(), "--no-session-persistence",
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", "dontAsk", "--permission-prompts", "none",
            "--allowedTools", "Read", "Glob", "Grep", "Edit", "Write", "Bash",
            "--disallowedTools", "WebFetch", "WebSearch", "Agent",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers": {}}',
        ]  # fmt: skip

    def env_names(self) -> list[str]:
        return ["CLAUDE_CODE_OAUTH_TOKEN", "DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_AUTOUPDATER"]  # fmt: skip

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        return {"CLAUDE_CODE_OAUTH_TOKEN": secrets.get("claude_oauth_token") or "", "DISABLE_TELEMETRY": "1",
                "DISABLE_ERROR_REPORTING": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_AUTOUPDATER": "1"}  # fmt: skip

    def parse(self, line: str) -> list[EngineEvent]:
        try:
            e = json.loads(line)
        except ValueError:
            return []
        # A subagent's own turns carry the id of the Agent call that started them.
        parent = str(e.get("parent_tool_use_id") or "")
        if e.get("type") == "system" and e.get("subtype") == "init" and not parent and e.get("model"):
            return [EngineEvent("model", str(e["model"])[:80])]  # the model this run uses (Neo's card)
        if e.get("type") == "assistant":
            out = []
            for part in (e.get("message") or {}).get("content", []):
                if part.get("type") == "tool_use":
                    args = part.get("input") or {}
                    if part.get("name") in ("Agent", "Task") and not parent:
                        out.append(EngineEvent("delegate", str(args.get("description") or args.get("prompt") or "")[:300],
                                               agent=str(args.get("subagent_type") or ""), tool_id=str(part.get("id") or "")))
                    else:
                        if part.get("name") == "Skill":  # R12: who used which skill (Codex has no Skill tool)
                            slug = str(args.get("skill") or args.get("command") or "").strip()
                            if slug:
                                out.append(EngineEvent("skill", slug[:80], tool_id=parent, call=str(part.get("id") or "")))
                        if served := SKILL_CALL.match(str(part.get("name") or "")):  # R13: matched to its request
                            out.append(EngineEvent("skill_call", served.group(1), tool_id=parent,
                                                   call=str(part.get("id") or ""), arguments=args))
                        out.append(EngineEvent("status", _describe_tool(part.get("name", ""), args), tool_id=parent))
                elif part.get("type") == "text" and part.get("text", "").strip():
                    out.append(EngineEvent("message", part["text"].strip(), tool_id=parent))
            return out
        if e.get("type") == "user":
            out = []
            for part in (e.get("message") or {}).get("content", []) or []:
                if not isinstance(part, dict) or part.get("type") != "tool_result":
                    continue
                call = str(part.get("tool_use_id") or "")
                out.append(EngineEvent("tool_result", ok=not part.get("is_error"), call=call, tool_id=parent))
                content = part.get("content")
                text = content if isinstance(content, str) else "\n".join(
                    str(item.get("text", "")) for item in content or [] if isinstance(item, dict))
                if part.get("is_error") and text.startswith("Exit code "):  # a command's, never a file he read
                    out.append(EngineEvent("failed_command", text[-FAILED_TAIL:]))
                if parent:
                    continue  # a subagent's own tool results aren't reports to the lead
                out.append(EngineEvent("report", text[:2000], tool_id=str(part.get("tool_use_id") or "")))
            return out
        if e.get("type") == "result":
            ok = not e.get("is_error") and e.get("subtype") == "success"
            return [EngineEvent("result", str(e.get("result") or e.get("subtype") or "")[:RESULT_CAP],
                                cost_usd=float(e.get("total_cost_usd") or 0.0), ok=ok)]  # fmt: skip
        return []


class ClaudeCodeWithCrew(ClaudeCode):
    """Claude Code for a Neo (HOL) turn: Neo may delegate to its crew of read-only subagents.

    Only here is the Agent tool allowed; Vault tasks keep it blocked. Nesting is off, so only Neo
    delegates. The crew inherit Neo's tools, which stay confined to the container's workspace."""

    def __init__(self, agents: dict[str, dict[str, Any]], verify: dict[str, Any] | None = None,
                 computer: bool = False):
        """`verify`: the active ticket's {"ticket", "check"}, for the Stop-hook reminder (W4c), and
        under "earlier" the same two of an earlier ticket whose check this one broke (P13).
        `computer`: the user approved Phase 5 for this session, so Neo gets the aura-computer tools
        and their mailbox (computer.py). Without it, neither exists in the container."""
        self.agents = agents
        self.verify = verify
        self.computer = computer

    # Claude Code's managed settings (W4c): mounted read-only at /etc/claude-code, outside /work, so
    # nothing Neo writes can change them. allowManagedHooksOnly makes Claude Code ignore every hook
    # in user, project or local settings, such as one Neo writes into /work/.claude/settings.json.
    MANAGED = "claude-managed"

    def managed_settings(self) -> dict[str, Any]:
        settings: dict[str, Any] = {"allowManagedHooksOnly": True}
        if self.verify and self.verify.get("check"):
            settings["hooks"] = {"Stop": [{"hooks": [{
                "type": "command", "command": "python3 /etc/claude-code/verify_hook.py", "timeout": 300}]}]}
        return settings

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        mounts = [*super().mounts(run_dir), (run_dir / self.MANAGED, "/etc/claude-code:ro")]
        if self.computer:
            # Two mount points, so the container can't swap either folder for a link; the server
            # writes only into responses, which the container can only read (security review).
            mounts += [(run_dir / COMPUTER_MAILBOX / "requests", f"{COMPUTER_INSIDE}/requests"),
                       (run_dir / COMPUTER_MAILBOX / "responses", f"{COMPUTER_INSIDE}/responses:ro")]
        return mounts

    def prepare(self, run_dir: Path) -> None:
        super().prepare(run_dir)
        folder = run_dir / self.MANAGED
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        (folder / "managed-settings.json").write_text(json.dumps(self.managed_settings(), indent=1), encoding="utf-8")
        if "hooks" in self.managed_settings():
            shutil.copyfile(VERIFY_HOOK, folder / "verify_hook.py")
            (folder / "aura-check.json").write_text(json.dumps({**self.verify, "cwd": "/work"}), encoding="utf-8")
        if self.computer:
            shutil.copyfile(COMPUTER_MCP, folder / "computer_mcp.py")  # read-only, beside the settings

    def finish(self, run_dir: Path) -> None:
        shutil.rmtree(run_dir / self.MANAGED, ignore_errors=True)
        super().finish(run_dir)

    def command(self, budget_usd: float) -> list[str]:
        argv = super().command(budget_usd)
        disallowed = argv.index("--disallowedTools")
        argv.remove("Agent")  # from the disallowed list (its only occurrence)
        argv.insert(disallowed, "Agent")  # ... to the end of --allowedTools, just before --disallowedTools
        if self.computer:
            argv.insert(disallowed + 1, "mcp__aura-computer")  # every tool of that one server
            argv[argv.index("--mcp-config") + 1] = json.dumps({"mcpServers": {"aura-computer": {
                "command": "python3", "args": ["/etc/claude-code/computer_mcp.py"]}}})
        return [*argv, "--agents", json.dumps(self.agents, separators=(",", ":"))]

    def env_names(self) -> list[str]:
        return [*super().env_names(), "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"]

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        return {**super().env_values(secrets), "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "1"}


class ClaudeCodeReviewer(ClaudeCode):
    """Claude Code for one reviewer in Aura's review pass (workflow-loop W6, A3): read-only by
    construction, not by request.

    Read, Glob and Grep are the only built-in tools the client is given (`--tools`), the only ones
    allowed, and in dontAsk mode nothing else is: no edit or write, no shell, no delegation (no Agent
    tool and no --agents), no web and no MCP server (with the sandbox tool on, aura-sandbox: S4; with the
    skill tool at `all`, his own run_skill server: R13; each answered by Aura's server, never run here). The
    allow list alone wasn't enough: on Claude Code 2.1.330 other built-in tools (ToolSearch, ListAgents,
    CronList and more) stayed callable under it, as the live boundary check of 2026-12-11 found. The
    workspace is also mounted read-only for the run. Managed settings with allowManagedHooksOnly and
    no hooks mean a hook planted in /work can't run either. Each reviewer is a fresh process, so it
    starts with no context of Neo's."""

    READ_ONLY_TOOLS = ("Read", "Glob", "Grep")
    REFUSED_TOOLS = ("Edit", "Write", "NotebookEdit", "Bash", "Agent", "WebFetch", "WebSearch")
    MANAGED = ClaudeCodeWithCrew.MANAGED

    def command(self, budget_usd: float) -> list[str]:
        return [
            "claude", "-p", *self.chosen(), "--no-session-persistence",
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", "dontAsk", "--permission-prompts", "none",
            "--tools", ",".join(self.READ_ONLY_TOOLS),
            "--allowedTools", *self.READ_ONLY_TOOLS,
            "--disallowedTools", *self.REFUSED_TOOLS,
            "--strict-mcp-config", "--mcp-config", '{"mcpServers": {}}',
        ]  # fmt: skip

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        return [*super().mounts(run_dir), (run_dir / self.MANAGED, "/etc/claude-code:ro")]

    def prepare(self, run_dir: Path) -> None:
        super().prepare(run_dir)
        folder = run_dir / self.MANAGED
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        (folder / "managed-settings.json").write_text(json.dumps({"allowManagedHooksOnly": True}), encoding="utf-8")

    def finish(self, run_dir: Path) -> None:
        shutil.rmtree(run_dir / self.MANAGED, ignore_errors=True)
        super().finish(run_dir)


def _describe_tool(name: str, args: dict[str, Any]) -> str:
    path = _short(str(args.get("file_path") or args.get("path") or ""))
    if name == "Write":
        return f"Writing {path}"
    if name in ("Edit", "MultiEdit"):
        return f"Editing {path}"
    if name == "Read":
        return f"Reading {path}"
    if name == "Bash":
        return f"Running: {str(args.get('command', ''))[:120]}"
    if name in ("Glob", "Grep"):
        return f"Searching the workspace ({args.get('pattern', '')})"
    return f"Using {name}"


class Codex(Engine):
    """Codex with the user's ChatGPT sign-in. Its own macOS sandbox can read the whole disk (Aura's
    leak test showed it), so it runs only in the Developer container, with its sign-in copied in for
    the run. ChatGPT-side extras (apps, plugins, browser and computer use) are switched off."""

    name, label, vendor, plan = "codex", "Codex", "OpenAI", "your ChatGPT plan"
    hosts = ("chatgpt.com", "auth.openai.com", "api.openai.com")
    caps_cost = False
    OFF = ("apps", "plugins", "remote_plugin", "browser_use", "browser_use_external", "computer_use",
           "image_generation", "in_app_browser", "hooks")  # fmt: skip

    def __init__(self, home: Path = CODEX_HOME):
        self.home = home

    def problem(self, secrets: Secrets) -> str | None:
        if not (self.home / "auth.json").is_file():
            return "Sign in to Codex first (run `codex login` in Terminal)."
        return None

    def command(self, budget_usd: float) -> list[str]:
        disable = [arg for feature in self.OFF for arg in ("--disable", feature)]
        chosen = [*(["-m", self.model] if self.model else []),
                  *(["-c", f'model_reasoning_effort="{self.effort}"'] if self.effort else [])]
        return ["codex", "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
                "--json", "-C", "/work", "--sandbox", "danger-full-access", *disable, *chosen, "-"]  # fmt: skip
        # danger-full-access applies *inside* the container, which is the sandbox: Codex's own Linux
        # sandbox can't start there, and the container already confines files and network.

    def env_names(self) -> list[str]:
        return ["CODEX_HOME"]

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        return {"CODEX_HOME": "/codex"}

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        return [(run_dir / "codex", "/codex")]

    def prepare(self, run_dir: Path) -> None:
        """A private copy of the sign-in, for this run only."""
        home = run_dir / "codex"
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copy2(self.home / "auth.json", home / "auth.json")
        (home / "auth.json").chmod(0o600)
        (run_dir / "codex.sum").write_text(_sha(self.home / "auth.json"))

    def finish(self, run_dir: Path) -> None:
        """If Codex refreshed its sign-in during the run, keep the refreshed one (only if the user's
        own copy hasn't changed meanwhile), then delete the run's copy."""
        copy, original = run_dir / "codex" / "auth.json", self.home / "auth.json"
        try:
            if copy.is_file() and _sha(copy) != (run_dir / "codex.sum").read_text() \
                    and _sha(original) == (run_dir / "codex.sum").read_text():  # fmt: skip
                tmp = original.with_suffix(".aura-tmp")
                shutil.copy2(copy, tmp)
                tmp.chmod(0o600)
                os.replace(tmp, original)
        finally:
            shutil.rmtree(run_dir / "codex", ignore_errors=True)
            (run_dir / "codex.sum").unlink(missing_ok=True)

    def parse(self, line: str) -> list[EngineEvent]:
        try:
            e = json.loads(line)
        except ValueError:
            return []
        kind, item = e.get("type"), e.get("item") or {}
        if kind == "item.started" and item.get("type") == "mcp_tool_call" and item.get("tool") == "run_skill":
            # R13: a run_skill call as it starts, with its arguments, before its answer (Codex 0.171.0, live
            # turn of 2026-12-24): what a request is matched to. Its end is not a second call.
            served = SKILL_SERVER_NAME.match(str(item.get("server") or ""))
            given = item.get("arguments")
            return [EngineEvent("skill_call", served.group(1), call=str(item.get("id") or ""),
                                arguments=given if isinstance(given, dict) else {})] if served else []
        if kind == "item.completed":
            t = item.get("type")
            if t == "command_execution":
                ran = EngineEvent("status", f"Ran: {str(item.get('command', ''))[:120]} (exit {item.get('exit_code')})")
                said = str(item.get("aggregated_output") or "")[-FAILED_TAIL:]
                return [ran, EngineEvent("failed_command", said)] if item.get("exit_code") and said else [ran]
            if t == "file_change":
                return [EngineEvent("status", f"{c.get('kind', 'changed').capitalize()} {_short(str(c.get('path', '')))}")
                        for c in item.get("changes", [])]  # fmt: skip
            if t == "agent_message" and item.get("text", "").strip():
                return [EngineEvent("message", item["text"].strip())]
        if kind == "turn.completed":
            return [EngineEvent("result", "done", ok=True)]
        if kind == "turn.failed":
            return [EngineEvent("result", str((e.get("error") or {}).get("message", "failed"))[:500], ok=False)]
        return []


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


ENGINES: dict[str, Engine] = {"claude": ClaudeCode(), "codex": Codex()}


class WithWebTools:
    """An engine whose run gets the `aura-web` MCP server (web_mcp.py): read_page and map_site,
    answered by Aura's server through the Web Reader for hosts the user approved (spec T5/T6). The
    engine's network is unchanged: its container still reaches only its vendor's hosts. Everything
    else is the wrapped engine's."""

    def __init__(self, inner: Engine):
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        # As for the computer mailbox: two mount points, and answers the container can only read.
        return [*self.inner.mounts(run_dir), (run_dir / "web-tool", f"{WEB_TOOL_DIR}:ro"),
                (run_dir / WEB_MAILBOX / "requests", f"{WEB_INSIDE}/requests"),
                (run_dir / WEB_MAILBOX / "responses", f"{WEB_INSIDE}/responses:ro")]

    def prepare(self, run_dir: Path) -> None:
        self.inner.prepare(run_dir)
        folder = run_dir / "web-tool"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        shutil.copyfile(WEB_MCP, folder / "web_mcp.py")
        for name in ("requests", "responses"):  # the bridge makes them fresh; they must exist to mount
            (run_dir / WEB_MAILBOX / name).mkdir(parents=True, exist_ok=True)

    def finish(self, run_dir: Path) -> None:
        shutil.rmtree(run_dir / "web-tool", ignore_errors=True)
        self.inner.finish(run_dir)

    def command(self, budget_usd: float) -> list[str]:
        argv = self.inner.command(budget_usd)
        tool = f"{WEB_TOOL_DIR}/web_mcp.py"
        if argv[0] == "claude":
            at = argv.index("--mcp-config") + 1
            config = json.loads(argv[at])
            config.setdefault("mcpServers", {})["aura-web"] = {"command": "python3", "args": [tool]}
            argv[at] = json.dumps(config)
            argv.insert(argv.index("--allowedTools") + 1, "mcp__aura-web")
        elif argv[0] == "codex":
            argv[-1:-1] = ["-c", 'mcp_servers.aura-web.command="python3"',
                           "-c", f'mcp_servers.aura-web.args=["{tool}"]',
                           "-c", "mcp_servers.aura-web.tool_timeout_sec=300"]
        return argv

    def env_names(self) -> list[str]:
        return _adding(self.inner.env_names(), "MCP_TOOL_TIMEOUT")

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        return _at_least(self.inner.env_values(secrets), 300000)  # ms: a new site's card waits


def _at_least(values: dict[str, str], ms: int) -> dict[str, str]:
    """MCP_TOOL_TIMEOUT raised to `ms`: a longer limit set by another wrapper stands, whichever is outside."""
    return {**values, "MCP_TOOL_TIMEOUT": str(max(ms, int(values.get("MCP_TOOL_TIMEOUT") or 0)))}


def _codex_env(server: str, env: dict[str, str]) -> list[str]:
    """Codex passes an MCP server none of the container's environment: its own table, as `-c` settings.
    Only fixed names and the server's own values go in; nothing of a request or a prompt."""
    table = ", ".join(f'{key}="{value}"' for key, value in env.items())
    return ["-c", f"mcp_servers.{server}.env={{{table}}}"]


def _adding(names: list[str], *more: str) -> list[str]:
    return [*names, *(name for name in more if name not in names)]


class _MailboxTool:
    """An engine whose run gets one of Aura's stdio MCP servers, which talks to Aura's server through a
    mailbox: two mount points, and answers the container can only read. A subclass names its script,
    folders and server, and whether Codex gets it. The engine's network is unchanged; everything else
    is the wrapped engine's."""

    SCRIPT: Path
    FOLDER = MAILBOX_NAME = INSIDE = TOOL_DIR = SERVER = ""
    CODEX_TIMEOUT = 0  # seconds Codex waits for a call; 0: Claude Code only

    def __init__(self, inner: Engine):
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        return [*self.inner.mounts(run_dir), (run_dir / self.FOLDER, f"{self.TOOL_DIR}:ro"),
                (run_dir / self.MAILBOX_NAME / "requests", f"{self.INSIDE}/requests"),
                (run_dir / self.MAILBOX_NAME / "responses", f"{self.INSIDE}/responses:ro")]

    def prepare(self, run_dir: Path) -> None:
        self.inner.prepare(run_dir)
        folder = run_dir / self.FOLDER
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        shutil.copyfile(self.SCRIPT, folder / self.SCRIPT.name)
        for name in ("requests", "responses"):  # the bridge makes them fresh; they must exist to mount
            (run_dir / self.MAILBOX_NAME / name).mkdir(parents=True, exist_ok=True)

    def finish(self, run_dir: Path) -> None:
        shutil.rmtree(run_dir / self.FOLDER, ignore_errors=True)
        self.inner.finish(run_dir)

    def command(self, budget_usd: float) -> list[str]:
        argv = self.inner.command(budget_usd)
        tool, server = f"{self.TOOL_DIR}/{self.SCRIPT.name}", self.SERVER
        if argv[0] == "claude":
            at = argv.index("--mcp-config") + 1
            config = json.loads(argv[at])
            config.setdefault("mcpServers", {})[server] = {"command": "python3", "args": [tool]}
            argv[at] = json.dumps(config)
            argv.insert(argv.index("--allowedTools") + 1, f"mcp__{server}")
        elif argv[0] == "codex" and (codex := self.codex())[0]:
            timeout, env = codex
            argv[-1:-1] = ["-c", f'mcp_servers.{server}.command="python3"',
                           "-c", f'mcp_servers.{server}.args=["{tool}"]',
                           "-c", f"mcp_servers.{server}.tool_timeout_sec={timeout}",
                           *(_codex_env(server, env) if env else [])]
        return argv

    def codex(self) -> tuple[int, dict[str, str]]:
        """Codex's wait for one call in seconds, and the server's own environment there."""
        return self.CODEX_TIMEOUT, {}


class WithConsultTool(_MailboxTool):
    """Neo's consult_trinity (consult_mcp.py), answered by Aura's server through the adviser the user
    picked at launch (neo_consult.py)."""

    SCRIPT, FOLDER, SERVER, CODEX_TIMEOUT = CONSULT_MCP, "consult-tool", "aura-consult", 180
    MAILBOX_NAME, INSIDE, TOOL_DIR = CONSULT_MAILBOX, CONSULT_INSIDE, CONSULT_TOOL_DIR

    def env_names(self) -> list[str]:
        return _adding(self.inner.env_names(), "MCP_TOOL_TIMEOUT")

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        return _at_least(self.inner.env_values(secrets), 180000)  # ms: the adviser gets 120 s


class WithSandboxTool(_MailboxTool):
    """run_in_sandbox (sandbox_mcp.py) for Neo, Trinity or a reviewer, on Claude Code or Codex, answered
    by Aura's server through S2's per-call microVM (sandbox_tool.py, docker-sandboxes-s3.md and -s4.md).
    Both clients wait CLIENT_TIMEOUT, and the script waits MAILBOX_WAIT, each from S2's call budget."""

    SCRIPT, FOLDER, SERVER = SANDBOX_MCP, "sandbox-tool", "aura-sandbox"
    MAILBOX_NAME, INSIDE, TOOL_DIR = SANDBOX_MAILBOX, SANDBOX_INSIDE, SANDBOX_TOOL_DIR

    def __init__(self, inner: Engine, pulls: bool = False):
        """`pulls`: Neo's run (S5). The script then offers `image`, which his bridge alone accepts."""
        super().__init__(inner)
        self.pulls = pulls

    def _pulls(self) -> dict[str, str]:
        return {"AURA_SANDBOX_PULLS": "1"} if self.pulls else {}

    @staticmethod
    def _waits() -> tuple[int, int]:
        """(the client's limit, the script's wait) in seconds, each from S2's call budget."""
        # Imported here: sandbox_tool imports this module.
        from aura.sandbox_tool import CLIENT_TIMEOUT, MAILBOX_WAIT

        return int(CLIENT_TIMEOUT), int(MAILBOX_WAIT)

    def codex(self) -> tuple[int, dict[str, str]]:
        client, wait = self._waits()
        return client, {"AURA_SANDBOX_WAIT": str(wait), **self._pulls()}

    def env_names(self) -> list[str]:
        return _adding(self.inner.env_names(), "MCP_TOOL_TIMEOUT", "AURA_SANDBOX_WAIT", *self._pulls())

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        client, wait = self._waits()
        return {**_at_least(self.inner.env_values(secrets), client * 1000), "AURA_SANDBOX_WAIT": str(wait),
                **self._pulls()}


class WithSkillTool:
    """run_skill (skill_mcp.py) on Claude Code (R13, skills-in-containers-design.md). Each crew member
    in `roles` (its slug -> the skills its role may run) gets its own inline MCP server in its subagent
    definition, so only that subagent has it. `own` (a slug and its skills) is the run's own actor:
    Create in his turn. Its server is in the session's MCP configuration, and since a subagent inherits
    the session's MCP tools, every crew definition withholds it. Each actor has its own mailbox:
    requests it can write, responses it can only read. Aura's server binds the actor to the mailbox
    (skill_tool.SkillBridge) and never takes it from the server's name alone. No skill folder, skill
    image or Docker socket enters the container."""

    def __init__(self, inner, roles: dict[str, tuple[str, ...]], own: tuple[str, tuple[str, ...]] | None = None):
        self.inner, self.roles = inner, dict(roles)
        self.own = (own[0], tuple(own[1])) if own is not None and own[1] else None  # no skills: no server

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    @staticmethod
    def _waits() -> tuple[int, int]:
        """(the client's limit, the script's wait) in seconds."""
        # Imported here: skill_tool imports the server side (skills, sandbox_tool).
        from aura.skill_tool import CLIENT_TIMEOUT, MAILBOX_WAIT

        return int(CLIENT_TIMEOUT), int(MAILBOX_WAIT)

    def _slugs(self) -> list[str]:
        """Every actor with a mailbox: the crew in `roles`, then the run's own."""
        return [*sorted(self.roles), *([self.own[0]] if self.own is not None else [])]

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        mounts = [*self.inner.mounts(run_dir), (run_dir / "skill-tool", f"{SKILL_TOOL_DIR}:ro")]
        for slug in self._slugs():
            mounts += [(run_dir / SKILL_MAILBOX / slug / "requests", f"{SKILL_INSIDE}/{slug}/requests"),
                       (run_dir / SKILL_MAILBOX / slug / "responses", f"{SKILL_INSIDE}/{slug}/responses:ro")]
        return mounts

    def prepare(self, run_dir: Path) -> None:
        self.inner.prepare(run_dir)
        folder = run_dir / "skill-tool"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        shutil.copyfile(SKILL_MCP, folder / SKILL_MCP.name)
        for slug in self._slugs():  # the bridges make them fresh; they must exist to mount
            for name in ("requests", "responses"):
                (run_dir / SKILL_MAILBOX / slug / name).mkdir(parents=True, exist_ok=True)

    def finish(self, run_dir: Path) -> None:
        shutil.rmtree(run_dir / "skill-tool", ignore_errors=True)
        self.inner.finish(run_dir)

    def _server(self, slug: str, skills: tuple[str, ...]) -> dict[str, Any]:
        _, wait = self._waits()
        return {"command": "python3", "args": [f"{SKILL_TOOL_DIR}/{SKILL_MCP.name}"],
                "env": {"AURA_SKILL_MAILBOX": f"{SKILL_INSIDE}/{slug}", "AURA_SKILL_WAIT": str(wait),
                        "AURA_SKILL_NAMES": ",".join(skills)}}

    def command(self, budget_usd: float) -> list[str]:
        argv = self.inner.command(budget_usd)
        if argv[0] == "codex" and self.own is not None:  # one actor, one mailbox: Codex has no crew
            server, settings = f"{SKILL_SERVER}{self.own[0]}", self._server(*self.own)
            argv[-1:-1] = ["-c", f'mcp_servers.{server}.command="{settings["command"]}"',
                           "-c", f'mcp_servers.{server}.args=["{settings["args"][0]}"]',
                           "-c", f"mcp_servers.{server}.tool_timeout_sec={self._waits()[0]}",
                           *_codex_env(server, settings["env"])]
        if argv[0] != "claude":
            return argv
        mine = f"mcp__{SKILL_SERVER}{self.own[0]}" if self.own is not None else ""
        if "--agents" in argv:  # the crew exists only on Claude Code with a crew
            at = argv.index("--agents") + 1
            agents = json.loads(argv[at])
            for slug, skills in sorted(self.roles.items()):
                if slug not in agents or not skills:
                    continue
                server = f"{SKILL_SERVER}{slug}"
                agents[slug]["mcpServers"] = [{server: {"type": "stdio", **self._server(slug, skills)}}]
                argv.insert(argv.index("--allowedTools") + 1, f"mcp__{server}")
            if mine:  # a subagent inherits the session's MCP tools: every one of them is told to do without
                for agent in agents.values():
                    agent["disallowedTools"] = _adding(list(agent.get("disallowedTools") or []), mine)
            argv[argv.index("--agents") + 1] = json.dumps(agents, separators=(",", ":"))
        if self.own is not None:
            at = argv.index("--mcp-config") + 1
            config = json.loads(argv[at])
            config.setdefault("mcpServers", {})[f"{SKILL_SERVER}{self.own[0]}"] = self._server(*self.own)
            argv[at] = json.dumps(config)
            argv.insert(argv.index("--allowedTools") + 1, mine)
        return argv

    def env_names(self) -> list[str]:
        return _adding(self.inner.env_names(), "MCP_TOOL_TIMEOUT")

    def env_values(self, secrets: Secrets) -> dict[str, str]:
        client, _ = self._waits()
        return _at_least(self.inner.env_values(secrets), client * 1000)


def base_engine(engine):
    """The engine under any wrappers (WithNotes, WithDecideTool, WithWebTools, WithConsultTool, WithSandboxTool)."""
    while (inner := getattr(engine, "inner", None)) is not None:
        engine = inner
    return engine


class WithNotes:
    """An engine whose run can write to the session's notes folder. The folder outlives the turn: the
    server reads notes.md into the next prompt, and reads blocked.md once when the turn ends."""

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        return [*self.inner.mounts(run_dir), (run_dir / NOTES_FOLDER, NOTES_INSIDE)]

    def prepare(self, run_dir: Path) -> None:
        self.inner.prepare(run_dir)
        folder = run_dir / NOTES_FOLDER
        if folder.is_symlink():
            folder.unlink()
        folder.mkdir(parents=True, exist_ok=True)


class WithDecideTool:
    """An engine whose run gets the `aura-neo` MCP server (decide_mcp.py): Neo's decide_changes, for a
    session whose belief level is above Low. The tool only writes his decision into the run's decide
    folder; the server reads it when the turn ends and applies it only if the level allows it
    (neo_belief.py). Everything else is the wrapped engine's."""

    def __init__(self, inner, level: str):
        self.inner, self.level = inner, level

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def mounts(self, run_dir: Path) -> list[tuple[Path, str]]:
        return [*self.inner.mounts(run_dir), (run_dir / "decide-tool", f"{DECIDE_TOOL_DIR}:ro"),
                (run_dir / DECIDE_FOLDER, DECIDE_INSIDE)]

    def prepare(self, run_dir: Path) -> None:
        self.inner.prepare(run_dir)
        folder = run_dir / "decide-tool"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        shutil.copyfile(DECIDE_MCP, folder / "decide_mcp.py")
        (run_dir / DECIDE_FOLDER).mkdir(parents=True, exist_ok=True)  # the server cleared it before the turn

    def finish(self, run_dir: Path) -> None:
        shutil.rmtree(run_dir / "decide-tool", ignore_errors=True)  # the decision stays for the server
        self.inner.finish(run_dir)

    def command(self, budget_usd: float) -> list[str]:
        argv = self.inner.command(budget_usd)
        tool = f"{DECIDE_TOOL_DIR}/decide_mcp.py"
        env = {"AURA_NEO_BELIEF": self.level, "AURA_DECIDE_DIR": DECIDE_INSIDE}
        if argv[0] == "claude":
            at = argv.index("--mcp-config") + 1
            config = json.loads(argv[at])
            config.setdefault("mcpServers", {})["aura-neo"] = {"command": "python3", "args": [tool], "env": env}
            argv[at] = json.dumps(config)
            argv.insert(argv.index("--allowedTools") + 1, "mcp__aura-neo")
        elif argv[0] == "codex":
            argv[-1:-1] = ["-c", 'mcp_servers.aura-neo.command="python3"',
                           "-c", f'mcp_servers.aura-neo.args=["{tool}"]',
                           *_codex_env("aura-neo", env)]  # fixed names and levels only
        return argv
