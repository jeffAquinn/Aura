import Foundation
import Observation

// MARK: - the Trust Ledger in the Observer (T8): agent changes, the user's corrections, Proof of Integrity

/// One agent change (`agent_change`, Trust Ledger B1) as GET /v1/changes lists it.
public struct ChangeRecord: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let ts: String
    public let path: String
    public let kind: String  // created, changed, deleted
    public let actor: String
    public var by: String? = nil  // who approved it: "user", or "neo" himself at his Belief level
    public var session: String? = nil
    public var linesBefore: Int? = nil
    public var linesAfter: Int? = nil
    public var flag: String? = nil  // the user's note, when flagged as wrong
    public var earlierExpired: Bool? = nil  // absent from a single record (GET /v1/changes/{id})
    public var followedBy: String? = nil  // "undone by c-…" / "edited by c-…"

    public init(id: String, ts: String, path: String, kind: String, actor: String, by: String? = nil,
                session: String? = nil, linesBefore: Int? = nil, linesAfter: Int? = nil, flag: String? = nil,
                earlierExpired: Bool? = nil, followedBy: String? = nil) {
        self.id = id
        self.ts = ts
        self.path = path
        self.kind = kind
        self.actor = actor
        self.by = by
        self.session = session
        self.linesBefore = linesBefore
        self.linesAfter = linesAfter
        self.flag = flag
        self.earlierExpired = earlierExpired
        self.followedBy = followedBy
    }

    /// "changed · 3 → 5 lines · by aura" for the row under the path.
    public var summary: String {
        var parts = [kind]
        switch (linesBefore, linesAfter) {
        case let (b?, a?): parts.append("\(b) → \(a) lines")
        case let (nil, a?): parts.append("\(a) lines")
        case let (b?, nil): parts.append("\(b) lines")
        default: break
        }
        parts.append("by \(actor)" + (by == "neo" && actor == "neo" ? " (approved himself)"
                                        : by == "user" && actor != "user" ? ", approved by you" : ""))
        if let session { parts.append(session) }
        return parts.joined(separator: " · ")
    }
}

/// GET /v1/changes/{id}: the record, its earlier content and the file now (nil: binary or absent).
public struct ChangeDetail: Decodable, Sendable, Equatable {
    public let change: ChangeRecord
    public let earlier: String?
    public let current: String?
    public let currentSha256: String?

    public init(change: ChangeRecord, earlier: String?, current: String?, currentSha256: String?) {
        self.change = change
        self.earlier = earlier
        self.current = current
        self.currentSha256 = currentSha256
    }
}

/// One of the user's corrections (Trust Ledger B3), with how many times it has held.
public struct CorrectionInfo: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let text: String
    public let scope: String
    public var fence: String? = nil
    public var retired: Bool = false
    public var held: Int = 0

    public init(id: String, text: String, scope: String, fence: String? = nil, retired: Bool = false, held: Int = 0) {
        self.id = id
        self.text = text
        self.scope = scope
        self.fence = fence
        self.retired = retired
        self.held = held
    }
}

/// GET /v1/activity/integrity (Trust Ledger B4, T4, T5): the audit chain, Neo_Logs, workflow records, change store.
public struct IntegrityReport: Decodable, Sendable, Equatable {
    public struct Break: Decodable, Sendable, Equatable {
        public let line: Int
        public let ts: String
        public let why: String
    }

    public struct Part: Decodable, Sendable, Equatable {
        public let broken: [JSONValue]
    }

    public let intact: Bool
    public var brokenAt: Break? = nil
    public var neoLogs: Part? = nil
    public var ledgers: Part? = nil
    public var changes: Part? = nil

    public init(intact: Bool, brokenAt: Break? = nil, neoLogs: Part? = nil, ledgers: Part? = nil, changes: Part? = nil) {
        self.intact = intact
        self.brokenAt = brokenAt
        self.neoLogs = neoLogs
        self.ledgers = ledgers
        self.changes = changes
    }

    /// The Observer's badge: "Ledger intact", or where it broke.
    public var badge: String {
        if intact { return "Ledger intact" }
        if let b = brokenAt {
            let when = ObserverEvent.clock(b.ts)
            return "Ledger broken at entry \(b.line)" + (when.isEmpty ? "" : " (\(when))")
        }
        let parts = [("Neo_Logs", neoLogs), ("workflow records", ledgers), ("kept changes", changes)]
            .filter { !($0.1?.broken.isEmpty ?? true) }.map(\.0)
        return "Ledger broken: " + (parts.isEmpty ? "see the server" : parts.joined(separator: ", "))
    }
}

/// A line diff of the earlier content against the content now.
public enum ChangeDiff {
    public enum Line: Equatable, Sendable {
        case same(String), removed(String), added(String)
    }

    public static func lines(_ earlier: String?, _ now: String?) -> [Line] {
        let old = split(earlier), new = split(now)
        var removed = Set<Int>(), inserted = Set<Int>()
        for change in new.difference(from: old) {
            switch change {
            case let .remove(offset, _, _): removed.insert(offset)
            case let .insert(offset, _, _): inserted.insert(offset)
            }
        }
        var out: [Line] = []
        var i = 0, j = 0
        while i < old.count || j < new.count {
            if i < old.count, removed.contains(i) {
                out.append(.removed(old[i])); i += 1
            } else if j < new.count, inserted.contains(j) {
                out.append(.added(new[j])); j += 1
            } else if i < old.count, j < new.count {
                out.append(.same(old[i])); i += 1; j += 1
            } else {
                break
            }
        }
        return out
    }

    private static func split(_ text: String?) -> [String] {
        guard let text, !text.isEmpty else { return [] }
        var lines = text.components(separatedBy: "\n")
        if lines.last == "" { lines.removeLast() }
        return lines
    }
}

/// The Changes view's state. Undo, Edit, Flag and Correct are the user's own actions (B2): the server
/// takes them from the app's token only, and refuses Neo's.
@MainActor
@Observable
public final class ChangesStore {
    public internal(set) var changes: [ChangeRecord] = []
    public internal(set) var corrections: [CorrectionInfo] = []
    /// What finished plans taught: shown beside the corrections, with its own errors.
    public let resolution = ResolutionStore()
    /// The Concept Ledger Aura proposes to: shown beside what plans taught.
    public let concepts = ConceptStore()
    /// The Observer's Security page (Security T6): shown only when the user asks.
    public let security = SecurityCaseStore()
    public internal(set) var integrity: IntegrityReport?
    public internal(set) var error: String?
    /// An Undo or Edit that met a later change: the newer state. Only an Undo's can be confirmed.
    public internal(set) var conflict: Conflict?
    public var actor = ""
    public var session = ""
    public var path = ""
    public var transport: (any AuraTransport)?

    public struct Conflict: Equatable, Sendable {
        public enum Action: Sendable { case undo, edit, other }
        public let action: Action
        public let change: String
        public let message: String
        public let current: String?
        public let currentSha256: String?
    }

    public init() {}

    /// The changes, the corrections and Proof of Integrity, fetched together. Integrity re-hashes the
    /// logs and the kept content, so it runs here (the view opening, the badge) and not after each action.
    public func load() async {
        guard let transport else { return }
        resolution.transport = transport
        concepts.transport = transport
        security.transport = transport
        async let checked = try? transport.integrity()
        async let taught: Void = resolution.load()
        async let ledger: Void = concepts.load()
        await refresh()
        await taught
        await ledger
        integrity = await checked
    }

    private func refresh() async {
        guard let transport else { return }
        async let listed = transport.changes(actor: actor, session: session, path: path)
        async let held = transport.corrections()
        do {
            (changes, corrections) = try await (listed, held)
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    public func detail(_ id: String) async -> ChangeDetail? {
        do { return try await transport?.change(id) } catch { self.error = error.localizedDescription; return nil }
    }

    /// The detail to edit, or nil with a reason when the file isn't text (Edit never replaces a binary file).
    public func editable(_ id: String) async -> ChangeDetail? {
        guard let detail = await detail(id) else { return nil }
        if detail.current == nil && detail.currentSha256 != nil {
            error = "This file isn't text, so it can't be edited here. Undo it instead."
            return nil
        }
        return detail
    }

    /// Undo; over a later change, `conflict` holds the newer state until `confirmUndo` or `cancelUndo`.
    public func undo(_ id: String) async { await act(.undo, on: id) { _ = try await $0.undoChange(id, confirmSha256: nil) } }

    public func confirmUndo() async {
        guard let conflict, conflict.action == .undo else { return }
        self.conflict = nil
        await act(.undo, on: conflict.change) { _ = try await $0.undoChange(conflict.change, confirmSha256: conflict.currentSha256) }
    }

    public func cancelUndo() { conflict = nil }

    public func edit(_ id: String, content: String, expectedSha256: String?) async {
        await act(.edit, on: id) { _ = try await $0.editChange(id, content: content, expectedSha256: expectedSha256) }
    }

    public func flag(_ id: String, note: String) async {
        await act(.other, on: id) { try await $0.flagChange(id, note: note) }
    }

    public func correct(text: String, scope: String, fence: String?, changes: [String]) async {
        await act(.other, on: "") { _ = try await $0.addCorrection(text: text, scope: scope, fence: fence, changes: changes) }
    }

    public func retire(_ id: String) async {
        await act(.other, on: id) { _ = try await $0.retireCorrection(id) }
    }

    private func act(_ action: Conflict.Action, on id: String, _ body: (any AuraTransport) async throws -> Void) async {
        guard let transport else { return }
        do {
            try await body(transport)
            error = nil
        } catch let AuraClientError.changeConflict(message, current, sha) {
            conflict = Conflict(action: action, change: id, message: message, current: current, currentSha256: sha)
        } catch {
            self.error = error.localizedDescription
        }
        await refresh()
    }
}
