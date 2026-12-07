"""Automatic context budgets (context-budgeting-design.md, C1): the window comes from the runtime, a
remembered profile or a conservative fallback, and an explicit setting is a cap."""

import dataclasses
from pathlib import Path

from conftest import make_aura

import aura.brain as brain_module
from aura.config import Settings
from aura.context_capacity import FALLBACK_TOKENS, ContextProfiles, device, resolve
from aura.model_routing import ModelChoice
from aura.model_settings import ModelSettingsStore, budget

QWEN = ModelChoice("ollama", "qwen3.5:9b")
ROOT = Path(__file__).resolve().parents[1]


def auto(settings):
    return dataclasses.replace(settings, context_tokens=None)


def live(settings, monkeypatch, window, quantization="Q4_K_M"):
    """An Aura whose Ollama reports `window` for the loaded model (None: not loaded)."""
    aura, _ = make_aura(settings)
    aura._injected_model = False  # the probe is skipped for a test's stand-in model
    aura._windows.clear()
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: window)
    monkeypatch.setattr(brain_module, "ollama_quantization", lambda _s, model: quantization)
    return aura


def test_the_window_is_the_runtimes_then_the_remembered_one_then_the_fallback():
    assert resolve(cap=None, reported=32768, remembered=16384) == (32768, "runtime")
    assert resolve(cap=None, reported=None, remembered=16384) == (16384, "profile")
    assert resolve(cap=None, reported=None, remembered=None) == (FALLBACK_TOKENS, "fallback")
    assert FALLBACK_TOKENS == 8192


def test_an_explicit_number_is_a_cap_and_stands_in_for_an_unknown_window():
    assert resolve(cap=16384, reported=32768, remembered=None) == (16384, "cap")
    assert resolve(cap=32768, reported=4096, remembered=None) == (4096, "runtime")  # never above the allocation
    assert resolve(cap=16384, reported=None, remembered=65536) == (16384, "cap")
    # Nothing known: a number the user wrote down is what they said the server allocates.
    assert resolve(cap=16384, reported=None, remembered=None) == (16384, "cap")


def test_the_default_is_auto_and_a_legacy_number_still_parses(monkeypatch):
    assert Settings().context_tokens is None
    for raw, expected in (("", None), ("auto", None), (" AUTO ", None), ("16384", 16384)):
        monkeypatch.setenv("AURA_CONTEXT_TOKENS", raw)
        assert Settings.from_env().context_tokens == expected


def test_the_example_config_sets_no_fixed_window():
    lines = (ROOT / ".env.example").read_text().splitlines()
    assert not any(line.startswith("AURA_CONTEXT_TOKENS=") and line.split("=", 1)[1].strip().isdigit() for line in lines)
    assert any("AURA_CONTEXT_TOKENS" in line and "auto" in line for line in lines)


def test_a_clean_install_follows_a_small_and_a_large_runtime_window(settings, monkeypatch):
    for window in (4096, 131072):
        aura = live(auto(settings), monkeypatch, window)
        assert aura._context_budget(QWEN) == window
        assert aura.context_source == "runtime"


def test_a_window_seen_once_is_remembered_for_the_same_model_quantization_and_device(settings, monkeypatch):
    aura = live(auto(settings), monkeypatch, 32768)
    assert aura._context_budget(QWEN) == 32768
    # A later run, before Ollama has loaded the model: the remembered window, not the fallback.
    later = live(auto(settings), monkeypatch, None)
    assert later._context_budget(QWEN) == 32768 and later.context_source == "profile"
    # Another quantization of the same tag is another profile.
    other = live(auto(settings), monkeypatch, None, quantization="Q8_0")
    assert other._context_budget(QWEN) == FALLBACK_TOKENS and other.context_source == "fallback"
    stored = ContextProfiles(settings.data_dir).all()
    assert list(stored) == [f"ollama|qwen3.5:9b|Q4_K_M|{device()}"] and stored[next(iter(stored))]["window"] == 32768


def test_an_unknown_allocation_uses_the_fallback(settings, monkeypatch):
    aura = live(auto(settings), monkeypatch, None)
    assert aura._context_budget(QWEN) == FALLBACK_TOKENS and aura.context_source == "fallback"


def test_legacy_caps_still_apply(settings, monkeypatch):
    legacy = dataclasses.replace(settings, context_tokens=16384)
    assert live(legacy, monkeypatch, None)._context_budget(QWEN) == 16384  # nothing seen yet: the number stands in
    assert live(legacy, monkeypatch, 65536)._context_budget(QWEN) == 16384
    assert live(legacy, monkeypatch, 8192)._context_budget(QWEN) == 8192
    ModelSettingsStore(settings).put(QWEN, {"context_budget": 24576})  # a model's saved budget is a cap too
    assert live(auto(settings), monkeypatch, 65536)._context_budget(QWEN) == 24576


def test_a_model_switch_resolves_the_budget_again(settings, monkeypatch):
    aura = live(auto(settings), monkeypatch, None)
    windows = {"qwen3.5:9b": 32768, "gemma4:26b": 8192}
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: windows[model])
    assert aura._context_budget(QWEN) == 32768
    assert aura._context_budget(ModelChoice("ollama", "gemma4:26b")) == 8192


def test_a_setting_with_no_number_reads_as_the_fallback_where_nothing_probes(settings):
    assert budget(auto(settings), ModelChoice("mlx", "some-model"), {}) == FALLBACK_TOKENS
    assert budget(auto(settings), QWEN, {"context_budget": 20000}) == 20000
    assert budget(auto(settings), ModelChoice("anthropic", "claude-sonnet-5-5"), {}) is None


def test_an_unreadable_profile_file_means_no_profile(settings):
    profiles = ContextProfiles(settings.data_dir)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    profiles.path.write_text("{not json")
    assert profiles.all() == {} and profiles.window("ollama", "m", "q") is None
    profiles.remember("ollama", "m", "q", 4096)
    assert profiles.window("ollama", "m", "q") == 4096


def test_model_settings_show_the_budget_worked_out_and_where_it_came_from(settings, monkeypatch):
    from fastapi.testclient import TestClient
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura = live(auto(settings), monkeypatch, 32768)
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")

    def shown():
        aura._windows.clear()
        return client.get("/v1/models/settings", params={"provider": "ollama", "model": QWEN.model},
                          headers=AUTH).json()["in_effect"]["context_budget"]

    assert shown() == {"value": 32768, "source": "runtime"}
    aura._context_budget(QWEN)  # a turn remembers the window; showing it doesn't
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: None)
    assert shown() == {"value": 32768, "source": "profile"}
    ModelSettingsStore(settings).put(QWEN, {"context_budget": 16384})
    assert shown() == {"value": 16384, "source": "saved"}  # the user's own number, under the window
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: 8192)
    assert shown() == {"value": 8192, "source": "runtime"}  # the allocation is smaller than the saved budget


# ── oMLX (C8): the window and what fits in memory are worked out per model ──────────────────────

GiB = 1024 ** 3
QWEN14 = {"num_hidden_layers": 48, "num_key_value_heads": 8, "num_attention_heads": 40, "hidden_size": 5120}
GEMMA = {"model_type": "gemma4_unified", "text_config": {"num_hidden_layers": 48, "num_key_value_heads": 8, "head_dim": 256}}


def test_omlx_kv_memory_per_token_comes_from_the_models_own_shape():
    from aura.context_capacity import kv_bytes_per_token

    assert kv_bytes_per_token(QWEN14, None) == 2 * 48 * 8 * 128 * 2  # keys and values, fp16
    assert kv_bytes_per_token(QWEN14, 8.0) == 2 * 48 * 8 * 128  # an 8-bit KV cache halves it
    assert kv_bytes_per_token(GEMMA, None) == 2 * 48 * 8 * 256 * 2  # a nested text_config, with head_dim
    assert kv_bytes_per_token({"model_type": "whisper"}, None) is None  # no shape: no estimate


def test_omlx_tokens_that_fit_in_memory_leave_headroom():
    from aura.context_capacity import memory_tokens

    assert memory_tokens(ceiling=16 * GiB, used=8 * GiB, per_token=128 * 1024) == int(8 * GiB * 0.8) // (128 * 1024)
    assert memory_tokens(ceiling=8 * GiB, used=9 * GiB, per_token=128 * 1024) == 0


class FakeOmlx:
    def __init__(self, windows=None, fits=None, on_disk=None):
        self._windows, self._fits, self._on_disk = windows or {}, fits or {}, on_disk or {}

    def windows(self):
        return self._windows

    def disk_window(self, model):
        return self._on_disk.get(model)

    def memory_window(self, model):
        return self._fits.get(model)


def omlx_aura(settings, monkeypatch, omlx, **overrides):
    from types import SimpleNamespace

    aura, _ = make_aura(dataclasses.replace(settings, omlx_context_tokens=None, **overrides))
    aura._injected_model = False
    aura.toolbox.local_server = SimpleNamespace(omlx=omlx)
    return aura


def test_omlx_an_unknown_model_gets_the_smaller_of_its_own_maximum_and_what_memory_holds(settings, monkeypatch):
    model = ModelChoice("omlx", "gpt-oss-20b-MXFP4-Q8")
    aura = omlx_aura(settings, monkeypatch, FakeOmlx({model.model: 131072}, {model.model: 50_000}))
    assert aura._context_budget(model) == 50_000 and aura.context_source == "runtime"
    roomy = omlx_aura(settings, monkeypatch, FakeOmlx({model.model: 131072}, {model.model: 400_000}))
    assert roomy._context_budget(model) == 131072


def test_omlx_a_measured_value_is_a_cap_under_the_models_own_maximum(settings, monkeypatch):
    gemma = ModelChoice("omlx", "gemma-4-12B-it-4bit")  # measured on this Mac: 65,536
    aura = omlx_aura(settings, monkeypatch, FakeOmlx({gemma.model: 262144}, {gemma.model: 20_000}))
    assert aura._context_budget(gemma) == 65536  # the measurement beats the estimate
    coder = ModelChoice("omlx", "Qwen2.5-Coder-14B-Instruct-4bit")  # recommended 65,536; the model takes 32,768
    aura = omlx_aura(settings, monkeypatch, FakeOmlx({coder.model: 32768}, {coder.model: 90_000}))
    assert aura._context_budget(coder) == 32768 and aura.context_source == "runtime"


def test_omlx_before_the_daemon_is_up_the_models_own_folder_gives_its_maximum(settings, monkeypatch):
    # Code review (2026-12-06): memory alone once decided, and gave a 32k model a 100k budget.
    model = ModelChoice("omlx", "some-new-model")
    aura = omlx_aura(settings, monkeypatch, FakeOmlx({}, {model.model: 100_000}, {model.model: 32768}))
    assert aura._context_budget(model) == 32768
    assert ContextProfiles(aura.settings.data_dir).all() == {}  # not the daemon's word yet: not remembered
    up = omlx_aura(settings, monkeypatch, FakeOmlx({model.model: 32768}, {model.model: 100_000}))
    assert up._context_budget(model) == 32768
    later = omlx_aura(settings, monkeypatch, FakeOmlx())  # nothing can be read now
    assert later._context_budget(model) == 32768 and later.context_source == "profile"
    other = ModelChoice("omlx", "never-seen")
    assert later._context_budget(other) == FALLBACK_TOKENS and later.context_source == "fallback"


def test_omlx_a_fit_of_nothing_and_a_small_maximum_are_both_respected(settings, monkeypatch):
    from aura.context_capacity import MIN_WORKING_WINDOW

    model = ModelChoice("omlx", "tight-model")
    # The estimate says nothing fits: it isn't dropped as unknown, and isn't trusted below the working floor.
    tight = omlx_aura(settings, monkeypatch, FakeOmlx({model.model: 262144}, {model.model: 0}))
    assert tight._context_budget(model) == MIN_WORKING_WINDOW
    # A model (or a per-model oMLX limit) smaller than any floor is never exceeded.
    small = omlx_aura(settings, monkeypatch, FakeOmlx({model.model: 4096}, {model.model: 90_000}))
    assert small._context_budget(model) == 4096


def test_omlx_the_budget_is_worked_out_again_once_the_daemon_reports(settings, monkeypatch):
    model = ModelChoice("omlx", "some-new-model")
    omlx = FakeOmlx({}, {model.model: 100_000})
    aura = omlx_aura(settings, monkeypatch, omlx)
    aura.active_model = model
    aura._budget = aura._resolve_budget(model)
    assert aura._budget == 100_000 and not aura._budget_moved()
    omlx._windows[model.model] = 32768  # the daemon is up now
    aura._omlx_seen.clear()
    assert aura._budget_moved()
    aura._budget = aura._resolve_budget(model)
    omlx._fits[model.model] = 99_000  # a small drift in the memory ceiling: not worth a rebuild
    aura._omlx_seen.clear()
    assert aura._budget == 32768 and not aura._budget_moved()


def test_omlx_disk_window_is_the_trained_length_under_omlxs_own_limit(settings):
    import json

    from aura.omlx_server import OmlxServer

    server = OmlxServer(settings)
    folder = server.models_dir / "gemma-4-12B-it-4bit"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"text_config": {"max_position_embeddings": 262144}}))
    assert server.disk_window(folder.name) == 262144
    (server.models_dir.parent / "model_settings.json").write_text(
        json.dumps({"models": {folder.name: {"max_context_window": 65536}}}))
    assert server.disk_window(folder.name) == 65536 and server.disk_window("not-installed") is None


def test_omlx_a_configured_number_is_still_a_cap(settings, monkeypatch):
    model = ModelChoice("omlx", "gpt-oss-20b-MXFP4-Q8")
    aura = omlx_aura(settings, monkeypatch, FakeOmlx({model.model: 131072}, {model.model: 90_000}))
    aura.settings = dataclasses.replace(aura.settings, omlx_context_tokens=32768)
    assert aura._context_budget(model) == 32768 and aura.context_source == "cap"


def test_omlx_reports_each_models_own_maximum(settings, monkeypatch):
    import httpx

    from aura.omlx_server import OmlxServer

    server = OmlxServer(settings)
    payload = {"data": [{"id": "a", "max_model_len": 65536}, {"id": "b"}, {"id": "c", "max_model_len": "x"}]}
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, json=payload))
    assert server.windows() == {"a": 65536}
    monkeypatch.setattr(httpx, "get", lambda url, **kw: (_ for _ in ()).throw(httpx.ConnectError("down")))
    assert server.windows() == {}


def test_omlx_memory_window_reads_the_model_folder_and_this_macs_memory(settings, monkeypatch, tmp_path):
    import json

    from aura import omlx_server
    from aura.omlx_server import OmlxServer

    server = OmlxServer(settings)
    folder = server.models_dir / "Qwen2.5-Coder-14B-Instruct-4bit"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps(QWEN14))
    (folder / "model.safetensors").write_bytes(b"x" * 1024)
    settings_file = server.models_dir.parent / "model_settings.json"
    settings_file.write_text(json.dumps({"models": {folder.name: {"turboquant_kv_enabled": True, "turboquant_kv_bits": 8.0}}}))
    monkeypatch.setattr(server, "_memory_ceiling", lambda: None)  # oMLX isn't running
    monkeypatch.setattr(omlx_server, "physical_memory_gb", lambda: 24.0)
    per_token = 2 * 48 * 8 * 128  # 8-bit KV
    assert server.memory_window(folder.name) == int((20 * GiB - 1024) * 0.8) // per_token
    monkeypatch.setattr(server, "_memory_ceiling", lambda: 12 * GiB)  # oMLX's own ceiling, when it says
    assert server.memory_window(folder.name) == int((12 * GiB - 1024) * 0.8) // per_token
    assert server.memory_window("not-installed") is None


# ── llama.cpp (C8): Aura sets llama-server's window, so it works the window out from the GGUF ──

def write_gguf(path, arch="qwen35", **fields):
    """A GGUF header with the given metadata (and a string array before it, as a tokenizer has)."""
    import struct

    def text(value):
        raw = value.encode()
        return struct.pack("<Q", len(raw)) + raw

    items = [text("general.architecture") + struct.pack("<I", 8) + text(arch),
             text("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 3) + text("a") + text("b") + text("c")]
    items += [text(f"{arch}.{name}") + struct.pack("<II", 4, value) for name, value in fields.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, len(items)) + b"".join(items) + b"\0" * 4096)


SHAPE = {"context_length": 262144, "block_count": 64, "embedding_length": 5120,
         "attention.head_count": 24, "attention.head_count_kv": 4, "attention.key_length": 256}


def test_llamacpp_gguf_metadata_is_read_without_the_gguf_package(tmp_path):
    from aura.context_capacity import gguf_shape

    write_gguf(tmp_path / "m.gguf", **SHAPE)
    assert gguf_shape(tmp_path / "m.gguf") == {
        "context_length": 262144, "num_hidden_layers": 64, "hidden_size": 5120, "num_attention_heads": 24,
        "num_key_value_heads": 4, "head_dim": 256}
    (tmp_path / "bad.gguf").write_bytes(b"not a gguf file")
    assert gguf_shape(tmp_path / "bad.gguf") == {} and gguf_shape(tmp_path / "missing.gguf") == {}


def llama(settings, monkeypatch, installed_gb=24.0, **overrides):
    from aura import llama_server

    s = dataclasses.replace(settings, llamacpp_context_tokens=None, **overrides)
    monkeypatch.setattr(llama_server, "physical_memory_gb", lambda: installed_gb)
    return s, llama_server


def test_llamacpp_an_unknown_model_gets_what_its_shape_and_this_macs_memory_allow(settings, monkeypatch):
    s, llama_server = llama(settings, monkeypatch)
    write_gguf(s.llamacpp_models_dir / "new-model.gguf", **SHAPE)
    per_token = 2 * 64 * 4 * 256  # Aura starts llama-server with a q8_0 KV cache: one byte a value
    size = (s.llamacpp_models_dir / "new-model.gguf").stat().st_size
    assert llama_server.llama_window(s, "new-model") == int((20 * GiB - size) * 0.8) // per_token
    small = dict(SHAPE, context_length=8192)
    write_gguf(s.llamacpp_models_dir / "short.gguf", **small)
    assert llama_server.llama_window(s, "short") == 8192  # never past the model's trained length
    # The server is started with the same window Aura budgets for.
    argv = llama_server.LlamaServer(s).argv(s.llamacpp_models_dir / "short.gguf", "short")
    assert argv[argv.index("-c") + 1] == "8192"


def test_llamacpp_a_measured_or_configured_number_is_used_as_it_is(settings, monkeypatch):
    s, llama_server = llama(settings, monkeypatch)
    write_gguf(s.llamacpp_models_dir / "Ternary-Bonsai-2.5-27B-Q2_0.gguf", **SHAPE)
    assert llama_server.llama_window(s, "Ternary-Bonsai-2.5-27B-Q2_0") == 32768  # Bonsai's measured value
    write_gguf(s.llamacpp_models_dir / "other.gguf", **SHAPE)
    capped = dataclasses.replace(s, llamacpp_context_tokens=16384)
    assert llama_server.llama_window(capped, "other") == 16384


def test_llamacpp_an_unreadable_model_still_gets_a_window_from_memory(settings, monkeypatch):
    s, llama_server = llama(settings, monkeypatch)
    path = s.llamacpp_models_dir / "odd.gguf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 2048)
    assert llama_server.llama_window(s, "odd") == int((20 * GiB - 2048) * 0.8) // (128 * 1024)


def test_llamacpp_a_split_model_counts_every_part_and_a_tight_fit_keeps_a_working_window(settings, monkeypatch):
    # Code review (2026-12-06): only the first part was counted, and a tight fit gave `-c 1`.
    from aura.context_capacity import MIN_WORKING_WINDOW

    s, llama_server = llama(settings, monkeypatch, installed_gb=4.0 + 4096 / GiB * 3)  # room for three small parts only
    first = s.llamacpp_models_dir / "big-00001-of-00003.gguf"
    write_gguf(first, **SHAPE)
    for part in ("00002", "00003"):
        (s.llamacpp_models_dir / f"big-{part}-of-00003.gguf").write_bytes(b"\0" * first.stat().st_size)
    assert llama_server.gguf_bytes(first) == 3 * first.stat().st_size
    assert llama_server.llama_window(s, "big") == MIN_WORKING_WINDOW  # nothing fits by the estimate: the floor, not 1


def test_llamacpp_the_brain_budgets_for_the_window_the_server_gets(settings, monkeypatch):
    s, _ = llama(settings, monkeypatch)
    write_gguf(s.llamacpp_models_dir / "short.gguf", **dict(SHAPE, context_length=8192))
    aura, _ = make_aura(s)
    aura._injected_model = False
    assert aura._context_budget(ModelChoice("llamacpp", "short")) == 8192 and aura.context_source == "runtime"


def test_showing_a_models_budget_records_and_remembers_nothing(settings, monkeypatch):
    # Code review (2026-12-06): the settings view passed the source through a shared attribute and
    # wrote the "once per change" cap entry on every view.
    ModelSettingsStore(settings).put(QWEN, {"context_budget": 32768})
    aura = live(auto(settings), monkeypatch, 16384)
    aura.context_source = "untouched"
    assert aura.context_capacity(QWEN) == (16384, "runtime")
    assert aura.context_source == "untouched" and aura._capped is None
    assert not [e for e in aura.toolbox.audit.entries() if e["event"] == "context_budget_capped"]
    assert ContextProfiles(aura.settings.data_dir).all() == {}


def test_model_settings_show_the_reply_length_that_is_sent(settings, monkeypatch):
    from fastapi.testclient import TestClient
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura = live(dataclasses.replace(auto(settings), max_reply_tokens=None), monkeypatch, 32768)
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    shown = client.get("/v1/models/settings", params={"provider": "ollama", "model": QWEN.model}, headers=AUTH).json()
    assert shown["in_effect"]["max_reply_tokens"]["value"] == 8192  # a quarter of the window worked out, not of the fallback


def test_model_advice_takes_each_llamacpp_models_own_window():
    from aura.model_advice import options

    found = options(QWEN, 16384, {}, [], {}, {"a": 7 * GiB, "b": 19 * GiB}, {"a": 131072, "b": 16384}, {}, [])
    windows = {o.choice.model: o.window for o in found if o.choice.provider == "llamacpp"}
    assert windows == {"a": 131072, "b": 16384}


def test_a_configured_number_caps_a_recommended_budget_but_not_one_the_user_saved(settings):
    # Live run, 2026-12-06: AURA_OMLX_CONTEXT_TOKENS=16384 was ignored for a model Aura recommends 131,072 for.
    from aura.model_settings import explicit_budget

    mellum = ModelChoice("omlx", "Mellum2.1-12B-A2.5B-Thinking-6bit")
    store = ModelSettingsStore(settings)
    capped = dataclasses.replace(settings, omlx_context_tokens=16384)
    assert explicit_budget(capped, mellum, store.get(mellum)) == 16384
    assert explicit_budget(dataclasses.replace(settings, omlx_context_tokens=None), mellum, store.get(mellum)) == 131072
    assert explicit_budget(dataclasses.replace(settings, omlx_context_tokens=262144), mellum, store.get(mellum)) == 131072
    store.put(mellum, {"context_budget": 65536})  # the user's own number for this model stands
    assert explicit_budget(capped, mellum, store.get(mellum)) == 65536
