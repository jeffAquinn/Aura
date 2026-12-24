import Foundation
import Testing
@testable import AuraKit

private final class FakePermissions: AuraTransport, @unchecked Sendable {
    var list: PermissionList
    var sent: [[PermissionChange]] = []
    var resets: [String] = []
    var refusal: AuraClientError?

    init(_ list: PermissionList) { self.list = list }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }

    func permissions() async throws -> PermissionList {
        if let refusal { throw refusal }
        return list
    }

    func changePermissions(_ changes: [PermissionChange]) async throws -> PermissionList {
        sent.append(changes)
        if let refusal { throw refusal }
        for change in changes { list = list.with(change.capability, set: change.setting) }
        return list
    }

    func resetPermissions(_ scope: String) async throws -> PermissionList {
        resets.append(scope)
        if let refusal { throw refusal }
        for family in list.families where scope == "all" || family.family == scope {
            for row in family.rows { list = list.with(row.capability, set: row.usual) }
        }
        return list
    }
}

/// The Permissions page's model (Sprint 7, phase 1; permissions-design.md): what the server sends,
/// what the page may offer, and what a change or a refusal does to it.
@MainActor @Suite struct PermissionsTests {
    private static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private static let json = #"""
    {"state": "ok", "held": false, "note": "Changes apply from Aura's next turn.", "families": [
      {"family": "Files", "summary": "list, read, write, create and delete files and folders in the vault", "rows": [
        {"capability": "read_file", "setting": "allowed", "default": "allowed", "choices": ["off", "ask", "allowed"], "floor": "none", "locked": "", "owner": "core"},
        {"capability": "write_file", "setting": "ask", "default": "ask", "choices": ["off", "ask"], "floor": "ask", "locked": "It writes, sends, creates, deletes or runs something, so it always asks first.", "owner": "core"}]},
      {"family": "Skills", "summary": "run an installed skill (Workshop lists them)", "rows": [
        {"capability": "skill_pdf_text", "setting": "allowed", "default": "allowed", "choices": ["allowed"], "floor": "none", "locked": "A skill is enabled, disabled and audited in the Workshop.", "owner": "skill"}]},
      {"family": "Capabilities", "summary": "Aura's own tools", "rows": [
        {"capability": "find_capabilities", "setting": "allowed", "default": "allowed", "choices": ["allowed"], "floor": "none", "locked": "It is how Aura finds her other capabilities, so it stays on.", "owner": "core"}]}]}
    """#

    private static func sample() throws -> PermissionList {
        try decoder.decode(PermissionList.self, from: Data(json.utf8))
    }

    @Test func theListIsReadAsTheServerSendsIt() throws {
        let list = try Self.sample()
        #expect(list.families.map(\.family) == ["Files", "Skills", "Capabilities"] && list.state == "ok" && !list.held)
        let read = list.families[0].rows[0], write = list.families[0].rows[1], skill = list.families[1].rows[0]
        #expect(read.capability == "read_file" && read.setting == "allowed" && read.usual == "allowed" && !read.isLocked)
        #expect(read.choices == ["off", "ask", "allowed"] && write.choices == ["off", "ask"])
        #expect(write.isLocked && write.locked.contains("always asks first") && !write.isFixed)
        #expect(skill.isSkill && skill.isFixed && list.families[2].rows[0].isFixed)
        #expect(PermissionList.label("off") == "Off" && PermissionList.label("ask") == "Ask" && PermissionList.label("allowed") == "Allowed")
    }

    @Test func theSummarySaysWhatTheUserTightened() throws {
        var list = try Self.sample()
        #expect(list.summary == "Everything is at its default." && list.changedCount == 0)
        list = list.with("read_file", set: "ask")
        #expect(list.summary == "1 asks first by your setting.")
        list = list.with("write_file", set: "off").with("read_file", set: "off")
        #expect(list.summary == "2 turned off." && list.changedCount == 2 && list.families[0].changedCount == 2)
        list = list.with("read_file", set: "ask")
        #expect(list.summary == "1 turned off, 1 asks first by your setting.")
        var lost = list
        lost.state = "unreadable"
        #expect(lost.summary.hasPrefix("Your settings couldn't be read"))
        // A family of a connected account links to Connections; Aura's own families don't.
        let slack = PermissionList.Family(family: "Slack", rows: [
            .init(capability: "slack_read", setting: "allowed", usual: "allowed", choices: ["off", "ask", "allowed"], owner: "connection")])
        #expect(slack.isAccount && !list.families.contains(where: \.isAccount))
        var restored = list
        restored.state = "restored"
        #expect(restored.summary == "Your settings file couldn't be read, so the last saved version is in use. 1 turned off, 1 asks first by your setting.")
    }

    @Test func loadingShowsTheListOrSaysWhyNot() async throws {
        let transport = FakePermissions(try Self.sample())
        var server: FakePermissions?
        let store = PermissionStore(transport: { server })
        await store.load()
        #expect(!store.loaded && store.error == nil && store.isOffline)  // no server yet: nothing to show, nothing to say
        server = transport  // the server started, or restarted: the store asks for it at each use
        await store.load()
        #expect(!store.isOffline)
        #expect(store.loaded && store.list.families.count == 3 && store.error == nil)
        transport.refusal = .http(status: 503, message: "The server is starting.")
        await store.load()
        #expect(store.error == "The server is starting." && store.list.families.count == 3)  // what was shown stays
    }

    @Test func aChangeIsSentAndTheServersAnswerIsShown() async throws {
        let transport = FakePermissions(try Self.sample())
        let store = PermissionStore(transport: { transport })
        await store.load()
        await store.set("read_file", to: "off")
        #expect(transport.sent == [[PermissionChange(capability: "read_file", setting: "off")]])
        #expect(store.list.families[0].rows[0].setting == "off" && store.error == nil && !store.busy)
        await store.set("read_file", to: "off")  // already so: nothing is sent
        #expect(transport.sent.count == 1)
    }

    @Test func aChoiceTheRowDoesntOfferIsNeverSent() async throws {
        let transport = FakePermissions(try Self.sample())
        let store = PermissionStore(transport: { transport })
        await store.load()
        await store.set("write_file", to: "allowed")  // a floor: the page doesn't offer it, and the store doesn't send it
        await store.set("skill_pdf_text", to: "off")
        await store.set("find_capabilities", to: "off")
        await store.set("no_such_tool", to: "off")
        #expect(transport.sent.isEmpty && store.list == transport.list)
    }

    @Test func aRefusalShowsTheServersWordsAndChangesNothing() async throws {
        let transport = FakePermissions(try Self.sample())
        let store = PermissionStore(transport: { transport })
        await store.load()
        transport.refusal = .http(status: 409, message: "A security hold is active. A setting can be tightened now, and loosened again once the hold is released.")
        await store.set("read_file", to: "off")
        #expect(store.error?.hasPrefix("A security hold is active.") == true)
        #expect(store.list.families[0].rows[0].setting == "allowed" && !store.busy)
        transport.refusal = .badResponse  // an answer that can't be read
        await store.set("read_file", to: "ask")
        #expect(store.error == "The setting couldn't be changed. Nothing was changed.")
        transport.refusal = nil
        await store.set("read_file", to: "ask")
        #expect(store.error == nil && store.list.families[0].rows[0].setting == "ask")  // the next success clears it
    }

    @Test func resetSendsAFamilyOrEverything() async throws {
        let transport = FakePermissions(try Self.sample().with("read_file", set: "off").with("write_file", set: "off"))
        let store = PermissionStore(transport: { transport })
        await store.load()
        await store.reset("Files")
        #expect(transport.resets == ["Files"] && store.list.changedCount == 0)
        await store.reset(nil)
        #expect(transport.resets == ["Files", "all"])
    }

    @Test func theChangeIsWrittenAsTheServerReadsIt() throws {
        struct Body: Encodable { let changes: [PermissionChange] }
        let data = try JSONEncoder().encode(Body(changes: [PermissionChange(capability: "read_file", setting: "off")]))
        let object = try JSONSerialization.jsonObject(with: data) as? [String: [[String: String]]]
        #expect(object == ["changes": [["capability": "read_file", "setting": "off"]]])
    }
}
