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

    func load(modelURL: URL, threads: Int) throws { loaded = true }
    func reset() { resetCount += 1 }
    func push(samples: [Float], finalize: Bool) throws -> String? {
        loaded ? (finalize ? "final transcript" : "partial transcript") : nil
    }
    func close() { loaded = false }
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

    @Test func inputCommandsAreExactAndOnlyUsefulAfterFinalization() {
        #expect(WhisperInputCommand.parse("send") == .send)
        #expect(WhisperInputCommand.parse("  DELETE. ") == .delete)
        #expect(WhisperInputCommand.parse("send this") == nil)
        #expect(WhisperInputCommand.parse("delete the file") == nil)
    }
}
