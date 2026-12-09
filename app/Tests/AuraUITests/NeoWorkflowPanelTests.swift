import Foundation
@testable import AuraKit
import Testing
@testable import AuraUI

/// W3: each ticket's latest evidence reads as id, stage, kind, status and its source.
struct NeoWorkflowPanelTests {
    private func evidence(kind: String, status: String, command: String = "", actor: String = "") -> NeoWorkflowEvidence {
        NeoWorkflowEvidence(id: "E-0003", ticket: "T-1", stage: kind == "verdict" ? "review" : "verify", kind: kind,
                            status: status, snapshot: "S1", check: "uv run pytest -q", command: command, cwd: "/work",
                            output: "", actor: actor, at: "", key: "")
    }

    private static func label(_ key: String) -> String { ["verify": "Verify", "review": "Review"][key] ?? key }

    @Test func aCheckShowsItsCommandAndAVerdictItsReviewer() {
        #expect(NeoWorkflowPanel.describe(evidence(kind: "check", status: "passed", command: "uv run pytest -q"),
                                          label: Self.label) == "E-0003 · Verify check passed · uv run pytest -q")
        #expect(NeoWorkflowPanel.describe(evidence(kind: "verdict", status: "BLOCK", actor: "Agent Smith"),
                                          label: Self.label) == "E-0003 · Review verdict BLOCK · Agent Smith")
    }

    @Test func failuresAndBlocksStandOut() {
        #expect(NeoWorkflowPanel.color("BLOCK") == .red && NeoWorkflowPanel.color("timed_out") == .red)
        #expect(NeoWorkflowPanel.color("unrunnable") == .red)  // a check that couldn't run (N7)
        #expect(NeoWorkflowPanel.color("PASS") == MatrixTerminalTheme.brightGreen)
    }
}
