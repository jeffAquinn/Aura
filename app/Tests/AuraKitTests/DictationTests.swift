import Foundation
import Testing
@testable import AuraKit

private final class DictationCapture: WhisperInputCapturing, @unchecked Sendable {
    var frame: WhisperInputFrameHandler?
    var device: UInt32?
    func start(inputDeviceID: UInt32?, onFrame: @escaping WhisperInputFrameHandler) throws {
        device = inputDeviceID
        frame = onFrame
    }
    func stop() { frame = nil }
    static func sample(_ level: Float = 0.1) -> WhisperInputFrame {
        .init(deviceID: 7, rawFrameLength: 1, sampleRate: 16000, channelCount: 1,
              rawPeak: level, samples: [level], conversionFailed: false)
    }
}

private final class DictationRecognizer: WhisperStreamingBinding {
    let words: String
    let pause: TimeInterval
    let gate: DispatchSemaphore?  // the decode ends only when the test says so
    init(_ words: String, pause: TimeInterval, gate: DispatchSemaphore? = nil) {
        self.words = words; self.pause = pause; self.gate = gate
    }
    func load(modelURL: URL, threads: Int, prompt: String) throws {}
    func reset() {}
    func close() {}
    func push(samples: [Float], finalize: Bool) throws -> String? {
        if !finalize { return "partial" }
        if let gate { _ = gate.wait(timeout: .now() + 30) } else { Thread.sleep(forTimeInterval: pause) }
        return words
    }
}

/// Hears one word for each second of audio.
private final class SecondsRecognizer: WhisperStreamingBinding {
    func load(modelURL: URL, threads: Int, prompt: String) throws {}
    func reset() {}
    func close() {}
    func push(samples: [Float], finalize: Bool) throws -> String? {
        Thread.sleep(forTimeInterval: 0.02)
        return Array(repeating: "word", count: samples.count / 16_000).joined(separator: " ")
    }
}

/// Gives one prepared answer for each pass, then repeats the last.
private final class ScriptedRecognizer: WhisperStreamingBinding {
    private var answers: [String]
    init(_ answers: [String]) { self.answers = answers }
    func load(modelURL: URL, threads: Int, prompt: String) throws {}
    func reset() {}
    func close() {}
    func push(samples: [Float], finalize: Bool) throws -> String? { answers.count > 1 ? answers.removeFirst() : answers[0] }
}

@MainActor
struct DictationTests {
    // The user, 2026-12-21: live words were wrong more often than the final ones. Measured: nearly all wrong words
    // are the newest, an ending Whisper guesses for a sentence still being said.
    @Test(arguments: [
        ("", "So I tried", 0),
        ("get fixed after I press the wrong button.", "get fixed after I press stop. I kept wanting", 5),
        ("So I tried the textbox. And it mostly works", "So I tried the text box, and it mostly works, but the", 10),
        ("it works", "It works, mostly", 2), ("one two three", "four five six", 0), ("a b c d", "a b", 2),
        ("I want to go home and", "I want to go home and I want to", 6),  // said before, but new at this place
        ("so then I want to go", "so then I want to go I want to go I want to go", 6),
    ])
    func wordsTwoPassesAgreeOnAreSure(_ before: String, _ now: String, _ sure: Int) {
        #expect(Dictation.agreed(now, with: before) == sure)
    }

    @Test func newestWordsAreUnsureUntilASecondPassAndAPassThatHearsNothingKeepsThem() async throws {
        let capture = DictationCapture()
        let engine = WhisperStreamingEngine(
            configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)),
            binding: ScriptedRecognizer(["after I press the wrong button", "after I press stop and go", "[Music]", "after I press stop and go on"]))
        let input = WhisperInputController(engine: engine, capture: capture, requestPermission: { true },
                                           dictationTimeout: .seconds(30), previewPause: .milliseconds(20))
        input.setInputDevice(7)
        input.startDictation { _ in }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        try await wait { input.transcript == "after I press the wrong button" }
        #expect(input.sureWords == 0)
        capture.frame?(DictationCapture.sample())
        try await wait { input.transcript == "after I press stop and go" }
        #expect(input.sureWords == 3)
        capture.frame?(DictationCapture.sample())
        try await Task.sleep(for: .milliseconds(150))
        #expect(input.transcript == "after I press stop and go" && input.sureWords == 3)
        capture.frame?(DictationCapture.sample())
        try await wait { input.transcript == "after I press stop and go on" }
        #expect(input.sureWords == 6)
        input.cancelDictation()
        #expect(input.sureWords == 0)
    }

    @Test func wordsTwoLaterPassesCannotHearAreCleared() async throws {
        let capture = DictationCapture()
        let engine = WhisperStreamingEngine(configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)),
                                            binding: ScriptedRecognizer(["Thank you.", "[BLANK_AUDIO]"]))
        let input = WhisperInputController(engine: engine, capture: capture, requestPermission: { true },
                                           dictationTimeout: .seconds(30), previewPause: .milliseconds(20))
        input.setInputDevice(7)
        input.startDictation { _ in Issue.record("Unexpected draft edit") }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        try await wait { input.transcript == "Thank you." }
        for _ in 0..<2 { capture.frame?(DictationCapture.sample()); try await Task.sleep(for: .milliseconds(100)) }
        #expect(input.transcript.isEmpty)
        input.setInputDevice(nil)  // the microphone goes away: a phantom phrase must not reach the draft
        #expect(!input.isActive)
    }

    // Code review, 2026-12-21: settling a long stretch dropped the words after the cut from the screen.
    @Test func shownWordsStayWhenALongStretchIsSettled() async throws {
        let capture = DictationCapture()
        let engine = WhisperStreamingEngine(configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)), binding: SecondsRecognizer())
        let input = WhisperInputController(engine: engine, capture: capture, requestPermission: { true },
                                           dictationTimeout: .seconds(30), previewPause: .milliseconds(20))
        input.setInputDevice(7)
        func speak(_ seconds: Int, quietAt: Int? = nil) {
            var samples = [Float](repeating: 0.1, count: seconds * 16_000)
            if let quietAt { for i in (quietAt * 16_000 - 1_600)..<(quietAt * 16_000 + 1_600) { samples[i] = 0 } }
            capture.frame?(.init(deviceID: 7, rawFrameLength: 1, sampleRate: 16000, channelCount: 1, rawPeak: 0.1,
                                 samples: samples, conversionFailed: false))
        }
        func shown() -> Int { input.transcript.split(separator: " ").count }
        input.startDictation { _ in }
        try await wait { capture.frame != nil }
        speak(24, quietAt: 20)
        try await wait { shown() == 24 }
        speak(2)
        var least = 24
        for _ in 0..<150 { least = min(least, shown()); try await Task.sleep(for: .milliseconds(2)) }
        #expect(least >= 23 && shown() >= 25)  // a cut may split one second in two
        input.cancelDictation()
    }

    private func fixture(_ words: String = "send", granted: Bool = true, pause: TimeInterval = 0,
                         timeout: Duration = .seconds(3), previews: Duration = .seconds(60),
                         gate: DispatchSemaphore? = nil) -> (WhisperInputController, DictationCapture) {
        let capture = DictationCapture()
        let engine = WhisperStreamingEngine(
            configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)),
            binding: DictationRecognizer(words, pause: pause, gate: gate))
        let input = WhisperInputController(engine: engine, capture: capture, requestPermission: { granted },
                                           dictationTimeout: timeout, previewPause: previews)
        input.setInputDevice(7)
        return (input, capture)
    }

    private func wait(_ condition: () -> Bool) async throws {
        for _ in 0..<1_000 {  // up to 5 s: the full suite runs these beside 360 others
            if condition() { return }
            try await Task.sleep(for: .milliseconds(5))
        }
        try #require(condition())
    }

    @Test(arguments: ["Send.", "delete", "Ask Aura about Friday"])
    func onlyFinalTextJoinsTheLatestEdit(_ words: String) async throws {
        let (input, capture) = fixture(words, pause: 0.04)
        var draft = "before"
        input.startDictation { draft = Dictation.appending($0, to: draft) }
        try await wait { capture.frame != nil }
        #expect(capture.device == 7)
        draft += " during"
        capture.frame?(DictationCapture.sample())
        input.stop()
        input.stop()
        #expect(capture.frame == nil)
        #expect(draft == "before during")
        draft += " after\n"
        try await wait { !input.isActive }
        #expect(draft == "before during after\n" + words)
        #expect(Dictation.appending(words, to: "Today") == "Today " + words)
        #expect(Dictation.appending("  ", to: "Today ") == "Today ")
    }

    @Test func deniedSilentEmptyAndLostInputLeaveDraftAlone() async throws {
        for test in ["denied", "silence", "empty", "lost"] {
            let (input, capture) = fixture(test == "empty" ? "" : "wrong", granted: test != "denied")
            input.startDictation { _ in Issue.record("Unexpected draft edit") }
            if test != "denied" {
                try await wait { capture.frame != nil }
                capture.frame?(DictationCapture.sample(test == "silence" ? 0 : 0.1))
                if test == "lost" { input.setInputDevice(nil) } else { input.stop() }
            }
            try await wait { input.failureMessage != nil }
            #expect(capture.frame == nil && !input.isActive)
        }
    }

    // The paired trial, 2026-12-14: three silent takes put "[BLANK_AUDIO]" or "[silence]" into the draft.
    // Whisper's non-speech markers are not words: alone they are no speech, and they never reach the draft.
    // Code review, 2026-12-14: on silence Whisper can repeat its names hint, so a take of nothing but
    // those names is the hint, not speech.
    @Test(arguments: ["[BLANK_AUDIO]", " [silence] ", "(music)", "[BLANK_AUDIO] [silence]", "Aura, Trinity, Neo, Synthesis.", "aura trinity"])
    func nonSpeechMarkersAreNoSpeech(_ marker: String) async throws {
        let (input, capture) = fixture(marker)
        input.startDictation { _ in Issue.record("Unexpected draft edit") }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        input.stop()
        try await wait { input.failureMessage != nil }
        #expect(!input.isActive)
    }

    // The user, 2026-12-21: the words appear in the box while they are said.
    @Test func wordsAppearWhileSpeakingAndTheFinalTextComesOnce() async throws {
        let (input, capture) = fixture("Ask Aura about Friday", previews: .milliseconds(10))
        var finals: [String] = []
        input.startDictation { finals.append($0) }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        try await wait { input.transcript == "Ask Aura about Friday" }
        #expect(input.state == .recording && finals.isEmpty)
        input.stop()
        try await wait { !input.isActive }
        #expect(finals == ["Ask Aura about Friday"])
    }

    @Test func cancelDropsTheShownWordsAndAFailureKeepsThem() async throws {
        for cancel in [true, false] {
            let (input, capture) = fixture("Ask Aura", previews: .milliseconds(10))
            var finals: [String] = []
            input.startDictation { finals.append($0) }
            try await wait { capture.frame != nil }
            capture.frame?(DictationCapture.sample())
            try await wait { input.transcript == "Ask Aura" }
            if cancel { input.cancelDictation() } else { input.setInputDevice(nil) }  // the microphone went away
            #expect(finals == (cancel ? [] : ["Ask Aura"]) && !input.isActive)
        }
    }

    @Test func aLongStretchIsCutAtItsQuietestMoment() {
        var audio = [Float](repeating: 0.3, count: 26 * 16_000)
        #expect(Dictation.quietCut(Array(audio[..<(24 * 16_000)])) == nil)
        for i in (22 * 16_000)..<(22 * 16_000 + 8_000) { audio[i] = 0 }
        let cut = Dictation.quietCut(audio) ?? 0
        #expect(cut > 22 * 16_000 && cut < 22 * 16_000 + 8_000)
    }

    // The user, 2026-12-14: the box shows the recording like ChatGPT, a live waveform of the mic level.
    @Test func theWaveformFollowsTheMicAndStartsEmpty() async throws {
        let (input, capture) = fixture("words")
        input.startDictation { _ in }
        try await wait { capture.frame != nil }
        for level: Float in [0.1, 0.6, 0.3] { capture.frame?(DictationCapture.sample(level)) }
        try await wait { input.levels.count == 3 }
        #expect(input.levels == [0.1, 0.6, 0.3])
        for batch in 1...((WhisperInputController.levelHistory + 40) / 40) {  // the capture stream holds 128 frames
            for _ in 0..<40 { capture.frame?(DictationCapture.sample(0.2)) }
            try await wait { input.levels.count >= min(3 + batch * 40, WhisperInputController.levelHistory) }
        }
        try await wait { input.levels.last == 0.2 && input.levels.count == WhisperInputController.levelHistory }
        input.cancelDictation()
        input.startDictation { _ in }
        #expect(input.levels.isEmpty)
        input.cancelDictation()
    }

    // Code review, 2026-12-14, of the engine restart that fixed zero-audio takes: a restart belongs to its own take,
    // has a budget per take, and may only follow the same microphone to a new device ID, never another mic.
    @Test func theEngineRestartStaysWithItsTakeAndItsMicrophone() {
        var policy = CaptureRestartPolicy()
        let first = policy.begin()
        do { let restarted = policy.restart(for: first, active: true, running: true); #expect(!restarted) }  // the engine is still running
        do { let restarted = policy.restart(for: first, active: false, running: false); #expect(!restarted) }  // the take has ended
        for _ in 0..<CaptureRestartPolicy.maximumRestarts { let restarted = policy.restart(for: first, active: true, running: false); #expect(restarted) }
        do { let restarted = policy.restart(for: first, active: true, running: false); #expect(!restarted) }  // the budget is spent
        let second = policy.begin()
        #expect(!policy.isCurrent(first) && policy.isCurrent(second))
        do { let restarted = policy.restart(for: first, active: true, running: false); #expect(!restarted) }  // a stale take cannot restart the next
        do { let restarted = policy.restart(for: second, active: true, running: false); #expect(restarted) }  // the next take has its own budget
        #expect(CaptureRestartPolicy.mayFollow(from: "BeatsUID:input", to: "BeatsUID:input"))
        #expect(!CaptureRestartPolicy.mayFollow(from: "USB-Mic-UID", to: "BuiltInMicrophoneDevice"))
        #expect(!CaptureRestartPolicy.mayFollow(from: nil, to: "BuiltInMicrophoneDevice"))
    }

    // The paired trial, 2026-12-14: the first take after ChatGPT used the Bluetooth mic got no audio within
    // the 3 s check. A mic gets longer to deliver its first audio; after that a 3 s gap still means it stopped.
    @Test func aSlowMicGetsAGraceBeforeNoAudio() async throws {
        #expect(WhisperInputController.firstAudioGrace >= .seconds(8))
        let capture = DictationCapture()
        let input = WhisperInputController(
            engine: WhisperStreamingEngine(configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)),
                                           binding: DictationRecognizer("words", pause: 0)),
            capture: capture, requestPermission: { true }, firstAudioGrace: .milliseconds(200))
        let clock = ContinuousClock(), started = clock.now
        input.startDictation { _ in Issue.record("Unexpected draft edit") }
        try await wait { capture.frame != nil }
        try await wait { input.failureMessage != nil }
        #expect(clock.now - started < .seconds(1))  // the injected grace, not the 3 s interval
        #expect(input.failureMessage?.hasPrefix(WhisperInputError.noAudioSignal.localizedDescription) == true)
        #expect(capture.frame == nil && !input.isActive)
    }

    // The user, 2026-12-14: "[BLANK_AUDIO]" and "[silence]" never appear in text, the HOL Terminal's live
    // transcription included. The shared engine drops them for every caller.
    @Test func theEngineDropsMarkersForEveryCaller() async throws {
        let modelURL = URL(fileURLWithPath: #filePath)
        let speech = WhisperStreamingEngine(configuration: .medium(modelURL: modelURL),
                                            binding: DictationRecognizer("[BLANK_AUDIO] Show the logs [silence]", pause: 0))
        #expect(try await speech.push(samples: [0.1], finalize: true)?.text == "Show the logs")
        let silence = WhisperStreamingEngine(configuration: .medium(modelURL: modelURL),
                                             binding: DictationRecognizer("[BLANK_AUDIO]", pause: 0))
        #expect(try await silence.push(samples: [0.1], finalize: true) == nil)
    }

    // Aura's round-2 HOLD, 2026-12-15: the filter took any uppercase bracketed text, so "[API]" or
    // "[TODO]" vanished from what the user said. Only recognised non-speech markers go, in either case,
    // for chat dictation and the HOL Terminal alike.
    @Test(arguments: ["Check the [API] docs", "[TODO] call Sam", "Ship [V2] today", "Add [WIP] to the title",
                      "Keep [these] words", "Read [README] first"])
    func bracketedWordsThatAreNotMarkersStay(_ said: String) async throws {
        #expect(Dictation.spoken(said) == said)
        let speech = WhisperStreamingEngine(configuration: .medium(modelURL: URL(fileURLWithPath: #filePath)),
                                            binding: DictationRecognizer("[BLANK_AUDIO] \(said) [silence]", pause: 0))
        #expect(try await speech.push(samples: [0.1], finalize: true)?.text == said)
        let (input, capture) = fixture("[MUSIC] \(said)")
        var draft = ""
        input.startDictation { draft = Dictation.appending($0, to: draft) }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        input.stop()
        try await wait { !input.isActive }
        #expect(draft == said)
    }

    @Test(arguments: ["[BLANK_AUDIO]", "[ Silence ]", "[MUSIC]", "[Music]", "(music)", "[NOISE]", "[INAUDIBLE]",
                      "[LAUGHTER]", "(laughs)", "[APPLAUSE]", "[no speech]", "[SOUND]", "[typing]",
                      "[BACKGROUND NOISE]", "[SPEAKING FOREIGN LANGUAGE]", "(coughs)", "[sighs]", "[breathing]",
                      // code review, 2026-12-15: modifiers and plurals Whisper writes around the same words
                      "[MUSIC PLAYING]", "[PAUSE]", "[ Pause ]", "[CLICKING]", "[BELL RINGING]", "(upbeat music)",
                      "(clapping)", "(speaking in foreign language)", "[noises]", "(sounds)", "[Laughing]"])
    func recognisedMarkersStillGo(_ marker: String) {
        #expect(Dictation.spoken("Hello \(marker) there") == "Hello there")
    }

    @Test func aMarkerInsideSpeechIsDropped() async throws {
        let (input, capture) = fixture("[BLANK_AUDIO] Ask Aura about Friday. [silence]")
        var draft = "Agenda"
        input.startDictation { draft = Dictation.appending($0, to: draft) }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        input.stop()
        try await wait { !input.isActive }
        #expect(draft == "Agenda Ask Aura about Friday.")
        #expect(WhisperConfiguration.echoesPrompt("Ask Aura and Trinity", prompt: WhisperConfiguration.aurasNames) == false)
        #expect(WhisperConfiguration.echoesPrompt("Neo, Synthesis.", prompt: WhisperConfiguration.aurasNames))
        #expect(WhisperConfiguration.echoesPrompt("Neo", prompt: "") == false)
        #expect(Dictation.spoken("Keep [these] words") == "Keep [these] words")
    }

    @Test func canceledCallbacksCannotReachTheNextDraft() async throws {
        let (input, capture) = fixture("late", pause: 0.5)  // the cancel must land mid-decode, even under load
        var edits = [String]()
        input.startDictation { edits.append($0) }
        try await wait { capture.frame != nil }
        let stale = try #require(capture.frame)
        stale(DictationCapture.sample())
        input.stop()
        try await Task.sleep(for: .milliseconds(10))
        input.cancelDictation()
        input.startDictation { edits.append($0) }
        try await wait { capture.frame != nil }
        stale(DictationCapture.sample())
        input.stop()
        try await wait { !input.isActive }
        #expect(edits.isEmpty && input.failureMessage != nil)
        #expect(capture.frame == nil)
    }

    @Test func preparationAndRecordingCanBeCanceled() async throws {
        let (input, capture) = fixture()
        input.startDictation { _ in Issue.record("Unexpected draft edit") }
        input.cancelDictation()
        input.startDictation { _ in Issue.record("Unexpected draft edit") }
        try await wait { capture.frame != nil }
        input.cancelDictation()
        #expect(capture.frame == nil && input.state == .idle)
    }

    @Test func timeoutReleasesCapture() async throws {
        let (input, capture) = fixture(timeout: .milliseconds(80))
        input.startDictation { _ in Issue.record("Unexpected draft edit") }
        // Under load the 80 ms can run out before capture starts: either way it ends released.
        try await wait { capture.frame != nil || input.failureMessage != nil }
        try await wait { input.failureMessage != nil }
        #expect(capture.frame == nil && !input.isActive)
    }

    @Test func replacingAnEmptyChatInvalidatesAPendingResult() async throws {
        let store = ChatStore()
        let context = store.dictationContext
        let (input, capture) = fixture("late", pause: 0.05)
        var draft = "unchanged"
        input.startDictation { words in
            guard context == store.dictationContext else { return }
            draft = Dictation.appending(words, to: draft)
        }
        try await wait { capture.frame != nil }
        capture.frame?(DictationCapture.sample())
        input.stop()
        await store.newConversation()
        try await wait { !input.isActive }
        #expect(store.dictationContext != context && draft == "unchanged")
        #expect(store.items.isEmpty)
    }

    @Test func slowDecodeCannotPublishAfterTimeout() async throws {
        // Ship check, 2026-12-19: with a decode of 0.2 s, a timer that woke late on a busy Mac let the decode win.
        let gate = DispatchSemaphore(value: 0)
        defer { gate.signal() }
        let (input, capture) = fixture("late", timeout: .milliseconds(80), gate: gate)
        var edits = [String]()
        input.startDictation { edits.append($0) }
        try await wait { capture.frame != nil || input.failureMessage != nil }
        capture.frame?(DictationCapture.sample())
        input.stop()
        try await wait { input.failureMessage != nil }
        gate.signal()  // the late words arrive now
        try await Task.sleep(for: .milliseconds(220))
        #expect(capture.frame == nil && edits.isEmpty && input.failureMessage != nil)
    }

    @Test func chatCancellationLeavesTheTerminalSessionAlone() async throws {
        let (input, capture) = fixture()
        input.start(baseText: "", onUpdate: { _ in }, onCommand: { _ in })
        try await wait { capture.frame != nil }
        input.cancelDictation()
        #expect(input.state == .recording && !input.isDictating)
        input.cancel()
    }

    // Code review, 2026-12-14: the HOL Terminal offered a stop button for the chat's recording that did nothing.
    // Each view may stop only its own recording.
    @Test func eachViewStopsOnlyItsOwnRecording() async throws {
        let (input, capture) = fixture()
        #expect(!input.isTerminalSession)
        input.startDictation { _ in }
        try await wait { capture.frame != nil }
        #expect(input.isActive && !input.isTerminalSession)
        input.cancelDictation()
        input.start(baseText: "", onUpdate: { _ in }, onCommand: { _ in })
        try await wait { capture.frame != nil }
        #expect(input.isTerminalSession && !input.isDictating)
        input.cancel()
    }
}
