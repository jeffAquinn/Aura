import Foundation
import Observation

/// GET /v1/security/cases (Security T6): the user's private, read-only view of the active holds.
/// The server builds it (src/aura/security_case.py) and refuses it to any request the app sends
/// while Neo acts in the app.
public struct SecurityCaseList: Decodable, Sendable, Equatable {
    public enum State: String, Decodable, Sendable { case none, active, unavailable }
    public let state: State
    public let cases: [SecurityCase]
    /// Stops on record that no case shown accounts for: an earlier case's, or work stopped for
    /// bytes it shares with something written from a held file.
    public let otherStops: [SecurityCase.Count]

    public init(state: State = .none, cases: [SecurityCase] = [], otherStops: [SecurityCase.Count] = []) {
        self.state = state
        self.cases = cases
        self.otherStops = otherStops
    }

    enum CodingKeys: String, CodingKey { case state, cases, otherStops }

    public init(from decoder: any Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        state = try values.decode(State.self, forKey: .state)
        cases = try values.decode([SecurityCase].self, forKey: .cases)
        otherStops = try values.decodeIfPresent([SecurityCase.Count].self, forKey: .otherStops) ?? []
    }
}

/// One flagged file: what matched, what it reached, what was stopped, what was sent, what stays open.
/// Every name in it came from the Vault and is untrusted: the server writes out the characters that
/// hide, reorder or break a line, and the view draws it as plain text (never Markdown, never a link).
public struct SecurityCase: Decodable, Sendable, Equatable, Identifiable {
    public struct Count: Decodable, Sendable, Equatable {
        public let kind: String
        public let count: Int
        public init(kind: String, count: Int) { self.kind = kind; self.count = count }
    }
    public struct Affected: Decodable, Sendable, Equatable {
        public let known: Bool
        public let work: [Count]
    }
    public struct Stops: Decodable, Sendable, Equatable {
        public let confirmed: [Count]
        public let pending: [Count]
        public let uncertain: [Count]
    }
    public struct Outputs: Decodable, Sendable, Equatable {
        public let count: Int?  // nil: the records can't show them
        public let files: [String]
    }
    public struct Send: Decodable, Sendable, Equatable {
        public let destination: String
        public let count: Int
        public init(destination: String, count: Int) { self.destination = destination; self.count = count }
    }
    public struct Sends: Decodable, Sendable, Equatable {
        public let confirmed: [Send]
        public let possible: [Send]
        public let failed: [Send]
        public let note: String
    }
    public struct Sync: Decodable, Sendable, Equatable {
        public let state: String  // "likely" or "unknown"; never "none": it can't be known from here
        public let note: String
    }
    public struct Place: Decodable, Sendable, Equatable {
        public let name: String
        public let note: String
    }

    public let id: String
    public let file: String?  // nil: nothing is at the place where it was flagged, or its name couldn't be looked up
    public let present: Bool?  // is a file at that place? nil: there were too many names to look at them all
    public let flagged: String
    public let source: String
    public let affected: Affected
    public let stops: Stops
    public let blockedOutputs: Outputs
    public let sends: Sends
    public let sync: Sync
    public let earlierUse: String
    public let remainingAccess: [Place]

    public var title: String {
        "Held: \(file ?? (present == nil ? "a file whose name couldn't be looked up" : "a file that is no longer at its place"))"
    }

    /// What is at the place where the file was flagged. A name match is all that is known: not that the bytes are the same.
    public var placeLine: String {
        switch present {
        case true?: "A file is at the place where you flagged it. Aura leaves it there."
        case false?: "Nothing is at the place where you flagged it now. Its content is still held."
        case nil: "The Vault has too many files to look up this one's name. Its content and its place are still held."
        }
    }

    private static func total(_ counts: [Count]) -> Int { counts.reduce(0) { $0 + $1.count } }
    private static func total(_ sends: [Send]) -> Int { sends.reduce(0) { $0 + $1.count } }

    /// What it reached and how the stops stand, in one line.
    public var headline: String {
        guard affected.known else { return "What it reached can't be shown: the records of file use were lost or can't be read" }
        let reached = Self.total(affected.work)
        var parts = [reached == 0 ? "No work on record reached it" : "\(reached) piece\(reached == 1 ? "" : "s") of work reached"]
        let stopped = Self.total(stops.confirmed), pending = Self.total(stops.pending), unsure = Self.total(stops.uncertain)
        if stopped > 0 { parts.append("\(stopped) stopped") }
        if pending > 0 { parts.append("\(pending) stop\(pending == 1 ? "" : "s") pending") }
        if unsure > 0 { parts.append("\(unsure) stop\(unsure == 1 ? "" : "s") not confirmed") }
        return parts.joined(separator: " · ")
    }

    /// Confirmed sends apart from those that may have gone. Never "nothing was sent".
    public var sendsLine: String {
        guard affected.known else { return "The sends can't be shown." }  // they were never asked: not "none on record"
        let confirmed = Self.total(sends.confirmed), possible = Self.total(sends.possible)
        if confirmed == 0 && possible == 0 { return "No send by the affected work is on record. That is not proof that nothing was sent." }
        var parts: [String] = []
        if confirmed > 0 { parts.append("\(confirmed) confirmed send\(confirmed == 1 ? "" : "s")") }
        if possible > 0 { parts.append("\(possible) possible send\(possible == 1 ? "" : "s")") }
        return parts.joined(separator: " · ") + " by the affected work"
    }
}

/// The Observer's Security page. Nothing is fetched or shown until the user asks (`reveal`), and
/// `hide` drops what was fetched: the app calls it before it carries out any action of Neo's in its
/// own window (`hideBeforeNeoActs`), so a screenshot of Aura never holds a case.
@MainActor
@Observable
public final class SecurityCaseStore {
    public internal(set) var list = SecurityCaseList()
    public internal(set) var hidden = true
    public internal(set) var error: String?
    public var transport: (any AuraTransport)?
    @ObservationIgnored private let acting: NeoActing
    @ObservationIgnored private var asked = 0  // moves with every Show and every hide: an answer to an older one is dropped
    @ObservationIgnored private var inFlight = 0

    public init(acting: NeoActing = .shared) { self.acting = acting }

    /// The user asked to see the cases. A refusal (the server's, while Neo acts in the app) leaves
    /// them hidden. So does an answer that arrives after a `hide`, or while Neo acts in the app: the
    /// request may have left before his action began (code review, 2026-12-23).
    public func reveal() async {
        guard let transport, !acting.isActive else { return }
        asked += 1
        let mine = asked
        inFlight += 1
        defer { inFlight -= 1 }
        do {
            let fetched = try await transport.securityCases()
            guard mine == asked, !acting.isActive else { return }
            list = fetched
            hidden = false
            error = nil
        } catch {
            guard mine == asked else { return }
            list = SecurityCaseList()
            hidden = true
            self.error = "The security cases can't be shown right now."
        }
    }

    /// Take the cases off the screen and out of the app's memory, and drop the answer to any Show
    /// still on its way. True if something was showing or on its way.
    @discardableResult
    public func hide() -> Bool {
        let showing = !hidden || inFlight > 0
        asked += 1
        list = SecurityCaseList()
        hidden = true
        error = nil
        return showing
    }

    /// Before the app carries out any action of Neo's in its own window (a screenshot is one), the
    /// cases leave the screen. `pause` lets the window redraw before the action runs.
    public func hideBeforeNeoActs(pause: Duration = .milliseconds(150)) {
        acting.willAct = { [weak self] in
            guard let self else { return }
            if await MainActor.run(body: { self.hide() }) { try? await Task.sleep(for: pause) }
        }
    }
}
