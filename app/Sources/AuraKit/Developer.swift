import Foundation

// MARK: - the Developer (Sprint 6): models mirroring /v1/developer and /v1/builds

/// Claude Code or Codex, and whether it can run right now.
public struct EngineInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String  // "claude" | "codex"
    public let label: String
    public let vendor: String
    public let capsCost: Bool  // a hard dollar cap, enforced by the engine itself
    public let problem: String?  // why it can't run now (nil: ready)
    /// Result of the user's explicit isolated account check; nil means it has not been run this launch.
    public let checkState: String?
    public let checkMessage: String?
    public let checkedAt: String?
    /// The model and thinking effort `</>` sessions and ask_developer jobs run on, chosen in Model
    /// settings (the user, 2026-12-22), and the models to choose from. Absent from older servers.
    public let model: String?
    public let modelLabel: String?
    public let effort: String?
    public let models: [DeveloperModel]?
    /// The HOL Terminal's own choice for Create (Neo, his crew, the reviewers). Absent from older servers.
    public var create: DeveloperChoice? = nil

    public init(name: String, label: String, vendor: String, capsCost: Bool, problem: String? = nil,
                checkState: String? = nil, checkMessage: String? = nil, checkedAt: String? = nil,
                model: String? = nil, modelLabel: String? = nil, effort: String? = nil, models: [DeveloperModel]? = nil) {
        self.name = name
        self.label = label
        self.vendor = vendor
        self.capsCost = capsCost
        self.problem = problem
        self.checkState = checkState
        self.checkMessage = checkMessage
        self.checkedAt = checkedAt
        self.model = model
        self.modelLabel = modelLabel
        self.effort = effort
        self.models = models
    }

    /// "Opus 5.5 · medium": the chosen model and effort, at a glance (nil before the server says).
    public var modelSummary: String? {
        guard let name = modelLabel ?? model else { return nil }
        return effort.map { "\(name) · \($0)" } ?? name
    }

    /// The two engines, for cards drawn before the Workshop has loaded the real state.
    public static let known = [
        EngineInfo(name: "claude", label: "Claude Code", vendor: "Anthropic", capsCost: false),
        EngineInfo(name: "codex", label: "Codex", vendor: "OpenAI", capsCost: false),
    ]

    /// "Claude Code" / "claude-code" / "OpenAI Codex" -> "claude" / "codex" (as the server reads them).
    public static func engineName(_ raw: String?) -> String {
        let v = (raw ?? "claude").lowercased()
        return v.contains("codex") ? "codex" : v.contains("claude") ? "claude" : v
    }

    public static func named(_ name: String, in engines: [EngineInfo] = known) -> EngineInfo? {
        engines.first { $0.name == name } ?? known.first { $0.name == name }
    }

    /// The user's own plan it runs on: Claude Code on the Claude plan, Codex on the ChatGPT plan.
    public var plan: String { Self.plan(name) }

    public static func plan(_ name: String) -> String {
        switch name {
        case "claude": "your Claude plan"
        case "codex": "your ChatGPT plan"
        default: "its own plan"
        }
    }

    /// How the build is paid for, in the user's terms.
    public var costNote: String {
        capsCost ? "Billed per use; \(label) itself stops at the cap." : "\(label) counts against \(plan)'s usage."
    }
}

/// One place's chosen model and effort ("Opus 5.5 · medium").
public struct DeveloperChoice: Codable, Sendable, Equatable, Hashable {
    public let model: String
    public let modelLabel: String?
    public let effort: String

    public init(model: String, modelLabel: String? = nil, effort: String) {
        self.model = model
        self.modelLabel = modelLabel
        self.effort = effort
    }

    public var summary: String { "\(modelLabel ?? model) · \(effort)" }
}

extension [DeveloperModel] {
    /// The efforts one listed model takes.
    public func efforts(for model: String?) -> [String] { first { $0.id == model }?.efforts ?? [] }

    /// The effort kept when the model changes: the same one if the new model takes it, else medium, else its first.
    public func keptEffort(_ current: String?, for model: String) -> String {
        let efforts = efforts(for: model)
        if let current, efforts.contains(current) { return current }
        return efforts.contains("medium") ? "medium" : efforts.first ?? "medium"
    }
}

/// A model a Developer can run on, with the thinking efforts it takes.
public struct DeveloperModel: Codable, Sendable, Equatable, Hashable, Identifiable {
    public let id: String
    public let label: String
    public let efforts: [String]

    public init(id: String, label: String, efforts: [String]) {
        self.id = id
        self.label = label
        self.efforts = efforts
    }
}

/// One audited round of a build.
public struct BuildRound: Codable, Sendable, Equatable, Hashable {
    public let round: Int
    public let task: String?
    public let passed: Bool
    public let findings: [String]
    public let risk: String?

    public init(round: Int, task: String? = nil, passed: Bool, findings: [String] = [], risk: String? = nil) {
        self.round = round
        self.task = task
        self.passed = passed
        self.findings = findings
        self.risk = risk
    }
}

/// A line of the build's live feed ("Writing skill/skill.py").
public struct FeedLine: Codable, Sendable, Equatable, Hashable {
    public let t: String
    public let text: String

    public init(t: String, text: String) {
        self.t = t
        self.text = text
    }

    public var time: Date? { ISO8601DateFormatter().date(from: t) }
}

public struct BuildInfo: Codable, Sendable, Equatable, Identifiable {
    public let id: String
    public let skill: String
    public let engine: String
    public let improve: Bool
    public let specification: String
    /// queued → developing → auditing (→ repairing → developing …) → ready → deployed | rejected;
    /// or failed | stopped.
    public let stage: String
    public let round: Int
    public let maxRounds: Int
    public let costUsd: Double
    public let budgetUsd: Double  // 0: the engine runs on the user's plan
    public let message: String
    public let taskId: String?  // the passing round's Audit Card
    public let history: [BuildRound]
    public let feed: [FeedLine]
    public let created: String
    public let finished: String?

    public init(id: String, skill: String, engine: String = "claude", improve: Bool = false, specification: String = "",
                stage: String, round: Int = 0, maxRounds: Int = 3, costUsd: Double = 0, budgetUsd: Double = 2,
                message: String = "", taskId: String? = nil, history: [BuildRound] = [], feed: [FeedLine] = [],
                created: String = "", finished: String? = nil) {
        self.id = id
        self.skill = skill
        self.engine = engine
        self.improve = improve
        self.specification = specification
        self.stage = stage
        self.round = round
        self.maxRounds = maxRounds
        self.costUsd = costUsd
        self.budgetUsd = budgetUsd
        self.message = message
        self.taskId = taskId
        self.history = history
        self.feed = feed
        self.created = created
        self.finished = finished
    }

    public static let runningStages: Set<String> = ["queued", "developing", "auditing", "repairing"]
    public var isRunning: Bool { Self.runningStages.contains(stage) }
    public var awaitsReview: Bool { stage == "ready" }

    public var stageLabel: String {
        switch stage {
        case "queued": "Starting…"
        case "developing": "Writing the skill (round \(round) of \(maxRounds))…"
        case "auditing": "The Security Governor is auditing round \(round)…"
        case "repairing": "Round \(round) didn't pass; repairing…"
        case "ready": "Ready for your review"
        case "deployed": "Deployed"
        case "rejected": "Rejected"
        case "stopped": "Stopped"
        case "interrupted": "Interrupted by a restart"
        default: "Couldn't produce a passing skill"
        }
    }

    /// "$0.42 of $2.00" for a capped engine; otherwise the plan it ran on ("your Claude plan").
    public var costLabel: String {
        budgetUsd > 0 ? String(format: "$%.2f of $%.2f", costUsd, budgetUsd) : EngineInfo.plan(engine)
    }
}

public struct DeveloperInfo: Codable, Sendable, Equatable {
    public let engines: [EngineInfo]
    public let builds: [BuildInfo]
    public let budgetUsd: Double
    public let repairRounds: Int
    public let timeoutMinutes: Int
    /// Builds and vault jobs a restart interrupted (absent from servers before the recovery layer).
    public let recovery: [RecoveryItem]?

    public init(engines: [EngineInfo] = EngineInfo.known, builds: [BuildInfo] = [], budgetUsd: Double = 2,
                repairRounds: Int = 2, timeoutMinutes: Int = 10, recovery: [RecoveryItem]? = nil) {
        self.engines = engines
        self.builds = builds
        self.budgetUsd = budgetUsd
        self.repairRounds = repairRounds
        self.timeoutMinutes = timeoutMinutes
        self.recovery = recovery
    }

    /// "$2.00 total, 10 minutes per round, up to 2 repair rounds" (the chat card's limits).
    public func limits(for engine: EngineInfo) -> String {
        let cost = engine.capsCost ? String(format: "$%.2f total", budgetUsd) : "no dollar cap"
        return "\(cost), \(timeoutMinutes) minutes per round, up to \(repairRounds) repair rounds"
    }
}

/// Sent when the user starts a build from the Workshop (their click is the approval).
public struct BuildRequest: Codable, Sendable, Equatable {
    public let skill: String
    public let specification: String
    public let engine: String
    public let improve: Bool

    public init(skill: String, specification: String, engine: String, improve: Bool) {
        self.skill = skill
        self.specification = specification
        self.engine = engine
        self.improve = improve
    }
}

/// A build the menu bar mentions: running, or ready for the user's review.
public struct BuildAlert: Codable, Sendable, Equatable, Identifiable {
    public let id: String
    public let skill: String
    public let stage: String
    public let message: String

    public init(id: String, skill: String, stage: String, message: String = "") {
        self.id = id
        self.skill = skill
        self.stage = stage
        self.message = message
    }

    public var menuTitle: String { "\(skill): ready for your review…" }
}

/// The Technical Specification: the sections the server requires, and a starting template.
/// (tests/test_mechanics.py checks this list matches the server's, Aura's prompt and the tool's.)
public enum Specification {
    public static let sections = ["Goal", "Inputs", "Output", "Steps", "Mechanics", "Acceptance tests", "Constraints"]
    /// Mechanics' five lines (docs/mechanics.md): the first four must say "none".
    public static let mechanics = ["Network", "Processes", "Native code", "Dynamic code", "Files"]
    public static let minimumLength = 150
    public static let maximumLength = 30_000  // the server's SPEC_LIMITS

    public static let template = sections.map { section in
        section == "Mechanics"
            ? "## Mechanics\n" + mechanics.map { "- \($0): \($0 == "Files" ? "" : "none")\n" }.joined()
            : "## \(section)\n"
    }.joined(separator: "\n")

    /// What's missing before the server would accept it (empty: complete), in the same terms.
    public static func problems(_ spec: String) -> [String] {
        var out: [String] = []
        // Mechanics' fixed "…: none" lines don't count, so a blank template stays too short (the
        // server's rule: workspace.BOILERPLATE).
        let none = mechanics.dropLast().joined(separator: "|")  // every line but Files says "none"
        let counted = spec.replacingOccurrences(
            of: #"(?im)^\s*(#+\s*)?Mechanics\s*$|^\s*[-*•]?\s*("# + none + #")\s*:\s*none\.?\s*$"#,
            with: "", options: .regularExpression)
        let length = counted.trimmingCharacters(in: .whitespacesAndNewlines).count
        if length < minimumLength || length > maximumLength {
            out.append("it must be \(minimumLength)–\(maximumLength) characters (now \(length))")
        }
        let lines = spec.components(separatedBy: .newlines).map {
            $0.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: #"^#+\s*"#, with: "", options: .regularExpression)
                .lowercased()
        }
        let missing = sections.filter { section in
            !lines.contains { line in
                line.hasPrefix(section.lowercased())
                    && !(line.dropFirst(section.count).first.map { $0.isLetter || $0.isNumber || $0 == "_" } ?? false)
            }
        }
        if !missing.isEmpty { out.append("missing sections: " + missing.joined(separator: ", ")) }
        return out + mechanicsProblems(spec)
    }

    /// The server's Mechanics checks (workspace.check_specification), in its words: all five
    /// lines, the first four "none", and an answer for Files.
    static func mechanicsProblems(_ spec: String) -> [String] {
        let lines = spec.components(separatedBy: .newlines)
        func title(_ line: String, _ names: [String]) -> Bool {
            let t = line.trimmingCharacters(in: .whitespaces)
            if t.hasPrefix("#") { return names.contains { t.drop { $0 == "#" || $0 == " " }.lowercased().hasPrefix($0.lowercased()) } }
            let bare = t.hasSuffix(":") ? String(t.dropLast()).trimmingCharacters(in: .whitespaces) : t
            return names.contains { $0.lowercased() == bare.lowercased() }
        }
        guard let start = lines.firstIndex(where: { title($0, ["Mechanics"]) }) else { return [] }
        let others = sections.filter { $0 != "Mechanics" }
        var found: [String: String] = [:]
        var current: String?
        for line in lines[(start + 1)...] {
            let t = line.trimmingCharacters(in: .whitespaces)
            if t.hasPrefix("#") || title(line, others) { break }
            let item = t.drop { "-*•".contains($0) }.trimmingCharacters(in: .whitespaces)
            if let colon = item.firstIndex(of: ":"),
               let label = mechanics.first(where: { $0.lowercased() == item[..<colon].lowercased() }) {
                current = label
                found[label] = item[item.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            } else if let label = current, !t.isEmpty {
                found[label] = (found[label, default: ""] + " " + t).trimmingCharacters(in: .whitespaces)
            }
        }
        var out: [String] = []
        let absent = mechanics.filter { found[$0] == nil }
        if !absent.isEmpty { out.append("Mechanics is missing: " + absent.joined(separator: ", ")) }
        for label in mechanics.dropLast() {
            if let answer = found[label],
               answer.range(of: #"^(?i)none\.?(\s*\([^()]{0,120}\))?\.?$"#, options: .regularExpression) == nil {
                out.append("Mechanics: \(label) must be 'none'")
            }
        }
        if found["Files"]?.isEmpty == true { out.append("Mechanics: Files needs an answer: the vault, /tmp, or none, and why") }
        return out
    }

    /// The same rule as the server's: lowercase letters, digits and underscores, 2–40 characters.
    public static func validName(_ name: String) -> Bool {
        name.range(of: #"^[a-z][a-z0-9_]{1,39}$"#, options: .regularExpression) != nil
    }
}

// MARK: - keys (the macOS Keychain, via the server)

/// A key Aura can hold. The value never comes back: only whether it's set, and a masked hint.
public struct SecretInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String
    public let label: String
    public let set: Bool
    public let hint: String?  // "sk-ant-oat…WXYZ"
    /// No longer used: shown only while still stored, so it can be removed (never replaced).
    public let retired: Bool?

    public init(name: String, label: String, set: Bool, hint: String? = nil, retired: Bool? = nil) {
        self.name = name
        self.label = label
        self.set = set
        self.hint = hint
        self.retired = retired
    }

    public var isRetired: Bool { retired ?? false }

    /// Where to get one.
    public var source: URL? {
        switch name {
        case "tavily_api_key": URL(string: "https://app.tavily.com/home")
        case "anthropic_api_key": URL(string: "https://platform.claude.com/settings/keys")
        default: nil
        }
    }

    public var purpose: String {
        switch name {
        case "claude_oauth_token":
            "Claude Code works on your Claude plan, in its isolated container only. To get the token, run "
                + "\"claude setup-token\" in Terminal, sign in, and paste the token it prints."
        case "anthropic_api_key":
            "Lets Aura use Claude cloud models. This is separate from the Claude Code plan token and may incur Anthropic API charges."
        case "tavily_api_key": "Web search (otherwise DuckDuckGo)."
        default: ""
        }
    }

    /// What to paste, for the field's placeholder.
    public var placeholder: String { name == "claude_oauth_token" ? "Paste the token (sk-ant-oat01-…)" : "Paste the key" }
}
