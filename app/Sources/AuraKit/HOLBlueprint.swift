import Foundation

/// HOL Choice 1 · Goal and Blueprint (spec Aura/docs/specs/hol-blueprint-design.md, approved by Aura
/// 2026-12-03). The user describes a goal; Aura proposes a blueprint: a kind of work, a few tasks, the
/// approved team skills that fit, gaps (known skills that aren't approved and enabled) and suggested needs
/// (R11: names no skill has). The user edits and confirms it, and only its skills are
/// installed for Neo and his crew. The server (neo_blueprints.py) checks it again at launch.
public struct NeoBlueprint: Codable, Sendable, Equatable {
    public var kind: String
    public var goal: String
    public var tasks: [String]
    public var skills: [String]
    public var gaps: [NeoBlueprintGap]
    /// The staged source's description the proposal saw (Aura's ruling 4); "" when none.
    public var source: String
    /// "model" (Aura's local model), "match" (the plain word match), or "user" once confirmed.
    public var proposedBy: String
    /// The plain match found none of any kind's words: the kind is only a placeholder to change.
    public var unmatched: Bool
    /// While the session runs (Stage B): the loop stage and the confirmed skill it uses.
    public var stage: String?
    public var activeSkill: String?
    /// R11 (skills-audit-plan.md, Amendment 1): names the proposal gave that no skill has. Information for
    /// Neo and Trinity; a need grants nothing and is never an Inbox entry on its own.
    public var needs: [NeoBlueprintNeed]
    /// The proposal's id, sent back on confirm so a retried confirm is counted once; "" from an older server.
    public var id: String

    public init(kind: String, goal: String, tasks: [String], skills: [String], gaps: [NeoBlueprintGap] = [],
                source: String = "", proposedBy: String = "user", unmatched: Bool = false, stage: String? = nil,
                activeSkill: String? = nil, needs: [NeoBlueprintNeed] = [], id: String = "") {
        self.kind = kind; self.goal = goal; self.tasks = tasks; self.skills = skills; self.gaps = gaps
        self.source = source; self.proposedBy = proposedBy; self.unmatched = unmatched; self.stage = stage
        self.activeSkill = activeSkill; self.needs = needs; self.id = id
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        kind = try values.decode(String.self, forKey: .kind)
        goal = try values.decode(String.self, forKey: .goal)
        tasks = try values.decodeIfPresent([String].self, forKey: .tasks) ?? []
        skills = try values.decodeIfPresent([String].self, forKey: .skills) ?? []
        gaps = try values.decodeIfPresent([NeoBlueprintGap].self, forKey: .gaps) ?? []
        source = try values.decodeIfPresent(String.self, forKey: .source) ?? ""
        proposedBy = try values.decodeIfPresent(String.self, forKey: .proposedBy) ?? "user"
        unmatched = try values.decodeIfPresent(Bool.self, forKey: .unmatched) ?? false
        stage = try values.decodeIfPresent(String.self, forKey: .stage)
        activeSkill = try values.decodeIfPresent(String.self, forKey: .activeSkill)
        needs = try values.decodeIfPresent([NeoBlueprintNeed].self, forKey: .needs) ?? []
        id = try values.decodeIfPresent(String.self, forKey: .id) ?? ""
    }

    /// The blueprint card's line for the suggested needs, or nil when there are none: each need's reason,
    /// closest skill and exact-name count, as in the HOL Terminal (Aura's R11 review, round 2).
    public var suggestedNeedsLine: String? {
        guard !needs.isEmpty else { return nil }
        return "Suggested needs (no skill has them): " + needs.map(\.summary).joined(separator: " ")
            + " Request one in the HOL Terminal."
    }

    /// One line for Choice 1's row and the terminal header.
    public var line: String { "\(kind): \(goal.split(separator: "\n").first.map(String.init) ?? goal)" }

    /// Who proposed it, for the row: the user should know when no model was involved.
    public var proposedByNote: String? {
        switch proposedBy {
        case "model": "Proposed by Aura."
        case "match": unmatched
            ? "No kind matched your words: choose the kind of work."
            : "Proposed by matching words: Aura's local model wasn't available or its reply couldn't be read."
        default: nil
        }
    }

    /// The seven kinds, in the server's order (neo_blueprints.KINDS); the user may switch between them.
    public static let kinds = ["Research & Design", "Discovery & Analysis", "Build", "Fix", "Write", "Review",
                               "Gather & Curate"]
}

public struct NeoBlueprintGap: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String
    public let why: String

    public init(name: String, why: String) { self.name = name; self.why = why }
}

/// R11: a name the proposal gave that no skill has, with its reason, an optional closest approved skill
/// ("" when none) and how often the exact name was suggested before (the outcome log's count).
public struct NeoBlueprintNeed: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String
    public let why: String
    public let match: String
    public let count: Int

    public init(name: String, why: String, match: String = "", count: Int = 0) {
        self.name = name; self.why = why; self.match = match; self.count = count
    }

    private enum CodingKeys: String, CodingKey { case name, why, match, count }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        name = try values.decode(String.self, forKey: .name)
        why = try values.decodeIfPresent(String.self, forKey: .why) ?? ""
        match = try values.decodeIfPresent(String.self, forKey: .match) ?? ""
        count = try values.decodeIfPresent(Int.self, forKey: .count) ?? 0
    }

    /// One line for the HOL Terminal: the reason, any closest skill, and the exact-name count.
    public var summary: String {
        let closest = match.isEmpty ? "No close skill." : "Closest skill: \(match)."
        let before = switch count {
        case 0: "Not suggested before."
        case 1: "Suggested once before."
        default: "Suggested \(count) times before."
        }
        return "\(name): \(why.hasSuffix(".") ? String(why.dropLast()) : why). \(closest) \(before)"
    }

    /// The server's reason when the model gave none (neo_blueprints.py `_need`).
    static let placeholderWhy = "named as a skill, but no such skill exists"

    /// What Request sends as the reason. The Workshop writes it into "A skill that can <reason>, …"
    /// (WorkshopStore.request), so it reads as a capability; the server's placeholder is never pasted in.
    var requestWhy: String {
        let reason = why.trimmingCharacters(in: .whitespacesAndNewlines)
        if reason.isEmpty || reason == Self.placeholderWhy {
            return "do what its name, \(name), describes"
        }
        let trimmed = reason.hasSuffix(".") ? String(reason.dropLast()) : reason
        return "meet a need Aura's blueprint named: " + trimmed.prefix(1).lowercased() + trimmed.dropFirst()
    }

    public enum Action: Hashable, Sendable {
        /// D8: the Workshop opens a request (or the matching Inbox draft) with the reason prefilled.
        case request(name: String, why: String)
        /// The user's Add to session for the closest skill, in a running session.
        case addToSession(String)
    }

    /// What the HOL Terminal offers for this need. Request always; Add to session only while a session
    /// runs (`sessionSkills` non-nil), for a closest skill that is approved and enabled and not in it yet.
    public func actions(approved: [String], sessionSkills: [String]?) -> [Action] {
        var offered: [Action] = [.request(name: name, why: requestWhy)]
        if let sessionSkills, !match.isEmpty, approved.contains(match), !sessionSkills.contains(match) {
            offered.append(.addToSession(match))
        }
        return offered
    }
}

/// An approved, enabled team skill a blueprint may name (GET /v1/hol/skills).
public struct HOLSkillInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String
    public let purpose: String

    public init(name: String, purpose: String) { self.name = name; self.purpose = purpose }
}

/// What the start request sends: only what the user confirmed. The server rechecks the skills.
struct HOLBlueprintBody: Encodable {
    let kind: String
    let goal: String
    let tasks: [String]
    let skills: [String]
    let source: String
    let needs: [Need]  // R11: sent back as proposed; the server checks them again
    let id: String

    struct Need: Encodable {
        let name: String
        let why: String
        let match: String
    }

    init(_ blueprint: NeoBlueprint) {
        kind = blueprint.kind; goal = blueprint.goal; tasks = blueprint.tasks; skills = blueprint.skills
        source = blueprint.source; id = blueprint.id
        needs = blueprint.needs.map { Need(name: $0.name, why: $0.why, match: $0.match) }
    }
}
