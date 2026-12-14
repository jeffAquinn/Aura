import Foundation
import Darwin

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
    /// Words Whisper should expect (its initial prompt). Without it, "Aura" came back as "Orin" in every
    /// take of the paired dictation trial (2026-12-14). Empty: no prompt.
    public let prompt: String

    public static let aurasNames = "Aura, Trinity, Neo, Synthesis."

    /// On silence Whisper can write its prompt back. Text made only of the prompt's words is that echo,
    /// not speech (code review, 2026-12-14). A take of nothing but these names is lost too; it is rare,
    /// and it reads as no speech, so it is said again.
    public static func echoesPrompt(_ text: String, prompt: String) -> Bool {
        func words(_ s: String) -> [Substring] { s.lowercased().split { !$0.isLetter && !$0.isNumber } }
        let said = words(text), names = Set(words(prompt))
        return !said.isEmpty && !names.isEmpty && said.allSatisfy(names.contains)
    }

    public init(model: WhisperModel = .medium, modelURL: URL, executableURL: URL,
                language: String = "en", threads: Int = max(1, ProcessInfo.processInfo.activeProcessorCount / 2),
                prompt: String = Self.aurasNames) {
        self.model = model
        self.modelURL = modelURL
        self.executableURL = executableURL
        self.language = language
        self.threads = max(1, threads)
        self.prompt = prompt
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
        ] + (prompt.isEmpty ? [] : ["--prompt", prompt])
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

public enum WhisperNativeError: Error, LocalizedError, Equatable, Sendable {
    case libraryMissing(URL)
    case symbolMissing(String)
    case modelLoadFailed(URL)
    case nativeTranscriptionFailed(Int32)

    public var errorDescription: String? {
        switch self {
        case let .libraryMissing(url): "Native Whisper bridge not found at \(url.path)."
        case let .symbolMissing(symbol): "Native Whisper bridge is missing symbol \(symbol)."
        case let .modelLoadFailed(url): "Native Whisper could not load the model at \(url.path)."
        case let .nativeTranscriptionFailed(code): "Native Whisper transcription failed with status \(code)."
        }
    }
}

public enum WhisperNativeLibraryLocator {
    public static let filename = "libaura_whisper_bridge.dylib"

    public static var bundledURL: URL {
        Bundle.main.bundleURL
            .appendingPathComponent("Contents/Frameworks", isDirectory: true)
            .appendingPathComponent(filename)
    }
}

/// The small Swift-facing contract implemented by the bundled C++ bridge. The protocol keeps the
/// actor testable without a multi-gigabyte model or a microphone, while production uses the native
/// Whisper.cpp implementation.
public protocol WhisperStreamingBinding: AnyObject {
    func load(modelURL: URL, threads: Int, prompt: String) throws
    func reset()
    func push(samples: [Float], finalize: Bool) throws -> String?
    func close()
}

/// Loads Aura's self-contained C++ bridge with the macOS dynamic loader. The bridge statically
/// links upstream Whisper.cpp and ggml, so this is not a Homebrew or system-library dependency.
public final class WhisperNativeBridge: WhisperStreamingBinding {
    private typealias Create = @convention(c) (UnsafePointer<CChar>?, Int32) -> OpaquePointer?
    private typealias Destroy = @convention(c) (OpaquePointer?) -> Void
    private typealias Reset = @convention(c) (OpaquePointer?) -> Void
    private typealias SetPrompt = @convention(c) (OpaquePointer?, UnsafePointer<CChar>?) -> Void
    private typealias Callback = @convention(c) (UnsafePointer<CChar>?, Bool, UnsafeMutableRawPointer?) -> Void
    private typealias Push = @convention(c) (OpaquePointer?, UnsafePointer<Float>?, Int32, Bool, Callback?, UnsafeMutableRawPointer?) -> Int32

    private final class Collector {
        var text: String?
    }

    private let libraryURL: URL
    private var library: UnsafeMutableRawPointer?
    private var context: OpaquePointer?
    private var create: Create?
    private var destroy: Destroy?
    private var resetFunction: Reset?
    private var push: Push?

    public init(libraryURL: URL = WhisperNativeLibraryLocator.bundledURL) {
        self.libraryURL = libraryURL
    }

    deinit { close() }

    public func load(modelURL: URL, threads: Int, prompt: String) throws {
        close()
        guard FileManager.default.fileExists(atPath: libraryURL.path) else {
            throw WhisperNativeError.libraryMissing(libraryURL)
        }
        guard let library = dlopen(libraryURL.path, RTLD_NOW | RTLD_LOCAL) else {
            throw WhisperNativeError.libraryMissing(libraryURL)
        }
        self.library = library
        do {
            create = try symbol("aura_whisper_create", as: Create.self)
            destroy = try symbol("aura_whisper_destroy", as: Destroy.self)
            resetFunction = try symbol("aura_whisper_reset", as: Reset.self)
            push = try symbol("aura_whisper_push", as: Push.self)
            let setPrompt = try symbol("aura_whisper_set_prompt", as: SetPrompt.self)
            let loaded = modelURL.path.withCString { path in
                create?(path, Int32(max(1, threads)))
            }
            guard let loaded else { throw WhisperNativeError.modelLoadFailed(modelURL) }
            context = loaded
            prompt.withCString { setPrompt(loaded, $0) }
        } catch {
            close()
            throw error
        }
    }

    public func reset() {
        guard let context else { return }
        resetFunction?(context)
    }

    public func push(samples: [Float], finalize: Bool) throws -> String? {
        guard let context, let push else {
            throw WhisperNativeError.nativeTranscriptionFailed(-1)
        }
        let collector = Collector()
        let pointer = Unmanaged.passUnretained(collector).toOpaque()
        let status = samples.withUnsafeBufferPointer { buffer in
            push(context, buffer.baseAddress, Int32(buffer.count), finalize, Self.callback, pointer)
        }
        guard status == 0 else { throw WhisperNativeError.nativeTranscriptionFailed(status) }
        return collector.text
    }

    public func close() {
        if let context { destroy?(context) }
        context = nil
        create = nil
        destroy = nil
        resetFunction = nil
        push = nil
        if let library { dlclose(library) }
        library = nil
    }

    private func symbol<T>(_ name: String, as type: T.Type) throws -> T {
        guard let library, let address = dlsym(library, name) else {
            throw WhisperNativeError.symbolMissing(name)
        }
        return unsafeBitCast(address, to: type)
    }

    private static let callback: Callback = { text, _, userData in
        guard let text, let userData else { return }
        let collector = Unmanaged<Collector>.fromOpaque(userData).takeUnretainedValue()
        collector.text = String(cString: text)
    }
}

public struct WhisperStreamSnapshot: Equatable, Sendable {
    public let text: String
    public let isFinal: Bool

    public init(text: String, isFinal: Bool) {
        self.text = text
        self.isFinal = isFinal
    }
}

public enum WhisperStreamingState: Equatable, Sendable {
    case idle
    case loading
    case ready
    case recording
    case failed(String)
}

/// Actor-isolated streaming engine for Phase 2.1. Audio capture and UI bindings remain outside
/// this service; callers push 16 kHz mono Float32 buffers and receive rolling text snapshots.
public actor WhisperStreamingEngine {
    public let configuration: WhisperConfiguration
    public private(set) var state: WhisperStreamingState = .idle

    private let binding: any WhisperStreamingBinding

    public init(configuration: WhisperConfiguration = .medium(),
                binding: (any WhisperStreamingBinding)? = nil,
                libraryURL: URL = WhisperNativeLibraryLocator.bundledURL) {
        self.configuration = configuration
        self.binding = binding ?? WhisperNativeBridge(libraryURL: libraryURL)
    }

    public func load() throws {
        state = .loading
        do {
            guard FileManager.default.fileExists(atPath: configuration.modelURL.path) else {
                throw WhisperEngineError.modelMissing(configuration.modelURL)
            }
            try binding.load(modelURL: configuration.modelURL, threads: configuration.threads, prompt: configuration.prompt)
            state = .ready
        } catch {
            state = .failed(error.localizedDescription)
            throw error
        }
    }

    public func push(samples: [Float], finalize: Bool = false) throws -> WhisperStreamSnapshot? {
        do {
            if state != .ready && state != .recording { try load() }
            state = .recording
            // Non-speech markers ("[BLANK_AUDIO]") never reach any caller: chat dictation or the HOL Terminal.
            let text = try binding.push(samples: samples, finalize: finalize).map(Dictation.spoken)
            if finalize { state = .ready }
            guard let text, !text.isEmpty, !WhisperConfiguration.echoesPrompt(text, prompt: configuration.prompt) else { return nil }
            return WhisperStreamSnapshot(text: text, isFinal: finalize)
        } catch {
            state = .failed(error.localizedDescription)
            throw error
        }
    }

    public func reset() {
        binding.reset()
        if state != .idle { state = .ready }
    }

    public func close() {
        binding.close()
        state = .idle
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
