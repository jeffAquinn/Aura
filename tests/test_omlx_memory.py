from aura.omlx_memory import AdmissionState, GiB, MiB, OmlxMemorySnapshot, classify, estimate_prefill_bytes
from aura.omlx_server import OmlxServer, PREFILL_SAFETY_MARGIN_BYTES


def snapshot(current: int = 10 * GiB, limit: int = 12 * GiB, metal: int = 0) -> OmlxMemorySnapshot:
    return OmlxMemorySnapshot(current, limit, metal_cap_bytes=metal)


def test_estimate_and_peak_count_prefill_once():
    admission = classify(snapshot(), 1_000)

    assert admission.estimated_kv_bytes + admission.estimated_transient_bytes == estimate_prefill_bytes(1_000)
    assert admission.predicted_peak_bytes == 10 * GiB + estimate_prefill_bytes(1_000)


def test_classify_normal_request():
    assert classify(snapshot(), 100).state == AdmissionState.NORMAL


def test_classify_warning_uses_remaining_headroom():
    # The model already uses most of the machine, but the prompt still consumes
    # enough of the remaining room to warrant a warning.
    assert classify(snapshot(current=10 * GiB, limit=10 * GiB + 100 * MiB), 700).state == AdmissionState.WARNING


def test_classify_dynamic_block():
    admission = classify(snapshot(current=11 * GiB, limit=11 * GiB + 100 * MiB), 2_000)
    assert admission.state == AdmissionState.BLOCKED
    assert admission.blocked


def test_classify_hard_metal_block_before_dynamic_block():
    admission = classify(snapshot(current=10 * GiB, limit=12 * GiB, metal=10 * GiB + 100 * MiB), 2_000)
    assert admission.state == AdmissionState.BLOCKED_HARD


def test_classify_unknown_without_dynamic_limit():
    assert classify(snapshot(limit=0), 10).state == AdmissionState.UNKNOWN


def test_omlx_snapshot_uses_live_activity_and_prefill_safety_margin(monkeypatch):
    server = object.__new__(OmlxServer)
    server.root = "http://127.0.0.1:8000"

    class Response:
        def __init__(self, status, payload):
            self.status_code, self.payload = status, payload

        def json(self):
            return self.payload

    def get(url, timeout):
        if url.endswith("/health"):
            return Response(200, {"engine_pool": {"current_model_memory": 17 * GiB, "final_ceiling": 18 * GiB}})
        return Response(200, {"active_models": {"model_memory_used": 16 * GiB,
                                                  "model_memory_max": 18 * GiB,
                                                  "memory_pressure": {"current_bytes": 16 * GiB,
                                                                       "pressure_level": "elevated"}}})

    monkeypatch.setattr("aura.omlx_server.httpx.get", get)
    class Command:
        stdout = "20480\n"

    monkeypatch.setattr("aura.omlx_server.subprocess.run", lambda *args, **kwargs: Command())
    result = server.memory_snapshot()

    assert result is not None
    assert result.current_bytes == 16 * GiB
    assert result.dynamic_limit_bytes == 18 * GiB - PREFILL_SAFETY_MARGIN_BYTES
    assert result.metal_cap_bytes == 20_480 * MiB
    assert result.pressure_level == "elevated"


def test_switching_an_owned_omlx_daemon_restarts_it_before_the_new_model(monkeypatch, settings):
    class Process:
        next_pid = 100

        def __init__(self):
            type(self).next_pid += 1
            self.pid = type(self).next_pid
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.terminated = True

    class Probe:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def connect_ex(self, _address):
            return 1

    old = Process()
    created = []
    server = OmlxServer(settings)
    server._proc, server._owned, server._ready, server.model = old, True, True, "old"
    monkeypatch.setattr(server, "installed", lambda: True)
    monkeypatch.setattr(server, "loaded", lambda model: False)
    monkeypatch.setattr(server, "_load_weights", lambda model, *rest: None)
    health = iter([False, False, True])  # a fresh daemon takes a moment to answer (review: the old
    monkeypatch.setattr(server, "_healthy", lambda: next(health))  # test answered at once, hiding a bug)
    monkeypatch.setattr("aura.omlx_server.time.sleep", lambda _s: None)
    monkeypatch.setattr("aura.omlx_server.socket.socket", lambda *args, **kwargs: Probe())
    monkeypatch.setattr("aura.omlx_server.subprocess.Popen", lambda *args, **kwargs: created.append(Process()) or created[-1])

    server.ensure("new")

    assert old.terminated and created and server.model == "new" and server._proc is created[-1]


# oMLX's own guard has the last word; these are its refusals as seen on 2026-11-30 and 2026-12-02.
PREFILL_REFUSED = ("Error code: 400 - oMLX prefill memory guard rejected this prompt: Prefill would require ~17.01 GB peak "
                   "(current 16.69 GB + KV+SDPA 330.41 MB) but the prefill limit is 16.80 GB (dynamic ceiling 17.32 GB "
                   "- safety margin 532.05 MB). Close other apps to free RAM")
LOAD_REFUSED = ("Error code: 507 - Cannot load gemma-4-26b-a4b-it-UD-MLX-4bit: projected memory 16.68GB would exceed "
                "the dynamic memory ceiling 16.62GB (current: 952.69MB, model: 15.75GB). Close other apps")
DOES_NOT_FIT = ("Error code: 507 - Model 'gemma-4-26b-a4b-it-UD-MLX-4bit' (15.75GB) does not fit under the dynamic "
                "memory ceiling (15.36GB). Close other apps to free RAM")
MODEL_TOO_LARGE = ("Error code: 507 - Model 'Mellum2.1-12B-A2.5B-Thinking' (23.76GB) does not fit under the dynamic "
                   "memory ceiling (15.52GB). Close other apps to free RAM")
ABORTED = ("Request aborted: process memory limit exceeded (usage 17.0 GB, abort threshold (hard watermark) 16.6 GB, "
           "dynamic ceiling 16.9 GB). Close other apps to free RAM")


def test_omlx_memory_refusals_become_a_plain_explanation_with_the_shortfall():
    from aura.omlx_memory import server_refusal_message

    assert "short by about 0.21 GB" in server_refusal_message(PREFILL_REFUSED)
    assert "short by about 0.06 GB" in server_refusal_message(LOAD_REFUSED)
    assert "short by about 0.39 GB" in server_refusal_message(DOES_NOT_FIT)
    # Weights no amount of closed apps could fit get their own message; a near miss doesn't.
    message = server_refusal_message(MODEL_TOO_LARGE, physical_gb=24)
    assert "Mellum2.1-12B-A2.5B-Thinking" in message and "short by about 8.24 GB" in message
    assert "this Mac has 24 GB" in message and "closing other apps won't be enough" in message
    assert "Close other apps" in server_refusal_message(DOES_NOT_FIT, physical_gb=24)
    assert "Close other apps" in server_refusal_message(MODEL_TOO_LARGE, physical_gb=64)
    assert "short by about 0.40 GB" in server_refusal_message(ABORTED)
    message = server_refusal_message(PREFILL_REFUSED)
    assert message.startswith("oMLX doesn't have enough free memory")
    assert "Close other apps and try again" in message and "smaller model" in message
    assert server_refusal_message("Error code: 400 - model not found") is None
