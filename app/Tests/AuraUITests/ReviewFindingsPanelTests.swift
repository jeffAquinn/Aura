import Testing
@testable import AuraKit
@testable import AuraUI

/// What the user is told where review findings are approved and chosen (review-findings-memory-design.md).
@MainActor
struct ReviewFindingsPanelTests {
    @Test func aFindingsTextBoxHasRoomForTheReviewersReasonsAndAPlansLessonKeepsItsOwn() {
        let finding = ResolutionEntry(id: "res-1", kind: "finding", text: "t", goal: "g", state: "proposed")
        let lesson = ResolutionEntry(id: "res-2", kind: "limit", text: "t", goal: "g", state: "proposed")
        #expect(ResolutionSheet.prompt(finding) == "The finding, at most 1,000 characters")
        #expect(ResolutionSheet.prompt(lesson) == "One sentence, at most 300 characters")
        #expect(ResolutionSheet.fits(String(repeating: "x", count: 1_000), finding))
        #expect(!ResolutionSheet.fits(String(repeating: "x", count: 1_001), finding))
        #expect(ResolutionSheet.fits(String(repeating: "x", count: 300), lesson))
        #expect(!ResolutionSheet.fits(String(repeating: "x", count: 301), lesson))
        #expect(!ResolutionSheet.fits("  \n ", finding))
    }

    @Test func thePanelSaysHowManyGoToCreateAndWhoChoseThem() {
        let candidates = [ReviewFindingChoice.Candidate(id: "res-a", text: "a", selected: true),
                          ReviewFindingChoice.Candidate(id: "res-b", text: "b", selected: true),
                          ReviewFindingChoice.Candidate(id: "res-c", text: "c")]
        let best = ReviewFindingChoice(ticket: "T-1", stage: "implement", chosen: false, most: 3, candidates: candidates)
        #expect(ReviewFindingsPanel.title(best) == "Review findings for T-1: 2 of 3 go to Create")
        #expect(ReviewFindingsPanel.note(best).hasPrefix("The best-ranked are ticked. Tick up to 3."))
        let mine = ReviewFindingChoice(ticket: "T-1", stage: "implement", chosen: true, most: 3, candidates: candidates)
        #expect(ReviewFindingsPanel.note(mine).hasPrefix("You chose these."))
    }
}
