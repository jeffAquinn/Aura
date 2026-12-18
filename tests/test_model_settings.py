"""Per-model settings (docs/model-settings.md §8): saved, validated, sent only to providers that take
them, recommended values as defaults, the reply limit, and the context check."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aura import brain as brain_module
from aura.brain import build_model
from aura.model_routing import ModelChoice
from aura.model_settings import ModelSettingsStore, request_options, validate

BONSAI = ModelChoice("llamacpp", "Ternary-Bonsai-2.5-27B-Q2_0")
BONSAI_OMLX = ModelChoice("omlx", "Ternary-Bonsai-2.5-27B")
QWEN = ModelChoice("ollama", "qwen3.5:9b")
QWEN_OMLX = ModelChoice("omlx", "Qwen3-Coder-30B-A3B-Instruct-3bit")
MELLUM_OMLX = ModelChoice("omlx", "Mellum2.1-12B-A2.5B-Thinking-6bit")
QWEN14_OMLX = ModelChoice("omlx", "Qwen2.5-Coder-14B-Instruct-4bit")
CLAUDE = ModelChoice("anthropic", "claude-sonnet-5-5")


def test_settings_are_saved_validated_and_kept_across_restarts(settings):
    store = ModelSettingsStore(settings)
    assert store.put(QWEN, {"temperature": 0.6, "top_p": "", "max_reply_tokens": 4096}) == {"temperature": 0.6, "max_reply_tokens": 4096}
    assert ModelSettingsStore(settings).get(QWEN) == {"temperature": 0.6, "max_reply_tokens": 4096}  # a new store: same file
    assert '"ollama:qwen3.5:9b"' in store.path.read_text()  # keyed provider:model
    assert list(store.all()) == ["ollama:qwen3.5:9b"]  # the model name keeps its own colon
    for bad, message in [({"temperature": 3}, "temperature must be between 0 and 2"),
                         ({"top_k": 20}, "top_k isn't a setting ollama models accept"),
                         ({"effort": "max"}, "effort must be one of"),
                         ({"max_reply_tokens": 100}, "max_reply_tokens must be between 1024 and 32768")]:
        with pytest.raises(ValueError, match=message):
            validate(QWEN, bad)
    with pytest.raises(ValueError, match="temperature isn't a setting anthropic"):
        validate(CLAUDE, {"temperature": 0.5})  # current Claude models reject it
    with pytest.raises(ValueError, match="context_budget isn't a setting anthropic"):
        validate(CLAUDE, {"context_budget": 32768})  # Aura's local window never applies to cloud


def test_recommended_values_are_the_default_until_settings_are_saved(settings):
    store = ModelSettingsStore(settings)
    assert store.get(BONSAI)["top_k"] == 20 and store.get(QWEN) == {}
    store.put(BONSAI, {"temperature": 0.2})
    assert store.get(BONSAI)["temperature"] == 0.2  # a saved value overrides its own field...
    assert store.get(BONSAI)["top_k"] == 20  # ...and the other recommended values still apply
    store.put(BONSAI, {})
    assert store.get(BONSAI)["temperature"] == 0.7  # cleared: recommended again


def test_omlx_uses_the_24gb_mac_profile_by_default(settings):
    from aura.model_settings import budget

    store = ModelSettingsStore(settings)
    assert settings.omlx_memory_guard == "aggressive"
    assert store.get(QWEN_OMLX) == {}
    assert settings.omlx_context_tokens == 32768
    assert settings.omlx_max_reply_tokens == 1024
    assert budget(settings, QWEN_OMLX, store.get(QWEN_OMLX)) == 32768
    assert request_options(settings, QWEN_OMLX, store.get(QWEN_OMLX), settings.omlx_context_tokens)["extra_body"] == {
        "max_tokens": 1024
    }
    assert budget(settings, BONSAI_OMLX, store.get(BONSAI_OMLX)) == budget(settings, BONSAI, store.get(BONSAI)) == 32768


def test_gemma_recommendations_are_visible_and_sent_for_omlx(settings):
    from aura.model_settings import in_effect, recommended

    gemma12 = ModelChoice("omlx", "gemma-4-12B-it-4bit")
    values = ModelSettingsStore(settings).get(gemma12)
    assert recommended(gemma12) == values == {
        "temperature": 1.0, "top_p": 0.95, "top_k": 64,
        # 64K: measured 2026-12-02 (docs/model-settings.md §6d); oMLX refused 128K for memory.
        "context_budget": 65536, "max_reply_tokens": 2048,
    }
    sent = request_options(settings, gemma12, values, 65536)
    assert sent["temperature"] == 1.0 and sent["top_p"] == 0.95
    assert sent["extra_body"] == {"max_tokens": 2048, "top_k": 64}
    shown = in_effect(settings, gemma12, ModelSettingsStore(settings))
    assert shown["top_k"] == {"value": 64, "source": "recommended"}
    assert shown["context_budget"] == {"value": 65536, "source": "recommended"}


def test_installed_gemma_and_bonsai_families_keep_the_benchmarked_defaults(settings):
    from aura.model_settings import recommended

    expected_gemma = {
        "temperature": 1.0, "top_p": 0.95, "top_k": 64,
        "context_budget": 32768, "max_reply_tokens": 2048,
    }
    assert recommended(ModelChoice("omlx", "gemma-4-26b-a4b-it-UD-MLX-4bit")) == expected_gemma
    assert recommended(ModelChoice("omlx", "mlx-community--gemma-4-26B-A4B-it-4bit")) == expected_gemma
    assert recommended(BONSAI_OMLX) == {
        "temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0,
        "presence_penalty": 0.0, "repeat_penalty": 1.0,
        "context_budget": 32768, "max_reply_tokens": 4096,
    }


def test_quantized_mellum_and_qwen14_use_their_8_bit_kv_sweet_spots(settings):
    from aura.model_settings import recommended

    assert recommended(MELLUM_OMLX) == {"context_budget": 131072, "max_reply_tokens": 8192}
    assert recommended(QWEN14_OMLX) == {"context_budget": 65536}


def test_saving_only_a_context_budget_keeps_the_recommended_sampling(settings):
    # Seen 2026-11-28 (docs/perf-baseline.md item 3): Bonsai with only context_budget saved was sent
    # no sampling values and ran on its file's thinking-mode defaults (temperature 1.0).
    store = ModelSettingsStore(settings)
    store.put(BONSAI, {"context_budget": 32768})

    sent = request_options(settings, BONSAI, store.get(BONSAI), 32768)

    assert sent["temperature"] == 0.7 and sent["top_p"] == 0.8
    assert sent["extra_body"]["top_k"] == 20 and sent["extra_body"]["min_p"] == 0.0


def test_every_setting_says_where_its_value_comes_from(settings):
    from aura.model_settings import in_effect

    store = ModelSettingsStore(settings)
    store.put(BONSAI, {"context_budget": 32768, "temperature": 0.5})
    shown = in_effect(settings, BONSAI, store, model_defaults={"repeat_penalty": 1.0, "presence_penalty": 0.0,
                                                               "temperature": 1.0})

    assert shown["temperature"] == {"value": 0.5, "source": "saved"}
    assert shown["top_k"] == {"value": 20, "source": "recommended"}
    assert shown["context_budget"] == {"value": 32768, "source": "saved"}
    assert shown["effort"] == {"value": "none", "source": "aura"}  # Aura's global default, sent
    assert shown["max_reply_tokens"] == {"value": 4096, "source": "recommended"}
    qwen = in_effect(settings, QWEN, store, model_defaults={"temperature": 1.0})
    assert qwen["temperature"] == {"value": 1.0, "source": "model"}  # not sent: the model's own default
    assert qwen["top_p"] == {"value": None, "source": "model"}  # not sent, and the server didn't say


def test_in_effect_reports_what_is_sent_even_for_odd_saved_values(settings):
    from aura.model_settings import in_effect

    store = ModelSettingsStore(settings)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text('{"llamacpp:Ternary-Bonsai-2.5-27B-Q2_0": {"top_k": 500, "temperature": 0.7, '
                          '"max_reply_tokens": 32768, "context_budget": 32768}, '
                          '"ollama:qwen3.5:9b": {"temperature": 5}}')

    bonsai = in_effect(settings, BONSAI, store)
    assert bonsai["top_k"] == {"value": 20, "source": "recommended"}  # the bad saved value isn't in effect
    assert bonsai["temperature"] == {"value": 0.7, "source": "saved"}  # saved, even if it equals the recommended
    assert bonsai["max_reply_tokens"] == {"value": 16384, "source": "saved"}  # what is sent: half the window
    assert in_effect(settings, QWEN, store)["temperature"] == {"value": None, "source": "model"}  # no crash


def test_server_defaults_keep_good_lines_and_are_cached(settings, monkeypatch):
    from aura import model_settings as ms

    asked = []

    class Reply:
        def json(self):
            return {"parameters": "temperature 0.6\ntop_p oops\nstop \"<eos>\"\nrepeat_penalty 1.3"}

    monkeypatch.setattr(ms.httpx, "post", lambda *a, **k: asked.append(1) or Reply())
    ms._DEFAULTS_SEEN.clear()

    assert ms.server_defaults(settings, QWEN) == {"temperature": 0.6}  # top_p unparsable; repeat_penalty not accepted
    ms.server_defaults(settings, QWEN)
    assert len(asked) == 1  # cached


def test_each_provider_is_sent_only_its_own_settings(settings):
    values = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "repeat_penalty": 1.1, "effort": "low"}
    llama = request_options(settings, BONSAI, values, 32768)
    assert llama["extra_body"] == {"max_tokens": 8192, "top_k": 20, "min_p": 0.0, "repeat_penalty": 1.1}
    omlx = request_options(settings, ModelChoice("omlx", "m"), values, 32_768)["extra_body"]
    assert omlx["repetition_penalty"] == 1.1 and "repeat_penalty" not in omlx  # oMLX ignores Aura's own name for it
    assert (llama["temperature"], llama["reasoning_effort"]) == (0.7, "low") and "max_tokens" not in llama
    ollama = request_options(settings, QWEN, {"temperature": 0.6}, 16384)
    assert ollama["extra_body"] == {"max_tokens": 8192} and ollama["reasoning_effort"] == settings.reasoning_effort
    claude = request_options(settings, CLAUDE, {"effort": "high", "max_reply_tokens": 20000}, 200000)
    assert claude == {"max_tokens": 20000, "output_config": {"effort": "high"}}
    assert request_options(settings, CLAUDE, {}, 200000) == {"max_tokens": 8192}  # nothing set: nothing sent


def test_cloud_context_is_provider_owned_and_does_not_use_a_local_budget(settings):
    from aura.model_settings import budget

    store = ModelSettingsStore(settings)
    assert budget(settings, CLAUDE, store.get(CLAUDE)) is None
    assert "context_budget" not in store.get(CLAUDE)
    assert request_options(settings, CLAUDE, {}, None) == {"max_tokens": 8192}


def test_omlx_requests_authoritative_stream_timings(settings):
    options = request_options(settings, ModelChoice("omlx", "Qwen3-Coder"), {}, 32768)
    assert options["stream_options"] == {"include_usage": True}


def test_a_local_reply_is_at_most_half_the_window(settings):
    assert request_options(settings, QWEN, {"max_reply_tokens": 16000}, 16384)["extra_body"]["max_tokens"] == 8192
    store = ModelSettingsStore(settings)
    store.put(QWEN, {"max_reply_tokens": 4096, "temperature": 0.5})
    model = build_model(settings, QWEN)
    assert (model.extra_body["max_tokens"], model.temperature) == (4096, 0.5)
    claude = build_model(settings, CLAUDE, api_key="sk-ant-api03-" + "a" * 40)
    assert claude.max_tokens == 8192 and not claude.output_config


def test_an_ollama_budget_beyond_its_window_is_capped_and_recorded_once(settings, monkeypatch):
    from conftest import make_aura

    ModelSettingsStore(settings).put(QWEN, {"context_budget": 32768})
    aura, _ = make_aura(settings)
    aura._injected_model = False  # the check is skipped for a test's stand-in model
    monkeypatch.setattr(brain_module, "ollama_quantization", lambda _s, model: "Q4_K_M")
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: 16384)
    assert aura._context_budget(QWEN) == 16384 and aura._context_budget(QWEN) == 16384
    capped = [e for e in aura.toolbox.audit.entries() if e["event"] == "context_budget_capped"]
    assert len(capped) == 1 and (capped[0]["budget"], capped[0]["window"]) == (32768, 16384)
    aura._windows.clear()
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: 65536)  # a bigger window: no cap
    assert aura._context_budget(QWEN) == 32768
    aura._windows.clear()
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: None)  # not loaded yet:
    assert aura._context_budget(QWEN) == 32768  # the window last seen (65,536), under the saved cap
    monkeypatch.setattr(brain_module, "ollama_quantization", lambda _s, model: "Q8_0")  # nothing seen for it:
    assert aura._context_budget(QWEN) == settings.context_tokens  # the configured window is assumed
    aura._injected_model = True


def test_llama_server_is_started_with_the_model_s_own_window(settings):
    from aura.llama_server import LlamaServer

    server = LlamaServer(settings)
    assert server.window(BONSAI.model) == settings.llamacpp_context_tokens
    ModelSettingsStore(settings).put(BONSAI, {"context_budget": 24576})
    assert server.window(BONSAI.model) == 24576


def test_the_settings_endpoints(settings):
    from conftest import make_aura
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    view = client.get("/v1/models/settings", params={"provider": "llamacpp", "model": BONSAI.model}, headers=AUTH).json()
    assert view["saved"] == {} and view["effective"]["top_k"] == 20 and view["recommended"]["top_p"] == 0.8
    assert view["in_effect"]["top_k"] == {"value": 20, "source": "recommended"}
    assert "top_k" in view["accepted"] and view["ranges"]["temperature"] == [0, 2]
    saved = client.put("/v1/models/settings", json={"provider": "ollama", "model": "qwen3.5:9b",
                                                   "settings": {"temperature": 0.4}}, headers=AUTH)
    assert saved.status_code == 200 and saved.json()["saved"] == {"temperature": 0.4}
    bad = client.put("/v1/models/settings", json={"provider": "anthropic", "model": CLAUDE.model,
                                                 "settings": {"top_k": 5}}, headers=AUTH)
    assert bad.status_code == 422 and "top_k isn't a setting anthropic" in bad.json()["error"]


def test_whole_numbers_and_hand_edited_values(settings):
    with pytest.raises(ValueError, match="top_k must be a whole number"):
        validate(BONSAI, {"top_k": 20.7})
    assert validate(BONSAI, {"top_k": 20.0, "context_budget": "8192"}) == {"top_k": 20, "context_budget": 8192}
    store = ModelSettingsStore(settings)
    store.put(BONSAI, {"temperature": 0.7})
    store.path.write_text('{"llamacpp:Ternary-Bonsai-2.5-27B-Q2_0": {"temperature": 0.7, "top_k": 500}}')
    assert store.get(BONSAI)["top_k"] == 20  # only the bad value is dropped: the recommended one applies


def test_ollama_names_match_with_or_without_latest(settings, monkeypatch):
    from aura import model_settings as ms

    monkeypatch.setattr(ms, "ollama_loaded", lambda _s: [{"name": "llama3:latest", "context_length": 8192}])
    assert ms.ollama_window(settings, "llama3") == 8192 and ms.ollama_window(settings, "llama3:8b") is None


def test_saving_the_model_in_use_during_a_turn_changes_nothing(settings):
    from conftest import make_aura
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura, _ = make_aura(settings)
    app = create_app(aura, TOKEN, NoopKeeper())
    client = TestClient(app, base_url="http://127.0.0.1")
    active = aura.active_model
    app.state.turn.acquire()  # a turn is running
    try:
        busy = client.put("/v1/models/settings", json={"provider": active.provider, "model": active.model,
                                                      "settings": {"temperature": 0.3}}, headers=AUTH)
    finally:
        app.state.turn.release()
    assert busy.status_code == 409 and ModelSettingsStore(settings).stored(active) is None


def test_an_ollama_model_is_reloaded_with_a_window_unloading_it_first(settings, monkeypatch):
    # Ollama 0.40 (MLX runner) ignores num_ctx on a model already loaded (2026-11-28, live): the
    # window applies only when the model loads, so the reload unloads it first.
    from aura import model_settings as ms

    sent = []

    class Reply:
        status_code = 200

        def json(self):
            return {"models": [{"name": "qwen3.5:9b", "context_length": 32768}]}

    monkeypatch.setattr(ms.httpx, "post", lambda url, json, timeout: sent.append(json) or Reply())
    monkeypatch.setattr(ms.httpx, "get", lambda url, timeout: Reply())

    assert ms.reload_ollama(settings, "qwen3.5:9b", 32768) == 32768  # the window Ollama reports
    assert sent[0] == {"model": "qwen3.5:9b", "keep_alive": 0}  # unloaded first
    assert sent[1]["options"] == {"num_ctx": 32768} and sent[1]["prompt"] == ""


@pytest.mark.live
def test_live_an_ollama_reload_keeps_its_window_for_openai_requests(settings):
    """Live (uses the user's Ollama; unloads and reloads a model): the window set at load time holds
    for a request on the OpenAI endpoint, which is how Aura's turns reach Ollama. Restores the window."""
    import httpx

    from aura import model_settings as ms

    loaded = [m.get("name") for m in ms.ollama_loaded(settings) or []]
    installed = ms.httpx.get(f"{ms.local_root(settings.base_url)}/api/tags", timeout=5).text
    # The model already in memory, so a second one never loads beside it (one local model at a time).
    model = loaded[0] if loaded else next((m for m in ("qwen3.5:9b", "gemma4:12b") if m in installed), None)
    if model is None:
        pytest.skip("no Ollama model installed")
    before = ms.ollama_window(settings, model) or 16384
    try:
        assert ms.reload_ollama(settings, model, 32768) == 32768
        httpx.post(f"{ms.local_root(settings.base_url)}/v1/chat/completions", timeout=300,
                   json={"model": model, "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 5})
        assert ms.ollama_window(settings, model) == 32768
    finally:
        ms.reload_ollama(settings, model, before)


def test_the_unload_endpoint_frees_memory_and_changes_nothing_else(settings, monkeypatch):
    from conftest import make_aura
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura import server as server_module
    from aura.server import create_app

    aura, _ = make_aura(settings)
    unloaded, stopped = [], []

    class Keeper:
        def __init__(self, url, model, keep_alive):
            self.model, self.keep_alive = model, keep_alive

        def warm(self):
            unloaded.append((self.model, self.keep_alive))
            return True

    monkeypatch.setattr(server_module, "loaded_ollama_models", lambda s: ["gemma4:26b"])
    monkeypatch.setattr(server_module, "ModelKeeper", Keeper)

    class Llama:
        model = "Ternary-Bonsai-2.5-27B-Q2_0"

        def stop(self, reason):
            stopped.append(reason)

    aura.toolbox.local_server = Llama()
    app = create_app(aura, TOKEN, NoopKeeper())
    client = TestClient(app, base_url="http://127.0.0.1")
    from aura.model_routing import ModelRouting

    roles_before = ModelRouting(aura.settings).public()

    answer = client.post("/v1/models/unload", json={}, headers=AUTH)
    assert answer.status_code == 200
    assert answer.json()["unloaded"] == ["gemma4:26b", "Ternary-Bonsai-2.5-27B-Q2_0"]
    assert unloaded == [("gemma4:26b", 0)] and stopped == ["the user freed memory"]
    assert ModelRouting(aura.settings).public() == roles_before  # roles untouched: only memory is freed

    app.state.turn.acquire()  # a turn is running: unloading now would break it
    try:
        busy = client.post("/v1/models/unload", json={}, headers=AUTH)
    finally:
        app.state.turn.release()
    assert busy.status_code == 409 and "finishes" in busy.json()["error"]


def test_mlx_lm_gets_the_familys_sampling_values_instead_of_its_greedy_server_default(settings):
    # mlx_lm.server samples greedily when a request sends nothing (--temp 0.0, --top-p 1.0, top-k off),
    # and it reads top_k and min_p from the request body. Context and reply sizes were measured only
    # on oMLX and llama.cpp, so MLX-LM keeps Aura's own values for those.
    from aura.model_settings import in_effect, recommended

    gemma = ModelChoice("mlx", "mlx-community/gemma-4-12B-it-4bit")
    assert recommended(gemma) == {"temperature": 1.0, "top_p": 0.95, "top_k": 64}
    sent = request_options(settings, gemma, ModelSettingsStore(settings).get(gemma), 16384)
    assert sent["temperature"] == 1.0 and sent["top_p"] == 0.95 and sent["extra_body"]["top_k"] == 64
    assert in_effect(settings, gemma, ModelSettingsStore(settings))["top_k"] == {"value": 64, "source": "recommended"}
    # MLX-LM calls it repetition_penalty: Aura's repeat_penalty isn't sent there.
    assert recommended(ModelChoice("mlx", "prism-ml/Ternary-Bonsai-2.5-27B-mlx-2bit")) == {
        "temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0}
