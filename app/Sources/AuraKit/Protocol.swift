import Foundation

/// An action Aura wants to take that needs the user's approval.
public struct PendingAction: Codable, Sendable, Equatable {
    public let tool: String
    public let description: String
    /// The tool call's arguments (the Specification Approval card shows and edits some of them).
    public let args: [String: JSONValue]?
    /// make_plan's card: the plan as the server checked it (docs/orchestration.md T5).
    public let plan: PlanProposal?
    /// A card raised during a plan: the step it serves (T6).
    public let step: PlanStepRef?
    /// The request this action belongs to (the server's id): an answer names it, so it can't approve another.
    public var approvalID: String? = nil

    public init(tool: String, description: String, args: [String: JSONValue]? = nil, plan: PlanProposal? = nil,
                step: PlanStepRef? = nil) {
        self.tool = tool
        self.description = description
        self.args = args
        self.plan = plan
        self.step = step
    }

    /// A Developer build Aura is asking to start (a develop_skill call), if this is one.
    public var build: BuildProposal? { BuildProposal(self) }
    /// A job in the vault Aura is asking to hand to Claude Code or Codex, if this is one.
    public var developerTask: DeveloperTask? { DeveloperTask(self) }
}

extension [PendingAction] {
    func bound(to approval: String?) -> [PendingAction] {
        map { var action = $0; action.approvalID = approval; return action }
    }
}

/// Any JSON value (tool arguments arrive untyped).
public enum JSONValue: Codable, Sendable, Equatable {
    case string(String), number(Double), bool(Bool), array([JSONValue]), object([String: JSONValue]), null

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([JSONValue].self) { self = .array(a) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case let .string(s): try c.encode(s)
        case let .number(n): try c.encode(n)
        case let .bool(b): try c.encode(b)
        case let .array(a): try c.encode(a)
        case let .object(o): try c.encode(o)
        case .null: try c.encodeNil()
        }
    }

    public var string: String? { if case let .string(s) = self { s } else { nil } }
    public var bool: Bool? { if case let .bool(b) = self { b } else { nil } }

    /// The value as one line of display text (whole numbers without ".0").
    public var text: String {
        switch self {
        case let .string(s): s
        case let .number(n): n == n.rounded() && abs(n) < 1e15 ? String(Int(n)) : String(n)
        case let .bool(b): b ? "yes" : "no"
        case let .array(a): a.map(\.text).joined(separator: ", ")
        case let .object(o): o.sorted { $0.key < $1.key }.map { "\($0.key): \($0.value.text)" }.joined(separator: "; ")
        case .null: "none"
        }
    }
}

/// A tool's status line as people read it: "[Tool: File_System_Tool] Reading 'a.csv'..." ->
/// "Reading 'a.csv'…" (the chat and the Observer show it the same way).
public enum StatusLine {
    public static func readable(_ status: String) -> String {
        var s = status
        if s.hasPrefix("[Tool:"), let end = s.firstIndex(of: "]") {
            s = String(s[s.index(after: end)...]).trimmingCharacters(in: .whitespaces)
        }
        if s.hasPrefix("· ") { s = String(s.dropFirst(2)) }  // a Developer's live progress line
        if s.hasSuffix("...") { s = String(s.dropLast(3)) + "…" }
        return s
    }
}

/// The Specification Approval card's subject: who would build what, from which specification.
/// One file a Developer changed in the vault (an apply_change action): what it would do, and the diff.
public struct FileChange: Sendable, Equatable {
    public enum Kind: String, Sendable { case create, modify, delete, createFolder = "create_folder", deleteFolder = "delete_folder" }
    public let path: String
    public let kind: Kind
    public let headline: String  // "change 'Map_of_the_Ascent.md' (+1 −0)"
    public let diff: [String]  // "+added", "-removed", " context", "@@ … @@"

    public init?(_ action: PendingAction) {
        guard action.tool == "apply_change" else { return nil }
        let args = action.args ?? [:]
        path = args["path"]?.string ?? ""
        kind = Kind(rawValue: args["change"]?.string ?? "") ?? .modify
        let lines = action.description.components(separatedBy: "\n")
        headline = (lines.first ?? "").trimmingCharacters(in: CharacterSet(charactersIn: ":"))
        diff = lines.dropFirst().compactMap { line in
            line.hasPrefix("    │ ") ? String(line.dropFirst(6)) : line.hasPrefix("    │") ? "" : nil
        }
    }

    /// The detail after the path: "(+1 −0)", "(1.2 KB, +40 lines)".
    public var detail: String {
        guard let open = headline.range(of: " (", options: .backwards), headline.hasSuffix(")") else { return "" }
        return String(headline[open.upperBound..<headline.index(before: headline.endIndex)])
    }

    public var verb: String {
        switch kind {
        case .create: "New"
        case .modify: "Changed"
        case .delete: "Deleted"
        case .createFolder: "New folder"
        case .deleteFolder: "Removed folder"
        }
    }
}

/// Aura asking to hand a job in the vault to Claude Code or Codex (an ask_developer action).
public struct DeveloperTask: Sendable, Equatable {
    public let engine: String  // "claude" | "codex"
    public let task: String
    /// The server's card text: who gets what, and the limits (first line), then what leaves this Mac.
    public let summary: String
    public let notes: [String]

    public init?(_ action: PendingAction) {
        guard action.tool == "ask_developer" else { return nil }
        let args = action.args ?? [:]
        engine = EngineInfo.engineName(args["engine"]?.string)
        task = (args["task"]?.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let lines = action.description.components(separatedBy: "\n").filter { !$0.hasPrefix("    │") }
        summary = (lines.first ?? "").trimmingCharacters(in: CharacterSet(charactersIn: ":"))
        notes = lines.dropFirst().map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
}

public struct BuildProposal: Sendable, Equatable {
    public let skill: String
    public let specification: String
    public let engine: String  // "claude" | "codex"
    public let improve: Bool
    /// The server's card text above the specification: the limits, and exactly what leaves this Mac.
    public let summary: String
    public let notes: [String]

    public init?(_ action: PendingAction) {
        guard action.tool == "develop_skill" else { return nil }
        let args = action.args ?? [:]
        skill = args["name"]?.string ?? ""
        specification = (args["specification"]?.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        engine = args["engine"]?.string ?? "claude"
        improve = args["improve"]?.bool ?? false
        let lines = action.description.components(separatedBy: "\n").filter { !$0.hasPrefix("    │") }
        summary = lines.first ?? ""
        notes = lines.dropFirst().map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
}

/// The user's answer to one action on an approval card.
public enum ApprovalDecision: Sendable, Equatable, Encodable {
    case allow, deny
    /// Approve with some arguments changed (only the ones the tool allows, e.g. a specification).
    case allowEdited([String: String])

    public var approved: Bool { self != .deny }

    public func encode(to encoder: Encoder) throws {
        switch self {
        case .allow: var c = encoder.singleValueContainer(); try c.encode(true)
        case .deny: var c = encoder.singleValueContainer(); try c.encode(false)
        case let .allowEdited(args):
            struct Edited: Encodable { let approve = true; let args: [String: String] }
            try Edited(args: args).encode(to: encoder)
        }
    }
}

/// One Server-Sent Event from the Aura Server (see docs/sprint-3-design.md §3).
public enum AuraEvent: Sendable, Equatable {
    /// The local or cloud model Aura selected for an automatic turn.
    case model(ModelChoice)
    /// Measured local Ollama model performance for one completed inference call.
    case performance(LocalModelPerformance)
    case thinking
    /// A local llama.cpp request is still in prompt prefill, before its first model event.
    case prefill(elapsed: Int)
    case waking
    case status(String)
    case text(String)
    case approval([PendingAction])
    case error(String)
    /// Aura changed how it sounds (the set_voice tool).
    case voice(VoiceProfile)
    /// Aura's persona changed (an approved update_persona); carries the (possibly new) name.
    case persona(name: String)
    /// Aura proposed a skill: its audit has started (review it in the Workshop).
    case task(id: String, skill: String)
    /// Aura found the model in use will bottleneck the task it is about to start (docs/model-advice.md).
    case advice(ModelAdvice)
    /// Advice used for a task ended with it: Aura is back on this model (docs/model-advice.md T7).
    case adviceEnded(ModelChoice)
    /// A Developer build started (after the Specification Approval card); it continues in the Workshop.
    case build(id: String, skill: String)
    /// The turn was stopped (POST /v1/stop) after its cleanup; `partial`: something already ran.
    case stopped(partial: Bool)
    case done
}

/// The model-aware composer budget returned by Aura before a turn starts.
public struct ChatInputCapacity: Codable, Equatable, Sendable {
    public let provider: String
    public let model: String
    /// `nil` means Aura does not own a context window for this cloud provider.
    public let contextTokens: Int?
    public let overheadTokens: Int
    public let historyTokens: Int
    public let replyReserveTokens: Int
    public let availableInputTokens: Int
    /// `nil` means the model-aware local limit is disabled; the HTTP transport still has its cap.
    public let maxCharacters: Int?
    public let transportMaxCharacters: Int
    public let estimated: Bool

    public init(provider: String, model: String, contextTokens: Int?, overheadTokens: Int,
                historyTokens: Int, replyReserveTokens: Int, availableInputTokens: Int,
                maxCharacters: Int?, transportMaxCharacters: Int, estimated: Bool = false) {
        self.provider = provider
        self.model = model
        self.contextTokens = contextTokens
        self.overheadTokens = overheadTokens
        self.historyTokens = historyTokens
        self.replyReserveTokens = replyReserveTokens
        self.availableInputTokens = availableInputTokens
        self.maxCharacters = maxCharacters
        self.transportMaxCharacters = transportMaxCharacters
        self.estimated = estimated
    }
}

/// Evidence from Aura's local-model stream. Durations are measured around the actual request;
/// Ollama's OpenAI-compatible API supplies the token counts but not its native verbose timings.
public struct LocalModelPerformance: Codable, Equatable, Sendable {
    public let totalDuration: Double
    public let promptDuration: Double
    public let promptTokens: Int
    public let promptTokensPerSecond: Double
    public let generationDuration: Double
    public let outputTokens: Int
    public let outputTokensPerSecond: Double

    enum CodingKeys: String, CodingKey {
        case totalDuration = "total_duration"
        case promptDuration = "prompt_duration"
        case promptTokens = "prompt_tokens"
        case promptTokensPerSecond = "prompt_tokens_per_second"
        case generationDuration = "generation_duration"
        case outputTokens = "output_tokens"
        case outputTokensPerSecond = "output_tokens_per_second"
    }
}

/// One model's settings (GET/PUT /v1/models/settings, docs/model-settings.md): what's saved, what's
/// in effect (saved, or its recommended values), its recommended values, and what its provider takes.
public struct ModelSettingsInfo: Codable, Sendable, Equatable {
    public let provider: String
    public let model: String
    public let saved: [String: JSONValue]
    public let effective: [String: JSONValue]
    public let recommended: [String: JSONValue]
    public let accepted: [String]
    public let efforts: [String]
    public let ranges: [String: [Double]]
    /// Every setting the provider accepts: its value in effect and where it comes from (docs/model-advice.md
    /// item 7). Absent from an older server.
    public let inEffect: [String: SettingInEffect]?

    enum CodingKeys: String, CodingKey {
        case provider, model, saved, effective, recommended, accepted, efforts, ranges
        case inEffect = "in_effect"
    }

    public init(provider: String, model: String, saved: [String: JSONValue], effective: [String: JSONValue],
                recommended: [String: JSONValue], accepted: [String], efforts: [String], ranges: [String: [Double]],
                inEffect: [String: SettingInEffect]? = nil) {
        self.provider = provider
        self.model = model
        self.saved = saved
        self.effective = effective
        self.recommended = recommended
        self.accepted = accepted
        self.efforts = efforts
        self.ranges = ranges
        self.inEffect = inEffect
    }
}

/// One setting's value in effect, and its source: "saved" (by the user), "recommended" (Aura's value for
/// the model's family), "aura" (Aura's own default, sent), for the answering model's context budget
/// "runtime", "profile", "cap" or "fallback" (how its window was worked out), or "model" (not sent: the model's or server's
/// own default; its value when the server says).
public struct SettingInEffect: Codable, Sendable, Equatable {
    public let value: JSONValue?
    public let source: String

    public init(value: JSONValue?, source: String) {
        self.value = value
        self.source = source
    }
}

public struct ModelSettingsUpdate: Encodable, Sendable {
    public let provider: String
    public let model: String
    public let settings: [String: JSONValue]
}

/// The local models, as the Models window's Local page shows them (GET /v1/models/local).
public struct LocalModels: Codable, Sendable, Equatable {
    public struct Model: Codable, Sendable, Equatable, Identifiable {
        public let name: String
        public let gb: Double?
        public let loaded: Bool
        public var id: String { name }

        public init(name: String, gb: Double?, loaded: Bool) {
            self.name = name
            self.gb = gb
            self.loaded = loaded
        }
    }

    public struct Ollama: Codable, Sendable, Equatable {
        /// Optional for compatibility with servers built before provider install detection.
        public let installed: Bool?
        public let answering: Bool
        public let models: [Model]
        public init(installed: Bool? = nil, answering: Bool, models: [Model]) {
            self.installed = installed
            self.answering = answering
            self.models = models
        }
    }

    public struct LlamaCpp: Codable, Sendable, Equatable {
        public struct Server: Codable, Sendable, Equatable {
            public let running: Bool
            public let model: String?
            public init(running: Bool, model: String?) { self.running = running; self.model = model }
        }
        public let installed: Bool
        public let folder: String
        public let models: [Model]
        public let server: Server
        public init(installed: Bool, folder: String, models: [Model], server: Server) {
            self.installed = installed
            self.folder = folder
            self.models = models
            self.server = server
        }
    }

    public struct MLX: Codable, Sendable, Equatable {
        public struct Server: Codable, Sendable, Equatable {
            public let running: Bool
            public let model: String?
            public init(running: Bool, model: String?) { self.running = running; self.model = model }
        }
        public let installed: Bool
        public let models: [Model]
        public let server: Server
        public init(installed: Bool, models: [Model], server: Server) {
            self.installed = installed
            self.models = models
            self.server = server
        }
    }

    public struct OMLX: Codable, Sendable, Equatable {
        public struct Server: Codable, Sendable, Equatable {
            public let running: Bool
            public let model: String?
            public init(running: Bool, model: String?) { self.running = running; self.model = model }
        }
        public let installed: Bool
        public let models: [Model]
        public let server: Server
        /// Runtime telemetry from oMLX. These are resident bytes, not model file sizes.
        public struct Memory: Codable, Sendable, Equatable {
            public let currentBytes: Int64
            public let dynamicLimitBytes: Int64
            public let metalCapBytes: Int64
            public let modelBytes: Int64
            public let pressureLevel: String
            public let source: String

            public init(currentBytes: Int64, dynamicLimitBytes: Int64, metalCapBytes: Int64,
                        modelBytes: Int64, pressureLevel: String, source: String) {
                self.currentBytes = currentBytes
                self.dynamicLimitBytes = dynamicLimitBytes
                self.metalCapBytes = metalCapBytes
                self.modelBytes = modelBytes
                self.pressureLevel = pressureLevel
                self.source = source
            }
        }
        public let memory: Memory?
        public init(installed: Bool, models: [Model], server: Server, memory: Memory? = nil) {
            self.installed = installed
            self.models = models
            self.server = server
            self.memory = memory
        }
    }

    public let ollama: Ollama
    public let llamacpp: LlamaCpp
    public var mlx: MLX?
    public var omlx: OMLX?
    public let sleepMode: SleepMode
    public let idleUnload: String

    public init(ollama: Ollama, llamacpp: LlamaCpp, sleepMode: SleepMode, idleUnload: String, mlx: MLX? = nil, omlx: OMLX? = nil) {
        self.ollama = ollama
        self.llamacpp = llamacpp
        self.mlx = mlx
        self.omlx = omlx
        self.sleepMode = sleepMode
        self.idleUnload = idleUnload
    }
}

/// A chat saved in the vault's Chats folder (the new-chat menu's Recents).
public struct SavedChat: Codable, Sendable, Equatable, Identifiable {
    public let id: String
    public let title: String
    public let updated: String  // ISO 8601
    public let file: String  // vault-relative
    public let archived: Bool

    public init(id: String, title: String, updated: String, file: String, archived: Bool = false) {
        self.id = id
        self.title = title
        self.updated = updated
        self.file = file
        self.archived = archived
    }

    private enum CodingKeys: String, CodingKey { case id, title, updated, file, archived }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        id = try values.decode(String.self, forKey: .id)
        title = try values.decode(String.self, forKey: .title)
        updated = try values.decode(String.self, forKey: .updated)
        file = try values.decode(String.self, forKey: .file)
        archived = try values.decodeIfPresent(Bool.self, forKey: .archived) ?? false
    }

    /// "2 hours ago", for the menu.
    public var when: String {
        guard let date = ISO8601DateFormatter().date(from: updated) else { return "" }
        return RelativeDateTimeFormatter().localizedString(for: date, relativeTo: Date())
    }
}

public struct SavedChats: Codable, Sendable, Equatable {
    public let current: String
    public let chats: [SavedChat]

    public init(current: String, chats: [SavedChat]) {
        self.current = current
        self.chats = chats
    }
}

/// The conversation as the server keeps it: it survives a restart of the server.
public struct ConversationInfo: Codable, Sendable, Equatable {
    public struct Message: Codable, Sendable, Equatable {
        public let role: String  // "user" | "aura"
        public let text: String
        /// Where the user wrote it, when that wasn't this Mac ("slack").
        public var origin: String? = nil
        /// When it was said (UTC, ISO 8601); none for a message from before times were kept.
        public var time: String? = nil

        public init(role: String, text: String, origin: String? = nil, time: String? = nil) {
            self.role = role
            self.text = text
            self.origin = origin
            self.time = time
        }
    }

    public let messages: [Message]
    public let pending: PendingApproval?
    public let recoveryNote: String?
    /// The conversation's id, where the server sent it (stage J: a Create session takes its chat's project).
    public var conversation: String? = nil
}

/// An approval that is still waiting (e.g. across a restart), bound to its id.
public struct PendingApproval: Codable, Sendable, Equatable {
    public let approvalId: String?
    public let actions: [PendingAction]
    /// Where the card's turn began ("mac" or "slack").
    public var origin: String? = nil
}

/// Work a restart interrupted: a build (retry or dismiss) or a vault job (dismiss).
public struct RecoveryItem: Codable, Sendable, Equatable, Identifiable {
    public let kind: String  // "build" | "vault_task"
    public let id: String
    public let title: String
    public let message: String
    public let when: String
    public let scratchKept: Bool
    public let actions: [String]

    public init(kind: String, id: String, title: String, message: String, when: String = "", scratchKept: Bool = false,
                actions: [String] = ["dismiss"]) {
        self.kind = kind
        self.id = id
        self.title = title
        self.message = message
        self.when = when
        self.scratchKept = scratchKept
        self.actions = actions
    }
}

/// How Aura sounds. Owned by the server (voice.json); these are the install-time defaults.
public struct VoiceProfile: Codable, Sendable, Equatable {
    public var voice: String?
    public var speed: Double
    public var pitch: Double
    public var volume: Double
    public var speak: Bool

    public init(voice: String? = "kokoro:af_bella", speed: Double = 1.1241002457865168,
                pitch: Double = 1, volume: Double = 1, speak: Bool = true) {
        self.voice = voice
        self.speed = speed
        self.pitch = pitch
        self.volume = volume
        self.speak = speak
    }
}

/// A partial voice change from the settings UI: nil fields stay as they are.
public struct VoicePatch: Codable, Sendable, Equatable {
    public var voice: String?
    public var speed: Double?
    public var pitch: Double?
    public var volume: Double?
    public var speak: Bool?

    public init(voice: String? = nil, speed: Double? = nil, pitch: Double? = nil, volume: Double? = nil, speak: Bool? = nil) {
        self.voice = voice
        self.speed = speed
        self.pitch = pitch
        self.volume = volume
        self.speak = speak
    }
}

/// A voice the app can speak with, reported to the server so the agent only names real voices.
public struct VoiceInfo: Codable, Sendable, Equatable, Identifiable {
    public let id: String
    public let name: String
    public let language: String
    public let quality: String  // "premium" | "enhanced" | "default"
    public let gender: String
    public let novelty: Bool

    public init(id: String, name: String, language: String, quality: String, gender: String, novelty: Bool) {
        self.id = id
        self.name = name
        self.language = language
        self.quality = quality
        self.gender = gender
        self.novelty = novelty
    }
}

/// Aura's Expression layer (persona.json), as the settings panel shows it.
public struct PersonaInfo: Codable, Sendable, Equatable {
    public var name: String
    public var tone: String
    public var brevity: String
    public var formality: String
    public var backstory: String
    public var style: [String]
    public var constraints: [String]
    public var history: Int
    public var error: String?

    public static let initial = PersonaInfo(
        name: "Aura", tone: "", brevity: "", formality: "", backstory: "", style: [], constraints: [], history: 0)
}

public struct AppSettings: Codable, Sendable, Equatable {
    public let voice: VoiceProfile
    public let persona: PersonaInfo
    public let voicesRegistered: Int
    public let modelRouting: [String: ModelChoice]?
    public let startupModelProblem: String?
}

/// The model providers, in the order every picker shows them, with one name each.
public enum ModelProviders {
    public static let all: [(id: String, title: String)] = [
        ("ollama", "Ollama (local)"), ("llamacpp", "llama.cpp (local)"), ("mlx", "MLX (local)"), ("omlx", "oMLX (local)"), ("anthropic", "Anthropic (cloud)"),
    ]

    /// The short name, e.g. for "Not accepted by Claude models."
    public static func name(_ id: String) -> String {
        switch id {
        case "anthropic": "Claude"
        case "llamacpp": "llama.cpp"
        case "mlx": "MLX"
        case "omlx": "oMLX"
        case "ollama": "Ollama"
        default: id
        }
    }
}

/// Model advice (SSE `advice`, docs/model-advice.md): the bottleneck in plain words, and the model,
/// window and settings Aura recommends instead of the ones in use.
public struct ModelAdvice: Codable, Sendable, Equatable {
    public struct Current: Codable, Sendable, Equatable {
        public let provider: String
        public let model: String
        public let window: Int
    }

    public let id: String
    public let problem: String
    public let model: ModelChoice
    public let window: Int?  // nil: the model's own (a cloud model's isn't Aura's to set)
    public let settings: [String: JSONValue]
    public let summariesNow: Int
    public let summariesAfter: Int
    public let leavesMac: Bool  // a cloud model: the conversation goes to its provider
    public let current: Current
    public let reload: Bool  // Aura unloads the model in use and loads the recommended one
    /// R2: the private read this conversation holds, when the recommendation is a cloud model.
    public let `private`: String?

    enum CodingKeys: String, CodingKey {
        case id, problem, model, window, settings, current, reload, `private`
        case summariesNow = "summaries_now", summariesAfter = "summaries_after", leavesMac = "leaves_mac"
    }

    /// The recommendation in one line: "gemma4:26b with a 65,536-token window, effort low".
    public var recommendation: String {
        var text = model.model
        if let window { text += " with a \(window.formatted(.number.grouping(.automatic)))-token window" }
        let extras = settings.sorted { $0.key < $1.key }.map { "\($0.key) \($0.value.text)" }
        return extras.isEmpty ? text : text + ", " + extras.joined(separator: ", ")
    }
}

/// A model is selected by job role, not globally. Provider credentials stay on the server.
public struct ModelChoice: Codable, Sendable, Equatable {
    public var provider: String  // "ollama" | "llamacpp" | "mlx" | "omlx" | "anthropic"
    public var model: String

    public init(provider: String, model: String) {
        self.provider = provider
        self.model = model
    }
}

public struct ModelCatalog: Codable, Sendable, Equatable {
    public let roles: [String: ModelChoice]
    public let roleLabels: [String: String]
    public let ollamaModels: [String]
    public let anthropicModels: [String]
    public let anthropicKeySet: Bool
    /// Claude Code or Codex: the persisted account-backed coding harness, never a cloud chat model.
    public let codingEngine: String
    public let sleepMode: SleepMode
    public let startupModelProblem: String?
    /// Models the user's own llama-server is serving now; absent from servers that predate it.
    public var llamacppModels: [String]? = nil
    public var mlxModels: [String]? = nil
    public var omlxModels: [String]? = nil

    /// The suggestions for one provider's picker.
    public func models(for provider: String) -> [String] {
        switch provider {
        case "anthropic": anthropicModels
        case "llamacpp": llamacppModels ?? []
        case "mlx": mlxModels ?? []
        case "omlx": omlxModels ?? []
        default: ollamaModels
        }
    }
}

/// User-controlled local Ollama residency. It never applies to cloud models.
public struct SleepMode: Codable, Sendable, Equatable {
    public var enabled: Bool
    public var model: String

    public init(enabled: Bool = false, model: String) {
        self.enabled = enabled
        self.model = model
    }
}

public struct ModelRoutingUpdate: Encodable, Sendable {
    public let roles: [String: ModelChoice]

    public init(roles: [String: ModelChoice]) { self.roles = roles }
}

public struct Health: Codable, Sendable, Equatable {
    public let status: String
    public let model: String
    public let modelLoaded: Bool?
    public let searchMode: String
    public let vault: String
    public let busy: Bool
    public let awaitingApproval: Bool
    public let runtimeHealth: RuntimeHealth?
    public let governanceHealth: GovernanceHealth?
}

/// A determinate snapshot for provider and model downloads shown in Models → Local.
public struct DownloadProgress: Codable, Sendable, Equatable {
    public let active: Bool
    public let operation: String?
    public let phase: String?
    public let percent: Int?
    public let message: String?
    public let error: String?
}

/// Observable service state only. This is deliberately not an epistemic or philosophical claim.
public struct RuntimeHealth: Codable, Sendable, Equatable {
    public let state: String  // loaded | idle | unknown | unavailable
    public let provider: String
    public let model: String
    public let detail: String
}

public struct GovernanceHealth: Codable, Sendable, Equatable {
    public let state: String  // healthy | attention
    public let agent: AgentGovernanceHealth
    public let optionalConnectionAttention: [String]
}

public struct AgentGovernanceHealth: Codable, Sendable, Equatable {
    public let state: String
    public let agents: [String: Int]
    public let detail: String
}

/// Line-oriented SSE parser. The server sends exactly one `event:` line and one `data:` line
/// per event, so an event is complete at its data line; blank lines are not needed (some line
/// readers drop them).
/// Parses a stream one line at a time (AuraClient's SSE responses).
public protocol LineParser: Sendable {
    associatedtype Output: Sendable
    mutating func feed(_ line: String) -> Output?
    /// A line that couldn't be read at all (`StreamLines`): what, if anything, is handed on in its place.
    mutating func unreadable() -> Output?
    /// Whether something of the stream so far couldn't be read, so that it is not whole.
    var broken: Bool { get }
}

/// Cuts a stream into lines at the line feed byte and nowhere else, as the Windows library does
/// (`StreamLines` in windows/Aura.Core). Apple's line reader also ends a line at U+0085, U+2028 and
/// U+2029, which a reply's text can hold: read with it, a reply could be cut in two and its words
/// taken for lines of the stream (the reviews of 2026-12-26). The server writes those three escaped;
/// this holds whoever writes the stream.
public struct StreamLines: Sendable {
    /// The longest line taken, in bytes, unless another limit is given: the Windows library's number.
    /// The longest lines the server writes are cards that carry a file's content.
    public static let longest = 16 * 1024 * 1024

    public enum Line: Sendable, Equatable {
        case text(String)
        /// Its bytes are not text (nothing is put in their place), or it is longer than a line may be
        /// (nothing of it is kept, so a stream with no line feed can't fill the app's memory).
        case unreadable
    }

    private let limit: Int
    private var line: [UInt8] = []
    private var over = false

    public init(longest: Int = StreamLines.longest) { limit = max(1, longest) }

    /// Takes the next byte. Returns the line it ends, without its line feed, or nil while the line goes on.
    public mutating func take(_ byte: UInt8) -> Line? {
        if byte == 0x0A {
            defer { line.removeAll(keepingCapacity: line.count <= 65_536); over = false }
            if over { return .unreadable }
            return String(validating: line, as: UTF8.self).map(Line.text) ?? .unreadable
        }
        if over { return nil }
        if line.count < limit {
            line.append(byte)
        } else {
            over = true  // too long: what there is of it is let go, and the rest is passed over to its end
            line.removeAll()
        }
        return nil
    }

    /// Whether the stream stopped inside a line.
    public var unfinished: Bool { over || !line.isEmpty }
}

public struct SSEParser: LineParser {
    private var kind = "message"
    /// The correlation id of the turn being streamed (from its `thinking` event).
    public private(set) var turnID: String?
    /// The id binding the last approval card to this turn, its tools and their arguments.
    public private(set) var approvalID: String?
    /// A line couldn't be read, or an event this app knows had data it couldn't read. Such a line used
    /// to be passed over in silence, and the next one taken as if nothing had been lost.
    public private(set) var broken = false

    public init() {}

    public mutating func unreadable() -> AuraEvent? {
        broken = true
        kind = "message"  // whatever it was, the next data line is not of the kind named before it
        return nil
    }

    /// Feed one line, without its line terminator. Returns an event when one is complete.
    public mutating func feed(_ line: String) -> AuraEvent? {
        if line.hasPrefix("event:") {
            kind = line.dropFirst(6).trimmingCharacters(in: .whitespaces)
            return nil
        }
        guard line.hasPrefix("data:") else { return nil }  // blank lines, comments
        defer { kind = "message" }
        let data = Data(line.dropFirst(5).utf8)
        struct IDs: Decodable { let turn_id: String?; let approval_id: String? }
        if kind == "thinking" { turnID = (try? JSONDecoder().decode(IDs.self, from: data))?.turn_id }
        guard let read = Self.read(kind, data) else { return nil }  // a kind this app has no event for
        guard let event = read else {
            broken = true
            return nil
        }
        if kind == "approval" { approvalID = (try? JSONDecoder().decode(IDs.self, from: data))?.approval_id }
        return event
    }

    /// The kinds of event this app reads. A kind that is not here is passed over: a newer server may
    /// say more than this app knows.
    enum Kind: String, CaseIterable {
        case model, performance, thinking, prefill, waking, done, status, text, approval, error, stopped, voice, advice, advice_ended, task, persona
    }

    /// The event a data line of this kind holds. Nil: a kind this app has no event for. An event of
    /// nil inside: a kind it knows, whose data it couldn't read.
    static func read(_ kind: String, _ data: Data) -> AuraEvent?? {
        guard let kind = Kind(rawValue: kind) else { return .none }
        return .some(event(kind, data))
    }

    static func decode(_ kind: String, _ data: Data) -> AuraEvent? { read(kind, data) ?? nil }

    private static func event(_ kind: Kind, _ data: Data) -> AuraEvent? {
        struct TextBody: Decodable { let text: String }
        struct ApprovalBody: Decodable { let actions: [PendingAction]; let approval_id: String? }
        struct ErrorBody: Decodable { let message: String }
        let json = JSONDecoder()
        switch kind {
        case .model: return (try? json.decode(ModelChoice.self, from: data)).map { .model($0) }
        case .performance: return (try? json.decode(LocalModelPerformance.self, from: data)).map { .performance($0) }
        case .thinking: return .thinking
        case .prefill:
            struct PrefillBody: Decodable { let elapsed: Int }
            return (try? json.decode(PrefillBody.self, from: data)).map { .prefill(elapsed: $0.elapsed) }
        case .waking: return .waking
        case .done: return .done
        case .status: return (try? json.decode(TextBody.self, from: data)).map { .status($0.text) }
        case .text: return (try? json.decode(TextBody.self, from: data)).map { .text($0.text) }
        case .approval: return (try? json.decode(ApprovalBody.self, from: data)).map { .approval($0.actions.bound(to: $0.approval_id)) }
        case .error: return (try? json.decode(ErrorBody.self, from: data)).map { .error($0.message) }
        case .stopped:
            struct StoppedBody: Decodable { let partial: Bool? }
            return .stopped(partial: (try? json.decode(StoppedBody.self, from: data))?.partial ?? false)
        case .voice: return (try? json.decode(VoiceProfile.self, from: data)).map { .voice($0) }
        case .advice: return (try? json.decode(ModelAdvice.self, from: data)).map { .advice($0) }
        case .advice_ended:
            struct Ended: Decodable { let model: ModelChoice }
            return (try? json.decode(Ended.self, from: data)).map { .adviceEnded($0.model) }
        case .task:
            struct TaskBody: Decodable { let id: String; let skill: String; let kind: String? }
            return (try? json.decode(TaskBody.self, from: data)).map {
                $0.kind == "build" ? .build(id: $0.id, skill: $0.skill) : .task(id: $0.id, skill: $0.skill)
            }
        case .persona:
            struct PersonaBody: Decodable { let name: String }
            return (try? json.decode(PersonaBody.self, from: data)).map { .persona(name: $0.name) }
        }
    }
}

/// One frame of the mirror feed (GET /v1/turns/live): every turn's events as the server showed
/// them, already masked, so the panel can draw a turn it didn't start (a Slack command).
public struct MirrorFrame: Sendable, Equatable {
    public let kind: String  // "ready", "turn", "reset", "done", or any turn event's kind
    public let seq: Int
    public let turnID: String?
    public let origin: String?  // "mac" | "slack"
    /// The `turn` frame: what the user said (nil when the turn answers a card), and where.
    public let said: String?
    public let place: String?
    /// The turn event this frame carries, if it is one.
    public let event: AuraEvent?
    /// The `approval` frame: the id binding the card, so an answer here can't approve another.
    public let approvalID: String?
    /// The `activity` frame: one entry of Aura's audit log (the Observer).
    public var activity: ActivityEntry? = nil

    /// The kind of a frame the app makes itself, for a frame of the feed it couldn't read. Its `seq`
    /// is that of the last frame it could read, so the place in the feed doesn't move.
    public static let unreadable = "unreadable"
}

/// One entry of Aura's audit log (masked by the server as it was written): its time, its event
/// name, its kind (named by the server), and every other field as display text, in a stable order.
public struct ActivityEntry: Decodable, Sendable, Equatable {
    public let ts: String
    public let event: String
    public let category: String  // "alerts", "containers", "egress", "vault", "connections", "actions", "other"
    public let fields: [Field]

    public struct Field: Sendable, Equatable {
        public let key: String
        public let value: String
    }

    public init(ts: String, event: String, category: String = "other", fields: [Field]) {
        self.ts = ts
        self.event = event
        self.category = category
        self.fields = fields
    }

    public func field(_ key: String) -> String? { fields.first { $0.key == key }?.value }

    public init(from decoder: any Decoder) throws {
        let all = try decoder.singleValueContainer().decode([String: JSONValue].self)
        ts = all["ts"]?.text ?? ""
        event = all["event"]?.text ?? "?"
        category = all["category"]?.text ?? "other"
        fields = all.filter { !["ts", "event", "category"].contains($0.key) }.sorted { $0.key < $1.key }
            .map { Field(key: $0.key, value: $0.value.text) }
    }
}

/// GET /v1/activity: the newest audit entries, oldest first, and the feed's number to follow from.
public struct ActivityPage: Decodable, Sendable, Equatable {
    public let entries: [ActivityEntry]
    public let latest: Int

    public init(entries: [ActivityEntry], latest: Int) {
        self.entries = entries
        self.latest = latest
    }
}

/// Parses the mirror feed: the same event lines as a turn's stream, each with `seq`, `turn_id`
/// and `origin` in its data.
public struct MirrorParser: LineParser {
    private var kind = "message"
    /// The number of the last frame read, which a frame that couldn't be read is given.
    private var last: Int
    /// Never set: a frame that can't be read is handed on as one (`MirrorFrame.unreadable`), and the feed goes on.
    public let broken = false

    public init(after: Int = -1) { last = after }

    public mutating func unreadable() -> MirrorFrame? {
        kind = "message"
        return MirrorFrame(kind: MirrorFrame.unreadable, seq: last, turnID: nil, origin: nil, said: nil, place: nil, event: nil, approvalID: nil)
    }

    public mutating func feed(_ line: String) -> MirrorFrame? {
        if line.hasPrefix("event:") {
            kind = line.dropFirst(6).trimmingCharacters(in: .whitespaces)
            return nil
        }
        guard line.hasPrefix("data:") else { return nil }  // blank lines, keepalive comments
        defer { kind = "message" }
        let data = Data(line.dropFirst(5).utf8)
        struct Envelope: Decodable {
            let seq: Int?
            let turn_id: String?
            let origin: String?
            let text: String?
            let place: String?
            let approval_id: String?
            let entry: ActivityEntry?  // an `activity` frame's audit entry
        }
        guard let envelope = try? JSONDecoder().decode(Envelope.self, from: data), let seq = envelope.seq else { return unreadable() }
        last = max(last, seq)
        let isTurn = kind == "turn", isActivity = kind == "activity"
        // A turn event this app knows, whose data it couldn't read: not handed on as a frame that says nothing.
        if !isTurn, !isActivity, case .some(.none) = SSEParser.read(kind, data) { return unreadable() }
        return MirrorFrame(kind: kind, seq: seq, turnID: envelope.turn_id, origin: envelope.origin,
                           said: isTurn ? envelope.text : nil, place: isTurn ? envelope.place : nil,
                           event: isTurn || isActivity ? nil : SSEParser.decode(kind, data), approvalID: envelope.approval_id,
                           activity: isActivity ? envelope.entry : nil)
    }
}
