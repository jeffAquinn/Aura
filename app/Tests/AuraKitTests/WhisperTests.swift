import Foundation
import Testing
@testable import AuraKit

private struct StubWhisperRunner: WhisperCppRunner {
    let output: WhisperProcessOutput

    func run(arguments: [String]) throws -> WhisperProcessOutput { output }
}

private final class StubStreamingBinding: WhisperStreamingBinding {
    private(set) var loaded = false
    private(set) var resetCount = 0
    let partialText: String
    let finalText: String

    init(partialText: String = "partial transcript", finalText: String = "final transcript") {
        self.partialText = partialText
        self.finalText = finalText
    }

    func load(modelURL: URL, threads: Int, prompt: String) throws { loaded = true }
    func reset() { resetCount += 1 }
    func push(samples: [Float], finalize: Bool) throws -> String? {
        loaded ? (finalize ? finalText : partialText) : nil
    }
    func close() { loaded = false }
}

/// Records the prompt the engine gives the native binding when it loads.
private final class PromptRecorder: WhisperStreamingBinding, @unchecked Sendable {
    private(set) var prompt: String?
    func load(modelURL: URL, threads: Int, prompt: String) throws { self.prompt = prompt }
    func reset() {}
    func push(samples: [Float], finalize: Bool) throws -> String? { nil }
    func close() {}
}

private final class StubInputCapture: WhisperInputCapturing, @unchecked Sendable {
    private var onFrame: WhisperInputFrameHandler?
    private(set) var started = false
    private(set) var inputDeviceID: UInt32?

    func start(inputDeviceID: UInt32?, onFrame: @escaping WhisperInputFrameHandler) throws {
        self.onFrame = onFrame
        self.inputDeviceID = inputDeviceID
        started = true
    }

    func stop() {
        started = false
        onFrame = nil
    }

    func emit(_ samples: [Float] = [0]) {
        let peak = samples.reduce(Float.zero) { max($0, abs($1)) }
        onFrame?(WhisperInputFrame(
            deviceID: inputDeviceID ?? 0,
            rawFrameLength: samples.count,
            sampleRate: 16_000,
            channelCount: 1,
            rawPeak: peak,
            samples: samples,
            conversionFailed: false
        ))
    }
}

@MainActor
private func waitForInputController(_ condition: @escaping @MainActor () -> Bool) async {
    for _ in 0..<100 {
        if condition() { return }
        try? await Task.sleep(nanoseconds: 10_000_000)
    }
}

struct WhisperTests {
    @Test func mediumConfigurationUsesTheLocalModelContract() {
        let model = URL(fileURLWithPath: "/tmp/ggml-medium.bin")
        let executable = URL(fileURLWithPath: "/opt/homebrew/bin/whisper-cli")
        let audio = URL(fileURLWithPath: "/tmp/recording.wav")
        let configuration = WhisperConfiguration(model: .medium, modelURL: model, executableURL: executable,
                                                 language: "en", threads: 4)

        #expect(WhisperModel.medium.filename == "ggml-medium.bin")
        #expect(configuration.arguments(for: audio) == [
            "-m", model.path, "-f", audio.path, "-l", "en", "-t", "4", "-nt",
            "--prompt", "Aura, Trinity, Neo, Synthesis.",
        ])
    }

    @Test func parserRemovesTimestampsAndDiagnostics() {
        let output = """
        whisper_init_from_file: loading model
        [00:00:00.000 --> 00:00:01.500]  Local speech works.
        [00:00:01.500 --> 00:00:03.000]  Keep the text in Aura.
        """

        #expect(WhisperTranscriptParser.text(from: output) == "Local speech works. Keep the text in Aura.")
    }

    @Test func engineLoadsAndTranscribesWithoutTouchingTheMainActor() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-whisper-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        let audio = directory.appendingPathComponent("recording.wav")
        try Data("model".utf8).write(to: model)
        try Data("audio".utf8).write(to: audio)

        let configuration = WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo"))
        let runner = StubWhisperRunner(output: WhisperProcessOutput(
            exitCode: 0,
            standardOutput: "[00:00:00.000 --> 00:00:01.000]  A local transcript.\n"
        ))
        let engine = WhisperEngine(configuration: configuration, runner: runner)

        try await engine.load()
        #expect(await engine.state == .ready)
        #expect(try await engine.transcribe(audioURL: audio) == "A local transcript.")
        #expect(await engine.state == .ready)
    }

    @Test func missingModelIsAnExplicitFailure() async {
        let configuration = WhisperConfiguration(
            modelURL: URL(fileURLWithPath: "/tmp/aura-missing-ggml-medium.bin"),
            executableURL: URL(fileURLWithPath: "/bin/echo")
        )
        let engine = WhisperEngine(configuration: configuration, runner: StubWhisperRunner(
            output: WhisperProcessOutput(exitCode: 0, standardOutput: "unused")
        ))

        do {
            try await engine.load()
            Issue.record("Expected a missing-model error")
        } catch let error as WhisperEngineError {
            #expect(error == .modelMissing(configuration.modelURL))
            #expect(await engine.state == .failed(error.localizedDescription))
        } catch {
            Issue.record("Unexpected error: \(error)")
        }
    }

    @Test func streamingEngineEmitsSnapshotsAndKeepsCommandsOutOfTheEngine() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-whisper-stream-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)

        let binding = StubStreamingBinding()
        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: binding
        )

        let partial = try await engine.push(samples: Array(repeating: 0, count: 3_200))
        #expect(partial == WhisperStreamSnapshot(text: "partial transcript", isFinal: false))
        let final = try await engine.push(samples: [], finalize: true)
        #expect(final == WhisperStreamSnapshot(text: "final transcript", isFinal: true))
        #expect(await engine.state == .ready)
    }

    // The user, 2026-12-14: the paired dictation trial heard "Aura" as "Orin" in every take. Whisper is
    // told the names it should expect, on the native path and the whisper-cli path alike.
    @Test func whisperIsToldAurasNames() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-whisper-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)
        let binding = PromptRecorder()
        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: binding
        )

        try await engine.load()
        #expect(binding.prompt == "Aura, Trinity, Neo, Synthesis.")
        #expect(WhisperConfiguration.medium().prompt == binding.prompt)
        let quiet = WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo"), prompt: "")
        #expect(!quiet.arguments(for: model).contains("--prompt"))
    }

    @Test func inputCommandsAreExactAndOnlyUsefulAfterFinalization() {
        #expect(WhisperInputCommand.parse("send") == .send)
        #expect(WhisperInputCommand.parse("  DELETE. ") == .delete)
        #expect(WhisperInputCommand.parse("send this") == nil)
        #expect(WhisperInputCommand.parse("delete the file") == nil)
    }

    @Test func draftGatePreservesEditsMadeDuringRecording() {
        var gate = WhisperDraftGate(initialText: "Hello")

        #expect(gate.accept(currentText: "Hello", nextGeneratedText: "Hello world") == "Hello world")
        #expect(gate.accept(currentText: "Hello wrld", nextGeneratedText: "Hello world again") == nil)
        #expect(gate.accept(currentText: "Hello wrld", nextGeneratedText: "Hello world again") == nil)

        gate.reset(to: "Hello wrld")
        #expect(gate.accept(currentText: "Hello wrld", nextGeneratedText: "Hello wrld again") == "Hello wrld again")
    }

    @Test @MainActor func inputControllerStreamsDraftAndFinalizesAfterStop() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-input-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)

        let binding = StubStreamingBinding(partialText: "partial transcript", finalText: "final transcript")
        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: binding
        )
        let capture = StubInputCapture()
        let controller = WhisperInputController(engine: engine, capture: capture, requestPermission: { true })
        var updates: [String] = []
        var commands: [WhisperInputCommand] = []

        controller.start(baseText: "Existing draft", onUpdate: { updates.append($0) }, onCommand: { commands.append($0) })
        await waitForInputController { controller.state == .recording && capture.started }
        #expect(controller.state == .recording)
        #expect(capture.started)

        capture.emit([0.1])
        await waitForInputController { updates.last == "Existing draft partial transcript" }
        #expect(updates.last == "Existing draft partial transcript")
        #expect(commands.isEmpty)
        #expect(controller.diagnostics.tapCallbackCount == 1)
        #expect(controller.diagnostics.rawSampleCount == 1)
        #expect(controller.diagnostics.convertedSampleCount == 1)
        #expect(controller.diagnostics.peakLevel == 0.1)

        controller.stop()
        await waitForInputController { controller.state == .idle && updates.last == "Existing draft final transcript" }
        #expect(controller.state == .idle)
        #expect(updates.last == "Existing draft final transcript")
        #expect(commands.isEmpty)
    }

    @Test @MainActor func inputControllerRepublishesLiveDraftWithoutStopping() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-live-publish-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)

        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: StubStreamingBinding(partialText: "live transcript", finalText: "final transcript")
        )
        let capture = StubInputCapture()
        let controller = WhisperInputController(
            engine: engine,
            capture: capture,
            requestPermission: { true },
            livePublishIntervalNanoseconds: 50_000_000
        )
        var updates: [String] = []

        controller.start(baseText: "Existing draft", onUpdate: { updates.append($0) }, onCommand: { _ in })
        await waitForInputController { controller.state == .recording && capture.started }
        capture.emit([0.1])
        await waitForInputController { updates.last == "Existing draft live transcript" }
        let updatesBeforeTimer = updates.count

        await waitForInputController { updates.count > updatesBeforeTimer }
        #expect(controller.state == .recording)
        #expect(updates.last == "Existing draft live transcript")

        controller.cancel()
        #expect(controller.state == .idle)
    }

    @Test @MainActor func inputControllerPassesTheSelectedRuntimeDeviceToCapture() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-routed-input-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)

        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: StubStreamingBinding()
        )
        let capture = StubInputCapture()
        let controller = WhisperInputController(engine: engine, capture: capture, requestPermission: { true })

        controller.setInputDevice(42)
        controller.start(baseText: "", onUpdate: { _ in }, onCommand: { _ in })
        await waitForInputController { controller.state == .recording && capture.started }

        #expect(capture.inputDeviceID == 42)
        controller.cancel()
    }

    @Test @MainActor func inputControllerExecutesVoiceCommandOnlyAfterFinalization() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-command-input-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)

        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: StubStreamingBinding(partialText: "send", finalText: "send")
        )
        let capture = StubInputCapture()
        let controller = WhisperInputController(engine: engine, capture: capture, requestPermission: { true })
        var updates: [String] = []
        var commands: [WhisperInputCommand] = []

        controller.start(baseText: "", onUpdate: { updates.append($0) }, onCommand: { commands.append($0) })
        await waitForInputController { controller.state == .recording && capture.started }
        capture.emit([0.1])
        await waitForInputController { updates == ["send"] }
        #expect(commands.isEmpty)
        #expect(updates == ["send"])

        controller.stop()
        await waitForInputController { commands == [.send] && controller.state == .idle }
        #expect(commands == [.send])
        #expect(controller.state == .idle)
    }

    @Test @MainActor func inputControllerSurfacesMissingModelInsteadOfFailingSilently() async throws {
        let model = FileManager.default.temporaryDirectory.appendingPathComponent("missing-ggml-medium-\(UUID().uuidString).bin")
        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: StubStreamingBinding()
        )
        let controller = WhisperInputController(engine: engine, capture: StubInputCapture(), requestPermission: { true })

        controller.start(baseText: "", onUpdate: { _ in }, onCommand: { _ in })
        await waitForInputController {
            if case .failed = controller.state { return true }
            return false
        }

        let expected = "Whisper model not found at \(model.path)."
        #expect(controller.state == .failed(expected))
        #expect(controller.failureMessage == expected)
    }

    @Test @MainActor func inputControllerReportsSilentCapture() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("aura-silent-input-(UUID().uuidString)")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = directory.appendingPathComponent("ggml-medium.bin")
        try Data("model".utf8).write(to: model)

        let engine = WhisperStreamingEngine(
            configuration: WhisperConfiguration(modelURL: model, executableURL: URL(fileURLWithPath: "/bin/echo")),
            binding: StubStreamingBinding(partialText: "hallucinated silence", finalText: "hallucinated silence")
        )
        let capture = StubInputCapture()
        let controller = WhisperInputController(engine: engine, capture: capture, requestPermission: { true })

        controller.start(baseText: "", onUpdate: { _ in }, onCommand: { _ in })
        await waitForInputController { controller.state == .recording && capture.started }
        capture.emit([0])
        controller.stop()

        await waitForInputController {
            if case .failed = controller.state { return true }
            return false
        }
        #expect(controller.failureMessage?.contains("Aura did not receive microphone audio. Check the selected input device and try again.") == true)
        #expect(controller.diagnostics.tapCallbackCount == 1)
        #expect(controller.diagnostics.rawSampleCount == 1)
        #expect(controller.diagnostics.convertedSampleCount == 1)
        #expect(controller.diagnostics.peakLevel == 0)
    }
}
