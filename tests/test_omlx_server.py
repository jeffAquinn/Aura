"""oMLX weights (2026-12-04): Aura loads the startup model's weights when it prepares it, and unloads
them on idle or when another model is chosen, also when oMLX runs as a service Aura didn't start."""

import json
import subprocess
from pathlib import Path

import httpx
import pytest

from aura.omlx_server import OmlxServer, OmlxServerError


class _Probe:
    """The oMLX port is already taken: a service the user runs (brew), not Aura's own daemon."""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def connect_ex(self, _address):
        return 0


@pytest.fixture
def service(monkeypatch, settings):
    calls: list[str] = []
    replies: dict[str, int] = {}

    def post(url, **_):
        calls.append(url)
        return httpx.Response(replies.get(url.rsplit("/", 1)[1], 200), json={"detail": "refused"},
                              request=httpx.Request("POST", url))

    order: list[str] = []
    server = OmlxServer(settings, before_load=lambda: order.append("before_load"))
    monkeypatch.setattr(server, "installed", lambda: True)
    monkeypatch.setattr(server, "_healthy", lambda: True)
    monkeypatch.setattr("aura.omlx_server.socket.socket", lambda *a, **k: _Probe())
    monkeypatch.setattr("aura.omlx_server.httpx.post", lambda url, **k: order.append(url.rsplit("/", 1)[1]) or post(url, **k))
    monkeypatch.setattr(server, "served", lambda: None)  # never the Mac's real oMLX; a test lists its models
    return server, calls, replies, order


def test_preparing_a_model_on_a_service_aura_didnt_start_loads_its_weights(service):
    server, calls, _, order = service
    server.ensure("gemma-4-12B-it-4bit")
    assert calls == [f"{server.root}/v1/models/gemma-4-12B-it-4bit/load"]
    assert order == ["before_load", "load"]  # Ollama's models go first: the two never share memory
    assert server.loaded("gemma-4-12B-it-4bit")


def test_idle_or_another_model_unloads_the_weights_aura_loaded(service):
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    server.stop("Aura was idle")
    assert calls[-1] == f"{server.root}/v1/models/gemma-4-12B-it-4bit/unload"
    assert server.model is None and not server.loaded("gemma-4-12B-it-4bit")
    calls.clear()
    server.stop("again")  # nothing of Aura's is loaded: nothing to unload
    assert calls == []


def test_a_model_oMLX_refuses_to_load_is_an_error_and_not_marked_loaded(service):
    server, _, replies, _ = service
    replies["load"] = 507
    with pytest.raises(OmlxServerError, match="couldn't load"):
        server.ensure("gemma-4-26B")
    assert not server.loaded("gemma-4-26B")


def test_an_unload_oMLX_refuses_never_fails_stop(service):
    server, _, replies, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    replies["unload"] = 400  # "Model not loaded": someone unloaded it already
    server.stop("Aura was idle")
    assert server.model is None


def test_switching_models_on_the_service_unloads_the_first_one_first(service):
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    server.ensure("Qwen3-Coder-30B")  # one local model at a time
    assert calls[1:] == [f"{server.root}/v1/models/gemma-4-12B-it-4bit/unload",
                         f"{server.root}/v1/models/Qwen3-Coder-30B/load"]


# ── Code review (2026-12-04) ──────────────────────────────────────────────────────────────────


def test_a_load_in_flight_on_the_service_counts_as_loading(service, monkeypatch):
    server, _, _, _ = service
    seen = []
    real = server._load_weights
    monkeypatch.setattr(server, "_load_weights",
                        lambda model, *rest: seen.append(server.loading(model)) or real(model, *rest))
    server.ensure("gemma-4-12B-it-4bit")
    assert seen == [True]  # reopening the HOL window meanwhile starts nothing new


def test_ensure_without_a_model_keeps_track_of_the_loaded_one(service):
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    server.ensure()  # a download asks only that oMLX is up
    assert server.model == "gemma-4-12B-it-4bit"
    server.stop("Aura was idle")
    assert calls[-1].endswith("/gemma-4-12B-it-4bit/unload")


def test_a_load_stopped_meanwhile_is_unloaded_and_refused(service):
    import threading

    server, calls, _, _ = service
    cancel = threading.Event()
    cancel.set()  # Stop pressed (or another model chosen) while the weights loaded
    with pytest.raises(OmlxServerError, match="stopped"):
        server.ensure("gemma-4-26B", cancel)
    assert calls[-1].endswith("/gemma-4-26B/unload") and not server.loaded("gemma-4-26B")


def test_a_refused_switch_says_the_previous_model_was_unloaded(service):
    server, _, replies, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    replies["load"] = 507
    with pytest.raises(OmlxServerError, match="gemma-4-12B-it-4bit was unloaded"):
        server.ensure("Qwen3-Coder-30B")


def test_a_load_oMLX_accepts_for_later_counts_as_loaded(service):
    server, _, replies, _ = service
    replies["load"] = 202
    server.ensure("gemma-4-12B-it-4bit")
    assert server.loaded("gemma-4-12B-it-4bit")


def test_a_failed_load_on_auras_own_daemon_stops_it(monkeypatch, settings):
    class Process:
        pid, terminated = 7, False
        def poll(self): return None
        def terminate(self): self.terminated = True
        def wait(self, timeout=None): return 0
        def kill(self): self.terminated = True

    class Free(_Probe):
        def connect_ex(self, _address): return 1

    proc = Process()
    server = OmlxServer(settings)
    monkeypatch.setattr(server, "installed", lambda: True)
    monkeypatch.setattr(server, "_healthy", lambda: True)
    monkeypatch.setattr("aura.omlx_server.socket.socket", lambda *a, **k: Free())
    monkeypatch.setattr("aura.omlx_server.subprocess.Popen", lambda *a, **k: proc)
    monkeypatch.setattr("aura.omlx_server.httpx.post", lambda url, **k: httpx.Response(
        507, json={"detail": "refused"}, request=httpx.Request("POST", url)))
    with pytest.raises(OmlxServerError):
        server.ensure("gemma-4-26B")
    assert proc.terminated and server._proc is None  # never left running untracked


def test_a_model_the_service_hasnt_discovered_is_refused_and_the_current_one_stays(service, monkeypatch):
    """2026-12-04: oMLX finds models only when it starts, so a model downloaded while the Homebrew
    service ran got a bare 404, after Aura had already unloaded the model that worked."""
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    monkeypatch.setattr(server, "served", lambda: {"gemma-4-12B-it-4bit"})
    calls.clear()
    with pytest.raises(OmlxServerError, match="hasn't seen Devstral.*brew services restart omlx"):
        server.ensure("Devstral-Small-2-24B-Instruct-2512-4bit")
    assert calls == []  # nothing unloaded, nothing asked to load
    assert server.loaded("gemma-4-12B-it-4bit")


def test_an_external_service_clears_untracked_models_before_a_switch(service, monkeypatch):
    server, calls, _, _ = service
    server.model = None  # Aura was restarted while Homebrew kept the service alive.
    monkeypatch.setattr(server, "models", lambda: ["old-model", "new-model"])
    monkeypatch.setattr(server, "served", lambda: {"old-model", "new-model"})
    server.ensure("new-model")
    assert calls == [f"{server.root}/v1/models/old-model/unload", f"{server.root}/v1/models/new-model/load"]


def test_a_download_into_a_running_service_says_to_restart_it(service, monkeypatch, tmp_path):
    server, _, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")  # the Homebrew service is running, with a model loaded
    fetched = []
    commands = []
    monkeypatch.setattr("huggingface_hub.snapshot_download",
                        lambda repo_id, local_dir: fetched.append(repo_id) or Path(local_dir).mkdir(parents=True))
    monkeypatch.setattr("aura.omlx_server.brew_path", lambda: "/opt/homebrew/bin/brew")
    monkeypatch.setattr("aura.omlx_server.subprocess.run",
                        lambda command, **kwargs: commands.append((command, kwargs))
                        or subprocess.CompletedProcess(command, 0, "restarted", ""))
    note = server.download("mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit")
    assert fetched and "brew services restart omlx" in note
    assert commands[0][0] == ("/opt/homebrew/bin/brew", "services", "restart", "omlx")
    assert commands[0][1]["cwd"] == str(server.settings.project_dir)
    assert server.model is None  # the restart invalidated Aura's cached external-service state



def _downloaded(tmp_path, monkeypatch, server, config):
    """A fake snapshot_download that writes the repository's config.json, and nothing else."""
    def fetch(repo_id, local_dir):
        Path(local_dir).mkdir(parents=True)
        if config is not None:
            (Path(local_dir) / "config.json").write_text(json.dumps(config))
    monkeypatch.setattr("huggingface_hub.snapshot_download", fetch)
    monkeypatch.setattr(server, "restart_brew_service", lambda: "")


@pytest.mark.parametrize("config, expected", [
    ({"model_type": "mistral3"}, True),  # a chat or code model: 8-bit KV cache by default
    ({"model_type": "glm5_next"}, False),  # oMLX can't compress its composite cache
    ({"model_type": "qwen3_tts"}, False),  # speech, audio and embedding models keep no chat KV cache
    ({"model_type": "bert"}, False),
    (None, False),  # no config.json: nothing is assumed
])
def test_a_downloaded_chat_model_gets_an_8_bit_kv_cache(service, monkeypatch, tmp_path, config, expected):
    """2026-12-04, the user: turn 8-bit KV cache on for each oMLX model downloaded that it applies
    to. Only the setting is written: nothing is loaded or run."""
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    calls.clear()
    _downloaded(tmp_path, monkeypatch, server, config)
    server.download("org/New-Model-4bit")
    settings_file = server.models_dir.parent / "model_settings.json"
    entry = json.loads(settings_file.read_text())["models"].get("New-Model-4bit", {}) if settings_file.exists() else {}
    if expected:
        assert entry == {"turboquant_kv_enabled": True, "turboquant_kv_scheme": "affine8", "turboquant_kv_bits": 8.0}
    else:
        assert "turboquant_kv_enabled" not in entry
    assert calls == []  # nothing loaded


@pytest.mark.parametrize("model, config, context", [
    ("Mellum2.1-12B-A2.5B-Thinking-6bit", {"model_type": "mellum"}, 131072),
    ("Qwen2.5-Coder-14B-Instruct-4bit", {"model_type": "qwen2"}, 65536),
])
def test_quantized_code_models_get_their_context_sweet_spot(service, monkeypatch, tmp_path, model, config, context):
    server, _, _, _ = service
    _downloaded(tmp_path, monkeypatch, server, config)
    server.download(f"org/{model}")
    settings_file = server.models_dir.parent / "model_settings.json"
    entry = json.loads(settings_file.read_text())["models"][model]
    assert entry["turboquant_kv_enabled"] is True
    assert entry["turboquant_kv_bits"] == 8.0
    assert entry["max_context_window"] == context


def test_the_users_own_settings_are_kept(service, monkeypatch, tmp_path):
    server, _, _, _ = service
    settings_file = server.models_dir.parent / "model_settings.json"
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(json.dumps({"version": 3, "models": {
        "Old-Model": {"temperature": 0.7},
        "New-Model-4bit": {"turboquant_kv_enabled": False, "top_k": 20}}}))
    _downloaded(tmp_path, monkeypatch, server, {"model_type": "llama"})
    server.download("org/New-Model-4bit")
    data = json.loads(settings_file.read_text())
    assert data["version"] == 3 and data["models"]["Old-Model"] == {"temperature": 0.7}
    assert data["models"]["New-Model-4bit"] == {"turboquant_kv_enabled": False, "top_k": 20}  # the user chose


def _partial(models_dir, name="gpt-oss-20b-MXFP4-Q4"):
    """What an interrupted download leaves: the small files and an index naming shards not there yet."""
    folder = models_dir / name
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"model_type": "gpt_oss"}))
    shards = [f"model-0000{i}-of-00003.safetensors" for i in (1, 2, 3)]
    (folder / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {f"w{i}": s for i, s in enumerate(shards)}}))
    (folder / shards[0]).write_bytes(b"x")
    return folder, shards


def test_an_interrupted_download_resumes_instead_of_saying_installed(service, monkeypatch):
    """2026-12-04: Aura quit a minute into gpt-oss-20b. Downloading it again said "already installed"."""
    server, _, _, _ = service
    folder, shards = _partial(server.models_dir)
    assert server.unfinished(folder.name)
    resumed = []
    def fetch(repo_id, local_dir):
        resumed.append(repo_id)
        for shard in shards:
            (Path(local_dir) / shard).write_bytes(b"x")
    monkeypatch.setattr("huggingface_hub.snapshot_download", fetch)
    monkeypatch.setattr(server, "restart_brew_service", lambda: "")
    server.download("lmstudio-community/gpt-oss-20b-MXFP4-Q4")
    assert resumed and not server.unfinished(folder.name)
    with pytest.raises(OmlxServerError, match="already installed"):  # a finished model still is
        server.download("lmstudio-community/gpt-oss-20b-MXFP4-Q4")


def test_choosing_an_unfinished_download_says_so_not_restart(service, monkeypatch):
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    _partial(server.models_dir)
    monkeypatch.setattr(server, "served", lambda: {"gemma-4-12B-it-4bit"})
    calls.clear()
    with pytest.raises(OmlxServerError, match="download of gpt-oss-20b-MXFP4-Q4 didn't finish") as refused:
        server.ensure("gpt-oss-20b-MXFP4-Q4")
    assert "restart" not in str(refused.value).lower() and calls == []


def test_a_model_without_an_index_is_finished_once_it_has_weights(service):
    server, _, _, _ = service
    folder = server.models_dir / "small"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")
    assert server.unfinished("small")  # no weights at all
    (folder / "model.safetensors").write_bytes(b"x")
    assert not server.unfinished("small")
    (folder / ".cache/huggingface/download").mkdir(parents=True)
    (folder / ".cache/huggingface/download/abc.incomplete").write_bytes(b"")
    assert server.unfinished("small")  # a file still being fetched
    assert not server.unfinished("not-installed")


def test_a_download_with_no_service_running_restarts_nothing(tmp_path, monkeypatch, settings):
    """Aura's own daemon finds the model when it starts: `brew services restart` there would start
    a second oMLX."""
    from aura.omlx_server import OmlxServer

    server = OmlxServer(settings)
    monkeypatch.setattr(server, "ensure", lambda *a, **k: None)
    monkeypatch.setattr(server, "stop", lambda *a, **k: None)
    monkeypatch.setattr("huggingface_hub.snapshot_download",
                        lambda repo_id, local_dir: Path(local_dir).mkdir(parents=True))
    monkeypatch.setattr(server, "restart_brew_service", lambda: pytest.fail("restarted a service that wasn't running"))
    assert server.download("mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit") is None


def test_a_switch_on_a_service_asks_each_other_model_to_unload_once(service, monkeypatch):
    server, calls, _, _ = service
    server.ensure("gemma-4-12B-it-4bit")
    calls.clear()
    monkeypatch.setattr(server, "served", lambda: {"gemma-4-12B-it-4bit", "new-model"})
    server.ensure("new-model")
    assert calls == [f"{server.root}/v1/models/gemma-4-12B-it-4bit/unload", f"{server.root}/v1/models/new-model/load"]
