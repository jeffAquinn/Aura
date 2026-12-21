import Foundation
import Observation

/// A concept in the Concept Ledger (reflective-synthesis.md): what a solved problem taught, proposed by Aura and
/// used in a later complex task only after the user approved it.
public struct ConceptEntry: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let name: String
    public let why: String
    public let how: String
    public var practices: [String] = []
    public var conflicts: String = ""
    public var cases: [String] = []
    public let state: String  // proposed, approved, dropped, retired
    public var refines: String = ""
    public var created: String = ""

    public init(id: String, name: String, why: String, how: String, practices: [String] = [], conflicts: String = "",
                cases: [String] = [], state: String, refines: String = "", created: String = "") {
        self.id = id
        self.name = name
        self.why = why
        self.how = how
        self.practices = practices
        self.conflicts = conflicts
        self.cases = cases
        self.state = state
        self.refines = refines
        self.created = created
    }

    public var note: String {
        if state == "approved" {
            return "In use · \(cases.count) case\(cases.count == 1 ? "" : "s")"
        }
        let replaces = refines.isEmpty ? "" : " · would replace \(refines)"
        let day = created.isEmpty ? "" : " · \(created.prefix(10))"
        return "Waiting for you\(replaces)\(day)"
    }
}

/// GET /v1/concepts.
public struct ConceptList: Decodable, Sendable, Equatable {
    public let pending: [ConceptEntry]
    public let approved: [ConceptEntry]

    public init(pending: [ConceptEntry] = [], approved: [ConceptEntry] = []) {
        self.pending = pending
        self.approved = approved
    }
}

/// The user's decisions on a concept. Only these change one; the server checks which fits its state.
public enum ConceptAction: String, Sendable, Encodable {
    case approve, edit, drop, retire
}

/// The fields the user changed; the others stay as they are.
public struct ConceptEdits: Encodable, Sendable, Equatable {
    public var name: String?
    public var why: String?
    public var how: String?
    public var practices: [String]?
    public var conflicts: String?

    public init(name: String? = nil, why: String? = nil, how: String? = nil, practices: [String]? = nil, conflicts: String? = nil) {
        self.name = name
        self.why = why
        self.how = how
        self.practices = practices
        self.conflicts = conflicts
    }
}

@MainActor
@Observable
public final class ConceptStore {
    public internal(set) var list = ConceptList()
    public internal(set) var error: String?
    public var transport: (any AuraTransport)?

    public init() {}

    public var isEmpty: Bool { list.pending.isEmpty && list.approved.isEmpty }

    public var title: String { "Concept Ledger (\(list.pending.count) waiting for you, \(list.approved.count) in use)" }

    public func load() async {
        guard let transport else { return }
        do {
            list = try await transport.concepts()
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// True once the server took the decision.
    @discardableResult
    public func decide(_ id: String, _ action: ConceptAction, edits: ConceptEdits? = nil) async -> Bool {
        guard let transport else { return false }
        do {
            try await transport.decideConcept(id, action, edits: edits)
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
