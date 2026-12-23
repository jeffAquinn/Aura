import Foundation
import Observation

/// What a finished plan taught (docs: resolution-design.md): proposed by Aura's code from the plan's own
/// record, and used in a later task only after the user approved it. A `finding` comes from a reviewer's
/// BLOCK on a ticket instead (review-findings-memory-design.md): its text starts as the reviewer's reasons,
/// and once approved it goes to Create on later tickets.
public struct ResolutionEntry: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let kind: String  // worked, limit, finding
    public let text: String
    public let goal: String
    public let state: String  // proposed, approved, retired, replaced
    public var replacedBy: String? = nil
    public var created: String = ""
    /// The tool or model a limit was met with has changed: it isn't used until the user looks at it.
    public var rests: Bool? = nil
    /// A finding's ticket (a plan's id for the other kinds), and who and what it is about.
    public var plan: String? = nil
    public var about: String? = nil
    /// The session a finding came from was stopped for good: it is used nowhere.
    public var stopped: Bool? = nil

    public init(id: String, kind: String, text: String, goal: String, state: String, replacedBy: String? = nil,
                created: String = "", rests: Bool? = nil, plan: String? = nil, about: String? = nil, stopped: Bool? = nil) {
        self.id = id
        self.kind = kind
        self.text = text
        self.goal = goal
        self.state = state
        self.replacedBy = replacedBy
        self.created = created
        self.rests = rests
        self.plan = plan
        self.about = about
        self.stopped = stopped
    }

    public var isUsed: Bool { state == "approved" && rests != true && stopped != true }
    public var isFinding: Bool { kind == "finding" }
    public var label: String { isFinding ? "Finding" : kind == "limit" ? "Limit" : "Worked" }
    /// The most characters the entry's one line may have: the server's own limits.
    public var limit: Int { isFinding ? 1_000 : 300 }
    /// Who gave a finding's BLOCK, from `about` ("reviewer:Agent Smith; files:…").
    public var reviewer: String {
        guard let about, about.hasPrefix("reviewer:") else { return "" }
        return about.dropFirst("reviewer:".count).split(separator: ";", maxSplits: 1).first
            .map { $0.trimmingCharacters(in: .whitespaces) } ?? ""
    }
    public var source: String {
        guard isFinding else { return "From “\(goal)” · \(created.prefix(10))" }
        let who = reviewer.isEmpty ? "A reviewer" : reviewer
        return "\(who)'s BLOCK on \(plan ?? "a ticket") “\(goal)” · \(created.prefix(10))"
    }
}

/// GET /v1/resolution.
public struct ResolutionList: Decodable, Sendable, Equatable {
    public let pending: [ResolutionEntry]
    public let entries: [ResolutionEntry]

    public init(pending: [ResolutionEntry] = [], entries: [ResolutionEntry] = []) {
        self.pending = pending
        self.entries = entries
    }
}

/// The user's decisions on an entry. Only these change one; the server checks which fits its state.
public enum ResolutionAction: String, Sendable, Encodable {
    case approve, reject, edit, retire, keep, replace
}

@MainActor
@Observable
public final class ResolutionStore {
    public internal(set) var list = ResolutionList()
    public internal(set) var error: String?
    public var transport: (any AuraTransport)?

    public init() {}

    public var isEmpty: Bool { list.pending.isEmpty && list.entries.isEmpty }

    public var title: String {
        let used = list.entries.filter(\.isUsed).count
        return "What plans taught (\(list.pending.count) waiting for you, \(used) in use)"
    }

    public func load() async {
        guard let transport else { return }
        do {
            list = try await transport.resolution()
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// `text`: the entry's words, changed (approve, edit) or new (replace). True once the server took it.
    @discardableResult
    public func decide(_ id: String, _ action: ResolutionAction, text: String? = nil) async -> Bool {
        guard let transport else { return false }
        do {
            try await transport.decideResolution(id, action, text: text)
        } catch {
            let said = error.localizedDescription
            await load()
            self.error = said
            return false
        }
        await load()
        return true
    }
}
