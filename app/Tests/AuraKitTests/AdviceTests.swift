import Foundation
import Testing
@testable import AuraKit

/// Model advice (docs/model-advice.md T6): the `advice` event, and its card in the chat.
@MainActor @Suite struct AdviceTests {
    static let json = #"""
    {"id": "a1b2", "problem": "This task needs more memory than gemma4:26b's 16,384-token window leaves.", \#
    "model": {"provider": "ollama", "model": "gemma4:26b"}, "window": 65536, "settings": {"effort": "low"}, \#
    "summaries_now": 4, "summaries_after": 0, "leaves_mac": false, \#
    "current": {"provider": "ollama", "model": "gemma4:26b", "window": 16384}, "reload": true}
    """#

    func decoded() -> ModelAdvice? {
        var parser = SSEParser()
        let events = ["event: advice", "data: \(Self.json)"].compactMap { parser.feed($0) }
        guard case let .advice(advice)? = events.first else { return nil }
        return advice
    }

    @Test func theStreamsAdviceDecodes() throws {
        let advice = try #require(decoded())
        #expect(advice.window == 65536 && advice.summariesNow == 4 && advice.reload && !advice.leavesMac)
        #expect(advice.recommendation == "gemma4:26b with a \(65536.formatted(.number.grouping(.automatic)))-token window, effort low")
    }

    @Test func theCardIsAddedAndKeepCurrentAnswersIt() throws {
        let advice = try #require(decoded())
        let store = ChatStore(items: [])
        store.apply(.advice(advice))

        #expect(store.items.last?.role == .advice && store.items.last?.advice == advice)
        store.keepCurrent(advice: "a1b2")
        #expect(store.items.last?.adviceAnswer == "keep")
        #expect(store.conversationText().contains("[Model advice: gemma4:26b with a \(65536.formatted(.number.grouping(.automatic)))-token window, effort low]"))
    }
}
