import Foundation

public enum NeoSessionLaunchDecision: String, Codable, Sendable, Equatable {
    case pending
    case launched
    case declined
}

public enum NeoSessionLaunchPrompt {
    public static let title = "Launch Neo Session?"
    public static let message = "Docker is required to prepare the Neo session. It provides the Vault-only execution boundary, disabled network, and isolated Developer path."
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
