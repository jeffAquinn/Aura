import Foundation
import Observation

/// What a finished plan taught (docs: resolution-design.md): proposed by Aura's code from the plan's own
/// record, and used in a later task only after the user approved it.
public struct ResolutionEntry: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let kind: String  // worked, limit
    public let text: String
    public let goal: String
    public let state: String  // proposed, approved, retired, replaced
    public var replacedBy: String? = nil
    public var created: String = ""
    /// The tool or model a limit was met with has changed: it isn't used until the user looks at it.
    public var rests: Bool? = nil

    public init(id: String, kind: String, text: String, goal: String, state: String, replacedBy: String? = nil,
                created: String = "", rests: Bool? = nil) {
        self.id = id
        self.kind = kind
        self.text = text
        self.goal = goal
        self.state = state
        self.replacedBy = replacedBy
        self.created = created
        self.rests = rests
    }

    public var isUsed: Bool { state == "approved" && rests != true }
    public var label: String { kind == "limit" ? "Limit" : "Worked" }
    public var source: String { "From “\(goal)” · \(created.prefix(10))" }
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
