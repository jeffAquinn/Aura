import Foundation
import Observation

/// Custom servers (Sprint 7 phase 2a): remote MCP servers the user adds by address in Settings → Connections.
/// Aura audits a server's own list of tools and shows it on a Connection Card; only what the user approves
/// there is ever loaded, and every call of such a tool asks first.
public struct CustomServerList: Decodable, Sendable, Equatable {
    /// "ok", or "unreadable": the saved list can't be read, so no custom server is loaded.
    public var state: String
    public var servers: [CustomServer]
    /// The reviews that are running or waiting on their card.
    public var reviews: [ConnectionReview]

    public init(state: String = "ok", servers: [CustomServer] = [], reviews: [ConnectionReview] = []) {
        self.state = state
        self.servers = servers
        self.reviews = reviews
    }
}

/// One tool definition as a before or an after of a change: only what the page shows of it.
public struct DefinitionText: Decodable, Sendable, Equatable {
    public let name: String?
    public let description: String?
}

/// What differs between what was approved and what the server lists now.
public struct DefinitionChange: Decodable, Sendable, Equatable, Identifiable {
    public let tool: String?
    public let change: String  // changed | gone | new
    public let before: DefinitionText?
    public let after: DefinitionText?
    public var id: String { "\(change):\(tool ?? "")" }

    public var summary: String {
        let name = tool ?? "a tool"
        switch change {
        case "changed": return "\(name) changed"
        case "gone": return "\(name) is gone"
        default: return "\(name) is new"
        }
    }
}

public struct CustomServer: Decodable, Sendable, Equatable, Identifiable {
    public struct Tool: Decodable, Sendable, Equatable {
        public let name: String
        public let description: String
    }

    public let id: String
    public let name: String
    public let url: String
    public let state: String  // approved | paused
    public let why: String
    public let credential: String
    public let tools: [Tool]
    public let changes: [DefinitionChange]

    public var isPaused: Bool { state == "paused" }

    public var summary: String {
        let count = "\(tools.count) tool\(tools.count == 1 ? "" : "s")"
        return isPaused ? "Paused: \(why.isEmpty ? "its tools changed" : why)" : "\(count), each call asks first"
    }
}

/// One argument of a tool, as Aura's model will read it: nothing of a tool's schema reaches the model that
/// the card didn't show.
public struct CardArgument: Decodable, Sendable, Equatable, Identifiable {
    public let name: String
    public let kind: String
    public let required: Bool
    public let description: String
    public let choices: [String]
    public var id: String { name }

    public init(name: String, kind: String = "string", required: Bool = false, description: String = "", choices: [String] = []) {
        self.name = name
        self.kind = kind
        self.required = required
        self.description = description
        self.choices = choices
    }

    /// "query (string, needed): What to find. One of: new, old."
    public var line: String {
        var said = "\(name) (\(kind)\(required ? ", needed" : ""))"
        if !description.isEmpty { said += ": \(description)" }
        if !choices.isEmpty { said += "\(description.isEmpty ? ":" : "") One of: \(choices.joined(separator: ", "))." }
        return said
    }
}

/// One tool of a server as its Connection Card lists it.
public struct CardTool: Decodable, Sendable, Equatable, Identifiable {
    public let name: String
    public let prefixed: String
    /// The server's own words, shown exactly as it sent them.
    public let description: String
    /// What the server says of the tool (read-only, destructive): its claim, not a fact.
    public let claims: [String: String]
    public let available: Bool
    public let why: String
    public let arguments: [CardArgument]
    public var id: String { name }

    private enum CodingKeys: String, CodingKey { case name, prefixed, description, claims, available, why, arguments }

    public init(name: String, prefixed: String = "", description: String = "", claims: [String: String] = [:],
                available: Bool = true, why: String = "", arguments: [CardArgument] = []) {
        self.name = name
        self.prefixed = prefixed.isEmpty ? name : prefixed
        self.description = description
        self.claims = claims
        self.available = available
        self.why = why
        self.arguments = arguments
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        prefixed = try c.decode(String.self, forKey: .prefixed)
        description = try c.decode(String.self, forKey: .description)
        available = try c.decode(Bool.self, forKey: .available)
        why = try c.decode(String.self, forKey: .why)
        arguments = (try? c.decode([CardArgument].self, forKey: .arguments)) ?? []
        // A claim is true, false or a word: shown as text either way.
        var said: [String: String] = [:]
        if let raw = try? c.nestedContainer(keyedBy: AnyKey.self, forKey: .claims) {
            for key in raw.allKeys {
                if let flag = try? raw.decode(Bool.self, forKey: key) { said[key.stringValue] = flag ? "yes" : "no" }
                else if let word = try? raw.decode(String.self, forKey: key) { said[key.stringValue] = word }
            }
        }
        claims = said
    }

    public var claimsLine: String {
        claims.isEmpty ? "" : "The server says: " + claims.sorted { $0.key < $1.key }.map { "\($0.key) \($0.value)" }.joined(separator: ", ")
    }
}

private struct AnyKey: CodingKey {
    var stringValue: String
    var intValue: Int? { nil }
    init?(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { nil }
}

public struct ConnectionCard: Decodable, Sendable, Equatable {
    public let id: String
    public let name: String
    public let url: String
    /// The one host the connection reaches.
    public let host: String
    public let credential: String
    /// How many tools one connection may load.
    public let limit: Int
    public let tools: [CardTool]
    /// For a server approved before: what differs now.
    public let changes: [DefinitionChange]

    public init(id: String, name: String, url: String = "", host: String = "", credential: String = "none", limit: Int = 12,
                tools: [CardTool] = [], changes: [DefinitionChange] = []) {
        self.id = id
        self.name = name
        self.url = url
        self.host = host
        self.credential = credential
        self.limit = limit
        self.tools = tools
        self.changes = changes
    }

    /// Why this choice of tools can't be approved, or nil when it can. Deny needs no choice.
    public func refusal(of chosen: Set<String>, blocked: Bool) -> String? {
        if blocked { return "This server is blocked and can't be approved." }
        if chosen.isEmpty { return "Pick at least one tool." }
        if chosen.count > limit { return "A connection can load \(limit) tools at most." }
        if tools.contains(where: { chosen.contains($0.name) && !$0.available }) { return "One of the tools picked can't be used." }
        if !chosen.isSubset(of: Set(tools.map(\.name))) { return "One of the tools picked isn't on the server's list." }
        return nil
    }
}

/// A review of a server: its audit while it runs, then its card.
public struct ConnectionReview: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    /// The connection's id.
    public let skill: String
    public let stage: String  // auditing | awaiting | deployed | rejected | failed | cancelled
    public let message: String
    public let phase: String?
    public let report: AuditReportInfo?
    public let connection: ConnectionCard?

    public var isRunning: Bool { stage == "auditing" }
    public var isWaiting: Bool { stage == "awaiting" }
    public var isBlocked: Bool { report?.blocked ?? false }
}

/// What the user typed to add a server.
public struct NewCustomServer: Sendable, Equatable {
    public var name = ""
    public var id = ""
    public var url = ""
    public var token = ""

    public init(name: String = "", id: String = "", url: String = "", token: String = "") {
        self.name = name
        self.id = id
        self.url = url
        self.token = token
    }

    /// A short id from a name: lower-case letters and digits, a letter first, sixteen at most.
    public static func suggestedID(from name: String) -> String {
        let plain = name.lowercased().unicodeScalars.filter { ("a"..."z").contains($0) || ("0"..."9").contains($0) }
        let letters = String(String.UnicodeScalarView(plain.drop { !("a"..."z").contains($0) }))
        return String(letters.prefix(16))
    }

    /// What is missing before it can be sent, or nil. The server checks everything again.
    public var problem: String? {
        if name.trimmingCharacters(in: .whitespaces).isEmpty { return "Give it a name." }
        if id.range(of: "^[a-z][a-z0-9]{0,15}$", options: .regularExpression) == nil {
            return "The id is a short lower-case word: a letter, then letters or digits."
        }
        if !url.lowercased().hasPrefix("https://") { return "The address starts with https://." }
        return nil
    }
}

/// The Custom servers section's state. Each action is sent and the server's answer is shown: nothing is
/// assumed to have worked. The token is handed to the server once, to keep in the Keychain, and not kept here.
@MainActor
@Observable
public final class CustomServersStore {
    public internal(set) var list = CustomServerList()
    public internal(set) var loaded = false
    public internal(set) var busy = false
    public internal(set) var error: String?
    /// The review the page is showing: running, on its card, or how it ended.
    public internal(set) var review: ConnectionReview?
    @ObservationIgnored private let transport: () -> (any AuraTransport)?
    @ObservationIgnored private let pause: Duration
    @ObservationIgnored private let tries: Int

    /// `pollEvery` and `tries`: how often and how long a running review is looked at (seven minutes by default).
    public init(transport: @escaping () -> (any AuraTransport)? = { nil }, pollEvery pause: Duration = .milliseconds(700),
                tries: Int = 600) {
        self.transport = transport
        self.pause = pause
        self.tries = tries
    }

    public var isOffline: Bool { transport() == nil }

    public func load() async {
        guard let transport = transport() else { return }
        do {
            list = try await transport.customServers()
            loaded = true
            error = nil
            // A review that was running and that the server no longer lists is gone (Aura restarted): the page
            // must not wait on it for ever. One that waits on its card, or has ended, stays until it is put away.
            if review == nil || review?.isRunning == true { review = list.reviews.first }
        } catch {
            self.error = FriendlyMessage.serverWords(error, else: "The custom servers couldn't be loaded.")
        }
    }

    /// Ask Aura to audit a server. Returns true when the audit started; the card follows in `review`.
    @discardableResult
    public func add(_ new: NewCustomServer) async -> Bool {
        guard let transport = transport(), new.problem == nil else {
            error = new.problem
            return false
        }
        busy = true
        defer { busy = false }
        do {
            review = try await transport.addCustomServer(id: new.id, name: new.name, url: new.url,
                                                         token: new.token.isEmpty ? nil : new.token)
            error = nil
        } catch {
            self.error = FriendlyMessage.serverWords(error, else: "The server couldn't be added. Nothing was added.")
            return false
        }
        await follow()
        return true
    }

    /// Wait for the audit to end: it runs on the server and asks the outside server for its list. If the review
    /// is lost (Aura restarted: a review lives in memory) or doesn't end, the page is given back with the reason.
    func follow() async {
        guard let transport = transport() else { return }
        var left = tries
        while let now = review, now.isRunning, left > 0 {
            left -= 1
            try? await Task.sleep(for: pause)
            do {
                review = try await transport.connectionReview(now.id)
            } catch AuraClientError.http(status: 404, message: _) {
                review = nil
                error = Self.lost
                return
            } catch {
                continue  // a look that failed for another reason is tried again
            }
        }
        if review?.isRunning == true {
            review = nil
            error = Self.unfinished
        }
    }

    public static let lost = "The check was lost when Aura restarted. Nothing was added; check the server again."
    public static let unfinished = "The check didn't finish. Nothing was added; check the server again."

    /// The user's answer on the card. Deny sends no tools.
    public func decide(approve: Bool, tools: Set<String> = []) async {
        guard let transport = transport(), let now = review, now.isWaiting, let card = now.connection else { return }
        if approve, let refusal = card.refusal(of: tools, blocked: now.isBlocked) {
            error = refusal
            return
        }
        busy = true
        defer { busy = false }
        do {
            review = try await transport.decideCustomServer(card.id, task: now.id, approve: approve,
                                                            tools: approve ? tools.sorted() : [])
            error = nil
            await load()
        } catch {
            self.error = FriendlyMessage.serverWords(error, else: "The decision couldn't be sent. Nothing changed.")
        }
    }

    public func remove(_ id: String) async {
        guard let transport = transport() else { return }
        busy = true
        defer { busy = false }
        do {
            try await transport.removeCustomServer(id)
            error = nil
            await load()
        } catch {
            self.error = FriendlyMessage.serverWords(error, else: "The server couldn't be removed. Nothing changed.")
        }
    }

    /// Put the card away once it has been answered or has failed.
    public func dismissReview() {
        if review?.isRunning != true && review?.isWaiting != true { review = nil }
    }
}
