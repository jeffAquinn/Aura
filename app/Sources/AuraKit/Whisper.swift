import Foundation

/// The local Whisper.cpp model selected for Aura's first speech-to-text foundation.
public enum WhisperModel: String, Sendable {
    case medium

    public var filename: String { "ggml-\(rawValue).bin" }
    public var approximateStorage: String { "1.5–2.5 GB" }
}

/// Stable locations for the speech runtime. The model is deliberately outside the Vault and
/// outside the app bundle: it is a user-managed local model, not project data or code.
public enum WhisperModelLocator {
    public static var modelDirectory: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Aura/SpeechModels", isDirectory: true)
    }

    public static var mediumModelURL: URL {
        modelDirectory.appendingPathComponent(WhisperModel.medium.filename)
    }

    /// Homebrew's Apple Silicon location first, then the Intel location. The fallback keeps the
    /// configuration deterministic when the user has not installed whisper.cpp yet.
    public static var defaultExecutableURL: URL {
        let candidates = [
            URL(fileURLWithPath: "/opt/homebrew/bin/whisper-cli"),
            URL(fileURLWithPath: "/usr/local/bin/whisper-cli"),
        ]
        return candidates.first(where: { FileManager.default.isExecutableFile(atPath: $0.path) })
            ?? candidates[0]
    }
}

public struct WhisperConfiguration: Sendable, Equatable {
    public let model: WhisperModel
    public let modelURL: URL
    public let executableURL: URL
    public let language: String
    public let threads: Int

    public init(model: WhisperModel = .medium, modelURL: URL, executableURL: URL,
                language: String = "en", threads: Int = max(1, ProcessInfo.processInfo.activeProcessorCount / 2)) {
        self.model = model
        self.modelURL = modelURL
        self.executableURL = executableURL
        self.language = language
        self.threads = max(1, threads)
    }

    public static func medium(modelURL: URL? = nil, executableURL: URL? = nil,
                              language: String = "en",
                              threads: Int = max(1, ProcessInfo.processInfo.activeProcessorCount / 2)) -> Self {
        Self(model: .medium,
             modelURL: modelURL ?? WhisperModelLocator.mediumModelURL,
             executableURL: executableURL ?? WhisperModelLocator.defaultExecutableURL,
             language: language,
             threads: threads)
    }

    /// The stable whisper-cli contract. Recording and UI policy are intentionally outside this
    /// service; Phase 2 can choose press-to-talk or another capture policy without changing it.
    public func arguments(for audioURL: URL) -> [String] {
        [
            "-m", modelURL.path,
            "-f", audioURL.path,
            "-l", language,
            "-t", String(threads),
            "-nt",
        ]
    }
}

public enum WhisperEngineState: Equatable, Sendable {
    case idle
    case loading
    case ready
    case transcribing
    case failed(String)
}

public enum WhisperEngineError: Error, LocalizedError, Equatable, Sendable {
    case modelMissing(URL)
    case executableMissing(URL)
    case audioMissing(URL)
    case processFailed(Int32, String)
    case emptyTranscript

    public var errorDescription: String? {
        switch self {
        case let .modelMissing(url): "Whisper model not found at \(url.path)."
        case let .executableMissing(url): "whisper-cli is not executable at \(url.path)."
        case let .audioMissing(url): "Audio input not found at \(url.path)."
        case let .processFailed(code, detail):
            detail.isEmpty ? "whisper-cli exited with status \(code)." : "whisper-cli exited with status \(code): \(detail)"
        case .emptyTranscript: "whisper-cli returned no transcript."
        }
    }
}

public struct WhisperProcessOutput: Sendable, Equatable {
    public let exitCode: Int32
    public let standardOutput: String
    public let standardError: String

    public init(exitCode: Int32, standardOutput: String, standardError: String = "") {
        self.exitCode = exitCode
        self.standardOutput = standardOutput
        self.standardError = standardError
    }
}

public protocol WhisperCppRunner: Sendable {
    func run(arguments: [String]) throws -> WhisperProcessOutput
}

public enum WhisperProcessError: Error, LocalizedError, Sendable {
    case launchFailed(String)

    public var errorDescription: String? {
        switch self {
        case let .launchFailed(message): "Could not start whisper-cli: \(message)"
        }
    }
}

/// Runs the user-installed whisper.cpp CLI. The engine owns this runner behind an actor, so a
/// synchronous Process call never blocks SwiftUI's main actor.
public struct ProcessWhisperCppRunner: WhisperCppRunner {
    public let executableURL: URL

    public init(executableURL: URL) {
        self.executableURL = executableURL
    }

    public func run(arguments: [String]) throws -> WhisperProcessOutput {
        let process = Process()
        process.executableURL = executableURL
        process.arguments = arguments
        let stdout = Pipe()
        let stderr = Pipe()
        process.standardOutput = stdout
        process.standardError = stderr

        do {
            try process.run()
        } catch {
            throw WhisperProcessError.launchFailed(error.localizedDescription)
        }

        let out = stdout.fileHandleForReading.readDataToEndOfFile()
        let err = stderr.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return WhisperProcessOutput(
            exitCode: process.terminationStatus,
            standardOutput: String(decoding: out, as: UTF8.self),
            standardError: String(decoding: err, as: UTF8.self)
        )
    }
}

/// Normalizes whisper.cpp's plain-text output while discarding its diagnostic lines and optional
/// timestamp prefixes. It intentionally returns text only; command interpretation belongs later.
public enum WhisperTranscriptParser {
    public static func text(from output: String) -> String {
        output
            .split(whereSeparator: \.isNewline)
            .map(String.init)
            .map { line in
                line.replacingOccurrences(
                    of: #"^\s*\[[0-9:.]+\s+-->\s+[0-9:.]+\]\s*"#,
                    with: "",
                    options: .regularExpression
                )
            }
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { line in
                guard !line.isEmpty else { return false }
                let diagnostics = ["whisper_", "ggml_", "system_info", "main:"]
                return !diagnostics.contains(where: { line.hasPrefix($0) })
            }
            .joined(separator: " ")
            .replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

/// Phase 1's local STT foundation. It loads and invokes Whisper.cpp but does not own microphone
/// capture, buttons, text-field bindings, or command semantics; those decisions are Phase 2.
public actor WhisperEngine {
    public let configuration: WhisperConfiguration
    public private(set) var state: WhisperEngineState = .idle

    private let runner: any WhisperCppRunner

    public init(configuration: WhisperConfiguration = .medium(),
                runner: (any WhisperCppRunner)? = nil) {
        self.configuration = configuration
        self.runner = runner ?? ProcessWhisperCppRunner(executableURL: configuration.executableURL)
    }

    public func load() throws {
        state = .loading
        do {
            guard FileManager.default.fileExists(atPath: configuration.modelURL.path) else {
                throw WhisperEngineError.modelMissing(configuration.modelURL)
            }
            guard FileManager.default.isExecutableFile(atPath: configuration.executableURL.path) else {
                throw WhisperEngineError.executableMissing(configuration.executableURL)
            }
            state = .ready
        } catch {
            state = .failed(error.localizedDescription)
            throw error
        }
    }

    public func transcribe(audioURL: URL) throws -> String {
        do {
            if state != .ready { try load() }
            guard FileManager.default.fileExists(atPath: audioURL.path) else {
                throw WhisperEngineError.audioMissing(audioURL)
            }

            state = .transcribing
            defer { if state == .transcribing { state = .ready } }
            let result = try runner.run(arguments: configuration.arguments(for: audioURL))
            guard result.exitCode == 0 else {
                throw WhisperEngineError.processFailed(result.exitCode, result.standardError.trimmingCharacters(in: .whitespacesAndNewlines))
            }
            let transcript = WhisperTranscriptParser.text(from: result.standardOutput)
            guard !transcript.isEmpty else { throw WhisperEngineError.emptyTranscript }
            return transcript
        } catch {
            state = .failed(error.localizedDescription)
            throw error
        }
    }
}
