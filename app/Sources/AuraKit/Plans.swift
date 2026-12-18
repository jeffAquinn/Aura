import Foundation

/// A plan Aura asks to start: make_plan's card (docs/orchestration.md T5). The server sends the plan
/// as it checked it, with the real step IDs, so the app never re-derives them.
public struct PlanProposal: Codable, Sendable, Equatable {
    public struct Step: Codable, Sendable, Equatable, Identifiable {
        public let id: String
        public let does: String
        public let tool: String
        public let after: [String]
        public let doneWhen: String

        public init(id: String, does: String, tool: String, after: [String] = [], doneWhen: String) {
            self.id = id
            self.does = does
            self.tool = tool
            self.after = after
            self.doneWhen = doneWhen
        }

        private enum Keys: String, CodingKey { case id, does, tool, after, doneWhen, done_when }

        /// Both spellings: the live event stream decodes plainly ("done_when"), while the card shown
        /// again after a restart goes through the snake_case-converting decoder ("doneWhen").
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            id = try c.decode(String.self, forKey: .id)
            does = try c.decode(String.self, forKey: .does)
            tool = try c.decode(String.self, forKey: .tool)
            after = try c.decodeIfPresent([String].self, forKey: .after) ?? []
            doneWhen = try c.decodeIfPresent(String.self, forKey: .doneWhen) ?? c.decode(String.self, forKey: .done_when)
        }

        public func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: Keys.self)
            try c.encode(id, forKey: .id)
            try c.encode(does, forKey: .does)
            try c.encode(tool, forKey: .tool)
            try c.encode(after, forKey: .after)
            try c.encode(doneWhen, forKey: .done_when)
        }
    }

    /// The running plan this one replaces, if any.
    public struct Replaced: Codable, Sendable, Equatable {
        public let id: String
        public let goal: String

        public init(id: String, goal: String) {
            self.id = id
            self.goal = goal
        }
    }

    public let goal: String
    public let steps: [Step]
    public let replaces: Replaced?
    public struct Intent: Codable, Sendable, Equatable {
        public let summary: String
    }
    public let intent: Intent?

    /// What the plan covers and what it leaves alone, agreed before it starts (resolution-design.md, S3).
    public struct Agreement: Codable, Sendable, Equatable {
        public let includes: [String]
        public let excludes: [String]

        public init(includes: [String], excludes: [String]) {
            self.includes = includes
            self.excludes = excludes
        }
    }
    /// One line of the card, worded by the server: a criterion, or what an earlier plan taught.
    public struct Line: Codable, Sendable, Equatable {
        public let line: String
    }
    public let agreement: Agreement?
    public let criteria: [Line]?
    public let learned: [Line]?

    public init(goal: String, steps: [Step], replaces: Replaced? = nil) {
        self.goal = goal
        self.steps = steps
        self.replaces = replaces
        self.intent = nil
        self.agreement = nil
        self.criteria = nil
        self.learned = nil
    }
}

/// A card raised during a plan: which step it serves (docs/orchestration.md T6). Every key is one
/// word, so the live stream and the restored card decode it the same way.
public struct PlanStepRef: Codable, Sendable, Equatable {
    public let plan: String
    public let goal: String
    public let step: String
    public let index: Int
    public let total: Int
    public let does: String

    public init(plan: String, goal: String, step: String, index: Int, total: Int, does: String) {
        self.plan = plan
        self.goal = goal
        self.step = step
        self.index = index
        self.total = total
        self.does = does
    }
}

/// The running plan, for the progress line under the conversation.
public struct ActivePlan: Codable, Sendable, Equatable {
    public struct Step: Codable, Sendable, Equatable, Identifiable {
        public let id: String
        public let does: String
        public let status: String  // pending, running, waiting, done, failed, blocked, skipped
        /// What code made of the step's check: "passed", "failed", "unproven", or "" (not checked yet).
        public let check: String

        public init(id: String, does: String, status: String, check: String = "") {
            self.id = id
            self.does = does
            self.status = status
            self.check = check
        }

        private enum CodingKeys: String, CodingKey { case id, does, status, check }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            does = try c.decode(String.self, forKey: .does)
            status = try c.decode(String.self, forKey: .status)
            check = try c.decodeIfPresent(String.self, forKey: .check) ?? ""
        }

        /// The check's result as one mark: proved, failed, or done without proof.
        public var checkMark: String {
            switch check {
            case "passed": "✓"
            case "failed": "✗"
            case "unproven": "~"
            default: ""
            }
        }
    }

    /// Something the goal needs that no approved tool covers (the Creative Process T7). The user
    /// chooses: "python", "workshop" or "skip". `choice` is empty until they have.
    public struct Gap: Codable, Sendable, Equatable, Identifiable {
        public let name: String
        public let why: String
        public let choice: String
        public var id: String { name }

        public init(name: String, why: String, choice: String = "") {
            self.name = name
            self.why = why
            self.choice = choice
        }
    }

    public let id: String
    public let goal: String
    public let done: Int
    public let total: Int
    public let criteriaPassed: Int
    public let criteriaTotal: Int
    public let steps: [Step]
    /// What no tool covers, with the user's choice for each (T7).
    public let gaps: [Gap]
    /// Why the plan stopped itself and asks (T4); empty for a plan that didn't.
    public let escalated: String
    /// How many times the rest of the path was re-planned (T4).
    public let replans: Int

    public init(id: String, goal: String, done: Int, total: Int, criteriaPassed: Int = 0,
                criteriaTotal: Int = 0, steps: [Step], gaps: [Gap] = [], escalated: String = "", replans: Int = 0) {
        self.id = id
        self.goal = goal
        self.done = done
        self.total = total
        self.criteriaPassed = criteriaPassed
        self.criteriaTotal = criteriaTotal
        self.steps = steps
        self.gaps = gaps
        self.escalated = escalated
        self.replans = replans
    }

    private enum CodingKeys: String, CodingKey {
        case id, goal, done, total, criteriaPassed, criteriaTotal, steps, gaps, escalated, replans
    }

    /// The gaps the user hasn't chosen for yet.
    public var openGaps: [Gap] { gaps.filter { $0.choice.isEmpty } }

    /// Criteria counts were added after the running-plan payload existed. Older Aura servers do
    /// not send them, so keep those snapshots readable and represent the missing counts as zero.
    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        goal = try container.decode(String.self, forKey: .goal)
        done = try container.decode(Int.self, forKey: .done)
        total = try container.decode(Int.self, forKey: .total)
        criteriaPassed = try container.decodeIfPresent(Int.self, forKey: .criteriaPassed) ?? 0
        criteriaTotal = try container.decodeIfPresent(Int.self, forKey: .criteriaTotal) ?? 0
        steps = try container.decode([Step].self, forKey: .steps)
        gaps = try container.decodeIfPresent([Gap].self, forKey: .gaps) ?? []
        escalated = try container.decodeIfPresent(String.self, forKey: .escalated) ?? ""
        replans = try container.decodeIfPresent(Int.self, forKey: .replans) ?? 0
    }

    /// The step being worked on or waiting: the first that isn't finished.
    public var current: Step? { steps.first { ["running", "waiting", "pending"].contains($0.status) } }
}

/// GET /v1/plans/active.
public struct ActivePlanReply: Codable, Sendable, Equatable {
    public let plan: ActivePlan?
    /// The newest plan, if it stopped itself and nothing runs now (T4).
    public let escalated: ActivePlan?

    public init(plan: ActivePlan?, escalated: ActivePlan? = nil) {
        self.plan = plan
        self.escalated = escalated
    }

    private enum CodingKeys: String, CodingKey { case plan, escalated }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        plan = try c.decodeIfPresent(ActivePlan.self, forKey: .plan)
        escalated = try c.decodeIfPresent(ActivePlan.self, forKey: .escalated)
    }
}
