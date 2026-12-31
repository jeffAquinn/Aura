import Foundation
import Testing
@testable import AuraKit

/// `contract/v1/`: the wire format a second client is built against, as recorded examples (the
/// Windows design, section 3; phase W1, T3). The server's tests hold the examples to the server
/// (`tests/test_contract.py`). These hold the Mac app to the same files: every answer is read by
/// the type the app itself reads it with, and every streamed event by the app's own parser. A
/// change to a route then fails here as well as there, before a second app exists.
///
/// The files are read from the repository (SwiftPM takes no resources from outside the package).
/// Nothing in AuraKit changes for this: where an example doesn't decode, the test says so, and the
/// fix is its own piece of work.
struct ContractTests {
    static var folder: URL {
        var url = URL(fileURLWithPath: #filePath)  // app/Tests/AuraKitTests/ContractTests.swift
        for _ in 0..<4 { url.deleteLastPathComponent() }
        return url.appendingPathComponent("contract/v1")
    }

    /// The decoder the app's client uses (`AuraClient.decoder` is private): snake case to camel case.
    static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    struct Example {
        let name: String
        let json: [String: Any]
        var request: [String: Any] { json["request"] as? [String: Any] ?? [:] }
        var response: [String: Any] { json["response"] as? [String: Any] ?? [:] }
        var status: Int { response["status"] as? Int ?? 0 }
        var body: Any? { response["body"] }
        var events: [[String: Any]]? { response["events"] as? [[String: Any]] }
    }

    static func examples() throws -> [Example] {
        let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "json" }.sorted { $0.lastPathComponent < $1.lastPathComponent }
        return try files.map { file in
            let json = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any] ?? [:]
            return Example(name: file.deletingPathExtension().lastPathComponent, json: json)
        }
    }

    static func example(_ name: String) throws -> Example {
        try #require(try examples().first { $0.name == name }, "no example called \(name)")
    }

    /// The words an example writes where a value differs from run to run, each with a value of its
    /// type to put back before decoding. `<id>` stays: it is a string already.
    static var words: [String: Any] {
        ["<seconds>": 1.5, "<number>": 1, "<flag>": true, "<names>": ["a-name"], "<time>": "2026-01-01T00:00:00+00:00", "<text>": "text", "<id>": "<id>"]
    }

    static func filled(_ value: Any) -> Any {
        if let text = value as? String { return words[text] ?? text }
        if let list = value as? [Any] { return list.map(filled) }
        if let fields = value as? [String: Any] { return fields.mapValues(filled) }
        return value
    }

    static func data(_ value: Any) throws -> Data {
        try JSONSerialization.data(withJSONObject: filled(value), options: [.fragmentsAllowed])
    }

    /// Which of the app's types reads each answer the app reads. An example with a 2xx JSON answer
    /// is here, or in `unread` with the reason.
    static let readers: [String: @Sendable (Data) throws -> Any] = [
        "status": { try decoder.decode(SystemStatus.self, from: $0) },
        "permissions-list": { try decoder.decode(PermissionList.self, from: $0) },
        "permissions-change": { try decoder.decode(PermissionList.self, from: $0) },
        "connections-list": { try decoder.decode([ConnectionInfo].self, from: $0) },
        "connection-one": { try decoder.decode(ConnectionInfo.self, from: $0) },
        "connection-disconnect": { try decoder.decode(ConnectionInfo.self, from: $0) },
        "custom-servers-none": { try decoder.decode(CustomServerList.self, from: $0) },
        "custom-servers-review": { try decoder.decode(CustomServerList.self, from: $0) },
        "custom-servers-one": { try decoder.decode(CustomServerList.self, from: $0) },
        "custom-server-add": { try decoder.decode(ConnectionReview.self, from: $0) },
        "custom-server-approved": { try decoder.decode(ConnectionReview.self, from: $0) },
        "models-list": { try decoder.decode(ModelCatalog.self, from: $0) },
        "models-change": { try decoder.decode(ModelCatalog.self, from: $0) },
        "coding-engine-change": { try decoder.decode(ModelCatalog.self, from: $0) },
        "models-unload": { try decoder.decode(Unloaded.self, from: $0) },
        "developers-list": { try decoder.decode(DeveloperInfo.self, from: $0) },
        "developer-model": { try decoder.decode(EngineInfo.self, from: $0) },
        "developer-check-not-signed-in": { try decoder.decode(EngineInfo.self, from: $0) },
        "persona": { try decoder.decode(PersonaInfo.self, from: $0) },
        "persona-reset": { try decoder.decode(PersonaInfo.self, from: $0) },
        "hol-list": { try decoder.decode(HOLOverview.self, from: $0) },
        "hol-start": { try decoder.decode(HOLStarted.self, from: $0) },
        "hol-terminal": { try decoder.decode(HOLTerminalState.self, from: $0) },
        "hol-command": { try decoder.decode(HOLTerminalState.self, from: $0) },
        "hol-message": { try decoder.decode(HOLSaid.self, from: $0) },
        "hol-stop": { try decoder.decode(HOLTerminalState.self, from: $0) },
        // The app reads the waiting card from the conversation's answer, with this type; the route by itself has the same card.
        "approval-waiting": { try decoder.decode(Waiting.self, from: $0) },
        "approval-none-waiting": { try decoder.decode(Waiting.self, from: $0) },
        "stop-nothing-running": { try decoder.decode(Stopped.self, from: $0) },
        "stop-running": { try decoder.decode(Stopped.self, from: $0) },
        "health": { try decoder.decode(Health.self, from: $0) },
        "chat-capacity": { try decoder.decode(ChatInputCapacity.self, from: $0) },
        "conversation": { try decoder.decode(ConversationInfo.self, from: $0) },
        "chat-open": { try decoder.decode(ConversationInfo.self, from: $0) },
        "chat-delete": { try decoder.decode(ConversationInfo.self, from: $0) },
        "chats-list": { try decoder.decode(SavedChats.self, from: $0) },
        "chat-archive": { try decoder.decode(SavedChats.self, from: $0) },
        "chat-messages": { try decoder.decode(ChatMessages.self, from: $0) },
        "sites-none": { try decoder.decode(WebSites.self, from: $0) },
        "sites-one": { try decoder.decode(WebSites.self, from: $0) },
        "searches-none": { try decoder.decode(WebSearches.self, from: $0) },
        "search-waiting": { try decoder.decode(WebSearches.self, from: $0) },
        "messages-none": { try decoder.decode(MessagesPage.self, from: $0) },
        "messages-one": { try decoder.decode(MessagesPage.self, from: $0) },
        "changes-list": { try decoder.decode(ChangesReply.self, from: $0) },
        "change-one": { try decoder.decode(ChangeDetail.self, from: $0) },
        "change-undo": { try decoder.decode(ChangeOutput.self, from: $0) },
        "change-edit": { try decoder.decode(ChangeOutput.self, from: $0) },
    ]
    /// What `AuraClient.changes` reads of the answer, and what an undo or an edit reads of theirs.
    struct ChangesReply: Decodable { let changes: [ChangeRecord] }
    struct ChangeOutput: Decodable { let output: String }
    /// What `AuraClient.chatMessages` reads of the answer.
    struct ChatMessages: Decodable { let messages: [ConversationInfo.Message] }
    struct Waiting: Decodable { let pending: PendingApproval? }
    /// What `AuraClient.unloadModels` reads of the answer.
    struct Unloaded: Decodable { let unloaded: [String] }
    /// The part of Create's state the HOL examples show. The app's own type (`NeoOrchestrationState`)
    /// reads all of it, and the examples leave out its agents, tasks, events and threads, so these
    /// read a start and a message as the app does (`HOLRun`, `HOLMessageResult`) with that part in `neo`.
    struct LeadShown: Decodable { let lead: NeoLeadCard; let budget: NeoBudgetState; let belief: String; let held: Bool; let planOnly: Bool }
    struct HOLStarted: Decodable {
        let session: String, workingDirectory: String, model: ModelChoice, effort: String?, prompt: String
        let output: [String], engine: String?, terminal: HOLTerminalState, neo: LeadShown
    }
    struct HOLSaid: Decodable { let output: [String]; let changes: [HOLChange]; let neo: LeadShown }
    /// What `AuraClient.stopTurn` reads of the answer.
    struct Stopped: Decodable { let stopped: Bool }
    static let unread = [
        "custom-server-removed": "the app reads nothing from this answer: a 2xx is all it needs",
        "conversation-new": "the answer has no body: the status is all there is",
        "site-removed": "the app reads nothing from this answer: a 2xx is all it needs",
        "search-allowed": "the app reads nothing from this answer: a 2xx is all it needs",
        "search-denied": "the app reads nothing from this answer: a 2xx is all it needs",
        "change-flag": "the app reads nothing from this answer: a 2xx is all it needs",
    ]

    /// The fields of an answer that the app's type has no property for, by name, at every level
    /// (`reviews[].created` is `created` in each item of `reviews`). The Windows app is as free to
    /// ignore them. A field the server adds shows up here as a failure until it is either read or
    /// written down.
    static let ignored: [String: Set<String>] = [
        "status": ["activeTurn", "lastFailure", "interruptedAtStart", "recoverable", "recoveryNote"],
        "custom-server-add": ["created", "error", "kind", "origin", "progress"],
        "custom-server-approved": ["created", "error", "kind", "origin", "progress"],
        "custom-servers-review": ["reviews[].created", "reviews[].error", "reviews[].kind", "reviews[].origin", "reviews[].progress"],
        "custom-servers-one": ["servers[].approvedAt"],
        "stop-nothing-running": ["turn"],
        "stop-running": ["turn"],
        // The HOL Terminal shows a Developer's name, readiness and Create's choice; the rest is the Models window's.
        "hol-list": ["developers[].vendor", "developers[].capsCost", "developers[].checkState", "developers[].checkMessage",
                     "developers[].checkedAt", "developers[].model", "developers[].modelLabel", "developers[].effort"],
        "health": ["activeTurn", "lastFailure", "interruptedAtStart", "recoverable", "recoveryNote"],
        "conversation": ["conversation"],
        "chat-open": ["conversation"],
        "chat-delete": ["conversation"],
        "chat-messages": ["id"],
        "changes-list": ["changes[].afterSha256", "changes[].beforeSha256", "changes[].event", "changes[].prev"],
        "change-one": ["change.afterSha256", "change.beforeSha256", "change.event", "change.prev", "earlierExpired"],
    ]
    /// A field the app reads into a property of another name (its coding key says so): not ignored.
    static let renamed = ["families[].rows[].default": "usual"]

    static func camel(_ key: String) -> String {
        let parts = key.split(separator: "_").map(String.init)
        return ([parts.first ?? ""] + parts.dropFirst().map { $0.prefix(1).uppercased() + $0.dropFirst() }).joined()
    }

    /// The JSON's fields that the decoded value has no property for, as paths. It walks the two
    /// together: an object against a struct's stored properties, a list against a list, a map
    /// against a map. A value the app keeps as it came (`JSONValue`, a string, a number) ends the walk.
    static func unread(_ json: Any, _ value: Any, at path: String = "") -> Set<String> {
        var mirror = Mirror(reflecting: value)
        if mirror.displayStyle == .optional {
            guard let some = mirror.children.first?.value else { return [] }
            return unread(json, some, at: path)
        }
        if let list = json as? [Any] {
            guard mirror.displayStyle == .collection || mirror.displayStyle == .set else { return [] }
            return zip(list, mirror.children.map(\.value)).reduce(into: Set<String>()) { $0.formUnion(unread($1.0, $1.1, at: path + "[]")) }
        }
        guard let fields = json as? [String: Any] else { return [] }
        if mirror.displayStyle == .dictionary {
            var out = Set<String>()
            for entry in mirror.children {
                let pair = Mirror(reflecting: entry.value).children.map(\.value)
                if pair.count == 2, let key = pair[0] as? String, let inner = fields[key] { out.formUnion(unread(inner, pair[1], at: path + "{}")) }
            }
            return out
        }
        guard mirror.displayStyle == .struct || mirror.displayStyle == .class else { return [] }
        var has: [String: Any] = [:]
        while true {
            for child in mirror.children { if let label = child.label { has[label] = child.value } }
            guard let parent = mirror.superclassMirror else { break }
            mirror = parent
        }
        var out = Set<String>()
        for (key, inner) in fields {
            let name = camel(key), here = path.isEmpty ? name : path + "." + name
            if let property = has[name] ?? renamed[here].flatMap({ has[$0] }) {
                out.formUnion(unread(inner, property, at: here))
            } else {
                out.insert(here)
            }
        }
        return out
    }

    @Test func everyAnswerTheAppReadsDecodesWithTheAppsOwnType() throws {
        var problems: [String] = []
        for example in try Self.examples() where (200..<300).contains(example.status) && example.events == nil {
            guard let body = example.body else { problems.append("\(example.name): no body"); continue }
            guard let read = Self.readers[example.name] else {
                if Self.unread[example.name] == nil { problems.append("\(example.name): say which of the app's types reads it") }
                continue
            }
            do {
                let found = Self.unread(Self.filled(body), try read(Self.data(body)))
                if found != Self.ignored[example.name, default: []] {
                    problems.append("\(example.name): the app ignores \(found.sorted()), and this test says \(Self.ignored[example.name, default: []].sorted())")
                }
            } catch {
                problems.append("\(example.name): \(error)")
            }
        }
        #expect(problems.isEmpty, "\(problems.joined(separator: "\n"))")
        // No reader is left for an example that is gone.
        let names = Set(try Self.examples().map(\.name))
        #expect(Set(Self.readers.keys).union(Self.unread.keys).isSubset(of: names))
    }

    /// One example's stream through the app's own parser, a line at a time, as the client feeds it.
    /// A recorded event's data line: as the server wrote it where the example keeps that (`wire`),
    /// and otherwise this program's own writing of the recorded JSON.
    static func dataLine(_ event: [String: Any]) throws -> String {
        if let wire = event["wire"] as? String { return wire }
        return String(decoding: try JSONSerialization.data(withJSONObject: try #require(event["data"])), as: UTF8.self)
    }

    static func parsed(_ example: Example) throws -> (events: [AuraEvent?], parser: SSEParser) {
        var parser = SSEParser()
        var out: [AuraEvent?] = []
        for event in example.events ?? [] {
            let name = try #require(event["event"] as? String)
            #expect(parser.feed("event: \(name)") == nil)
            out.append(parser.feed("data: \(try Self.dataLine(event))"))
        }
        return (out, parser)
    }

    @Test func everyStreamedEventIsOneTheAppsParserKnows() throws {
        let streams = try Self.examples().filter { $0.events != nil }
        #expect(streams.count >= 8)
        for example in streams {
            #expect((example.response["content_type"] as? String)?.hasPrefix("text/event-stream") == true, "\(example.name)")
            let events = try Self.parsed(example).events
            #expect(!events.contains { $0 == nil }, "\(example.name): an event the app would drop")
            #expect(events.last == .done, "\(example.name): a stream ends with done")
        }
        // The keep-alive comment the server sends while a step runs is no event, here as in the contract.
        var parser = SSEParser()
        #expect(parser.feed(": working") == nil && parser.feed("") == nil)
        #expect(try Self.parsed(Self.example("chat-turn")).events == [
            .model(ModelChoice(provider: "ollama", model: "example-model")), .thinking, .text("Hello.\nSecond line."), .done,
        ])
        #expect(try Self.parsed(Self.example("approval-allowed")).events == [
            .thinking, .status("[Tool: File_System_Tool] Creating folder 'Project Aura'..."), .text("Created it."), .done,
        ])
    }

    /// A turn that fails, one that is stopped, and a plan's two cards (Aura's review of packet 8):
    /// each is read by the app's own parser, with nothing dropped.
    @Test func aFailedTurnAStoppedTurnAndAPlansCardsAreRead() throws {
        let model = AuraEvent.model(ModelChoice(provider: "ollama", model: "example-model"))
        #expect(try Self.parsed(Self.example("chat-failed")).events == [
            model, .thinking, .error("Something went wrong while Aura was working. Please try again."), .done,
        ])
        #expect(try Self.parsed(Self.example("chat-stopped")).events == [model, .thinking, .stopped(partial: false), .done])
        #expect(try Self.decoder.decode(Stopped.self, from: Self.data(try #require(Self.example("stop-running").body))).stopped)
        // A stop names the turn it stops, as the app's own does (AuraClient.stopTurn).
        #expect((try Self.example("stop-running").request["body"] as? [String: Any])?["turn_id"] as? String == "<id>")

        let asks = try Self.parsed(Self.example("plan-card"))
        guard case let .approval(plans)? = asks.events[2] else { Issue.record("the third event is the plan's card"); return }
        let plan = try #require(plans.first?.plan)
        #expect(plans.count == 1 && plans[0].tool == "make_plan" && plans[0].approvalID == "<id>" && plans[0].step == nil)
        #expect(plan.goal == "Write a note on tides" && plan.steps.map(\.id) == ["s1", "s2"] && plan.replaces == nil)
        #expect(plan.steps[1].tool == "write_file" && plan.steps[1].after == ["s1"] && plan.steps[1].doneWhen == "saved")
        // A plan's card is answered as any card is, and Deny is the answer when the person gives none.
        #expect((try Self.example("plan-card").json["client"] as? [String: Any])?["default"] as? String == "deny")

        let serves = try Self.parsed(Self.example("plan-step-card"))
        guard case let .approval(steps)? = serves.events[3] else { Issue.record("the fourth event is the step's card"); return }
        #expect(steps.count == 1 && steps[0].tool == "write_file" && steps[0].plan == nil && steps[0].approvalID == "<id>")
        #expect(steps[0].step == PlanStepRef(plan: "<id>", goal: "Write a note on tides", step: "s2", index: 2, total: 2, does: "Save the note"))
    }

    /// The bytes of a stream, to put through Apple's line reader, which the app read with before.
    struct Wire: AsyncSequence {
        typealias Element = UInt8
        let bytes: [UInt8]
        struct Iterator: AsyncIteratorProtocol {
            var at = 0
            let bytes: [UInt8]
            mutating func next() async -> UInt8? {
                guard at < bytes.count else { return nil }
                defer { at += 1 }
                return bytes[at]
            }
        }
        func makeAsyncIterator() -> Iterator { Iterator(bytes: bytes) }
    }

    /// A stream as the app reads it: cut at line feeds alone (`StreamLines`), then the app's parser.
    static func read(_ stream: String) -> [AuraEvent] {
        var parser = SSEParser(), lines = StreamLines()
        return stream.utf8.compactMap { lines.take($0) }.compactMap { line in
            if case let .text(text) = line { return parser.feed(text) }
            return parser.unreadable()
        }
    }

    /// The same stream as Apple's line reader cuts it, which the app read with until 2026-12-26.
    static func readByApplesLines(_ stream: String) async throws -> [AuraEvent] {
        var parser = SSEParser()
        var events: [AuraEvent] = []
        for try await line in Wire(bytes: Array(stream.utf8)).lines {
            if let event = parser.feed(line) { events.append(event) }
        }
        return events
    }

    /// The server writes U+0085, U+2028 and U+2029 escaped (`sse`, 2026-12-26). Apple's line reader
    /// takes each for the end of a line, so one written raw cut a reply's event in two: the piece was
    /// lost, and the words after it were read as lines of the stream. The app now cuts its streams at
    /// line feeds alone (`StreamLines`), so it reads the reply whole either way.
    @Test func aReplyWithACharacterThatEndsALineToTheAppsReaderIsReadWhole() async throws {
        let whole = "one\u{2028}two\u{2029}three\u{85}four"
        // As the server writes it: the three escaped. One reply, with every character, and the end.
        let sent = "event: text\ndata: {\"text\": \"one\\u2028two\\u2029three\\u0085four\"}\n\nevent: done\ndata: {}\n\n"
        #expect(Self.read(sent) == [.text(whole), .done])
        #expect(try await Self.readByApplesLines(sent) == [.text(whole), .done])  // whole to any reader of lines
        // The same reply with the three written raw, as the server wrote them before. This is why it
        // escapes them: Apple's reader does not hand the reply on whole. The app's own does.
        let raw = "event: text\ndata: {\"text\": \"\(whole)\"}\n\nevent: done\ndata: {}\n\n"
        #expect(try await Self.readByApplesLines(raw) != [.text(whole), .done])
        #expect(Self.read(raw) == [.text(whole), .done])
        // The keep-alive comment and an empty line are still no event to this reader.
        #expect(Self.read(": working\n\n" + sent) == [.text(whole), .done])
    }

    /// The example the contract keeps for this (`chat-line-ends`): the data lines as the server wrote
    /// them, the three characters escaped. Read from those bytes the reply is whole, by the app's own
    /// reader and by Apple's, which is why the server escapes them.
    @Test func theRecordedReplyWithThoseCharactersIsReadWholeFromTheBytesThatWereSent() async throws {
        let events = try #require(try Self.example("chat-line-ends").events)
        let texts = events.filter { $0["event"] as? String == "text" }
        #expect(!texts.isEmpty && texts.allSatisfy { $0["wire"] is String })
        let said = texts.compactMap { ($0["data"] as? [String: Any])?["text"] as? String }.joined()
        #expect(said == "one\u{2028}two\u{2029}three\u{85}four")
        let sent = try events.map { "event: \(try #require($0["event"] as? String))\ndata: \(try Self.dataLine($0))\n\n" }.joined()
        #expect(!sent.unicodeScalars.contains { [0x2028, 0x2029, 0x85].contains($0.value) })  // written escaped
        func reply(_ read: [AuraEvent]) -> String { read.compactMap { if case let .text(text) = $0 { text } else { nil } }.joined() }
        #expect(reply(Self.read(sent)) == said && Self.read(sent).last == .done)
        #expect(reply(try await Self.readByApplesLines(sent)) == said)
    }

    /// The longest line the app reads is the contract's one number (`[limits]` in core.toml), which is
    /// also the largest card the server raises: a card that waits can always be read.
    @Test func theLongestLineTheAppReadsIsTheContractsNumber() throws {
        let routes = try String(contentsOf: Self.folder.appendingPathComponent("core.toml"), encoding: .utf8)
        let line = try #require(routes.split(separator: "\n").first { $0.hasPrefix("longest_line_bytes") })
        let number = try #require(Int(line.split(separator: "=")[1].trimmingCharacters(in: .whitespaces)))
        #expect(number == StreamLines.longest && number == 16 * 1024 * 1024)
    }

    @Test func aCardBindsItsActionsToItsIdAndDenyIsTheAnswerWhenNoneIsGiven() throws {
        let card = try Self.example("approval-card")
        let (events, parser) = try Self.parsed(card)
        #expect(parser.turnID == "<id>" && parser.approvalID == "<id>")
        guard case let .approval(actions)? = events[2] else { Issue.record("the third event is the card"); return }
        #expect(actions.count == 1 && actions[0].tool == "create_folder" && actions[0].description == "create folder 'Project Aura/'")
        #expect(actions[0].args == ["path": .string("Project Aura")] && actions[0].approvalID == "<id>")

        // The contract's own words for a card, and the app's answers as it encodes them.
        let client = try #require(card.json["client"] as? [String: Any])
        #expect(client["default"] as? String == "deny")
        let answers = try #require(client["answers"] as? [String: [String: Any]])
        // The body the app's client really sends for a card (AuraClient.Answer): the decisions, and
        // the id of the card they answer, so an answer can never approve another card.
        func sent(_ decision: ApprovalDecision) throws -> NSDictionary {
            let body = try JSONEncoder().encode(AuraClient.Answer(approvals: [decision], approval_id: try #require(parser.approvalID)))
            return try #require(try JSONSerialization.jsonObject(with: body) as? NSDictionary)
        }
        let deny: NSDictionary = ["approvals": [false], "approval_id": "<id>"], allow: NSDictionary = ["approvals": [true], "approval_id": "<id>"]
        #expect(try sent(.deny) == deny && (answers["deny"] as NSDictionary?) == deny)
        #expect(try sent(.allow) == allow && (answers["allow"] as NSDictionary?) == allow)
        #expect(try Self.example("approval-denied").request["body"] as? NSDictionary == deny)
        #expect(try Self.example("approval-allowed").request["body"] as? NSDictionary == allow)
        // An answer that names no card is refused by the server (approval-no-id), and the app never
        // sends one: its answer's id is not optional, so the key can't be left out.
        let unnamed = try Self.example("approval-no-id")
        #expect(unnamed.status == 422 && (unnamed.request["body"] as? [String: Any])?["approval_id"] == nil)
        #expect(Mirror(reflecting: AuraClient.Answer(approvals: [true], approval_id: "a-1")).children.contains {
            $0.label == "approval_id" && $0.value is String
        })
        // An answer for another card than the one waiting: refused, with the card that waits now.
        let stale = try Self.example("approval-stale")
        #expect(stale.status == 409 && (stale.body as? [String: Any])?["stale"] as? Bool == true)
        #expect(((stale.body as? [String: Any])?["pending"] as? [String: Any])?["approval_id"] as? String == "<id>")
        // Denied: the fixed line, and nothing else but the turn's start and its end.
        #expect(try Self.parsed(Self.example("approval-denied")).events == [
            .thinking, .text("[Action Denied by User]. I will not perform that action. How else can I help?"), .done,
        ])
    }

    /// A client that has seen no card sends nothing: the stream fails with `noCardID` before any
    /// request is made (a request to this port would fail with a connection error, not this one).
    @Test func anAnswerWithNoCardIsNeverSent() async {
        let client = AuraClient(port: 9, token: "t0ken-for-a-test-that-sends-nothing-at-all")
        for stream in [client.approve([true]), client.approve(decisions: [.allow]), client.approve(decisions: [.deny], approvalID: nil),
                       client.approve(decisions: [.allow], approvalID: "")] {
            do {
                for try await _ in stream {}
                Issue.record("an answer with no card went out")
            } catch {
                #expect(error as? AuraClientError == .noCardID)
            }
        }
        // The chat panel's answer names the card that was pressed or is not sent: it never falls back to the
        // last card this client was shown, which may be another one.
        client.ids.approval = "a-the-last-card-seen"
        for stream in [client.approve(decisions: [.allow], approvalID: nil), client.approve(decisions: [.allow], approvalID: "")] {
            do {
                for try await _ in stream {}
                Issue.record("an answer went out under another card's id")
            } catch {
                #expect(error as? AuraClientError == .noCardID)
            }
        }
        #expect(FriendlyMessage.describe(AuraClientError.noCardID) == AuraClientError.noCardIDWords)
        #expect(AuraClientError.noCardIDWords.contains("nothing was decided"))
    }

    @MainActor @Test func aRefusalIsReadAsItsSentence() throws {
        struct Refusal: Decodable { let error: String }
        let refusals = try Self.examples().filter { !(200..<300).contains($0.status) }
        #expect(refusals.count >= 10)
        for example in refusals {
            // One is the server's own failure, not a refusal: a turn that couldn't be started. It has the same shape.
            #expect(example.name == "approval-not-started" ? example.status == 500 : (400..<500).contains(example.status), "\(example.name)")
            let body = try Self.data(try #require(example.body))
            if example.name == "error-invalid-body" || example.name == "approval-no-id" {
                // A body the route doesn't take has no `error`: the app shows its text as it came (AuraClient.check).
                #expect((try? Self.decoder.decode(Refusal.self, from: body)) == nil)
                #expect(((example.body as? [String: Any])?["detail"] as? [Any])?.isEmpty == false)
            } else {
                #expect(try !Self.decoder.decode(Refusal.self, from: body).error.isEmpty, "\(example.name)")
            }
        }
        #expect(try Self.example("error-no-token").status == 401 && Self.example("error-wrong-host").status == 421)
        #expect(try Self.example("error-not-json").status == 415 && Self.example("error-busy").status == 409)
        // The chat panel takes it for an answer that decided nothing, and asks what waits (ChatStore.showAgain).
        let failed = try Self.example("approval-not-started")
        let said = try Self.decoder.decode(Refusal.self, from: Self.data(try #require(failed.body))).error
        #expect(said.contains("nothing was run") && ChatStore.nothingDecided(AuraClientError.http(status: failed.status, message: said)))
    }

    @Test func theWordsThatStandForValuesAreTheOnesThisTestCanPutBack() throws {
        func strings(_ value: Any) -> [String] {
            if let text = value as? String { return [text] }
            if let list = value as? [Any] { return list.flatMap(strings) }
            if let fields = value as? [String: Any] { return fields.values.flatMap(strings) }
            return []
        }
        for example in try Self.examples() {
            for text in strings(example.json) where text.hasPrefix("<") && text.hasSuffix(">") && !text.contains(" ") {
                #expect(Self.words[text] != nil, "\(example.name): \(text) is a word this test doesn't know")
            }
            let headers = example.request["headers"] as? [String: String] ?? [:]
            #expect(headers["Authorization"] == nil || headers["Authorization"] == "Bearer <token>", "\(example.name)")
        }
    }
}
