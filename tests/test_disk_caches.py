"""The models' disk caches (2026-12-04): oMLX's prompt cache reached 103 GB because oMLX's default
limit is 100 GB. The chat header shows their total and lets the user clear any of them. Clearing
removes cached files only, never a model, and only the user can do it."""

import os

import pytest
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


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    """The model caches' tests run as if Docker weren't installed; the Docker tests below set their own."""
    if hasattr(disk_caches, "_docker"):
        monkeypatch.setattr(disk_caches, "_docker", lambda: None)
        disk_caches._docker_seen.clear()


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


# ── Docker's build cache (the user, 2026-12-12): shown and cleared from the same menu ──────────

DF = ('{"Active":"0","Reclaimable":"1.827GB (76%)","Size":"2.38GB","TotalCount":"5","Type":"Images"}\n'
      '{"Active":"0","Reclaimable":"0B","Size":"0B","TotalCount":"0","Type":"Containers"}\n'
      '{"Active":"1","Reclaimable":"512.5MB","Size":"2.381GB","TotalCount":"19","Type":"Build Cache"}\n')


def docker(monkeypatch, df=DF, prune="Total:\t512.5MB\n", fail=None):
    """Docker answering `system df` and `builder prune` (never the real one: tests don't touch this Mac's Docker)."""
    import subprocess

    calls = []

    def run(args, **kw):
        calls.append(args[1:])
        if fail is not None:
            raise fail
        if args[1:3] == ["system", "df"]:
            return subprocess.CompletedProcess(args, 0, df, "")
        if args[1:3] == ["builder", "prune"]:
            return subprocess.CompletedProcess(args, 0, prune, "")
        if args[1:3] == ["context", "show"]:
            return subprocess.CompletedProcess(args, 0, "desktop-linux\n", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(disk_caches, "_docker", lambda: "docker")
    monkeypatch.setattr(disk_caches.subprocess, "run", run)
    disk_caches._docker_seen.clear()
    return calls


def test_docker_build_cache_shows_its_whole_size_and_what_clearing_frees(settings, monkeypatch):
    docker(monkeypatch)
    [cache] = [c for c in disk_caches.measure(settings) if c["id"] == "docker"]
    assert cache["bytes"] == 512_500_000 and cache["total"] == 2_381_000_000
    assert cache["label"] == "Docker build cache" and "every project" in cache["detail"]


def test_clearing_docker_build_cache_prunes_only_unused_build_cache(settings, monkeypatch):
    calls = docker(monkeypatch)
    assert disk_caches.clear(settings, ["docker"]) == {"docker": 512_500_000}
    assert ["builder", "prune", "-f", "--builder", "desktop-linux"] in calls  # the engine's own builder, by name
    assert not any(c[:2] in (["system", "prune"], ["image", "prune"]) or "-a" in c or "--all" in c for c in calls)


def test_without_docker_the_menu_simply_has_no_docker_entry(settings, monkeypatch):
    docker(monkeypatch, fail=OSError("no docker"))
    assert [c["id"] for c in disk_caches.measure(settings)] == []
    with pytest.raises(disk_caches.DiskCacheError, match="isn't running"):
        disk_caches.clear(settings, ["docker"])
    monkeypatch.setattr(disk_caches, "_docker", lambda: None)  # not installed
    disk_caches._docker_seen.clear()
    assert disk_caches.measure(settings) == []


def test_a_prune_that_fails_is_an_error_never_a_clear(settings, monkeypatch):
    """Code review, 2026-12-12: a failed prune once came back as "Cleared …: freed Zero KB"."""
    import subprocess

    docker(monkeypatch)
    disk_caches.measure(settings)
    real = disk_caches.subprocess.run

    def run(args, **kw):
        if args[1:3] == ["builder", "prune"]:
            return subprocess.CompletedProcess(args, 1, "", "Cannot connect to the Docker daemon")
        return real(args, **kw)

    monkeypatch.setattr(disk_caches.subprocess, "run", run)
    fill(settings)
    with pytest.raises(disk_caches.DiskCacheError, match="Cannot connect") as failed:
        disk_caches.clear(settings, ["omlx", "docker"])
    assert failed.value.freed == {"omlx": 5500}  # what was cleared is still reported

    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    reply = client.post("/v1/disk-caches/clear", json={"ids": ["docker"]}, headers=USER)
    assert reply.status_code == 409 and "wasn't cleared" in reply.json()["error"]
    assert any(e["event"] == "disk_cache_clear_failed" for e in aura.toolbox.audit.entries())


def test_a_second_hover_while_docker_is_still_answering_is_no_error(settings, monkeypatch):
    """Code review, 2026-12-12: the first reading in flight once made the next hover a 500 (KeyError)."""
    import time

    docker(monkeypatch)
    real = disk_caches.subprocess.run
    monkeypatch.setattr(disk_caches.subprocess, "run", lambda args, **kw: (time.sleep(0.5), real(args, **kw))[1])
    monkeypatch.setattr(disk_caches, "DOCKER_WAIT", 0.05)
    assert disk_caches.measure(settings) == []
    assert disk_caches.measure(settings) == []  # still answering: no error, no entry yet


def test_after_a_clear_the_menu_shows_a_reading_taken_after_the_prune(settings, monkeypatch):
    """Code review, 2026-12-12: a reading begun before the prune once stood as fresh for half a minute."""
    import subprocess
    import time

    state = {"pruned": False}
    docker(monkeypatch)

    def run(args, **kw):
        if args[1:3] == ["system", "df"]:
            before = state["pruned"]
            time.sleep(0.1 if before else 0.6)  # a reading begun before the prune ends finishes last
            size = "0B" if before else "512.5MB"
            return subprocess.CompletedProcess(args, 0, DF.replace('"Reclaimable":"512.5MB"', f'"Reclaimable":"{size}"'), "")
        if args[1:3] == ["builder", "prune"]:
            disk_caches._docker_seen["at"] -= 60  # stale, so a hover during the prune asks again
            disk_caches.measure(settings)
            state["pruned"] = True
            return subprocess.CompletedProcess(args, 0, "Total:\t512.5MB\n", "")
        return subprocess.CompletedProcess(args, 0, "desktop-linux\n", "")

    monkeypatch.setattr(disk_caches.subprocess, "run", run)
    monkeypatch.setattr(disk_caches, "DOCKER_WAIT", 2.0)
    assert [c["bytes"] for c in disk_caches.measure(settings) if c["id"] == "docker"] == [512_500_000]
    monkeypatch.setattr(disk_caches, "DOCKER_WAIT", 0.0)
    assert disk_caches.clear(settings, ["docker"]) == {"docker": 512_500_000}
    for thread in __import__("threading").enumerate():
        if thread.name == "docker-build-cache":
            thread.join(timeout=10)
    assert [c["bytes"] for c in disk_caches.measure(settings) if c["id"] == "docker"] == [0]


def test_a_slow_docker_never_holds_up_the_menu(settings, monkeypatch):
    """Code review, 2026-12-12: `docker system df` can take many seconds; the model caches can't wait on it."""
    import time

    calls = docker(monkeypatch)
    real = disk_caches.subprocess.run

    def slow(args, **kw):
        time.sleep(1.5)
        return real(args, **kw)

    monkeypatch.setattr(disk_caches.subprocess, "run", slow)
    monkeypatch.setattr(disk_caches, "DOCKER_WAIT", 0.1)
    fill(settings)
    began = time.monotonic()
    first = [c["id"] for c in disk_caches.measure(settings)]
    assert time.monotonic() - began < 1.0 and first == ["omlx", "huggingface"]  # Docker's answer comes later
    for thread in __import__("threading").enumerate():
        if thread.name == "docker-build-cache":
            thread.join(timeout=10)
    assert [c["id"] for c in disk_caches.measure(settings)] == ["omlx", "huggingface", "docker"]
    assert sum(c[:2] == ["system", "df"] for c in calls) == 1


def test_docker_is_asked_once_a_half_minute_not_on_every_hover(settings, monkeypatch):
    calls = docker(monkeypatch)
    disk_caches.measure(settings)
    disk_caches.measure(settings)
    assert sum(c[:2] == ["system", "df"] for c in calls) == 1
    disk_caches.clear(settings, ["docker"])  # a clear measures again
    disk_caches.measure(settings)
    assert sum(c[:2] == ["system", "df"] for c in calls) == 2


@pytest.mark.parametrize(("text", "size"), [("0B", 0), ("512.5MB", 512_500_000), ("2.381GB (76%)", 2_381_000_000),
                                            ("1.2kB", 1200), ("3TB", 3 * 10**12), ("junk", 0)])
def test_dockers_sizes_are_read_in_its_own_decimal_units(text, size):
    assert disk_caches._docker_bytes(text) == size


# ── disk-cleanup.md T2 (the user, 2026-12-15): old /private/tmp entries, Claude Code temp, Instruments'
# cache and uv's unused packages, beside the model caches. Never the real ones in these tests. ──

import time

from aura import temp_cleanup

DAY = 24 * 3600
NOW = time.time() + 2 * DAY  # temp_cleanup's clock, moved on: "changed" includes ctime, which no test can set back


def _old(path, size=1000, age=30 * 3600):
    path.mkdir(parents=True)
    (path / "data.bin").write_bytes(b"x" * size)
    when = NOW - age
    for p in [path / "data.bin", path]:
        os.utime(p, (when, when))
    return path


@pytest.fixture(autouse=True)
def cleanup_places(tmp_path, monkeypatch):
    """Every test here, the earlier ones too, sees a fake /private/tmp, no Instruments and no uv."""
    places = {"tmp": (tmp_path / "private-tmp"), "instruments": tmp_path / "instruments"}
    places["tmp"].mkdir()
    places["tmp"] = places["tmp"].resolve()
    monkeypatch.setattr(disk_caches, "TMP_DIR", places["tmp"])
    monkeypatch.setattr(disk_caches, "_instruments_dir", lambda: None)
    monkeypatch.setattr(disk_caches, "_tmp_seen", {})
    monkeypatch.setattr(disk_caches, "_listings", {})
    monkeypatch.setattr(temp_cleanup, "_now", lambda: NOW)
    monkeypatch.setattr(temp_cleanup.InUse, "read", classmethod(lambda cls, run=None, timeout=None: cls([], [])))
    return places


def test_old_scratch_and_claude_temp_are_two_entries_with_their_items(settings, cleanup_places):
    tmp = cleanup_places["tmp"]
    _old(tmp / "aura-reason-focus", 5000)
    _old(tmp / "aura-fresh", 100, age=60)
    _old(tmp / f"claude-{os.getuid()}" / "s" / "111", 2000)
    found = {c["id"]: c for c in disk_caches.measure(settings)}
    scratch, claude = found["tmp"], found["claude-temp"]
    assert [i["path"] for i in scratch["items"]] == [str(tmp / "aura-reason-focus")]
    assert scratch["bytes"] >= 5000 and scratch["files"] == 1 and "a day" in scratch["detail"]
    assert scratch["item_count"] == 1 and claude["item_count"] == 1
    assert [i["path"] for i in claude["items"]] == [str(tmp / f"claude-{os.getuid()}" / "s" / "111")]


def test_clearing_old_scratch_removes_only_what_is_still_old_and_unused(settings, cleanup_places):
    tmp = cleanup_places["tmp"]
    old = _old(tmp / "aura-old")
    fresh = _old(tmp / "aura-fresh", age=60)
    disk_caches.measure(settings)
    report = {}
    freed = disk_caches.clear(settings, ["tmp"], report=report, listing=disk_caches.listing_token())
    assert freed["tmp"] >= 1000 and not old.exists() and fresh.exists()
    assert report["removed"]["tmp"] == 1 and report["kept"]["tmp"] == 0


def test_a_clear_removes_only_what_the_confirmed_listing_named(settings, cleanup_places, monkeypatch):
    # Code review, 2026-12-15: a folder that turned old after the dialog was shown isn't removed.
    tmp = cleanup_places["tmp"]
    shown = _old(tmp / "aura-shown")
    later = _old(tmp / "aura-later", age=23 * 3600)
    disk_caches.measure(settings)
    token = disk_caches.listing_token()
    monkeypatch.setattr(temp_cleanup, "_now", lambda: NOW + 2 * 3600)  # aura-later is old now
    assert disk_caches.clear(settings, ["tmp"], listing="not-a-listing") == {"tmp": 0} and shown.exists()
    disk_caches.clear(settings, ["tmp"], listing=token)
    assert not shown.exists() and later.exists()


def test_the_listing_is_reused_for_a_minute_not_read_on_every_hover(settings, cleanup_places, monkeypatch):
    calls = []
    real = temp_cleanup.candidates
    monkeypatch.setattr(temp_cleanup, "candidates", lambda *a, **k: calls.append(1) or real(*a, **k))
    for _ in range(3):
        disk_caches.measure(settings)
    assert len(calls) == 1
    disk_caches._tmp_seen["at"] -= disk_caches.TMP_SEEN_FOR + 1
    disk_caches.measure(settings)
    assert len(calls) == 2


def test_instruments_cache_is_cleared_only_when_instruments_is_not_running(settings, cleanup_places, monkeypatch):
    cache = cleanup_places["instruments"]
    (cache / "sub").mkdir(parents=True)
    (cache / "sub" / "trace.cache").write_bytes(b"t" * 3000)
    monkeypatch.setattr(disk_caches, "_instruments_dir", lambda: cache)
    monkeypatch.setattr(disk_caches, "_instruments_running", lambda: True)
    [entry] = [c for c in disk_caches.measure(settings) if c["id"] == "instruments"]
    assert entry["bytes"] == 0 and "running" in entry["detail"]
    assert disk_caches.clear(settings, ["instruments"]) == {"instruments": 0}
    assert (cache / "sub" / "trace.cache").exists()

    monkeypatch.setattr(disk_caches, "_instruments_running", lambda: False)
    (cache / "sub" / "second.cache").write_bytes(b"s" * 10)
    [entry] = [c for c in disk_caches.measure(settings) if c["id"] == "instruments"]
    # Two files in one folder: the confirmation counts the one item it lists (code review, 2026-12-15).
    assert entry["files"] == 2 and entry["item_count"] == 1 and len(entry["items"]) == 1
    (cache / "sub" / "second.cache").unlink()
    on_disk = (cache / "sub" / "trace.cache").lstat().st_blocks * 512  # space freed, not length: traces are sparse
    assert disk_caches.clear(settings, ["instruments"]) == {"instruments": on_disk} and on_disk > 0
    assert (cache / "sub").is_dir() and not (cache / "sub" / "trace.cache").exists()


def test_uv_is_not_offered(settings):
    # `uv cache prune` waits while any uv process holds the cache, Aura's own server included.
    assert "uv" not in [c["id"] for c in disk_caches.measure(settings)]


def test_neo_reads_sizes_and_counts_but_never_temp_names_or_the_listing(settings, cleanup_places):
    # Aura's HOLD, 2026-12-15: temp names can show project names and session ids.
    _old(cleanup_places["tmp"] / "aura-secret-project")
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    seen = client.get("/v1/disk-caches", headers={**USER, "X-Aura-Actor": "neo"})
    assert seen.status_code == 200 and "aura-secret-project" not in seen.text and "listing" not in seen.json()
    [tmp] = [c for c in seen.json()["caches"] if c["id"] == "tmp"]
    assert tmp["bytes"] > 0 and tmp["files"] == 1 and "items" not in tmp
    assert "aura-secret-project" in client.get("/v1/disk-caches", headers=USER).text
    # By a list of allowed fields (Aura's round 2): a field added to an entry later stays hidden.
    allowed = {"id", "label", "detail", "limit", "bytes", "total", "files", "item_count"}
    assert all(set(c) <= allowed for c in seen.json()["caches"])
    real = disk_caches.measure

    def with_new_field(s):
        return [{**c, "where": "/private/tmp/aura-secret-project"} for c in real(s)]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(disk_caches, "measure", with_new_field)
        again = client.get("/v1/disk-caches", headers={**USER, "X-Aura-Actor": "neo"})
    assert "aura-secret-project" not in again.text


def test_a_path_whose_entry_was_replaced_after_the_dialog_is_kept(settings, cleanup_places):
    tmp = cleanup_places["tmp"]
    shown = _old(tmp / "aura-shown")
    disk_caches.measure(settings)
    token = disk_caches.listing_token()
    shown.rename(tmp / "aura-elsewhere")
    _old(tmp / "aura-shown")  # another folder, old too, now at the confirmed path
    report = {}
    disk_caches.clear(settings, ["tmp"], report=report, listing=token)
    assert (tmp / "aura-shown" / "data.bin").exists() and report["kept"]["tmp"] == 1


def test_instruments_starting_during_a_clear_stops_it(settings, cleanup_places, monkeypatch):
    cache = cleanup_places["instruments"]
    cache.mkdir(parents=True)
    for n in range(3):
        (cache / f"t{n}.trace").write_bytes(b"t" * 100)
    monkeypatch.setattr(disk_caches, "_instruments_dir", lambda: cache)
    monkeypatch.setattr(disk_caches, "INSTRUMENTS_RECHECK_S", 0)  # ask before every file
    answers = iter([False, True, True, True])  # not running for the first file, then started
    monkeypatch.setattr(disk_caches, "_instruments_running", lambda: next(answers))
    disk_caches.clear(settings, ["instruments"])
    assert len(list(cache.iterdir())) == 2


def test_instruments_started_after_the_dialog_keeps_everything(settings, cleanup_places, monkeypatch):
    cache = cleanup_places["instruments"]
    cache.mkdir(parents=True)
    (cache / "t.trace").write_bytes(b"t" * 100)
    monkeypatch.setattr(disk_caches, "_instruments_dir", lambda: cache)
    monkeypatch.setattr(disk_caches, "_instruments_running", lambda: False)
    [entry] = [c for c in disk_caches.measure(settings) if c["id"] == "instruments"]
    assert entry["bytes"] > 0  # what the dialog showed
    monkeypatch.setattr(disk_caches, "_instruments_running", lambda: True)  # then Instruments opened
    assert disk_caches.clear(settings, ["instruments"]) == {"instruments": 0} and (cache / "t.trace").exists()


def test_the_server_lists_the_new_entries_audits_a_clear_and_never_takes_a_path(settings, cleanup_places):
    tmp = cleanup_places["tmp"]
    _old(tmp / "aura-old")
    aura, _ = make_aura(settings)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    listed = client.get("/v1/disk-caches", headers=USER).json()
    assert "tmp" in [c["id"] for c in listed["caches"]] and listed["listing"]
    assert client.post("/v1/disk-caches/clear", json={"ids": ["tmp"], "paths": ["/etc"]},
                       headers=USER).status_code == 422
    reply = client.post("/v1/disk-caches/clear", json={"ids": ["tmp"], "listing": listed["listing"]}, headers=USER)
    assert reply.status_code == 200 and not (tmp / "aura-old").exists()
    [entry] = [e for e in aura.toolbox.audit.entries() if e["event"] == "disk_cache_cleared"]
    assert entry["cache"] == "tmp" and entry["removed"] == 1 and entry["kept"] == 0


def test_readme_describes_the_disk_menu_and_its_safety_rules():
    from pathlib import Path

    text = Path(__file__).resolve().parents[1].joinpath("README.md").read_text()
    section = " ".join(text[text.index("### Disk space"):text.index("## What Aura can do")].split())
    for phrase in ("/private/tmp", "Claude Code", "Instruments", "uv cache prune", "hasn't changed in a day",
                   "Cancel as the default", "only what that list showed", "Prune uv's cache when Aura quits",
                   "Quit Without Pruning", "never removed"):
        assert phrase in section, phrase
