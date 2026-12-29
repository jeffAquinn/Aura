import Testing
@testable import AuraKit
@testable import AuraUI

/// The search card's words (search under Claude Code, T3; Aura's ruling of 2026-12-28): where the one query
/// goes, that it goes once, and that nothing is remembered. The query and the private line are the server's.
@MainActor
@Suite struct SearchRequestCardTests {
    @Test func theCardSaysWhereTheOneQueryGoesAndThatNothingIsRemembered() {
        let request = SearchRequest(id: "s1", who: "Trinity", query: "Qt 6 deployment guide",
                                    destinations: "Tavily; DuckDuckGo if Tavily fails",
                                    note: "This session holds your private data: check the query contains none of it.")
        let words = SearchRequestCard.explains(request)
        #expect(words.contains("Allow sends this one query to Tavily; DuckDuckGo if Tavily fails, once."))
        #expect(words.contains("Nothing is remembered: the next search asks again."))
        #expect(!words.contains("from now on") && !words.contains("always"))
        // The private line is on every card: the server's words, or the app's own where it sent none.
        #expect(SearchRequestCard.privateLine(request) == request.note)
        let bare = SearchRequest(id: "s3", who: "Trinity", query: "Qt 6", destinations: "DuckDuckGo", note: "  ")
        #expect(SearchRequestCard.privateLine(bare) == "This session holds your private data: check the query contains none of it.")
        // A space at either end can't be seen on the card: the count says it is there.
        let padded = SearchRequest(id: "s2", who: "Trinity", query: "Qt 6  ", destinations: "DuckDuckGo", note: "")
        #expect(SearchRequestCard.length(padded) == "This exact query, 6 characters.")
    }
}
