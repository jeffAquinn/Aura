import Foundation

public enum NeoSessionLaunchDecision: String, Codable, Sendable, Equatable {
    case pending
    case launched
    case declined
}

public enum NeoSessionLaunchPrompt {
    public static let title = "Launch Neo Session?"
    public static let message = "Docker is required to prepare the Neo session. It provides the Vault-only execution boundary, disabled network, and isolated Developer path."
    /// The Launch card's message with the R2 disclosure of what leaves this Mac.
    /// `belief`: the level chosen in Choice 5, named here so the card never contradicts it.
    public static func message(vault: HOLVaultSnapshot?, belief: String = "low") -> String {
        let size = vault.map { "\($0.files) files, \(ByteCountFormatter.string(fromByteCount: Int64($0.bytes), countStyle: .file))" }
        let who = belief == "low" ? "after you allow each one"
            : "after you allow each one, or Neo allows it within the \(NeoBelief.label(belief)) belief level you chose"
        return message + " Neo works on a copy of your Aura_Vault" + (size.map { " (\($0))" } ?? "")
            + ", without Aura's own folders or the live skill registry. Claude Code or Codex may send what it reads"
            + " to Anthropic or OpenAI. Changes reach the Vault only \(who), and changes nobody"
            + " has decided are kept after the session ends."
    }
    public static let declineExplanation = "Neo Protocol stopped: Docker is required to prepare the Neo session inside the Vault-only execution boundary."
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
            "Neo sessions require Claude Code or Codex; received \(engine)."
        case .invalidProjection:
            "Neo sessions require Neo in HOL, Trinity in ChatView, Aura as Oracle, and one runtime."
        }
    }
}
