import Foundation

/// HOL Choice 1 · Goal and Blueprint (spec Aura/docs/specs/hol-blueprint-design.md, approved by Aura
/// 2026-12-03). The user describes a goal; Aura proposes a blueprint: a kind of work, a few tasks, the
/// approved team skills that fit, and gaps. The user edits and confirms it, and only its skills are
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

    public init(kind: String, goal: String, tasks: [String], skills: [String], gaps: [NeoBlueprintGap] = [],
                source: String = "", proposedBy: String = "user", unmatched: Bool = false, stage: String? = nil,
                activeSkill: String? = nil) {
        self.kind = kind; self.goal = goal; self.tasks = tasks; self.skills = skills; self.gaps = gaps
        self.source = source; self.proposedBy = proposedBy; self.unmatched = unmatched; self.stage = stage
        self.activeSkill = activeSkill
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

    init(_ blueprint: NeoBlueprint) {
        kind = blueprint.kind; goal = blueprint.goal; tasks = blueprint.tasks; skills = blueprint.skills
        source = blueprint.source
    }
}
