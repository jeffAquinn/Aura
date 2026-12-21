import Foundation

public enum NeoSessionLaunchDecision: String, Codable, Sendable, Equatable {
    case pending
    case launched
    case declined
}

public enum NeoSessionLaunchPrompt {
    public static let title = "Create?"
    public static let message = "Docker is required to start Create. It provides the Vault-only execution boundary, disabled network, and isolated Developer path."
    /// The Launch card's message with the R2 disclosure of what leaves this Mac.
    /// `belief`: the level chosen in Choice 5, named here so the card never contradicts it.
    /// `sandbox`: the sandbox tool is on (GET /v1/hol/sandbox `tool`), so its sentence is shown (S6).
    public static func message(vault: HOLVaultSnapshot?, belief: String = "low", planner: String? = nil,
                               adviser: ModelChoice? = nil, engine: Bool = false, sandbox: Bool = false) -> String {
        let size = vault.map { "\($0.files) files, \(ByteCountFormatter.string(fromByteCount: Int64($0.bytes), countStyle: .file))" }
        let who = belief == "low" ? "after you allow each one"
            : "after you allow each one, or Create allows it within the \(NeoBelief.label(belief)) belief level you chose"
        return message + " Create works on a copy of your Aura_Vault" + (size.map { " (\($0))" } ?? "")
            + ", without Aura's own folders or the live skill registry. Claude Code or Codex may send what it reads"
            + " to Anthropic or OpenAI."
            + (sandbox ? " " + sandboxSentence : "")
            + (planner.map { " " + planDisclosure($0) } ?? "")
            + (engine ? " " + adviserDisclosure(adviser) : "")
            + (belief == "the_one" ? " " + theOneDisclosure : "")
            + " Changes reach the Vault only \(who), and changes nobody"
            + " has decided are kept after the session ends."
    }
    /// S6: where a command sent to the sandbox runs. One text for the Launch card and the blueprint card,
    /// shown only while the sandbox tool is on.
    public static let sandboxSentence = "Commands the agents send to the sandbox run in a Docker microVM on this Mac,"
        + " with no network and a read-only copy of the session's files."
    /// The blueprint card's last line in ChatView.
    public static func blueprintStart(sandbox: Bool) -> String {
        "\(DisplayNames.agent(.neo)) starts on Claude Code at Low belief, in a no-network Docker container on a copy of your Vault. "
            + (sandbox ? sandboxSentence + " " : "") + "Does this capture your intent?"
    }
    /// R2: when Create starts, the server asks Trinity for the plan by itself (create-full-cycle-design.md,
    /// P2). `planner` is Trinity's engine: the one chosen in ChatView's "Send to", or Codex when it is ready.
    public static func planDisclosure(_ planner: String) -> String {
        let named = planner == "claude" ? "Claude Code (Anthropic)" : "Codex (OpenAI)"
        return "When Create starts, your goal goes to Trinity on \(named) for the plan, without a further message from you."
    }
    /// R2 for Neo's consults (P11; Aura's ruling 1): the adviser can't open files, but it reads what Neo
    /// quotes from them. The words match `neo_consult.disclosure` on the server.
    public static func adviserDisclosure(_ adviser: ModelChoice?) -> String {
        guard let adviser else {
            return "\(DisplayNames.agent(.neo)) has no adviser this session: to give it one, pick a model in ChatView before you start."
        }
        let what = "its questions, the file excerpts it quotes, and the ticket's context (your goal, the plan's tickets"
            + " and the check's output)"
        if adviser.provider != "anthropic" {
            return "When \(DisplayNames.agent(.neo)) consults Trinity's adviser (\(adviser.model)), \(what) stay on this Mac."
        }
        return "When \(DisplayNames.agent(.neo)) consults Trinity's adviser (\(adviser.model)), \(what) go to Anthropic, without a further"
            + " message from you. Personal data is refused and secrets are masked first."
    }
    /// R2: what The ONE sends off this Mac without a further message. Shown on the Launch card and on
    /// "Turn on The ONE?", so a level raised mid-session is told the same (code review, 2026-12-08).
    public static var theOneDisclosure: String { "At \(DisplayNames.belief("the_one")), your goal and each change go to Codex (OpenAI) for the goals review"
        + " before Create allows it, without a further message from you." }
    public static let declineExplanation = "Create stopped: Docker is required to prepare it inside the Vault-only execution boundary."
}

/// The governed intent for an account-backed Neo session.
///
/// This is a client-side contract, not a permission grant. The server wire payload continues to
/// receive only the existing engine identifier; the fixed role values make the HOL projection
/// explicit before a session is started.
public struct NeoSessionLaunch: Codable, Sendable, Equatable {
    public static let supportedEngines = Set(["claude", "codex"])
    public static let requiredHOLDiver = "Neo"
    public static let requiredChatViewLead = "Trinity"
    public static let requiredOracleLayer = "Aura"

    public let engine: String
    public let holDiver: String
    public let chatviewLead: String
    public let oracleLayer: String
    public let singleRuntime: Bool
    public var decision: NeoSessionLaunchDecision

    public init(engine rawEngine: String, decision: NeoSessionLaunchDecision = .pending) throws {
        let engine = rawEngine.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard Self.supportedEngines.contains(engine) else {
            throw NeoSessionLaunchError.unsupportedEngine(rawEngine)
        }
        self.engine = engine
        holDiver = Self.requiredHOLDiver
        chatviewLead = Self.requiredChatViewLead
        oracleLayer = Self.requiredOracleLayer
        singleRuntime = true
        self.decision = decision
    }

    public func withDecision(_ decision: NeoSessionLaunchDecision) -> NeoSessionLaunch {
        var copy = self
        copy.decision = decision
        return copy
    }

    private enum CodingKeys: String, CodingKey {
        case engine, holDiver, chatviewLead, oracleLayer, singleRuntime, decision
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        let launch = try NeoSessionLaunch(engine: values.decode(String.self, forKey: .engine),
                                          decision: values.decodeIfPresent(NeoSessionLaunchDecision.self, forKey: .decision) ?? .pending)
        guard try values.decode(String.self, forKey: .holDiver) == Self.requiredHOLDiver,
              try values.decode(String.self, forKey: .chatviewLead) == Self.requiredChatViewLead,
              try values.decode(String.self, forKey: .oracleLayer) == Self.requiredOracleLayer,
              try values.decode(Bool.self, forKey: .singleRuntime) else {
            throw NeoSessionLaunchError.invalidProjection
        }
        self = launch
    }
}

public enum NeoSessionLaunchError: LocalizedError, Equatable, Sendable {
    case unsupportedEngine(String)
    case invalidProjection

    public var errorDescription: String? {
        switch self {
        case let .unsupportedEngine(engine):
            "Create requires Claude Code or Codex; received \(engine)."
        case .invalidProjection:
            "The Create workflow requires one HOL lead, Trinity in ChatView, Aura as \(DisplayNames.term("oracle")), and one runtime."
        }
    }
}
