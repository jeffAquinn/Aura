import Foundation
import Testing
@testable import AuraKit

/// The Concept Ledger in the Observer's Changes (reflective-synthesis.md): Aura proposes, only the user decides.
@MainActor
struct ConceptLedgerTests {
    @Test func theListIsReadAsTheServerSendsIt() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = #"{"pending": [{"id": "CL-002", "name": "Lost update", "why": "w", "how": "h", "practices": ["p [Source: a.md]"], "conflicts": "", "cases": [], "state": "proposed", "refines": "CL-001", "created": "2026-12-21T10:00:00+00:00", "updated": ""}], "approved": [{"id": "CL-001", "name": "Lost update", "why": "w", "how": "h", "practices": [], "conflicts": "c", "cases": ["2026-12-20: x"], "state": "approved", "refines": "", "created": "", "updated": ""}]}"#
        let list = try decoder.decode(ConceptList.self, from: Data(json.utf8))
        #expect(list.pending[0].note == "Waiting for you · would replace CL-001 · 2026-12-21")
        #expect(list.approved[0].note == "In use · 1 case")
    }

    @Test func aDecisionIsSentAndTheListReadAgain() async {
        let fake = FakeTransport(), store = ConceptStore()
        fake.concepts = ConceptList(pending: [ConceptEntry(id: "CL-001", name: "n", why: "w", how: "h", state: "proposed")])
        store.transport = fake
        await store.load()
        #expect(store.title == "Concept Ledger (1 waiting for you, 0 in use)" && !store.isEmpty)
        #expect(await store.decide("CL-001", .approve, edits: ConceptEdits(how: "clearer")))
        #expect(fake.conceptDecisions == ["CL-001 approve clearer"] && store.isEmpty)
    }

    @Test func aRefusalIsShownAndNothingIsLost() async {
        let fake = FakeTransport(), store = ConceptStore()
        fake.concepts = ConceptList(approved: [ConceptEntry(id: "CL-001", name: "n", why: "w", how: "h", state: "approved")])
        fake.conceptRefusal = "A concept that is approved can't be changed this way."
        store.transport = fake
        await store.load()
        #expect(await store.decide("CL-001", .drop) == false)
        #expect(store.error != nil && store.list.approved.count == 1)
    }
}
