import Foundation
import Testing
@testable import AuraKit

/// Review findings (review-findings-memory-design.md): the `finding` kind in the Resolution list, and the
/// user's choice of findings for a ticket.
@MainActor
struct ReviewFindingsTests {
    private static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    @Test func aFindingIsShownAsOneWithItsReviewerItsTicketAndItsOwnLength() throws {
        let json = #"{"pending": [{"id": "res-1", "kind": "finding", "text": "The test checks the mock.", "plan": "T-aaa111", "goal": "Refuse a path outside scope", "about": "reviewer:Agent Smith; files:src/scope.py,tests/test_scope.py", "print": "", "state": "proposed", "replaced_by": "", "created": "2026-12-23T10:00:00+00:00", "updated": "", "source": "neo:h-1"}], "entries": [{"id": "res-2", "kind": "limit", "text": "t", "plan": "p", "goal": "g", "about": "model:", "print": "", "state": "approved", "replaced_by": "", "created": "2026-12-17T10:00:00+00:00", "updated": "", "source": "", "rests": false}]}"#
        let list = try Self.decoder.decode(ResolutionList.self, from: Data(json.utf8))
        let finding = list.pending[0], limit = list.entries[0]
        #expect(finding.isFinding && finding.label == "Finding" && finding.limit == 1_000 && finding.reviewer == "Agent Smith")
        #expect(finding.source == "Agent Smith's BLOCK on T-aaa111 “Refuse a path outside scope” · 2026-12-23")
        #expect(!limit.isFinding && limit.label == "Limit" && limit.limit == 300 && limit.source == "From “g” · 2026-12-17")
        // A finding whose session was stopped is used nowhere, and the list says so.
        let stopped = ResolutionEntry(id: "res-5", kind: "finding", text: "t", goal: "g", state: "approved", stopped: true)
        #expect(!stopped.isUsed && finding.stopped == nil)
        let sent = #"{"pending": [], "entries": [{"id": "res-6", "kind": "finding", "text": "t", "goal": "g", "state": "approved", "created": "", "rests": false, "stopped": true}]}"#
        #expect(try Self.decoder.decode(ResolutionList.self, from: Data(sent.utf8)).entries[0].stopped == true)
        // Nothing about a finding rests, and a list from an older server still reads.
        #expect(ResolutionEntry(id: "res-3", kind: "finding", text: "t", goal: "g", state: "approved").isUsed)
        #expect(ResolutionEntry(id: "res-3", kind: "finding", text: "t", goal: "g", state: "approved").source == "A reviewer's BLOCK on a ticket “g” · ")
        let older = #"{"pending": [], "entries": [{"id": "res-4", "kind": "worked", "text": "t", "goal": "g", "state": "approved", "created": ""}]}"#
        #expect(try Self.decoder.decode(ResolutionList.self, from: Data(older.utf8)).entries[0].label == "Worked")
    }

    private static func choice(selected: Set<String>, most: Int = 3) -> ReviewFindingChoice {
        ReviewFindingChoice(ticket: "T-1", stage: "implement", chosen: false, most: most,
                            candidates: ["res-a", "res-b", "res-c", "res-d"].map {
                                ReviewFindingChoice.Candidate(id: $0, text: "text of \($0)", ticket: "T-old", about: "reviewer:Agent Jones; files:a.py",
                                                              created: "2026-12-20T10:00:00+00:00", selected: selected.contains($0))
                            })
    }

    @Test func theUserTicksUpToTheMostAndNoMore() {
        let two = Self.choice(selected: ["res-a", "res-b"])
        #expect(two.selected == ["res-a", "res-b"] && two.hasRoom)
        #expect(two.toggling("res-d") == ["res-a", "res-b", "res-d"])  // a third, in the order shown
        #expect(two.toggling("res-a") == ["res-b"])  // and one can be unticked
        let three = Self.choice(selected: ["res-a", "res-b", "res-d"])
        #expect(!three.hasRoom && three.toggling("res-c") == nil)  // a fourth is refused: nothing is sent
        #expect(three.toggling("res-d") == ["res-a", "res-b"])
        #expect(two.toggling("res-unknown") == nil)
        #expect(Self.choice(selected: ["res-a"]).toggling("res-a") == [])  // none at all is a choice too
        #expect(two.candidates[0].source == "Agent Jones on T-old · 2026-12-20")
    }

    @Test func theChoiceIsReadAsTheServerSendsIt() throws {
        let json = #"{"ticket": "T-0c0398", "stage": "implement", "chosen": true, "most": 3, "candidates": [{"id": "res-1", "text": "t", "line": "[finding] t (entry res-1)", "ticket": "T-aaa111", "about": "reviewer:Agent Smith; files:a.py", "created": "2026-12-23T10:00:00+00:00", "selected": true}]}"#
        let read = try Self.decoder.decode(ReviewFindingChoice.self, from: Data(json.utf8))
        #expect(read.ticket == "T-0c0398" && read.chosen && read.most == 3 && read.selected == ["res-1"])
        let none = #"{"ticket": null, "stage": "", "chosen": false, "most": 3, "candidates": []}"#
        #expect(try Self.decoder.decode(ReviewFindingChoice.self, from: Data(none.utf8)).ticket == nil)
    }
}
