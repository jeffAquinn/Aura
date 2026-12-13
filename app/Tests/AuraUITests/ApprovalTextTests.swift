import AuraKit
import Testing
@testable import AuraUI

/// What a card approves is shown exactly as the server stored it (code review, 2026-12-13): the
/// display-name rewrite is for status lines and errors, never for text the user approves.
@MainActor
struct ApprovalTextTests {
    private let named = "Ask Neo to have Morpheus check the Oracle notes"

    @Test func theRewriteWouldChangeThisText() {
        #expect(DisplayNames.text(named) != named)  // otherwise the checks below prove nothing
    }

    @Test func thePlanCardShowsTicketsAsStored() {
        let ticket = NeoPlanTicket(number: 2, title: named, check: "test -f x", stages: "Neo stage", handoff: "Goal: x")
        #expect(NeoPlanTicketRow.heading(ticket) == "Ticket 2: \(named)")
        #expect(NeoPlanTicketRow.details(ticket) == "medium · Neo stage")
        #expect(NeoPlanCard.intentText(named) == named)
    }

    @Test func theBlueprintCardShowsTasksAsStored() {
        #expect(BlueprintCard.taskLine(0, named) == "1. \(named)")
    }
}
