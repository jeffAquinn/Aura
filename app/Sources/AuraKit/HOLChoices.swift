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

    public init(workflow: String?, workflows: Int, engine: String?, engineLabel: String?, engineProblem: String?,
                source: String?, belief: String, computer: String, computerApps: [String], running: Bool) {
        self.workflow = workflow; self.workflows = workflows; self.engine = engine; self.engineLabel = engineLabel
        self.engineProblem = engineProblem; self.source = source; self.belief = belief; self.computer = computer
        self.computerApps = computerApps; self.running = running
    }
}

public struct HOLChoices: Equatable, Sendable {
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

        let workflow = HOLChoice(
            id: .workflow, number: 1, title: "Workflow",
            value: input.workflow ?? (input.workflows == 0 ? "None approved" : "Not chosen"),
            status: input.running ? .locked : input.workflow == nil ? .needed : .chosen,
            tooltip: "The approved HOL session skill Neo runs. It sets the session's purpose and prompt.",
            detail: "A workflow is a HOL session skill that passed the Governor audit and that you approved in the "
                + "Workshop. It's declarative: it describes the session and never runs as a shell script. To add "
                + "one, improve a skill in the Workshop with a [hol] declaration, approve and deploy it, then "
                + "refresh this terminal. Fixed once the session runs.")

        let engineStatus: HOLChoiceStatus = input.running ? .locked
            : (input.engine == nil || input.engineProblem != nil) ? .needed : .chosen
        let engine = HOLChoice(
            id: .engine, number: 2, title: "Neo's engine",
            value: input.engine == nil ? "Not chosen" : engineName + (input.engineProblem == nil ? "" : " (unavailable)"),
            status: engineStatus,
            tooltip: "Claude Code or Codex runs Neo. Your signed-in account sets the model and its limits.",
            detail: "Neo runs in Aura's isolated Developer container on the engine you choose. Claude Code brings "
                + "his crew (Choice 4) and can be granted computer use (Choice 6). Codex runs Neo alone, without "
                + "either. Credentials never enter the HOL shell. Fixed once the session runs."
                + (input.engineProblem.map { "\n\nNot available now: \($0)" } ?? ""))

        let source = HOLChoice(
            id: .source, number: 3, title: "Source",
            value: input.source ?? "None yet", status: .optional,
            tooltip: "Optional: a repository, library, file, folder or docs site for Neo to read. Nothing is run.",
            detail: "Aura stages what you give it in the Vault's Neo incoming folder, and only that path is "
                + "mounted read-only for Neo. Stage a site reads up to 50 pages under an https address with the "
                + "Web Reader, and staging it approves that site. You can stage before launch or any time during "
                + "the session; during the session, Begin Neo cycle sends the staged path to Neo.")

        let shellOnly = input.running && input.engine == nil
        let crewStatus: HOLChoiceStatus = claude ? .chosen
            : shellOnly ? .unavailable("The shell-only session has no Neo.")
            : input.engine == nil ? .unavailable("Follows Choice 2.") : needsClaude
        let crew = HOLChoice(
            id: .crew, number: 4, title: "Crew",
            value: claude ? "On" : "Off", status: crewStatus,
            tooltip: "Neo's crew of subagents. On with Claude Code, off with Codex: it follows Choice 2.",
            detail: "With Claude Code, Neo can delegate to his crew: Agents Smith, Jones and Brown review each "
                + "ticket, and the other roles help with their stages, using Neo's own tools in the same "
                + "workspace. Codex has no subagents, so Neo works alone and the review runs on Claude Code. "
                + "Nothing to pick here: change Choice 2 to change it.")

        let belief = HOLChoice(
            id: .belief, number: 5, title: "Belief",
            value: NeoBelief.label(input.belief),
            status: input.engine == nil ? .unavailable(shellOnly ? "The shell-only session has no Neo." : "Needs Neo's engine (Choice 2).") : .chosen,
            tooltip: "How many of his own change decisions Neo may make. Low, the default, leaves every decision to you.",
            detail: NeoBelief.levels.map { "\($0.label): \($0.detail)" }.joined(separator: "\n")
                + "\n\nAt every level, Neo's Allow needs the reviewed revision, and he can't approve protected or "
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
            detail: "Request it, tick the apps Neo may use, then approve. Every action is checked by the server, "
                + "shown in the terminal and logged; clicks outside those apps, browsers, terminals, Aura itself "
                + "and password fields are refused. Revoke stops the next action. Only Claude Code can use it, "
                + "and the grant ends with the session.")

        choices = [workflow, engine, source, crew, belief, computer]
        firstOpen = input.running ? nil : choices.first { $0.status == .needed }?.id
        if input.running {
            launchBlocker = nil
        } else if input.workflow == nil {
            launchBlocker = "Make Choice 1: pick a workflow."
        } else if input.engine == nil {
            launchBlocker = "Make Choice 2: pick Neo's engine."
        } else if let problem = input.engineProblem {
            launchBlocker = "Choice 2: \(problem)"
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
        summary = [
            shellOnly ? "\(input.workflow ?? "No workflow") in the shell only, without Neo."
                : "\(input.workflow ?? "No workflow") on \(input.engine == nil ? "no engine yet" : engineName), "
                + (claude ? "with the crew." : "without the crew."),
            input.source.map { "Source: \($0)." } ?? "Source: none yet. You can stage one at any time.",
            "Belief: \(NeoBelief.label(input.belief)) (\(NeoBelief.summary(input.belief))).",
            computerLine,
            "Runs in a no-network Docker container.",
        ]
    }
}
