import Foundation
import Testing
@testable import AuraKit

/// The agreement on the plan card, and the entries finished plans propose (resolution-design.md, S7).
@MainActor
struct ResolutionTests {
    private static let card = #"{"goal": "Summarise both notes", "steps": [], "criteria": [{"check": {"kind": "judged", "says": "every decision has an owner"}, "line": "you judge: every decision has an owner"}], "agreement": {"includes": ["both notes"], "excludes": ["older notes"]}, "learned": [{"id": "res-1", "kind": "limit", "text": "x", "line": "[limit] x (entry res-1)"}]}"#

    @Test func thePlanCardShowsTheAgreementOnBothPaths() throws {
        let restored = JSONDecoder()
        restored.keyDecodingStrategy = .convertFromSnakeCase
        for decoder in [JSONDecoder(), restored] {
            let plan = try decoder.decode(PlanProposal.self, from: Data(Self.card.utf8))
            #expect(plan.agreement == PlanProposal.Agreement(includes: ["both notes"], excludes: ["older notes"]))
            #expect(plan.criteria?.map(\.line) == ["you judge: every decision has an owner"])
            #expect(plan.learned?.map(\.line) == ["[limit] x (entry res-1)"])
        }
    }

    @Test func aCardFromAnOlderServerHasNoAgreement() throws {
        let plan = try JSONDecoder().decode(PlanProposal.self, from: Data(#"{"goal": "g", "steps": []}"#.utf8))
        #expect(plan.agreement == nil && plan.criteria == nil && plan.learned == nil)
    }

    @Test func theListIsReadAsTheServerSendsIt() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = #"{"pending": [{"id": "res-1", "kind": "limit", "text": "t", "plan": "p", "goal": "g", "about": "model:", "print": "", "state": "proposed", "replaced_by": "", "created": "2026-12-17T10:00:00+00:00", "updated": ""}], "entries": [{"id": "res-2", "kind": "worked", "text": "t", "plan": "p", "goal": "g", "about": "", "print": "", "state": "approved", "replaced_by": "", "created": "", "updated": "", "rests": true}]}"#
        let list = try decoder.decode(ResolutionList.self, from: Data(json.utf8))
        #expect(list.pending[0].source == "From “g” · 2026-12-17" && list.pending[0].label == "Limit")
        #expect(!list.entries[0].isUsed)  // it rests
    }

    @Test func aDecisionIsSentAndTheListReadAgain() async {
        let fake = FakeTransport(), store = ResolutionStore()
        fake.lessons = ResolutionList(pending: [ResolutionEntry(id: "res-1", kind: "limit", text: "t", goal: "g", state: "proposed")])
        store.transport = fake
        await store.load()
        #expect(store.title == "What plans taught (1 waiting for you, 0 in use)")
        #expect(await store.decide("res-1", .approve, text: "clearer"))
        #expect(fake.lessonDecisions == ["res-1 approve clearer"] && store.isEmpty)
    }

    @Test func aRefusalIsShownAndNothingIsLost() async {
        let fake = FakeTransport(), store = ResolutionStore()
        fake.lessons = ResolutionList(entries: [ResolutionEntry(id: "res-1", kind: "limit", text: "t", goal: "g", state: "retired")])
        fake.lessonRefusal = "An entry that is retired can't be changed this way."
        store.transport = fake
        #expect(await store.decide("res-1", .edit, text: "x") == false)
        #expect(store.error != nil && store.list.entries.count == 1)
    }
}
