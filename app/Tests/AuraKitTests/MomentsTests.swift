import Foundation
import Testing
@testable import AuraKit

private final class MomentCapture: WhisperInputCapturing, @unchecked Sendable {
    var frame: WhisperInputFrameHandler?
    func start(inputDeviceID: UInt32?, onFrame: @escaping WhisperInputFrameHandler) throws { frame = onFrame }
    func stop() { frame = nil }
}

private final class MomentRecognizer: WhisperStreamingBinding {
    func load(modelURL: URL, threads: Int, prompt: String) throws {}
    func reset() {}
    func close() {}
    func push(samples: [Float], finalize: Bool) throws -> String? { finalize ? "um now I understand" : nil }
}

@MainActor
struct MomentsTests {
    @Test func retentionRequiresExplicitOptIn() throws {
        let old = Data(#"{"recognition":true,"personalized":true,"acoustic":true}"#.utf8)
        var options = try JSONDecoder().decode(MomentOptions.self, from: old)
        #expect(!MomentOptions().permanent && !options.permanent)
        #expect(options.recognition && options.personalized && options.acoustic)
        options.permanent = true
        let saved = try JSONEncoder().encode(options)
        #expect(try JSONDecoder().decode(MomentOptions.self, from: saved) == options)
    }

    private func sample() -> [Float] {
        var audio = [Float](repeating: 0, count: 48000)
        for index in audio.indices where !(16000..<32000).contains(index) {
            let frequency = index < 16000 ? 160.0 : 240.0
            let amplitude = index < 16000 ? 0.1 : 0.5
            audio[index] = Float(amplitude * sin(2 * .pi * frequency * Double(index) / 16000))
        }
        return audio
    }

    @Test func measuresOnlyUsableAudio() throws {
        let words = "um now I understand"
        for input in [[Float](), .init(repeating: 0, count: 32000), .init(repeating: 0.1, count: 24000),
                      .init(repeating: 0.1, count: 1_920_001)] {
            #expect(ProsodyAnalyzer.analyze(input, text: words) == nil)
        }
        let features = try #require(ProsodyAnalyzer.analyze(sample(), text: words))
        #expect(abs(features.pause - 1) < 0.1)
        #expect(features.energy > 10)
        #expect(features.pitch > 0.25)
        #expect(features.fillers == 0.25)
        #expect(TurnExpression(mode: "edited", delivery: features).delivery == nil)
    }

    @Test func measurementIsOptionalAndBoundToOneTake() async throws {
        let capture = MomentCapture()
        let engine = WhisperStreamingEngine(configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)),
                                            binding: MomentRecognizer())
        let input = WhisperInputController(engine: engine, capture: capture, requestPermission: { true })
        input.setInputDevice(7)
        let samples = sample()
        for scenario in ["disabled", "cancel", "edited", "superseded", "allowed"] {
            var final = ""
            input.startDictation(analyzeVoice: scenario != "disabled") { final = $0 }
            for _ in 0..<1000 where capture.frame == nil { try await Task.sleep(for: .milliseconds(5)) }
            let frame = try #require(capture.frame)
            frame(.init(deviceID: 7, rawFrameLength: samples.count, sampleRate: 16000, channelCount: 1,
                        rawPeak: 0.5, samples: samples, conversionFailed: false))
            if scenario == "cancel" { input.cancelDictation() } else { input.stop() }
            for _ in 0..<1000 where input.isDictating { try await Task.sleep(for: .milliseconds(5)) }
            if scenario == "superseded" {
                input.startDictation { _ in }
                input.cancelDictation()
            }
            if scenario != "cancel" { #expect(final == "um now I understand") }
            try await Task.sleep(for: .milliseconds(200))
            let features = input.takeMeasurement(for: scenario == "edited" ? "edited" : final)
            #expect((features != nil) == (scenario == "allowed"))
            #expect(input.takeMeasurement(for: final) == nil)
        }
    }
}
