"""Aura Server: Aura's brain over local HTTP + Server-Sent Events, for the macOS app.

localhost is not a trust boundary (any web page can send requests to 127.0.0.1), so every
request must carry the per-launch token, address 127.0.0.1/localhost in its Host header (blocks
DNS rebinding), and POST JSON (forces a CORS preflight, which always fails: no CORS headers).

The app runs `uv run aura-server` and writes the token as the first line of stdin; the server
exits when stdin closes, i.e. when the app quits or crashes. Manual runs: set AURA_SERVER_TOKEN.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol
from urllib.parse import unquote, urlsplit

import anyio
import httpx
import openai
import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from aura import changes, disk_caches, lineage, neo_blueprints, sandbox_inputs
from aura.agents import AgentError
from aura.audit import acting_as, asked_by, asked_by_actor
from aura.brain import (
    CHAT_INPUT_TRANSPORT_MAX_CHARS,
    STOPPED_BY_HOLD,
    ApprovalNeeded,
    Aura,
    Event,
    InputLimitError,
    StaleApproval,
    Status,
    build_model,
)
from aura.broadcast import TurnBroadcast, TurnView, frame
from aura.capabilities import select as select_capabilities
from aura.chat_skills import PATTERN_ONLY, without_commands
from aura.chat_skills import command as skill_command
from aura.chats import ChatArchive, ChatOnHold
from aura.chats import guard_for as chat_guard
from aura.citations import verify_citations
from aura.citations import warning as citation_warning
from aura.concepts import ConceptError
from aura.config import Settings
from aura.connections import ConnectionsError
from aura.connections.mcp_host import CREDENTIAL
from aura.developer.workflow import DeveloperError
from aura.display_names import names
from aura.goal_chain import asked_line
from aura.governor.continuous import DEEP
from aura.governor.workshop import DecisionNotRecorded, WorkshopError
from aura.hol import HolError, HolManager
from aura.hol_agent import FilesChanged, HolAgent, HolAgentError, ShipRefused
from aura.hol_terminal import HolTerminal, HolTerminalError
from aura.holds import REFUSAL as HOLD_REFUSAL
from aura.lifecycle import Lifecycle, Turn
from aura.llama_server import (
    LlamaServer,
    LocalModelError,
    gguf_bytes,
    gguf_models,
    keep_alive_seconds,
    llama_window,
    llamacpp_models,
)
from aura.local_server import LocalModelServer
from aura.masking import PATTERNS_ONLY, Masker
from aura.mlx_server import MlxServerError, mlx_models
from aura.model_advice import TaskOverride
from aura.model_routing import (
    LOCAL_HOSTS,
    LOCAL_PROVIDERS,
    ROLES,
    ModelChoice,
    ModelRouting,
    Provider,
    SleepMode,
    infer_role,
    local_root,
    valid_model_name,
)
from aura.moments.review import Decision as MomentDecision
from aura.moments.review import Review as MomentReview
from aura.neo_belief import ACTOR_HEADER, is_neo, neo_card_refusal, neo_refusal
from aura.neo_belief import SERVERS as NEO_SERVERS
from aura.omlx_memory import server_refusal_message
from aura.omlx_server import OmlxServerError, omlx_models
from aura.outcomes import counts as outcome_counts
from aura.permissions import Refused as PermissionRefused
from aura.persona import TRINITY_PERSONA
from aura.personal_data import personal
from aura.personal_data import refusal as personal_refusal
from aura.progress import Progress
from aura.resolution import ResolutionError
from aura.scout import ScoutError
from aura.secrets import GONE, KEYS, LEFT, SecretError, connection_token
from aura.secrets import backend_notice as secrets_backend_notice
from aura.ship_records import prepush_report
from aura.skills import SkillError
from aura.speech import Kokoro, SpeechUnavailable
from aura.tools import vault_map
from aura.tools.sandbox import cleanup_aura_docker, find_docker
from aura.tools.vault import SCRATCH, StaleWriteError, VaultError
from aura.trinity_agent import TrinityAgent, TrinityError
from aura.vault_git import LOCAL_ONLY, VaultRepo
from aura.voice import VoiceError

KEEP_ALIVE = "10m"
MIN_TOKEN_CHARS = 32
log = logging.getLogger("aura.server")
HISTORY_LOG = "vault-history"  # Neo_Logs folder for Dozer's pre-push checks (not tied to one session)


# ── Smart-Warm ──────────────────────────────────────────────────────────────────────────────


class Keeper(Protocol):
    def loaded(self) -> bool | None: ...
    def warm_soon(self) -> None: ...
    def cancel(self) -> None: ...


class ModelKeeper:
    """Keeps a model briefly after a real turn, then lets Ollama release its memory.

    Uses Ollama's native API beside the OpenAI-compatible base URL. Aura never calls ``warm`` at
    launch or when its panel opens: a 26B model can reserve most of a small Mac's unified memory.
    Every call after a completed turn restarts the configurable idle timer. With a non-Ollama
    backend, every call is a harmless no-op."""

    # Native warm-ups use a real (albeit empty) Ollama generation. Multiple callers can request
    # one at once when a turn ends while a manual warm-up or model transition is still in flight.
    # Only identical residency requests may merge: Sleep Mode's ``-1`` policy must never be
    # collapsed into the ordinary finite keep-alive for the same model.
    _warming: set[tuple[str, str, str | int]] = set()
    _warming_lock = threading.Lock()

    def __init__(self, base_url: str, model: str, keep_alive: str | int = KEEP_ALIVE):
        root = base_url.rstrip("/")
        self.url = root.removesuffix("/v1")
        self.model = model
        self.keep_alive = keep_alive

    def loaded(self) -> bool | None:
        """Is the model in memory? None if the backend can't tell us (not Ollama, or down)."""
        try:
            r = httpx.get(f"{self.url}/api/ps", timeout=2)
            r.raise_for_status()
            names = [(m.get("name"), m.get("model")) for m in r.json().get("models", [])]
            return any(self.model in pair for pair in names)
        except (httpx.HTTPError, ValueError):
            return None

    def warm(self) -> bool:
        """Load the model if needed and restart its keep-alive timer."""
        try:
            r = httpx.post(
                f"{self.url}/api/generate",
                # An empty non-streaming request is Ollama's documented pre-load operation.
                json={"model": self.model, "prompt": "", "stream": False, "keep_alive": self.keep_alive},
                timeout=180,
            )
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    def warm_soon(self) -> None:
        key = (self.url, self.model, self.keep_alive)
        with self._warming_lock:
            if key in self._warming:
                return
            self._warming.add(key)

        def warm_once() -> None:
            try:
                self.warm()
            finally:
                with self._warming_lock:
                    self._warming.discard(key)

        threading.Thread(target=warm_once, daemon=True).start()

    def cancel(self) -> None:
        """Ollama requests are cancelled by the agent client; there is no local daemon to stop."""
        return


class ActiveModelKeeper:
    """Apply Ollama's memory lifecycle only when Aura's selected role is local."""

    def __init__(self, aura: Aura):
        self.aura = aura

    def _local(self) -> ModelKeeper | None:
        choice = self.aura.active_model
        if choice.provider != "ollama":
            return None
        s = self.aura.settings
        return ModelKeeper(s.base_url, choice.model, s.model_keep_alive)

    def loaded(self) -> bool | None:
        if self.aura.active_model.provider in ("llamacpp", "mlx", "omlx"):
            # Aura's own llama-server: loaded, or not (it starts on the next turn, as an idle
            # Ollama model loads). None when Aura can't run it: no llama-server, or no model file.
            server = self.aura.toolbox.local_server
            model = self.aura.active_model.model
            if server is None:
                return None
            if server.loaded(model):
                return True
            return False if model in server.models() else None
        local = self._local()
        return local.loaded() if local else None

    def warm_soon(self) -> None:
        if self.aura.active_model.provider in ("llamacpp", "mlx", "omlx") and self.aura.toolbox.local_server is not None:
            self.aura.toolbox.local_server.touch()  # a turn ended: its idle time starts again
            return
        local = self._local()
        if local:
            local.warm_soon()

    def cancel(self) -> None:
        """Abort an in-flight llama.cpp request by stopping its serving process.

        llama-server performs prompt prefill before emitting a token, so Aura's token callback
        cannot observe Stop during that phase. Stopping only the active llama.cpp server closes
        the upstream request; the next turn prepares the selected model again. Ollama, MLX and
        oMLX keep their existing cancellation paths for now.
        """
        if self.aura.active_model.provider == "llamacpp" and self.aura.toolbox.local_server is not None:
            self.aura.toolbox.local_server.llama.stop("turn cancelled")


# ── local Ollama model management ────────────────────────────────────────────────────────────


class OllamaModelError(RuntimeError):
    """Ollama cannot safely list or download a local model right now."""


OLLAMA_MODEL_ALIASES = {
    "qwen3-coder-30b-a3b": "qwen3-coder:30b",
}


def ollama_model_tag(model: str) -> str:
    """Accept a common display name while sending Ollama its canonical model tag."""
    cleaned = model.strip()
    return OLLAMA_MODEL_ALIASES.get(cleaned.casefold(), cleaned)


def _ollama_executable() -> str | None:
    return shutil.which("ollama") or next((p for p in ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama")
                                             if Path(p).is_file()), None)


def _ollama_is_running(settings: Settings) -> bool:
    try:
        # `/api/tags` is available across Ollama releases and is the same endpoint used to
        # refresh the model catalog after a download.  Keeping the probe on that endpoint also
        # avoids a version-specific health check while the daemon is starting.
        response = httpx.get(f"{ollama_root(settings)}/api/tags", timeout=2)
        return response.is_success
    except (OllamaModelError, httpx.HTTPError):
        return False


def _start_ollama_for_download(settings: Settings) -> subprocess.Popen[bytes] | None:
    """Start a temporary Ollama daemon only when the user requested a download and none is running."""
    if _ollama_is_running(settings):
        return None
    executable = _ollama_executable()
    if executable is None:
        raise OllamaModelError("Ollama is not installed. Install Ollama, then try the download again.")
    process = subprocess.Popen([executable, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _ollama_is_running(settings):
            return process
        if process.poll() is not None:
            break
        time.sleep(0.25)
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
    raise OllamaModelError("Ollama could not start its local daemon for the download.")


def _stop_temporary_ollama(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


class CloudModelError(RuntimeError):
    """A cloud provider did not return a model catalog Aura can safely use."""


class CloudModelAvailability:
    """Remember a cloud model's temporary account-capacity failure without storing credentials.

    Provider model catalogs say which IDs an account can see; they do not expose account credit,
    subscription token windows, or per-model rate limits.  A real capacity refusal is therefore
    the only trustworthy signal.  Remembering it avoids repeatedly selecting a model that just
    refused a turn, while the short expiry lets Auto recover after the provider's reset window.
    """

    _DEFAULT_RETRY_SECONDS = 60 * 60
    _MAX_RETRY_SECONDS = 12 * 60 * 60

    def __init__(self, settings: Settings):
        self.path = settings.data_dir / "cloud_model_availability.json"
        self._lock = threading.RLock()

    def unavailable_models(self) -> set[str]:
        with self._lock:
            entries = self._load()
            now = time.time()
            active = {model for model, until in entries.items() if until > now}
            if len(active) != len(entries):
                self._save({model: until for model, until in entries.items() if until > now})
            return active

    def record_capacity_refusal(self, choice: ModelChoice, error: Exception) -> int:
        """Mark a model unavailable through the provider's retry window and return its TTL."""
        retry = self._retry_after(error)
        with self._lock:
            entries = self._load()
            entries[choice.model] = time.time() + retry
            self._save(entries)
        return retry

    def _load(self) -> dict[str, float]:
        try:
            raw = json.loads(self.path.read_text())
            models = raw.get("anthropic", {}) if isinstance(raw, dict) else {}
            if not isinstance(models, dict):
                return {}
            return {
                ModelChoice("anthropic", str(model)).validate().model: float(until)
                for model, until in models.items()
                if isinstance(until, (int, float)) and float(until) > 0
            }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return {}

    def _save(self, entries: dict[str, float]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"anthropic": entries}, sort_keys=True) + "\n")
            temporary.replace(self.path)
        except OSError:
            # The cache is an availability improvement, never a reason to block a chat turn.
            log.warning("could not save cloud model availability", exc_info=True)

    def _retry_after(self, error: Exception) -> int:
        response = getattr(error, "response", None)
        headers = getattr(response, "headers", {}) if response is not None else {}
        try:
            value = float(headers.get("retry-after", self._DEFAULT_RETRY_SECONDS))
        except (AttributeError, TypeError, ValueError):
            value = self._DEFAULT_RETRY_SECONDS
        return max(60, min(round(value), self._MAX_RETRY_SECONDS))


def is_cloud_capacity_refusal(error: Exception) -> bool:
    """True only for provider responses that mean the account cannot use a cloud model now."""
    response = getattr(error, "response", None)
    status = getattr(error, "status_code", None) or getattr(response, "status_code", None)
    if status in (402, 429):
        return True
    detail = str(error).lower()
    return any(phrase in detail for phrase in (
        "credit balance", "insufficient credit", "billing", "quota", "rate limit",
        "rate_limit", "usage limit", "spend limit", "reached your limit",
    ))


def cloud_refusal_reason(error: Exception) -> str:
    """Why the provider refused, in plain words, for a refusal is_cloud_capacity_refusal recognises.
    Written here from the kind of refusal: the provider's own text never reaches the chat."""
    detail = str(error).lower()
    if any(phrase in detail for phrase in ("credit balance", "insufficient credit", "billing")):
        return ("the API account's credit balance is too low. Add credits under Plans & Billing in the Anthropic "
                "Console, or pick another model")
    return "the account has reached a rate or usage limit. Wait a little, or pick another model"


def available_anthropic_models(api_key: str) -> list[str]:
    """Read the account-visible Claude catalog from Anthropic's documented Models API.

    This is called only by the person pressing Sync in Settings. The API key is sent directly to
    api.anthropic.com over TLS, is never included in a response, and the stored result contains
    only public model identifiers.
    """
    url = "https://api.anthropic.com/v1/models"
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "accept": "application/json"}
    models: set[str] = set()
    after_id: str | None = None
    try:
        # The API is paginated. A small hard limit prevents an unexpected remote response from
        # tying up Aura's local server indefinitely.
        for _ in range(10):
            params: dict[str, str | int] = {"limit": 100}
            if after_id:
                params["after_id"] = after_id
            response = httpx.get(url, headers=headers, params=params, timeout=20)
            response.raise_for_status()
            payload = response.json()
            rows = payload.get("data", []) if isinstance(payload, dict) else []
            if not isinstance(rows, list):
                raise CloudModelError("Anthropic returned an unexpected model list.")
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("id"), str):
                    # Reuse the strict model-name validation before this remote value reaches UI.
                    models.add(ModelChoice("anthropic", row["id"]).validate().model)
            if not isinstance(payload, dict) or not payload.get("has_more"):
                break
            next_id = payload.get("last_id")
            if not isinstance(next_id, str) or not next_id:
                raise CloudModelError("Anthropic returned an incomplete paginated model list.")
            after_id = next_id
        else:
            raise CloudModelError("Anthropic returned too many model-list pages.")
    except (httpx.HTTPError, ValueError, TypeError) as e:
        raise CloudModelError(f"Aura could not sync cloud models from Anthropic: {e}") from e
    if not models:
        raise CloudModelError("Anthropic did not return any usable cloud models for this API key.")
    return sorted(models)


def ollama_root(settings: Settings) -> str:
    """Return the native Ollama endpoint only for an explicitly local configured backend."""
    try:
        return local_root(settings.base_url)
    except ValueError:
        raise OllamaModelError("Local model downloads require Aura to use a local Ollama endpoint.") from None


def _valid(ms: Any, choice: ModelChoice, name: str, value: Any) -> bool:
    """Does one stored setting pass its checks? (A hand-edited bad value is left out, not saved again.)"""
    try:
        ms.validate(choice, {name: value})
        return True
    except ValueError:
        return False


def installed_ollama_models(settings: Settings) -> list[str]:
    """Names reported by Ollama; a failure leaves the picker usable with saved preferences."""
    try:
        listed = httpx.get(f"{ollama_root(settings)}/api/tags", timeout=2).json().get("models", [])
        return sorted({str(item.get("name")) for item in listed if item.get("name")})
    except (OllamaModelError, httpx.HTTPError, ValueError, TypeError):
        return []


def usable_ollama_models(settings: Settings) -> set[str]:
    """Installed local models only when the Ollama runtime can answer a readiness probe.

    ``/api/tags`` proves a model is on disk, not that the service can currently accept a turn.
    Automatic routing must distinguish those states so it can fail before opening an SSE turn
    rather than showing a permanently waking composer.
    """
    installed = set(installed_ollama_models(settings))
    if not installed:
        return set()
    try:
        response = httpx.get(f"{ollama_root(settings)}/api/ps", timeout=2)
        response.raise_for_status()
        if not isinstance(response.json(), dict):
            return set()
    except (OllamaModelError, httpx.HTTPError, ValueError, TypeError):
        return set()
    return installed


def usable_ollama_model_sizes(settings: Settings) -> dict[str, int]:
    """Usable local models and their on-disk sizes, for a short Developer follow-up.

    Ollama's tag listing is the only trustworthy source of a model's actual downloaded size.  A
    readiness probe still follows it: a model on disk is not useful when the local runtime cannot
    take a request.  Unknown sizes intentionally sort after known ones rather than guessing from
    a model's marketing name.
    """
    try:
        listed = httpx.get(f"{ollama_root(settings)}/api/tags", timeout=2).json().get("models", [])
        sizes: dict[str, int] = {}
        for item in listed:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            name = str(item["name"])
            try:
                ModelChoice("ollama", name).validate()
            except ValueError:
                continue
            size = item.get("size")
            sizes[name] = size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else 2**63 - 1
        if not sizes:
            return {}
        response = httpx.get(f"{ollama_root(settings)}/api/ps", timeout=2)
        response.raise_for_status()
        if not isinstance(response.json(), dict):
            return {}
        return sizes
    except (OllamaModelError, httpx.HTTPError, ValueError, TypeError):
        return {}


def smallest_usable_ollama_model(sizes: dict[str, int]) -> ModelChoice | None:
    """The smallest installed local model, breaking equal sizes by its stable name."""
    if not sizes:
        return None
    return ModelChoice("ollama", min(sizes, key=lambda name: (sizes[name], name)))


def loaded_ollama_models(settings: Settings) -> list[str]:
    """The models Ollama has in memory now (`ollama ps`); empty when it can't say."""
    try:
        response = httpx.get(f"{ollama_root(settings)}/api/ps", timeout=2)
        response.raise_for_status()
        names = {str(m.get("name") or m.get("model") or "") for m in response.json().get("models", [])}
        return sorted(name for name in names if name)
    except (OllamaModelError, httpx.HTTPError, ValueError, TypeError, AttributeError):
        return []


class IdleSleep:
    """After the idle time (AURA_MODEL_KEEP_ALIVE, 10 minutes) with nothing happening, free the
    Mac's memory: unload every model (Ollama's and llama-server's). With Sleep Mode on, its model
    is then loaded to stay resident; with it off, nothing stays loaded. The next activity (a
    message, an approval, a pick in the chat box, any running turn) returns the Sleep model to the
    ordinary idle lifetime, so it unloads like any model if it isn't used.

    Each effect is a callable, so the policy is tested without a real Ollama or llama-server."""

    def __init__(self, idle_after: float | None, busy: Callable[[], bool], sleep_mode: Callable[[], SleepMode],
                 loaded: Callable[[], list[str]], unload: Callable[[str], None], keep: Callable[[str], None],
                 release: Callable[[str], None], stop_llama: Callable[[str], None]):
        self.idle_after = idle_after
        self.busy, self.sleep_mode, self.loaded = busy, sleep_mode, loaded
        self.unload, self.keep, self.release, self.stop_llama = unload, keep, release, stop_llama
        self.last_active = time.monotonic()  # launching counts: the Startup model was just loaded
        self.asleep = False

    def active(self, now: float | None = None) -> None:
        """Something happened: the idle time starts again, and a resident Sleep model returns to
        the ordinary lifetime."""
        self.last_active = time.monotonic() if now is None else now
        if self.asleep:
            self.asleep = False
            sleep = self.sleep_mode()
            if sleep.enabled:
                self.release(sleep.model)

    def check(self, now: float | None = None) -> bool:
        """Go to sleep if Aura has been idle long enough. True when it just did."""
        now = time.monotonic() if now is None else now
        if self.busy():
            self.active(now)
            return False
        if self.idle_after is None or self.asleep or now - self.last_active < self.idle_after:
            return False
        sleep = self.sleep_mode()
        self.stop_llama("Aura was idle; Sleep Mode" if sleep.enabled else "Aura was idle")
        for model in self.loaded():
            if not (sleep.enabled and model == sleep.model):
                self.unload(model)
        if sleep.enabled:
            self.keep(sleep.model)
        self.asleep = True
        log.info("idle: models unloaded%s", f"; Sleep Mode keeps {sleep.model}" if sleep.enabled else "")
        return True


def pull_ollama_model(settings: Settings, model: str) -> None:
    """Ask the local daemon to fetch a named model. No URL, host path, or shell is accepted."""
    try:
        response = httpx.post(f"{ollama_root(settings)}/api/pull", json={"name": model, "stream": False}, timeout=3600)
        response.raise_for_status()
        payload = response.json()
    except httpx.ConnectError as e:
        raise OllamaModelError("Ollama is not running. Start the Ollama app, then try the download again.") from e
    except httpx.HTTPStatusError as e:
        try:
            detail = e.response.json().get("error")
        except (ValueError, TypeError):
            detail = None
        raise OllamaModelError(f"Ollama could not download '{model}': {detail or e}") from e
    except (OllamaModelError, httpx.HTTPError, ValueError) as e:
        raise OllamaModelError(f"Ollama could not download '{model}': {e}") from e
    if not isinstance(payload, dict) or payload.get("error") or payload.get("status") != "success":
        detail = payload.get("error") if isinstance(payload, dict) else "unexpected response"
        raise OllamaModelError(f"Ollama could not download '{model}': {detail or 'download did not finish'}.")


def download_llamacpp_model(settings: Settings, source: str,
                            progress: Callable[[int], None] | None = None) -> str:
    """Download one GGUF into the configured llama.cpp folder and return its model name."""
    source = source.strip()
    if source.startswith("hf://"):
        parts = source[5:].lstrip("/").split("/")
        if len(parts) < 3:
            raise LocalModelError("Use hf://owner/repository/path/to/model.gguf for a Hugging Face GGUF download.")
        source = f"https://huggingface.co/{parts[0]}/{parts[1]}/resolve/main/{'/'.join(parts[2:])}"
    parsed = urlsplit(source)
    if parsed.scheme != "https" or not parsed.netloc:
        raise LocalModelError("llama.cpp downloads require an https:// GGUF URL or hf://repo/file.gguf source.")
    filename = unquote(Path(parsed.path).name)
    if not filename.lower().endswith(".gguf") or filename in {"", ".gguf", ".", ".."}:
        raise LocalModelError("The llama.cpp download URL must point to a .gguf file.")
    model = Path(filename).stem
    if not valid_model_name(model):
        raise LocalModelError("The GGUF filename contains unsupported model-name characters.")
    root = settings.llamacpp_models_dir.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = (root / filename).resolve()
    if not target.is_relative_to(root):
        raise LocalModelError("The selected GGUF path is outside Aura's configured models folder.")
    if target.exists():
        raise LocalModelError(f"llama.cpp model '{model}' is already installed.")
    partial = target.with_name(target.name + ".part")
    try:
        with httpx.stream("GET", source, follow_redirects=True, timeout=3600) as response:
            response.raise_for_status()
            total = int(response.headers.get("content-length") or 0)
            received = 0
            with partial.open("wb") as output:
                for chunk in response.iter_bytes(1024 * 1024):
                    output.write(chunk)
                    received += len(chunk)
                    if progress is not None and total:
                        progress(min(99, round(received * 100 / total)))
        partial.replace(target)
    except httpx.HTTPStatusError as e:
        raise LocalModelError(f"The GGUF download failed: HTTP {e.response.status_code}.") from e
    except (httpx.HTTPError, OSError) as e:
        raise LocalModelError(f"The GGUF download failed: {e}") from e
    finally:
        partial.unlink(missing_ok=True)
    return model


def delete_ollama_model(settings: Settings, model: str) -> None:
    """Remove one named model through Ollama's local model manager."""
    try:
        response = httpx.request("DELETE", f"{ollama_root(settings)}/api/delete", json={"name": model}, timeout=120)
        response.raise_for_status()
    except (OllamaModelError, httpx.HTTPError) as e:
        raise OllamaModelError(f"Ollama could not delete '{model}': {e}") from e


def delete_llamacpp_model(settings: Settings, model: str, stop: Callable[[str], None] | None = None) -> None:
    """Remove a listed GGUF model, including all parts of a split GGUF, within its models folder."""
    files = gguf_models(settings)
    path = files.get(model)
    if path is None:
        raise LocalModelError(f"llama.cpp model '{model}' is not installed.")
    root = settings.llamacpp_models_dir.expanduser().resolve()
    path = path.resolve()
    if not path.is_relative_to(root):
        raise LocalModelError("The selected llama.cpp model is outside Aura's configured models folder.")
    if stop is not None:
        stop(f"deleting llama.cpp model {model}")
    stem = path.stem
    part = re.match(r"^(.*)-\d{5}-of-\d{5}$", stem)
    candidates = sorted(path.parent.glob(f"{part.group(1)}-*.gguf")) if part else [path]
    removed = False
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_file() and resolved.is_relative_to(root) and candidate.suffix.lower() == ".gguf":
            candidate.unlink()
            removed = True
    if not removed:
        raise LocalModelError(f"llama.cpp model '{model}' could not be removed.")


def automatic_model_choice(
    routing: ModelRouting, role: str, installed: set[str], anthropic_key_set: bool,
    unavailable_cloud_models: set[str] | None = None, llamacpp: set[str] | frozenset[str] = frozenset(),
    mlx: set[str] | frozenset[str] = frozenset(), omlx: set[str] | frozenset[str] = frozenset(),
) -> tuple[ModelChoice, str | None]:
    """Choose an installed, user-configured model for Aura's automatic picker.

    The requested task role always wins when it can run.  A missing local model falls back only
    to another *configured local* general-purpose role; Aura never turns a local request into a
    cloud request just because a local model is unavailable.  This gives automatic mode a useful
    answer immediately instead of deferring a missing-model failure to a long streaming request.

    ``installed`` holds usable Ollama models and ``llamacpp`` the models llama-server is serving.
    """

    usable = {"ollama": installed, "llamacpp": llamacpp, "mlx": mlx, "omlx": omlx}

    def ready(choice: ModelChoice) -> bool:
        return choice.model in usable.get(choice.provider, ())

    requested = routing.choice(role)
    unavailable_cloud_models = unavailable_cloud_models or set()
    if requested.provider == "anthropic" and anthropic_key_set and requested.model not in unavailable_cloud_models:
        return requested, None
    if ready(requested):
        return requested, None

    # Chat is the least surprising degradation for a specialised task; Startup is the final
    # local fallback the person deliberately configured.  Do not inspect another specialised
    # role or promote the task to cloud service without an explicit role choice.
    for fallback_role in ("chat", "startup"):
        if fallback_role == role:
            continue
        fallback = routing.choice(fallback_role)
        if ready(fallback):
            if requested.provider == "llamacpp":
                reason = f"the {role.replace('_', ' ')} llama.cpp model '{requested.model}' isn't available"
            elif requested.provider == "omlx":
                reason = f"the {role.replace('_', ' ')} oMLX model '{requested.model}' isn't available"
            elif requested.provider == "ollama":
                reason = f"the {role.replace('_', ' ')} model '{requested.model}' is not installed"
            elif not anthropic_key_set:
                reason = f"the {role.replace('_', ' ')} cloud model has no API key"
            else:
                reason = f"the {role.replace('_', ' ')} cloud model recently reached its account limit"
            return fallback, f"Auto selected local model '{fallback.model}' because {reason}."

    if requested.provider == "anthropic":
        if requested.model in unavailable_cloud_models:
            raise ValueError(
                f"Auto mode cannot use the {role.replace('_', ' ')} cloud model '{requested.model}' because it "
                "recently reached its account limit. Choose an installed local model or try again later."
            )
        raise ValueError(
            f"Auto mode cannot use the {role.replace('_', ' ')} cloud model without an Anthropic API key. "
            "Add a key in Settings or choose an installed local model."
        )
    if requested.provider == "llamacpp":
        raise ValueError(
            f"Auto mode cannot use the {role.replace('_', ' ')} model '{requested.model}': its file isn't in "
            "the llama.cpp models folder, or llama.cpp isn't installed (brew install llama.cpp). "
            "Choose another model in Settings."
        )
    available = ", ".join(sorted(installed)) or "none"
    raise ValueError(
        f"Auto mode cannot use the {role.replace('_', ' ')} model '{requested.model}' because it is not installed. "
        f"Installed local models: {available}. Choose or download a local model in Settings."
    )


# ── security ────────────────────────────────────────────────────────────────────────────────


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


# What a client is told when a turn fails while it is set up (Aura's review, 2026-12-25): Aura's own
# sentence in the shape of every other refusal, with nothing of the error in it. The error is in
# server.log, and masked in the turn's record and in /v1/health. Nothing was run in either case: a
# message's turn never began its stream, and an answer either still waits or was settled as not
# carried out, which GET /v1/approvals/pending tells apart.
MESSAGE_NOT_STARTED = "Aura couldn't start on that message, so nothing was run. Try again."
ANSWER_NOT_STARTED = "Aura couldn't act on that answer, so nothing was run. If the request still waits, answer it again."


_HOL_START_ACTIONS = {
    "container-start": "Confirm Docker is running, then refresh the HOL Terminal and try again.",
    "developer-start": "Refresh the HOL Terminal and choose a ready connected coding model.",
    "agent-enumeration": "Refresh the HOL Terminal and retry the approved session.",
    "session-start": "Verify the approved session is still enabled, then refresh the HOL Terminal.",
}


def hol_start_diagnostic(stage: str) -> str:
    """Return a bounded UI diagnostic without exposing the underlying exception."""
    action = _HOL_START_ACTIONS.get(stage, "Refresh the HOL Terminal and try again.")
    return f"HOL preparation failed at {stage}. {action}"


# T4i-3: what Neo may still do through the app while a hold reaches him, and where his words enter
# the open conversation.
NEO_STOPS = re.compile(r"^/v1/(stop|plans/stop|computer/result)/?$")
NEO_SPEAKS = re.compile(r"^/v1/chat/?$")
NEO_UNDER_HOLD = re.compile(r"^/v1/(conversation|chat|chat/capacity|approvals|hol/.+)/?$")


HOLD_WATCH_S = 2.0  # how often the server looks for a change of the holds (a small file read)
HOLD_RETRY_S = 30.0  # and how long it waits before trying again a stop that couldn't be made
CARD_CLOSE_WAIT_S = 5.0  # how long closing a stopped conversation's card waits for the turn lock


PERMISSIONS_WAIT_S = 5.0  # a change of setting waits this long for a turn in flight to end, then says so


def archive_builds(toolbox: Any) -> dict[str, int]:
    """Sprint 8, at start: every finished skill build has its note in Knowledge/Builds and a row in the
    index (developer/workflow.py `archive_finished`, librarian.py). Counts by result; never raises."""
    developer = getattr(toolbox, "developer", None)
    return developer.archive_finished() if developer is not None else {}


def hold_watch(toolbox: Any, seen: str | None) -> tuple[str | None, bool]:
    """One look (Security T5-5): if the holds changed since `seen`, or the lineage records grew while
    a hold is active, stop what the holds now reach. Returns what to remember and whether every stop was made. When one couldn't be saved or told
    ("uncertain"), the revision returned is the old one, so the next look sweeps again; a repeat
    changes nothing for the stops that stand. The first look of a process runs the sweep too: a hold
    flagged while Aura was not running finds whatever waited (a card, a vault task's decisions)."""
    containment = getattr(toolbox, "containment", None)
    if containment is None:
        return seen, True
    policy = toolbox.vault.policy()
    records = getattr(toolbox, "lineage", None)
    now = policy.revision
    if policy.restricted and records is not None:
        # While a hold is active, new records are a reason to sweep again: work that recorded what it
        # took only after the last sweep is reached now, and the holds' own revision doesn't always
        # move for that (Aura's audit, 2026-12-23, P1). With no hold there is nothing to sweep for.
        try:
            now = f"{policy.revision}@{records.identity()[1]}"
        except (OSError, sqlite3.Error, LookupError, AttributeError, TypeError):  # the records can't be asked
            now = policy.revision  # the revision alone, as before
    if now == seen:
        return seen, True
    stops = containment.sweep(records, policy)
    for stop in stops:
        log.info("a security hold stopped %s work: %s", stop["holder"].split(":")[0], stop["state"])
    if any(stop["state"] == "uncertain" for stop in stops):
        return seen, False
    return now, True


def scout_follows_holds(toolbox: Any, seen: str | None) -> str | None:
    """The improvement report is remade when the holds change, so the id of a record a new hold reaches
    leaves the report and its Vault copy at once, and comes back when the hold is released (Aura's review
    of fde0858). The first look only remembers. Returns the holds' revision to remember."""
    scout = getattr(toolbox, "scout", None)
    revision = toolbox.vault.policy().revision
    if scout is not None and seen is not None and revision != seen and scout.made() is not None:
        scout.run()
    return revision


def librarian_follows_holds(toolbox: Any, seen: str | None) -> str | None:
    """Knowledge/Builds is brought level when the holds change: a build a new hold reaches leaves the
    index at once (its note is already the build's on the lineage records), and one whose hold was
    released gets its note and its row back. The first look only remembers. Returns the holds'
    revision to remember."""
    librarian = getattr(toolbox, "librarian", None)
    revision = toolbox.vault.policy().revision
    if librarian is not None and seen is not None and revision != seen:
        librarian.catch_up()
    return revision


class Guard:
    """ASGI middleware: Host check, bearer token, JSON-only POSTs, before any route runs."""

    def __init__(self, app: Any, token: str, neo_gate: Callable[[str, str], str | None] | None = None):
        self.app = app
        self.expected = f"Bearer {token}".encode()
        self.neo_gate = neo_gate  # T4i-3: (method, path) -> why Neo's request is refused under the holds, or None

    def problem(self, method: str, headers: dict[str, str]) -> JSONResponse | None:
        host = headers.get("host", "").rsplit(":", 1)[0]
        if host not in LOCAL_HOSTS:
            return _error(421, "Requests must be addressed to 127.0.0.1.")
        if not hmac.compare_digest(headers.get("authorization", "").encode(), self.expected):
            return _error(401, "Missing or invalid token.")
        content_type = headers.get("content-type", "").split(";")[0].strip().lower()
        if method in ("POST", "PUT", "PATCH") and content_type != "application/json":
            return _error(415, "Send JSON (Content-Type: application/json).")
        return None

    @staticmethod
    def neo_problem(method: str, path: str, headers: dict[str, str]) -> JSONResponse | None:
        """The ONE: a request the app sent while carrying out Neo's action never reaches the core."""
        if not is_neo(headers):
            return None
        why = neo_refusal(method, path)
        return _error(403, why) if why else None

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        actor = "aura"
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            if sum(k.lower() == ACTOR_HEADER.encode() for k, _ in scope["headers"]) > 1:
                # The Guard reads the last copy and a route the first: one actor per request (security review).
                await _error(400, "Send at most one X-Aura-Actor header.")(scope, receive, send)
                return
            if (response := self.problem(scope["method"], headers)
                    or self.neo_problem(scope["method"], scope["path"], headers)) is not None:
                await response(scope, receive, send)
                return
            if is_neo(headers) and self.neo_gate is not None:
                # In a thread: it saves records (a synced commit) and may wait behind a session's copy.
                why = await anyio.to_thread.run_sync(self.neo_gate, scope["method"], scope["path"])
                if why:
                    await _error(403, why)(scope, receive, send)
                    return
            # B5: what a request records is the user's, or Neo's when the app carries out his action.
            # A turn's own work is put back to Aura in `stream_turn`.
            actor = "neo" if is_neo(headers) else "user"
        # Who asked, kept through the turn's own steps: Neo's requests never see personal data.
        # T4: the user's own request is marked as theirs for the lineage records, and one the app sends
        # while carrying out Neo's action runs as Neo's own holder (T4i-3): what it reads from the Vault
        # is recorded for him. A turn's work then runs as its conversation (turn_step,
        # LineageMiddleware). Anything else is nobody's.
        marked = (lineage.as_user() if actor == "user" else lineage.acting_for(lineage.NEO) if actor == "neo"
                  else nullcontext())
        with acting_as(actor), asked_by_actor(actor), marked:
            await self.app(scope, receive, send)


# ── the streaming protocol ──────────────────────────────────────────────────────────────────


# Characters that are no line feed and that some readers of lines take for the end of one: Apple's
# line reader, which the Mac app reads its stream with, and some of .NET's. JSON escapes the control
# characters below U+0020 by itself; these three it writes as they are.
LINE_ENDS = {"\u0085": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def sse(kind: str, data: dict | None = None) -> str:
    """One event: exactly one `event:` line and one `data:` line (JSON keeps it on one line).

    One line for every reader: a character a reader might take for the end of a line is written
    escaped, which is the same text to whoever reads the JSON. Written raw, a reply that held one
    was cut in two by the Mac app's reader: that piece of the reply was lost, and the words after
    it were read as lines of the stream, so a reply could carry a made-up event (an end of the
    turn, a card) into the app (code review, 2026-12-26). Such a character can only stand inside
    a JSON string, so escaping it wherever it stands is safe."""
    written = json.dumps(data or {}, ensure_ascii=False, default=str)
    for raw, escaped in LINE_ENDS.items():
        written = written.replace(raw, escaped)
    return f"event: {kind}\ndata: {written}\n\n"


def encode(ev: Event) -> str:
    return sse(*frame(ev))


_END = object()


def noticed(notice: str, events: Iterator[Event]) -> Iterator[Event]:
    """`events`, with a notice in front. A generator, so that closing it closes the run behind it:
    `itertools.chain` has no `close`, and a run wrapped in one was closed only when it was collected,
    after its turn had been released (the reviews of 2026-12-26)."""
    try:
        yield Status(notice)
        yield from events
    finally:
        close = getattr(events, "close", None)
        if close is not None:
            close()


def turn_step(events: Iterator[Event], actor: str, holder: str | None = None) -> Any:
    """The turn's next event. Its work is the turn's actor's (B5: Aura, or Trinity), though the
    request that started it was the user's or Neo's. For the lineage records (T4) it is the
    conversation's (`holder`), or unattributed: never the user's own, which the request was marked as."""
    with acting_as(actor), lineage.acting_for(holder):
        return next(events, _END)


KEEPALIVE = 20.0  # seconds: a comment line while a long tool works (the app gives up after 300 s of silence)


def written_now(vault_root: Path, digest: str, path: str) -> str:
    """Stage J: how a file that showed a "works" entry stands now: "as written", "changed" or "gone".
    Its bytes are hashed and compared with the digest on record, and never read into anything."""
    try:
        target = (vault_root / path).resolve()
        if not path or not target.is_relative_to(vault_root.resolve()) or not target.is_file():
            return "gone"
        return "as written" if digest and hashlib.sha256(target.read_bytes()).hexdigest() == digest else "changed"
    except OSError:
        return "gone"


def journey_chat(aura: Any, conversation: str | None) -> tuple[str, str]:
    """Stage J: the chat a starting Create session takes its project from, checked: (the chat, "")
    when it may be used, ("", why) when it may not, ("", "") when none was named. The chat must be
    the open conversation, and no hold may reach it or the project it is about (Aura's point 3 on
    revision 3 of journey-view-design.md)."""
    if not conversation:
        return "", ""
    chat = aura.chat_key()  # the id a project knows the open chat by; the app may name it by either
    if conversation not in (aura.thread_id, chat):
        return "", "the chat it was started from isn't the open conversation."
    if aura._held():
        return "", "the chat it was started from is on hold."
    creations = getattr(aura.toolbox, "creations", None)
    found = creations.of_chat(chat) if creations is not None else None
    if found is not None and creations.held(found.id):
        return "", "the project this chat is about is on hold."
    return chat, ""


def stream_turn(
    events: Iterator[Event], lifecycle: Lifecycle, turn: Turn, keeper: Keeper, check_cold: bool,
    masker: Masker = PATTERNS_ONLY, selected_model: ModelChoice | None = None,
    cloud_availability: CloudModelAvailability | None = None, vault_root: Path | None = None,
    broadcast: TurnBroadcast | None = None, said: str | None = None, provider: str = "ollama",
    on_end: Callable[[str, str, ApprovalNeeded | None], None] | None = None, actor: str = "aura",
    holder: str | None = None, on_stop: Callable[[], object] | None = None,
) -> StreamingResponse:
    """Stream a turn's events as SSE. The turn ends (and its lock is released) exactly once: when
    the run ends, when it is stopped (POST /v1/stop: a `stopped` event, then `done`), or when the
    client leaves. In every case the step in progress is allowed to end before the run is closed,
    so no worker is left running behind a released turn.

    `broadcast`: every event sent is also published, exactly as sent (masked), to the mirror feed,
    after a `turn` frame with `said` (the user's message; None when answering a card).

    `on_end(state, reply, card)`: called once as the turn ends, before its lock is released, with
    the masked reply and the card it raised, if any (a Slack card answered on the Mac: the rest
    goes back to Slack). Its failure is logged and never stops the turn from ending.

    `actor`: who the turn's work is recorded as (B5), its steps, cleanup and `on_end` included.

    `on_stop()`: called once the run is closed, when the turn ends stopped or its client has gone,
    before `on_end` and before the lock is released: a turn that ends stopped leaves no card waiting,
    except a Developer's finished change (Aura.drop_stopped_card). Whether the turn ends stopped is read one last time just before, and
    what is read there is what the stream, `on_end` and the turn's record all say. Text it returns is
    what the stopped turn's end has to tell the person (work it dropped, and why): it is sent as the
    turn's last text, after `stopped` and before `done`, and is part of the reply `on_end` is given."""

    view = TurnView(turn, masker, broadcast.publish if broadcast is not None else None)
    ended = threading.Event()

    async def finish(state: str | None) -> None:
        """Before the turn's lock is released, so replies in a Slack thread keep their order. A
        failure is logged; the turn ends either way."""
        if on_end is None or ended.is_set():
            return
        ended.set()

        def run() -> None:
            try:
                with acting_as(actor), lineage.acting_for(holder):
                    on_end(state or ("stopped" if turn.cancelled else "done"), "".join(view.reply), view.card)
            except Exception:  # noqa: BLE001
                log.exception("couldn't send the rest of the turn back to where it began")

        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(run)

    async def stopped_end() -> str | None:
        """The turn ends stopped, and its run is closed: nothing of it is left waiting. Returns what
        that has to tell the person, if anything."""
        if on_stop is None:
            return None

        def run() -> str | None:
            try:
                with acting_as(actor), lineage.acting_for(holder):
                    told = on_stop()
                return told if isinstance(told, str) and told else None
            except Exception:
                log.exception("couldn't settle what a stopped turn left waiting")
                return None

        with anyio.CancelScope(shield=True):
            return await anyio.to_thread.run_sync(run)

    def out(kind: str, data: dict | None = None) -> str:
        return sse(*view.show(kind, data))

    async def body() -> AsyncIterator[str]:
        view.show("turn", {"kind": turn.kind, "text": masker.mask(said) if said else None})
        pending: asyncio.Future | None = None
        state, error = None, None
        try:
            if selected_model is not None:
                # The model choice is an ordinary preference, not a secret.  Sending it before
                # `thinking` lets the Mac label an automatic turn immediately, without a poll.
                yield out("model", selected_model.public())
            yield out("thinking", {"turn_id": turn.id})
            if check_cold and await anyio.to_thread.run_sync(keeper.loaded) is False:
                yield out("waking")
            # Start the elapsed prefill clock after any cold-model wake-up. Loading the model is
            # already represented by the separate waking state and should not inflate this timer.
            prefill_started = time.monotonic()
            prefill_announced = False
            try:
                # The agent loop is synchronous; step it in a worker thread, one event at a time.
                # A step can take minutes (Claude Code at work): keep the connection alive meanwhile.
                while not turn.cancelled:
                    pending = asyncio.ensure_future(anyio.to_thread.run_sync(turn_step, events, actor, holder))
                    while not pending.done():
                        # llama.cpp can spend a long time in prompt prefill without emitting a
                        # token. Give that wait an honest, provider-specific heartbeat so the UI
                        # can distinguish it from an indeterminate tool or cloud turn. Once the
                        # first event arrives this loop returns to the existing 20-second comment.
                        heartbeat = 1.0 if provider == "llamacpp" and not prefill_announced else KEEPALIVE
                        await asyncio.wait({pending}, timeout=heartbeat)
                        if not pending.done():
                            if provider == "llamacpp" and not prefill_announced:
                                elapsed = max(1, int(time.monotonic() - prefill_started))
                                yield out("prefill", {"elapsed": elapsed})
                            else:
                                yield ": working\n\n"
                    ev, pending = pending.result(), None
                    if ev is _END:
                        break
                    prefill_announced = True
                    for shown in view.event(ev):
                        yield sse(*shown)
                for shown in view.flush():
                    yield sse(*shown)
                if turn.cancelled:
                    state = "stopped"
                    yield sse(*view.stopped())
                elif vault_root is not None and (findings := verify_citations("".join(view.reply), vault_root)):
                    yield sse(*view.note(citation_warning(findings)))
            except (LocalModelError, TrinityError) as e:  # the message says why, in plain words
                state, error = "failed", str(e)
                yield out("error", {"message": str(e)})
            except openai.APIConnectionError:
                state, error = "failed", "the language model was unreachable"
                hint = ("Aura's llama-server stopped. Try again, and Aura starts it again." if provider == "llamacpp"
                        else "Make sure Ollama is running, then try again.")
                yield out("error", {"message": f"Aura can't reach its language model. {hint}"})
            except Exception as e:
                log.exception("turn failed: %s", e)  # the detail stays in server.log
                state, error = "failed", f"{type(e).__name__}: {masker.mask(str(e))}"
                if isinstance(e, openai.APIError) and (refused := server_refusal_message(str(e))):
                    yield out("error", {"message": refused})  # oMLX's memory guard: say so, and by how much
                elif (selected_model is not None and selected_model.provider == "anthropic"
                        and cloud_availability is not None and is_cloud_capacity_refusal(e)):
                    retry = cloud_availability.record_capacity_refusal(selected_model, e)
                    minutes = max(1, round(retry / 60))
                    yield out("error", {"message": (
                        f"{selected_model.model} has no account capacity right now. Aura will skip it in Auto "
                        f"for about {minutes} minutes and use an available local model instead."
                    )})
                elif provider == "anthropic" and is_cloud_capacity_refusal(e):
                    # The user picked this model himself, so it isn't skipped for him; he is told why
                    # it was refused (2026-12-09: an account out of credit showed only "Something went wrong").
                    yield out("error", {"message": f"Anthropic refused this request: {cloud_refusal_reason(e)}."})
                else:
                    yield out("error", {"message": "Something went wrong while Aura was working. Please try again."})
            await _close(events, pending, actor, holder)
            if state is None and turn.cancelled:
                # A Stop that landed after the run's last step: the turn still ends stopped, and says so.
                state = "stopped"
                yield sse(*view.stopped())
            if state == "stopped" and (told := await stopped_end()):
                yield sse(*view.note(told))  # e.g. finished changes too large to show were dropped: not only "stopped"
            state = state or "done"  # from here on a Stop is too late: the stream, on_end and the record agree
            await finish(state)
            lifecycle.end(turn, state, error)
            yield out("done")
        finally:
            if not turn.released.is_set():  # the client went away mid-turn (e.g. Stop): same as a stop
                turn.cancel.set()
                lifecycle.on_cancel()
                with anyio.CancelScope(shield=True):  # let the step end before closing the run
                    await _close(events, pending, actor, holder)
                    if told := await stopped_end():
                        view.note(told)  # nobody reads this stream now: the mirror feed and on_end's reply still carry it
                    await finish("abandoned")
                lifecycle.end(turn, "abandoned")
                view.show("done", {"state": "abandoned"})  # the mirror feed still sees the turn end
            keeper.warm_soon()  # the turn used the model: restart its 30-minute timer

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _close(events: Iterator[Event], pending: asyncio.Future | None, actor: str = "aura",
                 holder: str | None = None) -> None:
    """The cleanup boundary: wait for the step in progress, then close the agent run (as `actor`)."""
    if pending is not None and not pending.done():
        await asyncio.wait({pending})
    try:
        with acting_as(actor), lineage.acting_for(holder):
            events.close()  # type: ignore[attr-defined]  # stop the agent run
    except (AttributeError, ValueError, RuntimeError):
        pass


# ── the API ─────────────────────────────────────────────────────────────────────────────────


class AttachIn(BaseModel):
    """Files dropped into ChatView (T3): copy them into the Vault, or let Aura read them where they are."""
    paths: list[str] = Field(min_length=1, max_length=20)
    mode: Literal["copy", "read"]


class CorrectionIn(BaseModel):
    text: str = Field(min_length=1, max_length=1_000)
    scope: str = Field("all", min_length=1, max_length=60)  # all, aura, neo, or one agent's name
    fence: str | None = Field(None, max_length=300)  # a path pattern no agent in scope may change
    changes: list[str] = Field(default_factory=list, max_length=50)  # the change records it came from


class CorrectionUpdateIn(BaseModel):
    text: str | None = Field(None, min_length=1, max_length=1_000)
    scope: str | None = Field(None, min_length=1, max_length=60)
    fence: str | None = Field(None, max_length=300)
    clear_fence: bool = False
    retired: bool | None = None


class ConceptEdits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, max_length=2_000)
    why: str | None = Field(None, max_length=2_000)
    how: str | None = Field(None, max_length=2_000)
    practices: list[str] | None = Field(None, max_length=4)  # concepts.MAX_PRACTICES
    conflicts: str | None = Field(None, max_length=2_000)


class ConceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "edit", "drop", "retire"]
    edits: ConceptEdits | None = None


class ResolutionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "edit", "retire", "keep", "replace"]
    text: str | None = Field(None, max_length=2_000)


class ScoutIn(BaseModel):
    """The user picks an item of the Improvement Scout's report, or dismisses it."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["adopt", "dismiss"]


class McpServerIn(BaseModel):
    id: str = Field(max_length=32)
    name: str = Field(max_length=120)
    url: str = Field(max_length=2048)
    token: str | None = Field(default=None, max_length=8192)  # kept in the Keychain; never echoed, logged or stored elsewhere


class McpDecisionIn(BaseModel):
    task: str = Field(max_length=64)
    approve: bool
    tools: list[str] = Field(default_factory=list, max_length=64)


class PermissionChangeIn(BaseModel):
    """One capability and the setting the user gives it: off, ask or allowed."""
    model_config = ConfigDict(extra="forbid")
    capability: str = Field(max_length=120)
    setting: str = Field(max_length=20)


class PermissionsIn(BaseModel):
    """The user's change to the permissions (permissions.py): some settings, or a reset of one family
    or of everything ("all"). One or the other."""
    model_config = ConfigDict(extra="forbid")
    changes: list[PermissionChangeIn] = Field(default_factory=list, max_length=200)
    reset: str | None = Field(default=None, max_length=40)


class ScoutSourceIn(BaseModel):
    """The user switches one of the Scout's sources off, or on again."""
    model_config = ConfigDict(extra="forbid")
    on: bool


class DiskCachesIn(BaseModel):
    # Ids only: the app never names a path (disk-cleanup.md); the server lists again what may go.
    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(min_length=1, max_length=10)
    listing: str | None = Field(None, max_length=64)  # the /private/tmp listing the user confirmed


class FlagIn(BaseModel):
    note: str = Field("", max_length=1_000)


class UndoIn(BaseModel):
    confirm_sha256: str | None = Field(None, max_length=64)  # the newer state the user saw and accepted


class ChangeEditIn(BaseModel):
    content: str = Field(max_length=5_000_000)
    expected_sha256: str | None = Field(None, max_length=64)  # the state the user opened (None: no file)


class PlanGapIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    choice: Literal["python", "workshop", "skip"]


class ChatIn(BaseModel):
    # Optional data is validated separately so invalid measurements cannot reject a chat.
    expression: Any = None
    # The transport limit is intentionally above the old 20k ceiling. The model-aware check in
    # ``Aura.validate_chat_input`` applies the smaller effective limit for the loaded model.
    text: str = Field(min_length=1, max_length=CHAT_INPUT_TRANSPORT_MAX_CHARS)
    developer: Literal["claude", "codex"] | None = None  # chosen in the chat box: hand this to that Developer
    # A user-selected model overrides role routing for this one Aura chat turn only.
    model: ModelChoiceIn | None = None
    # ChatView meant this for Trinity (a Neo session it believes is live). Refused, never handed to a
    # Developer, if the session has already ended (code review, 2026-12-03).
    trinity: bool = False
    # The planning request for the live Create session (create-full-cycle-design.md, P2). `text` is
    # ignored: the server builds the request from the blueprint it stored at launch.
    plan: bool = False


class ModelChoiceIn(BaseModel):
    provider: Provider
    model: str = Field(min_length=1, max_length=200)


class ChatCapacityIn(BaseModel):
    """Optional override for clients that want to preview a selected model's capacity."""
    model: ModelChoiceIn | None = None


class ModelRoutingIn(BaseModel):
    roles: dict[str, ModelChoiceIn]


class CodingEngineIn(BaseModel):
    engine: Literal["claude", "codex"]


class LocalModelPullIn(BaseModel):
    """A user-confirmed request to one local model provider."""
    provider: Literal["ollama", "llamacpp", "mlx", "omlx"] = "ollama"
    model: str = Field(min_length=1, max_length=2_000)


class LocalModelDeleteIn(BaseModel):
    provider: Literal["ollama", "llamacpp", "mlx", "omlx"]
    model: str = Field(min_length=1, max_length=200)


class ProviderInstallIn(BaseModel):
    provider: Literal["ollama", "llamacpp", "mlx", "omlx", "omlx-metal"]
    # The UI sends this only after its confirmation dialog.  Keeping it in the request makes the
    # endpoint explicit even when called by a non-Swift client.
    confirmation: Literal["INSTALL"]


class SleepModeIn(BaseModel):
    enabled: bool = False
    model: str = Field(min_length=1, max_length=200)


class VoiceIn(BaseModel):
    voice: str | None = None
    speed: float | None = None
    pitch: float | None = None
    volume: float | None = None
    speak: bool | None = None


class VoiceInfo(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=100)
    language: str = Field(default="", max_length=20)
    quality: str = "default"
    gender: str = "unknown"
    novelty: bool = False


class VoicesIn(BaseModel):
    voices: list[VoiceInfo] = Field(max_length=1000)


class SpeechIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    voice: str = Field(min_length=1, max_length=100)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class ProposeIn(BaseModel):
    skill: str = Field(min_length=1, max_length=40)


class AgentCandidateIn(BaseModel):
    name: str = Field(min_length=1, max_length=39)
    purpose: str = Field(min_length=1, max_length=500)
    provenance: str = Field(min_length=1, max_length=1_000)
    intent_delta: str = Field(default="Unmeasured: candidate has not been evaluated.", min_length=1, max_length=1_000)
    memory: str = Field(default="No memory imported.", min_length=1, max_length=1_000)


class AgentLifecycleIn(BaseModel):
    reason: Literal["audit_failure", "suspected_breach", "expiry", "user_retirement", "superseded"]


class ModuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(default="", max_length=40)


class DecisionIn(BaseModel):
    approve: bool


class ToggleIn(BaseModel):
    enabled: bool


class EditedApproval(BaseModel):
    """Approve with edits (the Specification Approval card): only fields the tool allows."""

    approve: bool
    args: dict[str, str] = Field(max_length=4)


class ApprovalsIn(BaseModel):
    approvals: list[bool | EditedApproval]
    # Binds the answer to the card it answers, and is required: an answer that names no card would be
    # taken for whichever card waits, so a late Allow could approve another request (Aura's ruling,
    # 2026-12-25; the contract's approval-no-id). The terminal chat and the remote answers call
    # Aura.resume themselves and are not this route.
    approval_id: str = Field(min_length=1, max_length=64)


class AdviceIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    scope: Literal["task", "role"]


class DeveloperModelIn(BaseModel):
    model: str = Field(min_length=1, max_length=64)
    effort: str = Field(min_length=1, max_length=16)
    scope: Literal["chat", "create"] = "chat"  # the ChatView's choice (Model settings) or the HOL Terminal's


class ModelSettingsIn(BaseModel):
    provider: Provider
    model: str = Field(min_length=1, max_length=200)
    settings: dict[str, Any] = Field(default_factory=dict)


class ChatOpenIn(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class ChatArchiveIn(ChatOpenIn):
    archived: bool = True


class StopIn(BaseModel):
    turn_id: str | None = Field(default=None, max_length=64)  # None: whatever turn is running


class SecretIn(BaseModel):
    value: str = Field(min_length=1, max_length=512)


class CredentialsIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=300)
    client_secret: str = Field(default="", max_length=300)  # Slack (PKCE) has none


class ConnectIn(BaseModel):
    services: list[str] = Field(min_length=1, max_length=10)


class ChatSwitchIn(BaseModel):
    enabled: bool
    channel: str = Field(default="aura-chat", max_length=80)


class LiveIn(BaseModel):
    bot_token: str = Field(min_length=1, max_length=300)
    app_token: str = Field(min_length=1, max_length=300)
    refresh_token: str = Field(default="", max_length=300)  # a rotating app-level token's (xoxe.xapp-…)
    client_secret: str = Field(default="", max_length=300)


class BuildIn(BaseModel):
    skill: str = Field(min_length=2, max_length=40)
    specification: str = Field(min_length=1, max_length=12_000)
    engine: str = "claude"
    improve: bool = False


SKILL_NAME = r"^[a-z][a-z0-9_]{1,39}$"


# Aura's R11 review, round 2: what a blueprint proposal says when the skill registry can't be read.
REGISTRY_UNREADABLE = ("The skill registry couldn't be read, so Aura can't say which skills are approved. "
                       "Check the Workshop, then try again.")


class HolNeedIn(BaseModel):
    """A blueprint's suggested need (R11): a name no skill has, its reason, and an optional hint."""
    name: str = Field(min_length=1, max_length=neo_blueprints.MAX_GAP_NAME)
    why: str = Field(default="", max_length=neo_blueprints.MAX_WHY)
    match: str = Field(default="", max_length=neo_blueprints.MAX_GAP_NAME)


class HolBlueprintIn(BaseModel):
    """Choice 1's blueprint as the user confirmed it (neo_blueprints.py); checked again at start."""
    kind: str = Field(min_length=1, max_length=40)
    goal: str = Field(min_length=1, max_length=neo_blueprints.MAX_GOAL)
    tasks: list[str] = Field(default_factory=list, max_length=neo_blueprints.MAX_TASKS)
    skills: list[str] = Field(default_factory=list, max_length=len(neo_blueprints.TEAM_SKILLS))
    source: str = Field(default="", max_length=600)
    needs: list[HolNeedIn] = Field(default_factory=list, max_length=neo_blueprints.MAX_NEEDS)
    id: str = Field(default="", max_length=32, pattern=r"^[0-9a-f]*$")  # the proposal's id (a retry counts once)


class HolGoalIn(BaseModel):
    """A goal for Aura to propose a blueprint from, and the staged source it may describe (ruling 4)."""
    goal: str = Field(min_length=1, max_length=5 * neo_blueprints.MAX_GOAL)  # shortened to MAX_GOAL there
    staged_path: str | None = Field(default=None, max_length=1_000)


class HolSkillIn(BaseModel):
    """The user's Add to session: one approved team skill joins the running blueprint (B4)."""
    name: str = Field(pattern=SKILL_NAME)


class HolStartIn(BaseModel):
    # Opaque validator issued by GET /v1/hol. Starting against an older availability view is
    # rejected instead of silently combining an old model choice with a new approved session.
    snapshot: str = Field(min_length=64, max_length=64)
    model: ModelChoiceIn | None = None
    effort: Literal["none", "low", "medium", "high"] | None = None
    engine: Literal["claude", "codex"] | None = None
    # Neo's belief level, chosen before launch (HOL Choices redesign, Aura's ruling 2026-12-03).
    # It lasts only this session; Low unless the user chose otherwise.
    belief: Literal["low", "medium", "high", "the_one"] = "low"
    # Choice 1's confirmed blueprint (hol-blueprint-design.md): only its skills are installed.
    blueprint: HolBlueprintIn | None = None
    # Stage J: the chat the blueprint was confirmed in. The session takes that chat's project, or one is
    # made from the blueprint's goal. Checked here before it is used; a missing one makes a project too.
    conversation: str | None = Field(default=None, max_length=64)
    # Trinity's adviser for Neo's consults (create-full-cycle-design.md, P11): the model picked in
    # ChatView at launch, which the Launch card named. Fixed for the session; None: no consults.
    adviser: ModelChoiceIn | None = None


class HolSessionCandidateIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=r"^[a-z][a-z0-9_]{1,39}$")


class HolSavepointIn(BaseModel):
    label: str = Field(default="Before HOL changes", max_length=120)


class HolRestoreIn(BaseModel):
    confirmation: str = Field(max_length=32)


class HolCommandIn(BaseModel):
    command: str = Field(min_length=1, max_length=12_000)


class HolMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=8_000)
    staged_path: str | None = Field(default=None, max_length=4_096)


class HolClarificationIn(BaseModel):
    session: str = Field(min_length=1, max_length=80)
    revision: int = Field(ge=1, strict=True)
    ack: str = Field(pattern=r"^[a-f0-9]{64}$")
    answer: str = Field(min_length=1, max_length=4000)


class HolPlanIn(BaseModel):
    intent_ack: str = Field(default="", max_length=64)
    needs_ack: str = Field(default="", max_length=64)  # the fingerprint of the packages the card showed (N3)
    # The plan card's answer: the digest the card showed, and Approve (False: Deny, the default).
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    approve: bool = False


class HolAcceptanceIn(BaseModel):
    # The acceptance-test card's answer: the digest of the files it showed, Approve (False: Deny, the default)
    # and, for a Deny, what Create should change.
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    approve: bool = False
    note: str = Field(default="", max_length=2_000)


class HolGoalAnswerIn(BaseModel):
    # The answer between two cycles (P9), for exactly what the card showed (`ack`).
    ack: str = Field(pattern=r"^[a-f0-9]{64}$")
    answer: Literal["complete", "next", "end"]


class HolAbandonIn(BaseModel):
    # What the confirmation showed: the plan's digest, every file it said would be dropped, and the hash
    # of the workspace then, so a file changed since under the same name is refused.
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    files: list[str] = Field(max_length=20_000)
    workspace: str = Field(pattern=r"^[a-f0-9]{64}$")


class HolPushIn(BaseModel):
    # W8b: the full hashes of the listed commits the user confirmed after Dozer's checks
    confirm: list[str] = Field(default_factory=list, max_length=20_000)  # a long pre-W8b history, listed once


class HolRemoteIn(BaseModel):
    url: str = Field(min_length=1, max_length=300)


class HolDecisionIn(BaseModel):
    allowed: list[bool] | None = Field(default=None, max_length=200)  # vault_tasks.MAX_CHANGES
    seen: list[str] = Field(default_factory=list, max_length=200)  # the digests of the files on the card that was answered
    override: str = Field(default="", max_length=500)  # W8b: the user's reason to ship unreviewed files
    hold: bool = False  # H1: keep the files for the next turn; its own decision, never mixed with Allow

    @model_validator(mode="after")
    def _one_decision(self) -> HolDecisionIn:
        if self.hold and (self.allowed is not None or self.override):
            raise ValueError("Hold is its own decision: send it without allowed or override.")
        if not self.hold and self.allowed is None:
            raise ValueError("Choose allow or deny for every file, or hold them.")
        if len(self.seen) != len(self.allowed or []):
            raise ValueError("Name each file the card showed, by its digest.")
        return self


def _ship_refused(error: ShipRefused, hold_allowed: bool = False) -> JSONResponse:
    """W8b: Allow was refused; the app offers Deny, a reason where one can help, or Hold where it now applies (N12)."""
    return JSONResponse({"error": str(error), "ship_refused": True, "takes_reason": error.takes_reason,
                         "hold_allowed": hold_allowed}, status_code=409)


class HolComputerApp(BaseModel):
    bundle_id: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=100)


class HolComputerIn(BaseModel):
    """The user's Phase 5 action (Neo's computer use): request, approve with the apps, deny, revoke, reset."""
    action: Literal["request", "approve", "deny", "revoke", "reset"]
    apps: list[HolComputerApp] = Field(default_factory=list, max_length=20)


class HolBeliefIn(BaseModel):
    """The user's choice of Neo's belief level for this session (neo_belief.py)."""
    level: Literal["low", "medium", "high", "the_one"]


class StageSiteIn(BaseModel):
    """HOL Phase 4: the address of a docs site to stage for Neo (the Web Reader, spec T7)."""
    url: str = Field(min_length=8, max_length=2_000)
    # What the pages are wanted for: it chooses which are staged, on this Mac. Older clients send none.
    goal: str = Field(default="", max_length=500)


class SiteDecisionIn(BaseModel):
    """The user's answer to a site Neo or Trinity asked to read (the Web Reader, spec T3/T5)."""
    allow: bool = False  # Deny by default


class PullDecisionIn(BaseModel):
    """The user's answer to a pull card (docker-sandboxes-s5.md T6). An Allow names what its card showed:
    the exact digest on the pull card, none on the lookup card."""
    allow: bool = False  # Deny by default
    digest: str | None = Field(default=None, max_length=80)


class ComputerResultIn(BaseModel):
    """Aura.app's answer to one computer action. A screenshot is a base64 PNG."""
    action_id: str = Field(min_length=8, max_length=64)
    ok: bool
    error: str = Field(default="", max_length=1_000)
    text: str = Field(default="", max_length=20_000)
    png: str = Field(default="", max_length=12_000_000)


class HolOverrideIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)  # the user's reason, recorded in the ledger (W6)


class HolFindingsIn(BaseModel):
    """The user's choice of review findings for the active ticket: at most three approved findings, or
    none of them. `entries: null` goes back to the two best-ranked (review-findings-memory-design.md)."""
    model_config = ConfigDict(extra="forbid")
    entries: list[Annotated[str, Field(pattern=r"^res-[0-9a-f]{8,12}$")]] | None = Field(None, max_length=3)


def create_app(aura: Aura, token: str, keeper: Keeper | None = None, voices: Kokoro | None = None) -> FastAPI:
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError(f"token must be at least {MIN_TOKEN_CHARS} characters")
    routing = ModelRouting(aura.settings)
    cloud_availability = CloudModelAvailability(aura.settings)
    startup_problem: str | None = None
    startup_choice: ModelChoice | None = None

    def local_models(provider: str) -> set[str]:
        """The models a local provider can run now: Ollama, llama.cpp files, or registered MLX repos."""
        # An injected model is an offline/test embedding whose local model name is deliberately
        # not a real installation.  Treat its saved local role choices as usable so the test
        # double is never replaced with a real network client.
        if aura._injected_model:
            return {choice.model for role in ROLES if (choice := routing.choice(role)).provider == provider}
        if provider == "ollama":
            return usable_ollama_models(aura.settings)
        if provider == "llamacpp":
            return set(llamacpp_models(aura.settings))
        if provider == "mlx":
            return set(mlx_models(aura.settings))
        if provider == "omlx":
            return set(omlx_models(aura.settings))
        return set()

    def plan_advice(need):
        """Model advice for a plan (docs/model-advice.md T6): the options, from what the model servers
        report, and the Mac's memory. Runs only for a real model (never in tests' injected ones)."""
        from aura import model_advice as ma
        from aura import model_settings as ms

        settings = aura.settings
        if aura._budget is None or not ma.bottleneck(need, aura._budget):  # cloud windows are provider-owned
            return None
        sizes = usable_ollama_model_sizes(settings)
        ggufs = ({name: gguf_bytes(path) for name, path in gguf_models(settings).items()}
                 if llamacpp_models(settings) else {})
        store = ms.ModelSettingsStore(settings)
        efforts = {f"{provider}:{name}": store.get(ModelChoice(provider, name)).get("effort", settings.reasoning_effort)
                   for provider, names in (("ollama", sizes), ("llamacpp", ggufs)) for name in names}
        unavailable = cloud_availability.unavailable_models()
        cloud = ([m for m in routing.anthropic_models() if m not in unavailable]
                 if aura.toolbox.secrets.get("anthropic_api_key") is not None else [])
        found = ma.options(aura.active_model, aura._budget, sizes, ms.ollama_loaded(settings) or [],
                           {name: w for name in sizes if (w := ms.ollama_max_window(settings, name))},
                           ggufs, {name: llama_window(settings, name) for name in ggufs}, efforts, cloud)
        current = next((o for o in found if o.choice == aura.active_model), None)  # options() keeps its name
        if current is None:  # a cloud model in use: advice is about local bottlenecks
            return None
        return ma.advise(need, current, found, os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))

    if not aura._injected_model:
        aura.advisor = plan_advice

    def startup_route() -> ModelChoice:
        choice, _ = automatic_model_choice(
            routing,
            "startup",
            local_models("ollama"),
            aura.toolbox.secrets.get("anthropic_api_key") is not None,
            cloud_availability.unavailable_models(),
            local_models("llamacpp"),
            local_models("mlx"),
            local_models("omlx"),
        )
        return choice

    try:
        startup_choice = startup_route()
        # T6's planner must stay local even when a later turn selects a cloud model. Keep the
        # startup local choice available to Brain.stream; it is never used as the answering model.
        aura.planner_choice = startup_choice
        aura.select_model(startup_choice)
    except ValueError as e:
        # An unavailable startup preference must not make Aura unusable. Keep its local default,
        # tell the settings panel why it was skipped, and re-evaluate it on a later automatic turn.
        startup_problem = str(e)
    supplied_keeper = keeper is not None
    keeper = keeper or ActiveModelKeeper(aura)
    app = FastAPI(title="Aura Server", docs_url=None, redoc_url=None, openapi_url=None)
    def session_reaches_conversation(live: Any) -> bool:
        """Security T4i-5: Trinity's reply is about to join the open conversation. She read the session's
        copy of the Vault, so what the session was given now reaches this conversation: the link is
        saved first (Aura's ruling A: only when a result comes back). False when it can't be."""
        records = getattr(aura.toolbox, "lineage", None)
        if records is None:
            return True
        try:  # a session that ended meanwhile is still reached through Neo's own holder, which every session is linked into
            records.passes(lineage.holder("neo", live.root.name) if live is not None else lineage.NEO, aura._holder())
        except (OSError, ValueError):
            log.warning("Trinity's reply wasn't kept in the conversation: its link couldn't be recorded")
            return False
        return True

    def neo_gate(method: str, path: str) -> str | None:
        """Security T4i-3: Neo's request through the app, before any route runs. Returns why it is
        refused, or None.

        Stopping work is never refused and records nothing. While any hold is active he is kept to the
        open conversation and his own sessions (NEO_UNDER_HOLD): other routes show other work's
        content (a build's specification, a task's diff), which nothing here can link to him. And
        while a hold reaches him or the open conversation, the app is closed to him. Only a request
        that is let through is linked: the open conversation into his holder (he can read it), and on
        a chat message his holder into the conversation. A refused one leaves the conversation as it
        was (code review, 2026-12-23)."""
        if NEO_STOPS.match(path):
            return None
        records = getattr(aura.toolbox, "lineage", None)
        try:
            policy = aura.toolbox.vault.policy()
            if policy.restricted and (records is None or not NEO_UNDER_HOLD.match(path)
                                      or records.blocks(lineage.NEO, policy) or aura._held()):
                return HOLD_REFUSAL
            if records is not None:
                records.begin(lineage.NEO)
                records.passes(aura._holder(), lineage.NEO)
                if method.upper() == "POST" and NEO_SPEAKS.match(path):
                    records.passes(lineage.NEO, aura._holder())
        except (OSError, ValueError):
            return "Neo's request couldn't be recorded, so it wasn't carried out."
        return None

    app.add_middleware(Guard, token=token, neo_gate=neo_gate)
    turn = threading.Lock()  # one turn at a time: Aura has a single user and conversation
    app.state.turn = turn
    app.state.download_progress = Progress()
    app.state.model_pull = threading.Lock()  # one disk-heavy Ollama pull at a time
    app.state.model_prepare_generation = 0
    app.state.model_prepare_generation_lock = threading.Lock()
    # A picker request is asynchronous because loading a local model can take minutes. The
    # transition itself must still be exclusive: an older request must not unload or replace the
    # model selected by a newer request after the newer request has started.
    app.state.model_prepare_lock = threading.RLock()

    def unload_ollama_models(keep: str | None = None,
                             reason: str = "another model was chosen") -> None:
        """Unload every resident Ollama model except the one about to be selected."""
        for name in loaded_ollama_models(aura.settings):
            if name == keep:
                continue
            if ModelKeeper(aura.settings.base_url, name, 0).warm():
                aura.toolbox.audit.record("local_model_unloaded", model=name, provider="ollama",
                                          reason=reason)

    def prepare_selected_model(choice: ModelChoice) -> None:
        """Evict every local model that cannot coexist with the selected model."""
        ollama_models = local_models("ollama") if choice.provider == "ollama" else None
        if ollama_models is not None and choice.model not in ollama_models:
            raise LocalModelError(f"Aura can't find the Ollama model '{choice.model}'.")
        unload_ollama_models(keep=choice.model if choice.provider == "ollama" else None)

    def warm_selected_model(choice: ModelChoice) -> None:
        """Preload a picker-selected Ollama model after the old local models are gone."""
        if choice.provider != "ollama":
            return
        ollama_models = local_models("ollama")
        if choice.model not in ollama_models:
            raise LocalModelError(f"Aura can't find the Ollama model '{choice.model}'.")
        ModelKeeper(aura.settings.base_url, choice.model, aura.settings.model_keep_alive).warm()

    if not supplied_keeper and not aura._injected_model:
        # Aura runs llama-server itself for a llama.cpp model, and stops it when another model is
        # chosen, when idle, and when Aura quits (docs/model-settings.md §11). Tests don't.
        def unload_ollama() -> None:
            """Before a llama.cpp model loads, unload Ollama's models, so the two never compete for
            GPU memory (a llama-server "Compute error" was seen with gemma4:26b's 16 GB loaded)."""
            unload_ollama_models(reason="a llama.cpp model is loading")

        aura.toolbox.local_server = LocalModelServer(
            aura.settings, aura.toolbox.audit, busy=turn.locked, before_load=unload_ollama,
            before_prepare=prepare_selected_model, prepare_lock=app.state.model_prepare_lock)
    llama: LocalModelServer | None = aura.toolbox.local_server
    broadcast = TurnBroadcast()  # every turn as shown, for the mirror feed (GET /v1/turns/live)
    app.state.broadcast = broadcast
    aura.toolbox.audit.listen(broadcast.publish_activity)  # and Aura's activity, for the Observer
    def cancel_turn() -> None:
        aura.toolbox.developer.stop_tasks()
        cancel = getattr(keeper, "cancel", None)
        if cancel is not None:
            cancel()

    lifecycle = Lifecycle(aura.toolbox.state, turn, on_cancel=cancel_turn)

    def end_stopped(turn_id: str) -> str | None:
        """A stopped turn's end (stream_turn's `on_stop`): no card of it is left waiting, and what
        that dropped without the person having been told is returned, to be sent before the turn ends."""
        aura.drop_stopped_card(turn_id)
        return aura.stopped_reply(turn_id)

    if getattr(aura.toolbox, "containment", None) is not None:
        aura.toolbox.containment.lifecycle = lifecycle  # Security T5-3: a conversation's turn is stopped by its name

        def close_card(conversation: str) -> None:
            """T5-5: the open conversation was stopped with no turn running: its waiting card is dropped,
            as when the user starts a new chat. Its record is already void."""
            if not turn.acquire(timeout=CARD_CLOSE_WAIT_S):  # a turn began meanwhile: it is stopped, and its own end settles it
                return
            try:  # under the turn lock, as every other change to the conversation between turns
                if conversation == aura.thread_id:  # with a card or without: a Developer's unfinished task is ended too
                    with lineage.own_view():
                        aura.close_held_card(STOPPED_BY_HOLD)
            finally:
                turn.release()

        aura.toolbox.containment.close_card = close_card
        try:  # T5-6: nothing from before this start is still running; a stop that waited for its work is confirmed
            aura.toolbox.containment.at_start()
        except Exception:  # the stops stay as they were, which reads as still waiting
            log.warning("the stops couldn't be settled at start", exc_info=True)
    app.state.lifecycle = lifecycle
    masker = aura.toolbox.masker
    moments = MomentReview(aura.settings.data_dir, aura.toolbox.vault, masker.mask)
    aura.toolbox.plans.on_transition = moments.plan

    @app.post("/v1/moments", response_model=None)
    def moment_review(body: MomentDecision, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if asked_by() != "user":
            return _error(403, "Private review requires the owner.")
        try:
            return moments.decide(body)
        except (OSError, ValueError):
            return _error(409, "Refresh Moments. Check the review revision, Vault permissions and local edits.")

    # Saved chats (vault Chats/): the Mac conversation is kept after every turn, and before a new
    # chat starts or an old one opens, so nothing is forgotten until the user deletes its file.
    archive = ChatArchive(aura.toolbox.vault.root, masker.mask, guard=chat_guard(aura.toolbox))

    def chat_id() -> str:
        return aura.toolbox.state.get_meta("chat:mac") or aura.thread_id

    chat_lock = threading.RLock()  # one save, or one change of chat, at a time: a save never mixes two chats
    aura.toolbox.journey_chat = chat_id  # stage J: a project knows a chat by the id it is saved under

    def save_chat() -> bool:
        """Save the open chat. False if it couldn't be: then don't leave it."""
        with chat_lock:
            try:
                chat, messages = chat_id(), aura.transcript(limit=100_000, full=True)
                aura.keep_chat_mark(chat)  # read after the text and saved before it: never the older of the two (R2)
                archive.save(chat, messages, holder=aura._holder())
            except ChatOnHold:
                # The chat's own file is held: it is left exactly as it is. Its conversation is on hold too
                # (it wrote that file), so at most a turn that was in flight when the flag landed isn't in
                # the file. Leaving the chat goes on: a hold must never trap the user in a conversation.
                log.info("the open chat's file is held, so it wasn't saved again")
                return True
            except (OSError, sqlite3.Error):
                log.exception("couldn't save the chat")
                return False
            return True

    if chat_id() != aura.thread_id:  # a reopened chat: marked before its first message, not at its first save
        try:
            aura.keep_chat_mark(chat_id())
        except (OSError, sqlite3.Error):
            log.exception("couldn't check the open chat's private mark")

    def let_go_of_chat() -> None:
        """The open chat's file is safe from here on, whatever fails next: later turns save under a new id.
        Raises, before anything is deleted, if that can't be recorded."""
        aura.toolbox.state.set_meta("chat:mac", uuid.uuid4().hex)

    UNSAVED_CHAT = "This chat couldn't be saved, so Aura stayed in it. Check that the Vault's disk has space, then try again."
    UNSAVED_HOLDS = ("This chat couldn't be saved because the security holds can't be read, so Aura stayed in it. "
                     "Nothing was lost. Try again once the holds can be read.")

    def unsaved() -> str:
        """Why the open chat couldn't be saved, for the user."""
        try:
            return UNSAVED_HOLDS if aura.toolbox.vault.policy().unavailable else UNSAVED_CHAT
        except Exception:  # noqa: BLE001 - the message must never be what fails
            return UNSAVED_CHAT

    app.state.last_active = 0.0  # time.monotonic() of the last chat or approval
    sleeper: IdleSleep | None = None  # set below for the installed app (not tests)
    app.state.sleeper = None  # the same, where Sleep Mode changes read it (a test can stand one in)

    def mark_active() -> None:
        """A message, an approval or a model pick: Aura isn't idle."""
        app.state.last_active = time.monotonic()
        if sleeper is not None:
            sleeper.active()

    def set_sleep_mode(previous: SleepMode, current: SleepMode) -> None:
        """Apply a user's resident-model preference without changing Ollama's global defaults.
        Sleep Mode takes effect after the idle time (IdleSleep), not when it is switched on;
        while Aura is already asleep, the change applies at once."""
        normal = aura.settings.model_keep_alive
        asleep = bool(getattr(app.state.sleeper, "asleep", False))
        if asleep:
            # While asleep, changing the resident Sleep model is itself a model switch. Do not
            # warm the previous resident and the new resident together: evict first, then keep
            # exactly the newly selected model alive. Loading can take minutes, so it runs in the
            # background (the settings request returns at once) under the model-transition lock.
            def switch() -> None:
                with app.state.model_prepare_lock:
                    if current.enabled:
                        unload_ollama_models(keep=current.model, reason="Sleep Mode model changed")
                        ModelKeeper(aura.settings.base_url, current.model, -1).warm()
                    else:
                        unload_ollama_models(reason="Sleep Mode disabled")

            threading.Thread(target=switch, name="aura-sleep-model", daemon=True).start()
            return
        if previous.enabled and (not current.enabled or previous.model != current.model):
            # Disabling Sleep Mode returns the old model to Aura's ordinary idle lifecycle.
            ModelKeeper(aura.settings.base_url, previous.model, normal).warm_soon()

    def load_local(choice: ModelChoice, generation: int | None = None) -> None:
        """Load a chosen local model now (at launch, or when the chat box picks one): a llama.cpp
        or MLX model starts its local OpenAI-compatible server, and any other choice stops it. A problem is reported by the
        next turn on that model. Never for a test's injected model (it has no real runtime)."""
        if aura._injected_model:
            return
        def current() -> bool:
            if generation is None:
                return True
            with app.state.model_prepare_generation_lock:
                return generation == app.state.model_prepare_generation
        try:
            with app.state.model_prepare_lock:
                if not current():
                    log.info("skipping stale local model preparation for %s:%s", choice.provider, choice.model)
                    return
                if llama is not None:
                    llama.prepare(choice)
                    # A newer picker choice may have arrived while a large model was loading. Do not
                    # leave the stale runtime resident; the current generation will prepare its choice.
                    if not current():
                        llama.stop("a newer model was chosen")
                        return
                # The real LocalModelServer performs this inside its shared transition lock. Test
                # doubles and injected stand-ins do not have that hook, so keep the fallback here.
                if llama is None or not isinstance(llama, LocalModelServer):
                    prepare_selected_model(choice)
                if not current():
                    return
                warm_selected_model(choice)
        except LocalModelError as e:
            log.warning("couldn't load %s: %s", choice.model, e)

    def warm_startup_models() -> None:
        """Preload a verified local startup choice. (Sleep Mode's model loads only once Aura has
        been idle: IdleSleep.)"""
        if startup_choice is not None:
            load_local(startup_choice)

    # Do this in the server's background, not on the SwiftUI main thread. Test and injected
    # models deliberately skip it: only the installed app should reserve real model memory.
    if not supplied_keeper and not aura._injected_model:
        threading.Thread(target=warm_startup_models, name="aura-startup-model", daemon=True).start()

        def ollama(keep_alive: str | int) -> Callable[[str], None]:
            return lambda model: ModelKeeper(aura.settings.base_url, model, keep_alive).warm()

        sleeper = IdleSleep(
            keep_alive_seconds(aura.settings.model_keep_alive), busy=turn.locked, sleep_mode=routing.sleep_mode,
            loaded=lambda: loaded_ollama_models(aura.settings), unload=ollama(0), keep=ollama(-1),
            release=ollama(aura.settings.model_keep_alive),
            stop_llama=lambda reason: llama.stop(reason) if llama is not None else None,
        )
        app.state.sleeper = sleeper

        def sleep_when_idle() -> None:
            while True:
                time.sleep(15)
                try:
                    sleeper.check()
                    moments.expire()
                except Exception:  # noqa: BLE001 — keep watching after one failed sweep
                    log.exception("idle sleep check failed")

        threading.Thread(target=sleep_when_idle, name="aura-idle-sleep", daemon=True).start()

        def sweep_temporary_files() -> None:
            """The temporary folder's cadence: shortly after launch, then once a day."""
            (aura.toolbox.vault.root / SCRATCH).mkdir(exist_ok=True)  # the vault's temporary folder
            time.sleep(60)
            while True:
                try:
                    if swept := aura.toolbox.vault.sweep_scratch():
                        log.info("moved %d stale temporary item(s) to the Trash", len(swept))
                except Exception:  # noqa: BLE001 — try again tomorrow
                    log.exception("temporary folder sweep failed")
                try:  # the Map's marked section: file counts and last-changed dates per part (F5)
                    if vault_map.refresh(aura.toolbox.vault) == "refreshed":
                        log.info("refreshed the state section of the Map of the Ascent")
                except Exception:  # try again tomorrow
                    log.exception("map refresh failed")
                try:  # the change store's retention: 90 days or 2 GB (Trust Ledger B1)
                    if (store := aura.toolbox.vault.changes) is not None and (expired := store.sweep()):
                        log.info("expired %d kept earlier version(s) from the change store", len(expired))
                except Exception:  # try again tomorrow
                    log.exception("change store sweep failed")
                time.sleep(24 * 3600)

        threading.Thread(target=lineage.in_background("job:scratch-sweep", sweep_temporary_files), name="aura-scratch-sweep", daemon=True).start()

        def watch_holds() -> None:
            """Security T5-5: the owner flags a file from their own terminal, in another process. When the
            holds here change, every piece of work in flight that they now reach is stopped."""
            seen, settled, reported, archived = None, True, None, None
            while True:
                try:
                    seen, settled = hold_watch(aura.toolbox, seen)
                    reported = scout_follows_holds(aura.toolbox, reported)
                    archived = librarian_follows_holds(aura.toolbox, archived)
                except Exception:  # keep watching after one failed look
                    log.exception("the hold watch failed")
                    settled = False
                time.sleep(HOLD_WATCH_S if settled else HOLD_RETRY_S)

        threading.Thread(target=lineage.in_background("job:hold-watch", watch_holds), name="aura-hold-watch", daemon=True).start()

        # Sprint 8: the Librarian brings Knowledge/Builds level with the build records (a build that ended while
        # the server was down, the builds from before it), on its own thread: the start never waits for the Vault.
        threading.Thread(target=lineage.in_background("job:librarian", lambda: archive_builds(aura.toolbox)),
                         name="aura-librarian", daemon=True).start()

    def idle(quiet_for: float = 300) -> bool:
        """Low activity: no turn running, no audit in progress, and nothing asked for a while."""
        return (not turn.locked() and time.monotonic() - app.state.last_active >= quiet_for
                and not any(t.stage in ("staging", "auditing") for t in aura.toolbox.workshop.tasks.values()))  # fmt: skip

    app.state.idle = idle

    def reload_between_turns() -> None:
        with turn:  # waits for a running turn to end (a flagged skill already refuses to run)
            aura.reload_tools()

    aura.toolbox.continuous.on_change = reload_between_turns

    def busy() -> JSONResponse:
        return _error(409, "Aura is busy with another turn.")

    def set_up(t: Turn, work: Callable[[], Response], said: str) -> Response:
        """A turn from its beginning until its stream takes it over (stream_turn ends it from there).
        Whatever goes wrong in between ends the turn and is answered with `said`. A turn that was
        begun and never ended holds the turn lock, and every later message is then refused as busy
        until the server is restarted (code review, 2026-12-25: only the refusals each route names
        ended it, so the state store failing as a message arrived did not). Ending a turn twice is a
        no-op, so the refusals that end it themselves are unchanged. Where the turn's end can't be
        recorded either, the lock is free all the same and health names the turn's own error
        (Lifecycle.end), and the answer is still `said`."""
        try:
            return work()
        except Exception as e:
            log.exception("a turn failed while it was set up")  # the detail stays in server.log
            try:
                lifecycle.end(t, "failed", f"{type(e).__name__}: {masker.mask(str(e))}")
            except Exception:
                log.exception("the failed turn couldn't be recorded")
            return _error(500, said)

    def lifecycle_state() -> dict:
        return {**lifecycle.status(), "recoverable": len(aura.toolbox.developer.recovery()),
                "recovery_note": aura.recovery_note}  # fmt: skip

    @app.get("/v1/health")
    def health() -> dict:
        nonlocal startup_problem
        if startup_problem is not None:
            # A startup model can become ready after launch (llama-server loads its model slowly).
            # Clear the problem once it can run; the next automatic turn selects it by role.
            try:
                startup_route()
                startup_problem = None
            except ValueError:
                pass
        s, tb = aura.settings, aura.toolbox
        loaded = keeper.loaded()
        # A local daemon that cannot answer its non-generating status endpoint is unavailable.
        # Cloud providers have no free, provider-neutral readiness probe, so unknown stays honest.
        model_state = ("unavailable" if startup_problem or (aura.active_model.provider in LOCAL_PROVIDERS and loaded is None)
                       else "loaded" if loaded is True else "idle" if loaded is False else "unknown")
        if (model_state == "idle" and aura.active_model.provider in ("llamacpp", "mlx", "omlx") and llama is not None
                and llama.loading(aura.active_model.model)):
            model_state = "loading"
        optional = connections.public()
        connection_attention = [c["label"] for c in optional
                                if c.get("problem") or (c.get("live") or {}).get("state") == "problem"]
        agent_health = workshop.agents.health()
        governance_attention = bool(connection_attention or agent_health["state"] in {"attention", "unknown"}
                                    or tb.continuous.alerts())
        return {
            "status": "ok",
            "model": aura.active_model.model,
            "model_loaded": loaded,
            "search_mode": tb.search.mode,
            "vault": str(tb.vault.root),
            "busy": turn.locked(),
            "awaiting_approval": aura.awaiting_approval,
            "runtime_health": {"state": model_state, "provider": aura.active_model.provider,
                               "model": aura.active_model.model,
                               "detail": (startup_problem or ("The local model service is unavailable." if model_state == "unavailable"
                                          else "Model loaded." if model_state == "loaded" else "Loading the model." if model_state == "loading"
                                          else "Model will load on the next turn." if model_state == "idle"
                                          else "Provider readiness cannot be checked without a model request."))},
            "governance_health": {"state": "attention" if governance_attention else "healthy",
                                  "agent": agent_health, "optional_connection_attention": connection_attention},
            **lifecycle_state(),
        }

    def task_model(override: TaskOverride) -> ModelChoice:
        """The model of the task that is recorded, with Aura on it. A code request in between leaves
        her on the small local model it chose, and "the task's model answers" was then true of that
        one for every chat turn after, for as long as the task stayed recorded (code review,
        2026-12-25). Nothing is switched where she is on the task's model already."""
        aura.select_model(override.choice)
        return aura.active_model

    def choose_turn_model(text: str, developer_choice: str | None, model: ModelChoiceIn | None,
                          ) -> tuple[ModelChoice, str | None, str | None]:
        """The model for one turn, the same way for the Mac panel and Slack: the user's pick, or
        automatic routing by role (a code request goes to the preferred Developer). Selects it on
        Aura and returns (chosen, the notice to show, the Developer if any)."""
        route_notice: str | None = None
        developer = developer_choice
        installed = {row.name.removeprefix("skill_") for row in aura.toolbox.skills.capabilities()}
        role = infer_role(without_commands(text, installed), developer_choice)
        if developer is None and skill_command(text):
            role = "chat"
        elif developer is None and model is None and role == "coding":
            # A diagnostic or review request can mention code without requesting a Developer handoff.
            # A skill matched only by its command pattern (web_browsing) says nothing about whether the
            # request is for code: "open docs.example.com and implement the handler" still goes to the Developer.
            available = [row for row in aura.toolbox.skills.capabilities()
                         if row.name.removeprefix("skill_") not in PATTERN_ONLY]  # fmt: skip
            if select_capabilities((row.name for row in available), text, available):
                role = "chat"
        if aura.task_override is not None and not aura._plan_running() and aura._pending is None:
            aura.end_task_if_possible("the task ended")  # e.g. its plan was stopped from the progress line
        if model is not None:
            if developer_choice is not None:
                raise ValueError("Choose either an Aura chat model or a Developer, not both.")
            chosen = ModelChoice(model.provider, model.model).validate()
            if (not aura._injected_model and chosen.provider == "ollama"
                    and chosen.model not in installed_ollama_models(aura.settings)):
                raise ValueError(f"Download the local model before using it: {chosen.model}.")
            if not aura._injected_model and chosen.provider == "llamacpp" and chosen.model not in local_models("llamacpp"):
                raise ValueError(f"Aura can't find the llama.cpp model {chosen.model} in "
                                 f"{aura.settings.llamacpp_models_dir}, or llama.cpp isn't installed.")
            if not aura._injected_model and chosen.provider == "mlx" and chosen.model not in local_models("mlx"):
                raise ValueError(f"Aura can't find the MLX model {chosen.model}. Download it from Models → Local first.")
            if not aura._injected_model and chosen.provider == "omlx" and chosen.model not in local_models("omlx"):
                raise ValueError(f"Aura can't find the oMLX model {chosen.model}. Download it from Models → Local first.")
            override = aura.task_override
            if override is not None and chosen in (override.choice, override.previous):
                # The chat box still shows the model it had before the advice (or the advised one):
                # not a new pick, so the task's model answers until the task ends (T7).
                return task_model(override), None, None
            if override is not None:
                # The user's own pick wins, and ends the task by going straight to it: the model from
                # before the advice isn't built on the way, so one that no longer can be doesn't stand
                # between the user and another model (code review, 2026-12-25).
                aura.end_task("the user picked another model", to=chosen)
            aura.select_model(chosen)
        elif (aura.task_override is not None and developer_choice is None
              and role != "coding"):  # a code request still goes to the Developer
            return task_model(aura.task_override), None, None
        else:
            # A code request is delegated through the user's preferred Developer harness.
            # Use the smallest ready local model while the Developer works. The Developer
            # itself remains the coding agent; a cloud chat model is never substituted for it.
            if role == "coding" and developer is None:
                developer = routing.coding_engine()
            if developer is not None:
                if aura._injected_model:
                    # Offline embeddings do not have an Ollama catalog.  Their configured
                    # local choices stand in for it so tests never contact a real daemon.
                    sizes = {name: 0 for name in local_models("ollama")}
                else:
                    sizes = usable_ollama_model_sizes(aura.settings)
                chosen = smallest_usable_ollama_model(sizes)
                developer_label = "Claude Code" if developer == "claude" else "Codex"
                if chosen is not None:
                    route_notice = (f"Aura will preload the smallest available local model '{chosen.model}' "
                                    f"while {developer_label} works.")
                elif aura.active_model.provider in LOCAL_PROVIDERS:
                    # No Ollama model, but Aura is already answering on a local one (oMLX, MLX,
                    # llama.cpp). Keep it: nothing new is loaded, and the handoff stays local.
                    chosen = aura.active_model
                    route_notice = (f"Aura will keep its current local model '{chosen.model}' "
                                    f"while {developer_label} works.")
                else:
                    raise ValueError(
                        "Claude Code and Codex need a local model for Aura's final handoff. Start Ollama, "
                        "oMLX, MLX or llama.cpp with a local model, then try again."
                    )
            else:
                chosen, route_notice = automatic_model_choice(
                    routing,
                    role,
                    local_models("ollama"),
                    aura.toolbox.secrets.get("anthropic_api_key") is not None,
                    cloud_availability.unavailable_models(),
                    local_models("llamacpp"),
                        local_models("mlx"),
                        local_models("omlx"),
                )
            aura.select_model(chosen)
            if developer is not None and chosen.provider == "ollama" and not aura._injected_model:
                # A Developer can work for a while before Aura needs its local model, so it
                # is useful to preload it in parallel.  A normal Aura turn begins inference
                # immediately; a second empty generation there competes for the same local
                # runtime and makes the visible reply slower.
                ModelKeeper(aura.settings.base_url, chosen.model, aura.settings.model_keep_alive).warm_soon()
        return chosen, route_notice, developer

    @app.post("/v1/chat")
    def chat(body: ChatIn) -> Response:
        t = lifecycle.begin("chat", "mac", aura.thread_id)
        if t is None:
            return busy()
        return set_up(t, lambda: chat_turn(body, t), MESSAGE_NOT_STARTED)

    def chat_turn(body: ChatIn, t: Turn) -> Response:
        """The message's turn, begun: set it up and hand it to its stream."""
        mark_active()
        if (body.trinity or body.plan) and not aura.trinity:
            lifecycle.end(t, "refused", "no Neo session")
            return _error(409, f"{names().agent('neo')}'s session has ended, so {names().agent('trinity')} isn't "
                               "here. Choose who to send to again.")
        if body.plan:
            if body.developer is None:  # Trinity plans on an engine that reads Neo's workspace, as her other turns do
                lifecycle.end(t, "refused", "no engine for the plan")
                return _error(409, "Trinity plans on Codex or Claude Code. Choose one in Send to.")
            try:  # the server's own words, from its stored blueprint: never the client's text (Aura's ruling Q5)
                due = trinity_agent.due()  # the first plan, the Learn draft or the next cycle's plan (P9, P10)
                body = body.model_copy(update={"text": trinity_agent.plan_request(due)})
            except TrinityError as e:
                lifecycle.end(t, "refused", str(e))
                return _error(409, str(e))
        if body.developer is not None and aura.trinity:
            # A Neo session is live: Codex or Claude Code in the chat box is Trinity's engine, reading
            # Neo's workspace read-only. It never becomes a Vault task or reaches Neo by itself.
            asked_of = getattr(trinity_agent, "live_session", lambda: None)()  # T4i-5: the session she reads, before it can end
            try:
                events = trinity_agent.turn(body.text, body.developer, t.cancel, **({"automatic": True, "due": due} if body.plan else {}))
            except TrinityError as e:
                lifecycle.end(t, "refused", str(e))
                return _error(409, str(e))
            text = asked_line(due) if body.plan and due else body.text

            def remember(state: str, reply: str, card: ApprovalNeeded | None) -> None:
                # Trinity's turn joins Aura's conversation, so ChatView keeps it after a restart.
                if state == "done" and reply.strip():
                    live = getattr(trinity_agent, "live_session", lambda: None)()
                    if session_reaches_conversation(asked_of or live):  # T4i-5: linked first, or her reply isn't kept in it
                        aura.record_exchange(text, reply)
                    # A plan in her reply: the server keeps its own copy for the plan card (P3).
                    if live is not None and not (body.plan and due.startswith("learn")):  # a Learn draft is never a plan
                        hol_agent.propose_plan(live, reply, body.developer, automatic=body.plan)
                save_chat()

            return stream_turn(events, lifecycle, t, keeper, check_cold=False, masker=masker,
                               # a plan request is the server's: other devices never see it as what the user said
                               broadcast=broadcast, said=None if body.plan else body.text, provider=body.developer,
                               on_end=remember,
                               actor="trinity")
        try:
            chosen, route_notice, developer = choose_turn_model(body.text, body.developer, body.model)
            aura.validate_chat_input(body.text)
            events = aura.stream(body.text, developer=developer, turn_id=t.id, cancel=t.cancel)
            if route_notice:
                events = noticed(route_notice, events)
        except InputLimitError as e:
            lifecycle.end(t, "refused", str(e))
            return _error(422, str(e))
        except (RuntimeError, ValueError) as e:  # an approval is pending, or a selected model is not ready
            lifecycle.end(t, "refused", str(e))
            return _error(409, str(e))
        generation = moments.generation
        observe = asked_by() == "user" and not body.developer and moments.options.recognition

        def finalized(state, reply, card):
            save_chat()
            if observe and state == "done" and card is None and reply.strip():
                try:
                    moments.turn(aura.thread_id, t.id, body.text, body.expression, generation)
                except Exception as error:  # noqa: BLE001 — protect chat without logging user text
                    log.warning("Skipped Moment observation (%s)", type(error).__name__)

        return stream_turn(events, lifecycle, t, keeper, check_cold=True, masker=masker, holder=aura._holder(),
                           on_stop=lambda: end_stopped(t.id),
                           selected_model=chosen if body.model is None else None,
                           cloud_availability=cloud_availability, vault_root=aura.settings.vault_dir,
                           broadcast=broadcast, said=body.text, provider=chosen.provider,
                           on_end=finalized)

    @app.post("/v1/chat/capacity")
    def chat_capacity(body: ChatCapacityIn | None = None) -> dict:
        """Expose the current model-aware composer capacity for the native client."""
        # Model selection is already applied by /v1/models/prepare. The optional field is kept in
        # the wire shape for forward compatibility; changing the active model here would race a
        # turn and make a read-only capacity request mutate state.
        return aura.chat_input_capacity()

    @app.post("/v1/approvals")
    def approvals(body: ApprovalsIn, request: Request) -> Response:
        if is_neo(request.headers):  # The ONE: never a core card
            vault = aura.toolbox.vault

            def fenced(path: str) -> str | None:  # on the path as the write will resolve it (code review)
                try:
                    return vault.fence_problem(vault.rel(vault.resolve(path)), "neo")
                except VaultError:
                    return None  # the write itself refuses it
            why = neo_card_refusal((aura.pending() or {}).get("actions") or [], fenced=fenced)
            if why:
                return _error(403, why)
        t = lifecycle.begin("approval", "mac", aura.thread_id)
        if t is None:
            return busy()
        return set_up(t, lambda: answer_turn(body, t), ANSWER_NOT_STARTED)

    def answer_turn(body: ApprovalsIn, t: Turn) -> Response:
        """The answer's turn, begun: set it up and hand it to its stream."""
        mark_active()
        on_end = None
        origin, reply_to = aura.pending_origin()  # before resume() clears it
        if origin == "slack" and reply_to and getattr(app.state, "remote", None) is not None:
            # A Slack card answered on the Mac: the Mac streams it as usual, and the rest of the
            # turn goes back to the Slack thread once, at the end (docs/unified-command-stream.md §4.4).
            def on_end(state: str, reply: str, card: ApprovalNeeded | None) -> None:
                app.state.remote.deliver(reply_to, reply, card, state)
        deliver = on_end

        def on_end(state: str, reply: str, card: ApprovalNeeded | None) -> None:  # noqa: F811
            if deliver is not None:
                deliver(state, reply, card)
            save_chat()
        try:
            events = aura.resume([a.model_dump() if isinstance(a, EditedApproval) else a for a in body.approvals],
                                 approval_id=body.approval_id, turn_id=t.id, cancel=t.cancel)  # fmt: skip
        except StaleApproval as e:  # an old card, an answer already given, or permissions changed
            lifecycle.end(t, "refused", str(e))
            return JSONResponse({"error": str(e), "stale": True, "pending": aura.pending()}, status_code=409)
        except RuntimeError as e:  # nothing pending
            lifecycle.end(t, "refused", str(e))
            return _error(409, str(e))
        except ValueError as e:  # wrong number of decisions; the approval stays pending
            lifecycle.end(t, "refused", str(e))
            return _error(422, str(e))
        return stream_turn(events, lifecycle, t, keeper, check_cold=False, masker=masker, holder=aura._holder(),
                           on_stop=lambda: end_stopped(t.id),
                           vault_root=aura.settings.vault_dir, broadcast=broadcast, on_end=on_end,
                           provider=aura.active_model.provider)

    @app.post("/v1/stop")
    def stop(body: StopIn) -> dict:
        """Stop the running turn (the Mac panel's or Slack's) and wait until it has been cleaned
        up: the step in progress ends, a Developer's container is stopped, the turn is released.
        Idempotent: stopping nothing, or a turn that already ended, changes nothing."""
        return lifecycle.stop(body.turn_id)

    # ── Undo and Edit (Trust Ledger B2, T6): the user's own actions on an agent's change. Neo is
    # refused here by the Guard (his header) at every Belief level, and agents have no token. ──

    def change_record(change_id: str) -> dict:
        record = changes.find(aura.toolbox.audit, change_id)
        if record is None:
            raise changes.ChangeError("There is no change with that id.", 404)
        return record

    def change_problem(error: Exception) -> JSONResponse:
        if isinstance(error, changes.ChangeError):
            return JSONResponse({"error": str(error), **error.detail}, status_code=error.status)
        if isinstance(error, StaleWriteError):
            return _error(409, "The file changed while it was being written. Look at it again first.")
        return _error(400, str(error))

    def commit_in_project(record: dict, verb: str) -> None:
        """A change inside Aura/ (the project copy) is also a commit in its history (B2)."""
        project = aura.settings.project_sandbox_dir
        try:
            prefix = project.resolve().relative_to(aura.toolbox.vault.root).as_posix() + "/"
        except (OSError, ValueError):
            return
        if record["path"].startswith(prefix):
            VaultRepo(project, aura.toolbox.audit).commit(f"user: {verb} {record['id']} ({record['path']})",
                                                          [record["path"][len(prefix):]])

    @app.get("/v1/changes")
    def changes_list(limit: int = Query(200, ge=1, le=1000), actor: str = Query("", max_length=60),
                     session: str = Query("", max_length=80), path: str = Query("", max_length=300)) -> dict:
        """The Observer's Changes view (B2, T8): agent changes, newest first, with flags and what followed."""
        return {"changes": changes.listing(aura.toolbox.audit, aura.toolbox.vault.changes, limit, actor, session, path)}

    @app.post("/v1/changes/{change_id}/flag")
    def change_flag(change_id: str, body: FlagIn) -> Response:
        """Mark an agent's change as wrong, with the user's note (B2). It changes no file."""
        try:
            record = change_record(change_id)
        except (changes.ChangeError, VaultError) as error:
            return change_problem(error)
        aura.toolbox.audit.record("change_flagged", change=record["id"], path=record["path"], note=body.note, by="user")
        return JSONResponse({"flagged": record["id"]})

    @app.get("/v1/changes/{change_id}")
    def change_show(change_id: str) -> Response:
        try:
            record = change_record(change_id)
            neo = asked_by() == "neo"
            with asked_by_actor("user"):  # read-only: describe it whole, then decide what Neo may see
                shown = changes.describe(aura.toolbox.vault, record)
            if neo and (why := personal(str(record.get("path") or ""), json.dumps(shown, default=str))):
                return _error(403, personal_refusal(why))  # by its name or what it holds: never Neo's to read
            return JSONResponse(shown)
        except (changes.ChangeError, VaultError) as error:
            return change_problem(error)

    @app.post("/v1/changes/{change_id}/undo")
    def change_undo(change_id: str, body: UndoIn) -> Response:
        try:
            record = change_record(change_id)
            output = changes.undo(aura.toolbox.vault, record, body.confirm_sha256)
        except (changes.ChangeError, VaultError) as error:  # StaleWriteError is a VaultError
            return change_problem(error)
        commit_in_project(record, "undo")
        return JSONResponse({"output": output})

    @app.post("/v1/changes/{change_id}/edit")
    def change_edit(change_id: str, body: ChangeEditIn) -> Response:
        try:
            record = change_record(change_id)
            output = changes.edit(aura.toolbox.vault, record, body.content, body.expected_sha256)
        except (changes.ChangeError, VaultError) as error:  # StaleWriteError is a VaultError
            return change_problem(error)
        commit_in_project(record, "edit")
        return JSONResponse({"output": output})

    # ── Corrections (Trust Ledger B3, T7): only the user creates, edits or retires one. Neo's header
    # is refused by the Guard and agents have no token; corrections are part of the core. ──

    def correction_view(c: Any, counts: dict[str, int]) -> dict:
        return {**dataclasses.asdict(c), "held": counts.get(c.id, 0)}

    def held_counts() -> dict[str, int]:
        return Counter(str(e.get("correction")) for e in aura.toolbox.audit.scan() if e.get("event") == "correction_held")

    @app.get("/v1/corrections")
    def corrections_list() -> dict:
        counts = held_counts()
        return {"corrections": [correction_view(c, counts) for c in aura.toolbox.vault.corrections.all()]}

    @app.post("/v1/corrections")
    def correction_add(body: CorrectionIn) -> Response:
        try:
            made = aura.toolbox.vault.corrections.add(body.text, body.scope, body.fence, body.changes)
        except ValueError as error:
            return _error(422, str(error))
        aura.toolbox.audit.record("correction_added", correction=made.id, scope=made.scope, fence=made.fence,
                                  changes=made.changes)
        return JSONResponse({"correction": correction_view(made, {})})

    @app.post("/v1/corrections/{correction_id}")
    def correction_update(correction_id: str, body: CorrectionUpdateIn) -> Response:
        try:
            changed = aura.toolbox.vault.corrections.update(
                correction_id, text=body.text, scope=body.scope, fence=body.fence, clear_fence=body.clear_fence,
                retired=body.retired)
        except KeyError:
            return _error(404, "There is no correction with that id.")
        except ValueError as error:
            return _error(422, str(error))
        aura.toolbox.audit.record("correction_retired" if changed.retired else "correction_updated",
                                  correction=changed.id, scope=changed.scope, fence=changed.fence)
        return JSONResponse({"correction": correction_view(changed, held_counts())})

    @app.get("/v1/concepts", response_model=None)
    def concepts_list() -> dict | Response:
        """The Concept Ledger: what Aura proposes, and the concepts the user approved (reflective-synthesis.md)."""
        try:
            entries = aura.toolbox.concepts.entries()
        except ConceptError as error:
            return _error(503, str(error))
        if lineage.current() is not None:  # T4h: Neo's request: each concept shown is linked into him, or left out
            entries = aura.toolbox.concepts.shown(entries)
        return {"pending": [asdict(c) for c in reversed(entries) if c.state == "proposed"],
                "approved": [asdict(c) for c in reversed(entries) if c.state == "approved"]}

    @app.post("/v1/concepts/{concept_id}", response_model=None)
    def concepts_change(concept_id: str, body: ConceptIn) -> dict | Response:
        """The user's decision on one concept. Nothing else approves one."""
        edits = body.edits.model_dump(exclude_none=True) if body.edits else None
        try:
            return {"concept": asdict(aura.toolbox.concepts.change(concept_id, body.action, edits))}
        except KeyError:
            return _error(404, "There is no concept with that id.")
        except PermissionError as error:
            return _error(409, str(error))
        except ValueError as error:
            return _error(422, str(error))
        except ConceptError as error:
            return _error(503, str(error))

    @app.get("/v1/resolution", response_model=None)
    def resolution_list() -> dict | Response:
        """What finished plans propose, and the entries the user approved (resolution-design.md)."""
        try:
            return aura.toolbox.resolution.view()
        except ResolutionError as error:
            return _error(503, str(error))

    @app.post("/v1/resolution/{entry_id}", response_model=None)
    def resolution_change(entry_id: str, body: ResolutionIn) -> dict | Response:
        """The user's decision on one entry. Nothing else changes an entry."""
        try:
            return {"entry": asdict(aura.toolbox.resolution.change(entry_id, body.action, body.text))}
        except KeyError:
            return _error(404, "There is no entry with that id.")
        except PermissionError as error:
            return _error(409, str(error))
        except ValueError as error:
            return _error(422, str(error))
        except ResolutionError as error:
            return _error(503, str(error))

    @app.get("/v1/scout")
    def scout_report() -> dict:
        """The Improvement Scout's last report: what Aura's own code and records suggest improving next."""
        return aura.toolbox.scout.state()

    @app.post("/v1/scout/items/{key}", response_model=None)
    def scout_decide(key: str, body: ScoutIn) -> dict | Response:
        """The user picks an item (and gets a goal to start from) or dismisses it. Nothing is started here."""
        try:
            return aura.toolbox.scout.decide(key, body.action)
        except KeyError:
            return _error(404, "The report has no item with that key.")
        except ValueError as error:
            return _error(422, str(error))
        except (ScoutError, OSError) as error:
            return _error(503, str(error))

    @app.post("/v1/scout/sources/{source}", response_model=None)
    def scout_switch(source: str, body: ScoutSourceIn) -> dict | Response:
        """The user switches one source off or on. The Scout never does."""
        try:
            return aura.toolbox.scout.switch(source, body.on)
        except ValueError as error:
            return _error(404, str(error))
        except (ScoutError, OSError) as error:
            return _error(503, str(error))

    @app.get("/v1/permissions")
    def permissions() -> dict:
        """Every capability by family with the user's setting, its default, its floor and why a choice is
        locked (Sprint 7, phase 1; permissions.py). For the Permissions page."""
        return aura.toolbox.permissions.view()

    @app.put("/v1/permissions", response_model=None)
    def permissions_change(body: PermissionsIn) -> dict | Response:
        """The user changes settings, or resets a family or everything. Only the user: Neo's marked
        requests are refused before any route runs (neo_belief.NEO_MAY), and no tool reaches the store.
        A floor can't be lowered (409), and under a security hold nothing is loosened (409). It takes
        the turn lock, so the agent is never rebuilt under a turn in flight (Aura's P2, 2026-12-24);
        the change applies from Aura's next turn."""
        store = aura.toolbox.permissions
        if bool(body.changes) == (body.reset is not None):
            return _error(422, "Send the settings to change, or what to reset: one or the other.")
        if not turn.acquire(timeout=PERMISSIONS_WAIT_S):
            return _error(409, "Aura is answering now. Change this when her turn has ended.")
        try:
            try:
                if body.reset is not None:
                    done = store.reset(None if body.reset == "all" else body.reset)
                else:
                    done = store.change([(change.capability, change.setting) for change in body.changes])
            except PermissionRefused as refused:
                return _error(refused.status, str(refused))
            except OSError as error:
                return _error(503, f"The settings couldn't be saved ({type(error).__name__}), so nothing changed.")
            if done:  # the Mac panel's agent now; the Slack chat's own agent at its next turn (one toolbox)
                aura.reload_tools()
        finally:
            turn.release()
        return {"changed": done, **store.view()}

    @app.get("/v1/activity/integrity")
    def activity_integrity() -> dict:
        """Proof of Integrity (Trust Ledger B4, T4): the audit log's chain, Neo_Logs and the workflow records."""
        return hol_agent.integrity()

    @app.get("/v1/activity")
    def activity(limit: int = Query(200, ge=0, le=1000)) -> dict:
        """The Observer's history: the newest audit entries (masked as written, with their kind),
        oldest first, and the feed's current number, so the window follows the feed from there."""
        from aura.audit import described

        entries, latest = aura.toolbox.audit.snapshot(limit, lambda: broadcast.latest)
        return {"entries": [described(e) for e in entries], "latest": latest}

    @app.get("/v1/security/cases", response_model=None)
    def security_cases(response: Response):
        """Security T6: the user's private, read-only view of the active holds, for the Observer.
        Refused to a request the app sends while Neo acts in it (neo_belief.neo_refusal, and again
        here). Nothing here changes a case: flagging and releasing stay the owner's own command."""
        from aura.security_case import cases

        response.headers["Cache-Control"] = "no-store"
        if asked_by() != "user":
            return _error(403, "The security cases are the owner's alone.")
        return cases(aura.toolbox)

    @app.get("/v1/turns/live")
    async def turns_live(after: int = -1, hold: float = 600.0) -> StreamingResponse:
        """The mirror feed (SSE): every turn's frames as they happen, each with its `seq`,
        `turn_id` and `origin`. The app draws the turns it didn't start (a Slack command) from it.
        `after`: the last seq seen (reconnecting: what was missed comes first, or a `reset` when
        it's gone); -1 starts from now. The stream ends after `hold` seconds; reconnect then."""
        start = broadcast.latest if after < 0 else after

        async def body() -> AsyncIterator[str]:
            seen, ends = start, time.monotonic() + min(max(hold, 0.0), 600.0)
            yield sse("ready", {"seq": seen})
            while (left := ends - time.monotonic()) > 0:
                frames = await anyio.to_thread.run_sync(broadcast.wait, seen, min(KEEPALIVE, left),
                                                        abandon_on_cancel=True)  # a closed feed returns at once
                if not frames:
                    yield ": waiting\n\n"
                for f in frames:
                    seen = f["seq"]
                    yield sse(f["event"], {**f["data"], "seq": f["seq"], "turn_id": f.get("turn_id"),
                                           "origin": f.get("origin")})  # fmt: skip

        return StreamingResponse(body(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # fmt: skip

    @app.get("/v1/approvals/pending")
    def pending_approval() -> dict:
        """The approval waiting now, e.g. after a restart, so the app can show its card again."""
        return {"pending": aura.pending()}

    @app.get("/v1/conversation")
    def conversation() -> dict:
        """The current conversation (it survives restarts), what's waiting, and what a restart cut short."""
        return {"conversation": aura.thread_id, "messages": aura.transcript(), "pending": aura.pending(),
                "recovery_note": aura.recovery_note}  # fmt: skip

    @app.post("/v1/conversation/new")
    def new_conversation() -> Response:
        if not turn.acquire(blocking=False):
            return busy()
        try:
            with chat_lock:
                if not save_chat():  # the chat being left stays in Chats/
                    return _error(500, unsaved())
                let_go_of_chat()
                aura.new_conversation(end_plan=True)
                hol_agent.forget_earlier_chat()  # a new chat: the next Create session's Trinity starts clean
                aura.toolbox.state.set_meta("chat:mac", aura.thread_id)
        finally:
            turn.release()
        return Response(status_code=204)

    @app.post("/v1/chat/attach")
    def attach_files(body: AttachIn) -> dict:
        """The user's choice for files dropped into ChatView (T3). A file already in the Vault is
        returned as it is; otherwise each is copied into Dropped/YYYY-MM-DD/ or granted a read-only
        read where it is for this conversation (aura.dropped_files). Refusals say why."""
        from aura.dropped_files import DroppedFileRefused

        vault, files = aura.toolbox.vault, []
        for path in body.paths:
            if (inside := vault.dropped.inside_vault(path)) is not None:
                files.append({"path": path, "status": "vault", "vault_path": inside})
                continue
            try:
                if body.mode == "copy":
                    files.append({"path": path, "status": "copied",
                                  "vault_path": vault.dropped.copy_into_vault(path, vault)})
                else:
                    files.append({"path": path, "status": "granted", "granted_path": str(vault.dropped.grant(path))})
            except DroppedFileRefused as e:
                files.append({"path": path, "status": "refused", "reason": str(e)})
            except (OSError, VaultError) as e:
                files.append({"path": path, "status": "refused", "reason": f"It couldn't be copied: {e}"})
        return {"files": files}

    @app.get("/v1/creations/current")
    def current_creation(conversation: str | None = None) -> dict:
        """Stage J: the project a conversation is about, for the panel beside the chat, or none. The
        open conversation's when none is named. It is the user's own view, so entries that stay on this
        Mac are in it; a project a hold reaches answers held with no entries, as a held plan does."""
        store = getattr(aura.toolbox, "creations", None)
        chat = aura.chat_key() if conversation in (None, "", aura.thread_id) else conversation
        found = store.of_chat(chat) if store is not None else None
        if found is None:
            return {"creation": None}
        view = store.view(found.id)
        for entry in view["works"]:  # a written file is looked at now: it may have changed since, or gone
            digest = entry.pop("digest", "")  # the panel is told how the file stands, never its digest
            entry["file"] = written_now(aura.toolbox.vault.root, digest, entry["ref"]) if entry["evidence"] == "file" else ""
        return {"creation": view}

    @app.get("/v1/plans/active")
    def active_plan() -> dict:
        """The running plan, for the app's progress line (docs/orchestration.md T5), or none."""
        from aura.tools.plans import summary

        store = aura.toolbox.plans
        active = store.active() if store is not None else []
        # T4: a path that stopped itself is no longer running, but the app still shows why, until a
        # newer plan exists. It is the newest plan only while nothing runs.
        escalated = None
        if store is not None and not active:
            newest = store.newest()
            escalated = summary(newest) if newest is not None and newest.escalated else None
        if lineage.current() is not None:  # T4f: Neo's request: the plan is linked into him, or it isn't shown
            active = [plan for plan in active[-1:] if store.shown(plan.id)]
            escalated = escalated if escalated is None or store.shown(newest.id) else None
        return {"plan": summary(active[-1]) if active else None, "escalated": escalated}

    @app.post("/v1/plans/gap", response_model=None)
    def answer_gap(body: PlanGapIn) -> dict | Response:
        """The user's choice for something the running plan needs that no tool covers (the Creative
        Process T7): cover it with Python, draft a skill in the Workshop, or skip it. Python and the
        Workshop add a step whose tool keeps its own card; nothing is installed here."""
        from aura.plans import PlanError
        from aura.tools.plans import summary

        store = aura.toolbox.plans
        active = store.active() if store is not None else []
        if not active:
            return _error(409, "No plan is running.")
        try:
            saved = store.change(active[-1].id, lambda p: p.resolve_gap(body.name, body.choice, aura.toolbox.registered))
        except PlanError as e:
            return _error(409, str(e))
        aura.toolbox.audit.record("path_gap_answered", plan=saved.id, gap=body.name, choice=body.choice)
        return {"plan": summary(saved)}

    @app.post("/v1/plans/stop", response_model=None)
    def stop_plan() -> dict | Response:
        """The user's Stop on the running plan (docs/orchestration.md T7): it ends, and every step not
        finished is skipped. A turn running now isn't stopped here (POST /v1/stop does that); its next
        plan step is refused. Idempotent: with no plan running, nothing changes."""
        from aura.plans import PlanError
        from aura.tools.plans import stop_running

        try:
            if turn.acquire(blocking=False):  # between turns: a card left waiting for the plan is dropped too
                try:
                    return {"stopped": aura.stop_plan()}
                finally:
                    turn.release()
            stopped = stop_running(aura.toolbox.plans)  # mid-turn: its next plan step is refused
        except PlanError as e:  # the plan kept changing under a running turn: try again
            return _error(409, str(e))
        return {"stopped": stopped.id if stopped is not None else None}

    @app.get("/v1/chats")
    def chats() -> dict:
        """The saved chats, newest first, and which one is open (saved first, so it is current)."""
        if not turn.locked():
            save_chat()
        return {"current": chat_id(), "chats": archive.list()}

    @app.get("/v1/chats/{chat_id}/messages", response_model=None)
    def chat_messages(chat_id: str) -> dict | Response:
        """A saved or archived chat's messages and their times, to read aloud (chat-read-aloud.md). Read-only:
        nothing is opened, switched or changed."""
        try:
            messages = archive.load(chat_id)  # the user's own view: refused only when the chat's file itself is held
        except ChatOnHold:
            return _error(403, HOLD_REFUSAL)
        if messages is None:
            return _error(404, "There's no saved chat with that id.")
        return {"id": chat_id, "messages": messages}

    @app.post("/v1/chats/open")
    def open_chat(body: ChatOpenIn) -> Response:
        """Make a saved chat the current conversation again: the one being left is saved first."""
        if not turn.acquire(blocking=False):
            return busy()
        try:
            try:
                messages = archive.load(body.id)
            except ChatOnHold:  # the chat's own file is held: its text goes to nobody
                return _error(403, HOLD_REFUSAL)
            if messages is None:
                return _error(404, "There's no saved chat with that id.")
            with chat_lock:
                if not save_chat():
                    return _error(500, unsaved())
                try:
                    let_go_of_chat()
                    hol_agent.forget_earlier_chat()  # another conversation: the Create one before it isn't its background
                    aura.open_chat(body.id, messages)
                    aura.toolbox.state.set_meta("chat:mac", body.id)
                except Exception:  # e.g. its private mark couldn't be restored (R2), so its text wasn't either
                    log.exception("couldn't open the chat")
                    return _error(500, "That chat couldn't be opened. Nothing in it was lost. Try again.")
        finally:
            turn.release()
        # The generic conversation endpoint intentionally returns a bounded, display-safe
        # transcript. A saved chat is the source of truth for a reload, though: return the
        # complete parsed archive so the ChatView shows every message and the exact text the
        # user saved, including conversations longer than the live endpoint's 200-message cap.
        return JSONResponse({"conversation": aura.thread_id, "messages": messages,
                             "pending": aura.pending(), "recovery_note": aura.recovery_note})

    @app.post("/v1/chats/archive")
    def archive_chat(body: ChatArchiveIn) -> Response:
        """Archive or restore a saved transcript without changing its messages."""
        if not turn.acquire(blocking=False):
            return busy()
        try:
            save_chat()
            try:
                if not archive.set_archived(body.id, body.archived):
                    return _error(404, "There's no saved chat with that id.")
            except ChatOnHold:  # the chat's own file is held: it is left exactly as it is
                return _error(403, HOLD_REFUSAL)
            except OSError:  # the rewrite couldn't be recorded, so it wasn't made
                return _error(500, "That chat couldn't be changed just now. Nothing in it was lost. Try again.")
        finally:
            turn.release()
        return JSONResponse({"current": chat_id(), "chats": archive.list()})

    @app.post("/v1/chats/delete")
    def delete_chat(body: ChatOpenIn) -> Response:
        """Delete a saved transcript; deleting the open chat also starts a fresh conversation."""
        if not turn.acquire(blocking=False):
            return busy()
        try:
            with chat_lock:
                current = body.id == chat_id()
                save_chat()
                if not archive.exists(body.id):  # no text is loaded for this
                    return _error(404, "There's no saved chat with that id.")
                if archive.owner_held(body.id):  # a held original is never deleted through Aura
                    return _error(403, HOLD_REFUSAL)
                if current:  # left first, so no later save can bring the deleted chat back
                    let_go_of_chat()
                    aura.new_conversation(end_plan=True)
                    hol_agent.forget_earlier_chat()  # the deleted chat's Create turns go with it
                    aura.toolbox.state.set_meta("chat:mac", aura.thread_id)
                archive.delete(body.id)
                if (creations := getattr(aura.toolbox, "creations", None)) is not None:
                    try:  # stage J: the chat's link goes; the project's entries stay, they are the project's
                        creations.forget_chat(body.id)
                    except (OSError, sqlite3.Error):
                        log.warning("couldn't take the deleted chat out of its project's record", exc_info=True)
                try:
                    aura.toolbox.state.delete_record(aura.CHAT_MARK, body.id)
                except (OSError, sqlite3.Error):  # a mark with no chat does no harm
                    log.warning("couldn't delete the chat's mark", exc_info=True)
        finally:
            turn.release()
        return JSONResponse(conversation())

    # ── voice and persona (the user acting directly: no approval needed) ──────────────────────

    voice, identity = aura.toolbox.voice, aura.toolbox.identity
    kokoro = voices or Kokoro()
    app.state.kokoro = kokoro

    def persona_state() -> dict:
        if aura.trinity:  # a Neo session is live: ChatView speaks as Trinity (docs/neo-team.md)
            return {**TRINITY_PERSONA, "history": identity.history_count(), "error": None}
        persona = identity.load()
        return {**persona.public(), "history": identity.history_count(), "error": identity.error}

    @app.get("/v1/settings")
    def settings() -> dict:
        return {"voice": asdict(voice.load()), "persona": persona_state(),
                "voices_registered": len(voice.system), "neural_voices": len(voice.neural),
                "model_routing": routing.public(), "startup_model_problem": startup_problem}

    @app.get("/v1/models")
    def models() -> dict:
        """Model picker data, sourced from providers' current installed catalogs."""
        local = installed_ollama_models(aura.settings)
        return {"roles": routing.public(), "role_labels": {role: role.replace("_", " ") for role in ROLES},
                "coding_engine": routing.coding_engine(),
                "ollama_models": local, "llamacpp_models": sorted(local_models("llamacpp")),
                "mlx_models": sorted(local_models("mlx")),
                "omlx_models": sorted(local_models("omlx")),
                "anthropic_models": list(routing.anthropic_models()),
                "anthropic_key_set": aura.toolbox.secrets.get("anthropic_api_key") is not None,
                "sleep_mode": routing.sleep_mode().public(),
                "startup_model_problem": startup_problem}

    def model_settings_view(choice: ModelChoice) -> dict:
        from aura import model_settings as ms

        store = ms.ModelSettingsStore(aura.settings)
        # The budget Aura works out for this model (context_capacity.py). Reading it here records
        # and remembers nothing. The reply length shown follows it, as the reply sent does.
        worked_out, source = aura.context_capacity(choice)
        in_effect = ms.in_effect(aura.settings, choice, store,
                                 {} if aura._injected_model else ms.server_defaults(aura.settings, choice),
                                 context=worked_out)
        shown = in_effect.get("context_budget")
        if shown is not None and worked_out is not None and (source != "cap" or worked_out < (shown["value"] or 0)):
            in_effect["context_budget"] = {"value": worked_out, "source": source}
        return {"provider": choice.provider, "model": choice.model, "saved": store.stored(choice) or {},
                "effective": store.get(choice), "recommended": ms.recommended(choice),
                "in_effect": in_effect,
                "accepted": sorted(ms.ACCEPTED.get(choice.provider, ())), "efforts": list(ms.EFFORTS[choice.provider]),
                "ranges": {name: [low, high] for name, (low, high, _) in ms.RANGES.items()}}

    @app.get("/v1/models/settings")
    def get_model_settings(provider: str = Query(...), model: str = Query(..., max_length=200)) -> Response:
        """One model's settings: what's saved, what's in effect, its recommended values, and what
        its provider accepts (docs/model-settings.md)."""
        try:
            choice = ModelChoice(provider, model).validate()  # type: ignore[arg-type]
        except ValueError as e:
            return _error(422, str(e))
        return JSONResponse(model_settings_view(choice))

    @app.put("/v1/models/settings")
    def put_model_settings(body: ModelSettingsIn) -> Response:
        """Save one model's settings (validated; empty forgets them). If it's the model in use, it is
        rebuilt with them between turns."""
        from aura.model_settings import ModelSettingsStore

        try:
            choice = ModelChoice(body.provider, body.model).validate()
        except ValueError as e:
            return _error(422, str(e))
        active = choice == aura.active_model
        # The model in use is saved and rebuilt together, between turns: a "busy" answer never
        # leaves new settings on disk that the running model doesn't have.
        if active and not turn.acquire(blocking=False):
            return busy()
        try:
            ModelSettingsStore(aura.settings).put(choice, body.settings)
            if active:
                aura.refresh_model()
        except ValueError as e:
            return _error(422, str(e))
        finally:
            if active:
                turn.release()
        return JSONResponse(model_settings_view(choice))

    @app.get("/v1/models/local")
    def local_models_state() -> dict:
        """The local models for the Models window's Local page: Ollama's and llama.cpp's, which
        is loaded, Sleep Mode and the idle time (the same facts list_models gives Aura)."""
        from aura.tools.models import local_state

        return local_state(aura.settings,
                           lambda: llama.llama.model if llama is not None else None,
                           lambda: llama.mlx.model if llama is not None else None,
                           lambda: llama.omlx.model if llama is not None else None,
                           lambda: llama.omlx.memory_snapshot() if llama is not None else None)

    @app.post("/v1/providers/install")
    def install_local_provider(body: ProviderInstallIn) -> Response:
        """Install a missing local runtime after an explicit Models-window confirmation."""
        if turn.locked():
            return _error(409, "Aura is answering: install a provider once the current turn finishes.")
        if not app.state.model_pull.acquire(blocking=False):
            return _error(409, "A local model operation is already in progress.")
        progress = app.state.download_progress
        progress.begin(body.provider, f"Installing {body.provider}")
        try:
            from aura.provider_installer import ProviderInstallError, install_provider

            progress.update(10, f"Preparing {body.provider}", "preparing")
            progress.update(25, f"Installing {body.provider}", "downloading")
            install_provider(body.provider,
                             progress=lambda percent: progress.update(
                                 25 + round(percent * 0.65), f"Installing {body.provider}", "downloading"))
            progress.update(95, f"Verifying {body.provider}", "finalizing")
            progress.finish(f"{body.provider} installed")
            # Re-read executable locations (uv's tool bin can differ from the original settings)
            # so the Models page reflects the installation without requiring an app restart.
            return JSONResponse(local_models_state())
        except ProviderInstallError as e:
            progress.finish(f"Could not install {body.provider}", str(e))
            return _error(422, str(e))
        finally:
            app.state.model_pull.release()

    @app.post("/v1/advice")
    def use_advice(body: AdviceIn) -> Response:
        """The advice card's "Use for this task" or "Use for Chat from now on" (docs/model-advice.md
        T7). Applies the recommended model, window and settings: for this task (in memory, undone when
        the task ends) or saved to the Chat role and the model's settings. Between turns only."""
        from aura import model_settings as ms

        advice = aura.advice.get(body.id)
        if advice is None:
            return _error(404, "This advice is no longer current. Ask again to see Aura's advice.")
        choice = advice.choice
        if choice.provider == "anthropic" and aura.toolbox.secrets.get("anthropic_api_key") is None:
            return _error(422, "Add an Anthropic API key in the Models window before using a cloud model.")
        store = ms.ModelSettingsStore(aura.settings)
        settings = dict(advice.settings)
        if advice.window is not None:
            settings["context_budget"] = advice.window
        try:  # check every value first: a bad one changes nothing (no reload, no task ended)
            ms.validate(choice, settings)
            if body.scope == "role":
                saved = {k: v for k, v in (store.stored(choice) or {}).items() if _valid(ms, choice, k, v)}
                ms.validate(choice, {**saved, **settings})
        except ValueError as e:
            return _error(422, str(e))
        if not turn.acquire(blocking=False):  # no turn may start while the model changes
            return _error(409, "Aura is answering: choose once it finishes.")
        try:
            if advice.window is not None and choice.provider == "ollama" and not aura._injected_model:
                got = ms.reload_ollama(aura.settings, choice.model, advice.window)
                if got is None:
                    return _error(502, f"Ollama didn't load {choice.model}. Nothing was changed.")
                settings["context_budget"] = got  # what Ollama really allocated
            if body.scope == "task":
                aura.use_for_task(choice, settings)
            else:
                # Saved as the default, then switched to: where the switch fails, what was saved goes
                # back. Left, the stored default named a model Aura wasn't on, and the next start
                # would have used it (Aura's review, 2026-12-25).
                stored, roles = store.stored(choice), {role: routing.choice(role) for role in ROLES}
                store.put(choice, {**saved, **settings})
                try:
                    routing.replace({**roles, "chat": choice})
                    if aura.task_override is not None:
                        # A task's advice ends by going straight to this model: the one from before
                        # the task isn't built on the way, so one that no longer can be doesn't make
                        # this fail every time, and one switch either happens or doesn't (code
                        # review, 2026-12-25).
                        aura.end_task("the advice was saved as the default", to=choice)
                    elif choice == aura.active_model:
                        aura.refresh_model()
                    else:
                        aura.select_model(choice)
                except Exception:
                    # Each on its own: one that can't be put back doesn't stop the other, and the
                    # switch's own error is the one that goes on (code review, 2026-12-25).
                    for put_back in (lambda: routing.replace(roles), lambda: store.put_back(choice, stored)):
                        try:
                            put_back()
                        except Exception:
                            log.exception("saved model advice couldn't be put back after its switch failed")
                    raise
                aura.toolbox.audit.record("model_advice_used", scope="role", role="chat",
                                          model=f"{choice.provider}:{choice.model}", settings=settings)
        finally:
            turn.release()
        aura.advice.pop(body.id, None)
        return JSONResponse({"scope": body.scope, "model": choice.public(),
                             "window": settings.get("context_budget"), "settings": settings})

    @app.post("/v1/models/unload")
    def unload_models() -> Response:
        """Free the Mac's memory (the chat's header button): unload every model Ollama holds and stop
        llama-server's. Nothing else changes: roles, settings and Sleep Mode stay as they are, and the
        next turn loads its model again. Refused while a turn runs, which would lose its reply."""
        if turn.locked():
            return _error(409, "Aura is answering: unload the models once it finishes.")
        unloaded = []
        for name in loaded_ollama_models(aura.settings):
            if ModelKeeper(aura.settings.base_url, name, 0).warm():
                unloaded.append(name)
                aura.toolbox.audit.record("local_model_unloaded", model=name, provider="ollama",
                                          reason="the user freed memory")
        local = aura.toolbox.local_server
        if local is not None and getattr(local, "model", None):
            name = local.model
            local.stop("the user freed memory")
            unloaded.append(name)
            aura.toolbox.audit.record("local_model_unloaded", model=name,
                                      provider=getattr(local, "provider", None) or "local",
                                      reason="the user freed memory")
        return JSONResponse({"unloaded": unloaded})

    # ── The models' disk caches (2026-12-04): the chat header's disk icon. Reading is open to the app;
    # clearing is the user's (a POST, so the Guard refuses Neo's header). Models are never removed. ──

    def disk_cache_view() -> dict:
        caches = disk_caches.measure(aura.settings)
        return {"caches": caches, "total": sum(c["bytes"] for c in caches), "listing": disk_caches.listing_token()}

    NEO_CACHE_FIELDS = ("id", "label", "detail", "limit", "bytes", "total", "files", "item_count")

    @app.get("/v1/disk-caches")
    def disk_caches_list(request: Request) -> dict:
        view = disk_cache_view()
        if is_neo(request.headers):
            # Sizes and counts only, by a list of allowed fields: temp names can show project names and
            # session ids, and Neo has no need for them; nor for the listing, which only the user's
            # clear uses (Aura's HOLD; the allowlist, her round 2).
            return {"caches": [{k: c[k] for k in NEO_CACHE_FIELDS if k in c} for c in view["caches"]],
                    "total": view["total"]}
        return view

    @app.post("/v1/disk-caches/clear")
    def disk_caches_clear(body: DiskCachesIn) -> Any:
        report: dict[str, Any] = {}

        def record(freed: dict[str, int]) -> None:
            for cache, size in freed.items():
                counts = ({"removed": report["removed"][cache], "kept": report["kept"][cache]}
                          if cache in report.get("removed", {}) else {})
                aura.toolbox.audit.record("disk_cache_cleared", cache=cache, bytes=size, **counts)

        try:
            freed = disk_caches.clear(aura.settings, body.ids, report=report, listing=body.listing)
        except disk_caches.DiskCacheError as error:  # Docker's prune failed: said, never shown as cleared
            record(error.freed)
            aura.toolbox.audit.record("disk_cache_clear_failed", cache=disk_caches.DOCKER_ID, error=str(error)[:300])
            return JSONResponse({"error": str(error)}, status_code=409)
        record(freed)
        kept = sum(report.get("kept", {}).values())
        return {**disk_cache_view(), "freed": sum(freed.values()), "cleared": freed, "kept": kept}

    @app.post("/v1/models/pull")
    def pull_local_model(body: LocalModelPullIn) -> Response:
        """Download one explicitly selected local model, then refresh the local catalog.

        This is deliberately not an agent tool.  It runs only after the person uses Settings and
        confirms the download, and it accepts a model *name*, never a URL or local path.
        """
        try:
            if body.provider == "ollama":
                choice = ModelChoice("ollama", ollama_model_tag(body.model)).validate()
            elif body.provider in ("mlx", "omlx"):
                choice = ModelChoice(body.provider, body.model).validate()
        except ValueError as e:
            return _error(422, str(e))
        if not app.state.model_pull.acquire(blocking=False):
            return _error(409, "A local model download is already in progress.")
        temporary_ollama: subprocess.Popen[bytes] | None = None
        catalog: dict | None = None
        note: str | None = None  # what the user must do next, if anything (oMLX: restart its service)
        progress = app.state.download_progress
        progress.begin(f"model:{body.provider}", f"Downloading {body.model}")
        try:
            if body.provider == "ollama":
                progress.update(15, "Starting Ollama download", "starting")
                temporary_ollama = _start_ollama_for_download(aura.settings)
                progress.update(40, f"Downloading {body.model}", "downloading")
                pull_ollama_model(aura.settings, choice.model)
                progress.update(95, "Finalizing model catalog", "finalizing")
            elif body.provider == "mlx":
                if llama is None:
                    raise MlxServerError("MLX-LM is unavailable in this Aura server.")
                if turn.locked():
                    progress.finish("Download postponed", "Aura is answering: download the MLX model once the current turn finishes.")
                    return _error(409, "Aura is answering: download the MLX model once the current turn finishes.")
                progress.update(15, "Starting MLX-LM download", "starting")
                llama.mlx.download(choice.model)
                progress.update(95, "Finalizing model catalog", "finalizing")
            elif body.provider == "omlx":
                if llama is None:
                    raise OmlxServerError("oMLX is unavailable in this Aura server.")
                if turn.locked():
                    progress.finish("Download postponed", "Aura is answering: download the oMLX model once the current turn finishes.")
                    return _error(409, "Aura is answering: download the oMLX model once the current turn finishes.")
                progress.update(15, "Starting oMLX download", "starting")
                note = llama.omlx.download(body.model)
                progress.update(95, "Finalizing model catalog", "finalizing")
            else:
                progress.update(15, "Downloading GGUF model", "downloading")
                download_llamacpp_model(
                    aura.settings, body.model,
                    progress=lambda percent: progress.update(percent, f"Downloading {body.model}", "downloading"))
                progress.update(95, "Finalizing model catalog", "finalizing")
            # Read the catalog while a temporary Ollama daemon is still available; it is stopped
            # below only when Aura started it for this download.
            catalog = models()
            progress.finish(f"Downloaded {body.model}" + (f". {note}" if note else ""))
        except (OllamaModelError, LocalModelError, MlxServerError, OmlxServerError) as e:
            progress.finish(f"Could not download {body.model}", str(e))
            return _error(503, str(e))
        finally:
            _stop_temporary_ollama(temporary_ollama)
            app.state.model_pull.release()
        return JSONResponse(catalog or models())

    @app.get("/v1/download-progress")
    def download_progress() -> dict[str, Any]:
        """Current provider/model download state for the Models window."""
        return app.state.download_progress.snapshot()

    @app.post("/v1/models/delete")
    def delete_local_model(body: LocalModelDeleteIn) -> Response:
        """Delete one explicitly selected local model after the app's confirmation dialog."""
        if not app.state.model_pull.acquire(blocking=False):
            return _error(409, "A local model operation is already in progress.")
        try:
            if turn.locked():
                return _error(409, "Aura is answering: delete the model once the current turn finishes.")
            choice = ModelChoice(body.provider, body.model).validate()
            if body.provider == "ollama":
                delete_ollama_model(aura.settings, choice.model)
            elif body.provider == "mlx":
                if llama is None:
                    return _error(503, "MLX-LM is unavailable in this Aura server.")
                if turn.locked():
                    return _error(409, "Aura is answering: delete the MLX model once the current turn finishes.")
                if choice.model not in llama.mlx.models():
                    return _error(404, f"MLX model '{choice.model}' is not installed.")
                llama.mlx.delete(choice.model)
            elif body.provider == "omlx":
                if llama is None:
                    return _error(503, "oMLX is unavailable in this Aura server.")
                if choice.model not in llama.omlx.models():
                    return _error(404, f"oMLX model '{choice.model}' is not installed.")
                llama.omlx.delete(choice.model)
            else:
                delete_llamacpp_model(aura.settings, choice.model,
                                      stop=(lambda reason: llama.stop(reason))
                                      if llama is not None and llama.model == choice.model else None)
        except (ValueError, OllamaModelError, LocalModelError, OmlxServerError) as e:
            return _error(422, str(e))
        finally:
            app.state.model_pull.release()
        return JSONResponse(models())

    @app.post("/v1/models/sync-cloud")
    def sync_cloud_models() -> Response:
        """Refresh cloud-model suggestions from Anthropic after the user explicitly asks.

        This is intentionally separate from loading Settings: opening the panel never contacts a
        cloud provider, and a missing/expired API key cannot make the rest of Settings unusable.
        """
        api_key = aura.toolbox.secrets.get("anthropic_api_key")
        if not api_key:
            return _error(422, "Add an Anthropic API key in Settings → Keys before syncing cloud models.")
        try:
            routing.replace_anthropic_models(available_anthropic_models(api_key))
        except (CloudModelError, ValueError) as e:
            return _error(503, str(e))
        return JSONResponse(models())

    @app.put("/v1/models")
    def update_models(body: ModelRoutingIn) -> dict:
        try:
            choices = {role: ModelChoice(item.provider, item.model) for role, item in body.roles.items()}
            routing.replace(choices)
        except ValueError as e:
            return _error(422, str(e))
        return models()

    @app.put("/v1/models/coding-engine")
    def update_coding_engine(body: CodingEngineIn) -> Response:
        try:
            routing.replace_coding_engine(body.engine)
        except ValueError as e:
            return _error(422, str(e))
        return JSONResponse(models())

    @app.put("/v1/models/sleep")
    def update_sleep_mode(body: SleepModeIn) -> Response:
        try:
            proposed = SleepMode(body.enabled, body.model).validate()
        except ValueError as e:
            return _error(422, str(e))
        if proposed.enabled and proposed.model not in installed_ollama_models(aura.settings):
            return _error(422, f"Download the local model before enabling Sleep Mode: {proposed.model}.")
        previous = routing.sleep_mode()
        routing.replace_sleep_mode(proposed)
        set_sleep_mode(previous, proposed)
        return JSONResponse(models())

    @app.post("/v1/voices")
    def register_voices(body: VoicesIn) -> dict:
        return {"registered": voice.register([v.model_dump() for v in body.voices])}

    @app.get("/v1/voices")
    def list_voices() -> list[dict]:
        """Every voice Aura can speak with: its own neural voices first, then macOS voices."""
        return voice.listing()

    @app.post("/v1/speech")
    async def speak(body: SpeechIn) -> Response:
        """One sentence of audio in one of Aura's neural voices (WAV)."""
        if not kokoro.knows(body.voice):
            return _error(422, f"'{body.voice}' is not one of Aura's neural voices.")
        try:
            wav = await kokoro.synthesize_async(body.text, body.voice, body.speed)
        except SpeechUnavailable as e:
            return _error(503, str(e))
        return Response(wav, media_type="audio/wav")

    @app.put("/v1/voice")
    def set_voice(body: VoiceIn) -> Response:
        try:
            profile = voice.update(by="user", **body.model_dump())
        except VoiceError as e:
            return _error(422, str(e))
        if profile.speak and profile.voice:
            kokoro.warm(profile.voice)  # spoken replies just got turned on or re-voiced
        return JSONResponse(asdict(profile))

    @app.get("/v1/persona")
    def get_persona() -> dict:
        return persona_state()

    @app.post("/v1/persona/reset")
    def reset_persona() -> dict:
        identity.reset(by="user")
        return persona_state()

    # ── the Workshop: skills, audits, decisions (Sprint 5) ──────────────────────────────────

    workshop, skills = aura.toolbox.workshop, aura.toolbox.skills
    hol = HolManager(aura.settings, skills, aura.toolbox.audit)
    hol_terminal = HolTerminal(aura.settings.vault_dir, aura.toolbox.sandbox, aura.toolbox.audit,
                               masker=aura.toolbox.masker)
    hol_agent = HolAgent(aura.toolbox.developer, aura.toolbox.vault, aura.toolbox.audit,
                         masker=aura.toolbox.masker)
    hol_agent.savepoint = lambda label: hol.create_savepoint(label)  # The ONE begins with one
    hol_agent.resolution = aura.toolbox.resolution  # review findings: a BLOCK's reasons, for later tickets
    if getattr(aura.toolbox, "containment", None) is not None:
        aura.toolbox.containment.hol_agent = hol_agent  # Security T5-3: a session is stopped by its name
    try:
        hol_agent.prune_orphans()  # folders and run files of sessions a quit ended without a stop
    except Exception as error:  # noqa: BLE001 - tidying never keeps the server from starting
        aura.toolbox.audit.record("hol_orphan_sessions_not_cleared", error_type=type(error).__name__)
    hol_agent.reading = aura.toolbox.reading  # Neo and Trinity read pages through it (spec T5/T6)
    hol_agent.search = aura.toolbox.search  # Trinity's session searches through it, each search on a card
    hol_agent.creations = getattr(aura.toolbox, "creations", None)  # stage J: each session's project record
    # S2's per-call sandboxes, when Docker Sandboxes is installed (docker-sandboxes-s3.md). Neo's tool stays
    # off unless settings.sandbox_tool is on; a journal left by an earlier run is recovered either way, on
    # its own thread, after the folders above were pruned (a folder holding a journal is never pruned).
    from aura.developer import microvm, microvm_call

    if (sbx := microvm.find_sbx()) is not None:
        try:
            hol_agent.sandbox = microvm_call.SandboxCalls(aura.settings.data_dir, sbx=sbx, audit=aura.toolbox.audit,
                                                          outcomes=hol_agent.outcomes,
                                                          notify=hol_agent.sandbox_notify)
            hol_agent.start_sandbox_recovery()
        except Exception as error:  # noqa: BLE001 - the sandbox tool never keeps the server from starting
            aura.toolbox.audit.record("hol_sandbox_not_started", error_type=type(error).__name__)

    def adviser_model(choice: ModelChoice) -> Any:
        """The bare model for one consult: no tools, no conversation, none of Aura's context
        (neo_consult.py; Aura's ruling 3). Built per call, so a key added or removed since launch counts."""
        key = aura.toolbox.secrets.get("anthropic_api_key") if choice.provider == "anthropic" else None
        return build_model(aura.settings, choice, api_key=key)

    hol_agent.adviser_factory = adviser_model

    trinity_agent = TrinityAgent(aura.toolbox.developer, hol_agent, aura.toolbox.audit, masker)

    def sync_trinity() -> None:
        """Aura answers as Trinity exactly while a connected Neo session is live."""
        aura.trinity = bool(hol_agent.sessions)

    def end_session(session_id: str) -> bool:
        """Security T5-3: end the live session with this id as the user's Stop does: its engine, the
        terminal's container (the shell with the Vault mounted) and Trinity's link to it."""
        terminal = next((key for key, session in list(hol_agent.sessions.items()) if session.root.name == session_id), None)
        if terminal is None:
            return False
        hol_agent.stop(terminal)
        sync_trinity()
        try:
            hol_terminal.stop(terminal)
        except HolTerminalError:
            pass  # no terminal by that name: nothing left to end
        return True

    if getattr(aura.toolbox, "containment", None) is not None:
        aura.toolbox.containment.end_session = end_session

    def hol_snapshot() -> dict[str, Any]:
        """One server-issued HOL availability representation, including its allowed model choices."""
        hol.ensure_builtin_candidate()
        overview = hol.public(model=routing.choice("chat").public(), effort=aura.settings.reasoning_effort)
        catalog = models()
        # A saved role choice remains explicitly selectable in HOL even when discovery is
        # temporarily unavailable. It is part of this snapshot and will be revalidated on start.
        for choice in catalog["roles"].values():
            names = catalog[f"{choice['provider']}_models"]
            if choice["model"] not in names:
                names.append(choice["model"])
        overview["catalog"] = catalog
        overview["developers"] = hol_agent.engines()
        # Not part of the start validator: the Vault's size and kept reviews change constantly.
        overview["vault_snapshot"] = hol_agent.measure()
        overview["kept"] = hol_agent.kept()
        # The validator protects only inputs that can change the validity of a session start.
        # Savepoints, the Vault path, notices, and Developer display/check metadata are deliberately
        # excluded so a harmless status change does not invalidate the user's explicit choice.
        # A connected Developer engine is an executable choice, however, so bind its name and
        # ready state without coupling the validator to its presentation or diagnostic detail.
        engine_readiness = [
            {"name": engine["name"], "ready": engine["problem"] is None}
            for engine in overview["developers"]
        ]
        start_binding = {key: overview[key] for key in ("sessions", "defaults", "catalog")}
        start_binding["engines"] = engine_readiness
        encoded = json.dumps(start_binding, sort_keys=True, separators=(",", ":")).encode("utf-8")
        overview["snapshot"] = hashlib.sha256(encoded).hexdigest()
        return overview

    def hol_choice(body: HolStartIn) -> tuple[dict[str, str], str | None]:
        current = hol_snapshot()
        if not hmac.compare_digest(body.snapshot, current["snapshot"]):
            raise HolError("HOL availability changed. Refresh the HOL Terminal before starting this session.")
        default = current["defaults"]["model"]
        chosen = (ModelChoice(body.model.provider, body.model.model).validate()
                  if body.model is not None else ModelChoice(default["provider"], default["model"]))
        allowed = current["catalog"][f"{chosen.provider}_models"]
        if chosen.model not in allowed:
            raise HolError("That model is not available in this HOL snapshot. Refresh the HOL Terminal to choose again.")
        if body.engine is not None:
            ready_engines = {engine["name"] for engine in current["developers"] if engine["problem"] is None}
            if body.engine not in ready_engines:
                raise HolError("That connected coding model is not ready in this HOL snapshot. Refresh the HOL Terminal to choose again.")
        return chosen.public(), body.effort if body.effort is not None else aura.settings.reasoning_effort

    @app.get("/v1/hol")
    def hol_overview() -> Response:
        try:
            return JSONResponse(hol_snapshot())
        except HolError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/sessions/candidate", status_code=201)
    def prepare_hol_session(body: HolSessionCandidateIn) -> Response:
        try:
            return JSONResponse(hol.prepare_session_candidate(body.name), status_code=201)
        except (HolError, ValueError) as e:
            return _error(409, str(e))

    proposing: dict[str, Any] = {"call": None}  # the blueprint proposal's model call, if one is running

    def proposal_choice() -> ModelChoice | None:
        """The local model for Choice 1: the user's local pick, else the startup role's local model
        (loaded beside a cloud pick when the HOL window opens); None when neither is local."""
        if aura.active_model.provider in LOCAL_PROVIDERS:
            return aura.active_model
        try:
            choice = startup_route()
        except ValueError:
            return None
        return choice if choice.provider in LOCAL_PROVIDERS else None

    def proposal_model() -> Any | None:
        """Aura's model for a blueprint proposal: only a local one, so the goal never leaves this Mac
        unannounced (R2). No tools, bounded in time (a quick broken reply is asked for once more,
        neo_blueprints.propose); anything else gets the plain match."""
        choice = proposal_choice()
        if choice is None:
            return None
        if proposing["call"] is not None and not proposing["call"].done():
            return None  # one model call at a time: an earlier one that timed out is still running
        llm = (aura.llm if choice == aura.active_model
               else build_model(aura.settings, choice, context=aura.context_capacity(choice)[0]))

        class Bounded:
            def invoke(self, messages):
                pool = ThreadPoolExecutor(max_workers=1)
                proposing["call"] = pool.submit(llm.invoke, messages)
                try:  # a slow model times out into the plain match; its call isn't waited for
                    return proposing["call"].result(timeout=120)
                finally:
                    pool.shutdown(wait=False)
        return Bounded()

    @app.post("/v1/models/startup/prepare", status_code=202)
    def prepare_startup_model() -> Response:
        """The HOL window opened: load Aura's local model now, so Choice 1's proposal doesn't wait for
        it (the user's choice, 2026-12-04). A local model the user picked stays; otherwise the startup
        role's. Idle unloading (IdleSleep) still applies afterwards."""
        choice = proposal_choice()
        if choice is None:
            return JSONResponse({"status": "cloud"}, status_code=202)  # nothing local to load
        server = aura.toolbox.local_server
        if server is not None and (server.loaded(choice.model) or server.loading(choice.model)):
            return JSONResponse({"status": "loaded"}, status_code=202)  # reopening the window: nothing to do
        return start_prepare(choice, select=False)  # never switches the user's own pick (code review)

    def known_skills() -> set[str]:
        """R11: the skill names Aura has in any state (installed, disabled, or a draft in the Skills
        Inbox). A blueprint name among them is a gap; any other is a suggested need."""
        names: set[str] = set()
        for where, read in (("registry", lambda: [skill.name for skill in skills.scan()] if skills else []),
                            ("Skills Inbox", lambda: [item["name"] for item in workshop.inbox()] if workshop else [])):
            try:  # each source on its own: a registry that can't be read still leaves the Inbox's names
                names.update(read())
            except Exception:  # noqa: BLE001 — what can't be read adds no known names; TEAM_SKILLS stay known
                log.warning("the %s couldn't be read for a blueprint's known skill names", where)
        return names

    @app.get("/v1/hol/skills")
    def hol_skills() -> Response:
        """The approved and enabled team skills a blueprint may name, with their purposes (Choice 1)."""
        return JSONResponse({"skills": [{"name": name, "purpose": purpose} for name, purpose
                                        in sorted(neo_blueprints.available(skills).items())]})

    @app.post("/v1/hol/blueprint")
    def hol_blueprint(body: HolGoalIn) -> Response:
        """Stage A: Aura proposes a blueprint for the goal; it grants nothing until the user confirms."""
        try:
            source = ""
            if body.staged_path:
                source = neo_blueprints.describe_source(hol_agent._resolve_staged_source(body.staged_path))
            try:  # Aura's R11 review, round 2: a registry that can't be read is named, not a 500
                approved = neo_blueprints.available(skills)
            except Exception:  # whatever broke the scan, the proposal can't say what is approved
                log.warning("the skill registry couldn't be read for a blueprint proposal", exc_info=True)
                return _error(409, REGISTRY_UNREADABLE)  # 409: the app shows a plain reason as written
            proposal = neo_blueprints.propose(body.goal, approved, source, proposal_model(), known_skills())
            neo_blueprints.with_counts(proposal, outcome_counts(hol_agent.outcomes.root))
        except neo_blueprints.BlueprintError as e:
            return _error(422, str(e))
        except HolAgentError as e:
            return _error(409, str(e))
        aura.toolbox.audit.record("hol_blueprint_proposed", kind=proposal.kind, by=proposal.proposed_by,
                                  skills=proposal.skills, gaps=[g["name"] for g in proposal.gaps],
                                  needs=[n["name"] for n in proposal.needs], source=bool(source))
        return JSONResponse(proposal.to_dict())

    @app.post("/v1/hol/{name}/start")
    def start_hol(name: str, body: HolStartIn) -> Response:
        blueprint = None
        if body.blueprint is not None:
            if body.engine is None:
                return _error(422, f"A blueprint is for {names().agent('neo')}: choose its engine (Choice 2).")
            try:  # refused before anything starts, naming the skill that isn't approved
                blueprint = neo_blueprints.check_confirmed(
                    neo_blueprints.Blueprint(body.blueprint.kind, body.blueprint.goal, list(body.blueprint.tasks),
                                             list(body.blueprint.skills), source=body.blueprint.source,
                                             needs=[need.model_dump() for need in body.blueprint.needs],
                                             id=body.blueprint.id),
                    neo_blueprints.available(skills), known_skills())
            except neo_blueprints.BlueprintError as e:
                return _error(422, str(e))
            # R11: the confirm is counted here, once per blueprint (a retry after a failed start adds nothing)
            neo_blueprints.record_needs(hol_agent.outcomes, blueprint)
        adviser = None
        if body.adviser is not None and body.engine is not None:
            try:  # refused here, before anything starts, rather than at the first consult
                adviser = ModelChoice(body.adviser.provider, body.adviser.model).validate()
            except ValueError as e:
                return _error(422, f"Trinity's adviser: {e}")
            if adviser.provider == "ollama" and urlsplit(aura.settings.base_url).hostname not in LOCAL_HOSTS:
                # The card would say "stays on this Mac" for a model reached on another machine.
                return _error(409, "Trinity's adviser would be reached at another machine (AURA_BASE_URL), not on this "
                                   "Mac. Pick a model that runs here, or a Claude cloud model, in ChatView.")
            if adviser.provider == "anthropic" and aura.toolbox.secrets.get("anthropic_api_key") is None:
                return _error(409, "Trinity's adviser is a Claude cloud model, and no Anthropic API key is set. Add "
                                   "one in the Models window, or pick another model in ChatView.")
        try:
            model, effort = hol_choice(body)
            prepared = hol.start(name, model=model, effort=effort)
            try:
                terminal = hol_terminal.start(name)
            except Exception as error:  # noqa: BLE001 - the UI receives only the fixed diagnostic
                aura.toolbox.audit.record("hol_session_start_failed", stage="container-start",
                                          error_type=type(error).__name__)
                return _error(409, hol_start_diagnostic("container-start"))
            try:
                if body.engine is not None:
                    chat, chat_problem = journey_chat(aura, body.conversation)
                    prepared["output"] += hol_agent.start(terminal["id"], name, prepared["prompt"], body.engine,
                                                            Path(prepared["working_directory"]), belief=body.belief,
                                                            blueprint=blueprint, adviser=adviser,
                                                            # named only when there is one: a stand-in agent takes neither
                                                            **({"conversation": chat, "conversation_problem": chat_problem}
                                                               if chat or chat_problem else {}))
                    sync_trinity()
            except Exception as error:  # noqa: BLE001 - the UI receives only the fixed diagnostic
                if (failed := hol_agent.sessions.get(terminal["id"])) is not None:
                    hol_agent.forget_creation(failed.root.name)  # stage J: no project is left for a session that never ran
                hol_terminal.stop(terminal["id"])
                aura.toolbox.audit.record("hol_session_start_failed", stage="developer-start",
                                          error_type=type(error).__name__)
                return _error(409, hol_start_diagnostic("developer-start"))
            neo = hol_agent.neo_state(terminal["id"]) if body.engine is not None else None
            return JSONResponse({**prepared, "engine": body.engine, "terminal": terminal, "neo": neo})
        except (HolError, HolTerminalError, HolAgentError, ValueError) as e:
            return _error(409, str(e))

    @app.get("/v1/hol/terminals/{terminal_id}")
    def hol_terminal_status(terminal_id: str, after: int = 0) -> Response:
        try:
            return JSONResponse(hol_terminal.status(terminal_id, after))
        except HolTerminalError as e:
            return _error(404, str(e))

    @app.get("/v1/hol/sandbox")
    def hol_sandbox() -> Response:
        """Every journal of S2's sandboxes and its last recovery or Check again report: answered at once."""
        return JSONResponse(hol_agent.sandbox_state())

    # ── S5: Neo's image pulls, each waiting on the user's card (docker-sandboxes-s5.md T6) ───────
    @app.get("/v1/sandbox/pulls")
    def sandbox_pulls_pending() -> Response:
        """The lookup and pull cards waiting for the user: who asks, the image, the digest, the profile."""
        return JSONResponse({"pending": hol_agent.sandbox_pulls.pending()})

    @app.post("/v1/sandbox/pulls/requests/{request_id}")
    def sandbox_pull_decide(request_id: str, body: PullDecisionIn) -> Response:
        if not hol_agent.sandbox_pulls.decide(request_id, body.allow, body.digest):
            return _error(409, "That card is no longer waiting, or the Allow didn't name its digest.")
        return JSONResponse({"ok": True})

    @app.post("/v1/hol/sandbox/{session_id}/check-again")
    def hol_sandbox_check_again(session_id: str) -> Response:
        """Start Check again for one journal: 202 with the job at once; GET reports how it went."""
        status, body = hol_agent.sandbox_check_again(session_id)
        return JSONResponse(body, status_code=status)

    @app.post("/v1/hol/terminals/{terminal_id}/command")
    def hol_terminal_command(terminal_id: str, body: HolCommandIn) -> Response:
        try:
            return JSONResponse(hol_terminal.send(terminal_id, body.command))
        except HolTerminalError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/message")
    def hol_terminal_message(terminal_id: str, body: HolMessageIn) -> Response:
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                hol_agent.stop(terminal_id)
                sync_trinity()
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.send(terminal_id, body.message, staged_path=body.staged_path)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.get("/v1/hol/terminals/{terminal_id}/plan")
    def hol_terminal_plan_view(terminal_id: str) -> Response:
        """The plan card's content, for the app to poll: a plan appears when Trinity's turn ends, which
        no terminal request reports."""
        try:
            return JSONResponse({"plan": hol_agent.plan_view(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(404, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/plan/clarify")
    def clarify_hol_plan(terminal_id: str, body: HolClarificationIn) -> Response:
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                return _error(409, "This HOL terminal has stopped.")
            plan = hol_agent.clarify_plan(terminal_id, body.session, body.revision, body.ack, body.answer)
            return JSONResponse({"plan": plan})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/plan")
    def hol_terminal_plan(terminal_id: str, body: HolPlanIn) -> Response:
        """The user's answer to the plan card (create-full-cycle-design.md, P3). Approve starts Create's
        first turn, so the reply comes when the work stops. Neo's actor header never reaches here: this
        route is not one he may use (`neo_belief.NEO_MAY`)."""
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                hol_agent.stop(terminal_id)
                sync_trinity()
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.decide_plan(terminal_id, body.digest, body.approve, body.intent_ack, body.needs_ack)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/plan/acceptance")
    def hol_terminal_acceptance(terminal_id: str, body: HolAcceptanceIn) -> Response:
        """The user's answer to the acceptance-test card (P6). It starts Create's turn, so the reply comes when the
        work stops. Not a route Neo may use (`neo_belief.NEO_MAY`)."""
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                hol_agent.stop(terminal_id)
                sync_trinity()
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.decide_acceptance(terminal_id, body.digest, body.approve, body.note)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/plan/goal")
    def hol_terminal_goal(terminal_id: str, body: HolGoalAnswerIn) -> Response:
        """The user's answer between two cycles of a goal (P9). Not a route Neo may use (`neo_belief.NEO_MAY`)."""
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.answer_goal(terminal_id, body.ack, body.answer)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.get("/v1/hol/terminals/{terminal_id}/plan/abandon")
    def hol_terminal_goal_to_abandon(terminal_id: str) -> Response:
        """What the confirmation shows: the plan's digest and every file an Abandon would drop now."""
        try:
            return JSONResponse(hol_agent.goal_to_abandon(terminal_id))
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/plan/abandon")
    def hol_terminal_abandon(terminal_id: str, body: HolAbandonIn) -> Response:
        """The user's "Abandon goal" (P8). Not a route Neo may use (`neo_belief.NEO_MAY`)."""
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.abandon_goal(terminal_id, body.digest, body.files, body.workspace)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/decide")
    def hol_terminal_decide(terminal_id: str, body: HolDecisionIn, request: Request) -> Response:
        try:
            if not hol_terminal.status(terminal_id, 0)["running"]:
                hol_agent.stop(terminal_id)
                sync_trinity()
                return _error(409, "This HOL terminal has stopped.")
            if is_neo(request.headers):  # The ONE: his rules, his name
                result = hol_agent.decide_for_neo(terminal_id, body.allowed or [], body.hold, body.override, body.seen)
            else:
                # The user's Hold also starts Create's next turn, so the reply comes when the work stops.
                result = (hol_agent.hold_and_continue(terminal_id) if body.hold
                          else hol_agent.decide(terminal_id, body.allowed or [], body.override, body.seen))
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except ShipRefused as e:
            return _ship_refused(e, hol_agent.hold_applies(terminal_id))
        except FilesChanged as e:  # the card shows what waits now, and the user decides again
            return JSONResponse({"error": str(e), "files_changed": True, "output": [], "changes": e.changes,
                                 "neo": hol_agent.neo_state(terminal_id)}, status_code=409)
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/return")
    def hol_terminal_return(terminal_id: str, request: Request) -> Response:
        """The user returns a ticket a reviewer blocked to Create, without taking its files over
        (Aura's review, 2026-12-07). It starts Create's turn, so the reply comes when the work stops."""
        try:
            if is_neo(request.headers):
                return _error(403, "Returning a blocked ticket is the user's decision.")
            if not hol_terminal.status(terminal_id, 0)["running"]:
                hol_agent.stop(terminal_id)
                sync_trinity()
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.return_to_neo(terminal_id)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/send-back")
    def hol_terminal_send_back(terminal_id: str, request: Request) -> Response:
        """The user sends every flagged pending file back to Create (the review card, 2026-12-07)."""
        try:
            if is_neo(request.headers):
                return _error(403, "Sending flagged files back is the user's decision.")
            if not hol_terminal.status(terminal_id, 0)["running"]:
                hol_agent.stop(terminal_id)
                sync_trinity()
                return _error(409, "This HOL terminal has stopped.")
            result = hol_agent.send_back(terminal_id)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except (HolAgentError, HolTerminalError) as e:
            return _error(409, str(e))

    # ── Phase 5: Neo's computer use. Aura.app long-polls for actions the server has checked ────────
    computer_moves = {"request": "requested", "approve": "approved", "deny": "unavailable",
                      "revoke": "revoked", "reset": "unavailable"}

    @app.get("/v1/hol/terminals/{terminal_id}/computer")
    def hol_terminal_computer(terminal_id: str) -> Response:
        try:
            return JSONResponse(hol_agent.computer(terminal_id))
        except HolAgentError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/computer")
    def hol_terminal_computer_move(terminal_id: str, body: HolComputerIn) -> Response:
        try:
            apps = [app.model_dump() for app in body.apps]
            return JSONResponse(hol_agent.move_computer(terminal_id, computer_moves[body.action], apps))
        except HolAgentError as e:
            return _error(409, str(e))

    # ── Neo's belief level (neo-belief-levels-design.md T2): the user's control only ─────────────
    @app.post("/v1/hol/terminals/{terminal_id}/belief")
    def hol_terminal_belief(terminal_id: str, body: HolBeliefIn) -> Response:
        try:
            result = hol_agent.set_belief(terminal_id, body.level)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})  # the level decides what Hold does (P5)
        except HolAgentError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/skills")
    def hol_terminal_add_skill(terminal_id: str, body: HolSkillIn) -> Response:
        """The user's Add to session (B4). The skill must be approved and enabled now."""
        try:
            found = next((s for s in skills.scan() if s.name == body.name), None)
            version = str((found.manifest or {}).get("version", "")) if found is not None else ""
            names = hol_agent.add_skill(terminal_id, body.name, neo_blueprints.available(skills), version)
            return JSONResponse({"skills": names, "neo": hol_agent.neo_state(terminal_id)})
        except HolAgentError as e:
            return _error(409, str(e))

    # ── The Web Reader's sites (spec firecrawl-web-reader-design.md T3) ──────────────────────
    @app.get("/v1/web/sites")
    def web_sites() -> Response:
        """The sites the user approved, and the ones Neo or Trinity are waiting to read."""
        sites = aura.toolbox.reading.sites if aura.toolbox.reading is not None else None
        return JSONResponse({"hosts": sites.hosts() if sites else [], "pending": sites.pending() if sites else []})

    @app.post("/v1/web/sites/requests/{request_id}")
    def web_site_decide(request_id: str, body: SiteDecisionIn) -> Response:
        sites = aura.toolbox.reading.sites if aura.toolbox.reading is not None else None
        if sites is None or not sites.decide(request_id, body.allow):
            return _error(409, "That request is no longer waiting: it was answered, stopped, or timed out.")
        return JSONResponse({"ok": True})

    # ── Searches a session asks for (search under Claude Code, T1) ────────────────────────────
    @app.get("/v1/web/searches")
    def web_searches() -> Response:
        """The searches an agent's session is waiting to make: who asks, the exact query, where it would go,
        and the line every such card carries. Each needs its own answer; none is remembered."""
        return JSONResponse({"pending": aura.toolbox.search.requests.pending()})

    @app.post("/v1/web/searches/requests/{request_id}")
    def web_search_decide(request_id: str, body: SiteDecisionIn) -> Response:
        """The user's answer to one waiting search. Allow lets that one query go, once; it approves no site."""
        if not aura.toolbox.search.requests.decide(request_id, body.allow):
            return _error(409, "That request is no longer waiting: it was answered, stopped, or timed out.")
        return JSONResponse({"ok": True})

    @app.post("/v1/web/stage-site")
    def web_stage_site(body: StageSiteIn) -> Response:
        """Crawl up to 50 pages under the address into Neo's Incoming folder: a staged source."""
        from aura.developer.web_reader import WebReaderError
        from aura.tools.web import stage_site

        if aura.toolbox.reading is None:
            return _error(409, "The web reader isn't available.")
        incoming = aura.settings.vault_dir / "The_Interface_Many" / "Neo" / "Incoming"
        try:
            staged = stage_site(aura.toolbox.reading, body.url, incoming, body.goal)
        except WebReaderError as e:
            return _error(422, str(e))
        relative = staged["folder"].relative_to(aura.settings.vault_dir).as_posix()
        return JSONResponse({"host_path": str(staged["folder"]), "container_path": f"/vault/{relative}",
                             "pages": staged["pages"], "denied": staged["denied"],
                             "ranked": staged["ranked"], "copies": staged["copies"]})

    @app.delete("/v1/web/sites/{host}")
    def web_site_remove(host: str) -> Response:
        if aura.toolbox.reading is not None:
            aura.toolbox.reading.sites.remove(host)
        return JSONResponse({"ok": True})

    @app.get("/v1/computer/next")
    def computer_next() -> Response:
        """The next checked action for Aura.app to perform, or 204 after 20 seconds without one."""
        action = hol_agent.computer_actions.next(20.0)
        return JSONResponse(action) if action is not None else Response(status_code=204)

    @app.post("/v1/computer/result")
    def computer_result(body: ComputerResultIn) -> Response:
        result = {"ok": body.ok, "error": body.error, "text": body.text, "png": body.png}
        if not hol_agent.computer_actions.complete(body.action_id, result):
            return _error(409, "That action is no longer waiting: it timed out or computer use was revoked.")
        return JSONResponse({"ok": True})

    @app.post("/v1/hol/terminals/{terminal_id}/override")
    def hol_terminal_override(terminal_id: str, body: HolOverrideIn) -> Response:
        """The user passes the ticket in Review over a reviewer's BLOCK, with a reason (W6, A3)."""
        try:
            result = hol_agent.override(terminal_id, body.reason)
            return JSONResponse({**result, "neo": hol_agent.neo_state(terminal_id)})
        except HolAgentError as e:
            return _error(409, str(e))

    @app.get("/v1/hol/terminals/{terminal_id}/findings")
    def hol_terminal_findings(terminal_id: str) -> Response:
        """The approved review findings ranked for the active ticket, and which of them Neo gets."""
        try:
            return JSONResponse(hol_agent.findings(terminal_id))
        except HolAgentError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/findings")
    def hol_terminal_choose_findings(terminal_id: str, body: HolFindingsIn) -> Response:
        """The user's choice of findings for the active ticket. Neo can't call this (neo_refusal)."""
        try:
            return JSONResponse(hol_agent.choose_findings(terminal_id, body.entries))
        except HolAgentError as e:
            return _error(409, str(e))

    # ── Local project history and compatibility responses for older clients ──
    def history_repo() -> VaultRepo:
        return VaultRepo(aura.settings.project_sandbox_dir, aura.toolbox.audit)

    @app.get("/v1/hol/history")
    def hol_history() -> dict:
        return history_repo().status()

    @app.post("/v1/hol/history/remote")
    def hol_history_remote(body: HolRemoteIn) -> Response:
        return _error(409, LOCAL_ONLY)

    @app.get("/v1/hol/history/check")
    def hol_history_check() -> dict:
        """Local review records for older clients."""
        return prepush_report(history_repo(), hol_agent.ships)

    @app.post("/v1/hol/history/push")
    def hol_history_push(body: HolPushIn | None = None) -> Response:
        # Older clients can still submit a previously confirmed list. Never send it.
        report = prepush_report(history_repo(), hol_agent.ships)
        fields = {"commits": len(report["commits"]), "listed": [c[:12] for c in report["needs_confirmation"]],
                  "confirmed": bool(body and body.confirm), "allowed": False}
        aura.toolbox.audit.record("hol_prepush_checked", **fields)
        hol_agent.log.record(HISTORY_LOG, "", "dozer_prepush", **fields)
        return JSONResponse({"error": f"{names().agent('dozer')}'s checks are local. {LOCAL_ONLY}",
                             "push_check": report}, status_code=409)

    @app.post("/v1/hol/kept/{session_id}/decide")
    def decide_kept_hol(session_id: str, body: HolDecisionIn) -> Response:
        if body.hold:  # H1: an ended session has no next turn to hold the files for
            return _error(409, "Hold needs a live session: an ended session's files are Allowed or Denied.")
        try:
            return JSONResponse(hol_agent.decide_kept(session_id, body.allowed or [], body.override, body.seen))
        except ShipRefused as e:
            return _ship_refused(e)
        except HolAgentError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/kept/{session_id}/discard")
    def discard_kept_hol(session_id: str) -> Response:
        try:
            hol_agent.discard_kept(session_id)
            return JSONResponse({"ok": True})
        except HolAgentError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/terminals/{terminal_id}/stop")
    def stop_hol_terminal(terminal_id: str) -> Response:
        try:
            hol_agent.stop(terminal_id)
            sync_trinity()
            return JSONResponse(hol_terminal.stop(terminal_id))
        except HolTerminalError as e:
            return _error(404, str(e))

    @app.post("/v1/hol/savepoints", status_code=201)
    def create_hol_savepoint(body: HolSavepointIn) -> Response:
        try:
            return JSONResponse(hol.create_savepoint(body.label), status_code=201)
        except HolError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/savepoints/{savepoint_id}/restore")
    def restore_hol_savepoint(savepoint_id: str) -> Response:
        try:
            hol_terminal.stop_all()  # no container may write while its mount is atomically replaced
            hol_agent.stop_all()
            return JSONResponse(hol.restore_savepoint(savepoint_id))
        except HolError as e:
            return _error(409, str(e))

    @app.post("/v1/hol/restore-original")
    def restore_hol_original(body: HolRestoreIn) -> Response:
        if body.confirmation != "RESTORE":
            return _error(422, "Type RESTORE to replace the Vault Aura copy with clean Git HEAD.")
        try:
            hol_terminal.stop_all()
            hol_agent.stop_all()
            hol.restore_original()
        except HolError as e:
            return _error(409, str(e))
        return JSONResponse({"restored": True, "vault_project": str(aura.settings.project_sandbox_dir)})

    @app.get("/v1/skills")
    def get_skills() -> dict:
        workshop.reconcile_changed_skills()
        installed = [s.public() for s in skills.scan() if s.status == "approved"]
        return {"installed": installed, "inbox": workshop.inbox()}

    @app.get("/v1/agents")
    def get_agents() -> dict:
        """Local Workstation records only; no external agent is connected or executed here."""
        return {"installed": workshop.agents.installed(), "inbox": workshop.agent_inbox(),
                "retired": workshop.agents.retired_entries()}

    def candidate(body: AgentCandidateIn, origin: str) -> Response:
        try:
            entry = workshop.agents.create(body.name, body.purpose, origin=origin,
                                           provenance=body.provenance, intent_delta=body.intent_delta,
                                           memory=body.memory)
        except AgentError as e:
            return _error(422, str(e))
        return JSONResponse(entry, status_code=201)

    @app.post("/v1/agents/candidates", status_code=201)
    def create_agent(body: AgentCandidateIn) -> Response:
        return candidate(body, "created")

    @app.post("/v1/agents/imports", status_code=201)
    def import_agent(body: AgentCandidateIn) -> Response:
        """Import declared metadata into quarantine; executable state is never accepted."""
        return candidate(body, "imported")

    @app.post("/v1/agents/{name}/suspend")
    def suspend_agent(name: str, body: AgentLifecycleIn) -> Response:
        """Immediately withdraw recognition; the manifest and decision history remain intact."""
        try:
            return JSONResponse(workshop.agents.suspend(name, body.reason))
        except AgentError as e:
            return _error(409, str(e))

    @app.post("/v1/agents/{name}/revalidate", status_code=202)
    def revalidate_agent(name: str) -> Response:
        """A suspended/expired record must pass a fresh audit before recognition resumes."""
        try:
            workshop.agents.prepare_revalidation(name)
            task = workshop.propose_agent(name)
        except (AgentError, WorkshopError) as e:
            return _error(409, str(e))
        return JSONResponse(task.public(), status_code=202)

    @app.post("/v1/agents/{name}/retire")
    def retire_agent(name: str, body: AgentLifecycleIn) -> Response:
        """Purge the live recognition record while retaining a non-operational archive."""
        try:
            return JSONResponse(workshop.agents.retire(name, body.reason))
        except AgentError as e:
            return _error(409, str(e))

    @app.patch("/v1/skills/{name}")
    def toggle_skill(name: str, body: ToggleIn) -> Response:
        if not turn.acquire(blocking=False):
            return busy()
        try:
            if not skills.set_enabled(name, body.enabled):
                return _error(404, f"'{name}' is not an installed skill.")
            aura.reload_tools()
        except SkillError as e:  # flagged by the Continuous Audit: red blocks, no override
            return _error(409, str(e))
        finally:
            turn.release()
        return JSONResponse(next(s.public() for s in skills.scan() if s.name == name))

    @app.delete("/v1/skills/{name}")
    def uninstall_skill(name: str) -> Response:
        if not any(s.name == name for s in skills.scan()):
            return _error(404, f"'{name}' is not an installed skill.")
        if not turn.acquire(blocking=False):  # uninstalling swaps the agent's tools between turns
            return busy()
        try:
            workshop.uninstall(name)
        except DecisionNotRecorded as e:
            return _error(507, str(e))  # done, but unrecorded: a full drive (Aura, 2026-12-13)
        except WorkshopError as e:
            return _error(409, str(e))
        finally:
            turn.release()
        return Response(status_code=204)

    @app.post("/v1/skills/{name}/acknowledge")
    def acknowledge(name: str) -> Response:
        """Keep a flagged skill (it stays disabled); stop alerting about it."""
        if not skills.acknowledge(name):
            return _error(404, f"'{name}' has no alert.")
        return JSONResponse(next(s.public() for s in skills.scan() if s.name == name))

    # ── keys (the Keychain) and the Developer (Sprint 6) ───────────────────────────────────────

    secrets, developer = aura.toolbox.secrets, aura.toolbox.developer

    @app.get("/v1/secrets")
    def list_secrets() -> list[dict]:
        return secrets.listing()  # names and masked hints only, never values

    def is_key(name: str) -> bool:  # Settings → Keys only; connections have their own endpoints
        return name in KEYS and KEYS[name].group == "keys"

    @app.put("/v1/secrets/{name}")
    def set_secret(name: str, body: SecretIn) -> Response:
        if not is_key(name):
            return _error(404, f"unknown key '{name}'")
        try:
            secrets.set(name, body.value)
        except SecretError as e:
            return _error(422, str(e))
        if name == "tavily_api_key":
            aura.toolbox.search.set_key(secrets.get(name))
        return JSONResponse(next(s for s in secrets.listing() if s["name"] == name))

    @app.delete("/v1/secrets/{name}")
    def delete_secret(name: str) -> Response:
        if not is_key(name):
            return _error(404, f"unknown key '{name}'")
        try:
            secrets.delete(name)
        except SecretError as e:
            return _error(404, str(e))
        if name == "tavily_api_key":
            aura.toolbox.search.set_key(aura.settings.tavily_api_key)  # back to .env's, if any
        return Response(status_code=204)

    # ── connections (Settings → Connections): credentials, sign-in, check. No agent tool here. ──

    connections = aura.toolbox.connections
    live = aura.toolbox.live

    # Talking to Aura from Slack (remote.py): the owner's messages run in the Mac panel's own
    # conversation (the Unified Command Stream), taking turns with the Mac under the same lock.
    from aura.connections.remote import RemoteChat

    slack_connection = connections.all.get("slack")
    slack_listener = live.listeners.get("slack")
    remote = RemoteChat(
        aura=aura, choose_model=lambda text: choose_turn_model(text, None, None)[2], broadcast=broadcast,
        turn=turn, post=lambda channel, text, thread: slack_connection.post_as_bot(channel, text, thread),
        inbox=live.inbox, settings_path=aura.settings.data_dir / "slack_chat.json", lifecycle=lifecycle,
        masker=masker)  # fmt: skip
    app.state.remote = remote
    if slack_listener is not None:
        slack_listener.chat = remote

    def connection_call(connection_id: str, action, restart: bool = False) -> Response:  # noqa: ANN001
        try:
            result = action(connections.get(connection_id))
        except ConnectionsError as e:
            log.info("connection %s refused: %s", connection_id, e)  # reasons only: never a token
            live.sync()
            return _error(404 if "no connection called" in str(e) else 409, str(e))
        except SecretError as e:
            log.info("connection %s refused: %s", connection_id, e)
            return _error(422, str(e))
        # Live messages follow the connection: new tokens reconnect, a disconnect stops listening.
        live.restart(connection_id) if restart else live.sync()
        if isinstance(result, dict) and "live" in result:
            result = {**result, "live": connections.get(connection_id).status()["live"]}  # as it is now
        return JSONResponse(result)

    @app.get("/v1/connections")
    def list_connections() -> list[dict]:
        return connections.public()  # states, accounts and masked hints: never a secret or a token

    @app.get("/v1/connections/{connection_id}")
    def get_connection(connection_id: str) -> Response:
        return connection_call(connection_id, lambda c: c.status())

    @app.put("/v1/connections/{connection_id}/credentials")
    def set_credentials(connection_id: str, body: CredentialsIn) -> Response:
        def save(c):  # noqa: ANN001, ANN202
            c.set_credentials(body.client_id, body.client_secret)
            return c.status()

        return connection_call(connection_id, save, restart=True)

    @app.put("/v1/connections/{connection_id}/live")
    def set_live(connection_id: str, body: LiveIn) -> Response:
        """Slack's live messages: the bot token and the app-level token, checked with Slack."""

        def save(c):  # noqa: ANN001, ANN202
            if not hasattr(c, "set_live"):
                raise ConnectionsError(f"{c.label}'s live messages need no extra tokens.")
            c.set_live(body.bot_token, body.app_token, body.refresh_token, body.client_secret)
            return c.status()

        return connection_call(connection_id, save, restart=True)

    @app.put("/v1/connections/{connection_id}/chat")
    def set_chat(connection_id: str, body: ChatSwitchIn) -> Response:
        """Switch talking to Aura from Slack on or off (and the channel where every message of the
        owner's is for Aura). Switching on needs the Aura bot to be able to answer (chat:write)."""

        def switch(c):  # noqa: ANN001, ANN202
            if c.id != "slack":
                raise ConnectionsError(f"Talking to Aura works from Slack only (for now), not {c.label}.")
            if body.enabled and not c.live_configured:
                raise ConnectionsError("Set up live messages first: Aura hears you through them.")
            if body.enabled and not c.bot_can_post():
                raise ConnectionsError("The Aura bot can't post yet: Slack hasn't given it chat:write. Paste Aura's "
                                       "manifest into your Slack app if you haven't, then open Install App and click "
                                       "Reinstall to (your workspace's name) → Allow. Slack only gives the bot a new "
                                       "permission when the app is reinstalled. Then switch this on.")  # fmt: skip
            try:
                remote.configure(body.enabled, body.channel)
            except ValueError as e:
                raise ConnectionsError(str(e)) from e
            aura.toolbox.audit.record("slack_chat_switched", enabled=body.enabled, channel=remote.settings()["channel"])
            return c.status()

        return connection_call(connection_id, switch)

    @app.delete("/v1/connections/{connection_id}/live")
    def remove_live(connection_id: str) -> Response:
        def remove(c):  # noqa: ANN001, ANN202
            if hasattr(c, "remove_live"):
                c.remove_live()
            return c.status()

        return connection_call(connection_id, remove)

    @app.get("/v1/messages")
    def messages(after: int = 0, wait: float = 0) -> dict:
        """Live messages newer than `after`. With `wait` (seconds, up to 25) it waits for one: the
        app long-polls this to show each message as it arrives."""
        items = live.inbox.wait(max(0, after), min(max(wait, 0.0), 25.0))
        return {"messages": [m.public() for m in items], "latest": live.inbox.latest}

    @app.delete("/v1/connections/{connection_id}/credentials")
    def remove_credentials(connection_id: str) -> Response:
        def remove(c):  # noqa: ANN001, ANN202
            c.remove_credentials()
            return c.status()

        return connection_call(connection_id, remove)

    @app.post("/v1/connections/{connection_id}/connect")
    def connect(connection_id: str, body: ConnectIn) -> Response:
        """Starts a sign-in; the app opens the returned URL in the user's browser."""
        return connection_call(connection_id, lambda c: {"auth_url": c.begin(body.services), **c.status()})

    @app.post("/v1/connections/{connection_id}/check")
    def check_connection(connection_id: str) -> Response:
        return connection_call(connection_id, lambda c: c.check())

    @app.post("/v1/connections/{connection_id}/disconnect")
    def disconnect(connection_id: str) -> Response:
        def drop(c):  # noqa: ANN001, ANN202
            c.disconnect()
            return c.status()

        return connection_call(connection_id, drop)

    @app.get("/v1/developer")
    def developer_state() -> dict:
        builds = sorted(developer.builds.values(), key=lambda b: b.created, reverse=True)
        return {"engines": developer.engines_status(), "builds": [b.public(workshop) for b in builds],
                "budget_usd": developer.budget_usd, "repair_rounds": developer.repair_rounds,
                "timeout_minutes": int(developer.timeout // 60), "recovery": developer.recovery()}  # fmt: skip

    @app.put("/v1/developer/{engine}/model")
    def set_developer_model(engine: str, body: DeveloperModelIn) -> Response:
        """The model and effort one Developer runs on (the user, 2026-12-22): scope "chat" for the
        ChatView (Model settings: Trinity's `</>` replies, ask_developer jobs), "create" for the HOL
        Terminal (Neo, his crew, the reviewers)."""
        if engine not in developer.engines:
            return _error(404, "Choose Claude Code or Codex.")
        try:
            model, effort = developer.models.put(engine, body.model, body.effort, body.scope)
        except ValueError as e:
            return _error(422, str(e))
        aura.toolbox.audit.record("developer_model_chosen", engine=engine, model=model, effort=effort, scope=body.scope)
        return JSONResponse(next(e for e in developer.engines_status() if e["name"] == engine))

    @app.post("/v1/developer/{engine}/check")
    def check_developer(engine: str) -> Response:
        """Explicit, no-write account check for Claude Code or Codex."""
        try:
            return JSONResponse(developer.check_connection(engine))
        except DeveloperError as e:
            return _error(409, str(e))

    @app.get("/v1/recovery")
    def recovery() -> dict:
        """Builds and vault jobs a restart interrupted (the Workshop's recovery section)."""
        return {"items": developer.recovery()}

    @app.post("/v1/recovery/{item_id}/dismiss")
    def dismiss(item_id: str) -> Response:
        try:
            developer.dismiss(item_id)
        except DeveloperError as e:
            return _error(404, str(e))
        return JSONResponse({"items": developer.recovery()})

    @app.post("/v1/builds/{build_id}/retry", status_code=202)
    def retry_build(build_id: str) -> Response:
        """The user's click on an interrupted build's Retry: the same specification, engine and limits."""
        try:
            build = developer.retry(build_id)
        except DeveloperError as e:
            return _error(409, str(e))
        aura.toolbox.audit.record("approval", tool="develop_skill", args={"name": build.skill, "engine": build.engine},
                                  decision="retried in the Workshop", retry_of=build_id)  # fmt: skip
        return JSONResponse(build.public(workshop), status_code=202)

    @app.post("/v1/builds", status_code=202)
    def start_build(body: BuildIn) -> Response:
        """From the Workshop's New Skill sheet: the user's click, with the specification and the
        limits in view, is the approval."""
        try:
            build = developer.start(body.skill, body.specification, body.engine, body.improve)
        except DeveloperError as e:
            return _error(409, str(e))
        aura.toolbox.audit.record("approval", tool="develop_skill", args={"name": body.skill, "engine": body.engine},
                                  decision="approved in the Workshop")  # fmt: skip
        return JSONResponse(build.public(workshop), status_code=202)

    @app.get("/v1/builds/{build_id}")
    def get_build(build_id: str) -> Response:
        build = developer.builds.get(build_id)
        if build is None:
            return _error(404, "No such build.")
        return JSONResponse(build.public(workshop))

    @app.post("/v1/builds/{build_id}/stop")
    def stop_build(build_id: str) -> Response:
        try:
            return JSONResponse(developer.stop(build_id).public(workshop))
        except DeveloperError as e:
            return _error(404, str(e))

    @app.get("/v1/alerts")
    def alerts() -> dict:
        """Cheap enough for the menu bar to poll: Continuous Audit alerts and its clock, and the
        Developer's builds that are running or ready for the user's review."""
        builds = [b.public(workshop) for b in developer.builds.values()]
        current = [{k: b[k] for k in ("id", "skill", "stage", "message")} for b in builds
                   if b["stage"] in ("queued", "developing", "auditing", "repairing", "ready")]  # fmt: skip
        return {"alerts": aura.toolbox.continuous.alerts(), "continuous_audit": aura.toolbox.continuous.state(),
                "builds": current}  # fmt: skip

    @app.post("/v1/audit", status_code=202)
    def audit_now() -> Response:
        """Run the Continuous Audit's deep pass now (the Workshop's "Check now")."""
        continuous = aura.toolbox.continuous
        if continuous.state()["running"]:
            return _error(409, "A check is already running.")
        threading.Thread(target=lineage.in_background("job:continuous-audit", continuous.run), args=(DEEP,), daemon=True).start()
        return JSONResponse({**continuous.state(), "running": True}, status_code=202)

    @app.post("/v1/tasks", status_code=202)
    def propose(body: ProposeIn) -> Response:
        try:
            task = workshop.start_audit(body.skill)
        except WorkshopError as e:
            return _error(409, str(e))
        return JSONResponse(task.public(), status_code=202)

    @app.post("/v1/skills/{name}/audit", status_code=202)
    def audit_skill_again(name: str) -> Response:
        """The Workshop's "Audit again" on an installed skill. No model's tool reaches this."""
        build = developer.running()
        if build is not None and build.skill == name:  # its candidate would be in that build's way at hand-off
            return _error(409, f"A Developer is working on '{name}' now. Audit it again when that build has ended.")
        try:
            task = workshop.audit_again(name)
        except WorkshopError as e:
            return _error(409, str(e))
        return JSONResponse(task.public(), status_code=202)

    @app.post("/v1/modules", status_code=202)
    def request_module(body: ModuleIn) -> Response:
        """The user asks for a module to join the approved list. No model's tool reaches this."""
        try:
            task = workshop.request_module(body.name, body.version)
        except WorkshopError as e:
            return _error(409, str(e))
        return JSONResponse(task.public(), status_code=202)

    # ── custom servers (Sprint 7 phase 2a; mcp-host-design.md section 7). Only the user reaches these, through the
    # app: Neo's requests are refused (neo_belief.neo_refusal), and no tool of Aura's reads or writes any of it.

    @app.get("/v1/mcp")
    def custom_servers() -> dict:
        """The custom servers: what is approved or paused, and the reviews waiting on a Connection Card."""
        box = aura.toolbox
        return {"state": box.pins.state(),
                # that a connection has a credential, never what it is
                "servers": [{**record.public(), "credential": CREDENTIAL[bool(box.mcp.token(record.id))]}
                            for record in box.pins.records()],
                "reviews": [t.public() for t in workshop.connection_reviews()]}

    @app.post("/v1/mcp", status_code=202)
    def add_custom_server(body: McpServerIn) -> Response:
        """The user adds a server by its address. Its own list of tools is audited; nothing is approved here."""
        try:
            task = workshop.request_connection(body.id, body.name, body.url, body.token)
        except WorkshopError as e:
            return _error(409, str(e))
        return JSONResponse(task.public(), status_code=202)

    @app.post("/v1/mcp/{server_id}/decide")
    def decide_custom_server(server_id: str, body: McpDecisionIn) -> Response:
        if not turn.acquire(blocking=False):  # approving swaps the agent's tools between turns
            return busy()
        try:
            t = workshop.decide_connection(body.task, server_id, body.approve, body.tools)
        except DecisionNotRecorded as e:
            return _error(507, str(e))
        except WorkshopError as e:
            return _error(409, str(e))
        finally:
            turn.release()
        return JSONResponse(t.public())

    @app.delete("/v1/mcp/{server_id}")
    def remove_custom_server(server_id: str) -> Response:
        if not turn.acquire(blocking=False):
            return busy()
        box = aura.toolbox
        try:
            if box.pins.get(server_id) is None:
                return _error(404, "There is no such connection.")
            # Out of use first, whatever fails after: its session is ended (it carries the token; on another thread,
            # so this waits on no server). Then its token, which must be seen to be gone before the record goes: a
            # token never outlives its connection (R6; Aura's review). While it can't be, the record stays, paused,
            # as the token's owner: the id then still belongs to its host.
            box.mcp.forget(server_id)
            found = box.secrets.forget(connection_token(server_id))
            if found != GONE:
                box.pins.pause(server_id, "its token couldn't be removed from the Keychain, so it is kept here, paused. "
                                          "Unlock the Keychain and remove it again.")
                return _error(503, "The connection is paused and no longer used, but " + (
                    "its token couldn't be removed from the Keychain." if found == LEFT else
                    "the Keychain can't be read now, so Aura can't tell whether its token is gone.")
                    + " Unlock the Keychain and remove it again.")
            box.pins.remove(server_id)
        except OSError:
            left = "still listed" if box.pins.get(server_id) is not None else "gone from the list"
            return _error(503, f"The connection couldn't be removed cleanly: it is {left}. Look in Settings, Connections, and "
                               "remove it again if it is there.")
        finally:
            try:
                aura.reload_tools()  # on every way out: what is loaded follows what is approved now
            finally:
                turn.release()
        return JSONResponse({"ok": True})

    @app.post("/v1/agents/{name}/audit", status_code=202)
    def audit_agent(name: str) -> Response:
        try:
            task = workshop.propose_agent(name)
        except WorkshopError as e:
            return _error(409, str(e))
        return JSONResponse(task.public(), status_code=202)

    @app.get("/v1/tasks")
    def tasks() -> list[dict]:
        workshop.collect_field_notes()  # proposals left by scripts/field-notes.py become cards here (F7)
        # A custom server's review is answered on its own card, in Settings, Connections (GET /v1/mcp), not here.
        theirs = {t.id for t in workshop.connection_reviews(open_only=False)}
        return [t.public() for t in sorted(workshop.tasks.values(), key=lambda t: t.created, reverse=True) if t.id not in theirs]

    @app.get("/v1/tasks/{task_id}")
    def task(task_id: str, request: Request) -> Response:
        t = workshop.tasks.get(task_id)
        if t is None:
            return _error(404, "No such task.")
        if t.kind == "connection" and is_neo(request.headers):  # a card with a server's words nobody approved yet
            return _error(403, NEO_SERVERS)
        return JSONResponse({**t.public(), "diff": workshop.diff(task_id)})

    @app.post("/v1/tasks/{task_id}/decision")
    def decide(task_id: str, body: DecisionIn) -> Response:
        if not turn.acquire(blocking=False):  # deploying swaps the agent's tools between turns
            return busy()
        try:
            t = workshop.decide(task_id, body.approve)
            developer.task_decided(task_id, t.stage)
        except DecisionNotRecorded as e:
            try:  # it took effect; only its audit entry is missing. On the same full drive this can fail too
                developer.task_decided(task_id, "rejected")
            except Exception:
                log.exception("couldn't note the rejection of %s on its build", task_id)
            return _error(507, str(e))
        except WorkshopError as e:
            return _error(409, str(e))
        finally:
            turn.release()
        return JSONResponse(t.public())

    @app.post("/v1/tasks/{task_id}/clean")
    def clean_task(task_id: str) -> Response:
        """Make a clean copy of a blocked candidate (T7d). It waits in the inbox for a new audit."""
        if not turn.acquire(blocking=False):  # it can take a live skill out, which swaps the agent's tools
            return busy()
        try:
            result = workshop.clean_copy(task_id)
            developer.task_decided(task_id, "rejected")
            return JSONResponse(result)
        except DecisionNotRecorded as e:  # it took effect; only its audit entry is missing
            try:
                developer.task_decided(task_id, "rejected")
            except Exception:
                log.exception("couldn't note the clean copy of %s on its build", task_id)
            return _error(507, str(e))
        except WorkshopError as e:
            return _error(409, str(e))
        finally:
            turn.release()

    @app.post("/v1/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> Response:
        try:
            return JSONResponse(workshop.cancel(task_id).public())
        except WorkshopError as e:
            return _error(409, str(e))

    @app.get("/v1/status")
    def status() -> dict:
        rss = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True).stdout.strip()
        try:
            docker = subprocess.run([find_docker(), "info"], capture_output=True, timeout=5).returncode == 0
        except Exception:  # noqa: BLE001
            docker = False
        installed = [s for s in skills.scan() if s.status == "approved"]
        return {
            "model": aura.settings.model,
            "model_loaded": keeper.loaded(),
            "server_memory_mb": round(int(rss or 0) / 1024),
            "docker": docker,
            "skills": {"enabled": sum(s.loaded for s in installed), "installed": len(installed)},
            "tasks_running": sum(t.stage in ("staging", "auditing") for t in workshop.tasks.values()),
            "alerts": aura.toolbox.continuous.alerts(),
            "continuous_audit": aura.toolbox.continuous.state(),
            **lifecycle_state(),
        }

    @app.post("/v1/warmup", status_code=202)
    def warmup() -> dict:
        keeper.warm_soon()
        return {"status": "warming"}

    @app.post("/v1/models/prepare", status_code=202)
    def prepare_model(body: ModelChoiceIn) -> Response:
        """The chat box picked a model: load it now (a llama.cpp model starts llama-server), and
        stop llama-server if another model was picked, so the first message doesn't wait. Never
        during a turn: the next turn prepares its own model."""
        try:
            choice = ModelChoice(body.provider, body.model).validate()
        except ValueError as e:
            return _error(422, str(e))
        return start_prepare(choice)

    def start_prepare(choice: ModelChoice, select: bool = True) -> Response:
        """Load a model in the background (and, for the chat box's pick, select it); a newer choice
        makes this one stale."""
        if turn.locked():
            return JSONResponse({"status": "busy"}, status_code=202)
        mark_active()
        # The chosen model is the one the next message uses: health reports on it from now.
        try:
            if select:
                aura.select_model(choice)
        except ValueError as e:  # e.g. a Claude model with no API key: the message says so
            return _error(422, str(e))
        with app.state.model_prepare_generation_lock:
            app.state.model_prepare_generation += 1
            generation = app.state.model_prepare_generation
        threading.Thread(target=load_local, args=(choice, generation), name="aura-prepare-model", daemon=True).start()
        return JSONResponse({"status": "preparing"}, status_code=202)

    return app


# ── process entry point ─────────────────────────────────────────────────────────────────────


def _log_to(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger("aura").addHandler(handler)
    logging.getLogger("aura").setLevel(logging.INFO)


def main() -> None:
    token = os.environ.get("AURA_SERVER_TOKEN")
    launched_by_app = token is None
    if launched_by_app:
        token = sys.stdin.readline().strip()
    if len(token) < MIN_TOKEN_CHARS:
        sys.exit(
            f"aura-server: needs a token of at least {MIN_TOKEN_CHARS} characters on the first "
            "line of stdin (or in AURA_SERVER_TOKEN)."
        )
    settings = Settings.from_env()
    if problem := settings.start_problem():  # off the Mac: the wrong disk, or no store for its keys
        sys.exit(f"aura-server: {problem}")
    _log_to(settings.audit_log.parent / "server.log")
    if notice := secrets_backend_notice():  # a scratch run says that it is one, on the terminal and in the log
        print(f"aura-server: {notice}", file=sys.stderr, flush=True)
        log.warning(notice)
    try:  # T3: copies of Vault files an earlier server left behind (a crash or a kill), before any run
        if left := sandbox_inputs.reconcile():
            log.info("removed %d abandoned sandbox input folder(s)", left)
    except OSError:
        log.warning("couldn't look for abandoned sandbox input folders", exc_info=True)
    try:
        aura = Aura(settings, publish_capabilities=True)  # keeps the vault's read-only Capabilities.md current
        if (containment := getattr(aura.toolbox, "containment", None)) is not None:
            # Security T5-6: a job, build or session stopped before a crash may have left its container
            # running. Aura's own are removed (as at exit) before such a stop is called confirmed. Only
            # when one is waiting, and before this start has made any container of its own.
            try:
                containment.at_start(lambda: cleanup_aura_docker(aura.toolbox.audit))
            except Exception:  # the stops stay as they were
                log.warning("the stops from before this start couldn't be settled", exc_info=True)
        vault_map.seed(aura.toolbox.vault)  # the Codex of Emergence, laid out once
        aura.toolbox.resolution.publish()  # its folder, with today's methodology
        aura.toolbox.concepts.publish()  # T4h: a copy left as it was under a hold is brought up to date after release
        # New skills in Aura's repository wait in the Skills Inbox for the audit (never loaded here).
        aura.toolbox.workshop.offer_repo_skills()
    except OSError as e:
        sys.exit(f"aura-server: couldn't start: {e}")

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", int(os.environ.get("AURA_SERVER_PORT", "0"))))
    sock.listen(64)  # accept connections (queued) before announcing readiness
    app = create_app(aura, token)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            log_level="warning",
            access_log=False,  # request bodies are private conversation
            lifespan="off",
            timeout_graceful_shutdown=3,
        )
    )
    if launched_by_app:

        def exit_with_app() -> None:
            sys.stdin.read()  # returns at EOF: the app quit or crashed
            log.info("stdin closed; shutting down")
            server.should_exit = True

        threading.Thread(target=exit_with_app, daemon=True).start()

    aura.toolbox.continuous.start(idle=app.state.idle)  # quick pass now; deep pass daily, when idle
    aura.toolbox.live.start()  # Slack and Discord live messages, for whatever is set up
    log.info("listening on 127.0.0.1:%d", sock.getsockname()[1])
    print(f"AURA_READY port={sock.getsockname()[1]}", flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        # Closing the app closes stdin. Before the server process exits, stop active jobs and
        # reclaim every Docker resource in Aura's own namespace.
        aura.toolbox.developer.stop_tasks()
        aura.toolbox.live.stop()
        if (records := getattr(aura.toolbox, "lineage", None)) is not None:
            records.checkpoint()  # T4j: the anchor's high-water mark, after the last work has stopped
        if aura.toolbox.local_server is not None:
            aura.toolbox.local_server.close()  # stops llama-server, unloading its model
        cleanup_aura_docker(aura.toolbox.audit)
