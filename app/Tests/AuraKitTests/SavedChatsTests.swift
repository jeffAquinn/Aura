import Foundation
import Testing
@testable import AuraKit

/// Serves saved chats the way the Aura server does; records which chat was opened.
private final class ChatsTransport: AuraTransport, @unchecked Sendable {
    var saved = SavedChats(current: "now", chats: [
        SavedChat(id: "now", title: "Remember milk.", updated: "2026-11-27T20:00:00+00:00", file: "Chats/a.md"),
        SavedChat(id: "old", title: "Weather in London?", updated: "2026-11-26T09:00:00+00:00", file: "Chats/b.md"),
    ])
    private(set) var opened: [String] = []
    private(set) var newChats = 0
    var refusal: Error?
    var kept: ConversationInfo?  // what the server still holds after a refusal
    func conversation() async throws -> ConversationInfo {
        guard let kept else { throw AuraClientError.badResponse }
        return kept
    }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {
        if let refusal { throw refusal }
        newChats += 1
    }
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    func chats() async throws -> SavedChats { saved }
    func openChat(_ id: String) async throws -> ConversationInfo {
        if let refusal { throw refusal }
        opened.append(id)
        saved = SavedChats(current: id, chats: saved.chats)
        return ConversationInfo(messages: [.init(role: "user", text: "Weather in London?"),
                                           .init(role: "aura", text: "Sunny.")], pending: nil, recoveryNote: nil)
    }
}

@MainActor
struct SavedChatsTests {
    @Test func openingAChatShowsItsMessagesAndMarksItCurrent() async {
        let transport = ChatsTransport()
        let store = ChatStore(items: [ChatStore.Item(role: .user, text: "Remember milk.")])
        store.transport = transport
        await store.loadChats()
        #expect(store.savedChats?.chats.map(\.title) == ["Remember milk.", "Weather in London?"])

        await store.openChat("old")
        #expect(store.items.map(\.text) == ["Weather in London?", "Sunny."])  // none of the other chat's bubbles
        #expect(store.savedChats?.current == "old" && store.phase == .idle)

        await store.openChat("old")  // the open one: nothing happens
        #expect(transport.opened == ["old"])
    }

    @Test func newChatClearsTheTranscriptAndRefreshesTheList() async {
        let transport = ChatsTransport()
        let store = ChatStore(items: [ChatStore.Item(role: .user, text: "Remember milk.")])
        store.transport = transport
        await store.newConversation()
        #expect(store.items.isEmpty && transport.newChats == 1 && store.savedChats != nil)
    }

    /// Aura is still in the old chat, so it stays on screen: an empty one would hide that (code review, 2026-12-19).
    @Test func aRefusedChangeOfChatKeepsTheConversationAndSaysWhy() async {
        let transport = ChatsTransport()
        transport.refusal = AuraClientError.http(status: 500, message: "This chat couldn't be saved.")
        let store = ChatStore(items: [ChatStore.Item(role: .user, text: "Remember milk.")])
        store.transport = transport
        await store.loadChats()
        await store.newConversation()
        #expect(store.items.map(\.text) == ["Remember milk.", "This chat couldn't be saved."])
        #expect(store.items.last?.role == .error && store.phase == .idle)
        await store.openChat("old")
        #expect(store.items.count == 3 && store.items.first?.text == "Remember milk." && store.savedChats?.current == "now")
    }

    @Test func aCardStillWaitingAfterARefusalCanBeAnswered() async {
        let transport = ChatsTransport()
        transport.refusal = AuraClientError.http(status: 500, message: "This chat couldn't be saved.")
        let store = ChatStore(items: [ChatStore.Item(role: .approval, text: "", actions: [])])
        store.transport = transport
        await store.newConversation()
        #expect(store.phase == .awaitingApproval)
    }

    /// Aura never left the chat, so nothing the server doesn't hold (status lines, Developer replies) is wiped.
    @Test func aRefusedOpenLeavesTheScreenAlone() async {
        let transport = ChatsTransport()
        transport.refusal = AuraClientError.http(status: 409, message: "Busy.")
        transport.kept = ConversationInfo(messages: [], pending: nil, recoveryNote: nil)
        let store = ChatStore(items: [ChatStore.Item(role: .status, text: "Neo launched.")])
        store.transport = transport
        await store.loadChats()
        await store.openChat("old")
        #expect(store.items.map(\.text) == ["Neo launched.", "Busy."])
    }

    /// A failed open can leave Aura in a new, empty chat: the old one's bubbles must not stand for it.
    @Test func aFailedOpenShowsTheConversationAuraIsReallyIn() async {
        let transport = ChatsTransport()
        transport.refusal = AuraClientError.http(status: 500, message: "That chat couldn't be opened.")
        let store = ChatStore(items: [ChatStore.Item(role: .user, text: "Remember milk.")])
        store.transport = transport
        await store.loadChats()
        transport.kept = ConversationInfo(messages: [], pending: nil, recoveryNote: nil)
        transport.saved = SavedChats(current: "fresh", chats: transport.saved.chats)
        await store.openChat("old")
        #expect(store.items.map(\.text) == ["That chat couldn't be opened."] && store.phase == .idle)
        #expect(store.savedChats?.current == "fresh")  // so a click on the chat that was left opens it
    }

    @Test func aSavedChatSaysWhenItWasLastUsed() {
        let chat = SavedChat(id: "x", title: "t", updated: ISO8601DateFormatter().string(from: Date().addingTimeInterval(-7200)), file: "")
        #expect(chat.when.contains("2 hours"))
    }
}

/// Saves a model's settings, or refuses them the way the server does (a value out of range).
private final class SettingsSaveTransport: AuraTransport, @unchecked Sendable {
    private(set) var sent: [[String: JSONValue]] = []
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    func updateModelSettings(_ choice: ModelChoice, _ values: [String: JSONValue]) async throws -> ModelSettingsInfo {
        sent.append(values)
        if case let .number(t)? = values["temperature"], t > 2 {
            throw AuraClientError.http(status: 422, message: "temperature must be between 0 and 2.")
        }
        return ModelSettingsInfo(provider: choice.provider, model: choice.model, saved: values, effective: values,
                                 recommended: [:], accepted: ["temperature"], efforts: [], ranges: [:])
    }
}

@MainActor
struct ModelSettingsStoreTests {
    @Test func savingSettingsReturnsThemOrTheServersReason() async {
        let transport = SettingsSaveTransport()
        let store = ChatStore(items: [])
        store.transport = transport
        let qwen = ModelChoice(provider: "ollama", model: "qwen3.5:9b")
        guard case let .success(info) = await store.saveModelSettings(qwen, ["temperature": .number(0.6)]) else {
            Issue.record("the save failed"); return
        }
        #expect(info.saved == ["temperature": .number(0.6)])
        guard case let .failure(error) = await store.saveModelSettings(qwen, ["temperature": .number(3)]) else {
            Issue.record("an out-of-range value was saved"); return
        }
        #expect(error.message == "temperature must be between 0 and 2.")
    }
}
