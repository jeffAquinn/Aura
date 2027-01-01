import Testing
@testable import AuraKit
@testable import AuraUI

/// Stage J, ticket J6: what the project panel says. It only shows, and nothing reads as working
/// unless the server says a check passed or the file is as it was written.
@MainActor
@Suite struct JourneyPanelTests {
    private let journey = Journey(
        id: "c-1", name: "Dungeon", mode: "make",
        decided: [.init(number: 1, text: "Seen from above"), .init(number: 3, text: "Five rooms", local: true)],
        works: [.init(text: "You can walk through five rooms", evidence: "check", ref: "abc1234def"),
                .init(text: "The combat part is in", evidence: "shipped", ref: "def5678abc"),
                .init(text: "The README is drafted", evidence: "file", ref: "Projects/Dungeon/README.md", file: "changed"),
                .init(text: "The balance feels right", evidence: "said")],
        worksBefore: 1, next: "Does losing send you back to the start?")

    @Test func thePanelHasThreeSectionsInOrderWithTheServersWords() {
        let sections = JourneyPanel.sections(journey)
        #expect(sections.map(\.title) == ["Decided", "Works now", "Next"])
        #expect(sections[0].lines == ["1. Seen from above", "3. Five rooms"])  // the record's own numbers
        #expect(sections[2].lines == ["Does losing send you back to the start?"])
    }

    @Test func aWorksLineSaysWhatShowsItBeforeWhatItIs() {
        let lines = JourneyPanel.sections(journey)[1].lines
        #expect(lines == [
            "1 earlier part is on record.",
            "Works (abc1234): You can walk through five rooms",
            "Shipped, not checked (def5678): The combat part is in",
            "Written, changed since (Projects/Dungeon/README.md): The README is drafted",
            "Aura says: The balance feels right",
        ])
        #expect(lines.filter { $0.hasPrefix("Works") }.count == 1)  // one check passed: one line says works
    }

    @Test func anEmptyProjectSaysSoInEachSection() {
        let sections = JourneyPanel.sections(Journey(id: "c-2", name: "A book"))
        #expect(sections.filter { !$0.lines.isEmpty }.isEmpty)
        #expect(sections.map(\.empty) == ["Nothing decided yet.", "Nothing is built yet.", "No decision is waiting."])
    }

    @Test func aHeldProjectShowsNoSectionAndSaysWhy() {
        let held = Journey(id: "c-3", held: true, name: "")
        #expect(JourneyPanel.sections(held).isEmpty)
        #expect(JourneyPanel.spoken(held) == "This project is on hold. \(JourneyPanel.heldNote)")
        #expect(JourneyPanel.heldNote.contains("on hold") && JourneyPanel.heldNote.contains("nothing of it is shown"))
    }

    @Test func voiceOverHearsTheProjectInOneSentence() {
        #expect(JourneyPanel.spoken(journey) == "Project Dungeon. Just making it. 2 decided, 1 shown to work. "
                + "Next: Does losing send you back to the start?")
        #expect(JourneyPanel.spoken(Journey(id: "c", name: "A book")).hasSuffix("0 decided, 0 shown to work. No decision is waiting."))
    }

    @Test func theMarkForWhatStaysOnThisMacSaysWhatItMeans() {
        #expect(JourneyPanel.localNote.contains("stays on this Mac") && JourneyPanel.localNote.contains("no cloud model"))
    }
}
