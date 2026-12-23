import Foundation

/// The Improvement Scout's last report (improvement-scout-design.md): what Aura's own code and records
/// suggest improving next, the most worthwhile first. The Scout proposes and never applies: an item becomes
/// work only when the user picks it and gives its goal to the usual loop. GET /v1/scout.
public struct ScoutReport: Decodable, Sendable, Equatable {
    public struct Item: Decodable, Sendable, Equatable, Identifiable {
        public let key: String
        public let source: String
        public let title: String
        public let evidence: [String]
        public let check: String
        public let rank: Double
        /// The user picked it: its goal was handed over, and it stays listed until what it names is fixed.
        public var adopted: Bool? = nil
        public var id: String { key }

        public init(key: String, source: String, title: String, evidence: [String] = [], check: String = "", rank: Double = 0,
                    adopted: Bool? = nil) {
            self.key = key
            self.source = source
            self.title = title
            self.evidence = evidence
            self.check = check
            self.rank = rank
            self.adopted = adopted
        }
    }

    /// How many of one source's suggestions the user picked and dismissed.
    public struct Counts: Decodable, Sendable, Equatable {
        public let adopted: Int
        public let dismissed: Int

        public init(adopted: Int = 0, dismissed: Int = 0) {
            self.adopted = adopted
            self.dismissed = dismissed
        }
    }

    public var made: String? = nil
    public var items: [Item] = []
    public var leftOut: [String: String]? = nil
    public var feedback: [String: Counts]? = nil
    /// Sources the user switched off. Only the user's switch changes this.
    public var off: [String]? = nil
    public var sources: [String]? = nil
    /// After a pick: the goal to give to Trinity or the HOL Terminal. Nothing is started by the pick.
    public var goal: String? = nil

    public init(made: String? = nil, items: [Item] = [], leftOut: [String: String]? = nil, feedback: [String: Counts]? = nil,
                off: [String]? = nil, sources: [String]? = nil, goal: String? = nil) {
        self.made = made
        self.items = items
        self.leftOut = leftOut
        self.feedback = feedback
        self.off = off
        self.sources = sources
        self.goal = goal
    }

    /// One line for the Workshop.
    public var summary: String {
        guard let made else { return "No report yet. One is made after the next security check." }
        let count = items.isEmpty ? "nothing to suggest" : "\(items.count) suggestion\(items.count == 1 ? "" : "s")"
        return "\(count), made \(made.prefix(10))"
    }

    public func isOn(_ source: String) -> Bool { !(off ?? []).contains(source) }

    /// "lint: picked 2, dismissed 5": what the user did with one source's suggestions so far.
    public func record(of source: String) -> String {
        let counts = feedback?[source] ?? Counts()
        return "\(source): picked \(counts.adopted), dismissed \(counts.dismissed)"
    }
}
