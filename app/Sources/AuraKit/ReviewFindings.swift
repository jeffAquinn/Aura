import Foundation

/// The approved review findings ranked for the active ticket, and which of them Create is given
/// (review-findings-memory-design.md). GET and POST /v1/hol/terminals/{id}/findings.
public struct ReviewFindingChoice: Decodable, Sendable, Equatable {
    public struct Candidate: Decodable, Sendable, Equatable, Identifiable {
        public let id: String
        public let text: String
        public let ticket: String
        public let about: String
        public let created: String
        public let selected: Bool

        public init(id: String, text: String, ticket: String = "", about: String = "", created: String = "", selected: Bool = false) {
            self.id = id
            self.text = text
            self.ticket = ticket
            self.about = about
            self.created = created
            self.selected = selected
        }

        /// Who gave the BLOCK and on which ticket, for the line under the finding.
        public var source: String {
            let who = about.hasPrefix("reviewer:")
                ? about.dropFirst("reviewer:".count).split(separator: ";", maxSplits: 1).first
                    .map { $0.trimmingCharacters(in: .whitespaces) } ?? ""
                : ""
            return "\(who.isEmpty ? "A reviewer" : who) on \(ticket.isEmpty ? "a ticket" : ticket) · \(created.prefix(10))"
        }
    }

    /// The active ticket, or nil when none is open.
    public let ticket: String?
    public let stage: String
    /// The user chose for this ticket; false means the best-ranked ones are given.
    public let chosen: Bool
    /// The most that can be chosen for one ticket.
    public let most: Int
    public let candidates: [Candidate]

    public init(ticket: String? = nil, stage: String = "", chosen: Bool = false, most: Int = 3, candidates: [Candidate] = []) {
        self.ticket = ticket
        self.stage = stage
        self.chosen = chosen
        self.most = most
        self.candidates = candidates
    }

    public var selected: [String] { candidates.filter(\.selected).map(\.id) }

    /// The choice after the user ticks or unticks one finding, in the order shown. Nil when one more
    /// would pass the most that can be chosen: the tick is refused and nothing is sent.
    public func toggling(_ id: String) -> [String]? {
        guard candidates.contains(where: { $0.id == id }) else { return nil }
        var picked = Set(selected)
        if picked.contains(id) { picked.remove(id) } else { picked.insert(id) }
        guard picked.count <= most else { return nil }
        return candidates.map(\.id).filter(picked.contains)
    }

    /// Whether another finding can still be ticked.
    public var hasRoom: Bool { selected.count < most }
}
