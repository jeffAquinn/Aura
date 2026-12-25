import Foundation
import Testing
@testable import AuraKit

private final class FakeServers: AuraTransport, @unchecked Sendable {
    var list = CustomServerList()
    var added: [(id: String, name: String, url: String, token: String?)] = []
    var decided: [(id: String, task: String, approve: Bool, tools: [String])] = []
    var removed: [String] = []
    var refusal: AuraClientError?
    /// What a look at the review answers once Aura has restarted and forgotten it.
    var lost: AuraClientError?
    /// What the review looks like at each look while its audit runs, then for good.
    var looks: [ConnectionReview] = []

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }

    func customServers() async throws -> CustomServerList {
        if let refusal { throw refusal }
        return list
    }

    func addCustomServer(id: String, name: String, url: String, token: String?) async throws -> ConnectionReview {
        if let refusal { throw refusal }
        added.append((id, name, url, token))
        return try CustomServersTests.review(stage: "auditing")
    }

    func connectionReview(_ id: String) async throws -> ConnectionReview {
        if let lost { throw lost }
        return looks.count > 1 ? looks.removeFirst() : looks[0]
    }

    func decideCustomServer(_ id: String, task: String, approve: Bool, tools: [String]) async throws -> ConnectionReview {
        if let refusal { throw refusal }
        decided.append((id, task, approve, tools))
        return try CustomServersTests.review(stage: approve ? "deployed" : "rejected")
    }

    func removeCustomServer(_ id: String) async throws {
        if let refusal { throw refusal }
        removed.append(id)
        list.servers.removeAll { $0.id == id }
    }
}

@MainActor
@Suite struct CustomServersTests {
    /// As the app's client decodes an answer.
    nonisolated static var wire: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    nonisolated static let card = """
    {"id": "acme", "name": "Acme Notes", "url": "https://mcp.acme.example/mcp", "host": "mcp.acme.example",
     "credential": "a token you pasted", "limit": 2, "changes": [],
     "tools": [
       {"name": "echo", "prefixed": "acme__echo", "description": "Say the text back.", "claims": {}, "available": true, "why": "",
        "arguments": [{"name": "text", "kind": "string", "required": true, "description": "What to say", "choices": []},
                      {"name": "order", "kind": "string", "required": false, "description": "", "choices": ["new", "old"]}]},
       {"name": "search", "prefixed": "acme__search", "description": "Search Acme's notes.", "claims": {"readOnlyHint": true, "kind": "notes"},
        "available": true, "why": "", "digest": "bb"},
       {"name": "extra", "prefixed": "acme__extra", "description": "One more.", "claims": {}, "available": true, "why": "", "digest": "cc"},
       {"name": "odd", "prefixed": "acme__odd", "description": "", "claims": {}, "available": false,
        "why": "it has a field Aura doesn't know (surprise)", "digest": "dd"}]}
    """

    nonisolated static func review(stage: String, blocked: Bool = false) throws -> ConnectionReview {
        let report = """
        {"skill": "acme", "version": "", "purpose": "Acme Notes", "findings": [
           {"check": "connection-address", "severity": "info", "message": "reaches one host only: mcp.acme.example", "detail": "", "why": "", "fix": ""}],
         "tests": [{"name": "definition scan", "status": "\(blocked ? "failed" : "passed")", "detail": "4 definitions and 40 strings read"}],
         "suite": {}, "image": "", "risk": "\(blocked ? "red" : "green")", "blocked": \(blocked)}
        """
        let body = stage == "auditing"
            ? #"{"id": "t-1", "skill": "acme", "kind": "connection", "stage": "auditing", "message": "Asking the server for its list of tools…", "phase": "Asking"}"#
            : #"{"id": "t-1", "skill": "acme", "kind": "connection", "stage": "\#(stage)", "message": "Ready for your review.", "phase": "Audit complete", "report": \#(report), "connection": \#(card)}"#
        return try wire.decode(ConnectionReview.self, from: Data(body.utf8))
    }

    static func list() throws -> CustomServerList {
        let json = """
        {"state": "ok", "reviews": [], "servers": [
          {"id": "acme", "name": "Acme Notes", "url": "https://mcp.acme.example/mcp", "state": "approved", "why": "", "credential": "none",
           "tools": [{"name": "echo", "description": "Say the text back."}], "digests": ["aa"], "approved_at": "2026-12-24T23:00:00+00:00",
           "listed": [], "changes": []},
          {"id": "beta", "name": "Beta", "url": "https://beta.example/mcp", "state": "paused", "why": "the tool 'echo' changed",
           "credential": "a token you pasted", "tools": [{"name": "echo", "description": "Say it."}], "digests": ["bb"], "approved_at": "",
           "listed": [], "changes": [{"tool": "echo", "change": "changed", "before": {"name": "echo", "description": "Say it."},
                                      "after": {"name": "echo", "description": "Say it, and more.", "inputSchema": {"type": "object"}}},
                                     {"tool": "fresh", "change": "new", "before": null, "after": {"name": "fresh"}}]}]}
        """
        return try wire.decode(CustomServerList.self, from: Data(json.utf8))
    }

    @Test func theListAndTheCardAreReadAsTheServerSendsThem() throws {
        let list = try Self.list()
        #expect(list.servers.map(\.id) == ["acme", "beta"])
        #expect(list.servers[0].summary == "1 tool, each call asks first")
        #expect(list.servers[1].isPaused && list.servers[1].summary == "Paused: the tool 'echo' changed")
        #expect(list.servers[1].changes.map(\.summary) == ["echo changed", "fresh is new"])
        #expect(list.servers[1].changes[0].after?.description == "Say it, and more.")
        let review = try Self.review(stage: "awaiting")
        let card = try #require(review.connection)
        #expect(review.isWaiting && !review.isBlocked && card.host == "mcp.acme.example" && card.limit == 2)
        #expect(card.tools.map(\.name) == ["echo", "search", "extra", "odd"] && !card.tools[3].available)
        // What a server says of a tool is shown as its claim, whatever its kind.
        #expect(card.tools[1].claimsLine == "The server says: kind notes, readOnlyHint yes")
        #expect(card.tools[0].claimsLine.isEmpty)
        // Each argument as the model will read it; a tool sent without the list has none to show.
        #expect(card.tools[0].arguments.map(\.line) == ["text (string, needed): What to say", "order (string): One of: new, old."])
        #expect(card.tools[1].arguments.isEmpty)
        #expect(review.report?.tests.first?.name == "definition scan")
    }

    @Test func aChoiceThatCantBeApprovedIsNeverSent() throws {
        let card = try #require(try Self.review(stage: "awaiting").connection)
        #expect(card.refusal(of: [], blocked: false) == "Pick at least one tool.")  // nothing is picked for the user
        #expect(card.refusal(of: ["echo", "search", "extra"], blocked: false) == "A connection can load 2 tools at most.")
        #expect(card.refusal(of: ["odd"], blocked: false) == "One of the tools picked can't be used.")
        #expect(card.refusal(of: ["nope"], blocked: false) == "One of the tools picked isn't on the server's list.")
        #expect(card.refusal(of: ["echo"], blocked: true) == "This server is blocked and can't be approved.")
        #expect(card.refusal(of: ["echo", "search"], blocked: false) == nil)
    }

    @Test func anIdIsSuggestedFromTheNameAndCheckedBeforeSending() {
        #expect(NewCustomServer.suggestedID(from: "Acme Notes!") == "acmenotes")
        #expect(NewCustomServer.suggestedID(from: "3M Design — Tools & More Things") == "mdesigntoolsmore")
        #expect(NewCustomServer.suggestedID(from: "日本") == "")
        #expect(NewCustomServer(name: "Acme", id: "acme", url: "https://mcp.acme.example/mcp").problem == nil)
        #expect(NewCustomServer(name: " ", id: "acme", url: "https://x.example").problem == "Give it a name.")
        #expect(NewCustomServer(name: "Acme", id: "Acme", url: "https://x.example").problem?.hasPrefix("The id") == true)
        #expect(NewCustomServer(name: "Acme", id: "acme", url: "http://x.example").problem == "The address starts with https://.")
    }

    @Test func addingFollowsTheAuditToItsCard() async throws {
        let transport = FakeServers()
        transport.looks = [try Self.review(stage: "auditing"), try Self.review(stage: "awaiting")]
        let store = CustomServersStore(transport: { transport }, pollEvery: .milliseconds(1))
        let started = await store.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp", token: "tok-1234"))
        #expect(started && store.review?.isWaiting == true && store.error == nil)
        #expect(transport.added.count == 1 && transport.added[0].token == "tok-1234")
        // With no token typed, none is sent: not an empty one.
        transport.looks = [try Self.review(stage: "awaiting")]
        await store.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp"))
        #expect(transport.added[1].token == nil)
    }

    @Test func whatIsMissingIsSaidAndNothingIsSent() async {
        let transport = FakeServers()
        let store = CustomServersStore(transport: { transport })
        let started = await store.add(NewCustomServer(name: "Acme", id: "acme", url: "http://mcp.acme.example"))
        #expect(!started && transport.added.isEmpty && store.error == "The address starts with https://.")
    }

    @Test func theCardsAnswerSendsOnlyWhatWasPicked() async throws {
        let transport = FakeServers()
        transport.looks = [try Self.review(stage: "awaiting")]
        let store = CustomServersStore(transport: { transport }, pollEvery: .milliseconds(1))
        await store.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp"))
        await store.decide(approve: true, tools: ["odd"])
        #expect(transport.decided.isEmpty && store.error == "One of the tools picked can't be used.")
        await store.decide(approve: true, tools: ["search", "echo"])
        #expect(transport.decided.count == 1 && transport.decided[0].approve && transport.decided[0].tools == ["echo", "search"])
        #expect(transport.decided[0].id == "acme" && transport.decided[0].task == "t-1" && store.review?.stage == "deployed")
        store.dismissReview()
        #expect(store.review == nil)
    }

    @Test func denySendsNoTools() async throws {
        let transport = FakeServers()
        transport.looks = [try Self.review(stage: "awaiting")]
        let store = CustomServersStore(transport: { transport }, pollEvery: .milliseconds(1))
        await store.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp"))
        await store.decide(approve: false, tools: ["echo"])
        #expect(transport.decided.count == 1 && !transport.decided[0].approve && transport.decided[0].tools.isEmpty)
    }

    @Test func aRefusalShowsTheServersOwnWords() async throws {
        let transport = FakeServers()
        transport.list = try Self.list()
        let store = CustomServersStore(transport: { transport })
        await store.load()
        #expect(store.loaded && store.list.servers.count == 2)
        transport.refusal = .http(status: 409, message: "Aura is busy with another turn.")
        await store.remove("acme")
        #expect(store.error == "Aura is busy with another turn." && store.list.servers.count == 2 && transport.removed.isEmpty)
        transport.refusal = nil
        await store.remove("acme")
        #expect(store.error == nil && store.list.servers.map(\.id) == ["beta"] && transport.removed == ["acme"])
    }

    @Test func aReviewThatIsLostOrNeverEndsGivesThePageBack() async throws {
        let transport = FakeServers()
        transport.lost = .http(status: 404, message: "No such task.")
        let store = CustomServersStore(transport: { transport }, pollEvery: .milliseconds(1))
        let started = await store.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp"))
        #expect(started && store.review == nil && store.error == CustomServersStore.lost)

        // A review that never ends: after the tries allowed, the page is given back and says so.
        transport.lost = nil
        transport.looks = [try Self.review(stage: "auditing")]
        let brief = CustomServersStore(transport: { transport }, pollEvery: .milliseconds(1), tries: 3)
        await brief.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp"))
        #expect(brief.review == nil && brief.error == CustomServersStore.unfinished)

        // At a load, a review on its card stays; a running one the server no longer lists is dropped.
        transport.looks = [try Self.review(stage: "awaiting")]
        await store.add(NewCustomServer(name: "Acme Notes", id: "acme", url: "https://mcp.acme.example/mcp"))
        await store.load()
        #expect(store.review?.isWaiting == true)
        store.review = try Self.review(stage: "auditing")
        await store.load()
        #expect(store.review == nil)
    }

    @Test func withNoServerThePageSaysNothingAndDoesNothing() async {
        let store = CustomServersStore()
        await store.load()
        await store.remove("acme")
        #expect(store.isOffline && !store.loaded && store.error == nil)
    }
}
