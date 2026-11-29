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

private final class UnloadTransport: AuraTransport, @unchecked Sendable {
    var names = ["gemma4:26b"]
    var refuse = false
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    func unloadModels() async throws -> [String] {
        if refuse { throw AuraClientError.http(status: 409, message: "Aura is answering: unload the models once it finishes.") }
        return names
    }
}

/// The header's memory button: unloads the models in memory and says which (nothing else changes).
@MainActor @Suite struct UnloadTests {
    @Test func unloadingSaysWhatWasFreedOrWhy() async {
        let transport = UnloadTransport()
        let store = ChatStore(items: [])
        store.transport = transport

        await store.unloadModels()
        #expect(store.items.last?.text == "Freed memory: unloaded gemma4:26b. The next message loads its model again.")
        transport.names = []
        await store.unloadModels()
        #expect(store.items.last?.text == "No model was loaded: nothing to unload.")
        transport.refuse = true
        await store.unloadModels()
        #expect(store.items.last?.role == .error && store.items.last?.text.contains("finishes") == true)
        #expect(!store.isUnloading)
    }
}

private final class AdviceTransport: AuraTransport, @unchecked Sendable {
    private(set) var used: [(String, String)] = []
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    func useAdvice(id: String, scope: String) async throws { used.append((id, scope)) }
}

/// T7: "Use for this task" puts the advised model in the chat box until the task ends, then goes back.
@MainActor @Suite struct UseAdviceTests {
    @Test func usingAdviceForATaskThenItsEnd() async throws {
        var parser = SSEParser()
        let lines = ["event: advice", "data: \(AdviceTests.json)", "event: advice_ended",
                     #"data: {"model": {"provider": "ollama", "model": "gemma4:26b"}}"#]
        let events = lines.compactMap { parser.feed($0) }
        guard case let .advice(advice)? = events.first, case let .adviceEnded(back)? = events.last else {
            Issue.record("events: \(events)"); return
        }
        let transport = AdviceTransport()
        let store = ChatStore(items: [])
        store.transport = transport
        let before = ModelChoice(provider: "ollama", model: "qwen3.5:9b")
        store.chatModel = before
        store.apply(.advice(advice))

        await store.useAdvice(advice.id, scope: "task")
        #expect(transport.used.map(\.1) == ["task"])
        #expect(store.items.first(where: { $0.role == .advice })?.adviceAnswer == "task")
        #expect(store.chatModel == before)  // the chat box keeps its pick: the server reads it as no new pick
        #expect(store.items.last?.text.hasPrefix("Using gemma4:26b") == true)

        store.apply(.adviceEnded(back))
        #expect(store.chatModel == before)
        #expect(store.items.last?.text == "The task is done: Aura is back on gemma4:26b.")

        // Advice comes with a plan card: it can be answered while that card waits.
        let waiting = ChatStore(items: [], phase: .awaitingApproval)
        waiting.transport = transport
        waiting.apply(.advice(advice))
        await waiting.useAdvice(advice.id, scope: "task")
        #expect(waiting.items.first(where: { $0.role == .advice })?.adviceAnswer == "task")
    }
}
