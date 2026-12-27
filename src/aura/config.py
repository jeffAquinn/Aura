"""Runtime configuration, read from the environment (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from aura import platform_paths

PROJECT_DIR = Path(__file__).resolve().parents[2]  # the repository: src/aura/config.py -> ../..
# Where Homebrew puts llama.cpp's server (Apple silicon first). The app's PATH has neither.
LLAMA_SERVER = next((p for p in ("/opt/homebrew/bin/llama-server", "/usr/local/bin/llama-server")
                     if Path(p).is_file()), "/opt/homebrew/bin/llama-server")
MLX_SERVER = next((p for p in ("/opt/homebrew/bin/mlx_lm.server", "/usr/local/bin/mlx_lm.server")
                   if Path(p).is_file()), "/opt/homebrew/bin/mlx_lm.server")
OMLX_CLI = next((p for p in ("/opt/homebrew/bin/omlx", "/usr/local/bin/omlx", "~/.omlx/bin/omlx")
                 if Path(p).expanduser().is_file()), "/opt/homebrew/bin/omlx")

HUGGINGFACE_DIR = Path("~/.cache/huggingface").expanduser()

def _auto_or_int(raw: str) -> int | None:
    """"auto" or empty: None (worked out at run time). A number: that number."""
    raw = raw.strip().lower()
    return None if raw in ("", "auto") else int(raw)


def _number(raw: str, default: float, least: float) -> float:
    """A setting that must never stop the server from starting: blank or unreadable is the default."""
    try:
        return max(least, float(str(raw).strip()))
    except ValueError:
        return float(default)


@dataclass(frozen=True)
class Settings:
    # Any OpenAI-compatible endpoint: Ollama, LM Studio, vLLM, a hosted API, ...
    base_url: str = "http://localhost:11434/v1"
    api_key: str = "ollama"  # Ollama ignores the key, but the client requires one.
    model: str = "gemma4:26b"
    # llama.cpp's llama-server, which Aura starts for a llama.cpp model and stops again
    # (aura.llama_server). Only on this Mac: the URL must be a 127.0.0.1/localhost one.
    llamacpp_url: str = "http://127.0.0.1:8080/v1"
    mlx_url: str = "http://127.0.0.1:8081/v1"
    omlx_url: str = "http://127.0.0.1:8000/v1"
    # The llama.cpp models: every .gguf file in this folder (and below), named by its file name.
    llamacpp_models_dir: Path = Path("~/models").expanduser()
    llama_server: str = LLAMA_SERVER  # the program Aura runs; never one a model or skill names
    mlx_server: str = MLX_SERVER
    omlx_cli: str = OMLX_CLI
    omlx_models_dir: Path = Path("~/.omlx/models").expanduser()
    omlx_cache_dir: Path = Path("~/.omlx/cache").expanduser()
    # oMLX's own default is 100 GB of prompt cache on disk (2026-12-04: it reached 103 GB).
    omlx_cache_max_size: str = "20GB"
    # Hugging Face's folder (HF_HOME): models in hub/ are kept; only its download cache is cleared.
    huggingface_dir: Path = HUGGINGFACE_DIR  # or HF_HOME (from_env)
    # Keep oMLX guarded while allowing large MLX models to fit on the target 24 GB Mac.
    # Override with AURA_OMLX_MEMORY_GUARD=balanced or safe when other apps need more headroom.
    omlx_memory_guard: str = "aggressive"
    # oMLX's context and reply length are worked out per model (context-budgeting-design.md, B10):
    # models differ too much for one number. A number set here is a cap for every oMLX model.
    omlx_context_tokens: int | None = None  # None ("auto"): worked out per model (brain._omlx_budget); a number is a cap
    omlx_max_reply_tokens: int | None = None  # None: a share of the window, as for every local model
    # "none" | "low" | "medium" | "high"; None omits the parameter for servers that reject it.
    reasoning_effort: str | None = "none"
    # Ollama's context window. None ("auto", the default): Aura reads the window Ollama allocated
    # (`ollama ps`), remembers it per model, and falls back to a small one when it can't tell
    # (context_capacity.py). A number is a cap, as before: Ollama silently drops the oldest
    # messages past its window, so Aura compacts its memory before reaching it.
    context_tokens: int | None = None
    # llama-server's window, which Aura sets itself (-c); Aura's memory budget for llama.cpp models.
    # None ("auto"): worked out per model from its GGUF header and this Mac's memory
    # (llama_server.llama_window). A number is used for every model that has none of its own.
    llamacpp_context_tokens: int | None = None
    # How long a local model (Ollama's, or llama-server's) stays loaded after a turn. Aura does
    # not preload models simply because its panel is visible.
    model_keep_alive: str = "10m"
    # The most one model call may generate. Without a cap, a model stuck in a loop never stops:
    # Ollama shifts its context and keeps going (seen in a live test: one call ran 23 minutes).
    # None ("auto", the default): a local model's reply may be a quarter of its window, since
    # models and runtimes differ too much for one number. A number is a cap (and a cloud model's
    # reply length); a local reply is never more than half the window.
    max_reply_tokens: int | None = None
    # The last check before each local model call: the request and a reply must fit the window
    # (middleware.RequestFit). Off only for tests that size a conversation against a tiny window.
    fit_requests: bool = True
    # The path guides itself (guided-path-design.md): code finishes a plan step when its tool returns and
    # its check passes, and only the current step's tools are shown while a plan runs. Off only for
    # tests of the older, model-driven steps.
    guided_path: bool = True
    intent_mode: str = "off"
    # Create (create-process-review.md, C1): after the user's message, how many more turns the server may
    # start itself when its own evidence says the next move is Neo's, and for how long. 0 turns it off.
    create_auto_turns: int = 3
    create_auto_seconds: float = 1200.0
    # Creative Process path planning is on by default; T8 will expose the app toggle.
    creative_process: bool = True
    # A plan only when the user asks for one: /plan, "Plan:" or plain words (the user, 2026-12-21). Off: the
    # local planner also plans work that looks like several steps. Aura's instructions stay the same.
    plans_on_request: bool = True
    # Complex work agrees on success before it starts, and a vague request gets one question about its aim
    # (resolution-design.md, S3 and S4). Off only for tests of plans from before it.
    success_agreement: bool = True
    # Neo's run_in_sandbox tool (docker-sandboxes-s3.md). Off until all three hold: S2's live release gate
    # has passed and its evidence (docker-sandboxes-s2-live.md) is reviewed by Aura; S6's Check again
    # button works; and the user agrees. The switch is the user's: code doesn't enforce the three.
    sandbox_tool: bool = False
    # The crew's run_skill tool on Claude Code (R13, skills-in-containers-design.md). Off until a live crew
    # run with it on has been reviewed by Aura and the user agrees.
    skill_tool: bool = False
    # The same tool for Create himself, Trinity in a reply and each reviewer in his run, on Claude Code or Codex
    # (rollout step 2): AURA_SKILL_TOOL=all. `on` stays the crew alone, so nobody who turned the crew's tool on
    # gets the wider one without choosing it. Never on without skill_tool.
    skill_tool_all: bool = False
    skill_match_wait: float = 10.0  # seconds a run_skill request waits for its own actor's stream call

    # The only folder Aura's file tools can touch. Created on startup if missing.
    vault_dir: Path = platform_paths.vault_dir()
    # Web search: Tavily when a key is set, otherwise (or on Tavily errors) DuckDuckGo. The key
    # belongs in the Keychain (Settings → Keys), which wins; this is only a legacy fallback.
    tavily_api_key: str | None = None
    # Code interpreter: one disposable Docker container per run.
    sandbox_image: str = "aura-sandbox:1"
    sandbox_timeout: float = 30.0
    # Aura's own settings: persona.json (+ history) and voice.json.
    data_dir: Path = platform_paths.data_dir()
    # The read-only source checkout Aura runs from.  Its source is used to start the server and
    # run regressions, but Aura never deploys skills or writes Git state here.
    project_dir: Path = PROJECT_DIR
    # The Developer's scratch workspaces: outside the repository, so an engine never sees Aura's code.
    dev_dir: Path = platform_paths.cache_dir() / "dev"
    # Append-only record of approvals, file changes, code runs and blocked paths. Kept
    # outside the vault so Aura's own tools cannot alter it.
    audit_log: Path = platform_paths.log_dir() / "actions.jsonl"

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        d = cls()
        env = os.getenv
        return cls(
            base_url=env("AURA_BASE_URL", d.base_url),
            api_key=env("AURA_API_KEY", d.api_key),
            model=env("AURA_MODEL", d.model),
            llamacpp_url=env("AURA_LLAMACPP_URL", d.llamacpp_url),
            mlx_url=env("AURA_MLX_URL", d.mlx_url),
            omlx_url=env("AURA_OMLX_URL", d.omlx_url),
            llamacpp_models_dir=Path(env("AURA_LLAMACPP_MODELS_DIR", str(d.llamacpp_models_dir))).expanduser(),
            llama_server=env("AURA_LLAMA_SERVER", d.llama_server),
            mlx_server=env("AURA_MLX_SERVER", d.mlx_server),
            omlx_cli=env("AURA_OMLX_CLI", d.omlx_cli),
            omlx_models_dir=Path(env("AURA_OMLX_MODELS_DIR", str(d.omlx_models_dir))).expanduser(),
            omlx_cache_dir=Path(env("AURA_OMLX_CACHE_DIR", str(d.omlx_cache_dir))).expanduser(),
            omlx_cache_max_size=env("AURA_OMLX_CACHE_MAX_SIZE", d.omlx_cache_max_size).strip() or d.omlx_cache_max_size,
            huggingface_dir=Path(env("AURA_HUGGINGFACE_DIR", os.environ.get("HF_HOME") or str(d.huggingface_dir))).expanduser(),
            omlx_memory_guard=env("AURA_OMLX_MEMORY_GUARD", d.omlx_memory_guard).strip().lower() or d.omlx_memory_guard,
            omlx_context_tokens=_auto_or_int(env("AURA_OMLX_CONTEXT_TOKENS", "auto")),
            omlx_max_reply_tokens=_auto_or_int(env("AURA_OMLX_MAX_REPLY_TOKENS", "auto")),
            reasoning_effort=env("AURA_REASONING_EFFORT", d.reasoning_effort) or None,
            context_tokens=_auto_or_int(env("AURA_CONTEXT_TOKENS", "auto")),
            llamacpp_context_tokens=_auto_or_int(env("AURA_LLAMACPP_CONTEXT_TOKENS", "auto")),
            model_keep_alive=env("AURA_MODEL_KEEP_ALIVE", d.model_keep_alive),
            max_reply_tokens=_auto_or_int(env("AURA_MAX_REPLY_TOKENS", "auto")),
            fit_requests=env("AURA_FIT_REQUESTS", "on").strip().lower() not in {"0", "false", "no", "off"},
            create_auto_turns=int(_number(env("AURA_CREATE_AUTO_TURNS", ""), d.create_auto_turns, 0)),
            create_auto_seconds=_number(env("AURA_CREATE_AUTO_SECONDS", ""), d.create_auto_seconds, 60),
            guided_path=env("AURA_GUIDED_PATH", "on").strip().lower() not in {"0", "false", "no", "off"},
            intent_mode=env("AURA_INTENT_MODE", "off").strip().lower(),
            success_agreement=env("AURA_SUCCESS_AGREEMENT", "on").strip().lower() not in {"0", "false", "no", "off"},
            plans_on_request=env("AURA_PLANS_ON_REQUEST", "on").strip().lower() not in {"0", "false", "no", "off"},
            creative_process=env("AURA_CREATIVE_PROCESS", str(d.creative_process)).strip().lower()
            not in {"0", "false", "no", "off"},
            sandbox_tool=env("AURA_SANDBOX_TOOL", "off").strip().lower() in {"1", "true", "yes", "on"},
            skill_tool=env("AURA_SKILL_TOOL", "off").strip().lower() in {"1", "true", "yes", "on", "all"},
            skill_tool_all=env("AURA_SKILL_TOOL", "off").strip().lower() == "all",
            skill_match_wait=min(_number(env("AURA_SKILL_MATCH_WAIT", "10"), 10.0, 1.0), 60.0),
            vault_dir=Path(env("AURA_VAULT_DIR", str(d.vault_dir))).expanduser(),
            tavily_api_key=env("TAVILY_API_KEY") or None,
            sandbox_image=env("AURA_SANDBOX_IMAGE", d.sandbox_image),
            sandbox_timeout=float(env("AURA_SANDBOX_TIMEOUT", d.sandbox_timeout)),
            data_dir=Path(env("AURA_DATA_DIR", str(d.data_dir))).expanduser(),
            project_dir=Path(env("AURA_PROJECT_DIR", str(d.project_dir))).expanduser(),
            dev_dir=Path(env("AURA_DEV_DIR", str(d.dev_dir))).expanduser(),
            audit_log=Path(env("AURA_AUDIT_LOG", str(d.audit_log))).expanduser(),
        )

    @property
    def skills_dir(self) -> Path:
        """The live skill registry, owned by the user's Vault sandbox.

        Keeping executable skill content here means every install, update and uninstall is local
        to this user.  The source checkout remains a read-only application source and is never
        modified or committed by Aura.
        """
        return self.project_sandbox_dir / "skills"

    @property
    def skills_inbox(self) -> Path:
        """Where new skills wait to be proposed: inside the vault, easy to drop into with Finder."""
        return self.vault_dir / "Skills Inbox"

    @property
    def workstation_dir(self) -> Path:
        """User-owned workspace for non-executable agent candidates and recognized manifests."""
        return self.vault_dir / "Workstation"

    @property
    def agents_dir(self) -> Path:
        return self.workstation_dir / "Agents"

    @property
    def agents_inbox(self) -> Path:
        return self.workstation_dir / "Agent Inbox"

    @property
    def retired_agents_dir(self) -> Path:
        """Read-only archive location for retired recognition records."""
        return self.workstation_dir / "Retired Agents"

    @property
    def agent_lifecycle_log(self) -> Path:
        """Append-only lifecycle evidence; never a place for credentials or free-form secrets."""
        return self.workstation_dir / "Agent_Lifecycle.jsonl"

    @property
    def project_sandbox_dir(self) -> Path:
        """The one-time, editable project copy inside the user's vault.

        It deliberately has the same name as the source root (normally ``Aura``), but it is not a
        worktree and has no Git metadata.  Nothing in the app writes from this path back to
        ``project_dir``.
        """
        return self.vault_dir / self.project_dir.expanduser().resolve().name

    def start_problem(self) -> str | None:
        """Why Aura can't start with these places on this system, in words for the person starting
        it, or None. Asked by every command that builds the Vault's writers, before anything is made
        or written (the server, the terminal chat, Moments, Synthesis, Agency): off the Mac the Vault,
        the data folder (the security storage with it), the audit log's folder and the Developer's
        workspaces must be on the distro's own disk, and Aura's keys in a store Aura names (the
        Windows design, phase W0). Always None on the Mac. A script that builds these by itself
        doesn't pass here: scripts/ are the developer's tools, run with scratch folders."""
        from aura.secrets import backend_problem

        return self.places_problem() or backend_problem()

    def places_problem(self) -> str | None:
        """The half of `start_problem` that is about where things are kept, for a command that uses
        no key of Aura's: the owner command (holds.main), which off the Mac is run from a terminal,
        where the app's store for keys can't be reached and isn't needed."""
        for what, place in (("The Vault", self.vault_dir), ("Aura's data folder", self.data_dir),
                            ("Aura's audit log", self.audit_log.parent), ("The Developer's workspace folder", self.dev_dir)):
            if problem := platform_paths.disk_problem(place, what):
                return problem
        # What Aura removes goes beside the Vault there: on its disk, in a folder Aura can make and keep.
        return platform_paths.removed_problem(self.vault_dir)

    @property
    def staging_dir(self) -> Path:
        """Short-lived audit staging, also contained entirely in the Vault."""
        return self.vault_dir / "Audit_Staging"
