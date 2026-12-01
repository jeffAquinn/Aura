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
