"""The models' disk caches (2026-12-04): oMLX's prompt cache reached 103 GB because oMLX's default
limit is 100 GB. The chat header shows their total and lets the user clear any of them. Clearing
removes cached files only, never a model, and only the user can do it."""

import os

from conftest import make_aura
from fastapi.testclient import TestClient

from aura import disk_caches
from aura.server import create_app

TOKEN = "t0ken-" + "d" * 40
USER = {"Authorization": f"Bearer {TOKEN}"}


def fill(settings):
    """A prompt cache in oMLX's layout, and Hugging Face with a model and its download cache."""
    for name, size in (("0/aa.safetensors", 3000), ("f/bb.safetensors", 2000), ("_boundary_snapshots/x", 500)):
        path = settings.omlx_cache_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"k" * size)
    model = settings.huggingface_dir / "hub/models--org--m/blobs/weights"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"w" * 4000)
    chunk = settings.huggingface_dir / "xet/chunk-cache/c1"
    chunk.parent.mkdir(parents=True)
    chunk.write_bytes(b"c" * 700)


def test_each_cache_is_measured_and_a_missing_one_is_left_out(settings):
    fill(settings)
    found = {c["id"]: c for c in disk_caches.measure(settings)}
    assert found["omlx"]["bytes"] == 5500 and found["omlx"]["files"] == 3
    assert found["huggingface"]["bytes"] == 700  # the download cache only: the model in hub/ isn't a cache
    assert found["omlx"]["limit"] == settings.omlx_cache_max_size
    os.rename(settings.huggingface_dir, settings.huggingface_dir.with_name("gone"))
    assert [c["id"] for c in disk_caches.measure(settings)] == ["omlx"]


def test_clearing_removes_cached_files_and_keeps_folders_models_and_links(settings, tmp_path):
    fill(settings)
    outside = tmp_path / "outside.txt"
    outside.write_text("not a cache")
    (settings.omlx_cache_dir / "0/link").symlink_to(outside)
    freed = disk_caches.clear(settings, ["omlx", "huggingface", "nonsense"])
    assert freed == {"omlx": 5500, "huggingface": 700}
    assert (settings.omlx_cache_dir / "0").is_dir() and (settings.omlx_cache_dir / "f").is_dir()  # oMLX's layout stays
    assert not any(p.is_file() and not p.is_symlink() for p in settings.omlx_cache_dir.rglob("*"))
    assert outside.read_text() == "not a cache"  # a link is removed, never followed
    assert (settings.huggingface_dir / "hub/models--org--m/blobs/weights").stat().st_size == 4000


def test_only_the_user_clears_a_cache_and_it_is_recorded(settings):
    fill(settings)
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    listed = client.get("/v1/disk-caches", headers=USER).json()
    assert listed["total"] == 6200 and [c["id"] for c in listed["caches"]] == ["omlx", "huggingface"]
    neo = {**USER, "X-Aura-Actor": "neo"}
    assert client.post("/v1/disk-caches/clear", json={"ids": ["omlx"]}, headers=neo).status_code == 403
    reply = client.post("/v1/disk-caches/clear", json={"ids": ["omlx"]}, headers=USER)
    assert reply.status_code == 200 and reply.json()["freed"] == 5500 and reply.json()["total"] == 700
    [entry] = [e for e in aura.toolbox.audit.entries() if e["event"] == "disk_cache_cleared"]
    assert (entry["cache"], entry["bytes"], entry["actor"]) == ("omlx", 5500, "user")


def test_aura_starts_omlx_with_a_cache_limit(monkeypatch, settings):
    """oMLX's own default is 100 GB; Aura's daemon is started with the user's limit (20 GB)."""
    import pytest
    from test_omlx_server import _Probe

    from aura.omlx_server import OmlxServer, OmlxServerError

    class Process:
        pid = 7
        def poll(self): return 1  # stops at once: the command line is all this test needs
        def terminate(self): pass
        def wait(self, timeout=None): return 0
        def kill(self): pass

    class Free(_Probe):
        def connect_ex(self, _address): return 1

    launched = []
    server = OmlxServer(settings)
    monkeypatch.setattr(server, "installed", lambda: True)
    monkeypatch.setattr(server, "_healthy", lambda: False)
    monkeypatch.setattr("aura.omlx_server.socket.socket", lambda *a, **k: Free())
    monkeypatch.setattr("aura.omlx_server.subprocess.Popen", lambda args, **k: launched.append(args) or Process())
    with pytest.raises(OmlxServerError):
        server.ensure("gemma-4-12B-it-4bit")
    [args] = launched
    assert args[args.index("--paged-ssd-cache-max-size") + 1] == "20GB"
