import Foundation
import Testing
@testable import AuraKit

/// Chat times and read aloud (chat-read-aloud.md, the user's go 2026-12-21).
@MainActor
struct ReadAloudTests {
    private func items(_ n: Int) -> [ChatStore.Item] {
        (1...n).map { ChatStore.Item(role: $0 % 2 == 1 ? .user : .aura, text: "Message \($0).") }
    }

    // MARK: time

    @Test func timeIsReadFromTheServerAndAMessageWithoutOneShowsNone() {
        let date = ChatTime.parse("2026-12-21T23:46:13Z")
        #expect(date == Date(timeIntervalSince1970: 1_797_896_773))
        #expect(ChatTime.parse("not a time") == nil)
        let info = ConversationInfo(messages: [.init(role: "user", text: "Hi", time: "2026-12-21T23:46:13Z"),
                                               .init(role: "aura", text: "Hello.")], pending: nil, recoveryNote: nil)
        let store = ChatStore()
        store.show(info)
        #expect(store.items.map(\.time) == [date, nil])
    }

    @Test func timeShowsTheHourTodayAndTheDayBefore() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/Denver")!
        let locale = Locale(identifier: "en_US")
        let now = ChatTime.parse("2026-12-21T23:46:13Z")!  // 4:46 PM in Denver; macOS puts a narrow space before PM
        #expect(ChatTime.label(now, now: now, calendar: calendar, locale: locale) == "4:46\u{202F}PM")
        let earlier = now.addingTimeInterval(-86_400)
        #expect(ChatTime.label(earlier, now: now, calendar: calendar, locale: locale) == "Dec 20 at 4:46\u{202F}PM")
    }

    @Test func timeANewMessageIsStampedWhenItAppears() {
        let before = Date()
        #expect((ChatStore.Item(role: .user, text: "Hi").time ?? .distantPast) >= before)
    }

    // MARK: read

    @Test func readEachMessageSaysWhoSaidItAndSkipsStatusLines() {
        let shown = [ChatStore.Item(role: .user, text: "Hi"), ChatStore.Item(role: .status, text: "[Tool: X] Reading…"),
                     ChatStore.Item(role: .aura, text: "**Hello.**\n\n```\ncode\n```")]
        #expect(shown.compactMap(ReadAloud.spoken) == ["You said: Hi.", "Aura said: Hello. I've put the code in the chat."])
    }

    @Test func readACardIsItsSpokenApprovalSentence() {
        let card = ChatStore.Item(role: .approval, text: "", actions: [PendingAction(tool: "run_python", description: "")])
        #expect(ReadAloud.spoken(card) == "A card: I'm preparing to run a Python script in the sandbox, and I need your approval.")
    }

    @Test func readSpeaksEvenWithSpokenRepliesOffAndStops() {
        let engine = FakeEngine()
        var profile = VoiceProfile()
        profile.speak = false
        let speech = SpeechController(engine: engine, profile: profile)
        speech.read(["You said: Hi. How are you?", "Aura said: Fine."], id: "x")
        #expect(engine.spoken == ["You said: Hi.", "How are you?", "Aura said: Fine."] && speech.reading == "x")
        speech.stop()
        #expect(speech.reading == nil)
    }

    // MARK: range

    @Test func rangeEachChoiceReadsTheRightMessages() {
        #expect(ReadAloud.Range.whole.indices(10) == 0..<10)
        #expect(ReadAloud.Range.fromMiddle.indices(10) == 5..<10)
        #expect(ReadAloud.Range.fromMiddle.indices(7) == 3..<7)
        #expect(ReadAloud.Range.first(5).indices(10) == 0..<5)
        #expect(ReadAloud.Range.last(5).indices(10) == 5..<10)
        #expect(ReadAloud.Range.last(5).indices(3) == 0..<3)
        #expect(ReadAloud.Range.from(8).indices(10) == 8..<10)
        #expect(ReadAloud.Range.from(12).indices(10) == 10..<10)
    }

    @Test func rangeTheStoreReadsTheLastFiveMessagesSkippingStatus() {
        let engine = FakeEngine(), store = ChatStore()
        store.speech = SpeechController(engine: engine)
        store.items = items(8) + [ChatStore.Item(role: .status, text: "x")]
        store.readAloud(.last(5))
        #expect(engine.spoken.first == "Aura said: Message 4." && engine.spoken.last == "Aura said: Message 8.")
        #expect(engine.spoken.count == 5)
    }

    @Test func rangeASavedChatIsReadWithoutOpeningIt() async {
        let engine = FakeEngine(), store = ChatStore(), fake = FakeTransport()
        fake.savedMessages = ["old1": [.init(role: "user", text: "Hi"), .init(role: "aura", text: "Hello.")]]
        store.transport = fake
        store.speech = SpeechController(engine: engine)
        await store.readSavedChat("old1", .whole)
        #expect(engine.spoken == ["You said: Hi.", "Aura said: Hello."] && store.items.isEmpty)
        #expect(fake.openedChats.isEmpty)
    }
}

/// Fixes from the code review (2026-12-21).
@MainActor
struct ReadAloudReviewTests {
    @Test func timeARestoredCardHasNoTimeRatherThanTheReloads() {
        let store = ChatStore()
        store.show(ConversationInfo(messages: [], pending: PendingApproval(approvalId: "a", actions: [PendingAction(tool: "run_python", description: "")]),
                                    recoveryNote: nil))
        #expect(store.items.map(\.time) == [nil])
    }

    @Test func readAReplyStreamingMeanwhileDoesntMixIn() {
        let engine = FakeEngine()
        var profile = VoiceProfile()
        profile.speak = true
        let speech = SpeechController(engine: engine, profile: profile)
        speech.read(["You said: Hi."], id: "chat")
        speech.beginReply()
        speech.reply("A new reply. Second sentence.", final: true)
        speech.announce("Running a tool...")
        #expect(engine.spoken == ["You said: Hi."])
    }

    @Test func readTheMenuCheckReadsNoText() {
        #expect(ReadAloud.mayRead(ChatStore.Item(role: .aura, text: "Hi")))
        #expect(!ReadAloud.mayRead(ChatStore.Item(role: .aura, text: "  ")))
        #expect(!ReadAloud.mayRead(ChatStore.Item(role: .status, text: "x")))
    }
}
