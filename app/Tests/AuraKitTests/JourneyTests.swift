import Foundation
import Testing
@testable import AuraKit

/// Stage J, ticket J6: the project beside the chat. The app's part is to show what the server
/// says, to mark each thing that works by what shows it, and never to call anything working that a
/// check or a written file doesn't show.
private final class JourneyTransport: AuraTransport, @unchecked Sendable {
    var answer: Result<Journey?, Error> = .success(nil)
    private(set) var asked = 0
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    var current = "chat-a"
    func chats() async throws -> SavedChats { SavedChats(current: current, chats: []) }
    func journey() async throws -> Journey? {
        asked += 1
        return try answer.get()
    }
}

@MainActor
@Suite struct JourneyTests {
    private static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    /// As `GET /v1/creations/current` answers (tests/test_journey_route.py).
    private static let served = """
    {"creation": {"id": "c-0a1b2c3d4e5f", "held": false, "name": "The farm book", "mode": "learn", "state": "active",
      "decided": [{"number": 1, "text": "For ages 8 to 12", "at": "2026-12-31T21:14:10+00:00", "local": false, "changed": false},
                  {"number": 3, "text": "The clinic letter goes in chapter nine", "at": "2026-12-31T21:20:00+00:00", "local": true, "changed": true}],
      "works": [{"text": "You can walk through five rooms", "at": "t", "local": false, "evidence": "check", "ref": "abc1234def", "file": ""},
                {"text": "The combat part is in", "at": "t", "local": false, "evidence": "shipped", "ref": "def5678abc", "file": ""},
                {"text": "Chapter one is drafted", "at": "t", "local": true, "evidence": "file", "ref": "Books/ch1.md", "file": "as written"},
                {"text": "Chapter two is drafted", "at": "t", "local": false, "evidence": "file", "ref": "Books/ch2.md", "file": "changed"},
                {"text": "Chapter three is drafted", "at": "t", "local": false, "evidence": "file", "ref": "Books/ch3.md", "file": "gone"},
                {"text": "The outline is settled", "at": "t", "local": false, "evidence": "said", "ref": "", "file": ""}],
      "works_before": 2, "next": "Write in the file, or tell me in chat?"}}
    """

    private func decoded(_ text: String = JourneyTests.served) throws -> Journey? {
        try Self.decoder.decode(JourneyReply.self, from: Data(text.utf8)).creation
    }

    @Test func theServersAnswerIsReadWhole() throws {
        let journey = try #require(try decoded())
        #expect(journey.id == "c-0a1b2c3d4e5f" && journey.name == "The farm book" && !journey.held)
        #expect(journey.mode == "learn" && journey.modeWords == "Learning as we go")
        #expect(journey.decided.map(\.number) == [1, 3])  // a decision keeps its number: a gap is not renumbered
        #expect(journey.decided[1].local && journey.decided[1].changed && !journey.decided[0].local)
        #expect(journey.works.count == 6 && journey.worksBefore == 2)
        #expect(journey.next == "Write in the file, or tell me in chat?")
        #expect(journey.title == "The farm book")
    }

    @Test func noProjectIsNone() throws {
        #expect(try decoded("{\"creation\": null}") == nil)
    }

    @Test func eachThingThatWorksIsMarkedByWhatShowsIt() throws {
        let works = try #require(try decoded()).works
        #expect(works.map(\.mark) == ["Works", "Shipped, not checked", "Written", "Written, changed since",
                                      "Written, no longer there", "Aura says"])
        // Only a passed check, or a file as it was written, is shown as working.
        #expect(works.map(\.shown) == [true, false, true, false, false, false])
        #expect(works.map(\.detail) == ["abc1234", "def5678", "Books/ch1.md", "Books/ch2.md", "Books/ch3.md", ""])
    }

    @Test func anEvidenceTheAppDoesntKnowIsNeverShownAsWorking() {
        // A newer server may send a kind this app has no word for: it reads as what Aura says, and no more.
        let unknown = Journey.Working(text: "It runs", evidence: "verified-by-magic", ref: "x")
        #expect(unknown.mark == "Aura says" && !unknown.shown && unknown.detail.isEmpty)
        let file = Journey.Working(text: "A file", evidence: "file", ref: "a.md", file: "")
        #expect(file.mark == "Written, no longer there" && !file.shown)
    }

    @Test func theAnswerToTheFirstQuestionIsSaidInWords() {
        #expect(Journey(id: "c", name: "x", mode: "make").modeWords == "Just making it")
        #expect(Journey(id: "c", name: "x", mode: nil).modeWords == "Not chosen yet")
        #expect(Journey(id: "c", name: "x", mode: "teach").modeWords == "Not chosen yet")
    }

    @Test func aHeldProjectShowsNoNameAndNoEntries() throws {
        let held = try #require(try decoded("""
        {"creation": {"id": "c-1", "held": true, "name": "", "mode": null, "state": "active", "decided": [], "works": [],
                      "works_before": 0, "next": ""}}
        """))
        #expect(held.held && held.title == "This project is on hold" && held.decided.isEmpty && held.works.isEmpty)
    }

    @Test func aFieldAnOlderServerLeavesOutHasItsDefault() throws {
        let bare = try #require(try decoded("{\"creation\": {\"id\": \"c-1\"}}"))
        #expect(!bare.held && bare.name.isEmpty && bare.title == "Your project" && bare.decided.isEmpty && bare.worksBefore == 0)
    }

    @Test func theStoreShowsWhatTheServerSaysAndKeepsItWhenAReadFails() async {
        let transport = JourneyTransport()
        let store = ChatStore(items: [])
        store.transport = transport
        await store.loadJourney()
        #expect(store.journey == nil && transport.asked == 1)
        transport.answer = .success(Journey(id: "c-1", name: "Dungeon", mode: "make"))
        await store.loadJourney()
        #expect(store.journey?.name == "Dungeon")
        transport.answer = .failure(URLError(.timedOut))  // the server was busy: the panel doesn't blink away
        await store.loadJourney()
        #expect(store.journey?.name == "Dungeon")
        transport.answer = .success(nil)  // the chat has no project any more
        await store.loadJourney()
        #expect(store.journey == nil)
    }

    @Test func anotherChatsProjectIsNeverShownBesideThisOne() async {
        // Aura's ruling D on packet 39: the panel may hold entries that stay on this Mac. When the open
        // chat changes it is cleared before the server is asked, so a read that fails shows nothing of
        // the chat before.
        let transport = JourneyTransport()
        let store = ChatStore(items: [])
        store.transport = transport
        await store.loadChats()
        transport.answer = .success(Journey(id: "c-1", name: "The farm book", mode: "learn"))
        await store.loadJourney()
        #expect(store.journey?.name == "The farm book")
        transport.current = "chat-b"
        await store.loadChats()
        transport.answer = .failure(URLError(.timedOut))
        await store.loadJourney()
        #expect(store.journey == nil)
        transport.answer = .success(Journey(id: "c-2", name: "Dungeon", mode: "make"))
        await store.loadJourney()
        #expect(store.journey?.name == "Dungeon")
        transport.answer = .failure(URLError(.timedOut))  // the same chat, and the server busy: it stays
        await store.loadJourney()
        #expect(store.journey?.name == "Dungeon")
    }

    @Test func aStartWithAConfirmedBlueprintNamesItsChatAndOneWithoutDoesnt() throws {
        func sent(_ start: HOLStart) throws -> [String: Any] {
            try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(start)) as? [String: Any])
        }
        let model = ModelChoice(provider: "ollama", model: "qwen")
        let launch = try NeoSessionLaunch(engine: "claude", decision: .launched)
        let blueprint = NeoBlueprint(kind: "Build", goal: "Build wc.py", tasks: ["Write the test"], skills: ["implement_spec"])
        let with = try sent(HOLStart(snapshot: "s", model: model, effort: nil, launch: launch, blueprint: blueprint,
                                     conversation: "chat-1"))
        #expect(with["conversation"] as? String == "chat-1")
        let without = try sent(HOLStart(snapshot: "s", model: model, effort: nil, launch: launch, conversation: "chat-1"))
        #expect(without["conversation"] == nil)  // no blueprint, no project: the chat isn't named
        #expect(try sent(HOLStart(snapshot: "s", model: model, effort: nil))["conversation"] == nil)
    }
}
