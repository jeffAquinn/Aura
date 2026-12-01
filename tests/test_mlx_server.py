from __future__ import annotations

import httpx

from aura.mlx_server import MlxServer


def test_mlx_health_uses_readiness_endpoint(settings, monkeypatch):
    calls: list[str] = []

    def get(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={"status": "ok"}, request=httpx.Request("GET", url))

    monkeypatch.setattr("aura.mlx_server.httpx.get", get)
    assert MlxServer(settings)._healthy()
    assert calls == ["http://127.0.0.1:8081/health"]


def test_mlx_health_falls_back_to_openai_models_endpoint(settings, monkeypatch):
    calls: list[str] = []

    def get(url, **kwargs):
        calls.append(url)
        status = 404 if url.endswith("/health") else 200
        return httpx.Response(status, json={}, request=httpx.Request("GET", url))

    monkeypatch.setattr("aura.mlx_server.httpx.get", get)
    assert MlxServer(settings)._healthy()
    assert calls == ["http://127.0.0.1:8081/health", "http://127.0.0.1:8081/v1/models"]
