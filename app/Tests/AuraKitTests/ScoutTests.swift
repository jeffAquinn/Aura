import Foundation
import Testing
@testable import AuraKit

/// The Improvement Scout's report as the app reads and shows it (improvement-scout-design.md).
struct ScoutTests {
    private static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    @Test func theReportIsReadAsTheServerSendsIt() throws {
        let json = #"{"made": "2026-12-23T10:00:00+00:00", "items": [{"source": "packages", "title": "Upgrade fastapi 0.115.0: 2 known vulnerabilities", "evidence": ["ids: GHSA-b", "named in pyproject.toml"], "check": "uv pip list", "impact": 5, "confidence": 5, "blast": 2, "rank": 12.5, "key": "sc-0123456789", "adopted": false}], "left_out": {"reviews": "OSError"}, "feedback": {"lint": {"adopted": 2, "dismissed": 5}}, "off": ["untested"], "sources": ["packages", "untested", "lint"]}"#
        let report = try Self.decoder.decode(ScoutReport.self, from: Data(json.utf8))
        #expect(report.items[0].key == "sc-0123456789" && report.items[0].rank == 12.5 && report.items[0].adopted == false)
        #expect(report.summary == "1 suggestion, made 2026-12-23" && report.leftOut == ["reviews": "OSError"])
        #expect(!report.isOn("untested") && report.isOn("lint"))
        #expect(report.record(of: "lint") == "lint: picked 2, dismissed 5" && report.record(of: "packages") == "packages: picked 0, dismissed 0")
    }

    @Test func aPickAnswersWithAGoalAndAnEmptyServerAnswerStillReads() throws {
        let picked = #"{"made": "2026-12-23T10:00:00+00:00", "items": [], "goal": "Goal: 274 older lint errors are still allowed", "item": {"key": "sc-1"}}"#
        #expect(try Self.decoder.decode(ScoutReport.self, from: Data(picked.utf8)).goal?.hasPrefix("Goal: 274") == true)
        let none = try Self.decoder.decode(ScoutReport.self, from: Data(#"{"made": null, "items": []}"#.utf8))
        #expect(none.summary == "No report yet. One is made after the next security check." && none.goal == nil && none.isOn("lint"))
        #expect(ScoutReport(made: "2026-12-23T10:00:00+00:00").summary == "nothing to suggest, made 2026-12-23")
    }
}
