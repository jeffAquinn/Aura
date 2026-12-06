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
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: None)
    assert shown() == {"value": 32768, "source": "profile"}
    ModelSettingsStore(settings).put(QWEN, {"context_budget": 16384})
    assert shown() == {"value": 16384, "source": "saved"}  # the user's own number, under the window
    monkeypatch.setattr(brain_module, "ollama_window", lambda _s, model: 8192)
    assert shown() == {"value": 8192, "source": "runtime"}  # the allocation is smaller than the saved budget
