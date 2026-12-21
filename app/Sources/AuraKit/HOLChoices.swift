import Foundation

/// The HOL Terminal's left pane as Choices (spec Aura/docs/specs/hol-choices-redesign-design.md,
/// approved by Aura 2026-12-03). Six numbered Choices, in the order they depend on each other,
/// define the Neo Protocol session; the summary card mirrors them in plain sentences. Pure, so every
/// rule is tested without the UI (HOLChoicesTests).
public enum HOLChoiceID: String, CaseIterable, Sendable {
    case workflow, engine, source, crew, belief, computer
}

public enum HOLChoiceStatus: Equatable, Sendable {
    case chosen  // made
    case needed  // must be made before launch
    case optional  // may be made at any time
    case locked  // fixed for the running session
    case later(String)  // opens once the session runs
    case unavailable(String)  // ruled out by another Choice

    /// What the row says beside its value.
    public var note: String? {
        switch self {
        case .chosen, .optional: nil
        case .needed: "Needs a choice"
        case .locked: "Fixed for this session"
        case let .later(why), let .unavailable(why): why
        }
    }
}

public struct HOLChoice: Identifiable, Equatable, Sendable {
    public let id: HOLChoiceID
    public let number: Int
    public let title: String
    public let value: String
    public let status: HOLChoiceStatus
    /// The hover text: what the Choice changes, and its default (one or two sentences).
    public let tooltip: String
    /// The expanded text: the full explanation, what each option allows, and what depends on it.
    public let detail: String
}

public struct HOLChoiceInput: Equatable, Sendable {
    public var workflow: String?
    public var workflows: Int
    public var engine: String?
    public var engineLabel: String?
    public var engineProblem: String?
    public var source: String?
    public var belief: String
    public var computer: String
    public var computerApps: [String]
    public var running: Bool
    /// Choice 1 · Goal (hol-blueprint-design.md): the goal, the blueprint's kind and whether it's confirmed.
    public var goal: String
    public var blueprintKind: String?
    public var blueprintConfirmed: Bool
    /// While running: the loop stage's name and the confirmed skill it uses (Stage B).
    public var stage: String?
    public var activeSkill: String?

    public init(workflow: String?, workflows: Int, engine: String?, engineLabel: String?, engineProblem: String?,
                source: String?, belief: String, computer: String, computerApps: [String], running: Bool,
                goal: String = "", blueprintKind: String? = nil, blueprintConfirmed: Bool = false,
                stage: String? = nil, activeSkill: String? = nil) {
        self.workflow = workflow; self.workflows = workflows; self.engine = engine; self.engineLabel = engineLabel
        self.engineProblem = engineProblem; self.source = source; self.belief = belief; self.computer = computer
        self.computerApps = computerApps; self.running = running
        self.goal = goal; self.blueprintKind = blueprintKind; self.blueprintConfirmed = blueprintConfirmed
        self.stage = stage; self.activeSkill = activeSkill
    }

    /// A Neo session with a blueprint: Choice 1 is the goal (a shell-only session keeps the workflow).
    var usesBlueprint: Bool { engine != nil || blueprintKind != nil }
}

public struct HOLChoices: Equatable, Sendable {
    private static let createWorkflowIdentifier = "neo_session_protocol"
    public let choices: [HOLChoice]
    /// Before launch, the first Choice that still needs an answer: the pane opens it by itself.
    public let firstOpen: HOLChoiceID?
    /// Why Launch is disabled, naming the missing Choice; nil when it can launch (or is running).
    public let launchBlocker: String?
    /// The session card: one sentence per line, mirroring the Choices (Aura's ruling 3).
    public let summary: [String]

    public func choice(_ id: HOLChoiceID) -> HOLChoice { choices.first { $0.id == id }! }

    public init(_ input: HOLChoiceInput) {
        let claude = input.engine == "claude"
        let engineName = input.engineLabel ?? "the engine"
        let needsClaude = HOLChoiceStatus.unavailable("Needs Claude Code (Choice 2).")

        let shellOnly = input.running && input.engine == nil
        let goalLine = input.goal.split(separator: "\n").first.map(String.init) ?? input.goal
        let goalValue: String
        if shellOnly {
            goalValue = input.workflow ?? "No workflow"
        } else if let kind = input.blueprintKind {
            goalValue = input.blueprintConfirmed ? "\(kind): \(goalLine)" : "\(kind): not confirmed"
        } else {
            goalValue = input.goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "Not described" : "Not proposed"
        }
        let workflow = HOLChoice(
            id: .workflow, number: 1, title: "Goal",
            value: goalValue,
            status: input.running ? .locked
                : input.workflow == nil ? .unavailable("No approved session workflow is deployed.")
                : input.blueprintConfirmed ? .chosen : .needed,
            tooltip: "Describe what you want Create to do. Aura proposes a blueprint: the kind of work, its tasks, "
                + "and the skills Create gets. You confirm it.",
            detail: "Write your goal in your own words, or start from one of the approved workflows. Aura reads it, "
                + "with a description of the source staged in Choice 3 (never its contents), and proposes one of "
                + "seven kinds of work: Research & Design, Discovery & Analysis, Build, Fix, Write, Review, or "
                + "Gather & Curate (Create reads what you staged in Choice 3 and files cited notes in Knowledge/Neo "
                + "and Wisdom/Neo, which reach your Vault only when you allow them at Ship). The "
                + "proposal lists the tasks and ticks the approved skills that fit; change them before you confirm. "
                + "Only the skills you confirm are installed for Create and its crew. A gap is a skill the goal needs "
                + "that isn't approved: Request opens it in the Workshop, where the audit and your approval work as "
                + "always. While the session runs you can add an approved skill to it; the goal itself is fixed.")

        let engineStatus: HOLChoiceStatus = input.running ? .locked
            : (input.engine == nil || input.engineProblem != nil) ? .needed : .chosen
        let engine = HOLChoice(
            id: .engine, number: 2, title: "Create engine",
            value: input.engine == nil ? "Not chosen" : engineName + (input.engineProblem == nil ? "" : " (unavailable)"),
            status: engineStatus,
            tooltip: "Claude Code or Codex runs Create. Your signed-in account sets the model and its limits.",
            detail: "Create runs in Aura's isolated Developer container on the engine you choose. Claude Code brings "
                + "its crew (Choice 4) and can be granted computer use (Choice 6). Codex runs Create alone, without "
                + "either. Credentials never enter the HOL shell. Fixed once the session runs."
                + (input.engineProblem.map { "\n\nNot available now: \($0)" } ?? ""))

        let source = HOLChoice(
            id: .source, number: 3, title: "Source",
            value: input.source ?? "None yet", status: .optional,
            tooltip: "Optional: a repository, library, file, folder or docs site for Create to read. Nothing is run.",
            detail: "Aura stages what you give it in the Vault's Create incoming folder, and only that path is "
                + "mounted read-only for Create. Stage a site reads up to 50 pages under an https address with the "
                + "Web Reader, and staging it approves that site. You can stage before launch or any time during "
                + "the session; during the session, Begin Create cycle sends the staged path to Create.")

        let crewStatus: HOLChoiceStatus = claude ? .chosen
            : shellOnly ? .unavailable("The shell-only session has no Create agent.")
            : input.engine == nil ? .unavailable("Follows Choice 2.") : needsClaude
        let crew = HOLChoice(
            id: .crew, number: 4, title: "Crew",
            value: claude ? "On" : "Off", status: crewStatus,
            tooltip: "Create's crew of subagents. On with Claude Code, off with Codex: it follows Choice 2.",
            detail: "With Claude Code, Create can delegate to its crew: the " + ["agent_smith", "agent_jones", "agent_brown"].map(DisplayNames.agent).joined(separator: ", ") + " review each "
                + "ticket, and the other roles help with their stages, using Create's own tools in the same "
                + "workspace. Codex has no subagents, so Create works alone and the review runs on Claude Code. "
                + "Nothing to pick here: change Choice 2 to change it.")

        let belief = HOLChoice(
            id: .belief, number: 5, title: "Belief",
            value: NeoBelief.label(input.belief),
            status: input.engine == nil ? .unavailable(shellOnly ? "The shell-only session has no Create agent." : "Needs the Create engine (Choice 2).") : .chosen,
            tooltip: "How many of its own change decisions Create may make. Low, the default, leaves every decision to you.",
            detail: NeoBelief.levels.map { "\($0.label): \($0.detail)" }.joined(separator: "\n")
                + "\n\nAt every level, Create's Allow needs the reviewed revision, and it can't approve protected or "
                + "binary files, files you held, or a Push. You can change the level during the session; it lasts "
                + "only this session, and Stop returns it to Low.")

        let computerStatus: HOLChoiceStatus
        let computerValue: String
        if input.engine != nil, !claude {
            computerStatus = needsClaude; computerValue = "Off"
        } else if !input.running {
            computerStatus = .later("Available once the session runs."); computerValue = "Off"
        } else {
            computerStatus = .optional
            computerValue = input.computer == "approved" && !input.computerApps.isEmpty
                ? input.computerApps.joined(separator: ", ") : input.computer == "requested" ? "Requested" : "Off"
        }
        let computer = HOLChoice(
            id: .computer, number: 6, title: "Computer use",
            value: computerValue, status: computerStatus,
            tooltip: "Optional: screenshots, mouse and keyboard in apps you name, for this session only.",
            detail: "Request it, tick the apps Create may use, then approve. Every action is checked by the server, "
                + "shown in the terminal and logged; clicks outside those apps, browsers, terminals, Aura itself "
                + "and password fields are refused. Revoke stops the next action. Only Claude Code can use it, "
                + "and the grant ends with the session.")

        choices = [workflow, engine, source, crew, belief, computer]
        firstOpen = input.running ? nil : choices.first { $0.status == .needed }?.id
        if input.running {
            launchBlocker = nil
        } else if input.workflow == nil {
            launchBlocker = "Choice 1: no approved session workflow is deployed and enabled."
        } else if input.engine == nil {
            launchBlocker = "Make Choice 2: pick the Create engine."
        } else if let problem = input.engineProblem {
            launchBlocker = "Choice 2: \(problem)"
        } else if !input.blueprintConfirmed {
            launchBlocker = "Make Choice 1: describe your goal and confirm the blueprint."
        } else {
            launchBlocker = nil
        }

        let computerLine: String
        if input.engine != nil, !claude {
            computerLine = "Computer use: not available on Codex."
        } else if !input.running {
            computerLine = "Computer use: off until the session runs."
        } else {
            computerLine = "Computer use: " + (computerValue == "Off" ? "off" : computerValue) + "."
        }
        let plan = input.blueprintKind.map { "A \($0) blueprint" } ?? "No blueprint yet"
        let shellWorkflow = input.workflow == Self.createWorkflowIdentifier ? "Create" : (input.workflow ?? "No workflow")
        var lines = [
            shellOnly ? "\(shellWorkflow) in the shell only, without an agent."
                : "\(plan) on \(input.engine == nil ? "no engine yet" : engineName), "
                + (claude ? "with the crew." : "without the crew."),
        ]
        if !shellOnly {
            lines.append(goalLine.isEmpty ? "Goal: not described yet." : "Goal: \(goalLine)")
            if input.running, let stage = input.stage {
                lines.append("Status: \(stage) · active skill: \(input.activeSkill ?? "none this stage").")
            }
        }
        summary = lines + [
            input.source.map { "Source: \($0)." } ?? "Source: none yet. You can stage one at any time.",
            "Belief: \(NeoBelief.label(input.belief)) (\(NeoBelief.summary(input.belief))).",
            computerLine,
            "Runs in a no-network Docker container.",
        ]
    }
}
