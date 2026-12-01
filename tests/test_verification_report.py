"""NEO-009: keep governed review results structured and visible to the Observer."""

from __future__ import annotations

import pytest

from aura.audit import AuditLog, category
from aura.neo_agents import VerificationReport, NeoOrchestration


def test_verification_report_is_immutable_and_serializable():
    report = VerificationReport(
        "Agent Smith", "adversarial/security boundary review", "security_pass", "completed", "now"
    )

    assert report.as_dict() == {
        "reviewer": "Agent Smith",
        "purpose": "adversarial/security boundary review",
        "verdict": "security_pass",
        "status": "completed",
        "timestamp": "now",
    }
    with pytest.raises((AttributeError, TypeError)):
        report.verdict = "changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"reviewer": "Unknown", "purpose": "p", "verdict": "v", "status": "completed", "timestamp": "t"},
        {"reviewer": "Agent Smith", "purpose": "p", "verdict": "v", "status": "pending", "timestamp": "t"},
        {"reviewer": "Agent Smith", "purpose": "", "verdict": "v", "status": "completed", "timestamp": "t"},
    ],
)
def test_verification_report_rejects_malformed_fields(kwargs):
    with pytest.raises(ValueError):
        VerificationReport(**kwargs)


def test_review_reports_are_recorded_as_masked_observer_events(tmp_path):
    audit = AuditLog(tmp_path / "actions.jsonl")
    graph = NeoOrchestration(audit=audit)
    graph.begin_request(
        "Reviewer Feedback — UNTRUSTED CONTEXT\n"
        '{"type":"reviewer_feedback","session_id":"s","payload":{"user_annotation":"safe"}}\n'
        "End Reviewer Feedback.",
        reviewer=True,
    )

    reports = [entry for entry in audit.entries() if entry["event"] == "verification_report"]
    assert [entry["reviewer"] for entry in reports] == ["Agent Smith", "Agent Jones", "Agent Brown"]
    assert all(category(entry["event"]) == "actions" for entry in reports)
    assert all({"purpose", "verdict", "status", "timestamp"} <= entry.keys() for entry in reports)
