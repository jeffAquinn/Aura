"""Lifecycle and model storage for oMLX on Apple silicon.

oMLX is a multi-model, OpenAI-compatible server.  Aura starts one controlled daemon for local
requests and keeps its model directory separate from the MLX-LM single-model runtime.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from aura.context_capacity import kv_bytes_per_token, memory_tokens
from aura.llama_server import LocalModelError
from aura.model_routing import ModelChoice, omlx_root, valid_model_name
from aura.omlx_memory import (
    OS_RESERVE_GB,
    GiB,
    MiB,
    OmlxMemorySnapshot,
    physical_memory_gb,
    server_refusal_message,
)

log = logging.getLogger(__name__)

LOAD_TIMEOUT = 120.0
MEMORY_GUARDS = {"safe", "balanced", "aggressive"}
# oMLX's scheduler keeps a reaction margin below the final process ceiling
# before admitting a prefill.  The value is intentionally conservative and is
# only used when the server does not expose the scheduler's admission line.
PREFILL_SAFETY_MARGIN_BYTES = 512 * MiB
# oMLX finds models only when it starts (2026-12-04): one installed while a service the user runs
# (Homebrew) is up stays unknown to it until that service restarts. Aura restarts that service after
# a Models-window download, from the user's Aura project root, so the same command also works there.
RESTART_SERVICE = "Restart oMLX (brew services restart omlx) to use it."
# 8-bit KV cache by default for each model Aura downloads (the user, 2026-12-04): about half the
# context memory, with little loss. oMLX can't compress GLM-5.3's composite cache, and models with
# no chat KV cache (speech, audio, embedding, reranking) have nothing to compress.
KV8 = {"turboquant_kv_enabled": True, "turboquant_kv_scheme": "affine8", "turboquant_kv_bits": 8.0}
NO_KV_CACHE = ("glm5_next", "tts", "whisper", "asr", "audio", "speech", "embed", "bert", "rerank")
FALLBACK_KV_BYTES_PER_TOKEN = 128 * 1024  # a model whose config gives no attention shape (omlx_memory's estimate)
OMLX_CONTEXT_DEFAULTS = {
    "mellum2.1-12b-a2.5b-thinking-6bit": 131072,
    "qwen2.5-coder-14b-instruct-4bit": 65536,
}


class OmlxServerError(LocalModelError):
    """Aura could not start or use oMLX."""


def _detail(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", ""))[:300] or f"HTTP {response.status_code}"
    except (ValueError, AttributeError):  # not JSON, or JSON that isn't an object
        return f"HTTP {response.status_code}"


def omlx_server_path(settings: Any) -> str:
    candidates = (
        str(settings.omlx_cli),
        os.path.expanduser("~/.omlx/bin/omlx"),
        "/opt/homebrew/bin/omlx",
        "/usr/local/bin/omlx",
    )
    found = shutil.which("omlx")
    for candidate in ((found,) if found else ()) + candidates:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    return str(settings.omlx_cli)


def omlx_installed(settings: Any) -> bool:
    return os.access(omlx_server_path(settings), os.X_OK)


def brew_path() -> str | None:
    """Homebrew's executable, including the standard Apple-silicon and Intel locations."""
    found = shutil.which("brew")
    if found:
        return found
    return next((path for path in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")
                 if os.access(path, os.X_OK)), None)


def _is_model_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    # SafeTensors repositories normally have config.json; accepting weight files also supports
    # repositories that omit config metadata until the first server load.
    return (path / "config.json").is_file() or any(path.glob("*.safetensors"))


def omlx_models(settings: Any) -> list[str]:
    """Return model IDs represented by directories in oMLX's model root.

    Both ``models/foo`` and Hugging Face-style ``models/org/foo`` layouts are supported.  The
    public model ID is the leaf directory, matching oMLX's local model discovery convention.
    """
    root = Path(settings.omlx_models_dir).expanduser()
    if not root.is_dir():
        return []
    names: set[str] = set()
    for child in root.iterdir():
        if _is_model_dir(child) and valid_model_name(child.name):
            names.add(child.name)
            continue
        if child.is_dir():
            for nested in child.iterdir():
                if _is_model_dir(nested) and valid_model_name(nested.name):
                    names.add(nested.name)
    return sorted(names)


class OmlxServer:
    def __init__(self, settings: Any, audit: Any = None, busy: Callable[[], bool] = lambda: False,
                 before_load: Callable[[], None] = lambda: None):
        self.settings = settings
        self.audit = audit
        self.busy = busy
        self.before_load = before_load
        self.binary = omlx_server_path(settings)
        parsed = urlsplit(omlx_root(settings))
        self.host, self.port = parsed.hostname or "127.0.0.1", parsed.port or 8000
        self.root = omlx_root(settings)
        self.models_dir = Path(settings.omlx_models_dir).expanduser()
        self.cache_dir = Path(settings.omlx_cache_dir).expanduser()
        self._proc: subprocess.Popen[bytes] | None = None
        self._owned = False
        self.model: str | None = None
        self._ready = False
        self._wanted: str | None = None
        self._last_used = time.monotonic()

    def installed(self) -> bool:
        self.binary = omlx_server_path(self.settings)
        return omlx_installed(self.settings)

    def models(self) -> list[str]:
        return omlx_models(self.settings)

    def loaded(self, model: str) -> bool:
        return self._ready and self.model == model and (self._proc is None or self._proc.poll() is None)

    def unfinished(self, model: str) -> bool:
        """A model folder an interrupted download left: a weight file still being fetched, a shard
        its index names that isn't there, or no weights at all. oMLX skips such a folder."""
        folder = self.models_dir / model
        if not folder.is_dir():
            return False
        if any((folder / ".cache/huggingface/download").glob("*.incomplete")):
            return True
        try:
            index = json.loads((folder / "model.safetensors.index.json").read_text())
            return any(not (folder / shard).is_file() for shard in set(index.get("weight_map", {}).values()))
        except FileNotFoundError:
            return not any(folder.glob("*.safetensors"))
        except (OSError, ValueError, AttributeError):
            return True

    def served(self) -> set[str] | None:
        """The models the running oMLX knows, or None when it can't say (then nothing is refused)."""
        try:
            response = httpx.get(f"{self.root}/v1/models", timeout=3)
            if response.status_code != 200:
                return None
            return {str(m.get("id")) for m in response.json().get("data", []) if isinstance(m, dict)}
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    def windows(self) -> dict[str, int]:
        """Each model's own largest context, as the running oMLX reports it (`max_model_len`: the
        model's maximum, or the per-model limit set in oMLX). {} when oMLX can't say."""
        try:
            response = httpx.get(f"{self.root}/v1/models", timeout=3)
            listed = response.json().get("data", []) if response.status_code == 200 else []
        except (httpx.HTTPError, ValueError, AttributeError):
            return {}
        return {str(m["id"]): m["max_model_len"] for m in listed
                if isinstance(m, dict) and m.get("id") and isinstance(m.get("max_model_len"), int) and m["max_model_len"] > 0}

    def disk_window(self, model: str) -> int | None:
        """The model's own largest context from its folder, for when the daemon isn't up to report
        it: its config's max_position_embeddings, held to a per-model limit set in oMLX."""
        try:
            config = json.loads((self.models_dir / model / "config.json").read_text())
        except (OSError, ValueError):
            return None
        text = config.get("text_config") if isinstance(config, dict) and isinstance(config.get("text_config"), dict) else {}
        trained = config.get("max_position_embeddings", text.get("max_position_embeddings")) if isinstance(config, dict) else None
        try:
            limit = json.loads((self.models_dir.parent / "model_settings.json").read_text())["models"][model].get("max_context_window")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            limit = None
        known = [n for n in (trained, limit) if isinstance(n, int) and n > 0]
        return min(known) if known else None

    def _kv_bits(self, model: str) -> float | None:
        """The KV-cache quantization oMLX applies to the model (its own per-model settings), if any."""
        try:
            entry = json.loads((self.models_dir.parent / "model_settings.json").read_text())["models"][model]
            return float(entry["turboquant_kv_bits"]) if entry.get("turboquant_kv_enabled") else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def memory_window(self, model: str) -> int | None:
        """How many tokens of context fit in memory beside the model's weights: worked out from the
        model's own shape (config.json), its KV-cache setting, its weights' size and oMLX's live
        memory ceiling (this Mac's installed memory when oMLX isn't running). None when the model
        isn't installed or its config can't be read. An estimate: oMLX's own guard stays the
        authority on each request."""
        folder = self.models_dir / model
        try:
            config = json.loads((folder / "config.json").read_text())
            weights = sum(f.stat().st_size for f in folder.glob("*.safetensors"))
        except (OSError, ValueError):
            return None
        if not isinstance(config, dict) or weights <= 0:
            return None
        per_token = kv_bytes_per_token(config, self._kv_bits(model)) or FALLBACK_KV_BYTES_PER_TOKEN
        ceiling = self._memory_ceiling()
        if ceiling is None:
            installed = physical_memory_gb()
            if installed is None:
                return None
            ceiling = int((installed - OS_RESERVE_GB) * GiB)
        return memory_tokens(ceiling, weights, per_token)

    def _memory_ceiling(self) -> int | None:
        """oMLX's memory ceiling for models, less its prefill margin; reported with or without a
        model loaded. None when oMLX isn't running or doesn't say."""
        try:
            pool = httpx.get(f"{self.root}/health", timeout=1.5).json().get("engine_pool") or {}
            ceiling = int(pool.get("final_ceiling") or 0)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return None
        return ceiling - PREFILL_SAFETY_MARGIN_BYTES if ceiling > PREFILL_SAFETY_MARGIN_BYTES else None

    def loading(self, model: str) -> bool:
        """Starting Aura's own daemon for the model, or loading its weights on a service."""
        return (self.model == model and not self._ready
                and (self._proc is None or self._proc.poll() is None) and self._wanted == model)

    def touch(self) -> None:
        self._last_used = time.monotonic()

    def memory_snapshot(self) -> OmlxMemorySnapshot | None:
        """Read oMLX's live memory admission values without failing a turn.

        ``/health`` is unauthenticated and available on every supported oMLX
        version.  ``/admin/api/activity`` adds the enforcer's process RSS and
        pressure level when admin access is enabled.  These probes are best
        effort: an unavailable metric yields ``None`` so oMLX remains the
        source of truth instead of Aura inventing a false block.
        """
        health: dict[str, Any] = {}
        activity: dict[str, Any] = {}
        try:
            response = httpx.get(f"{self.root}/health", timeout=1.5)
            if response.status_code in (200, 503):
                payload = response.json()
                if isinstance(payload, dict):
                    health = payload
        except (httpx.HTTPError, ValueError):
            return None

        try:
            response = httpx.get(f"{self.root}/admin/api/activity", timeout=1.5)
            if response.status_code == 200:
                payload = response.json()
                if isinstance(payload, dict):
                    activity = payload.get("active_models", payload)
        except (httpx.HTTPError, ValueError):
            pass

        pool = health.get("engine_pool")
        pool = pool if isinstance(pool, dict) else {}
        pressure = activity.get("memory_pressure")
        pressure = pressure if isinstance(pressure, dict) else {}
        current = pressure.get("current_bytes") or activity.get("model_memory_used") \
            or pool.get("current_model_memory")
        ceiling = activity.get("model_memory_max") or pool.get("final_ceiling")
        try:
            current = int(current or 0)
            ceiling = int(ceiling or 0)
        except (TypeError, ValueError):
            return None
        if current <= 0 or ceiling <= 0:
            return None

        # The final ceiling is the process limit; prefill admission leaves a
        # scheduler safety margin.  Never label the activity hard watermark as
        # a Metal cap; use the explicit macOS wired-limit sysctl when present.
        dynamic = max(0, ceiling - PREFILL_SAFETY_MARGIN_BYTES)
        metal_cap = 0
        try:
            probe = subprocess.run(
                ["sysctl", "-n", "iogpu.wired_limit_mb"],
                capture_output=True,
                text=True,
                timeout=0.25,
                check=False,
            )
            wired_mb = int(probe.stdout.strip() or 0)
            if wired_mb > 0:
                metal_cap = wired_mb * MiB
        except (OSError, subprocess.SubprocessError, ValueError):
            # Non-macOS hosts and machines without an explicit sysctl fall back
            # to oMLX's dynamic ceiling; never guess a physical cap.
            pass
        return OmlxMemorySnapshot(
            current_bytes=current,
            dynamic_limit_bytes=dynamic,
            metal_cap_bytes=metal_cap,
            model_bytes=int(pool.get("current_model_memory") or activity.get("model_memory_used") or 0),
            pressure_level=str(pressure.get("pressure_level") or "ok"),
            source="health+admin/activity" if activity else "health",
        )

    def prepare(self, choice: ModelChoice, cancel: Any = None) -> None:
        self._wanted = choice.model if choice.provider == "omlx" else None
        if choice.provider == "omlx":
            self.ensure(choice.model, cancel)
        else:
            self.stop("another model was chosen")

    def ensure(self, model: str | None = None, cancel: Any = None) -> None:
        self._wanted = model
        if model and self.loaded(model):
            self.touch()
            return
        if not self.installed():
            raise OmlxServerError("oMLX is not installed. Install it from Aura Models → Local, then try again.")
        if self._ready and self._proc is not None:
            # oMLX can serve multiple model IDs from one daemon, but that also permits the prior
            # model's weights to remain resident. Aura owns this daemon and promises one local
            # model at a time, so replace the process before admitting the new model.
            self.stop("another oMLX model was chosen")
            self._wanted = model  # stop() clears it; the start below must still be wanted (review)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex((self.host, self.port)) == 0:
                if self._healthy():  # a service the user runs (brew): Aura loads and unloads only weights
                    if not model:  # only "is oMLX up" (a download): keep the loaded model as it is
                        self._ready = True
                        return
                    if (known := self.served()) is not None and model not in known:  # before any unload
                        if self.unfinished(model):  # oMLX skips it however often it restarts
                            raise OmlxServerError(f"The download of {model} didn't finish. Download it "
                                                  "again to resume from where it stopped.")
                        raise OmlxServerError(f"oMLX hasn't seen {model} yet: it looks for new models only "
                                              f"when it starts. {RESTART_SERVICE}")
                    previous = self.model if self.model not in (None, model) else None
                    others = {previous} if previous else set()
                    if not self._owned:
                        # Aura may have restarted while the user's Homebrew service kept a model
                        # loaded, so self.model can be empty even though oMLX has resident weights.
                        # Unload every other model the service knows before loading this one (best
                        # effort: unloading one that isn't loaded changes nothing).
                        others |= (known if known is not None else set(self.models())) - {model}
                    for other in sorted(others):  # one at a time, and each asked only once
                        self._unload_weights(other, "another oMLX model was chosen")
                    self.model, self._ready = model, False  # loading: a second prepare waits for this one
                    self.before_load()
                    self._load_weights(model, cancel, previous)
                    self._ready = True
                    return
                raise OmlxServerError(f"Another program is using {self.host}:{self.port}, so Aura can't start oMLX there.")
        self.before_load()
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        memory_guard = str(getattr(self.settings, "omlx_memory_guard", "aggressive")).strip().lower()
        if memory_guard not in MEMORY_GUARDS:
            memory_guard = "aggressive"
        self._proc = subprocess.Popen(
            [self.binary, "serve", "--model-dir", str(self.models_dir), "--host", self.host,
             "--port", str(self.port), "--headless", "--memory-guard", memory_guard,
             "--max-concurrent-requests", "1", "--hot-cache-max-size", "0",
             "--initial-cache-blocks", "256", "--paged-ssd-cache-dir", str(self.cache_dir),
             "--paged-ssd-cache-max-size", str(getattr(self.settings, "omlx_cache_max_size", "20GB"))],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self._owned, self.model, self._ready = True, model, False
        started = time.monotonic()
        while not self._healthy():
            if self._proc.poll() is not None:
                self.stop("it stopped while starting")
                raise OmlxServerError("oMLX stopped while starting. Check its installation and model directory.")
            if cancel is not None and cancel.is_set():
                self.stop("starting was stopped")
                raise OmlxServerError("Starting oMLX was stopped.")
            if self._wanted != model or time.monotonic() - started > LOAD_TIMEOUT:
                self.stop("it took too long to start")
                raise OmlxServerError("oMLX took too long to start.")
            time.sleep(0.25)
        self._ready = True
        self.touch()
        if self.audit is not None:
            self.audit.record("local_provider_started", provider="omlx", pid=self._proc.pid,
                              seconds=round(time.monotonic() - started, 1))
        if model:
            self._load_weights(model, cancel)

    def _load_weights(self, model: str, cancel: Any = None, previous: str | None = None) -> None:
        """Load the model's weights now, so the first request doesn't wait for them (oMLX otherwise
        loads on first use, and keeps them until told to unload). Blocks until they're loaded; a
        Stop or a newer choice meanwhile unloads them again."""
        try:
            response = httpx.post(f"{self.root}/v1/models/{model}/load", timeout=LOAD_TIMEOUT)
            problem = None if response.status_code in (200, 202) else _detail(response)
        except httpx.HTTPError as error:
            problem = type(error).__name__
        if problem is None and ((cancel is not None and cancel.is_set()) or self._wanted != model):
            if not self._owned:
                self._unload_weights(model, "loading was stopped")
            problem = "loading was stopped"
        if problem is not None:
            if self._owned:
                self.stop("the model couldn't load")  # never leave Aura's own daemon running untracked
            self._ready, self.model = False, None
            message = server_refusal_message(problem) or f"oMLX couldn't load {model}: {problem}"
            raise OmlxServerError(message + (f" ({previous} was unloaded first.)" if previous else ""))
        self.touch()
        if self.audit is not None:
            self.audit.record("local_model_loaded", provider="omlx", model=model)

    def _unload_weights(self, model: str, reason: str) -> None:
        """Unload weights Aura loaded on a service it doesn't own (best effort: a model already
        unloaded, or oMLX gone, is fine; a hung service holds a model switch for 5 s at most)."""
        try:
            response = httpx.post(f"{self.root}/v1/models/{model}/unload", timeout=5)
            if response.status_code in (200, 202) and self.audit is not None:
                self.audit.record("local_model_unloaded", provider="omlx", model=model, reason=reason)
        except httpx.HTTPError:
            pass

    def download(self, model: str) -> str | None:
        """Download an MLX SafeTensors repository into oMLX's managed directory. When a service the
        user runs is up, it is restarted so it finds the model; the note says what happened."""
        if not model or "/" not in model:
            raise OmlxServerError("oMLX downloads use a Hugging Face repository, such as mlx-community/Qwen3-Coder-30B-A3B-Instruct-3bit.")
        target = self.models_dir / model.rsplit("/", 1)[-1]
        if target.exists() and not self.unfinished(target.name):
            raise OmlxServerError(f"oMLX model '{target.name}' is already installed.")
        # An unfinished one resumes: Hugging Face keeps the parts it fetched in the folder.
        self.models_dir.mkdir(parents=True, exist_ok=True)
        # A service the user runs counts as running: the download leaves its loaded model alone.
        was_running = (self._proc is not None and self._proc.poll() is None) or (self._ready and not self._owned)
        try:
            # Keep the provider lifecycle explicit: Aura owns the temporary daemon used for the
            # download, then closes it before returning the refreshed catalog.
            if not was_running:
                self.ensure()
            from huggingface_hub import snapshot_download
            snapshot_download(repo_id=model, local_dir=str(target))
        except Exception as exc:
            if target.exists() and not any(target.iterdir()):
                target.rmdir()
            if not was_running:
                self.stop("download failed")
            raise OmlxServerError(f"Could not download oMLX model '{model}': {exc}") from exc
        if not was_running:
            self.stop("download completed")
        self._default_kv8(target)
        # Only a service the user runs needs the restart: oMLX finds models when it starts, and
        # Aura's own daemon starts when the model is chosen. Restarting a service that isn't running
        # would start a second oMLX beside Aura's.
        return self.restart_brew_service() if was_running and not self._owned else None

    def restart_brew_service(self) -> str:
        """Restart the user-managed oMLX service from Aura's project root.

        The download itself remains successful when Homebrew is unavailable or the service restart
        fails; the returned note tells the user exactly how to finish it from their own terminal.
        """
        root = Path(self.settings.project_dir).expanduser()
        command = ("brew", "services", "restart", "omlx")
        brew = brew_path()
        if brew is None:
            return f"Downloaded successfully, but Homebrew was not found. Run `{ ' '.join(command) }` from {root}."
        if not root.is_dir():
            return f"Downloaded successfully, but Aura's project root {root} is unavailable. Run `{ ' '.join(command) }` from that folder."
        try:
            result = subprocess.run((brew, *command[1:]), cwd=str(root), check=False,
                                    capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"Downloaded successfully, but oMLX could not restart. Run `{ ' '.join(command) }` from {root}: {error}"
        if result.returncode != 0:
            detail = " ".join((result.stderr or result.stdout or "Homebrew returned an error").split())[-300:]
            return f"Downloaded successfully, but oMLX could not restart ({detail}). Run `{ ' '.join(command) }` from {root}."
        # A Homebrew restart invalidates any model/ready state Aura cached for the external daemon.
        self._ready, self.model = False, None
        return f"oMLX restarted with `{ ' '.join(command) }` from {root}."

    def _default_kv8(self, target: Path) -> None:
        """Apply Aura's safe oMLX defaults in the model's own settings file.

        The 8-bit KV profile applies to chat models. The two quantized checkpoints with measured
        sweet spots also get their per-model context ceiling; an existing user value always wins.
        Nothing is loaded here: a model the setting doesn't suit is never tried implicitly.
        """
        try:
            kind = str(json.loads((target / "config.json").read_text()).get("model_type") or "").lower()
        except (OSError, ValueError, AttributeError):
            return  # no readable config.json: nothing is assumed
        defaults = {}
        if kind and not any(word in kind for word in NO_KV_CACHE):
            defaults.update(KV8)
        name = target.name.lower()
        if context := next((value for family, value in OMLX_CONTEXT_DEFAULTS.items() if family in name), None):
            defaults["max_context_window"] = context
        if not defaults:
            return
        path = self.models_dir.parent / "model_settings.json"
        try:
            data = json.loads(path.read_text()) if path.exists() else {"version": 3, "models": {}}
            entry = data.setdefault("models", {}).setdefault(target.name, {})
            user_kv_choice = "turboquant_kv_enabled" in entry
            changed = False
            for setting, value in defaults.items():
                if setting.startswith("turboquant_kv_") and user_kv_choice:
                    continue  # a user's explicit KV choice owns the whole KV profile
                if setting not in entry:
                    entry[setting] = value
                    changed = True
            if not changed:
                return
            temporary = path.with_name(path.name + ".aura-tmp")
            temporary.write_text(json.dumps(data, indent=2) + "\n")
            os.replace(temporary, path)
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("couldn't set 8-bit KV cache for %s: %s", target.name, exc)

    def delete(self, model: str) -> None:
        if self.model == model:
            self.stop("model deleted")
        root = self.models_dir.resolve()
        if not root.is_dir():
            raise OmlxServerError(f"oMLX model '{model}' is not installed.")
        target = (root / model).resolve()
        if target.parent != root or not target.is_dir():
            # Also permit one Hugging Face organization directory, while never allowing traversal.
            matches = [p for p in root.iterdir() if p.is_dir() and p.name == model]
            target = matches[0].resolve() if matches else target
        if target.parent != root or not target.is_dir():
            raise OmlxServerError(f"oMLX model '{model}' is not installed.")
        shutil.rmtree(target)

    def stop(self, reason: str = "Aura quit") -> None:
        self._wanted = None
        proc, model, owned = self._proc, self.model, self._owned
        if not owned and model and self._ready:  # an owned daemon takes its weights with it
            self._unload_weights(model, reason)
        if proc is not None and owned and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        self._proc, self._owned, self.model, self._ready = None, False, None, False
        if self.audit is not None and model:
            self.audit.record("local_provider_stopped", provider="omlx", model=model, reason=reason)

    def close(self) -> None:
        self.stop("Aura quit")

    def _healthy(self) -> bool:
        try:
            response = httpx.get(f"{self.root}/health", timeout=2)
            if response.status_code == 200:
                return True
            if response.status_code != 404:
                return False
            return httpx.get(f"{self.root}/v1/models", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False
